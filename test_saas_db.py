import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import saas_db


class DatabaseConnectionTests(unittest.TestCase):
    def test_startup_rejects_legacy_database_without_writes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "legacy.sqlite3"
            with closing(sqlite3.connect(database_path)) as connection, connection:
                connection.execute("""
                    CREATE TABLE linkedin_connections (
                        linkedin_sub TEXT PRIMARY KEY,
                        name TEXT,
                        email TEXT,
                        access_token TEXT NOT NULL,
                        expires_in INTEGER,
                        connected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
            before = database_path.read_bytes()
            with patch.dict(os.environ, {"DATABASE_PATH": str(database_path)}):
                with self.assertRaisesRegex(RuntimeError, "schema is incompatible"):
                    saas_db.initialize_database()
            self.assertEqual(database_path.read_bytes(), before)

    def test_startup_does_not_create_unmigrated_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "fresh.sqlite3"
            with patch.dict(os.environ, {"DATABASE_PATH": str(database_path)}):
                with self.assertRaisesRegex(RuntimeError, "Initialize it explicitly with Alembic"):
                    saas_db.initialize_database()
            self.assertFalse(database_path.exists())

    def test_explicit_database_path_is_used(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "configured.sqlite3"
            with patch.dict(
                os.environ,
                {"DATABASE_PATH": str(database_path)},
            ):
                with saas_db.get_connection() as connection:
                    connection.execute("SELECT 1")

            self.assertTrue(database_path.is_file())

    def test_sqlite_foreign_keys_are_enforced_and_connection_closes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "foreign-keys.sqlite3"
            with patch.object(saas_db, "DB_PATH", database_path):
                with patch.dict(
                    os.environ,
                    {"DATABASE_PATH": str(database_path)},
                ):
                    with saas_db.get_connection() as connection:
                        self.assertEqual(
                            connection.execute(
                                "PRAGMA foreign_keys"
                            ).fetchone()[0],
                            1,
                        )
                        connection.execute(
                            "CREATE TABLE parent (id INTEGER PRIMARY KEY)"
                        )
                        connection.execute(
                            """
                            CREATE TABLE child (
                                parent_id INTEGER REFERENCES parent(id)
                            )
                            """
                        )

                    with self.assertRaises(sqlite3.IntegrityError):
                        with saas_db.get_connection() as connection:
                            connection.execute(
                                "INSERT INTO child (parent_id) VALUES (999)"
                            )

                    with self.assertRaises(sqlite3.ProgrammingError):
                        connection.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
