import json
import os
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from flask import Flask, request
from werkzeug.security import generate_password_hash

import billing
import billing_admin
import operator_tools
import saas_db as db
from remote_oauth import RemoteSettings
from security_controls import canonical_address, limit_allowed
import mcp_store
from test_billing import PROVIDER_ENV, checkout
from test_web_app import TEST_SETTINGS, web_app
from wsgi import use_trusted_client_address


class LaunchSecurityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = str(self.root / "launch.sqlite3")
        self.enterContext(patch.dict(os.environ, {**TEST_SETTINGS, "DATABASE_PATH": self.path,
                                                "MIGRATION_DATABASE_PATH": self.path}))
        self.enterContext(patch.dict(web_app.app.config, {"TESTING": True, "APP_ENV": "development", "REMOTE_MCP": None}))
        command.upgrade(Config("alembic.ini"), "head")
        self.owner = db.create_user("launch-security@example.test", generate_password_hash("synthetic-old-password"))
        self.client = web_app.app.test_client()

    def csrf(self, client, path):
        return re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).get_data(as_text=True))[1]

    def login(self, client, password="synthetic-old-password"):
        return client.post("/login", data={"csrf_token": self.csrf(client, "/login"),
                                          "email": "launch-security@example.test", "password": password})

    def test_password_change_invalidates_other_sessions_and_requires_current_password(self):
        another = web_app.app.test_client()
        self.assertEqual(self.login(self.client).status_code, 302)
        self.assertEqual(self.login(another).status_code, 302)
        self.assertEqual(self.client.post("/account/password", data={"old": "synthetic-old-password",
                                                                     "new": "synthetic-new-password"}).status_code, 400)
        csrf = self.csrf(self.client, "/account")
        self.assertEqual(self.client.post("/account/password", data={
            "csrf_token": csrf, "old": "bad", "new": "synthetic-new-password",
        }).status_code, 403)
        self.assertEqual(self.client.post("/account/password", data={
            "csrf_token": csrf, "old": "synthetic-old-password", "new": "synthetic-new-password",
        }).status_code, 303)
        self.assertEqual(another.get("/account").status_code, 302)
        self.assertEqual(self.login(another).status_code, 200)
        self.assertEqual(self.login(another, "synthetic-new-password").status_code, 302)
        self.assertEqual(self.client.post("/logout", data={"csrf_token": self.csrf(self.client, "/account")}).status_code, 302)
        self.assertEqual(another.get("/account").status_code, 302)

    def test_http_limits_and_atomic_bucket_reset(self):
        self.assertEqual(self.client.post("/account/export").status_code, 400)
        with patch.dict(os.environ, {"SECURITY_LIMIT_LOGIN_ACCOUNT": "2"}):
            self.assertEqual(self.login(self.client, "incorrect").status_code, 200)
            self.assertEqual(self.login(self.client, "incorrect").status_code, 200)
            self.assertEqual(self.login(self.client).status_code, 429)
        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(lambda _: limit_allowed("synthetic-key", "example", "opaque-identity", 2, 60, at=110), range(6)))
        self.assertEqual(outcomes.count(True), 2)
        self.assertTrue(limit_allowed("synthetic-key", "example", "opaque-identity", 2, 60, at=120))
        with db.get_connection() as connection:
            items = connection.execute("SELECT bucket FROM security_rate_limits").fetchall()
        self.assertTrue(all(len(row["bucket"]) == 64 and "opaque-identity" not in row["bucket"] for row in items))

    def test_rate_budget_canonicalizes_addresses_and_cleans_expired_rows(self):
        self.assertEqual(canonical_address("::ffff:192.0.2.4"), "192.0.2.4")
        self.assertEqual(canonical_address("2001:0db8:0:0::1"), "2001:db8::1")
        self.assertEqual(canonical_address("192.0.2.4, 192.0.2.5"), "unknown")
        outcomes = [limit_allowed("synthetic", "example", f"user-{i}", 2, 60, at=100, global_limit=2)
                    for i in range(4)]
        self.assertEqual(outcomes, [True, True, False, False])
        with patch.object(mcp_store, "now", return_value=120):
            mcp_store.maintenance()
        with db.get_connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) AS count FROM security_rate_limits").fetchone()["count"], 0)

    def test_export_pagination_and_resource_cap(self):
        self.assertEqual(self.login(self.client).status_code, 302)
        db.save_connection(self.owner, "synthetic-member", "Synthetic", None, "synthetic", None)
        connection = db.get_connections_for_user(self.owner)[0]["id"]
        ids = [db.create_post_attempt(self.owner, connection, f"Post {i}") for i in range(3)]
        csrf = self.csrf(self.client, "/account")
        with patch("security_controls.EXPORT_POSTS", 2):
            first = self.client.post("/account/export", data={"csrf_token": csrf})
            self.assertEqual(first.headers["Cache-Control"], "no-store")
            self.assertEqual([p["id"] for p in first.json["posts"]], ids[:2])
            second = self.client.post("/account/export", data={"csrf_token": csrf,
                                                              "posts_after": first.json["posts_next_cursor"]})
            self.assertEqual([p["id"] for p in second.json["posts"]], ids[2:])
        with patch("security_controls.EXPORT_BYTES", 10):
            self.assertEqual(self.client.post("/account/export", data={"csrf_token": csrf}).status_code, 413)

    def test_open_billing_agreements_block_deletion_and_api_cannot_export_other_users(self):
        self.assertEqual(self.login(self.client).status_code, 302)
        from payment_provider import configured_provider

        with patch.dict(os.environ, PROVIDER_ENV):
            checkout(configured_provider(), self.owner)
        other = db.create_user("private-other@example.test", "synthetic-other-hash")
        db.save_connection(other, "private-member", "Private account", None, "private-other-token", None)
        csrf = self.csrf(self.client, "/account")
        export = self.client.post("/account/export", data={"csrf_token": csrf, "user_id": other})
        self.assertEqual(export.status_code, 200)
        self.assertEqual(export.json["account"][0]["email"], "launch-security@example.test")
        self.assertNotIn("private-other", json.dumps(export.json))
        self.assertEqual(self.client.post("/account/delete", data={
            "csrf_token": csrf, "password": "synthetic-old-password", "confirmation": "DELETE",
        }).status_code, 409)
        self.assertEqual(db.get_connections_for_user(other)[0]["name"], "Private account")
        self.assertEqual(billing.summary(self.owner)["plan"], "free")

    def test_html_rate_limit_preserves_status_retry_and_security_headers(self):
        token = self.csrf(self.client, "/login")
        with patch("security_controls.limit_allowed", return_value=False):
            response = self.client.post("/login", data={"csrf_token": token}, headers={"Accept": "text/html"})
            self.assertEqual(response.status_code, 429)
            self.assertIn(b"Too many requests", response.data)
            self.assertEqual(response.headers["Retry-After"], "900")
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            api = self.client.post("/login", data={"csrf_token": token}, headers={"Accept": "application/json"})
            self.assertEqual(api.status_code, 429)
            self.assertEqual(api.json, {"error": "rate_limited"})

    def test_production_landing_draft_and_index_gates(self):
        with patch.dict(web_app.app.config, {"APP_ENV": "production", "LINKEDIN_REDIRECT_URI": "https://publisher.example.test/redirect"}):
            with patch.dict(os.environ, {"PUBLIC_REGISTRATION": "false", "PUBLIC_INDEXING": "false"}):
                home = self.client.get("/")
                self.assertIn(b"Social Publisher", home.data)
                self.assertIn(b"Registration is currently closed", home.data)
                self.assertIn("noindex", home.headers["X-Robots-Tag"])
                self.assertIn("frame-ancestors 'none'", home.headers["Content-Security-Policy"])
                self.assertEqual(self.client.get("/signup").status_code, 404)
                self.assertEqual(self.client.get("/legal/drafts").status_code, 404)
                self.assertEqual(self.client.get("/sitemap.xml").status_code, 404)
            with patch.dict(os.environ, {"PUBLIC_INDEXING": "true", "PUBLIC_WEB_ACCESS": "false"}):
                self.assertEqual(self.client.get("/sitemap.xml").status_code, 404)
            with patch.dict(os.environ, {"PUBLIC_REGISTRATION": "True", "PUBLIC_WEB_ACCESS": "true", "PUBLIC_INDEXING": "yes"}):
                self.assertEqual(self.client.get("/signup").status_code, 404)
                self.assertEqual(self.client.get("/sitemap.xml").status_code, 404)
            with patch.dict(os.environ, {"PUBLIC_INDEXING": "true", "PUBLIC_WEB_ACCESS": "true"}):
                self.assertIn(b"https://publisher.example.test/pricing", self.client.get("/sitemap.xml").data)
                self.assertIn(b'<link rel="canonical" href="https://publisher.example.test/">', self.client.get("/").data)
                self.assertIn("noindex", self.client.get("/login").headers["X-Robots-Tag"])

    def test_private_operational_report_and_stage8_upgrade_preserve_account(self):
        config = Config("alembic.ini")
        command.downgrade(config, "0006_billing")
        command.upgrade(config, "head")
        self.assertEqual(db.get_user_by_id(self.owner)["session_version"], 0)
        report = operator_tools.report(disk=self.root, backup=self.root / "nonexistent.age")
        self.assertTrue(report["database_ready"])
        self.assertFalse(report["backup"]["present"])
        self.assertGreater(report["disk"]["total_bytes"], 0)
        with db.get_connection() as connection:
            self.assertEqual(billing_admin.review_items(connection)["notices"], [])

    def test_only_pinned_chatgpt_metadata_client_is_allowed(self):
        variables = {
            "REMOTE_MCP_ORIGIN": "https://publisher.example.test",
            "REMOTE_MCP_REDIRECT_URI": "https://chatgpt.com/oauth/callback",
            "REMOTE_MCP_CLIENT_ID": "https://chatgpt.com/oauth/client.json",
            "LINKEDIN_REDIRECT_URI": "https://publisher.example.test/redirect",
        }
        self.assertEqual(RemoteSettings.from_env(variables, production=True).client_auth, "none")
        with self.assertRaises(ValueError):
            RemoteSettings.from_env({**variables, "REMOTE_MCP_CLIENT_ID": "https://example.test/client.json"}, production=True)

    def test_linkedin_connection_requires_disclosed_csrf_protected_consent(self):
        self.assertEqual(self.login(self.client).status_code, 302)
        path = "/connect/linkedin"
        consent = self.client.get(path)
        self.assertIn(b"remov", consent.data)
        self.assertIn(
            "form-action 'self' https://www.linkedin.com/oauth/v2/authorization;",
            consent.headers["Content-Security-Policy"],
        )
        account = self.client.get("/account")
        self.assertIn("form-action 'self';", account.headers["Content-Security-Policy"])
        self.assertNotIn("www.linkedin.com", account.headers["Content-Security-Policy"])
        self.assertEqual(self.client.post(path, data={"consent": "yes"}).status_code, 400)
        csrf = self.csrf(self.client, path)
        self.assertEqual(self.client.post(path, data={"csrf_token": csrf}).status_code, 400)
        with patch.dict(web_app.app.config, {"LINKEDIN_CLIENT_ID": "synthetic-id", "LINKEDIN_CLIENT_SECRET": "synthetic"}):
            response = self.client.post(path, data={"csrf_token": csrf, "consent": "yes"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("scope=openid+profile+w_member_social", response.location)

    def test_billing_statement_reports_retained_and_mismatched_payment(self):
        statement = self.root / "statement.csv"
        statement.write_text("payment_id,amount_minor,currency\npay_Retained,100,INR\npay_Missing,10,INR\n", encoding="utf-8")
        with db.get_connection() as conn:
            conn.execute("INSERT INTO retained_financial_records VALUES ('pay_Retained', NULL, 29900, 'INR', 'pro', 1, 2)")
            self.assertEqual(billing_admin.statement_comparison(conn, statement), {
                "in_statement_only": ["pay_Missing"], "in_local_ledger_only": [],
                "amount_or_currency_mismatches": ["pay_Retained"],
            })
        self.assertEqual(operator_tools.report(disk=self.root)["retention_due"], 1)

    def test_production_limit_address_uses_only_a_trusted_proxy(self):
        application = Flask("proxy_test")
        use_trusted_client_address(application, {"192.0.2.10"})

        @application.get("/")
        def ip():
            return request.remote_addr

        client = application.test_client()
        self.assertEqual(client.get("/", headers={"X-Forwarded-For": "203.0.113.9"},
                                    environ_overrides={"REMOTE_ADDR": "192.0.2.50"}).data, b"192.0.2.50")
        self.assertEqual(client.get("/", headers={"X-Forwarded-For": "203.0.113.9"},
                                    environ_overrides={"REMOTE_ADDR": "192.0.2.10"}).data, b"203.0.113.9")
