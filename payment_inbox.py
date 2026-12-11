"""Durable verified webhook acceptance and bounded, retryable reconciliation."""

import json
import logging
from collections.abc import Mapping
from time import time
from uuid import uuid4

import billing
import entitlements
from database import DATABASE_ERRORS, is_postgres
from operational_health import log_event
from payment_provider import ProviderError
from saas_db import get_connection

LOG = logging.getLogger(__name__)
MAX_ATTEMPTS = 8
FIELDS = {
    "subscription": ("id", "plan_id", "quantity", "customer_id", "current_start", "current_end"),
    "payment": ("id", "status", "amount", "currency", "customer_id"),
    "refund": ("id", "payment_id", "amount", "currency"),
    "dispute": ("id", "payment_id", "amount", "currency"),
}


def _minimal(event):
    payload = {}
    for name, fields in FIELDS.items():
        original = billing._entity(event["payload"], name)
        entity = {key: original[key] for key in fields if key in original
                  and (original[key] is None or type(original[key]) is int
                       or isinstance(original[key], str) and len(original[key]) <= 128)}
        if name == "subscription":
            notes = original.get("notes")
            reference = notes.get("app_checkout") if isinstance(notes, Mapping) else None
            if isinstance(reference, str) and len(reference) == 32:
                entity["notes"] = {"app_checkout": reference}
        payload[name] = {"entity": entity}
    return {**{key: event[key] for key in ("event", "created_at", "account_id")}, "payload": payload}


def accept(raw, signature, event_id, provider):
    event, body_hash = billing.verify_webhook(raw, signature, event_id, provider)
    if event["event"] not in billing.EVENTS and event["event"] not in billing.FINANCIAL_REVIEW:
        return
    event = _minimal(event)
    reference = billing._entity(event["payload"], "subscription").get("notes", {}).get("app_checkout")
    timestamp = int(time())
    with get_connection() as db:
        if is_postgres(db):
            db.execute("SET LOCAL statement_timeout = '1800ms'")
            db.execute("SET LOCAL lock_timeout = '1000ms'")
        else:
            db.execute("PRAGMA busy_timeout = 1200")
            db.execute("BEGIN IMMEDIATE")
        if reference and is_postgres(db):
            checkout = db.execute("SELECT user_id FROM billing_subscriptions WHERE id = ?", (reference,)).fetchone()
            if checkout is not None:
                entitlements.lock_user(db, checkout["user_id"])
        receipt = db.execute("SELECT body_hash FROM billing_webhook_events WHERE event_id = ?", (event_id,)).fetchone()
        if receipt is not None:
            if receipt["body_hash"] != body_hash:
                raise billing.BillingError("Webhook identifier does not match the original receipt.")
            return
        cursor = db.execute("""INSERT INTO payment_event_inbox
                               (event_id,body_hash,event_data,checkout_ref,state,attempts,available_at,created_at)
                               VALUES (?,?,?,?,'pending',0,?,?) ON CONFLICT DO NOTHING""",
                            (event_id, body_hash, json.dumps(event), reference, timestamp, timestamp))
        if not cursor.rowcount:
            stored = db.execute("SELECT body_hash FROM payment_event_inbox WHERE event_id = ?", (event_id,)).fetchone()
            if stored is not None and stored["body_hash"] != body_hash:
                raise billing.BillingError("Webhook identifier does not match the original receipt.")


def process_one(provider, *, clock=time):
    timestamp = int(clock())
    lease = uuid4().hex
    with get_connection() as db:
        db.execute("""UPDATE payment_event_inbox SET state = 'review', lease = NULL
                      WHERE event_id IN (
                          SELECT event_id FROM payment_event_inbox WHERE state = 'processing'
                          AND available_at <= ? AND attempts >= ? LIMIT 25)
                      AND state = 'processing' AND available_at <= ? AND attempts >= ?""",
                   (timestamp, MAX_ATTEMPTS, timestamp, MAX_ATTEMPTS))
        row = db.execute("""UPDATE payment_event_inbox SET state = 'processing', attempts = attempts + 1,
                           available_at = ?, lease = ? WHERE event_id = (
                               SELECT event_id FROM payment_event_inbox WHERE state IN ('pending','processing')
                               AND available_at <= ? AND attempts < ? ORDER BY available_at, event_id LIMIT 1)
                           AND state IN ('pending','processing') AND available_at <= ? AND attempts < ?
                           RETURNING event_id, body_hash, event_data, attempts""",
                         (timestamp + 120, lease, timestamp, MAX_ATTEMPTS, timestamp, MAX_ATTEMPTS)).fetchone()
    if row is None:
        return False
    try:
        event = json.loads(row["event_data"])
        result = billing.process_verified_event(event, row["event_id"], row["body_hash"], provider)
        state = "review" if result == "ignored" and event["event"] == billing.CHARGED else "done"
    except billing.BillingError:
        state = "review"
    except (ProviderError, *DATABASE_ERRORS):
        state = "pending" if row["attempts"] < MAX_ATTEMPTS else "review"
    if state != "done":
        log_event(LOG, logging.WARNING, "payment_webhook_processing", state=state)
    available = timestamp + min(3600, 15 * 2 ** min(8, row["attempts"]))
    with get_connection() as db:
        db.execute("""UPDATE payment_event_inbox SET state = ?, available_at = ?, lease = NULL,
                      event_data = CASE WHEN ? = 'done' THEN NULL ELSE event_data END,
                      checkout_ref = CASE WHEN ? = 'done' THEN NULL ELSE checkout_ref END
                      WHERE event_id = ? AND lease = ?""",
                   (state, available, state, state, row["event_id"], lease))
    return True
