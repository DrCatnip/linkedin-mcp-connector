"""Run SQLite or disposable PostgreSQL tests with LinkedIn traffic blocked."""

import argparse
import logging
import os
from pathlib import Path
import socket
import sqlite3
import sqlite3.dbapi2
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import requests


def reject_network(*args, **kwargs):
    raise AssertionError("Unexpected outbound Python socket or HTTP request")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--postgres", action="store_true", help="Require the disposable PostgreSQL service.")
    mode.add_argument("--demo-mcp", action="store_true", help="Run only the isolated remote MCP demonstration.")
    mode.add_argument("--demo-billing", action="store_true", help="Run the isolated commercial workflow demonstration.")
    mode.add_argument("--demo-launch", action="store_true", help="Run the isolated launch-readiness demonstration.")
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
        connect_socket = socket.socket.connect
        socket_pair = socket.socketpair
        pair_context = threading.local()

        def guarded_socket_pair(*args, **kwargs):
            # CPython's Windows asyncio wakeup pair uses a private, freshly bound loopback listener.
            pair_context.active = sys.platform == "win32"
            try:
                return socket_pair(*args, **kwargs)
            finally:
                pair_context.active = False

        def guarded_socket_connect(sock, address):
            if (getattr(pair_context, "active", False) and isinstance(address, tuple)
                and address[0] in ("127.0.0.1", "::1")):
                return connect_socket(sock, address)
            return reject_network()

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
            "BILLING_MODE": "disabled",
            "BILLING_PLANS_JSON": "{}",
            "PUBLIC_REGISTRATION": "true",
            "PUBLIC_INDEXING": "false",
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
            patch.object(socket, "socketpair", guarded_socket_pair),
            patch.object(socket.socket, "connect", guarded_socket_connect),
            patch.object(sqlite3, "connect", guarded_sqlite),
            patch.object(sqlite3.dbapi2, "connect", guarded_sqlite),
        ):
            loader = unittest.defaultTestLoader
            if args.postgres:
                suite = loader.loadTestsFromName("postgres_integration")
            elif args.demo_mcp:
                suite = loader.loadTestsFromName("test_remote_mcp")
            elif args.demo_billing:
                suite = loader.loadTestsFromName(
                    "test_remote_mcp.RemoteMCPTests.test_commercial_demo_shared_limit_verified_upgrade_and_cancellation"
                )
            elif args.demo_launch:
                suite = loader.loadTestsFromName("test_remote_mcp.RemoteMCPTests.test_local_launch_demo")
            else:
                suite = loader.discover(".")
            result = unittest.TextTestRunner(verbosity=1).run(suite)
            failed, errors, skipped = len(result.failures), len(result.errors), len(result.skipped)
            print(f"Passed {result.testsRun - failed - errors - skipped}, failed {failed}, errors {errors}, skipped {skipped}.")
            return 0 if result.wasSuccessful() and not skipped and result.testsRun else 1


if __name__ == "__main__":
    raise SystemExit(main())
