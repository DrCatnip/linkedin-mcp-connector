import base64
import hashlib
import os
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from starlette.testclient import TestClient
from werkzeug.security import generate_password_hash

import mcp_store as store
import saas_db as db
from linkedin_client import LinkedInPublishUncertainError
from remote_mcp import create_remote_app
from remote_oauth import READ, WRITE, RemoteSettings
from test_web_app import TEST_SETTINGS, web_app

SETTINGS = RemoteSettings("http://127.0.0.1:3000", "test-mcp", "http://127.0.0.1:3456/callback")
VERIFIER = "local-verifier-" + "a" * 45
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


class RemoteMCPTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = str(root / "mcp-test.db")
        self.enterContext(patch.dict(os.environ, {
            **TEST_SETTINGS, "DATABASE_PATH": path, "MIGRATION_DATABASE_PATH": path,
        }))
        command.upgrade(Config("alembic.ini"), "head")
        self.owner = db.create_user("owner@example.test", generate_password_hash("synthetic-password"))
        self.other = db.create_user("other@example.test", generate_password_hash("synthetic-password"))
        for user in (self.owner, self.other):
            db.save_connection(user, f"member-{user}", f"Account {user}", None, "synthetic-token", 3600)
        self.connection = db.get_connections_for_user(self.owner)[0]["id"]
        self.other_connection = db.get_connections_for_user(self.other)[0]["id"]
        self.enterContext(patch.dict(web_app.app.config, {"REMOTE_MCP": SETTINGS, "TESTING": True}))
        self.app = create_remote_app(web_app.app, SETTINGS)
        self.client = self.enterContext(TestClient(self.app, base_url=SETTINGS.issuer, follow_redirects=False))
        self.browser = TestClient(self.app, base_url=SETTINGS.issuer, follow_redirects=False)

    def csrf(self, client, path):
        response = client.get(path)
        self.assertEqual(response.status_code, 200, response.text)
        return re.search(r'name="csrf_token" value="([^"]+)"', response.text)[1]

    def login(self, client, email="owner@example.test", expected="/dashboard"):
        response = client.post("/login", data={
            "email": email, "password": "synthetic-password", "csrf_token": self.csrf(client, "/login"),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], expected)

    def code(self, *, scope=f"{READ} {WRITE}"):
        response = self.client.get("/authorize", params={
            "client_id": SETTINGS.client_id, "response_type": "code",
            "redirect_uri": SETTINGS.redirect_uri, "resource": SETTINGS.resource, "scope": scope,
            "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "synthetic-state",
        })
        self.assertEqual(response.status_code, 302, response.text)
        origin = urlsplit(response.headers["location"]).path
        if self.browser.get(origin).status_code == 302:
            self.login(self.browser, expected=origin)
        result = self.browser.post(origin, data={"csrf_token": self.csrf(self.browser, origin), "approve": "yes"})
        self.assertEqual(result.status_code, 303, result.text)
        callback = parse_qs(urlsplit(result.headers["location"]).query)
        self.assertEqual(callback["state"], ["synthetic-state"])
        self.assertEqual(callback["iss"], [SETTINGS.issuer])
        return callback["code"][0]

    def exchange(self, code, **overrides):
        return self.client.post("/token", data={
            "grant_type": "authorization_code", "client_id": SETTINGS.client_id,
            "code": code, "code_verifier": VERIFIER, "redirect_uri": SETTINGS.redirect_uri,
            "resource": SETTINGS.resource, **overrides,
        })

    def token(self, **kwargs):
        response = self.exchange(self.code(**kwargs))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def rpc(self, method, token=None, params=None, **headers):
        request_headers = {**MCP_HEADERS, "MCP-Protocol-Version": "2025-11-25", **headers}
        if token:
            request_headers["Authorization"] = f"Bearer {token}"
        return self.client.post("/mcp", headers=request_headers, json={
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {},
        })

    def tool(self, token, name, arguments=None):
        result = self.rpc("tools/call", token, {"name": name, "arguments": arguments or {}})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn("result", result.json(), result.text)
        self.assertIn("structuredContent", result.json()["result"], result.text)
        return result.json()["result"]["structuredContent"]

    def approval(self, token, tool, **kwargs):
        result = self.tool(token, tool, {"submission_id": str(uuid4()), **kwargs})
        self.assertEqual(result["status"], "awaiting_approval", result)
        return urlsplit(result["approval_url"]).path

    def confirm(self, path, **extra):
        return self.browser.post(path, data={**extra, "csrf_token": self.csrf(self.browser, path), "approve": "yes"})

    def test_discovery_initialization_and_tool_list(self):
        denied = self.rpc("tools/list")
        self.assertEqual(denied.status_code, 401)
        self.assertIn("resource_metadata", denied.headers["www-authenticate"])
        self.assertEqual(self.rpc("tools/list", "bogus").status_code, 401)
        metadata = self.client.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(metadata["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(metadata["grant_types_supported"], ["authorization_code"])
        token = self.token()
        init = self.rpc("initialize", token, {"protocolVersion": "2025-11-25", "capabilities": {},
                                             "clientInfo": {"name": "synthetic", "version": "1"}})
        self.assertEqual(init.status_code, 200, init.text)
        self.assertIn("serverInfo", init.json()["result"])
        self.assertNotIn("mcp-session-id", init.headers)
        tools = self.rpc("tools/list", token).json()["result"]["tools"]
        self.assertEqual(len(tools), 11)
        self.assertIn("get_subscription_status", {tool["name"] for tool in tools})
        self.assertTrue(next(t for t in tools if t["name"] == "preview_linkedin_post")["annotations"]["readOnlyHint"])
        self.assertTrue(next(t for t in tools if t["name"] == "publish_linkedin_post")["annotations"]["openWorldHint"])
        self.assertEqual(self.tool(token, "preview_linkedin_post", {"text": "synthetic"})["status"], "preview")

    def test_current_protocol_and_body_limits(self):
        token = self.token()
        headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call",
                   "Mcp-Name": "preview_linkedin_post"}
        reply = self.rpc("tools/call", token, {
            "name": "preview_linkedin_post", "arguments": {"text": "modern"},
            "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                      "io.modelcontextprotocol/clientCapabilities": {}},
        }, **headers)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.json()["result"]["structuredContent"]["text"], "modern")
        oversized = self.client.post("/mcp", content=b" " * 65_537, headers={
            **MCP_HEADERS, "Content-Type": "application/json", "Authorization": f"Bearer {token}",
        })
        self.assertEqual(oversized.status_code, 413)

    def test_pkce_redirect_resource_and_code_replay(self):
        invalid = self.client.get("/authorize", params={
            "client_id": SETTINGS.client_id, "response_type": "code",
            "redirect_uri": "http://127.0.0.1:3457/callback", "resource": SETTINGS.resource,
            "code_challenge": CHALLENGE, "code_challenge_method": "S256",
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertNotIn("location", invalid.headers)
        code = self.code()
        self.assertEqual(self.exchange(code, code_verifier="b" * 48).json()["error"], "invalid_grant")
        self.assertEqual(self.exchange(code, resource=SETTINGS.issuer + "/another").status_code, 400)
        access = self.exchange(code)
        self.assertEqual(access.status_code, 200)
        self.assertEqual(self.exchange(code).json()["error"], "invalid_grant")
        with db.get_connection() as conn:
            hashed = conn.execute("SELECT token_hash FROM mcp_access_tokens").fetchone()["token_hash"]
        self.assertEqual(hashed, store.digest(access.json()["access_token"]))

    def test_authorization_error_returns_issuer_without_reflecting_bad_scope(self):
        response = self.client.get("/authorize", params={
            "client_id": SETTINGS.client_id, "response_type": "code",
            "redirect_uri": SETTINGS.redirect_uri, "resource": SETTINGS.resource,
            "code_challenge": CHALLENGE, "code_challenge_method": "S256",
            "scope": "synthetic-private-sentinel", "state": "callback-state",
        })
        self.assertEqual(response.status_code, 302)
        location = response.headers["location"]
        self.assertTrue(location.startswith(SETTINGS.redirect_uri + "?"))
        self.assertNotIn("synthetic-private-sentinel", location)
        self.assertEqual(parse_qs(urlsplit(location).query),
                         {"error": ["invalid_scope"], "state": ["callback-state"], "iss": [SETTINGS.issuer]})

    def test_invalid_oauth_and_tool_arguments_do_not_dispatch(self):
        response = self.client.get("/authorize?client_id=test-mcp&client_id=duplicate")
        self.assertEqual(response.status_code, 400)
        token = self.token()
        with patch.object(web_app, "publish_text_post_for_member") as send:
            reply = self.rpc("tools/call", token, {"name": "publish_linkedin_post", "arguments": {
                "user_id": self.other, "connection_id": -1, "text": "invalid", "submission_id": "invalid",
            }})
            self.assertTrue(reply.json()["result"]["isError"])
            reply = self.tool(token, "publish_linkedin_post", {
                "user_id": self.other, "connection_id": self.other_connection,
                "text": "foreign account", "submission_id": str(uuid4()),
            })
            self.assertEqual(reply["status"], "invalid_action")
            send.assert_not_called()

    def test_approval_payload_cleanup_preserves_submission_binding(self):
        token = self.token()
        arguments = {"connection_id": self.connection, "text": "Private pending text",
                     "submission_id": str(uuid4())}
        approval = self.tool(token, "publish_linkedin_post", arguments)
        path = urlsplit(approval["approval_url"]).path
        with db.get_connection() as conn:
            conn.execute("UPDATE mcp_action_approvals SET expires_at = ? WHERE submission_id = ?",
                         (store.now() - 1, arguments["submission_id"]))
        self.assertEqual(self.browser.get(path).status_code, 404)
        self.code()  # A new authorization request runs bounded global cleanup.
        with db.get_connection() as conn:
            row = conn.execute("SELECT payload, payload_hash FROM mcp_action_approvals WHERE submission_id = ?",
                               (arguments["submission_id"],)).fetchone()
        self.assertIsNone(row["payload"])
        self.assertEqual(len(row["payload_hash"]), 64)
        self.assertEqual(self.tool(token, "publish_linkedin_post", arguments)["status"], "expired")

    def test_cross_user_status_history_schedule_and_session(self):
        theirs = db.create_post_attempt(self.other, self.other_connection, "Other user's draft")
        token = self.token()
        self.assertEqual(self.tool(token, "get_account_status")["accounts"][0]["id"], self.connection)
        self.assertEqual(self.tool(token, "get_post_status", {"post_id": theirs})["status"], "unavailable")
        self.assertEqual(self.tool(token, "get_post_history")["posts"], [])
        self.assertEqual(self.tool(token, "list_scheduled_posts")["posts"], [])
        self.assertEqual(self.tool(token, "publish_linkedin_post", {
            "connection_id": self.other_connection, "text": "synthetic", "submission_id": str(uuid4()),
        })["status"], "invalid_action")
        self.assertEqual(self.rpc("tools/list", token, **{"Mcp-Session-Id": "borrowed"}).status_code, 400)
        self.assertEqual(self.rpc("tools/list", token, Origin="https://unexpected.example.test").status_code, 403)

    def test_old_free_history_unavailable_through_status_and_browser_schedule(self):
        token = self.token()
        post = db.create_post_attempt(self.owner, self.connection, "Private older history")
        with db.get_connection() as conn:
            conn.execute("""UPDATE linkedin_posts SET status = 'failed', scheduled_at = 100,
                created_at = '2000-01-01 00:00:00', updated_at = 100 WHERE id = ?""", (post,))
        self.assertIsNone(web_app.get_scheduled_post(self.owner, post, visible_only=True))
        self.assertEqual(self.tool(token, "get_post_status", {"post_id": post})["status"], "unavailable")
        self.assertEqual(self.tool(token, "get_post_history")["posts"], [])
        response = self.browser.get(f"/schedule/{post}/edit", follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("Private older history", response.text)

    def test_confirmation_publishes_approved_text_once(self):
        token = self.token()
        args = {"connection_id": self.connection, "text": "Exact synthetic text", "submission_id": str(uuid4())}
        first = self.tool(token, "publish_linkedin_post", args)
        self.assertEqual(first, self.tool(token, "publish_linkedin_post", args))
        self.assertEqual(self.tool(token, "publish_linkedin_post", {**args, "text": "Changed"})["status"], "unavailable")
        path = urlsplit(first["approval_url"]).path
        self.login(self.client, email="other@example.test")
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.browser.post(path, data={"approve": "yes"}).status_code, 400)
        with patch.object(web_app, "publish_text_post_for_member", return_value="synthetic-id") as send:
            self.assertEqual(self.confirm(path, text="Ignored altered text").status_code, 302)
            self.assertEqual(self.browser.post(path, data={"approve": "yes", "csrf_token": self.csrf(self.browser, "/dashboard")}).status_code, 404)
            send.assert_called_once_with("Exact synthetic text", "synthetic-token", f"member-{self.owner}")
        history = self.tool(token, "get_post_history")["posts"]
        self.assertEqual(history[0]["status"], "published")
        self.assertNotIn("synthetic-token", str(history))

    def test_expiry_audience_scope_and_revocation(self):
        readonly = self.token(scope=READ)
        withheld = self.rpc("tools/call", readonly, {"name": "publish_linkedin_post", "arguments": {
            "connection_id": self.connection, "text": "synthetic", "submission_id": str(uuid4()),
        }}).json()["result"]
        self.assertEqual(withheld["structuredContent"]["status"], "insufficient_scope")
        self.assertIn("insufficient_scope", withheld["_meta"]["mcp/www_authenticate"][0])
        token = self.token()
        with db.get_connection() as conn:
            conn.execute("UPDATE mcp_access_tokens SET resource = ? WHERE token_hash = ?",
                         (SETTINGS.issuer + "/wrong", store.digest(token)))
        self.assertEqual(self.rpc("tools/list", token).status_code, 401)
        token = self.token()
        with db.get_connection() as conn:
            conn.execute("UPDATE mcp_access_tokens SET expires_at = 0 WHERE token_hash = ?", (store.digest(token),))
        self.assertEqual(self.rpc("tools/list", token).status_code, 401)
        token = self.token()
        pending = self.approval(token, "publish_linkedin_post", connection_id=self.connection, text="synthetic")
        dashboard = "/integrations/mcp"
        self.assertEqual(self.browser.post(dashboard, data={"csrf_token": self.csrf(self.browser, dashboard)}).status_code, 303)
        self.assertEqual(self.rpc("tools/list", token).status_code, 401)
        self.assertEqual(self.browser.get(pending).status_code, 404)

    def test_expired_code_and_approval_idempotency_after_reconnect(self):
        code = self.code()
        with db.get_connection() as conn:
            conn.execute("UPDATE mcp_oauth_codes SET expires_at = 0 WHERE code_hash = ?", (store.digest(code),))
        self.assertEqual(self.exchange(code).json()["error"], "invalid_grant")
        token = self.token()
        args = {"connection_id": self.connection, "text": "One submission", "submission_id": str(uuid4())}
        first = self.tool(token, "publish_linkedin_post", args)
        self.assertEqual(first["status"], "awaiting_approval")
        store.revoke_grants(self.owner, SETTINGS.issuer, SETTINGS.resource)
        token = self.token()
        self.assertEqual(self.tool(token, "publish_linkedin_post", args)["status"], "unavailable")
        self.assertEqual(self.browser.get(urlsplit(first["approval_url"]).path).status_code, 404)

    def test_schedule_edit_and_cancel_stale_confirmation(self):
        token = self.token()
        future = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        fields = {"connection_id": self.connection, "text": "Scheduled", "local_time": future, "timezone": "UTC"}
        self.assertEqual(self.confirm(self.approval(token, "schedule_linkedin_post", **fields)).status_code, 303)
        post = self.tool(token, "list_scheduled_posts")["posts"][0]
        cancel = self.approval(token, "cancel_scheduled_post", post_id=post["id"])
        fields["text"] = "Revised"
        self.assertEqual(self.confirm(self.approval(token, "edit_scheduled_post", post_id=post["id"], **fields)).status_code, 303)
        self.assertEqual(self.confirm(cancel).status_code, 409)
        cancel = self.approval(token, "cancel_scheduled_post", post_id=post["id"])
        self.assertEqual(self.confirm(cancel).status_code, 303)
        self.assertEqual(self.tool(token, "get_post_status", {"post_id": post["id"]})["status"], "cancelled")

    def test_uncertain_and_expired_linkedin_credentials(self):
        token = self.token()
        first = self.approval(token, "publish_linkedin_post", connection_id=self.connection, text="Uncertain")
        with patch.object(web_app, "publish_text_post_for_member", side_effect=LinkedInPublishUncertainError("private")) as send:
            self.assertEqual(self.confirm(first).status_code, 302)
            send.assert_called_once()
        self.assertEqual(self.tool(token, "get_post_history")["posts"][0]["status"], "uncertain")
        with db.get_connection() as conn:
            conn.execute("UPDATE linkedin_connections SET expires_in = -1 WHERE id = ?", (self.connection,))
        expired = self.approval(token, "publish_linkedin_post", connection_id=self.connection, text="Expired")
        with patch.object(web_app, "publish_text_post_for_member") as send:
            self.assertEqual(self.confirm(expired).status_code, 302)
            send.assert_not_called()

    def test_commercial_demo_shared_limit_verified_upgrade_and_cancellation(self):
        import billing
        from payment_provider import RazorpayTest, configured_provider
        from test_billing import PROVIDER_ENV, signed_event

        self.enterContext(patch.dict(os.environ, {**PROVIDER_ENV, "BILLING_PLANS_JSON": '{"free":{"posts":1}}'}))
        token = self.token()
        self.assertEqual(self.tool(token, "get_subscription_status")["plan"], "free")
        self.assertIn(b"1 remaining", self.browser.get("/billing").content)
        approval = self.approval(token, "publish_linkedin_post", connection_id=self.connection, text="MCP text")
        dashboard = self.browser.get("/dashboard")
        form = {
            "csrf_token": self.csrf(self.browser, "/dashboard"), "connection_id": self.connection,
            "submission_id": re.search(r'name="submission_id" value="([^"]+)"', dashboard.text)[1],
            "text": "Dashboard text", "confirm_publish": "yes",
        }
        approval_form = {"csrf_token": self.csrf(self.browser, approval), "approve": "yes"}

        def submit(path, data):
            client = TestClient(self.app, base_url=SETTINGS.issuer, follow_redirects=False,
                                cookies=self.browser.cookies)
            return client.post(path, data=data)

        with patch.object(web_app, "publish_text_post_for_member", return_value="mocked-post") as send:
            with ThreadPoolExecutor(max_workers=2) as pool:
                web = pool.submit(submit, "/publish", form)
                mcp = pool.submit(submit, approval, approval_form)
                self.assertEqual((web.result().status_code, mcp.result().status_code), (302, 302))
            send.assert_called_once()
        self.assertEqual(self.tool(token, "get_subscription_status")["posts_remaining"], 0)
        refused = self.tool(token, "publish_linkedin_post", {
            "connection_id": self.connection, "text": "Over allowance", "submission_id": str(uuid4()),
        })
        self.assertEqual(refused["status"], "limit_reached")
        self.assertEqual(refused["usage"]["upgrade_url"], SETTINGS.issuer + "/pricing")
        self.assertIn(b"0 remaining", self.browser.get("/billing").content)

        csrf = self.csrf(self.browser, "/pricing")
        with patch.object(RazorpayTest, "create_checkout",
                          return_value=("sub_Synthetic", "https://rzp.io/rzp/Synthetic")) as create:
            result = self.browser.post("/billing/checkout", data={"csrf_token": csrf, "plan": "pro"})
            self.assertEqual(result.headers["location"], "https://rzp.io/rzp/Synthetic")
            reference = create.call_args.args[3]
        self.assertEqual(self.tool(token, "get_subscription_status")["plan"], "free")
        provider = configured_provider()
        raw, signature, entity = signed_event(provider, reference)
        headers = {"X-Razorpay-Signature": signature, "X-Razorpay-Event-Id": "synthetic-demo"}
        with patch.object(RazorpayTest, "get_subscription", return_value=entity):
            for _ in range(2):
                response = self.client.post("/billing/webhooks/razorpay", content=raw, headers=headers)
                self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(self.tool(token, "get_subscription_status")["posts_remaining"], 99)
        self.assertEqual(len(billing.billing_details(self.owner)[2]), 1)
        with patch.object(RazorpayTest, "cancel", return_value=entity):
            csrf = self.csrf(self.browser, "/billing")
            self.assertEqual(self.browser.post("/billing/cancel", data={"csrf_token": csrf}).status_code, 303)
        self.assertEqual(self.tool(token, "get_subscription_status")["plan"], "pro")
        with patch("entitlements.timestamp", return_value=entity["current_end"]):
            self.assertEqual(self.tool(token, "get_subscription_status")["plan"], "free")

    def test_plan_can_disable_mcp_and_pending_browser_approval(self):
        token = self.token()
        action = self.approval(token, "publish_linkedin_post", connection_id=self.connection, text="Pending")
        csrf = self.csrf(self.browser, action)
        with patch.dict(os.environ, {"BILLING_PLANS_JSON": '{"free":{"mcp_access":false}}'}):
            self.assertEqual(self.rpc("tools/list", token).status_code, 401)
            with patch.object(web_app, "publish_text_post_for_member") as send:
                self.assertEqual(self.browser.post(action, data={"csrf_token": csrf, "approve": "yes"}).status_code, 403)
                send.assert_not_called()
