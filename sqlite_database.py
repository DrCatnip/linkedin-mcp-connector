import os
import sqlite3
from contextlib import contextmanager

from config import resolve_database_path


@contextmanager
def get_connection(default_path=None):
    configured_path = os.getenv("DATABASE_PATH")
    path = (
        configured_path
        if configured_path is not None
        else str(default_path) if default_path is not None else None
    )
    connection = sqlite3.connect(resolve_database_path(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()
