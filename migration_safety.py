import os
from pathlib import Path
from typing import Mapping

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from config import ConfigurationError, resolve_database_path
from db_models import Base
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

BASELINE_REVISION = "0001_baseline"
STAMP_CONFIRMATION = "YES_STAMP_VERIFIED_BASELINE"

EMPTY_DATABASE = "empty"
UNVERSIONED_MATCH = "unversioned-match"
UNVERSIONED_MISMATCH = "unversioned-mismatch"
VERSIONED_MATCH = "versioned-match"
VERSIONED_MISMATCH = "versioned-mismatch"


def resolve_migration_database_path(
    environ: Mapping[str, str] | None = None,
) -> Path:
    values = os.environ if environ is None else environ
    configured_path = values.get("MIGRATION_DATABASE_PATH", "").strip()
    if not configured_path:
        raise RuntimeError(
            "Set MIGRATION_DATABASE_PATH explicitly before running Alembic."
        )
    try:
        return resolve_database_path(configured_path)
    except ConfigurationError:
        raise RuntimeError(
            "MIGRATION_DATABASE_PATH must be a filesystem path for SQLite."
        ) from None


def sqlite_database_url(
    database_path: Path,
    *,
    read_only: bool = False,
) -> URL:
    if read_only:
        database = f"file:{database_path.as_posix()}?mode=ro"
        return URL.create(
            "sqlite",
            database=database,
            query={"uri": "true"},
        )
    return URL.create("sqlite", database=str(database_path))


def schema_matches(connection) -> bool:
    migration_context = MigrationContext.configure(
        connection,
        opts={
            "compare_type": True,
            "compare_server_default": True,
        },
    )
    return not compare_metadata(migration_context, Base.metadata)


def inspect_database_schema(connection) -> str:
    table_names = set(inspect(connection).get_table_names())
    application_tables = table_names - {"alembic_version"}
    if not application_tables and "alembic_version" not in table_names:
        return EMPTY_DATABASE

    current_revision = MigrationContext.configure(connection).get_current_revision()
    matches = schema_matches(connection)
    if current_revision is not None:
        return VERSIONED_MATCH if matches else VERSIONED_MISMATCH
    return UNVERSIONED_MATCH if matches else UNVERSIONED_MISMATCH


def require_verified_baseline_backup(
    database_path: Path,
    live_connection,
    environ: Mapping[str, str] | None = None,
) -> None:
    values = os.environ if environ is None else environ
    backup_value = values.get("BASELINE_STAMP_BACKUP", "").strip()
    confirmation = values.get("CONFIRM_BASELINE_STAMP", "")
    if not backup_value or confirmation != STAMP_CONFIRMATION:
        raise RuntimeError(
            "Stamping requires BASELINE_STAMP_BACKUP and "
            f"CONFIRM_BASELINE_STAMP={STAMP_CONFIRMATION}."
        )

    backup_path = Path(backup_value).expanduser().resolve()
    if not backup_path.is_file() or backup_path == database_path:
        raise RuntimeError(
            "The baseline stamp backup must be an existing, separate database file."
        )

    backup_engine = create_engine(
        sqlite_database_url(backup_path, read_only=True),
        poolclass=NullPool,
    )
    try:
        with backup_engine.connect() as backup_connection:
            if not schema_matches(backup_connection):
                raise RuntimeError(
                    "The backup schema does not match the baseline; no stamp was applied."
                )
        if not schema_matches(live_connection):
            raise RuntimeError(
                "The database schema does not match the baseline; no stamp was applied."
            )
    except SQLAlchemyError:
        raise RuntimeError(
            "The database or backup schema could not be verified; no stamp was applied."
        ) from None
    finally:
        backup_engine.dispose()
