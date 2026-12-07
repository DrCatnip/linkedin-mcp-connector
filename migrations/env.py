import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.pool import NullPool

PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIRECTORY))

from migration_safety import (
    BASELINE_REVISION,
    require_verified_baseline_backup,
    resolve_migration_database_path,
    sqlite_database_url,
)
from db_models import Base

config = context.config
target_metadata = Base.metadata


def _migration_operation() -> str | None:
    callback = context.get_context().opts.get("fn")
    callback_name = getattr(callback, "__name__", None)
    if callback_name == "do_stamp":
        return "stamp"
    if callback_name == "upgrade":
        return "upgrade"
    return None


def run_migrations_offline() -> None:
    database_path = resolve_migration_database_path()
    context.configure(
        url=sqlite_database_url(database_path).render_as_string(
            hide_password=False
        ),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    if _migration_operation() == "stamp":
        raise RuntimeError(
            "Baseline stamping requires an online database connection."
        )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    database_path = resolve_migration_database_path()
    engine = create_engine(
        sqlite_database_url(database_path),
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection, _connection_record):
        del _connection_record
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
            )

            migration_context = context.get_context()
            operation = _migration_operation()
            table_names = set(inspect(connection).get_table_names())
            application_tables = table_names - {"alembic_version"}
            current_revision = migration_context.get_current_revision()

            if operation == "stamp":
                if context.get_revision_argument() != BASELINE_REVISION:
                    raise RuntimeError(
                        "Only the baseline revision may be stamped."
                    )
                require_verified_baseline_backup(database_path, connection)
            elif (
                operation == "upgrade"
                and application_tables
                and current_revision is None
            ):
                raise RuntimeError(
                    "Refusing to upgrade a non-empty unversioned database. "
                    "Verify its schema and explicitly stamp the baseline first."
                )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
