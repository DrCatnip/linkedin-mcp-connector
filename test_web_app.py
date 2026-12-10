import os
import re
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
import requests
from werkzeug.security import generate_password_hash

TEST_SETTINGS = {
    "APP_ENV": "development",
    "FLASK_SECRET_KEY": "test-only-flask-secret",
    "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "SESSION_LIFETIME_HOURS": "12",
}
ALEMBIC_CONFIG = Path(__file__).with_name("alembic.ini")

with patch.dict(os.environ, TEST_SETTINGS), patch("dotenv.load_dotenv", return_value=False):
    import web_app

import saas_db
import linkedin_client
from linkedin_client import (
    LinkedInPublishError,
    LinkedInPublishUncertainError,
)


class PublishingDashboardTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.database_path = Path(directory) / "test.db"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    **TEST_SETTINGS,
                    "DATABASE_PATH": str(self.database_path),
                    "MIGRATION_DATABASE_PATH": str(self.database_path),
                },
            )
        )
        self.enterContext(
            patch.object(
                requests.sessions.Session,
                "request",
                side_effect=AssertionError("Unexpected outbound HTTP request"),
            )
        )
        command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
        saas_db.initialize_database()

        self.app = web_app.app
        self.app.config.update(
            TESTING=True,
            WTF_CSRF_ENABLED=True,
        )
        self.client = self.app.test_client()
        self.submission_id = str(uuid4())

        self.first_user_id = saas_db.create_user(
            "first@example.test",
            "test-password-hash",
        )
        self.second_user_id = saas_db.create_user(
            "second@example.test",
            "test-password-hash",
        )
        self.unconnected_user_id = saas_db.create_user(
            "unconnected@example.test",
            "test-password-hash",
        )
        self.first_connection_id = self.add_connection(
            self.first_user_id,
            "first-member",
            "first-private-token",
        )
        self.second_connection_id = self.add_connection(
            self.second_user_id,
            "second-member",
            "second-private-token",
        )

    @staticmethod
    def add_connection(user_id, member_id, token):
        saas_db.save_connection(
            user_id=user_id,
            linkedin_sub=member_id,
            name=member_id,
            email=None,
            access_token=token,
            expires_in=3600,
        )
        with saas_db.get_connection() as connection:
            return connection.execute(
                "SELECT id FROM linkedin_connections WHERE user_id = ? AND linkedin_sub = ?",
                (user_id, member_id),
            ).fetchone()["id"]

    def login_as(self, user_id):
        with self.client.session_transaction() as user_session:
            user_session["user_id"] = user_id
        response = self.client.get("/dashboard")
        csrf_token = re.search(
            r'name="csrf_token" value="([^"]+)"',
            response.get_data(as_text=True),
        ).group(1)
        match = re.search(
            r'name="submission_id" value="([^"]+)"', response.get_data(as_text=True)
        )
        if match:
            self.submission_id = match.group(1)
        return csrf_token

    def post_data(self, csrf_token, connection_id, text="A post"):
        return {
            "csrf_token": csrf_token,
            "connection_id": str(connection_id),
            "text": text,
            "confirm_publish": "yes",
            "submission_id": self.submission_id,
        }

    def test_login_uses_secure_session_defaults_and_permanent_lifetime(self):
        user_id = saas_db.create_user(
            "session@example.test",
            generate_password_hash("test-password-123"),
        )
        login_page = self.client.get("/login")
        csrf_token = re.search(
            r'name="csrf_token" value="([^"]+)"',
            login_page.get_data(as_text=True),
        ).group(1)

        response = self.client.post(
            "/login",
            data={
                "csrf_token": csrf_token,
                "email": "session@example.test",
                "password": "test-password-123",
            },
        )

        self.assertEqual(response.status_code, 302)
        cookie = response.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("Expires=", cookie)
        self.assertNotIn("; Secure", cookie)
        with self.client.session_transaction() as user_session:
            self.assertTrue(user_session.permanent)
            self.assertEqual(user_session["user_id"], user_id)

    def test_unauthenticated_user_cannot_publish(self):
        login_page = self.client.get("/login")
        csrf_token = re.search(
            r'name="csrf_token" value="([^"]+)"',
            login_page.get_data(as_text=True),
        ).group(1)

        response = self.client.post(
            "/publish",
            data=self.post_data(
                csrf_token,
                self.first_connection_id,
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/login")

    def test_publish_requires_csrf_token(self):
        self.login_as(self.first_user_id)
        response = self.client.post(
            "/publish",
            data={
                "connection_id": self.first_connection_id,
                "text": "A post",
                "confirm_publish": "yes",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_customer_without_connection_cannot_publish(self):
        csrf_token = self.login_as(self.unconnected_user_id)
        with patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish",
                data=self.post_data(csrf_token, self.first_connection_id),
            )

        self.assertEqual(response.status_code, 302)
        publish.assert_not_called()

    def test_customer_cannot_publish_through_another_users_connection(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish",
                data=self.post_data(csrf_token, self.second_connection_id),
            )

        self.assertEqual(response.status_code, 302)
        publish.assert_not_called()
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id), [])

    def test_empty_post_is_rejected(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish",
                data=self.post_data(
                    csrf_token,
                    self.first_connection_id,
                    "   \n ",
                ),
                follow_redirects=True,
            )

        self.assertIn(b"Write a post before publishing.", response.data)
        publish.assert_not_called()
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id), [])

    def test_post_over_limit_is_rejected(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish",
                data=self.post_data(
                    csrf_token,
                    self.first_connection_id,
                    "x" * (web_app.MAX_POST_LENGTH + 1),
                ),
                follow_redirects=True,
            )

        self.assertIn(b"characters or fewer", response.data)
        publish.assert_not_called()
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id), [])

    def test_live_preview_does_not_publish(self):
        self.login_as(self.first_user_id)
        with patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.get("/dashboard")

        self.assertIn(b'id="post-preview"', response.data)
        self.assertIn(b"updatePreview", response.data)
        publish.assert_not_called()

    def test_publish_requires_confirmation(self):
        csrf_token = self.login_as(self.first_user_id)
        data = self.post_data(csrf_token, self.first_connection_id)
        data.pop("confirm_publish")
        with patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish",
                data=data,
                follow_redirects=True,
            )

        self.assertIn(b"Confirm the publishing prompt", response.data)
        publish.assert_not_called()
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id), [])

    def test_successful_publish_is_recorded_without_exposing_token(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(
            web_app,
            "publish_text_post_for_member",
            return_value="urn:li:share:123",
        ) as publish:
            response = self.client.post(
                "/publish",
                data=self.post_data(csrf_token, self.first_connection_id),
                follow_redirects=True,
            )

        publish.assert_called_once_with(
            "A post",
            "first-private-token",
            "first-member",
        )
        self.assertIn(b"published successfully", response.data)
        self.assertNotIn(b"first-private-token", response.data)
        history = saas_db.get_posts_for_user(self.first_user_id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "published")
        self.assertEqual(history[0]["post_text"], "A post")
        self.assertEqual(
            history[0]["linkedin_post_id"],
            "urn:li:share:123",
        )
        self.assertIsNotNone(history[0]["published_at"])
        self.assertEqual(saas_db.get_posts_for_user(self.second_user_id), [])

    def test_history_escapes_post_text(self):
        post_id = saas_db.create_post_attempt(
            self.first_user_id,
            self.first_connection_id,
            "<script>alert(1)</script>",
        )
        saas_db.update_post_attempt(
            post_id,
            self.first_user_id,
            "published",
            linkedin_post_id="post-1",
        )
        self.login_as(self.first_user_id)

        response = self.client.get("/dashboard")

        self.assertIn(b"&lt;script&gt;alert(1)&lt;/script&gt;", response.data)
        self.assertNotIn(b"<script>alert(1)</script>", response.data)

    def test_disconnect_preserves_post_history(self):
        post_id = saas_db.create_post_attempt(
            self.first_user_id,
            self.first_connection_id,
            "Preserve this history",
        )
        saas_db.update_post_attempt(
            post_id,
            self.first_user_id,
            "published",
            linkedin_post_id="post-123",
        )
        csrf_token = self.login_as(self.first_user_id)

        response = self.client.post(
            f"/disconnect/{self.first_connection_id}",
            data={"csrf_token": csrf_token},
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        history = saas_db.get_posts_for_user(self.first_user_id)
        self.assertEqual(len(history), 1)
        self.assertIsNone(history[0]["connection_id"])
        self.assertEqual(history[0]["post_text"], "Preserve this history")
        self.assertEqual(history[0]["status"], "published")
        self.assertEqual(history[0]["linkedin_post_id"], "post-123")
        with saas_db.get_connection() as connection:
            post = connection.execute(
                "SELECT user_id FROM linkedin_posts WHERE id = ?",
                (post_id,),
            ).fetchone()
        self.assertEqual(post["user_id"], self.first_user_id)

    def test_unexpected_error_does_not_log_access_token(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(
            web_app,
            "publish_text_post_for_member",
            side_effect=RuntimeError("first-private-token"),
        ):
            with self.assertLogs(web_app.app.logger, level="ERROR") as logs:
                response = self.client.post(
                    "/publish",
                    data=self.post_data(
                        csrf_token,
                        self.first_connection_id,
                    ),
                    follow_redirects=True,
                )

        self.assertNotIn(b"first-private-token", response.data)
        self.assertNotIn("first-private-token", "\n".join(logs.output))

    def test_confirmed_publish_with_history_failure_warns_against_retry(self):
        csrf_token = self.login_as(self.first_user_id)
        form = self.post_data(csrf_token, self.first_connection_id)
        with patch.object(
            web_app,
            "publish_text_post_for_member",
            return_value="post-123",
        ) as publish, patch.object(
            web_app,
            "update_post_attempt",
            side_effect=sqlite3.OperationalError("database unavailable"),
        ) as save:
            response = self.client.post(
                "/publish",
                data=form,
                follow_redirects=True,
            )
            self.assertEqual(save.call_count, 2)
            replay = self.client.post("/publish", data=form, follow_redirects=True)
            publish.assert_called_once()

        self.assertIn(b"LinkedIn confirmed the post", response.data)
        self.assertIn(b"Check LinkedIn before trying again", response.data)
        self.assertNotIn(b"published successfully", response.data)
        self.assertIn(b"already exists", replay.data)
        history = saas_db.get_posts_for_user(self.first_user_id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "publishing")
        self.assertIn(f'Attempt #{history[0]["id"]}'.encode(), response.data)

    def test_local_history_write_is_retried_without_resending(self):
        csrf_token = self.login_as(self.first_user_id)

        def intermittent_write(*args, **kwargs):
            if save.call_count == 1:
                raise sqlite3.OperationalError("temporary lock")
            return saas_db.update_post_attempt(*args, **kwargs)

        with patch.object(
            web_app, "publish_text_post_for_member", return_value="post-123"
        ) as publish, patch.object(
            web_app, "update_post_attempt", side_effect=intermittent_write
        ) as save:
            response = self.client.post(
                "/publish", data=self.post_data(csrf_token, self.first_connection_id),
                follow_redirects=True,
            )
        publish.assert_called_once()
        self.assertEqual(save.call_count, 2)
        self.assertIn(b"published successfully", response.data)
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id)[0]["status"], "published")

    def test_uncertain_publish_warns_even_when_history_write_fails(self):
        csrf_token = self.login_as(self.first_user_id)
        form = self.post_data(csrf_token, self.first_connection_id)
        with patch.object(
            web_app, "publish_text_post_for_member", side_effect=LinkedInPublishUncertainError
        ) as publish, patch.object(
            web_app, "update_post_attempt", side_effect=sqlite3.OperationalError("private error")
        ) as save, patch.object(
            web_app, "get_posts_for_user", side_effect=sqlite3.OperationalError("cannot read")
        ):
            response = self.client.post("/publish", data=form, follow_redirects=True)
        publish.assert_called_once()
        self.assertEqual(save.call_count, 2)
        self.assertIn(b"may have been published", response.data)
        self.assertIn(b"could not be saved", response.data)
        self.assertNotIn(b"private error", response.data)
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id)[0]["status"], "publishing")

    def test_known_rejection_remains_a_rejection_when_history_write_fails(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(
            web_app, "publish_text_post_for_member", side_effect=LinkedInPublishError(401)
        ) as publish, patch.object(
            web_app, "update_post_attempt", side_effect=sqlite3.OperationalError
        ):
            response = self.client.post(
                "/publish", data=self.post_data(csrf_token, self.first_connection_id),
                follow_redirects=True,
            )
        publish.assert_called_once()
        self.assertIn(b"LinkedIn rejected the connection", response.data)
        self.assertIn(b"could not be saved", response.data)
        self.assertNotIn(b"may have been published", response.data)

    def test_failed_publish_is_recorded_and_token_is_not_exposed(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(
            web_app,
            "publish_text_post_for_member",
            side_effect=LinkedInPublishError(401),
        ):
            with self.assertNoLogs(web_app.app.logger, level="ERROR"):
                response = self.client.post(
                    "/publish",
                    data=self.post_data(
                        csrf_token,
                        self.first_connection_id,
                    ),
                    follow_redirects=True,
                )

        self.assertIn(b"Reconnect your account", response.data)
        self.assertNotIn(b"first-private-token", response.data)
        history = saas_db.get_posts_for_user(self.first_user_id)
        self.assertEqual(history[0]["status"], "failed")
        self.assertIn("Reconnect", history[0]["error_message"])
        self.assertIsNone(history[0]["published_at"])

    def test_inconclusive_publish_is_not_retried_or_reported_as_success(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(
            web_app,
            "publish_text_post_for_member",
            side_effect=LinkedInPublishUncertainError(),
        ) as publish:
            response = self.client.post(
                "/publish",
                data=self.post_data(csrf_token, self.first_connection_id),
                follow_redirects=True,
            )

        publish.assert_called_once()
        self.assertIn(b"may have been published", response.data)
        self.assertNotIn(b"published successfully", response.data)
        history = saas_db.get_posts_for_user(self.first_user_id)
        self.assertEqual(history[0]["status"], "uncertain")

    def test_duplicate_submission_gets_one_attempt(self):
        csrf_token = self.login_as(self.first_user_id)
        form = self.post_data(csrf_token, self.first_connection_id)
        with patch.object(web_app, "publish_text_post_for_member", return_value="post-123") as publish:
            self.client.post("/publish", data=form)
            response = self.client.post("/publish", data=form, follow_redirects=True)
        publish.assert_called_once()
        self.assertIn(b"already submitted", response.data)
        self.assertEqual(len(saas_db.get_posts_for_user(self.first_user_id)), 1)

    def test_concurrent_duplicate_submissions_dispatch_once(self):
        csrf_token = self.login_as(self.first_user_id)
        form = self.post_data(csrf_token, self.first_connection_id)
        session_cookie = self.client.get_cookie(self.app.config["SESSION_COOKIE_NAME"])
        dispatch_started = Event()
        release_dispatch = Event()

        def publish_post(*args):
            dispatch_started.set()
            if not release_dispatch.wait(5):
                raise AssertionError("Concurrent duplicate did not finish")
            return "post-123"

        def submit():
            client = self.app.test_client()
            client.set_cookie(session_cookie.key, session_cookie.value)
            return client.post("/publish", data=form, follow_redirects=True)

        with patch.object(
            web_app, "publish_text_post_for_member", side_effect=publish_post
        ) as publish, ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(submit)
            try:
                self.assertTrue(dispatch_started.wait(5))
                second = executor.submit(submit).result(timeout=5)
                self.assertIn(b"already exists", second.data)
            finally:
                release_dispatch.set()
            self.assertIn(b"published successfully", first.result(timeout=5).data)
        publish.assert_called_once()
        self.assertEqual(len(saas_db.get_posts_for_user(self.first_user_id)), 1)

    def test_submission_id_rejects_conflicting_text_or_account(self):
        self.enterContext(patch.dict(os.environ, {"BILLING_PLANS_JSON": '{"free":{"accounts":2}}'}))
        other_connection = self.add_connection(self.first_user_id, "other-member", "other-token")
        csrf_token = self.login_as(self.first_user_id)
        form = self.post_data(csrf_token, self.first_connection_id)
        with patch.object(web_app, "publish_text_post_for_member", return_value="post-123") as publish:
            self.client.post("/publish", data=form)
            for change in ({"text": "Changed text"}, {"connection_id": other_connection}):
                response = self.client.post("/publish", data={**form, **change}, follow_redirects=True)
                self.assertIn(b"tied to a different post or account", response.data)
        publish.assert_called_once()
        self.assertEqual(len(saas_db.get_posts_for_user(self.first_user_id)), 1)

    def test_fresh_confirmation_allows_identical_text(self):
        csrf_token = self.login_as(self.first_user_id)
        first_form = self.post_data(csrf_token, self.first_connection_id)
        with patch.object(web_app, "publish_text_post_for_member", side_effect=["post-1", "post-2"]) as publish:
            self.client.post("/publish", data=first_form)
            csrf_token = self.login_as(self.first_user_id)
            second_form = self.post_data(csrf_token, self.first_connection_id)
            self.assertNotEqual(first_form["submission_id"], second_form["submission_id"])
            self.client.post("/publish", data=second_form)
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(len(saas_db.get_posts_for_user(self.first_user_id)), 2)

    def test_submission_ids_connection_mutation_and_history_are_user_scoped(self):
        csrf_token = self.login_as(self.first_user_id)
        first_form = self.post_data(csrf_token, self.first_connection_id, "First user post")
        with patch.object(web_app, "publish_text_post_for_member", return_value="post-123") as publish:
            self.client.post("/publish", data=first_form)
            csrf_token = self.login_as(self.second_user_id)
            rejected = self.client.post(
                "/publish",
                data={**first_form, "csrf_token": csrf_token},
                follow_redirects=True,
            )
            self.assertIn(b"account is unavailable", rejected.data)
            self.assertNotIn(b"First user post", rejected.data)
            self.client.post(
                f"/disconnect/{self.first_connection_id}", data={"csrf_token": csrf_token}
            )
            second_form = self.post_data(csrf_token, self.second_connection_id, "Second user post")
            second_form["submission_id"] = first_form["submission_id"]
            response = self.client.post("/publish", data=second_form, follow_redirects=True)
            self.assertIn(b"Second user post", response.data)
            self.assertNotIn(b"First user post", response.data)
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(len(saas_db.get_connections_for_user(self.first_user_id)), 1)
        self.assertEqual(len(saas_db.get_posts_for_user(self.first_user_id)), 1)
        self.assertEqual(len(saas_db.get_posts_for_user(self.second_user_id)), 1)

    def test_disconnect_before_attempt_creation_prevents_dispatch(self):
        csrf_token = self.login_as(self.first_user_id)
        saas_db.delete_connection_for_user(self.first_connection_id, self.first_user_id)
        with patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish", data=self.post_data(csrf_token, self.first_connection_id),
                follow_redirects=True,
            )
        publish.assert_not_called()
        self.assertIn(b"account is unavailable", response.data)
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id), [])

    def test_reservation_integrity_error_is_sanitized_and_prevents_dispatch(self):
        csrf_token = self.login_as(self.first_user_id)
        with patch.object(
            web_app, "get_or_create_post_submission",
            side_effect=sqlite3.IntegrityError("private database error"),
        ), patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish", data=self.post_data(csrf_token, self.first_connection_id),
                follow_redirects=True,
            )
        publish.assert_not_called()
        self.assertIn(b"publishing attempt could not be saved", response.data)
        self.assertNotIn(b"private database error", response.data)
        self.assertEqual(saas_db.get_posts_for_user(self.first_user_id), [])

    def test_disconnect_before_dispatch_authorization_prevents_sending(self):
        csrf_token = self.login_as(self.first_user_id)

        def disconnect_before_authorizing(post_id, user_id):
            saas_db.delete_connection_for_user(self.first_connection_id, self.first_user_id)
            return saas_db.authorize_post_dispatch(post_id, user_id)

        with patch.object(
            web_app, "authorize_post_dispatch", side_effect=disconnect_before_authorizing
        ), patch.object(web_app, "publish_text_post_for_member") as publish:
            response = self.client.post(
                "/publish", data=self.post_data(csrf_token, self.first_connection_id),
                follow_redirects=True,
            )
        publish.assert_not_called()
        self.assertIn(b"disconnected before publishing", response.data)
        post = saas_db.get_posts_for_user(self.first_user_id)[0]
        self.assertEqual(post["status"], "failed")
        self.assertIsNone(post["connection_id"])

    def test_disconnect_after_dispatch_authorization_preserves_outcome(self):
        csrf_token = self.login_as(self.first_user_id)
        form = self.post_data(csrf_token, self.first_connection_id)

        def disconnect_after_authorizing(post_id, user_id):
            credentials = saas_db.authorize_post_dispatch(post_id, user_id)
            saas_db.delete_connection_for_user(self.first_connection_id, self.first_user_id)
            return credentials

        with patch.object(
            web_app, "authorize_post_dispatch", side_effect=disconnect_after_authorizing
        ), patch.object(web_app, "publish_text_post_for_member", return_value="post-123") as publish:
            self.client.post("/publish", data=form)
            replay = self.client.post("/publish", data=form, follow_redirects=True)
            conflict = self.client.post(
                "/publish", data={**form, "text": "Changed after disconnect"}, follow_redirects=True
            )
        publish.assert_called_once()
        self.assertIn(b"already submitted", replay.data)
        self.assertIn(b"tied to a different post or account", conflict.data)
        post = saas_db.get_posts_for_user(self.first_user_id)[0]
        self.assertEqual(post["status"], "published")
        self.assertEqual(post["linkedin_post_id"], "post-123")
        self.assertIsNone(post["connection_id"])


class LinkedInClientTests(unittest.TestCase):
    def test_posts_api_uses_selected_member_author(self):
        response = type(
            "Response",
            (),
            {
                "status_code": 201,
                "headers": {"x-restli-id": "urn:li:share:456"},
            },
        )()
        with patch.object(
            linkedin_client.requests,
            "post",
            return_value=response,
        ) as post_request:
            post_id = linkedin_client.publish_text_post_for_member(
                "Hello",
                "private-token",
                "member-456",
            )

        self.assertEqual(post_id, "urn:li:share:456")
        self.assertEqual(
            post_request.call_args.kwargs["json"]["author"],
            "urn:li:person:member-456",
        )
        self.assertEqual(
            post_request.call_args.kwargs["headers"]["Authorization"],
            "Bearer private-token",
        )
        self.assertFalse(post_request.call_args.kwargs["allow_redirects"])

    def test_unexpected_publish_response_is_inconclusive(self):
        for status_code in (202, 307, 408, 503):
            with self.subTest(status_code=status_code), patch.object(
                linkedin_client.requests, "post"
            ) as post_request:
                post_request.return_value.status_code = status_code
                with self.assertRaises(LinkedInPublishUncertainError):
                    linkedin_client.publish_text_post_for_member("Hello", "test-token", "member")
                post_request.assert_called_once()

    def test_timeout_is_classified_as_inconclusive_without_retry(self):
        with patch.object(
            linkedin_client.requests,
            "post",
            side_effect=requests.Timeout(),
        ) as post_request:
            with self.assertRaises(LinkedInPublishUncertainError):
                linkedin_client.publish_text_post_for_member(
                    "Hello",
                    "private-token",
                    "member-456",
                )

        post_request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
