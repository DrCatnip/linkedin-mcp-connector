import logging
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from flask import Flask, session

from config import ConfigurationError, load_config, postgres_url, web_server_settings
from database import is_postgres
from operational_health import worker_is_healthy, write_heartbeat
import publish_worker
import saas_db
from test_web_app import web_app
from wsgi import configure_production, create_app


class ProductionConfigurationTests(unittest.TestCase):
    def test_url_normalizes_driver_and_defaults_to_certificate_verification(self):
        url = postgres_url({"DATABASE_URL": "postgres://synthetic:pw@pg.example.test/publisher"})
        self.assertEqual(url.drivername, "postgresql+psycopg")
        self.assertEqual(url.query["sslmode"], "verify-full")
        self.assertNotIn(":pw@", str(url))
        self.assertIsNone(postgres_url({}))

    def test_url_rejects_insecure_remote_and_unexpected_driver_options(self):
        for address in (
            "sqlite:///publisher.db",
            "postgresql://synthetic:pw@pg.example.test/publisher?sslmode=require",
            "postgresql://synthetic:pw@pg.example.test/publisher?sslmode=disable",
            "postgresql://synthetic:pw@pg.example.test/publisher?hostaddr=127.0.0.1",
            "postgresql://synthetic:pw@pg.example.test/publisher?sslmode=verify-full&sslmode=disable",
        ):
            with self.subTest(address=address), self.assertRaises(ConfigurationError) as raised:
                postgres_url({"DATABASE_URL": address, "LOCAL_PRODUCTION_SIMULATION": "1"})
            self.assertNotIn("synthetic", str(raised.exception))

    def test_plaintext_loopback_needs_explicit_simulation(self):
        values = {"DATABASE_URL": "postgresql://synthetic:pw@db/publisher?sslmode=disable"}
        with self.assertRaisesRegex(ConfigurationError, "verify-full"):
            postgres_url(values)
        values["LOCAL_PRODUCTION_SIMULATION"] = "1"
        self.assertEqual(postgres_url(values).query["sslmode"], "disable")

    def test_postgresql_configuration_takes_precedence_over_sqlite_path(self):
        settings = load_config({
            "FLASK_SECRET_KEY": "test-session",
            "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "DATABASE_PATH": "ignored",
            "DATABASE_URL": "postgresql://synthetic:pw@localhost/publisher",
        })
        self.assertEqual(settings["DATABASE_BACKEND"], "postgresql")
        self.assertIsNone(settings["DATABASE_PATH"])
        self.assertNotIn("DATABASE_URL", settings)
        with TemporaryDirectory() as directory, patch.dict(
            os.environ, {"DATABASE_URL": "", "DATABASE_PATH": str(Path(directory) / "test.sqlite3")}
        ), saas_db.get_connection() as connection:
            self.assertFalse(is_postgres(connection))

    def test_gunicorn_accepts_exact_proxies_and_rejects_wildcard(self):
        settings = web_server_settings({
            "WEB_HOST": "0.0.0.0", "WEB_PORT": "8811", "WEB_TRUSTED_PROXIES": "192.0.2.10, ::1",
        })
        self.assertEqual(settings["bind"], "0.0.0.0:8811")
        self.assertEqual(settings["forwarded_allow_ips"], "192.0.2.10,::1")
        for value in ("*", "0.0.0.0", "192.0.2.0/24"):
            with self.assertRaises(ConfigurationError):
                web_server_settings({"WEB_TRUSTED_PROXIES": value})

    def test_production_requires_postgres_before_importing_wsgi_app(self):
        config = {
            "APP_ENV": "production",
            "FLASK_SECRET_KEY": "synthetic-long-production-session-secret",
            "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "LINKEDIN_CLIENT_ID": "synthetic-id",
            "LINKEDIN_CLIENT_SECRET": "synthetic-secret",
            "LINKEDIN_REDIRECT_URI": "https://publisher.example.test/redirect",
            "DATABASE_URL": "",
        }
        with patch.dict(os.environ, config), self.assertRaisesRegex(ConfigurationError, "required"):
            create_app()

    def test_production_https_hosts_secure_cookie_and_sanitized_errors(self):
        flask_app = Flask(__name__)

        @flask_app.get("/")
        def index():
            session["sample"] = True
            return "ok"

        @flask_app.get("/failure")
        def failure():
            raise sqlite3.OperationalError("synthetic private database details")

        settings = {
            "LINKEDIN_REDIRECT_URI": "https://publisher.example.test/redirect",
            "SECRET_KEY": "synthetic-secret",
            "SESSION_COOKIE_SECURE": True,
        }
        configure_production(flask_app, settings)
        client = flask_app.test_client()
        local_http = client.get("/", base_url="http://publisher.example.test",
                                headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(local_http.json, {"error": "https_required"})
        self.assertEqual(client.get("/", base_url="https://untrusted.example.test").status_code, 400)
        https = client.get("/", base_url="https://publisher.example.test")
        self.assertIn("Secure", https.headers["Set-Cookie"])
        self.assertIn("max-age", https.headers["Strict-Transport-Security"])
        with self.assertLogs(flask_app.logger, logging.WARNING) as logs:
            response = client.get("/failure", base_url="https://publisher.example.test")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private database", str(response.json) + str(logs.output))


class OperationalHealthTests(unittest.TestCase):
    def test_readiness_requires_migrated_database_and_liveness_does_not(self):
        with TemporaryDirectory() as directory:
            database = Path(directory) / "health.sqlite3"
            with patch.dict(os.environ, {
                "DATABASE_URL": "", "DATABASE_PATH": str(database), "MIGRATION_DATABASE_PATH": str(database),
            }):
                client = web_app.app.test_client()
                self.assertEqual(client.get("/health/live").json, {"status": "ok"})
                self.assertEqual(client.get("/health/ready").status_code, 503)
                self.assertFalse(database.exists())
                command.upgrade(Config("alembic.ini"), "head")
                self.assertEqual(client.get("/health/ready").json, {"status": "ready"})
                with patch.object(web_app, "check_database_readiness", side_effect=sqlite3.OperationalError("private")):
                    unavailable = client.get("/health/ready")
                self.assertEqual(unavailable.status_code, 503)
                self.assertEqual(unavailable.json, {"status": "unavailable"})

    def test_worker_health_check_detects_missing_fresh_and_stalled_heartbeats(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "worker-health"
            with patch.dict(os.environ, {"WORKER_HEARTBEAT_PATH": str(path)}):
                self.assertEqual(publish_worker.main(["--healthcheck"]), 1)
                stop = Event()

                def complete_loop():
                    stop.set()
                    return True

                with patch.object(publish_worker, "process_one", side_effect=complete_loop):
                    self.assertEqual(publish_worker.run_worker(stop, 1, heartbeat=path), 0)
                self.assertEqual(publish_worker.main(["--healthcheck"]), 0)
                with patch("operational_health.time.time", return_value=100):
                    write_heartbeat(path)
                with patch("operational_health.time.time", return_value=521):
                    self.assertFalse(worker_is_healthy(path, 420))
