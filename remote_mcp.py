"""Authenticated, stateless Streamable HTTP for the SaaS dashboard."""

import os
from dataclasses import asdict
from datetime import UTC, datetime
from hmac import compare_digest
from json import dumps, loads
from time import monotonic
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID

from a2wsgi import WSGIMiddleware
from anyio import fail_after, to_thread
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import RequestBodyLimitMiddleware, TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

import mcp_store as store
import billing
import entitlements
from database import DATABASE_ERRORS
from linkedin_client import MAX_POST_LENGTH, validate_post_text
from remote_oauth import OPAQUE, READ, SCOPES, VERIFIER, WRITE, OAuthProvider, RemoteSettings
from saas_db import get_connection, get_connections_for_user, get_post_for_user, get_posts_for_user
from scheduling import ScheduleError, get_scheduled_post, get_upcoming_posts, parse_schedule, schedule_snapshot
from security_controls import canonical_address, limit_allowed

Identifier = Annotated[int, Field(gt=0, lt=2**63)]
PostText = Annotated[str, Field(max_length=MAX_POST_LENGTH)]
PageSize = Annotated[int, Field(ge=1, le=50)]
ActionResult = Annotated[CallToolResult, dict[str, Any]]
BODY_LIMIT = 65_536
OAUTH_PATHS = {"/authorize", "/token", "/revoke", "/.well-known/oauth-authorization-server",
               "/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"}


def public_post(row):
    if row is None:
        return {"status": "unavailable"}
    fields = ("id", "connection_id", "post_text", "status", "scheduled_at",
              "schedule_timezone", "next_attempt_at", "attempt_count", "created_at", "published_at")
    return {
        key: value.isoformat() if hasattr(value, "isoformat") else value
        for key in fields if key in row.keys() for value in (row[key],)
    }


def account_status(row):
    duration = row["expires_in"]
    connected_at = row["connected_at"]
    if isinstance(connected_at, str):
        connected_at = datetime.fromisoformat(connected_at)
    if connected_at is not None and connected_at.tzinfo is None:
        connected_at = connected_at.replace(tzinfo=UTC)
    expired = duration is not None and connected_at is not None and connected_at.timestamp() + duration <= store.now()
    return {"id": row["id"], "name": row["name"], "status": "expired" if expired else "connected"}


def add_tools(server, settings):
    management_url = settings.issuer + ("/integrations/mcp" if settings.directory_safe else "/dashboard")
    read_hints = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False,
                                 idempotentHint=True)
    publish_hints = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True,
                                    idempotentHint=True)
    change_hints = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False,
                                   idempotentHint=True)

    def meta(scope):
        return {"securitySchemes": [{"type": "oauth2", "scopes": list(scope)}]}

    async def read_data(fn, *args):
        try:
            return await to_thread.run_sync(fn, *args)
        except DATABASE_ERRORS:
            return None

    def user_id():
        return int(get_access_token().subject)

    async def action_result(*args):
        data = await propose(*args)
        insufficient = data["status"] == "insufficient_scope"
        metadata = {}
        if insufficient:
            metadata["mcp/www_authenticate"] = [
                f'Bearer resource_metadata="{settings.issuer}/.well-known/oauth-protected-resource/mcp", '
                f'error="insufficient_scope", scope="{READ} {WRITE}"'
            ]
        return CallToolResult(
            content=[TextContent(type="text", text=dumps(data, ensure_ascii=False))],
            structuredContent=data, isError=insufficient, _meta=metadata or None,
        )

    async def propose(action, submission_id, payload_factory):
        token = get_access_token()
        if WRITE not in token.scopes:
            return {"status": "insufficient_scope", "required_scope": WRITE}
        try:
            identifier = UUID(submission_id)
            if identifier.version != 4:
                raise ValueError
        except ValueError:
            return {"status": "invalid_submission", "message": "Use a new UUIDv4 for each intended action."}
        try:
            owner = int(token.subject)
            payload = await to_thread.run_sync(payload_factory, owner)
            if action in ("publish", "schedule"):
                await to_thread.run_sync(check_proposal, owner, str(identifier), action, payload["connection_id"])
            row = await to_thread.run_sync(
                store.create_approval, int(token.subject), token.token, str(identifier), action, payload
            )
        except entitlements.LimitReached as error:
            usage = {key: value for key, value in error.usage.items() if key != "upgrade_url"}
            if not settings.directory_safe:
                usage["upgrade_url"] = settings.issuer + "/pricing"
            else:
                usage.pop("plan", None)
            return {"status": "limit_reached", "limit": error.kind, "usage": usage}
        except (ScheduleError, ValueError) as error:
            return {"status": "invalid_action", "message": str(error)}
        except DATABASE_ERRORS:
            return {"status": "temporarily_unavailable"}
        if row is None:
            return {"status": "unavailable", "message": "The authorization or submission is unavailable."}
        if row["consumed_at"] is not None:
            return {"status": "already_confirmed", "dashboard_url": management_url}
        if row["expires_at"] <= store.now():
            return {"status": "expired"}
        return {
            "status": "awaiting_approval",
            "approval_url": settings.issuer + "/integrations/mcp/approve/" + row["approval_id"],
            "message": "Open the dashboard link and approve the displayed action.",
        }

    def check_proposal(owner, submission, action, connection_id):
        with get_connection() as db:
            if db.execute("SELECT 1 FROM mcp_action_approvals WHERE user_id = ? AND submission_id = ?",
                          (owner, submission)).fetchone() is not None:
                return
            now = entitlements.timestamp()
            entitlements.check_account(db, owner, connection_id, now)
            entitlements.check_limit(db, owner, now, "posts" if action == "publish" else "pending")

    def ensure_account(owner, connection_id):
        if not any(row["id"] == connection_id for row in get_connections_for_user(owner)):
            raise ScheduleError("That LinkedIn account is unavailable.")

    def schedule_payload(owner, connection_id, text, local_time, timezone, occurrence):
        schedule = parse_schedule(connection_id, text, local_time, timezone, occurrence)
        ensure_account(owner, connection_id)
        if schedule.timestamp <= store.now():
            raise ScheduleError("Choose a publishing time in the future.")
        return asdict(schedule)

    def editable(owner, post_id):
        post = get_scheduled_post(owner, post_id, visible_only=True)
        if (post is None or post["connection_id"] is None or post["attempt_count"] != 0
            or post["status"] not in ("scheduled", "claimed")):
            raise ScheduleError("The scheduled post is unavailable.")
        return post

    @server.tool(structured_output=True, annotations=read_hints, meta=meta([READ]))
    async def get_account_status() -> dict[str, Any]:
        """List your connected LinkedIn accounts and their dashboard connection IDs."""
        accounts = await read_data(get_connections_for_user, user_id())
        if accounts is None:
            return {"status": "temporarily_unavailable"}
        return {"connected": bool(accounts), "accounts": [account_status(row) for row in accounts]}

    @server.tool(structured_output=True, annotations=read_hints, meta=meta([READ]))
    def preview_linkedin_post(text: PostText) -> dict[str, Any]:
        """Validate text and return a preview without saving or publishing."""
        try:
            return {"status": "preview", "text": validate_post_text(text)}
        except ValueError as error:
            return {"status": "invalid_text", "message": str(error)}

    @server.tool(structured_output=True, annotations=publish_hints, meta=meta(SCOPES))
    async def publish_linkedin_post(connection_id: Identifier, text: PostText, submission_id: str) -> ActionResult:
        """Prepare publication for browser approval. Reuse the UUIDv4 submission ID on retries."""
        def payload(owner):
            ensure_account(owner, connection_id)
            return {"connection_id": connection_id, "text": validate_post_text(text)}
        return await action_result("publish", submission_id, payload)

    @server.tool(structured_output=True, annotations=publish_hints, meta=meta(SCOPES))
    async def schedule_linkedin_post(
        connection_id: Identifier, text: PostText, local_time: str, timezone: str,
        submission_id: str, occurrence: str = "",
    ) -> ActionResult:
        """Prepare a scheduled publication for browser approval. Use YYYY-MM-DDTHH:MM, an IANA zone,
        earlier/later for a repeated time, and the same UUIDv4 on retries."""
        def payload(owner):
            return schedule_payload(owner, connection_id, text, local_time, timezone, occurrence)
        return await action_result("schedule", submission_id, payload)

    @server.tool(structured_output=True, annotations=read_hints, meta=meta([READ]))
    async def list_scheduled_posts(limit: PageSize = 20) -> dict[str, Any]:
        """Return up to 50 of your upcoming scheduled posts, in dispatch order."""
        rows = await read_data(get_upcoming_posts, user_id(), limit)
        return {"posts": [public_post(row) for row in rows]} if rows is not None else {"status": "temporarily_unavailable"}

    @server.tool(structured_output=True, annotations=publish_hints, meta=meta(SCOPES))
    async def edit_scheduled_post(
        post_id: Identifier, connection_id: Identifier, text: PostText, local_time: str,
        timezone: str, submission_id: str, occurrence: str = "",
    ) -> ActionResult:
        """Prepare changes to a scheduled post for browser approval; reuse its UUIDv4 on retries."""
        def payload(owner):
            post = editable(owner, post_id)
            updated = schedule_payload(owner, connection_id, text, local_time, timezone, occurrence)
            return {**updated, "post_id": post_id, "expected": schedule_snapshot(post)}
        return await action_result("edit", submission_id, payload)

    @server.tool(structured_output=True, annotations=change_hints, meta=meta(SCOPES))
    async def cancel_scheduled_post(post_id: Identifier, submission_id: str) -> ActionResult:
        """Prepare cancellation for browser approval before dispatch. Reuse its UUIDv4 on retries."""
        def payload(owner):
            post = editable(owner, post_id)
            return {"post_id": post_id, "connection_id": post["connection_id"], "text": post["post_text"],
                    "timestamp": post["scheduled_at"], "timezone": post["schedule_timezone"],
                    "expected": schedule_snapshot(post)}
        return await action_result("cancel", submission_id, payload)

    @server.tool(structured_output=True, annotations=read_hints, meta=meta([READ]))
    async def get_post_history(limit: PageSize = 20) -> dict[str, Any]:
        """Return up to 50 of your most recent publishing and scheduling records."""
        rows = await read_data(get_posts_for_user, user_id(), limit)
        return {"posts": [public_post(row) for row in rows]} if rows is not None else {"status": "temporarily_unavailable"}

    @server.tool(structured_output=True, annotations=read_hints, meta=meta([READ]))
    async def get_post_status(post_id: Identifier) -> dict[str, Any]:
        """Return the status of a post owned by you."""
        try:
            return public_post(await to_thread.run_sync(get_post_for_user, user_id(), post_id))
        except DATABASE_ERRORS:
            return {"status": "temporarily_unavailable"}

    @server.tool(structured_output=True, annotations=read_hints, meta=meta([READ]))
    def get_dashboard_url() -> dict[str, Any]:
        """Return the dashboard URL for account management and publishing history."""
        return {"dashboard_url": management_url}

    async def get_subscription_status() -> dict[str, Any]:
        """Return your plan, usage, limits, reset time, and the application's pricing link."""
        usage = await read_data(billing.summary, user_id())
        return {**usage, "upgrade_url": settings.issuer + "/pricing"} if usage is not None else {"status": "temporarily_unavailable"}

    if not settings.directory_safe:
        server.tool(structured_output=True, annotations=read_hints, meta=meta([READ]))(get_subscription_status)


class ProtocolBoundary:
    """Limit and sanitize protocol requests before the SDK processes them."""

    def __init__(self, app, settings, secret):
        self.app = app
        self.settings = settings
        self.secret = secret
        self.authority = urlsplit(settings.issuer)
        self.window = -1
        self.counts = {}
        self.total = 0

    async def __call__(self, scope, receive, send):
        path = scope.get("path")
        if scope["type"] != "http" or path not in OAUTH_PATHS | {"/mcp"}:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)

        async def error(status, reason, extra=None):
            response = JSONResponse({"error": reason}, status, headers={
                "Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", **(extra or {}),
            })
            await response(scope, receive, send)

        if headers.getlist("host") != [self.authority.netloc] or scope.get("scheme") != self.authority.scheme:
            return await error(400, "invalid_origin")
        origins = headers.getlist("origin")
        if origins and origins != [self.settings.issuer]:
            return await error(403, "invalid_origin")
        if path == "/mcp" and (headers.get("mcp-session-id") or len(headers.getlist("authorization")) > 1):
            return await error(400, "invalid_request")
        if len(scope["query_string"]) > 4096:
            return await error(414, "invalid_request")

        minute = int(monotonic() // 60)
        if minute != self.window:
            self.window, self.counts, self.total = minute, {}, 0
        address = canonical_address((scope.get("client") or ("unknown", 0))[0])
        limit = 30 if path in ("/authorize", "/token", "/revoke") else 120
        key = (address, "oauth" if limit == 30 else "protocol")
        count = self.counts.get(key, 0)
        if count >= limit or self.total >= 900:
            return await error(429, "rate_limited", {"Retry-After": "60"})
        self.counts[key], self.total = count + 1, self.total + 1

        started = False
        sensitive = path in ("/authorize", "/token", "/revoke")

        async def safe_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message = dict(message, headers=[
                    (name, value) for name, value in message["headers"]
                    if name.lower() != b"access-control-allow-origin"
                ] + [(b"referrer-policy", b"no-referrer"), (b"x-robots-tag", b"noindex, nofollow")])
            await send(message)

        try:
            with fail_after(20):
                if sensitive or path == "/mcp":
                    purpose, ceiling = ("oauth_ip", 30) if sensitive else ("mcp_ip", 120)
                    def allow():
                        return limit_allowed(self.secret, purpose, address, ceiling, 60,
                                             global_limit=450 if sensitive else 1800)
                    if not await to_thread.run_sync(allow):
                        return await error(429, "rate_limited", {"Retry-After": "60"})
                if path == "/authorize":
                    if scope["method"] != "GET":
                        return await error(405, "invalid_request", {"Allow": "GET"})
                    pairs = parse_qsl(scope["query_string"].decode(), max_num_fields=12)
                    if not self.valid_oauth(dict(pairs), pairs, token=False):
                        return await error(400, "invalid_request")
                elif path in ("/token", "/revoke"):
                    if scope["method"] != "POST":
                        return await error(405, "invalid_request", {"Allow": "POST"})
                    if headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
                        return await error(415, "invalid_request")
                    body = bytearray()
                    while True:
                        msg = await receive()
                        if msg["type"] == "http.disconnect":
                            return
                        body.extend(msg.get("body", b""))
                        if len(body) > 8192:
                            return await error(413, "invalid_request")
                        if not msg.get("more_body", False):
                            break
                    pairs = parse_qsl(body.decode(), max_num_fields=12)
                    values = dict(pairs)
                    fields_valid = (
                        len(values) == len(pairs)
                        and values.keys() <= {"client_id", "client_secret", "token", "token_type_hint"}
                        and bool(OPAQUE.fullmatch(values.get("token", "")))
                    ) if path == "/revoke" else self.valid_oauth(values, pairs, token=True)
                    if not fields_valid:
                        return await error(400, "invalid_request")
                    if self.settings.client_auth == "none" and ("client_secret" in values or headers.get("authorization")):
                        return await error(400, "invalid_client")
                    if path == "/revoke":
                        client = values.get("client_id")
                        secret = values.get("client_secret", "")
                        if (client != self.settings.client_id or headers.get("authorization")
                            or not compare_digest(secret.encode(), self.settings.client_secret.encode())):
                            return await error(401, "invalid_client")
                        await to_thread.run_sync(
                            store.revoke_submitted_token, values["token"], client,
                            self.settings.issuer, self.settings.resource,
                        )
                        return await Response(status_code=200, headers={
                            "Cache-Control": "no-store", "Pragma": "no-cache", "Referrer-Policy": "no-referrer",
                            "X-Robots-Tag": "noindex, nofollow",
                        })(scope, receive, send)

                    async def buffered_receive():
                        if body:
                            data = bytes(body)
                            body.clear()
                            return {"type": "http.request", "body": data, "more_body": False}
                        return await receive()

                    return await self.call_oauth(scope, buffered_receive, send)
                if sensitive:
                    return await self.call_oauth(scope, receive, send)
                return await self.app(scope, receive, safe_send)
        except (ValueError, UnicodeError):
            if not started:
                return await error(400, "invalid_request")
        except (TimeoutError, *DATABASE_ERRORS):
            if not started:
                return await error(503, "temporarily_unavailable")

    async def call_oauth(self, scope, receive, send):
        # The SDK performs the OAuth protocol. Strip free-form diagnostic text from errors.
        response = []

        async def collect(message):
            response.append(message)

        await self.app(scope, receive, collect)
        start = response[0]
        if start["status"] >= 400:
            try:
                payload = loads(b"".join(msg.get("body", b"") for msg in response[1:]))
                code = payload.get("error")
            except (ValueError, AttributeError):
                code = None
            known = {"invalid_request", "invalid_client", "invalid_grant", "invalid_scope",
                     "invalid_target", "unsupported_grant_type", "access_denied", "unauthorized_client"}
            return await JSONResponse(
                {"error": code if isinstance(code, str) and code in known else "request_failed"},
                start["status"], headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                          "X-Robots-Tag": "noindex, nofollow"},
            )(scope, receive, send)
        start["headers"] = [(key, value) for key, value in start["headers"]
                            if key.lower() not in (b"access-control-allow-origin", b"referrer-policy")]
        if scope["path"] == "/authorize":
            redirect_prefix = (self.settings.redirect_uri + "?").encode()
            for i, (name, value) in enumerate(start["headers"]):
                if name.lower() == b"location" and value.startswith(redirect_prefix):
                    params = dict(parse_qsl(value[len(redirect_prefix):].decode(), keep_blank_values=True))
                    params.pop("error_description", None)
                    params["iss"] = self.settings.issuer
                    start["headers"][i] = (name, redirect_prefix + urlencode(params).encode())
        start["headers"].append((b"referrer-policy", b"no-referrer"))
        start["headers"].append((b"x-robots-tag", b"noindex, nofollow"))
        for message in response:
            await send(message)

    def valid_oauth(self, values, pairs, *, token):
        if len(values) != len(pairs):
            return False
        if token and values.get("grant_type") == "refresh_token":
            return (values.keys() <= {"grant_type", "refresh_token", "client_id", "client_secret", "scope", "resource"}
                    and values.get("resource", self.settings.resource) == self.settings.resource
                    and bool(OPAQUE.fullmatch(values.get("refresh_token", ""))))
        if values.get("redirect_uri") != self.settings.redirect_uri:
            return False
        if values.get("resource") != self.settings.resource:
            return False
        if token:
            return bool(VERIFIER.fullmatch(values.get("code_verifier", "")))
        return values.get("code_challenge_method") == "S256"


def create_remote_app(dashboard, settings):
    dashboard.config["REMOTE_MCP"] = settings
    server = MCPServer(
        "LinkedIn Connector", auth_server_provider=OAuthProvider(settings),
        auth=AuthSettings(
            issuer_url=settings.issuer, resource_server_url=settings.resource,
            validate_token_resource=True, required_scopes=[READ],
            client_registration_options=ClientRegistrationOptions(valid_scopes=list(SCOPES)),
        ),
        log_level="WARNING", subscriptions=False,
    )
    add_tools(server, settings)
    application = server.streamable_http_app(
        json_response=True, stateless_http=True, max_request_body_size=BODY_LIMIT,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[urlsplit(settings.issuer).netloc], allowed_origins=[settings.issuer]
        ),
    )

    async def authorization_metadata(_request):
        return JSONResponse(settings.authorization_metadata())

    async def resource_metadata(_request):
        return JSONResponse({"resource": settings.resource, "authorization_servers": [settings.issuer],
                             "scopes_supported": list(SCOPES), "bearer_methods_supported": ["header"]})

    application.routes.insert(0, Route("/.well-known/oauth-authorization-server", authorization_metadata))
    application.routes.insert(0, Route("/.well-known/oauth-protected-resource", resource_metadata))
    application.routes.insert(0, Route("/.well-known/oauth-protected-resource/mcp", resource_metadata))
    application.routes.append(Mount("/", WSGIMiddleware(dashboard, workers=4, send_queue_size=10)))
    return ProtocolBoundary(RequestBodyLimitMiddleware(application, BODY_LIMIT), settings, dashboard.secret_key)


def create_production_app():
    from wsgi import create_app
    settings = RemoteSettings.from_env(os.environ, production=True)
    if settings is None:
        raise RuntimeError("Set REMOTE_MCP_ORIGIN to enable the remote MCP service.")
    return create_remote_app(create_app(), settings)


def create_development_app():
    from web_app import app
    from saas_db import initialize_database
    settings = RemoteSettings.from_env(os.environ)
    if settings is None or app.config["APP_ENV"] != "development":
        raise RuntimeError("Remote development requires APP_ENV=development and REMOTE_MCP_ORIGIN.")
    initialize_database()
    return create_remote_app(app, settings)
