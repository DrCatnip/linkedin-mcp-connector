
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "saas_connections.db"


def initialize_database():
    """Create the LinkedIn connections table if it doesn't exist."""
    with sqlite3.connect(DB_PATH) as connection:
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
    with sqlite3.connect(DB_PATH) as connection:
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
