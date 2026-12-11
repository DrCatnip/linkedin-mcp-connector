"""Browser-only OAuth consent, revocation, and exact-action authorization."""

import json
from datetime import UTC, datetime
from html import escape
from urllib.parse import urlencode

from flask import abort, make_response, redirect, request, session, url_for

import mcp_store as store
from database import DATABASE_ERRORS
from entitlements import LimitReached
from remote_oauth import OPAQUE, mcp_is_enabled
from saas_db import get_linkedin_connection_for_user
from scheduling import (
    Schedule, ScheduleError, cancel_scheduled_post, create_scheduled_post,
    edit_scheduled_post, local_datetime,
)

LABELS = {
    "publish": "Publish on LinkedIn",
    "schedule": "Schedule a LinkedIn post",
    "edit": "Update the scheduled LinkedIn post",
    "cancel": "Cancel the scheduled LinkedIn post",
}


def register_dashboard(app, current_user, page, csrf_field, publish):
    @app.before_request
    def hide_disabled_mcp():
        if request.path.startswith("/integrations/mcp") and not app.config.get("REMOTE_MCP"):
            abort(404)

    @app.after_request
    def protect_confirmation(response):
        if request.path.startswith("/integrations/mcp"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "same-origin"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        return response

    def sign_in():
        if request.method == "GET":
            session["mcp_login_path"] = request.path
        return redirect(url_for("login"))

    @app.route("/integrations/mcp", methods=["GET", "POST"])
    def mcp_dashboard():
        user = current_user()
        if not user:
            return sign_in()
        settings = app.config["REMOTE_MCP"]
        if request.method == "POST":
            store.revoke_grants(user["id"], settings.issuer, settings.resource)
            return redirect(url_for("mcp_dashboard"), code=303)
        grants = store.active_grants(user["id"], settings.issuer, settings.resource)
        rows = "".join(
            f'<li>{escape(g["client_id"])} · {escape(g["scope"])} · '
            f'expires {datetime.fromtimestamp(g["expires_at"], UTC):%Y-%m-%d %H:%M} UTC</li>'
            for g in grants
        )
        return page("ChatGPT and MCP access", f"""
            <h1>ChatGPT and MCP access</h1>
            <p>Use the HTTPS endpoint below when configuring the approved MCP client.</p>
            <p><code>{escape(settings.resource)}</code></p>
            <p>Connect LinkedIn in the dashboard and review each publishing action there.</p>
            {f"<ul>{rows}</ul>" if rows else "<p>No active MCP authorizations.</p>"}
            <form method="post">{csrf_field()}<button>Revoke MCP access</button></form>
            <p><a href="{url_for('dashboard')}">Back to dashboard and publishing history</a></p>
        """)

    @app.route("/integrations/mcp/consent/<request_id>", methods=["GET", "POST"])
    def mcp_consent(request_id):
        if not OPAQUE.fullmatch(request_id):
            abort(404)
        pending = store.pending_authorization(request_id)
        settings = app.config["REMOTE_MCP"]
        if (pending is None or pending["client_id"] != settings.client_id
            or pending["redirect_uri"] != settings.redirect_uri):
            abort(404)
        user = current_user()
        if not user:
            return sign_in()
        if not mcp_is_enabled(user["id"]):
            abort(403)
        if request.method == "POST":
            if request.form.get("approve") != "yes":
                abort(400)
            result = store.approve_authorization(request_id, user["id"])
            if result is None:
                abort(409)
            code, consent = result
            params = {"code": code, "iss": consent["issuer"]}
            if consent["state"] is not None:
                params["state"] = consent["state"]
            return redirect(settings.redirect_uri + "?" + urlencode(params), code=303)
        return page("Authorize MCP access", f"""
            <h1>Authorize MCP access</h1>
            <p>Signed in as {escape(user["email"])}.</p>
            <p>Client {escape(pending["client_id"])} requests {escape(pending["scope"])}.</p>
            <p>Publishing, scheduling, editing, and cancelling require a separate dashboard approval.</p>
            <form method="post">{csrf_field()}<button name="approve" value="yes">Authorize access</button></form>
            <p><a href="{url_for('dashboard')}">Back to dashboard</a></p>
        """)

    @app.route("/integrations/mcp/approve/<uuid:approval_id>", methods=["GET", "POST"])
    def mcp_approve(approval_id):
        user = current_user()
        if not user:
            return sign_in()
        user_id = user["id"]
        if not mcp_is_enabled(user_id):
            abort(403)
        approval_id = str(approval_id)
        if request.method == "GET":
            entry = store.get_approval(user_id, approval_id)
            if entry is None:
                abort(404)
            action, payload = entry["action"], json.loads(entry["payload"])
            account = get_linkedin_connection_for_user(payload["connection_id"], user_id)
            if not account:
                abort(404)
            timing = ""
            if "timestamp" in payload:
                local = local_datetime(payload["timestamp"], payload["timezone"])
                timing = f'<p>{escape(local.strftime("%Y-%m-%d %H:%M %Z (UTC%z)"))}</p>'
            if "expected" in payload and action == "edit":
                prior = payload["expected"]
                timing += f'<p>Current text</p><pre>{escape(prior[1])}</pre>'
            return page("Review LinkedIn action", f"""
                <h1>{LABELS[action]}</h1>
                <p>Account {escape(account["name"] or "LinkedIn member")} (#{payload["connection_id"]})</p>
                {timing}<pre style="white-space: pre-wrap">{escape(payload["text"])}</pre>
                <form method="post">{csrf_field()}<button name="approve" value="yes">Confirm action</button></form>
                <p><a href="{url_for('dashboard')}">Back to dashboard</a></p>
            """)
        if request.form.get("approve") != "yes":
            abort(400)
        entry = store.consume_approval(user_id, approval_id)
        if entry is None:
            abort(404)
        action, payload = entry["action"], json.loads(entry["payload"])
        timestamp = store.now()
        try:
            if action == "publish":
                return publish(user_id, payload["connection_id"], payload["text"], entry["submission_id"])
            if action == "cancel":
                changed = cancel_scheduled_post(user_id, payload["post_id"], timestamp, expected=payload["expected"])
            else:
                schedule = Schedule(payload["connection_id"], payload["text"], payload["timestamp"], payload["timezone"])
                if action == "schedule":
                    _, changed = create_scheduled_post(user_id, entry["submission_id"], schedule, timestamp)
                else:
                    changed = edit_scheduled_post(
                        user_id, payload["post_id"], schedule, timestamp, expected=payload["expected"]
                    )
        except (ScheduleError, LimitReached) as error:
            text = ("This action exceeds your current publishing allowance."
                    if isinstance(error, LimitReached) and app.config["REMOTE_MCP"].directory_safe else str(error))
            return make_response(page("Action unavailable", f"<h1>Action unavailable</h1><p>{escape(text)}</p>"), 409)
        except DATABASE_ERRORS:
            return make_response(page("Action outcome unavailable",
                                      "<h1>Action outcome unavailable</h1><p>Check the dashboard before trying again.</p>"), 503)
        if not changed:
            return make_response(page("Action unavailable",
                                      "<h1>Action unavailable</h1><p>The schedule changed or dispatch already started.</p>"), 409)
        return redirect(url_for("dashboard"), code=303)
