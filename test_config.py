import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet

from config import (
    DEFAULT_DATABASE_PATH,
    PROJECT_DIRECTORY,
    ConfigurationError,
    load_config,
    resolve_database_path,
)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.environ = {
            "APP_ENV": "development",
            "FLASK_SECRET_KEY": "test-flask-secret-key-only",
            "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        }

    def test_development_session_security_defaults(self):
        config = load_config(self.environ)

        self.assertTrue(config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(config["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertFalse(config["SESSION_COOKIE_SECURE"])
        self.assertEqual(
            config["PERMANENT_SESSION_LIFETIME"],
            timedelta(hours=12),
        )

    def test_database_path_defaults_to_stable_project_location(self):
        config = load_config(self.environ)

        self.assertEqual(config["DATABASE_PATH"], DEFAULT_DATABASE_PATH)
        self.assertEqual(
            DEFAULT_DATABASE_PATH,
            (PROJECT_DIRECTORY / "saas_connections.db").resolve(),
        )

    def test_custom_sqlite_path_is_resolved(self):
        with TemporaryDirectory() as temp_dir:
            custom_path = Path(temp_dir) / "custom.sqlite3"
            self.environ["DATABASE_PATH"] = str(custom_path)

            self.assertEqual(
                load_config(self.environ)["DATABASE_PATH"],
                custom_path.resolve(),
            )

        self.environ["DATABASE_PATH"] = "data/custom.sqlite3"
        self.assertEqual(
            load_config(self.environ)["DATABASE_PATH"],
            (PROJECT_DIRECTORY / "data" / "custom.sqlite3").resolve(),
        )

    def test_database_url_and_empty_path_are_rejected_safely(self):
        for invalid_path in (
            "postgresql://db.example.test/app",
            "postgresql:db.example.test/app",
            "sqlite:///local.db",
            "file:local.db?mode=ro",
            "",
        ):
            with self.subTest(path_type=invalid_path.split(":")[0] or "empty"):
                self.environ["DATABASE_PATH"] = invalid_path
                with self.assertRaises(ConfigurationError) as raised:
                    load_config(self.environ)
                if invalid_path:
                    self.assertNotIn(invalid_path, str(raised.exception))

    def test_session_lifetime_is_configurable_and_bounded(self):
        self.environ["SESSION_LIFETIME_HOURS"] = "6"
        self.assertEqual(
            load_config(self.environ)["PERMANENT_SESSION_LIFETIME"],
            timedelta(hours=6),
        )

        self.environ["SESSION_LIFETIME_HOURS"] = "0"
        with self.assertRaises(ConfigurationError):
            load_config(self.environ)

    def test_missing_required_secrets_fail_safely(self):
        with self.assertRaises(ConfigurationError) as raised:
            load_config({"APP_ENV": "development"})

        message = str(raised.exception)
        self.assertIn("FLASK_SECRET_KEY", message)
        self.assertIn("TOKEN_ENCRYPTION_KEY", message)
        self.assertNotIn("test-flask-secret-key-only", message)

    def test_invalid_fernet_key_fails_without_echoing_value(self):
        invalid_key = "not-a-fernet-key"
        self.environ["TOKEN_ENCRYPTION_KEY"] = invalid_key

        with self.assertRaises(ConfigurationError) as raised:
            load_config(self.environ)

        self.assertNotIn(invalid_key, str(raised.exception))

    def test_production_requires_linkedin_credentials_and_https_redirect(self):
        self.environ.update(
            {
                "APP_ENV": "production",
                "FLASK_SECRET_KEY": "p" * 40,
            }
        )
        with self.assertRaises(ConfigurationError) as raised:
            load_config(self.environ)

        self.assertIn("LINKEDIN_CLIENT_ID", str(raised.exception))
        self.assertIn("LINKEDIN_CLIENT_SECRET", str(raised.exception))
        self.assertIn("LINKEDIN_REDIRECT_URI", str(raised.exception))

        self.environ.update(
            {
                "LINKEDIN_CLIENT_ID": "test-client-id",
                "LINKEDIN_CLIENT_SECRET": "test-client-secret",
                "LINKEDIN_REDIRECT_URI": "http://example.test/redirect",
            }
        )
        with self.assertRaises(ConfigurationError):
            load_config(self.environ)

    def test_production_uses_secure_cookie_and_validates_configuration(self):
        self.environ.update(
            {
                "APP_ENV": "production",
                "FLASK_SECRET_KEY": "p" * 40,
                "LINKEDIN_CLIENT_ID": "test-client-id",
                "LINKEDIN_CLIENT_SECRET": "test-client-secret",
                "LINKEDIN_REDIRECT_URI": "https://example.test/redirect",
                "SESSION_LIFETIME_HOURS": "8",
            }
        )

        config = load_config(self.environ)

        self.assertTrue(config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(config["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertTrue(config["SESSION_COOKIE_SECURE"])
        self.assertEqual(
            config["PERMANENT_SESSION_LIFETIME"],
            timedelta(hours=8),
        )
        self.assertNotIn("TOKEN_ENCRYPTION_KEY", config)


if __name__ == "__main__":
    unittest.main()
