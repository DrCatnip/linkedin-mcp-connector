"""Read-only billing reconciliation totals for a machine operator."""

import argparse
import json
from contextlib import closing
from pathlib import Path
import sqlite3

from database import get_connection
from config import postgres_url


def totals(connection):
    groups = (
        ("subscriptions", "SELECT plan, state, COUNT(*) AS count FROM billing_subscriptions GROUP BY plan, state"),
        ("webhooks", "SELECT result, COUNT(*) AS count FROM billing_webhook_events GROUP BY result"),
        ("payments", "SELECT currency, COUNT(*) AS count FROM billing_payments GROUP BY currency"),
    )
    return {name: [dict(row) for row in connection.execute(sql).fetchall()] for name, sql in groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--sqlite", type=Path, help="Explicit path to an existing SQLite database")
    target.add_argument("--postgres", action="store_true", help="Use the explicitly exported DATABASE_URL")
    args = parser.parse_args()
    if args.postgres:
        postgres_url(required=True)
        with get_connection() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            result = totals(connection)
    else:
        if not args.sqlite.is_absolute() or not args.sqlite.is_file():
            parser.error("Set an absolute path to an existing SQLite database.")
        with closing(sqlite3.connect(args.sqlite.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            result = totals(connection)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
