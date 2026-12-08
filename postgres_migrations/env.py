"""Explicit migrations for PostgreSQL. SQLite continues to use migrations/env.py."""

import os

from alembic import context
from sqlalchemy import inspect

from config import postgres_url
from database import postgres_engine


if context.is_offline_mode():
    raise RuntimeError("PostgreSQL migrations require an online database connection.")

target = os.getenv("MIGRATION_DATABASE_URL", "").strip()
if not target:
    raise RuntimeError("Set MIGRATION_DATABASE_URL explicitly before running PostgreSQL migrations.")

url = postgres_url({**os.environ, "DATABASE_URL": target}, required=True)
engine = postgres_engine(url, migration=True)
try:
    with engine.begin() as connection:
        context.configure(connection=connection, version_table_schema="public")
        migration = context.get_context()
        operation = getattr(migration.opts.get("fn"), "__name__", "")
        if operation == "do_stamp":
            raise RuntimeError("PostgreSQL migration stamping is unsupported.")
        if operation == "upgrade" and not migration.get_current_revision():
            schema = inspect(connection)
            relations = set(schema.get_table_names(schema="public"))
            relations.update(schema.get_view_names(schema="public"))
            relations.update(schema.get_materialized_view_names(schema="public"))
            if relations - {"alembic_version"}:
                raise RuntimeError("Refusing to initialize a non-empty unversioned PostgreSQL schema.")
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
