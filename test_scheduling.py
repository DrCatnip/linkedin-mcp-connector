import os
import re
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
import requests

import publish_worker as worker
import saas_db as db
import scheduling as jobs
import test_web_app as dashboard_tests
from linkedin_client import LinkedInPublishError, LinkedInPublishUncertainError


NOW = int(datetime(2030, 6, 1, tzinfo=UTC).timestamp())
OLD_REVISION = "0003_publish_submissions"
web_app = dashboard_tests.web_app


class ScheduleDatabaseCase(unittest.TestCase):
    revision = "head"

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "schedule.sqlite3"
        self.enterContext(patch.dict(os.environ, {
            "DATABASE_PATH": str(self.path),
            "MIGRATION_DATABASE_PATH": str(self.path),
            "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        }))
        self.enterContext(patch.object(
            requests.sessions.Session, "request",
            side_effect=AssertionError("Unexpected outbound HTTP request"),
        ))
        self.config = Config(str(dashboard_tests.ALEMBIC_CONFIG))
        command.upgrade(self.config, self.revision)
        self.user = db.create_user("scheduler@example.test", "synthetic-hash")
        self.other = db.create_user("other@example.test", "synthetic-hash")
        self.account = self.connection_for(self.user)
        self.other_account = self.connection_for(self.other)

    def connection_for(self, user, expires_in=None):
        db.save_connection(user, "test-member", "Test member", None, "synthetic-token", expires_in)
        return db.get_connections_for_user(user)[0]["id"]

    def schedule(self, due=NOW + 60, *, text="A scheduled post", account=None):
        return jobs.Schedule(account or self.account, text, due, "UTC")

    def submit(self, due=NOW + 60, **kwargs):
        return jobs.create_scheduled_post(self.user, str(uuid4()), self.schedule(due, **kwargs), NOW)[0]

    def row(self, post_id):
        return jobs.get_scheduled_post(self.user, post_id)


class ScheduleMigrationTests(ScheduleDatabaseCase):
    revision = OLD_REVISION

    def connection_for(self, user, expires_in=None):
        # Seed the historical schema without calling runtime code from a later revision.
        encrypted = db.get_cipher().encrypt(b"synthetic-token").decode()
        with db.get_connection() as connection:
            return connection.execute(
                """INSERT INTO linkedin_connections
                   (user_id, linkedin_sub, name, encrypted_access_token, expires_in)
                   VALUES (?, 'test-member', 'Test member', ?, ?) RETURNING id""",
                (user, encrypted, expires_in),
            ).fetchone()["id"]

    def test_upgrade_preserves_immediate_history_and_ownership_triggers(self):
        submission = str(uuid4())
        with db.get_connection() as connection:
            post_id = connection.execute(
                """
                INSERT INTO linkedin_posts (
                    user_id, connection_id, post_text, status, linkedin_post_id,
                    submission_id, submission_connection_id
                )
                VALUES (?, ?, 'Original', 'published', 'synthetic-id', ?, ?)
                """,
                (self.user, self.account, submission, self.account),
            ).lastrowid
        command.upgrade(self.config, "head")
        command.check(self.config)
        db.initialize_database()

        with db.get_connection() as connection, self.assertRaisesRegex(
            sqlite3.IntegrityError, "post connection must belong"
        ):
            connection.execute(
                "UPDATE linkedin_posts SET connection_id = ? WHERE id = ?", (self.other_account, post_id)
            )
        immediate = db.get_posts_for_user(self.user)[0]
        self.assertEqual(immediate["linkedin_post_id"], "synthetic-id")
        self.assertEqual(immediate["status"], "published")
        self.assertIsNone(immediate["scheduled_at"])
        self.assertEqual(immediate["attempt_count"], 0)
        attempt, created = db.get_or_create_post_submission(self.user, self.account, "Original", submission)
        self.assertFalse(created)
        self.assertEqual(attempt["id"], post_id)

        scheduled = self.submit()
        db.delete_connection_for_user(self.account, self.user)
        self.assertIsNone(self.row(scheduled)["connection_id"])
        self.assertEqual(db.get_posts_for_user(self.user)[-1]["linkedin_post_id"], "synthetic-id")
        with self.assertRaisesRegex(RuntimeError, "scheduled publishing history exists"):
            command.downgrade(self.config, OLD_REVISION)
        self.assertEqual(self.row(scheduled)["status"], "scheduled")
        # The Stage 7 downgrade can complete before Stage 5 rejects its own downgrade.
        command.upgrade(self.config, "head")
        db.initialize_database()

    def test_downgrade_empty_scheduling_preserves_immediate_history(self):
        post_id = db.create_post_attempt(self.user, self.account, "Immediate")
        command.upgrade(self.config, "head")
        command.downgrade(self.config, OLD_REVISION)
        with db.get_connection() as connection:
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(linkedin_posts)")}
            self.assertNotIn("scheduled_at", columns)
            self.assertEqual(
                connection.execute("SELECT post_text FROM linkedin_posts WHERE id = ?", (post_id,)).fetchone()[0],
                "Immediate",
            )


class ScheduleServiceTests(ScheduleDatabaseCase):
    def test_creation_edit_replay_and_cancellation(self):
        token = str(uuid4())
        original = self.schedule()
        post_id, created = jobs.create_scheduled_post(self.user, token, original, NOW)
        self.assertTrue(created)
        edited = self.schedule(NOW + 120, text="Edited")
        self.assertTrue(jobs.edit_scheduled_post(self.user, post_id, edited, NOW))
        self.assertEqual(self.row(post_id)["post_text"], "Edited")
        self.assertEqual(self.row(post_id)["next_attempt_at"], NOW + 120)
        self.assertEqual(jobs.create_scheduled_post(self.user, token, original, NOW + 100), (post_id, False))
        with self.assertRaisesRegex(jobs.ScheduleError, "another submission"):
            jobs.create_scheduled_post(self.user, token, edited, NOW)
        self.assertTrue(jobs.cancel_scheduled_post(self.user, post_id, NOW))
        self.assertEqual(self.row(post_id)["status"], "cancelled")
        self.assertEqual(jobs.get_upcoming_posts(self.user), [])
        self.assertIsNone(jobs.claim_due_post(NOW + 200, 60))

    def test_competing_schedule_submissions_create_one_row(self):
        token = str(uuid4())
        barrier = Barrier(2)

        def submit():
            barrier.wait(timeout=5)
            return jobs.create_scheduled_post(self.user, token, self.schedule(), NOW)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: submit(), range(2)))
        self.assertEqual(len({post_id for post_id, _ in results}), 1)
        self.assertEqual(sum(created for _, created in results), 1)

    def test_past_times_and_cross_user_operations_are_rejected(self):
        post_id = self.submit()
        with self.assertRaisesRegex(jobs.ScheduleError, "future"):
            jobs.create_scheduled_post(self.user, str(uuid4()), self.schedule(NOW), NOW)
        with self.assertRaisesRegex(jobs.ScheduleError, "future"):
            jobs.edit_scheduled_post(self.user, post_id, self.schedule(NOW - 1), NOW)
        with self.assertRaisesRegex(jobs.ScheduleError, "unavailable"):
            self.submit(account=self.other_account)
        self.assertFalse(jobs.edit_scheduled_post(self.user, post_id, self.schedule(account=self.other_account), NOW))
        self.assertFalse(jobs.edit_scheduled_post(self.other, post_id, self.schedule(account=self.other_account), NOW))
        self.assertFalse(jobs.cancel_scheduled_post(self.other, post_id, NOW))
        self.assertIsNone(jobs.get_scheduled_post(self.other, post_id))
        self.assertEqual(jobs.get_upcoming_posts(self.other), [])

    def test_timezone_offsets_and_daylight_saving(self):
        parsed = jobs.parse_schedule(self.account, "Test", "2030-06-01T06:30", "Asia/Kolkata")
        self.assertEqual(parsed.timestamp, NOW + 3600)
        with self.assertRaisesRegex(jobs.ScheduleError, "does not exist"):
            jobs.parse_schedule(self.account, "Test", "2030-03-10T02:30", "America/New_York")
        with self.assertRaisesRegex(jobs.ScheduleError, "occurs twice"):
            jobs.parse_schedule(self.account, "Test", "2030-11-03T01:30", "America/New_York")
        earlier = jobs.parse_schedule(self.account, "Test", "2030-11-03T01:30", "America/New_York", "earlier")
        later = jobs.parse_schedule(self.account, "Test", "2030-11-03T01:30", "America/New_York", "later")
        self.assertEqual(later.timestamp - earlier.timestamp, 3600)
        self.assertEqual(jobs.local_datetime(later.timestamp, later.timezone).fold, 1)

    def test_invalid_time_timezone_and_content(self):
        for value, zone, text, error in (
            ("not-a-date", "UTC", "Text", "valid local date"),
            ("2030-06-01T06:30", "Bad/Zone", "Text", "IANA timezone"),
            ("2030-06-01T06:30", "UTC", "   ", "cannot be empty"),
            ("2030-06-01T06:30", "UTC", "x" * 3001, "cannot exceed"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(jobs.ScheduleError, error):
                jobs.parse_schedule(self.account, text, value, zone)


class ScheduledWorkerTests(ScheduleDatabaseCase):
    def process(self, at=NOW + 60):
        return worker.process_one(lambda: at)

    def test_due_order_and_future_posts(self):
        later = self.submit(NOW + 120)
        first = self.submit(NOW + 60)
        self.assertFalse(self.process(NOW))
        with patch.object(worker, "publish_text_post_for_member", return_value="synthetic-id") as publish:
            self.assertTrue(self.process())
            self.assertFalse(self.process())
            publish.assert_called_once_with("A scheduled post", "synthetic-token", "test-member")
        self.assertEqual(self.row(first)["status"], "published")
        self.assertEqual(self.row(first)["linkedin_post_id"], "synthetic-id")
        self.assertIsNotNone(self.row(first)["published_at"])
        self.assertEqual(self.row(later)["status"], "scheduled")

    def test_concurrent_workers_dispatch_once(self):
        post_id = self.submit()
        barrier = Barrier(2)

        def process():
            barrier.wait(timeout=5)
            return self.process()

        with patch.object(
            worker, "publish_text_post_for_member", return_value="synthetic-id"
        ) as publish, ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: process(), range(2)))
        self.assertEqual(sum(results), 1)
        publish.assert_called_once()
        self.assertEqual(self.row(post_id)["attempt_count"], 1)

    def test_interruption_before_dispatch_reclaims_expired_claim(self):
        post_id = self.submit()
        claim = jobs.claim_due_post(NOW + 60, 10)
        self.assertFalse(self.process(NOW + 69))
        replacement = jobs.claim_due_post(NOW + 70, 10)
        self.assertNotEqual(claim.token, replacement.token)
        self.assertIsNone(jobs.authorize_scheduled_dispatch(claim, lambda: NOW + 70, 180))
        self.assertEqual(self.row(post_id)["attempt_count"], 0)
        with patch.object(worker, "publish_text_post_for_member", return_value="synthetic-id") as publish:
            self.assertTrue(self.process(NOW + 80))
        publish.assert_called_once()

    def test_interruption_after_dispatch_is_uncertain_and_never_reclaimed(self):
        post_id = self.submit()
        claim = jobs.claim_due_post(NOW + 60, 10)
        self.assertIsNotNone(jobs.authorize_scheduled_dispatch(claim, lambda: NOW + 60, 20))
        with patch.object(worker, "publish_text_post_for_member") as publish:
            self.assertFalse(self.process(NOW + 79))
            self.assertTrue(self.process(NOW + 80))
            self.assertFalse(self.process(NOW + 500))
        publish.assert_not_called()
        self.assertEqual(self.row(post_id)["status"], "uncertain")
        self.assertFalse(jobs.finish_dispatch(claim, jobs.Outcome("published"), NOW + 600))

    def test_edit_or_cancellation_invalidates_a_pre_dispatch_claim(self):
        post_id = self.submit()
        first_claim = jobs.claim_due_post(NOW + 60, 60)
        self.assertTrue(jobs.edit_scheduled_post(self.user, post_id, self.schedule(NOW + 90), NOW + 60))
        self.assertIsNone(jobs.authorize_scheduled_dispatch(first_claim, lambda: NOW + 61, 180))
        second_claim = jobs.claim_due_post(NOW + 90, 60)
        self.assertTrue(jobs.cancel_scheduled_post(self.user, post_id, NOW + 90))
        self.assertIsNone(jobs.authorize_scheduled_dispatch(second_claim, lambda: NOW + 91, 180))
        self.assertEqual(self.row(post_id)["status"], "cancelled")

    def test_disconnect_before_dispatch_and_expired_credentials(self):
        disconnected = self.submit()
        expiring_account = self.connection_for(self.other, expires_in=0)
        expired, _ = jobs.create_scheduled_post(
            self.other, str(uuid4()), self.schedule(account=expiring_account), NOW
        )
        claim = jobs.claim_due_post(NOW + 60, 60)
        self.assertEqual(claim.post_id, disconnected)
        db.delete_connection_for_user(self.account, self.user)
        with patch.object(jobs, "decrypt_access_token") as decrypt, patch.object(
            worker, "publish_text_post_for_member"
        ) as publish:
            self.assertIsNone(jobs.authorize_scheduled_dispatch(claim, lambda: NOW + 60, 180))
            self.assertTrue(self.process())
        decrypt.assert_not_called()
        publish.assert_not_called()
        self.assertIn("disconnected", self.row(disconnected)["error_message"])
        self.assertIn("expired", jobs.get_scheduled_post(self.other, expired)["error_message"])

    def test_disconnect_after_authorization_preserves_history_and_prevents_edits(self):
        post_id = self.submit()

        def send(*args):
            # Independent writes also verify that no worker write transaction spans the request.
            self.assertFalse(jobs.cancel_scheduled_post(self.user, post_id, NOW + 60))
            self.assertFalse(jobs.edit_scheduled_post(self.user, post_id, self.schedule(NOW + 120), NOW + 60))
            db.delete_connection_for_user(self.account, self.user)
            return "synthetic-id"

        with patch.object(worker, "publish_text_post_for_member", side_effect=send) as publish:
            self.assertTrue(self.process())
        publish.assert_called_once()
        self.assertEqual(self.row(post_id)["status"], "published")
        self.assertIsNone(self.row(post_id)["connection_id"])

    def test_known_rejections_and_uncertainty_are_terminal(self):
        for error, status, feedback in (
            (LinkedInPublishError(401), "failed", "Reconnect"),
            (LinkedInPublishError(422), "failed", "HTTP 422"),
            (LinkedInPublishUncertainError(503), "uncertain", "may have been published"),
            (RuntimeError("synthetic private detail"), "uncertain", "may have been published"),
        ):
            with self.subTest(status=status, error=type(error)):
                post_id = self.submit()
                with patch.object(worker, "publish_text_post_for_member", side_effect=error) as publish:
                    self.assertTrue(self.process())
                    self.assertFalse(self.process(NOW + 100_000))
                publish.assert_called_once()
                row = self.row(post_id)
                self.assertEqual(row["status"], status)
                self.assertIn(feedback, row["error_message"])
                self.assertNotIn("private detail", row["error_message"])

    def test_rate_limit_retry_after_backoff_and_attempt_limit(self):
        post_id = self.submit()
        due = NOW + 60
        retry_header = format_datetime(datetime.fromtimestamp(due + 1200, UTC), usegmt=True)
        outcomes = [LinkedInPublishError(429, retry_after=retry_header)] + [LinkedInPublishError(429)] * 2
        with patch.object(worker, "publish_text_post_for_member", side_effect=outcomes) as publish:
            self.assertTrue(self.process(due))
            self.assertEqual(self.row(post_id)["next_attempt_at"], due + 1200)
            self.assertFalse(self.process(due + 1199))
            self.assertTrue(self.process(due + 1200))
            self.assertEqual(self.row(post_id)["next_attempt_at"], due + 3000)
            self.assertTrue(self.process(due + 3000))
            self.assertFalse(self.process(due + 5000))
        self.assertEqual(publish.call_count, 3)
        row = self.row(post_id)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempt_count"], 3)
        self.assertEqual(row["scheduled_at"], due)

    def test_retry_after_larger_than_policy_cap_is_never_retried_early(self):
        post_id = self.submit()
        error = LinkedInPublishError(429, retry_after=str(worker.MAX_RETRY_DELAY + 1))
        with patch.object(worker, "publish_text_post_for_member", side_effect=error) as publish:
            self.assertTrue(self.process())
            self.assertFalse(self.process(NOW + 100_000))
        publish.assert_called_once()
        self.assertEqual(self.row(post_id)["status"], "failed")
        self.assertIsNone(self.row(post_id)["next_attempt_at"])

    def test_persistent_history_write_failure_never_resends(self):
        post_id = self.submit()
        with patch.object(
            worker, "publish_text_post_for_member", return_value="synthetic-id"
        ) as publish, patch.object(
            worker, "finish_dispatch", side_effect=sqlite3.OperationalError("synthetic detail")
        ) as finish:
            self.assertTrue(self.process())
            self.assertEqual(finish.call_count, 2)
            self.assertEqual(self.row(post_id)["status"], "publishing")
            self.assertTrue(self.process(NOW + 60 + worker.DISPATCH_SECONDS))
            self.assertFalse(self.process(NOW + 1000))
        publish.assert_called_once()
        self.assertEqual(self.row(post_id)["status"], "uncertain")

    def test_worker_once_drains_and_requires_the_scheduling_migration(self):
        with patch.object(worker, "load_dotenv"), patch.object(worker.signal, "signal"), patch.object(
            worker, "publish_text_post_for_member"
        ) as publish:
            self.assertEqual(worker.main(["--once"]), 0)
            command.downgrade(self.config, OLD_REVISION)
            self.assertEqual(worker.main(["--once"]), 1)
        publish.assert_not_called()

    def test_database_contention_and_graceful_stop(self):
        error = sqlite3.OperationalError("synthetic contention")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with patch.object(worker, "process_one", side_effect=error) as process:
            stopped = Event()
            stopped.set()
            self.assertEqual(worker.run_worker(stopped, 1), 0)
            process.assert_not_called()
            self.assertEqual(worker.run_worker(Event(), 1, once=True), 1)


class DashboardSchedulingTests(ScheduleDatabaseCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(web_app.app.config, {
            "TESTING": True,
            "WTF_CSRF_ENABLED": True,
        }))

    def login(self, user):
        client = web_app.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user
        return client

    def form_for(self, client, url="/schedule", *, text="Dashboard scheduled post"):
        response = client.get(url)
        html = response.get_data(as_text=True)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
        submission = re.search(r'name="submission_id" value="([^"]+)"', html)
        form = {
            "csrf_token": csrf, "connection_id": self.account, "text": text,
            "local_time": "2030-06-01T05:31", "timezone": "Asia/Kolkata",
            "confirm_schedule": "yes",
        }
        if submission:
            form["submission_id"] = submission.group(1)
        return form

    def test_dashboard_to_worker_result_and_user_isolation(self):
        client = self.login(self.user)
        form = self.form_for(client)
        with patch.object(web_app, "time", return_value=NOW), patch.object(
            worker, "publish_text_post_for_member", return_value="synthetic-id"
        ) as publish:
            response = client.post("/schedule", data=form, follow_redirects=True)
            self.assertIn(b"Post scheduled", response.data)
            self.assertIn(b"Asia/Kolkata", response.data)
            post_id = jobs.get_upcoming_posts(self.user)[0]["id"]
            duplicate = client.post("/schedule", data=form, follow_redirects=True)
            self.assertIn(b"already submitted", duplicate.data)
            other = self.login(self.other)
            other_form = self.form_for(other)
            edit = other.post(f"/schedule/{post_id}/edit", data=other_form, follow_redirects=True)
            self.assertIn(b"unavailable for editing", edit.data)
            cancel = other.post(f"/schedule/{post_id}/cancel", data=other_form, follow_redirects=True)
            self.assertIn(b"unavailable for cancellation", cancel.data)
            self.assertNotIn(b"Dashboard scheduled post", cancel.data)
            self.assertTrue(worker.process_one(lambda: NOW + 60))
            self.assertFalse(worker.process_one(lambda: NOW + 60))
        publish.assert_called_once()
        dashboard = client.get("/dashboard")
        self.assertIn(b"synthetic-id", dashboard.data)
        self.assertIn(b"No upcoming posts", dashboard.data)

    def test_schedule_confirmation_validation_edit_and_cancel(self):
        client = self.login(self.user)
        form = self.form_for(client)
        no_csrf = {key: value for key, value in form.items() if key != "csrf_token"}
        self.assertEqual(client.post("/schedule", data=no_csrf).status_code, 400)
        with patch.object(web_app, "time", return_value=NOW):
            response = client.post("/schedule", data={**form, "confirm_schedule": ""})
            self.assertEqual(response.status_code, 400)
            self.assertIn(b"Confirm the schedule", response.data)
            response = client.post("/schedule", data={**form, "local_time": "2030-06-01T05:29"})
            self.assertIn(b"in the future", response.data)
            client.post("/schedule", data=form)
            post_id = jobs.get_upcoming_posts(self.user)[0]["id"]
            edit_url = f"/schedule/{post_id}/edit"
            edit = self.form_for(client, edit_url, text="Edited dashboard post")
            response = client.post(edit_url, data={**edit, "local_time": "2030-06-01T05:32"}, follow_redirects=True)
            self.assertIn(b"Schedule updated", response.data)
            response = client.post(
                f"/schedule/{post_id}/cancel", data={"csrf_token": edit["csrf_token"]}, follow_redirects=True
            )
            self.assertIn(b"Schedule cancelled", response.data)
        self.assertEqual(self.row(post_id)["status"], "cancelled")
        self.assertEqual(self.row(post_id)["post_text"], "Edited dashboard post")

    def test_dashboard_shows_retry_and_uncertain_history(self):
        post_id = self.submit()
        client = self.login(self.user)
        due = NOW + 60
        with patch.object(worker, "publish_text_post_for_member", side_effect=LinkedInPublishError(429)):
            worker.process_one(lambda: due)
        dashboard = client.get("/dashboard")
        self.assertIn(b"Next retry", dashboard.data)
        self.assertIn(b"Retry scheduled", dashboard.data)
        self.assertNotIn(b"Cancel schedule", dashboard.data)
        with patch.object(worker, "publish_text_post_for_member", side_effect=LinkedInPublishUncertainError):
            worker.process_one(lambda: due + worker.BACKOFF_SECONDS)
        dashboard = client.get("/dashboard")
        self.assertIn(b"Check LinkedIn before submitting again", dashboard.data)
        self.assertIn(b"No upcoming posts", dashboard.data)
        self.assertEqual(self.row(post_id)["status"], "uncertain")
