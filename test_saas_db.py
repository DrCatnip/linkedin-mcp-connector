import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import saas_db


class DatabaseConnectionTests(unittest.TestCase):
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
