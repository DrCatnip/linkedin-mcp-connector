"""Runtime connection boundary for SQLite and PostgreSQL."""

import sqlite3
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from config import postgres_url
from sqlite_database import get_connection as open_sqlite


DATABASE_ERRORS = (sqlite3.Error, SQLAlchemyError)
POSTGRES_REVISION = "0004_pg_launch_security"


def postgres_engine(url, *, migration=False):
    options = {"poolclass": NullPool} if migration else {
        "pool_size": 5, "max_overflow": 0, "pool_timeout": 5, "pool_pre_ping": True,
    }
    session = "-c timezone=UTC -c search_path=public"
    if not migration:
        session += " -c statement_timeout=8000 -c lock_timeout=4000 -c idle_in_transaction_session_timeout=15000"
    return create_engine(
        url, hide_parameters=True, isolation_level="READ COMMITTED",
        connect_args={
            "connect_timeout": 5, "application_name": "linkedin_publisher",
            "gssencmode": "disable", "options": session,
        },
        **options,
    )


@lru_cache
def runtime_engine(url):
    return postgres_engine(url)


class PostgresConnection:
    """Keep the app's static parameterized SQL and named rows on both backends."""

    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, parameters=()):
        # Application statements use '?' only for positional binds. Values stay separate.
        result = self.connection.exec_driver_sql(sql.replace("?", "%s"), tuple(parameters))
        return result.mappings() if result.returns_rows else result


@contextmanager
def get_connection(default_path=None):
    url = postgres_url()
    if url is None:
        with open_sqlite(default_path) as connection:
            yield connection
    else:
        with runtime_engine(url).begin() as connection:
            yield PostgresConnection(connection)


def is_postgres(connection):
    return isinstance(connection, PostgresConnection)


def lock_dispatch_account(connection, post_id):
    """Share-lock the account before the post, in the same order as disconnect."""
    return connection.execute(
        """
        SELECT account.id FROM linkedin_connections AS account
        JOIN linkedin_posts AS post
          ON post.connection_id = account.id AND post.user_id = account.user_id
        WHERE post.id = ? FOR SHARE OF account
        """,
        (post_id,),
    ).fetchone()


def is_database_contention(error):
    if isinstance(error, sqlite3.OperationalError):
        return getattr(error, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    return getattr(getattr(error, "orig", None), "sqlstate", None) in ("55P03", "40001", "40P01")


def assert_postgres_ready(connection):
    revision = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    ownership = connection.execute(
        """
        SELECT 1 FROM pg_catalog.pg_constraint
        WHERE conrelid = 'public.linkedin_posts'::regclass
          AND conname = 'fk_posts_owned_connection'
          AND contype = 'f' AND confdeltype = 'n' AND convalidated
          AND to_regclass('public.billing_subscriptions') IS NOT NULL
          AND to_regclass('public.billing_payments') IS NOT NULL
          AND to_regclass('public.billing_webhook_events') IS NOT NULL
          AND to_regclass('public.publishing_usage') IS NOT NULL
          AND to_regclass('public.mcp_refresh_families') IS NOT NULL
          AND to_regclass('public.mcp_refresh_tokens') IS NOT NULL
          AND to_regclass('public.mcp_family_access') IS NOT NULL
          AND to_regclass('public.account_security') IS NOT NULL
          AND to_regclass('public.security_rate_limits') IS NOT NULL
          AND to_regclass('public.retained_financial_records') IS NOT NULL
          AND to_regclass('public.payment_event_inbox') IS NOT NULL
          AND to_regclass('public.financial_review_events') IS NOT NULL
        """
    ).fetchone()
    if (
        len(revision) != 1 or revision[0]["version_num"] != POSTGRES_REVISION
        or ownership is None
    ):
        raise RuntimeError("PostgreSQL schema is out of date. Follow DEPLOYMENT.md to migrate it.")
