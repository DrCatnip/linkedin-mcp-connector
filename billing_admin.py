"""Read-only billing reconciliation totals for a machine operator."""

import argparse
import csv
import json
import re
from contextlib import closing
from pathlib import Path
import sqlite3

from database import get_connection
from config import postgres_url
from payment_provider import identifier


def totals(connection):
    groups = (
        ("subscriptions", "SELECT plan, state, COUNT(*) AS count FROM billing_subscriptions GROUP BY plan, state"),
        ("webhooks", "SELECT result, COUNT(*) AS count FROM billing_webhook_events GROUP BY result"),
        ("payments", "SELECT currency, COUNT(*) AS count FROM billing_payments GROUP BY currency"),
        ("event_queue", "SELECT state, COUNT(*) AS count FROM payment_event_inbox GROUP BY state"),
        ("financial_review", "SELECT event_type, COUNT(*) AS count FROM financial_review_events GROUP BY event_type"),
        ("retained_payments", "SELECT currency, COUNT(*) AS count FROM retained_financial_records GROUP BY currency"),
    )
    return {name: [dict(row) for row in connection.execute(sql).fetchall()] for name, sql in groups}


def review_items(connection):
    return {
        "notices": [dict(row) for row in connection.execute(
            """SELECT event_id, event_type, payment_ref, provider_ref, amount_minor, currency, received_at
               FROM financial_review_events ORDER BY received_at DESC LIMIT 100""").fetchall()],
        "processing_exceptions": [dict(row) for row in connection.execute(
            """SELECT event_id, state, attempts, created_at FROM payment_event_inbox
               WHERE state = 'review' ORDER BY created_at DESC LIMIT 100""").fetchall()],
        "charge_exceptions": [dict(row) for row in connection.execute(
            """SELECT event_id, result, received_at FROM billing_webhook_events
               WHERE result IN ('rejected_terms', 'review_terminal_charge', 'review_overlapping_charge')
               ORDER BY received_at DESC LIMIT 100""").fetchall()],
    }


def statement_comparison(connection, path):
    if not path.is_file() or path.stat().st_size > 10_000_000:
        raise ValueError("Choose an existing statement no larger than 10 MB.")
    stated = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["payment_id", "amount_minor", "currency"]:
            raise ValueError("Use the minimized statement columns payment_id, amount_minor, currency.")
        for row in reader:
            reference, amount, currency = row["payment_id"], row["amount_minor"], row["currency"]
            if (not identifier(reference, "pay_") or reference in stated or None in row
                or not re.fullmatch(r"[0-9]{1,13}", amount or "")
                or not re.fullmatch(r"[A-Z]{3}", currency or "")):
                raise ValueError("The statement contains an invalid or repeated payment row.")
            stated[reference] = (int(amount), currency)
    local = {row["payment_id"]: (row["amount_minor"], row["currency"]) for row in connection.execute(
        """SELECT payment_id, amount_minor, currency FROM billing_payments
           UNION SELECT payment_id, amount_minor, currency FROM retained_financial_records""").fetchall()}
    mismatched = sorted(ref for ref in local.keys() & stated.keys() if local[ref] != stated[ref])
    return {"in_statement_only": sorted(stated.keys() - local.keys()),
            "in_local_ledger_only": sorted(local.keys() - stated.keys()), "amount_or_currency_mismatches": mismatched}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--sqlite", type=Path, help="Explicit path to an existing SQLite database")
    target.add_argument("--postgres", action="store_true", help="Use the explicitly exported DATABASE_URL")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--review", action="store_true", help="Include limited provider references for reconciliation")
    mode.add_argument("--statement", type=Path, help="Compare a complete minimized CSV of captured payments")
    args = parser.parse_args()

    def read(connection):
        if args.statement:
            try:
                return statement_comparison(connection, args.statement)
            except (OSError, ValueError, csv.Error) as error:
                if isinstance(error, ValueError) and not isinstance(error, UnicodeError):
                    parser.error(str(error))
                parser.error("Could not read the minimized statement.")
        return review_items(connection) if args.review else totals(connection)

    if args.postgres:
        postgres_url(required=True)
        with get_connection() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            result = read(connection)
    else:
        if not args.sqlite.is_absolute() or not args.sqlite.is_file():
            parser.error("Set an absolute path to an existing SQLite database.")
        with closing(sqlite3.connect(args.sqlite.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            result = read(connection)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
