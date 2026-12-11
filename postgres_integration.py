"""Integration tests that must be explicitly run against a disposable PostgreSQL server."""

import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from config import postgres_url
from database import runtime_engine
from linkedin_client import LinkedInPublishError, LinkedInPublishUncertainError
import publish_worker as worker
import saas_db as db
import scheduling as jobs
import mcp_store
import entitlements
from security_controls import AUTH_METHOD, delete_account, limit_allowed
from werkzeug.security import generate_password_hash
from test_web_app import web_app


def disposable_url():
    url = postgres_url({
        "DATABASE_URL": os.getenv("STAGE6_TEST_POSTGRES_URL", ""),
        "LOCAL_PRODUCTION_SIMULATION": "1",
    }, required=True)
    if (
        url.host not in ("localhost", "127.0.0.1", "::1")
        or url.username != "stage6_ci" or url.database != "stage6_test"
    ):
        raise RuntimeError("Use the dedicated loopback stage6_test database and stage6_ci role.")
    return url


class PostgresIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.admin = create_engine(disposable_url(), isolation_level="AUTOCOMMIT", hide_parameters=True)
        self.addCleanup(self.admin.dispose)
        self.url = self.create_disposable_database()
        self.enterContext(patch.dict(os.environ, {
            "LOCAL_PRODUCTION_SIMULATION": "1",
            "DATABASE_URL": self.url.render_as_string(hide_password=False),
            "MIGRATION_DATABASE_URL": self.url.render_as_string(hide_password=False),
            "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        }))
        self.addCleanup(runtime_engine(self.url).dispose)
        self.config = Config("alembic.ini", ini_section="postgresql")
        command.upgrade(self.config, "head")
        self.owner = db.create_user("postgres-owner@example.test", "synthetic-hash")
        self.other = db.create_user("postgres-other@example.test", "synthetic-hash")
        self.account = self.connection_for(self.owner)
        self.other_account = self.connection_for(self.other)

    def create_disposable_database(self):
        name = "stage6_case_" + uuid4().hex
        with self.admin.connect() as connection:
            connection.exec_driver_sql(f"CREATE DATABASE {name}")
        return self.admin.url.set(database=name)

    def connection_for(self, user, member="synthetic-member"):
        db.save_connection(user, member, "Synthetic member", None, "synthetic-token", None)
        return db.get_connections_for_user(user)[0]["id"]

    def schedule(self, submission_id=None, *, now=100):
        return jobs.create_scheduled_post(
            self.owner, submission_id or str(uuid4()),
            jobs.Schedule(self.account, "Synthetic scheduled post", now + 60, "UTC"), now
        )[0]

    def concurrently(self, operation, other=None):
        barrier = Barrier(2)

        def synchronized_call(call):
            barrier.wait(timeout=5)
            return call()

        with ThreadPoolExecutor(max_workers=2) as executor:
            items = [executor.submit(synchronized_call, call) for call in (operation, other or operation)]
            return [item.result(timeout=10) for item in items]

    def test_migration_readiness_and_ownership_constraints(self):
        db.initialize_database()
        db.check_database_readiness()
        post = db.create_post_attempt(self.owner, self.account, "Synthetic post")
        with self.assertRaises(IntegrityError), db.get_connection() as connection:
            connection.execute("UPDATE linkedin_posts SET connection_id = ? WHERE id = ?",
                               (self.other_account, post))
        with self.assertRaises(IntegrityError), db.get_connection() as connection:
            connection.execute("UPDATE linkedin_connections SET user_id = ? WHERE id = ?",
                               (self.other, self.account))
        with self.assertRaises(IntegrityError):
            db.create_post_attempt(self.other, self.account, "Invalid ownership")
        db.delete_connection_for_user(self.account, self.owner)
        with db.get_connection() as connection:
            row = connection.execute("SELECT user_id, connection_id FROM linkedin_posts WHERE id = ?", (post,)).fetchone()
        self.assertEqual(row["user_id"], self.owner)
        self.assertIsNone(row["connection_id"])
        self.assertEqual(db.get_posts_for_user(self.other), [])

    def test_migration_refuses_nonempty_unversioned_schema_and_stamping(self):
        extra = self.create_disposable_database()
        engine = create_engine(extra)
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE public.synthetic_unversioned (id int)")
            with patch.dict(os.environ, {"MIGRATION_DATABASE_URL": extra.render_as_string(hide_password=False)}):
                with self.assertRaisesRegex(RuntimeError, "non-empty unversioned"):
                    command.upgrade(self.config, "head")
                with self.assertRaisesRegex(RuntimeError, "stamping is unsupported"):
                    command.stamp(self.config, "head")
            with engine.connect() as connection:
                self.assertIsNone(connection.exec_driver_sql("SELECT to_regclass('public.users')").scalar())
        finally:
            engine.dispose()

    def test_immediate_submission_and_authorization_are_deduplicated(self):
        submission = str(uuid4())
        reservations = self.concurrently(
            lambda: db.get_or_create_post_submission(self.owner, self.account, "Synthetic", submission)
        )
        self.assertEqual(sum(result[1] for result in reservations), 1)
        post = reservations[0][0]["id"]
        self.assertEqual(reservations[1][0]["id"], post)
        permits = self.concurrently(lambda: db.authorize_post_dispatch(post, self.owner))
        self.assertEqual(sum(permit is not None for permit in permits), 1)
        self.assertTrue(db.update_post_attempt(post, self.owner, "published", "synthetic-post"))
        self.assertEqual(db.get_posts_for_user(self.owner)[0]["linkedin_post_id"], "synthetic-post")

    def test_plan_reservations_serialize_across_distinct_post_submissions(self):
        with patch.dict(os.environ, {"BILLING_PLANS_JSON": '{"free":{"posts":1}}'}):
            submissions = iter([
                db.get_or_create_post_submission(self.owner, self.account, "Synthetic " + str(i), str(uuid4()))[0]["id"]
                for i in range(2)
            ])

            def authorize():
                try:
                    return db.authorize_post_dispatch(next(submissions), self.owner) is not None
                except entitlements.LimitReached:
                    return False

            self.assertCountEqual(self.concurrently(authorize), [True, False])
            with db.get_connection() as connection:
                self.assertEqual(entitlements.allowance(connection, self.owner, entitlements.timestamp())["posts_used"], 1)

    def test_remote_mcp_upgrade_preserves_stage6_history(self):
        command.downgrade(self.config, "0001_pg_stage6")
        post = db.create_post_attempt(self.owner, self.account, "Earlier checkpoint")
        command.upgrade(self.config, "head")
        self.assertEqual(db.get_post_for_user(self.owner, post)["post_text"], "Earlier checkpoint")
        db.check_database_readiness()
        self.assertIsNone(db.get_post_for_user(self.other, post))

    def test_refresh_rotation_and_rate_limits_serialize_across_connections(self):
        client = "synthetic-client"
        issuer = "https://publisher.example.test"
        resource = issuer + "/mcp"
        tag = mcp_store.begin_authorization(client, issuer + "/callback", None, "synthetic", issuer, resource, "linkedin:read")
        code, _ = mcp_store.approve_authorization(tag, self.owner)
        _, refresh, _, _ = mcp_store.exchange_code(code, client, issuer, resource, (3600, 7200))
        original = mcp_store.load_refresh(refresh, client, issuer, resource)
        with patch.object(mcp_store, "_issue_family_pair", side_effect=SQLAlchemyError("Synthetic write failure")):
            with self.assertRaises(SQLAlchemyError):
                mcp_store.rotate_refresh(refresh, client, issuer, resource, self.owner, ["linkedin:read"], 3600)
        persisted = mcp_store.load_refresh(refresh, client, issuer, resource)
        self.assertIsNone(persisted["used_at"])
        self.assertEqual(persisted["absolute_until"], original["absolute_until"])
        pairs = self.concurrently(lambda: mcp_store.rotate_refresh(refresh, client, issuer, resource, self.owner,
                                                                    ["linkedin:read"], 3600))
        winner = next(pair for pair in pairs if pair is not None)
        self.assertEqual(sum(pair is not None for pair in pairs), 1)
        self.assertIsNone(mcp_store.load_token(winner[0], client, issuer, resource))
        self.assertIsNone(mcp_store.load_refresh(winner[1], client, issuer, resource))
        allowed = self.concurrently(lambda: limit_allowed("synthetic-key", "example", "synthetic-user", 1, 60, at=100))
        self.assertCountEqual(allowed, [True, False])

    def test_deletion_prevents_postgres_worker_dispatch_and_removes_credentials(self):
        password = "synthetic-delete-password"
        with db.get_connection() as connection:
            connection.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                               (generate_password_hash(password, method=AUTH_METHOD), self.owner))
        post = self.schedule()
        claim = jobs.claim_due_post(160, 30)
        self.assertIsNotNone(claim)
        deleted, _ = self.concurrently(lambda: delete_account(self.owner, password),
                                        lambda: jobs.authorize_scheduled_dispatch(claim, lambda: 161, 60))
        self.assertEqual(deleted, "deleted")
        self.assertIsNone(jobs.authorize_scheduled_dispatch(claim, lambda: 161, 60))
        self.assertIsNone(jobs.get_scheduled_post(self.owner, post))
        self.assertEqual(db.get_connections_for_user(self.owner), [])
        self.assertEqual(len(db.get_connections_for_user(self.other)), 1)

    def test_deletion_serializes_with_browser_dispatch_and_mcp_rotation(self):
        password = "synthetic-delete-password"
        with db.get_connection() as connection:
            for owner in (self.owner, self.other):
                connection.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                                   (generate_password_hash(password, method=AUTH_METHOD), owner))
        issuer = "https://publisher.example.test"
        resource = issuer + "/mcp"
        client = "synthetic-client"
        tag = mcp_store.begin_authorization(client, issuer + "/callback", None, "synthetic", issuer, resource,
                                            "linkedin:read linkedin:write")
        code, _ = mcp_store.approve_authorization(tag, self.owner)
        token, refresh, _, _ = mcp_store.exchange_code(code, client, issuer, resource, (3600, 7200))
        proposal = mcp_store.create_approval(self.owner, token, str(uuid4()), "publish",
                                             {"connection_id": self.account, "text": "Synthetic"})
        def rotate_and_consume():
            issued = mcp_store.rotate_refresh(refresh, client, issuer, resource, self.owner,
                                               ["linkedin:read", "linkedin:write"], 3600)
            mcp_store.consume_approval(self.owner, proposal["approval_id"])
            return issued
        deleted, successor = self.concurrently(lambda: delete_account(self.owner, password), rotate_and_consume)
        self.assertEqual(deleted, "deleted")
        self.assertIsNone(mcp_store.consume_approval(self.owner, proposal["approval_id"]))
        self.assertIsNone(mcp_store.load_refresh(refresh, client, issuer, resource))
        if successor is not None:
            self.assertIsNone(mcp_store.load_token(successor[0], client, issuer, resource))
            self.assertIsNone(mcp_store.load_refresh(successor[1], client, issuer, resource))
        post, _ = db.get_or_create_post_submission(self.other, self.other_account, "Synthetic", str(uuid4()))
        deleted, _ = self.concurrently(lambda: delete_account(self.other, password),
                                       lambda: db.authorize_post_dispatch(post["id"], self.other))
        self.assertEqual(deleted, "deleted")
        self.assertIsNone(db.authorize_post_dispatch(post["id"], self.other))

    def test_deletion_and_payment_reconciliation_preserve_late_capture_for_review(self):
        import billing
        import payment_inbox
        from payment_provider import configured_provider
        from test_billing import PROVIDER_ENV, checkout, signed_event

        password = "synthetic-delete-password"
        with patch.dict(os.environ, PROVIDER_ENV):
            provider = configured_provider()
            reference = checkout(provider, self.owner)
            with db.get_connection() as connection:
                connection.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                                   (generate_password_hash(password, method=AUTH_METHOD), self.owner))
                connection.execute("UPDATE billing_subscriptions SET state = 'cancelled' WHERE id = ?", (reference,))
            raw, signature, entity = signed_event(provider, reference)
            deleted, _ = self.concurrently(lambda: delete_account(self.owner, password),
                                          lambda: payment_inbox.accept(raw, signature, "pg-race-payment", provider))
            with patch.object(provider, "get_subscription", return_value=entity):
                processed = self.concurrently(lambda: payment_inbox.process_one(provider))
            self.assertEqual(processed.count(True), 1)
        with db.get_connection() as connection:
            queue = connection.execute("SELECT state FROM payment_event_inbox WHERE event_id = 'pg-race-payment'").fetchone()
            if deleted == "deleted":
                self.assertEqual(queue["state"], "review")
                self.assertIsNone(db.get_user_by_id(self.owner))
            else:
                self.assertEqual(deleted, "subscription_open")
                self.assertEqual(queue["state"], "done")
                self.assertEqual(len(billing.billing_details(self.owner)[2]), 1)

    def test_mcp_code_and_approval_claims_are_atomic(self):
        issuer = "https://publisher.example.test"
        resource = issuer + "/mcp"
        request_id = mcp_store.begin_authorization(
            "synthetic-client", "https://client.example.test/callback", "state",
            "synthetic-challenge", issuer, resource, "linkedin:read linkedin:write",
        )
        code, _ = mcp_store.approve_authorization(request_id, self.owner)
        results = self.concurrently(
            lambda: mcp_store.exchange_code(code, "synthetic-client", issuer, resource)
        )
        tokens = [result[0] for result in results if result is not None]
        self.assertEqual(len(tokens), 1)
        submission = str(uuid4())
        payload = {"connection_id": self.account, "text": "Synthetic"}
        approval = mcp_store.create_approval(self.owner, tokens[0], submission, "publish", payload)
        self.assertIsNone(mcp_store.consume_approval(self.other, approval["approval_id"]))
        results = self.concurrently(lambda: mcp_store.consume_approval(self.owner, approval["approval_id"]))
        self.assertEqual(sum(result is not None for result in results), 1)
        mcp_store.revoke_grants(self.owner, issuer, resource)
        self.assertIsNone(mcp_store.load_token(tokens[0], "synthetic-client", issuer, resource))
        mcp_store.begin_authorization("synthetic-client", "https://client.example.test/callback",
                                      None, "synthetic-challenge", issuer, resource, "linkedin:read")
        with db.get_connection() as connection:
            row = connection.execute("SELECT payload FROM mcp_action_approvals WHERE approval_id = ?",
                                     (approval["approval_id"],)).fetchone()
        self.assertIsNone(row["payload"])

    def test_scheduling_deduplicates_and_workers_claim_once(self):
        submission = str(uuid4())
        posts = self.concurrently(lambda: self.schedule(submission))
        self.assertEqual(posts[0], posts[1])
        with patch.object(worker, "publish_text_post_for_member", return_value="synthetic-post") as publish:
            self.assertEqual(sum(self.concurrently(lambda: worker.process_one(lambda: 160))), 1)
        publish.assert_called_once()
        row = jobs.get_scheduled_post(self.owner, posts[0])
        self.assertEqual(row["status"], "published")
        self.assertEqual(row["attempt_count"], 1)
        self.assertEqual(row["published_at"].utcoffset().total_seconds(), 0)

    def test_cancel_and_expired_claim_cannot_authorize_stale_workers(self):
        post = self.schedule()
        prior = jobs.claim_due_post(160, 10)
        current = jobs.claim_due_post(170, 10)
        self.assertNotEqual(prior.token, current.token)
        self.assertIsNone(jobs.authorize_scheduled_dispatch(prior, lambda: 170, 180))
        self.assertFalse(jobs.cancel_scheduled_post(self.other, post, 170))
        self.assertTrue(jobs.cancel_scheduled_post(self.owner, post, 170))
        self.assertIsNone(jobs.authorize_scheduled_dispatch(current, lambda: 170, 180))

    def test_disconnect_wins_before_dispatch_or_preserves_authorized_history(self):
        first = self.schedule()
        claim = jobs.claim_due_post(160, 60)
        started = Event()

        def authorize():
            started.set()
            return jobs.authorize_scheduled_dispatch(claim, lambda: 160, 180)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with db.get_connection() as connection:
                connection.execute("DELETE FROM linkedin_connections WHERE id = ?", (self.account,))
                authorization = pool.submit(authorize)
                self.assertTrue(started.wait(5))
            self.assertIsNone(authorization.result(timeout=8))
        self.assertEqual(jobs.get_scheduled_post(self.owner, first)["status"], "failed")

        self.account = self.connection_for(self.owner)
        second = self.schedule()
        claim = jobs.claim_due_post(160, 60)
        self.assertIsNotNone(jobs.authorize_scheduled_dispatch(claim, lambda: 160, 180))
        self.assertFalse(jobs.cancel_scheduled_post(self.owner, second, 160))
        db.delete_connection_for_user(self.account, self.owner)
        self.assertTrue(jobs.finish_dispatch(claim, jobs.Outcome("published", linkedin_post_id="synthetic-post"), 161))
        self.assertIsNone(jobs.get_scheduled_post(self.owner, second)["connection_id"])

    def test_bounded_retry_and_uncertain_recovery_on_postgresql(self):
        post = self.schedule()
        with patch.object(worker, "publish_text_post_for_member", side_effect=[
            LinkedInPublishError(429, retry_after="1200"), LinkedInPublishUncertainError()
        ]) as publish:
            self.assertTrue(worker.process_one(lambda: 160))
            retry = jobs.get_scheduled_post(self.owner, post)
            self.assertEqual(retry["next_attempt_at"], 1360)
            self.assertFalse(worker.process_one(lambda: 1359))
            self.assertTrue(worker.process_one(lambda: 1360))
            self.assertFalse(worker.process_one(lambda: 100000))
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(jobs.get_scheduled_post(self.owner, post)["status"], "uncertain")

        interrupted = self.schedule()
        claim = jobs.claim_due_post(160, 60)
        self.assertIsNotNone(jobs.authorize_scheduled_dispatch(claim, lambda: 160, 180))
        self.assertEqual(jobs.recover_interrupted_dispatches(340), 1)
        self.assertFalse(jobs.finish_dispatch(
            claim, jobs.Outcome("scheduled", retry_at=1000), 341
        ))
        self.assertEqual(jobs.get_scheduled_post(self.owner, interrupted)["status"], "uncertain")

    def test_dashboard_immediate_publish_and_database_health(self):
        import re
        client = web_app.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = self.owner
        dashboard = client.get("/dashboard").get_data(as_text=True)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', dashboard).group(1)
        submission = re.search(r'name="submission_id" value="([^"]+)"', dashboard).group(1)
        with patch.object(web_app, "publish_text_post_for_member", return_value="synthetic-id") as publish:
            payload = {"csrf_token": csrf, "submission_id": submission, "connection_id": self.account,
                       "text": "Synthetic immediate post", "confirm_publish": "yes"}
            client.post("/publish", data=payload)
            client.post("/publish", data=payload)
        publish.assert_called_once()
        self.assertEqual(db.get_posts_for_user(self.owner)[0]["status"], "published")
        self.assertEqual(client.get("/health/ready").json, {"status": "ready"})

    def test_production_wsgi_reports_real_postgresql_connection_loss(self):
        from pathlib import Path
        script = """
import os
from unittest.mock import patch

def deny(*args, **kwargs):
    raise AssertionError("Unexpected outbound HTTP request")

with patch("requests.sessions.Session.request", side_effect=deny):
    from wsgi import create_app
    app = create_app()
    client = app.test_client()
    host = "https://publisher.example.test"
    assert client.get("/health/ready", base_url=host).json == {"status": "ready"}
    assert client.get("/", base_url=host).status_code == 200
    os.environ["DATABASE_URL"] = os.environ["STAGE6_TEST_UNREACHABLE_URL"]
    assert client.get("/health/live", base_url=host).status_code == 200
    response = client.get("/health/ready", base_url=host)
    assert response.status_code == 503 and response.json == {"status": "unavailable"}
"""
        # Reserve a loopback port without listening, so the failed connection is deterministic.
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            unavailable = self.url.set(port=port.getsockname()[1]).render_as_string(hide_password=False)
            result = subprocess.run(
                [sys.executable, "-B", "-c", script],
                cwd=Path(__file__).resolve().parent,
                env={
                    **os.environ, "APP_ENV": "production",
                    "FLASK_SECRET_KEY": "synthetic-long-production-session-secret",
                    "LINKEDIN_CLIENT_ID": "synthetic-client",
                    "LINKEDIN_CLIENT_SECRET": "synthetic-oauth-secret",
                    "LINKEDIN_REDIRECT_URI": "https://publisher.example.test/redirect",
                    "STAGE6_TEST_UNREACHABLE_URL": unavailable,
                },
                capture_output=True, text=True, timeout=15,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
