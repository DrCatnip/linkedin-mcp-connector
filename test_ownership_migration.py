import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

PROJECT_DIRECTORY = Path(__file__).resolve().parent
ALEMBIC_CONFIG = PROJECT_DIRECTORY / "alembic.ini"
BASELINE_REVISION = "0001_baseline"
OWNERSHIP_REVISION = "0002_connection_ownership"
OWNERSHIP_TRIGGERS = {
    "linkedin_posts_connection_owner_insert",
    "linkedin_posts_connection_owner_update",
    "linkedin_connections_owner_update",
    "linkedin_connections_preserve_post_history",
}


class OwnershipMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "ownership-test.sqlite3"
        self.environment_patch = patch.dict(
            os.environ,
            {
                "MIGRATION_DATABASE_PATH": str(self.database_path),
                "DATABASE_PATH": str(self.database_path),
            },
        )
        self.environment_patch.start()

    def tearDown(self):
        self.environment_patch.stop()
        self.temp_dir.cleanup()

    def alembic_config(self):
        return Config(str(ALEMBIC_CONFIG))

    def upgrade_to_baseline(self):
        command.upgrade(self.alembic_config(), BASELINE_REVISION)

    def upgrade_to_head(self):
        command.upgrade(self.alembic_config(), "head")

    def create_users_and_connections(self):
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            first_user_id = connection.execute(
                """
                INSERT INTO users (email, password_hash)
                VALUES ('first@example.test', 'test-hash')
                """
            ).lastrowid
            second_user_id = connection.execute(
                """
                INSERT INTO users (email, password_hash)
                VALUES ('second@example.test', 'test-hash')
                """
            ).lastrowid
            first_connection_id = connection.execute(
                """
                INSERT INTO linkedin_connections (
                    user_id,
                    linkedin_sub,
                    encrypted_access_token
                )
                VALUES (?, 'first-member', 'test-ciphertext')
                """,
                (first_user_id,),
            ).lastrowid
            second_connection_id = connection.execute(
                """
                INSERT INTO linkedin_connections (
                    user_id,
                    linkedin_sub,
                    encrypted_access_token
                )
                VALUES (?, 'second-member', 'test-ciphertext')
                """,
                (second_user_id,),
            ).lastrowid

        return (
            first_user_id,
            second_user_id,
            first_connection_id,
            second_connection_id,
        )

    def create_post(self, user_id, connection_id):
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            return connection.execute(
                """
                INSERT INTO linkedin_posts (
                    user_id,
                    connection_id,
                    post_text,
                    status,
                    linkedin_post_id
                )
                VALUES (?, ?, 'Preserve this history', 'published', 'post-123')
                """,
                (user_id, connection_id),
            ).lastrowid

    def get_trigger_names(self):
        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            with engine.connect() as connection:
                return {
                    row[0]
                    for row in connection.execute(
                        text(
                            "SELECT name FROM sqlite_master "
                            "WHERE type = 'trigger'"
                        )
                    )
                }
        finally:
            engine.dispose()

    def test_migration_installs_guards_for_valid_and_mismatched_ownership(self):
        self.upgrade_to_baseline()
        (
            first_user_id,
            second_user_id,
            first_connection_id,
            second_connection_id,
        ) = self.create_users_and_connections()
        self.upgrade_to_head()

        post_id = self.create_post(first_user_id, first_connection_id)
        with self.assertRaisesRegex(
            sqlite3.IntegrityError,
            "post connection must belong",
        ):
            self.create_post(second_user_id, first_connection_id)

        with self.assertRaisesRegex(
            sqlite3.IntegrityError,
            "post connection must belong",
        ):
            with closing(sqlite3.connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    UPDATE linkedin_posts
                    SET connection_id = ?
                    WHERE id = ?
                    """,
                    (second_connection_id, post_id),
                )

        with self.assertRaisesRegex(
            sqlite3.IntegrityError,
            "connection owner conflicts with post history",
        ):
            with closing(sqlite3.connect(self.database_path)) as connection, connection:
                connection.execute(
                    """
                    UPDATE linkedin_connections
                    SET user_id = ?
                    WHERE id = ?
                    """,
                    (second_user_id, first_connection_id),
                )

        self.assertTrue(OWNERSHIP_TRIGGERS.issubset(self.get_trigger_names()))

    def test_migration_rejects_existing_ownership_mismatch_before_ddl(self):
        self.upgrade_to_baseline()
        (
            _first_user_id,
            second_user_id,
            first_connection_id,
            _second_connection_id,
        ) = self.create_users_and_connections()
        self.create_post(second_user_id, first_connection_id)

        with self.assertRaisesRegex(
            RuntimeError,
            "existing posts refer to missing or differently owned connections",
        ):
            self.upgrade_to_head()

        self.assertTrue(self.get_trigger_names().isdisjoint(OWNERSHIP_TRIGGERS))
        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            with engine.connect() as connection:
                revision = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
            self.assertEqual(revision, BASELINE_REVISION)
        finally:
            engine.dispose()

    def test_submission_upgrade_and_downgrade_preserve_ownership_and_history(self):
        command.upgrade(self.alembic_config(), OWNERSHIP_REVISION)
        first_user, second_user, first_connection, second_connection = (
            self.create_users_and_connections()
        )
        post_id = self.create_post(first_user, first_connection)
        command.upgrade(self.alembic_config(), "head")
        self.assertEqual(self.get_trigger_names(), OWNERSHIP_TRIGGERS)

        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            post = connection.execute(
                "SELECT status, linkedin_post_id, submission_id FROM linkedin_posts WHERE id = ?",
                (post_id,),
            ).fetchone()
            self.assertEqual(post, ("published", "post-123", None))
            for user_id, connection_id in (
                (first_user, first_connection), (second_user, second_connection)
            ):
                connection.execute(
                    """
                    INSERT INTO linkedin_posts (
                        user_id, connection_id, post_text, status,
                        submission_id, submission_connection_id
                    )
                    VALUES (?, ?, 'Confirmed post', 'pending_dispatch', 'test-submission', ?)
                    """,
                    (user_id, connection_id, connection_id),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE constraint failed"):
                connection.execute(
                    """
                    INSERT INTO linkedin_posts (user_id, connection_id, post_text, status, submission_id)
                    VALUES (?, ?, 'Repeated post', 'pending_dispatch', 'test-submission')
                    """,
                    (first_user, first_connection),
                )

        with self.assertRaisesRegex(sqlite3.IntegrityError, "post connection must belong"):
            self.create_post(second_user, first_connection)

        command.downgrade(self.alembic_config(), OWNERSHIP_REVISION)
        self.assertEqual(self.get_trigger_names(), OWNERSHIP_TRIGGERS)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute("DELETE FROM linkedin_connections WHERE id = ?", (first_connection,))
            self.assertEqual(
                connection.execute(
                    "SELECT user_id, connection_id, status, linkedin_post_id FROM linkedin_posts WHERE id = ?",
                    (post_id,),
                ).fetchone(),
                (first_user, None, "published", "post-123"),
            )
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM linkedin_posts").fetchone(), (3,))

    def test_connection_delete_preserves_post_when_foreign_keys_are_off(self):
        self.upgrade_to_baseline()
        first_user_id, _, first_connection_id, _ = (
            self.create_users_and_connections()
        )
        post_id = self.create_post(first_user_id, first_connection_id)
        self.upgrade_to_head()

        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            self.assertEqual(
                connection.execute("PRAGMA foreign_keys").fetchone()[0],
                0,
            )
            connection.execute(
                "DELETE FROM linkedin_connections WHERE id = ?",
                (first_connection_id,),
            )
            post = connection.execute(
                """
                SELECT user_id, connection_id, post_text, status, linkedin_post_id
                FROM linkedin_posts
                WHERE id = ?
                """,
                (post_id,),
            ).fetchone()

        self.assertEqual(
            post,
            (
                first_user_id,
                None,
                "Preserve this history",
                "published",
                "post-123",
            ),
        )

    def test_downgrade_removes_guards_but_preserves_data(self):
        self.upgrade_to_baseline()
        first_user_id, _, first_connection_id, second_connection_id = (
            self.create_users_and_connections()
        )
        post_id = self.create_post(first_user_id, first_connection_id)
        self.upgrade_to_head()

        command.downgrade(self.alembic_config(), BASELINE_REVISION)

        self.assertTrue(self.get_trigger_names().isdisjoint(OWNERSHIP_TRIGGERS))
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            post = connection.execute(
                """
                SELECT user_id, connection_id, post_text
                FROM linkedin_posts
                WHERE id = ?
                """,
                (post_id,),
            ).fetchone()
            connection.execute(
                """
                UPDATE linkedin_posts
                SET connection_id = ?
                WHERE id = ?
                """,
                (second_connection_id, post_id),
            )

        self.assertEqual(
            post,
            (first_user_id, first_connection_id, "Preserve this history"),
        )


if __name__ == "__main__":
    unittest.main()
