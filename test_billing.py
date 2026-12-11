import hashlib
import hmac
import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config

import billing
import entitlements as limits
import payment_provider
import payment_inbox
import saas_db as db
import scheduling
from test_web_app import TEST_SETTINGS, web_app

PROVIDER_ENV = {
    "BILLING_MODE": "razorpay_test", "RAZORPAY_TEST_KEY_ID": "rzp_test_Synthetic",
    "RAZORPAY_TEST_KEY_SECRET": "synthetic-key-secret", "RAZORPAY_TEST_WEBHOOK_SECRET": "synthetic-webhook-secret",
    "RAZORPAY_TEST_ACCOUNT_ID": "acc_Synthetic", "RAZORPAY_TEST_PRO_PLAN": "plan_Pro",
    "RAZORPAY_TEST_BUSINESS_PLAN": "plan_Business",
}


def signed_event(provider, reference, *, kind=billing.CHARGED, amount=29900, currency="INR",
                 event_at=None, end=None, start=None, payment_id="pay_Synthetic", customer="cust_Synthetic"):
    now = limits.timestamp()
    date = now if event_at is None else event_at
    entity = {"id": "sub_Synthetic", "plan_id": "plan_Pro", "quantity": 1, "customer_id": customer,
              "notes": {"app_checkout": reference}, "current_start": date - 60 if start is None else start,
              "current_end": end if end is not None else date + 30 * billing.DAY}
    data = {"account_id": provider.merchant, "event": kind, "created_at": date,
            "payload": {"subscription": {"entity": entity}, "payment": {"entity": {
                "id": payment_id, "status": "captured", "amount": amount, "currency": currency,
            }}}}
    raw = json.dumps(data).encode()
    signature = hmac.new(PROVIDER_ENV["RAZORPAY_TEST_WEBHOOK_SECRET"].encode(), raw, hashlib.sha256).hexdigest()
    return raw, signature, entity


def checkout(provider, user):
    with patch.object(provider, "create_checkout", return_value=("sub_Synthetic", "https://rzp.io/rzp/Synthetic")) as create:
        assert billing.start_checkout(user, "pro", provider) == "https://rzp.io/rzp/Synthetic"
        return create.call_args.args[3]


class BillingTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = str(directory / "billing.sqlite3")
        self.enterContext(patch.dict(os.environ, {
            **TEST_SETTINGS, **PROVIDER_ENV, "DATABASE_PATH": path, "MIGRATION_DATABASE_PATH": path,
            "BILLING_PLANS_JSON": "{}",
        }))
        command.upgrade(Config("alembic.ini"), "head")
        self.owner = db.create_user("billing@example.test", "synthetic-password")
        self.other = db.create_user("other-billing@example.test", "synthetic-password")
        db.save_connection(self.owner, "billing-posts", "Synthetic member", None, "synthetic-token", None)
        self.account = db.get_connections_for_user(self.owner)[0]["id"]
        self.provider = payment_provider.configured_provider()

    def attempt(self, text="Synthetic post"):
        return db.get_or_create_post_submission(self.owner, self.account, text, str(uuid4()))[0]["id"]

    def deliver(self, reference, event_id, **changes):
        raw, signature, entity = signed_event(self.provider, reference, **changes)
        with patch.object(self.provider, "get_subscription", return_value=entity):
            return billing.process_webhook(raw, signature, event_id, self.provider)

    def test_free_plan_limits_and_reconnect(self):
        result = billing.summary(self.owner)
        self.assertEqual((result["plan"], result["posts_remaining"], result["pending_limit"]), ("free", 5, 3))
        db.save_connection(self.owner, "billing-posts", "Updated name", None, "updated-token", None)
        with self.assertRaises(limits.LimitReached):
            db.save_connection(self.owner, "second-profile", "Other profile", None, "synthetic-token", None)
        self.assertEqual(billing.summary(self.other)["accounts"], 0)

    def test_concurrent_connections_cannot_exceed_free_limit(self):
        def save(index):
            try:
                db.save_connection(self.other, f"synthetic-{index}", "Synthetic member", None, "synthetic-token", None)
            except limits.LimitReached:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(save, range(2)), (True, False))
        self.assertEqual(billing.summary(self.other)["accounts"], 1)

    def test_post_reservation_failed_uncertain_and_month_reset(self):
        jan = int(datetime(2030, 1, 31, 23, 59, tzinfo=UTC).timestamp())
        feb = jan + 120
        with patch.dict(os.environ, {"BILLING_PLANS_JSON": '{"free":{"posts":1}}'}):
            with patch.object(limits, "timestamp", return_value=jan):
                post = self.attempt("Failed")
                db.authorize_post_dispatch(post, self.owner)
                self.assertEqual(billing.summary(self.owner)["posts_remaining"], 0)
                db.update_post_attempt(post, self.owner, "failed")
                self.assertEqual(billing.summary(self.owner)["posts_remaining"], 1)
                post = self.attempt("Uncertain")
                db.authorize_post_dispatch(post, self.owner)
                db.update_post_attempt(post, self.owner, "uncertain")
                with self.assertRaises(limits.LimitReached):
                    db.authorize_post_dispatch(self.attempt(), self.owner)
                self.assertEqual(billing.summary(self.owner)["reset_at"], "2030-02-01T00:00:00+00:00")
            with patch.object(limits, "timestamp", return_value=feb):
                self.assertEqual(billing.summary(self.owner)["posts_remaining"], 1)

    def test_pending_cancel_and_worker_rechecks_downgrade(self):
        now = limits.timestamp()
        with patch.dict(os.environ, {"BILLING_PLANS_JSON": '{"free":{"posts":1,"pending":1}}'}):
            first = scheduling.Schedule(self.account, "First", now + 60, "UTC")
            first_id, _ = scheduling.create_scheduled_post(self.owner, str(uuid4()), first, now)
            with self.assertRaises(limits.LimitReached):
                scheduling.create_scheduled_post(self.owner, str(uuid4()), first, now)
            self.assertTrue(scheduling.cancel_scheduled_post(self.owner, first_id, now))
            self.assertEqual(billing.summary(self.owner)["posts_remaining"], 1)
            second_id, _ = scheduling.create_scheduled_post(self.owner, str(uuid4()), first, now)
            with patch.dict(os.environ, {"BILLING_PLANS_JSON": '{"free":{"posts":0,"pending":1}}'}):
                claim = scheduling.claim_due_post(now + 60, 30)
                self.assertIsNone(scheduling.authorize_scheduled_dispatch(claim, lambda: now + 60, 60))
            result = scheduling.get_scheduled_post(self.owner, second_id)
            self.assertEqual(result["status"], "failed")
            self.assertIn("posts limit", result["error_message"])

    def test_webhook_failures_duplicate_and_private_billing(self):
        reference = checkout(self.provider, self.owner)
        raw, sig, entity = signed_event(self.provider, reference)
        with patch.object(self.provider, "get_subscription", return_value=entity) as fetch:
            with self.assertRaises(billing.BillingError):
                billing.process_webhook(raw, "0" * 64, "bad", self.provider)
            fetch.assert_not_called()
            self.assertEqual(billing.process_webhook(raw, sig, "same", self.provider), "payment_recorded")
            self.assertEqual(billing.process_webhook(raw, sig, "same", self.provider), "duplicate")
            self.assertEqual(billing.process_webhook(raw, sig, "different-id", self.provider), "duplicate_payment")
        self.assertEqual(self.deliver(reference, "same-period", end=entity["current_end"],
                                      payment_id="pay_SecondForSamePeriod"), "duplicate_payment")
        usage, _, payments = billing.billing_details(self.owner)
        self.assertEqual((usage["plan"], len(payments)), ("pro", 1))
        self.assertEqual(billing.billing_details(self.other)[2], [])
        with self.assertRaises(billing.BillingError):
            billing.cancel_subscription(self.other, self.provider)

    def test_forged_amount_customer_and_stale_failure(self):
        reference = checkout(self.provider, self.owner)
        self.assertEqual(self.deliver(reference, "wrong-amount", amount=1), "rejected_terms")
        self.assertEqual(self.deliver(reference, "wrong-currency", currency="USD"), "rejected_terms")
        self.assertEqual(billing.summary(self.owner)["plan"], "free")
        self.assertEqual(self.deliver(reference, "captured"), "payment_recorded")
        with self.assertRaises(billing.BillingError):
            self.deliver(reference, "a-different-customer", customer="cust_Other")
        self.deliver(reference, "stale-failure", kind="subscription.pending", event_at=limits.timestamp()-10)
        self.assertEqual(billing.summary(self.owner)["status"], "active")
        self.deliver(reference, "new-failure", kind="subscription.pending", event_at=limits.timestamp()+1)
        self.assertEqual(billing.summary(self.owner)["status"], "past_due")

    def test_webhook_rejects_wrong_merchant_and_provider_plan(self):
        reference = checkout(self.provider, self.owner)
        raw, _, _ = signed_event(self.provider, reference)
        for change in (lambda event: event.update(account_id="acc_Other"),
                       lambda event: event["payload"]["subscription"]["entity"].update(plan_id="plan_Other")):
            event = json.loads(raw)
            change(event)
            body = json.dumps(event).encode()
            signature = hmac.new(PROVIDER_ENV["RAZORPAY_TEST_WEBHOOK_SECRET"].encode(), body, hashlib.sha256).hexdigest()
            with patch.object(self.provider, "get_subscription") as fetch:
                with self.assertRaises(billing.BillingError):
                    billing.process_webhook(body, signature, "wrong-reference", self.provider)
                fetch.assert_not_called()
        self.assertEqual(billing.summary(self.owner)["plan"], "free")

    def test_renewal_cancellation_and_expiry(self):
        start = limits.timestamp()
        reference = checkout(self.provider, self.owner)
        end = start + 30 * billing.DAY
        self.deliver(reference, "charge", event_at=start, end=end)
        with patch.object(limits, "timestamp", return_value=end):
            renewed = end + 30 * billing.DAY
            self.deliver(reference, "renewal", event_at=end, start=end, end=renewed, payment_id="pay_Renewal")
            raw, sig, entity = signed_event(self.provider, reference, event_at=end, end=renewed)
            with patch.object(self.provider, "cancel", return_value=entity) as cancel:
                billing.cancel_subscription(self.owner, self.provider)
                billing.cancel_subscription(self.owner, self.provider)
                cancel.assert_called_once_with("sub_Synthetic", at_period_end=True)
            self.deliver(reference, "cancel", kind="subscription.cancelled", event_at=end)
            self.assertEqual(billing.summary(self.owner)["plan"], "pro")
        with patch.object(limits, "timestamp", return_value=renewed):
            self.assertEqual(billing.summary(self.owner)["plan"], "free")

    def test_concurrent_webhooks_single_capture(self):
        reference = checkout(self.provider, self.owner)
        raw, sig, entity = signed_event(self.provider, reference)
        with patch.object(self.provider, "get_subscription", return_value=entity):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: billing.process_webhook(raw, sig, "race", self.provider), range(2)))
        self.assertCountEqual(results, ["payment_recorded", "duplicate"])
        self.assertEqual(len(billing.billing_details(self.owner)[2]), 1)

    def test_paid_agreement_survives_config_changes_and_guarded_downgrade(self):
        reference = checkout(self.provider, self.owner)
        with patch.dict(os.environ, {"BILLING_PLANS_JSON": '{"pro":{"price_minor":39900,"posts":7,"mcp_access":false}}'}):
            self.assertEqual(self.deliver(reference, "terms"), "payment_recorded")
            self.assertEqual(billing.summary(self.owner)["posts_limit"], 100)
            with db.get_connection() as connection:
                self.assertTrue(limits.effective(connection, self.owner, limits.timestamp())[1].mcp_access)
        with self.assertRaisesRegex(RuntimeError, "would remove data"):
            command.downgrade(Config("alembic.ini"), "0005_remote_mcp")
        self.assertEqual(billing.summary(self.owner)["plan"], "pro")

    def test_overlap_and_post_cancellation_charge_cannot_extend_access(self):
        now = limits.timestamp()
        reference = checkout(self.provider, self.owner)
        end = now + 30 * billing.DAY
        self.assertEqual(self.deliver(reference, "original", event_at=now, end=end), "payment_recorded")
        with patch.object(limits, "timestamp", return_value=end):
            self.assertEqual(self.deliver(reference, "overlap", event_at=end, start=end - 1, end=end + 2 * billing.DAY,
                                          payment_id="pay_Overlap"), "review_overlapping_charge")
            self.deliver(reference, "terminal", kind="subscription.cancelled", event_at=end)
            self.assertEqual(self.deliver(reference, "late", event_at=end + 1, start=end, end=end + 30 * billing.DAY,
                                          payment_id="pay_Late"), "review_terminal_charge")
            self.assertEqual(billing.summary(self.owner)["plan"], "free")

    def test_webhook_http_payload_and_local_commit_failure(self):
        client = web_app.app.test_client()
        reference = checkout(self.provider, self.owner)
        raw, signature, entity = signed_event(self.provider, reference)
        headers = {"X-Razorpay-Signature": signature, "X-Razorpay-Event-Id": "http-event"}
        path = "/billing/webhooks/razorpay"
        self.assertEqual(client.post(path, data=raw).status_code, 400)
        self.assertEqual(client.post(path, data=raw + b" ", headers=headers).status_code, 400)
        self.assertEqual(client.post(path, data=b" " * 65_537, headers=headers).status_code, 413)
        invalid_signature = hmac.new(PROVIDER_ENV["RAZORPAY_TEST_WEBHOOK_SECRET"].encode(), b"{", hashlib.sha256).hexdigest()
        self.assertEqual(client.post(path, data=b"{", headers={**headers, "X-Razorpay-Signature": invalid_signature}).status_code, 400)
        with patch.object(payment_inbox, "get_connection", side_effect=sqlite3.OperationalError("Synthetic write failure")):
            self.assertEqual(client.post(path, data=raw, headers=headers).status_code, 503)
        self.assertEqual(client.post(path, data=raw, headers=headers).status_code, 204)
        self.assertEqual(client.post(path, data=raw, headers={**headers, "X-Razorpay-Event-Id": "resent-under-another-id"}).status_code, 204)
        with db.get_connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) AS count FROM payment_event_inbox").fetchone()["count"], 1)
        self.assertEqual(billing.billing_details(self.owner)[2], [])
        with patch.object(payment_provider.RazorpayTest, "get_subscription", return_value=entity):
            original = billing._apply_charge

            def fail_after_writing(*args):
                original(*args)
                raise sqlite3.OperationalError("Synthetic write failure")

            with patch.object(billing, "_apply_charge", side_effect=fail_after_writing):
                self.assertTrue(payment_inbox.process_one(self.provider))
            self.assertEqual(billing.billing_details(self.owner)[2], [])
            self.assertEqual(client.post(path, data=raw, headers=headers).status_code, 204)
            self.assertEqual(client.post(path, data=raw, headers=headers).status_code, 204)
            self.assertTrue(payment_inbox.process_one(self.provider, clock=lambda: limits.timestamp() + 60))
        self.assertEqual(len(billing.billing_details(self.owner)[2]), 1)

    def test_financial_events_route_to_manual_review_without_entitlement_changes(self):
        reference = checkout(self.provider, self.owner)
        self.assertEqual(self.deliver(reference, "captured"), "payment_recorded")
        self.assertEqual(self.deliver(reference, "refund", kind="refund.processed"), "manual_review")
        self.assertEqual(self.deliver(reference, "dispute", kind="payment.dispute.created"), "manual_review")
        self.assertEqual(self.deliver(reference, "unrelated", kind="unrelated.event"), "ignored")
        self.assertEqual(billing.summary(self.owner)["plan"], "pro")

    def test_interrupted_final_webhook_attempt_stays_visible_for_review(self):
        reference = checkout(self.provider, self.owner)
        raw, signature, entity = signed_event(self.provider, reference)
        payment_inbox.accept(raw, signature, "interrupted-final", self.provider)
        with db.get_connection() as connection:
            connection.execute("""UPDATE payment_event_inbox SET state = 'processing', lease = 'synthetic-stale',
                                  attempts = ?, available_at = 0""", (payment_inbox.MAX_ATTEMPTS,))
        with patch.object(self.provider, "get_subscription", return_value=entity) as provider_fetch:
            self.assertFalse(payment_inbox.process_one(self.provider))
            provider_fetch.assert_not_called()
        with db.get_connection() as connection:
            row = connection.execute("SELECT state, lease, event_data FROM payment_event_inbox").fetchone()
        self.assertEqual(row["state"], "review")
        self.assertIsNone(row["lease"])
        self.assertIsNotNone(row["event_data"])

    def test_web_controls_and_provider_boundary(self):
        client = web_app.app.test_client()
        self.assertEqual(client.get("/billing").status_code, 302)
        self.assertEqual(client.get("/admin/billing").status_code, 404)
        self.assertIn("₹299.00", client.get("/pricing").get_data(as_text=True))
        with client.session_transaction() as session:
            session["user_id"] = self.owner
        self.assertEqual(client.post("/billing/checkout", data={"plan": "pro"}).status_code, 400)
        self.assertIn(b"5 remaining", client.get("/billing").data)
        self.assertEqual(client.post("/billing/webhooks/razorpay", data=b"{}", headers={
            "X-Razorpay-Signature": "0" * 64,
        }).status_code, 400)
        with patch.dict(os.environ, {"APP_ENV": "production"}):
            with self.assertRaises(payment_provider.ProviderError):
                payment_provider.configured_provider()
        with patch.dict(os.environ, {"RAZORPAY_TEST_KEY_ID": "rzp_live_Forbidden"}):
            with self.assertRaises(payment_provider.ProviderError):
                payment_provider.configured_provider()

    def test_checkout_checks_provider_price_and_handles_ambiguous_submission(self):
        plan = {"id": "plan_Pro", "period": "monthly", "interval": 1, "item": {"amount": 1, "currency": "INR"}}
        with patch.object(self.provider, "_request", return_value=plan) as request:
            with self.assertRaises(payment_provider.CheckoutNotStarted):
                billing.start_checkout(self.owner, "pro", self.provider)
            request.assert_called_once_with("GET", "plans/plan_Pro")
        self.assertIsNone(billing.billing_details(self.owner)[1]["open_slot"])
        plan["item"]["amount"] = 29900
        with patch.object(self.provider, "_request", side_effect=[plan, payment_provider.ProviderError("timeout")]) as request:
            with self.assertRaises(payment_provider.ProviderError):
                billing.start_checkout(self.owner, "pro", self.provider)
            with self.assertRaises(billing.BillingError):
                billing.start_checkout(self.owner, "pro", self.provider)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(request.call_args.args[:2], ("POST", "subscriptions"))
        self.assertEqual(billing.summary(self.owner)["plan"], "free")
