import sys

from migration_safety import (
    EMPTY_DATABASE,
    UNVERSIONED_MATCH,
    UNVERSIONED_MISMATCH,
    VERSIONED_MATCH,
    VERSIONED_MISMATCH,
    inspect_database_schema,
    resolve_migration_database_path,
    sqlite_database_url,
)
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

MESSAGES = {
    EMPTY_DATABASE: "EMPTY: no tables; suitable for a new baseline upgrade.",
    UNVERSIONED_MATCH: (
        "UNVERSIONED_MATCH: schema matches the baseline; no changes were made."
    ),
    UNVERSIONED_MISMATCH: (
        "UNVERSIONED_MISMATCH: schema differs from the baseline; do not stamp."
    ),
    VERSIONED_MATCH: (
        "VERSIONED_MATCH: Alembic version table exists and schema matches."
    ),
    VERSIONED_MISMATCH: (
        "VERSIONED_MISMATCH: Alembic version table exists but schema differs."
    ),
}


def inspect_migration_target() -> str:
    database_path = resolve_migration_database_path()
    if not database_path.is_file():
        raise RuntimeError(
            "The migration database does not exist; read-only verification "
            "will not create it."
        )

    engine = create_engine(
        sqlite_database_url(database_path, read_only=True),
        poolclass=NullPool,
    )
    try:
        with engine.connect() as connection:
            return inspect_database_schema(connection)
    finally:
        engine.dispose()


def main() -> int:
    try:
        status = inspect_migration_target()
    except (RuntimeError, SQLAlchemyError) as error:
        print(f"Verification failed: {error}", file=sys.stderr)
        return 2

    print(MESSAGES[status])
    return 0 if status in {EMPTY_DATABASE, UNVERSIONED_MATCH, VERSIONED_MATCH} else 1


if __name__ == "__main__":
    raise SystemExit(main())
