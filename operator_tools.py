"""Local read-only operational report and private account provisioning."""

import argparse
from getpass import getpass
import json
from pathlib import Path
from shutil import disk_usage
from time import time

from werkzeug.security import generate_password_hash

from billing_admin import totals
from database import DATABASE_ERRORS, is_postgres
from operational_health import worker_health_max_age, worker_health_path, worker_is_healthy
from saas_db import check_database_readiness, create_user, get_connection
from security_controls import AUTH_METHOD, password_valid


def report(*, disk=Path.cwd(), backup=None, clock=time):
    space = disk_usage(disk)
    output = {
        "disk": {"total_bytes": space.total, "free_bytes": space.free},
        "worker_heartbeat": worker_is_healthy(worker_health_path(), worker_health_max_age()),
        "database_ready": False,
    }
    if backup is not None:
        output["backup"] = {"present": backup.is_file()}
        if output["backup"]["present"]:
            status = backup.stat()
            output["backup"].update(age_seconds=max(0, int(clock() - status.st_mtime)), bytes=status.st_size)
    try:
        check_database_readiness()
        with get_connection() as db:
            if is_postgres(db):
                db.execute("SET TRANSACTION READ ONLY")
            output["publishing"] = [dict(row) for row in db.execute(
                """SELECT status, COUNT(*) AS count FROM linkedin_posts
                   WHERE status IN ('failed','uncertain','publishing') GROUP BY status""").fetchall()]
            output["finance"] = totals(db)
            output["retention_due"] = db.execute(
                "SELECT COUNT(*) AS count FROM retained_financial_records WHERE retain_until <= ?", (int(clock()),)
            ).fetchone()["count"]
        output["database_ready"] = True
    except (*DATABASE_ERRORS, RuntimeError):
        pass
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status")
    status.add_argument("--disk", type=Path, default=Path.cwd())
    status.add_argument("--backup", type=Path)
    commands.add_parser("invite", help="Privately create an explicitly authorized account")
    args = parser.parse_args()
    if args.command == "status":
        output = report(disk=args.disk, backup=args.backup)
        print(json.dumps(output, sort_keys=True))
        return 0 if output["database_ready"] else 1
    email = input("Approved account email: ").strip().lower()
    password = getpass("Initial password (private input): ")
    if len(email) > 254 or email.count("@") != 1 or not password_valid(password):
        parser.error("Enter a valid address and a password of 12 to 128 characters.")
    if password != getpass("Confirm initial password: "):
        parser.error("The passwords did not match.")
    try:
        check_database_readiness()
        create_user(email, generate_password_hash(password, method=AUTH_METHOD))
    except (*DATABASE_ERRORS, RuntimeError):
        parser.error("Could not create the approved account.")
    print("Approved account created. The user should change the initial password.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
