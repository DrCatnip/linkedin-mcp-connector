
from contextlib import contextmanager

from config import resolve_database_path
from sqlite_database import get_connection as open_database_connection

DB_PATH = resolve_database_path()


@contextmanager
def get_connection():
    with open_database_connection(DB_PATH) as connection:
        yield connection


def initialize_database():
    """Create the LinkedIn connections table if it doesn't exist."""
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS linkedin_connections (
                linkedin_sub TEXT PRIMARY KEY,
                name TEXT,
                email TEXT,
                access_token TEXT NOT NULL,
                expires_in INTEGER,
                connected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


def save_connection(
    linkedin_sub,
    name,
    email,
    access_token,
    expires_in,
):
    """Save or update a LinkedIn account connection."""
    with get_connection() as connection:
        connection.execute("""
            INSERT INTO linkedin_connections (
                linkedin_sub,
                name,
                email,
                access_token,
                expires_in
            )
            VALUES (?, ?, ?, ?, ?)

            ON CONFLICT(linkedin_sub) DO UPDATE SET
                name = excluded.name,
                email = excluded.email,
                access_token = excluded.access_token,
                expires_in = excluded.expires_in,
                connected_at = CURRENT_TIMESTAMP
        """, (
            linkedin_sub,
            name,
            email,
            access_token,
            expires_in,
        ))
