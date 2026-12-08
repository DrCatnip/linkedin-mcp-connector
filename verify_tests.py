"""Run SQLite or disposable PostgreSQL tests with LinkedIn traffic blocked."""

import argparse
import logging
import os
from pathlib import Path
import socket
import sqlite3
import sqlite3.dbapi2
import tempfile
import unittest
from unittest.mock import patch

import requests


def reject_network(*args, **kwargs):
    raise AssertionError("Unexpected outbound Python socket or HTTP request")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres", action="store_true", help="Require the disposable PostgreSQL service.")
    args = parser.parse_args()
    logging.disable(logging.INFO)

    paths = [*Path(".").glob("*.py"), *Path("migrations").rglob("*.py"),
             *Path("postgres_migrations").rglob("*.py")]
    for path in paths:
        compile(path.read_bytes(), str(path), "exec")
    print(f"Syntax checked {len(paths)} Python files.", flush=True)

    with tempfile.TemporaryDirectory(prefix="linkedin-tests-") as directory:
        root = Path(directory).resolve()
        real_connect = sqlite3.dbapi2.connect

        def guarded_sqlite(database, *args, **kwargs):
            path = os.fsdecode(database)
            if path.startswith("file:"):
                path = path.removeprefix("file:").partition("?")[0]
            if path != ":memory:" and not Path(path).resolve().is_relative_to(root):
                raise AssertionError("SQLite test database must be in the temporary test directory.")
            return real_connect(database, *args, **kwargs)

        environment = {
            "APP_ENV": "development",
            "DATABASE_URL": "",
            "MIGRATION_DATABASE_URL": "",
            "DATABASE_PATH": str(root / "fallback.sqlite3"),
            "MIGRATION_DATABASE_PATH": str(root / "migration.sqlite3"),
            "BASELINE_STAMP_BACKUP": "",
            "CONFIRM_BASELINE_STAMP": "",
            "LINKEDIN_CLIENT_ID": "synthetic-client",
            "LINKEDIN_CLIENT_SECRET": "synthetic-secret",
            "LINKEDIN_REDIRECT_URI": "http://127.0.0.1:3000/redirect",
            "SESSION_LIFETIME_HOURS": "12",
            "PUBLISH_WORKER_POLL_SECONDS": "5",
            "WORKER_HEARTBEAT_MAX_AGE_SECONDS": "420",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHON_DOTENV_DISABLED": "1",
        }
        with (
            patch.dict(os.environ, environment),
            patch.object(tempfile, "tempdir", str(root)),
            patch("dotenv.load_dotenv", return_value=False),
            patch.object(requests.sessions.Session, "request", side_effect=reject_network),
            patch.object(socket.socket, "connect", side_effect=reject_network),
            patch.object(sqlite3, "connect", guarded_sqlite),
            patch.object(sqlite3.dbapi2, "connect", guarded_sqlite),
        ):
            loader = unittest.defaultTestLoader
            suite = loader.loadTestsFromName("postgres_integration") if args.postgres else loader.discover(".")
            result = unittest.TextTestRunner(verbosity=1).run(suite)
            failed, errors, skipped = len(result.failures), len(result.errors), len(result.skipped)
            print(f"Passed {result.testsRun - failed - errors - skipped}, failed {failed}, errors {errors}, skipped {skipped}.")
            return 0 if result.wasSuccessful() and not skipped and result.testsRun else 1


if __name__ == "__main__":
    raise SystemExit(main())
