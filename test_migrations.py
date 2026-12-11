import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError

from migration_safety import (
    EMPTY_DATABASE,
    UNVERSIONED_MATCH,
    VERSIONED_MATCH,
)
from verify_migration_schema import inspect_migration_target

PROJECT_DIRECTORY = Path(__file__).resolve().parent
ALEMBIC_CONFIG = PROJECT_DIRECTORY / "alembic.ini"
BASELINE_REVISION = "0001_baseline"
HEAD_REVISION = "0007_launch_security"


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp_dir.name)
        self.database_path = self.directory / "migration-test.sqlite3"
        self.backup_path = self.directory / "migration-test.backup.sqlite3"
        self.environment_patch = patch.dict(
            os.environ,
            {
                "MIGRATION_DATABASE_PATH": str(self.database_path),
                "BASELINE_STAMP_BACKUP": "",
                "CONFIRM_BASELINE_STAMP": "",
            },
        )
        self.environment_patch.start()

    def tearDown(self):
        self.environment_patch.stop()
        self.temp_dir.cleanup()

    def alembic_config(self):
        return Config(str(ALEMBIC_CONFIG))

    def initialize_unversioned_baseline(self):
        command.upgrade(self.alembic_config(), BASELINE_REVISION)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute("DROP TABLE alembic_version")

    def create_consistent_backup(self):
        source = sqlite3.connect(str(self.database_path))
        backup = sqlite3.connect(str(self.backup_path))
        try:
            source.backup(backup)
        finally:
            backup.close()
            source.close()

    def test_baseline_upgrade_creates_current_schema(self):
        command.upgrade(self.alembic_config(), "head")

        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            inspector = inspect(engine)
            self.assertEqual(
                set(inspector.get_table_names()),
                {"users", "linkedin_connections", "linkedin_posts", "alembic_version",
                 "mcp_oauth_codes", "mcp_access_tokens", "mcp_action_approvals",
                 "billing_subscriptions", "billing_payments", "billing_webhook_events", "publishing_usage",
                 "mcp_refresh_families", "mcp_refresh_tokens", "mcp_family_access", "account_security",
                 "security_rate_limits", "retained_financial_records", "payment_event_inbox", "financial_review_events"},
            )
            self.assertEqual(
                [
                    (column["name"], str(column["type"]).upper(), column["nullable"])
                    for column in inspector.get_columns("users")
                ],
                [
                    ("id", "INTEGER", True),
                    ("email", "TEXT", False),
                    ("password_hash", "TEXT", False),
                    ("created_at", "TIMESTAMP", True),
                ],
            )
            self.assertEqual(
                [
                    (column["name"], str(column["type"]).upper(), column["nullable"])
                    for column in inspector.get_columns("linkedin_connections")
                ],
                [
                    ("id", "INTEGER", True),
                    ("user_id", "INTEGER", False),
                    ("linkedin_sub", "TEXT", False),
                    ("name", "TEXT", True),
                    ("linkedin_email", "TEXT", True),
                    ("encrypted_access_token", "TEXT", False),
                    ("expires_in", "INTEGER", True),
                    ("connected_at", "TIMESTAMP", True),
                ],
            )
            self.assertEqual(
                [
                    (column["name"], str(column["type"]).upper(), column["nullable"])
                    for column in inspector.get_columns("linkedin_posts")
                ],
                [
                    ("id", "INTEGER", True),
                    ("user_id", "INTEGER", False),
                    ("connection_id", "INTEGER", True),
                    ("post_text", "TEXT", False),
                    ("status", "TEXT", False),
                    ("linkedin_post_id", "TEXT", True),
                    ("error_message", "TEXT", True),
                    ("created_at", "TIMESTAMP", True),
                    ("published_at", "TIMESTAMP", True),
                    ("submission_id", "TEXT", True),
                    ("submission_connection_id", "INTEGER", True),
                    ("scheduled_at", "INTEGER", True),
                    ("next_attempt_at", "INTEGER", True),
                    ("attempt_count", "INTEGER", False),
                    ("updated_at", "INTEGER", True),
                    ("schedule_timezone", "TEXT", True),
                    ("schedule_request_hash", "TEXT", True),
                    ("claim_id", "TEXT", True),
                    ("claim_expires_at", "INTEGER", True),
                ],
            )
            self.assertEqual(
                inspector.get_pk_constraint("linkedin_posts")["constrained_columns"],
                ["id"],
            )
            self.assertEqual(
                {
                    (
                        tuple(item["constrained_columns"]),
                        tuple(item["referred_columns"]),
                        (item.get("options", {}).get("ondelete", "").upper(),),
                    )
                    for item in inspector.get_foreign_keys(
                        "linkedin_connections"
                    )
                },
                {(("user_id",), ("id",), ("CASCADE",))},
            )
            connection_unique = inspector.get_unique_constraints(
                "linkedin_connections"
            )
            self.assertEqual(
                {tuple(item["column_names"]) for item in connection_unique},
                {("user_id", "linkedin_sub")},
            )
            self.assertEqual(
                {
                    tuple(item["column_names"])
                    for item in inspector.get_unique_constraints("users")
                },
                {("email",)},
            )
            self.assertEqual(
                {
                    (
                        tuple(item["constrained_columns"]),
                        tuple(item["referred_columns"]),
                        (item.get("options", {}).get("ondelete", "").upper(),),
                    )
                    for item in inspector.get_foreign_keys("linkedin_posts")
                },
                {
                    (("user_id",), ("id",), ("CASCADE",)),
                    (("connection_id",), ("id",), ("SET NULL",)),
                },
            )
            with engine.connect() as connection:
                for table in (
                    "users",
                    "linkedin_connections",
                    "linkedin_posts",
                ):
                    create_statement = connection.execute(
                        text(
                            "SELECT sql FROM sqlite_master "
                            "WHERE type = 'table' AND name = :table"
                        ),
                        {"table": table},
                    ).scalar_one()
                    self.assertIn("AUTOINCREMENT", create_statement)
                self.assertEqual(
                    connection.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar_one(),
                    HEAD_REVISION,
                )
        finally:
            engine.dispose()

        command.check(self.alembic_config())

    def test_programmatic_stamp_requires_backup_confirmation_and_matching_schema(
        self,
    ):
        self.initialize_unversioned_baseline()

        config = self.alembic_config()
        with self.assertRaisesRegex(RuntimeError, "Stamping requires"):
            command.stamp(config, BASELINE_REVISION)

        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            self.assertNotIn("alembic_version", inspect(engine).get_table_names())
        finally:
            engine.dispose()

        self.create_consistent_backup()
        with patch.dict(
            os.environ,
            {
                "BASELINE_STAMP_BACKUP": str(self.backup_path),
                "CONFIRM_BASELINE_STAMP": "YES_STAMP_VERIFIED_BASELINE",
            },
        ):
            command.stamp(config, BASELINE_REVISION)

        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            with engine.connect() as connection:
                self.assertEqual(
                    connection.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar_one(),
                    BASELINE_REVISION,
                )
        finally:
            engine.dispose()

        command.upgrade(config, "head")
        self.assertEqual(inspect_migration_target(), VERSIONED_MATCH)

    def test_failed_submission_upgrade_rolls_back_schema_changes(self):
        config = self.alembic_config()
        ownership_revision = "0002_connection_ownership"
        command.upgrade(config, ownership_revision)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                "CREATE INDEX uq_linkedin_posts_user_submission ON users (created_at)"
            )

        with self.assertRaisesRegex(OperationalError, "index .* already exists"):
            command.upgrade(config, "head")

        with closing(sqlite3.connect(self.database_path)) as connection:
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(linkedin_posts)")
            }
            self.assertNotIn("submission_id", columns)
            self.assertNotIn("submission_connection_id", columns)
            revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            self.assertEqual(revision, (ownership_revision,))

    def test_mismatched_backup_schema_blocks_stamp(self):
        self.initialize_unversioned_baseline()

        engine = create_engine("sqlite:///" + self.backup_path.as_posix())
        try:
            with engine.begin() as connection:
                connection.execute(
                    text("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
                )
        finally:
            engine.dispose()

        config = self.alembic_config()
        with patch.dict(
            os.environ,
            {
                "BASELINE_STAMP_BACKUP": str(self.backup_path),
                "CONFIRM_BASELINE_STAMP": "YES_STAMP_VERIFIED_BASELINE",
            },
        ):
            with self.assertRaisesRegex(RuntimeError, "backup schema"):
                command.stamp(config, BASELINE_REVISION)

    def test_mismatched_live_schema_blocks_stamp(self):
        self.initialize_unversioned_baseline()
        self.create_consistent_backup()

        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            with engine.begin() as connection:
                connection.execute(
                    text("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
                )
        finally:
            engine.dispose()

        config = self.alembic_config()
        with patch.dict(
            os.environ,
            {
                "BASELINE_STAMP_BACKUP": str(self.backup_path),
                "CONFIRM_BASELINE_STAMP": "YES_STAMP_VERIFIED_BASELINE",
            },
        ):
            with self.assertRaisesRegex(RuntimeError, "database schema"):
                command.stamp(config, BASELINE_REVISION)

    def test_programmatic_upgrade_rejects_existing_unversioned_database_unchanged(
        self,
    ):
        self.initialize_unversioned_baseline()
        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            tables_before = set(inspect(engine).get_table_names())
        finally:
            engine.dispose()

        with self.assertRaisesRegex(RuntimeError, "non-empty unversioned"):
            command.upgrade(self.alembic_config(), "head")

        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            self.assertEqual(set(inspect(engine).get_table_names()), tables_before)
        finally:
            engine.dispose()

    def test_cli_upgrade_rejects_existing_unversioned_database_unchanged(self):
        self.initialize_unversioned_baseline()

        environment = os.environ.copy()
        environment["MIGRATION_DATABASE_PATH"] = str(self.database_path)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "upgrade",
                "head",
            ],
            cwd=PROJECT_DIRECTORY,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("non-empty unversioned", result.stderr)
        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            self.assertEqual(
                set(inspect(engine).get_table_names()),
                {"users", "linkedin_connections", "linkedin_posts"},
            )
        finally:
            engine.dispose()

    def test_migration_path_must_be_explicit(self):
        app_database_path = self.directory / "app-default.sqlite3"
        environment = {"DATABASE_PATH": str(app_database_path)}
        with patch.dict(os.environ, environment):
            os.environ.pop("MIGRATION_DATABASE_PATH", None)
            with self.assertRaisesRegex(
                RuntimeError,
                "MIGRATION_DATABASE_PATH explicitly",
            ):
                command.upgrade(self.alembic_config(), "head")
        self.assertFalse(app_database_path.exists())

    def test_read_only_verifier_distinguishes_database_states(self):
        empty_path = self.directory / "empty.sqlite3"
        empty_connection = sqlite3.connect(str(empty_path))
        empty_connection.close()
        with patch.dict(os.environ, {"MIGRATION_DATABASE_PATH": str(empty_path)}):
            self.assertEqual(inspect_migration_target(), EMPTY_DATABASE)
        engine = create_engine("sqlite:///" + empty_path.as_posix())
        try:
            self.assertEqual(inspect(engine).get_table_names(), [])
        finally:
            engine.dispose()

        self.initialize_unversioned_baseline()
        with patch.dict(
            os.environ,
            {"MIGRATION_DATABASE_PATH": str(self.database_path)},
        ):
            self.assertEqual(inspect_migration_target(), UNVERSIONED_MATCH)
        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            self.assertEqual(
                set(inspect(engine).get_table_names()),
                {"users", "linkedin_connections", "linkedin_posts"},
            )
        finally:
            engine.dispose()

        versioned_path = self.directory / "versioned.sqlite3"
        with patch.dict(
            os.environ,
            {"MIGRATION_DATABASE_PATH": str(versioned_path)},
        ):
            command.upgrade(self.alembic_config(), "head")
        with patch.dict(
            os.environ,
            {"MIGRATION_DATABASE_PATH": str(versioned_path)},
        ):
            self.assertEqual(inspect_migration_target(), VERSIONED_MATCH)

    def test_empty_alembic_version_table_is_not_reported_as_versioned(self):
        self.initialize_unversioned_baseline()
        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE alembic_version "
                        "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
                    )
                )
        finally:
            engine.dispose()

        with patch.dict(
            os.environ,
            {"MIGRATION_DATABASE_PATH": str(self.database_path)},
        ):
            self.assertEqual(inspect_migration_target(), UNVERSIONED_MATCH)

    def test_alembic_cli_stamp_requires_explicit_backup_confirmation(self):
        self.initialize_unversioned_baseline()

        environment = os.environ.copy()
        environment["MIGRATION_DATABASE_PATH"] = str(self.database_path)
        environment.pop("BASELINE_STAMP_BACKUP", None)
        environment.pop("CONFIRM_BASELINE_STAMP", None)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "stamp",
                BASELINE_REVISION,
            ],
            cwd=PROJECT_DIRECTORY,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Stamping requires", result.stderr)
        engine = create_engine("sqlite:///" + self.database_path.as_posix())
        try:
            self.assertNotIn("alembic_version", inspect(engine).get_table_names())
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
