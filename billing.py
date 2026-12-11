"""Subscription checkout, reconciliation, and idempotent provider events."""

import hashlib
import json
import re
from uuid import uuid4

import entitlements
from payment_provider import CheckoutNotStarted, ProviderError, hosted_checkout, identifier, same_subscription
from saas_db import get_connection

CHARGED = "subscription.charged"
TERMINAL = {"subscription.cancelled": "cancelled", "subscription.completed": "expired",
            "subscription.expired": "expired"}
FAILED = {"subscription.pending", "subscription.halted", "subscription.paused"}
OPENING = {"subscription.authenticated", "subscription.activated"}
EVENTS = {CHARGED} | TERMINAL.keys() | FAILED | OPENING
FINANCIAL_REVIEW = {"refund.created", "refund.processed", "refund.failed", "payment.dispute.created",
                    "payment.dispute.won", "payment.dispute.lost", "payment.dispute.closed",
                    "payment.dispute.under_review", "payment.dispute.action_required"}
DAY = 86400


class BillingError(ValueError):
    pass


def summary(user_id):
    with get_connection() as db:
        return entitlements.allowance(db, user_id, entitlements.timestamp())


def billing_details(user_id):
    with get_connection() as db:
        usage = entitlements.allowance(db, user_id, entitlements.timestamp())
        current = entitlements.subscription(db, user_id)
        payments = db.execute(
            """SELECT s.plan, p.payment_id, p.amount_minor, p.currency, p.received_at, p.period_end
               FROM billing_payments AS p JOIN billing_subscriptions AS s ON s.id = p.subscription_id
               WHERE s.user_id = ? ORDER BY p.received_at DESC LIMIT 50""", (user_id,),
        ).fetchall()
        return usage, current, payments


def start_checkout(user_id, plan_key, provider):
    if plan_key not in provider.price_ids:
        raise BillingError("Choose an available paid plan.")
    now = entitlements.timestamp()
    plan = entitlements.plans()[plan_key]
    provider_plan = provider.price_ids[plan_key]
    reference = uuid4().hex
    # Reserve the checkout before dispatch. An ambiguous provider response cannot authorize a second checkout.
    with get_connection() as db:
        entitlements.lock_user(db, user_id)
        db.execute(
            """UPDATE billing_subscriptions SET open_slot = NULL
               WHERE user_id = ? AND state IN ('cancelled', 'expired') AND paid_until <= ?""",
            (user_id, now),
        )
        current = db.execute("SELECT * FROM billing_subscriptions WHERE user_id = ? AND open_slot = 1",
                             (user_id,)).fetchone()
        if current is not None:
            if (current["state"] == "pending_payment" and current["plan"] == plan_key
                and current["checkout_url"] and now < current["created_at"] + DAY):
                return hosted_checkout(current["checkout_url"])
            raise BillingError("A subscription or pending checkout already exists. See Billing before starting another.")
        db.execute(
            """INSERT INTO billing_subscriptions
               (id, user_id, plan, state, open_slot, provider_plan, merchant_id, amount_minor, currency,
                plan_terms, created_at, paid_until, last_event_at, cancel_requested)
               VALUES (?, ?, ?, 'pending_payment', 1, ?, ?, ?, ?, ?, ?, 0, 0, 0)""",
            (reference, user_id, plan_key, provider_plan, provider.merchant,
             plan.price_minor, plan.currency, entitlements.freeze_plan(plan), now),
        )
    try:
        provider_id, link = provider.create_checkout(provider_plan, plan.price_minor, plan.currency, reference, now + DAY)
    except CheckoutNotStarted:
        with get_connection() as db:
            entitlements.lock_user(db, user_id)
            db.execute("""UPDATE billing_subscriptions SET state = 'expired', open_slot = NULL
                          WHERE id = ? AND user_id = ? AND provider_id IS NULL""", (reference, user_id))
        raise
    with get_connection() as db:
        entitlements.lock_user(db, user_id)
        updated = db.execute(
            """UPDATE billing_subscriptions SET provider_id = ?, checkout_url = ?
               WHERE id = ? AND user_id = ? AND (provider_id IS NULL OR provider_id = ?)""",
            (provider_id, link, reference, user_id, provider_id),
        )
        if updated.rowcount != 1:
            raise BillingError("Checkout could not be verified. Review Billing before retrying.")
    return link


def cancel_subscription(user_id, provider):
    with get_connection() as db:
        entitlements.lock_user(db, user_id)
        row = entitlements.subscription(db, user_id)
        if (row is None or row["merchant_id"] != provider.merchant or not row["provider_id"]
            or not row["open_slot"] or row["state"] in ("cancelled", "expired")):
            raise BillingError("No cancellable provider subscription was found.")
        if row["cancel_requested"]:
            return
        at_period_end = row["paid_until"] > entitlements.timestamp()
        db.execute("UPDATE billing_subscriptions SET cancel_requested = 1 WHERE id = ?", (row["id"],))
    result = provider.cancel(row["provider_id"], at_period_end=at_period_end)
    if not same_subscription(result, row["provider_plan"], row["id"]):
        raise ProviderError("Cancellation could not be verified.")


def _record_event(db, event_id, body_hash, event_type, result, now):
    return db.execute(
        """INSERT INTO billing_webhook_events (event_id, body_hash, event_type, result, received_at)
           VALUES (?, ?, ?, ?, ?) ON CONFLICT(event_id) DO NOTHING""",
        (event_id, body_hash, event_type, result, now),
    ).rowcount == 1


def _entity(payload, name):
    envelope = payload.get(name)
    if isinstance(envelope, dict) and isinstance(envelope.get("entity"), dict):
        return envelope["entity"]
    return {}


def _charge_terms(payment, entity, row, customer, event_at, now):
    start, end = entity.get("current_start"), entity.get("current_end")
    return (
        identifier(payment.get("id"), "pay_") and payment.get("status") == "captured"
        and type(payment.get("amount")) is int and payment["amount"] == row["amount_minor"]
        and payment.get("currency") == row["currency"] and payment.get("customer_id", customer) in (None, customer)
        and type(start) is int and type(end) is int and row["created_at"] <= event_at
        and 0 <= start <= min(event_at, now) + 300
        and 0 < end - start <= 32 * DAY and end <= now + 33 * DAY
    )


def _apply_charge(db, row, payment, entity, event_at, now):
    end = entity["current_end"]
    inserted = db.execute(
        """INSERT INTO billing_payments (payment_id, subscription_id, amount_minor, currency, received_at, period_end)
           VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
        (payment["id"], row["id"], payment["amount"], payment["currency"], event_at, end),
    )
    if inserted.rowcount != 1:
        return "duplicate_payment"
    if end <= row["paid_until"] or end <= now or row["open_slot"] is None:
        return "historical_payment"
    terminal = row["state"] in TERMINAL.values()
    if terminal and event_at >= row["last_event_at"]:
        return "review_terminal_charge"
    if entity["current_start"] < row["paid_until"]:
        return "review_overlapping_charge"
    state = "active" if event_at >= row["last_event_at"] and not terminal else row["state"]
    db.execute("UPDATE billing_subscriptions SET paid_until = ?, state = ?, last_event_at = ? WHERE id = ?",
               (end, state, max(event_at, row["last_event_at"]), row["id"]))
    return "payment_recorded"


def verify_webhook(raw, signature, event_id, provider):
    if not provider.verify_signature(raw, signature):
        raise BillingError("Invalid webhook signature.")
    if not isinstance(event_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", event_id) is None:
        raise BillingError("Invalid webhook identifier.")
    try:
        event = json.loads(raw)
        event_type, event_at, payload = event["event"], event["created_at"], event["payload"]
    except (ValueError, TypeError, KeyError, RecursionError):
        raise BillingError("Invalid webhook payload.") from None
    now = entitlements.timestamp()
    if (not isinstance(event_type, str) or len(event_type) > 80 or not isinstance(payload, dict)
        or type(event_at) is not int or not 0 < event_at <= now + 300 or event.get("account_id") != provider.merchant):
        raise BillingError("Invalid webhook payload.")
    return event, hashlib.sha256(raw).hexdigest()


def process_webhook(raw, signature, event_id, provider):
    event, body_hash = verify_webhook(raw, signature, event_id, provider)
    return process_verified_event(event, event_id, body_hash, provider)


def process_verified_event(event, event_id, body_hash, provider):
    now = entitlements.timestamp()
    event_type, event_at, payload = event["event"], event["created_at"], event["payload"]
    if event["account_id"] != provider.merchant:
        raise BillingError("Webhook merchant does not match the configured test account.")
    if event_type in FINANCIAL_REVIEW:
        with get_connection() as db:
            if _record_event(db, event_id, body_hash, event_type, "manual_review", now):
                record = _entity(payload, "refund") or _entity(payload, "dispute")
                payment = record.get("payment_id", _entity(payload, "payment").get("id"))
                provider_ref = record.get("id")
                amount = record.get("amount")
                currency = record.get("currency")
                db.execute("""INSERT INTO financial_review_events
                              (event_id,event_type,payment_ref,provider_ref,amount_minor,currency,received_at)
                              VALUES (?,?,?,?,?,?,?)""",
                           (event_id, event_type, payment if identifier(payment, "pay_") else None,
                            provider_ref if any(identifier(provider_ref, prefix) for prefix in ("rfnd_", "disp_")) else None,
                            amount if type(amount) is int and 0 <= amount <= 10**12 else None,
                            currency if isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency) else None, now))
                return "manual_review"
            previous = db.execute("SELECT body_hash FROM billing_webhook_events WHERE event_id = ?", (event_id,)).fetchone()
            if previous["body_hash"] != body_hash:
                raise BillingError("Webhook identifier does not match the original receipt.")
            return "duplicate"
    entity = _entity(payload, "subscription")
    provider_id = entity.get("id")
    notes = entity.get("notes")
    reference = notes.get("app_checkout") if isinstance(notes, dict) else None
    if not isinstance(reference, str) or re.fullmatch(r"[a-f0-9]{32}", reference) is None:
        return "ignored"
    with get_connection() as db:
        previous = db.execute("SELECT body_hash FROM billing_webhook_events WHERE event_id = ?", (event_id,)).fetchone()
        row = db.execute("SELECT * FROM billing_subscriptions WHERE id = ?", (reference,)).fetchone()
    if previous is not None:
        if previous["body_hash"] != body_hash:
            raise BillingError("Webhook identifier does not match the original receipt.")
        return "duplicate"
    if event_type not in EVENTS or row is None:
        return "ignored"
    if (not identifier(provider_id, "sub_") or row["merchant_id"] != provider.merchant
        or row["provider_id"] not in (None, provider_id) or not same_subscription(entity, row["provider_plan"], reference)):
        raise BillingError("Webhook subscription does not match this checkout.")
    actual = provider.get_subscription(provider_id)
    customer = actual.get("customer_id")
    if (actual.get("id") != provider_id or not same_subscription(actual, row["provider_plan"], reference)
        or entity.get("customer_id") not in (None, customer)
        or (customer is not None and not identifier(customer, "cust_"))
        or (event_type == CHARGED and not identifier(customer, "cust_"))):
        raise BillingError("Provider ownership could not be verified.")

    with get_connection() as db:
        entitlements.lock_user(db, row["user_id"])
        row = db.execute("SELECT * FROM billing_subscriptions WHERE id = ?", (reference,)).fetchone()
        if row is None or row["provider_id"] not in (None, provider_id) or row["customer_id"] not in (None, customer):
            raise BillingError("Subscription ownership changed during verification.")
        if not _record_event(db, event_id, body_hash, event_type, "processing", now):
            previous = db.execute("SELECT body_hash FROM billing_webhook_events WHERE event_id = ?", (event_id,)).fetchone()
            if previous["body_hash"] != body_hash:
                raise BillingError("Webhook identifier does not match the original receipt.")
            return "duplicate"
        result = "verified"
        payment = _entity(payload, "payment")
        if event_type == CHARGED and not _charge_terms(payment, entity, row, customer, event_at, now):
            result = "rejected_terms"
        else:
            db.execute("UPDATE billing_subscriptions SET provider_id = ?, customer_id = COALESCE(customer_id, ?) WHERE id = ?",
                       (provider_id, customer, reference))
            if event_type == CHARGED:
                result = _apply_charge(db, row, payment, entity, event_at, now)
            elif (row["state"] not in ("cancelled", "expired")
                  and ((event_type in TERMINAL and event_at >= row["last_event_at"])
                       or (event_type in FAILED and event_at > row["last_event_at"]))):
                new_state = TERMINAL.get(event_type, "past_due")
                db.execute("UPDATE billing_subscriptions SET state = ?, last_event_at = ? WHERE id = ?",
                           (new_state, event_at, reference))
        db.execute("UPDATE billing_webhook_events SET result = ? WHERE event_id = ?", (result, event_id))
        return result
