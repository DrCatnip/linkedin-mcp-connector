import os
from contextlib import contextmanager

from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from config import postgres_url, resolve_database_path
from database import (
    assert_postgres_ready,
    get_connection as open_database_connection,
    is_postgres,
    lock_dispatch_account,
)
from migration_safety import (
    EMPTY_DATABASE,
    UNVERSIONED_MATCH,
    VERSIONED_MATCH,
    inspect_database_schema,
    sqlite_database_url,
)
DB_PATH = resolve_database_path()


@contextmanager
def get_connection():
    with open_database_connection(DB_PATH) as connection:
        yield connection


def get_cipher():
    key = os.getenv("TOKEN_ENCRYPTION_KEY", "").strip()

    if not key:
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY is missing from .env"
        )

    return Fernet(key.encode())


def check_database_readiness():
    if postgres_url() is not None:
        with get_connection() as connection:
            assert_postgres_ready(connection)
        return

    path = resolve_database_path(os.getenv("DATABASE_PATH", str(DB_PATH)))
    if not path.is_file():
        raise RuntimeError("Database is missing.")
    engine = create_engine(sqlite_database_url(path, read_only=True), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            revision = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalars().all()
            if revision != ["0005_remote_mcp"]:
                raise RuntimeError("SQLite schema is out of date.")
    finally:
        engine.dispose()


def initialize_database():
    """Require a migrated database without modifying it."""
    if postgres_url() is not None:
        try:
            check_database_readiness()
        except SQLAlchemyError:
            raise RuntimeError("PostgreSQL schema or connection could not be verified.") from None
        return

    path = resolve_database_path(os.getenv("DATABASE_PATH", str(DB_PATH)))
    if not path.is_file():
        raise RuntimeError(
            "Application database is missing. Initialize it explicitly with Alembic."
        )

    engine = create_engine(sqlite_database_url(path, read_only=True), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            schema = inspect_database_schema(connection)
    except SQLAlchemyError:
        raise RuntimeError("Application database schema could not be verified.") from None
    finally:
        engine.dispose()

    if schema == EMPTY_DATABASE:
        raise RuntimeError(
            "Application database is empty. Initialize it explicitly with Alembic."
        )
    if schema == UNVERSIONED_MATCH:
        raise RuntimeError(
            "Application database matches the unversioned baseline. "
            "Follow MIGRATIONS.md to back it up, stamp it, and upgrade it."
        )
    if schema != VERSIONED_MATCH:
        raise RuntimeError(
            "Application database schema is incompatible or out of date. "
            "Follow MIGRATIONS.md to verify it before upgrading."
        )


def create_user(email, password_hash):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO users (email, password_hash)
            VALUES (?, ?)
            RETURNING id
            """,
            (email, password_hash),
        )

        return cursor.fetchone()["id"]


def get_user_by_email(email):
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT id, email, password_hash
            FROM users
            WHERE email = ?
            """,
            (email,),
        ).fetchone()


def get_user_by_id(user_id):
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT id, email
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()


def save_connection(
    user_id,
    linkedin_sub,
    name,
    email,
    access_token,
    expires_in,
):
    encrypted_token = get_cipher().encrypt(
        access_token.encode()
    ).decode()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO linkedin_connections (
                user_id,
                linkedin_sub,
                name,
                linkedin_email,
                encrypted_access_token,
                expires_in
            )
            VALUES (?, ?, ?, ?, ?, ?)

            ON CONFLICT(user_id, linkedin_sub)
            DO UPDATE SET
                name = excluded.name,
                linkedin_email = excluded.linkedin_email,
                encrypted_access_token =
                    excluded.encrypted_access_token,
                expires_in = excluded.expires_in,
                connected_at = CURRENT_TIMESTAMP
            """,
            (
                user_id,
                linkedin_sub,
                name,
                email,
                encrypted_token,
                expires_in,
            ),
        )


def get_connections_for_user(user_id):
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT
                id,
                name,
                linkedin_email,
                connected_at,
                expires_in
            FROM linkedin_connections
            WHERE user_id = ?
            ORDER BY connected_at DESC
            """,
            (user_id,),
        ).fetchall()


def get_linkedin_connection_for_user(connection_id, user_id):
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT
                id,
                linkedin_sub,
                name,
                encrypted_access_token
            FROM linkedin_connections
            WHERE id = ? AND user_id = ?
            """,
            (connection_id, user_id),
        ).fetchone()


def decrypt_access_token(encrypted_access_token):
    return get_cipher().decrypt(
        encrypted_access_token.encode()
    ).decode()


def create_post_attempt(user_id, connection_id, post_text):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO linkedin_posts (
                user_id,
                connection_id,
                post_text,
                status
            )
            VALUES (?, ?, ?, 'publishing')
            RETURNING id
            """,
            (user_id, connection_id, post_text),
        )
        return cursor.fetchone()["id"]


def get_or_create_post_submission(user_id, connection_id, post_text, submission_id):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO linkedin_posts (
                user_id, connection_id, post_text, status,
                submission_id, submission_connection_id
            )
            SELECT user_id, id, ?, 'pending_dispatch', ?, id
            FROM linkedin_connections
            WHERE id = ? AND user_id = ?
            ON CONFLICT(user_id, submission_id) DO NOTHING
            """,
            (post_text, submission_id, connection_id, user_id),
        )
        attempt = connection.execute(
            """
            SELECT id, post_text, status, submission_connection_id, scheduled_at
            FROM linkedin_posts
            WHERE user_id = ? AND submission_id = ?
            """,
            (user_id, submission_id),
        ).fetchone()
        return attempt, cursor.rowcount == 1


def authorize_post_dispatch(post_id, user_id):
    """Commit the authorization before returning the current credentials."""
    with get_connection() as connection:
        if is_postgres(connection) and lock_dispatch_account(connection, post_id) is None:
            return None
        cursor = connection.execute(
            """
            UPDATE linkedin_posts
            SET status = 'publishing'
            WHERE id = ? AND user_id = ? AND status = 'pending_dispatch'
              AND EXISTS (
                  SELECT 1 FROM linkedin_connections AS account
                  WHERE account.id = linkedin_posts.connection_id
                    AND account.user_id = linkedin_posts.user_id
              )
            """,
            (post_id, user_id),
        )
        if cursor.rowcount != 1:
            return None
        expiry = "EXTRACT(EPOCH FROM account.connected_at)" if is_postgres(connection) else "unixepoch(account.connected_at)"
        return connection.execute(
            f"""
            SELECT account.linkedin_sub, account.encrypted_access_token,
                   {expiry} + account.expires_in AS expires_at
            FROM linkedin_posts AS post
            JOIN linkedin_connections AS account ON account.id = post.connection_id
            WHERE post.id = ? AND post.user_id = ? AND account.user_id = post.user_id
            """,
            (post_id, user_id),
        ).fetchone()


def update_post_attempt(
    post_id,
    user_id,
    status,
    linkedin_post_id=None,
    error_message=None,
):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE linkedin_posts
            SET
                status = ?,
                linkedin_post_id = ?,
                error_message = ?,
                published_at = CASE
                    WHEN ? = 'published' THEN COALESCE(published_at, CURRENT_TIMESTAMP)
                    ELSE NULL
                END
            WHERE id = ? AND user_id = ?
            """,
            (
                status,
                linkedin_post_id,
                error_message,
                status,
                post_id,
                user_id,
            ),
        )
        return cursor.rowcount == 1


def get_posts_for_user(user_id, limit=50, *, include_upcoming=True):
    with get_connection() as connection:
        return connection.execute(
            """
            SELECT
                id,
                connection_id,
                post_text,
                status,
                linkedin_post_id,
                error_message,
                created_at,
                published_at,
                scheduled_at,
                schedule_timezone,
                next_attempt_at,
                attempt_count
            FROM linkedin_posts
            WHERE user_id = ?
              AND (? OR scheduled_at IS NULL OR status NOT IN ('scheduled', 'claimed', 'publishing'))
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (user_id, include_upcoming, limit),
        ).fetchall()


def get_post_for_user(user_id, post_id):
    with get_connection() as connection:
        return connection.execute(
            """SELECT id, connection_id, post_text, status, created_at, published_at,
                      scheduled_at, schedule_timezone, next_attempt_at, attempt_count
               FROM linkedin_posts WHERE user_id = ? AND id = ?""",
            (user_id, post_id),
        ).fetchone()


def delete_connection_for_user(connection_id, user_id):
    with get_connection() as connection:
        connection.execute(
            """
            DELETE FROM linkedin_connections
            WHERE id = ? AND user_id = ?
            """,
            (connection_id, user_id),
        )
