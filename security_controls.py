"""Server-side limits, password changes, and authenticated privacy operations."""

import hashlib
import hmac
import json
import logging
import os
import secrets
from datetime import date, datetime
from html import escape
from ipaddress import ip_address
from time import time

from flask import abort, current_app, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import entitlements
import mcp_store
from config import bounded_setting
from database import is_postgres
from operational_health import log_event
from saas_db import get_connection

LINKEDIN_AUTHORIZATION_URL = "https://www.linkedin.com/oauth/v2/authorization"

DAY = 86400
EXPORT_POSTS = 250
EXPORT_RELATED = 2500
EXPORT_BYTES = 8 * 1024 * 1024
AUTH_METHOD = "scrypt:32768:8:1"
DUMMY_HASH = generate_password_hash("Synthetic timing comparison", method=AUTH_METHOD)
ROUTE_LIMITS = {
    "signup": ("registration", 10, 3600), "login": ("login", 40, 900),
    "account_password": ("password", 12, 900), "account_export": ("export", 5, 3600),
    "account_delete": ("deletion", 6, 3600), "publish_post": ("publish", 60, 60),
    "new_schedule": ("schedule", 45, 60), "edit_schedule": ("schedule", 45, 60),
    "cancel_schedule": ("schedule", 45, 60), "billing_checkout": ("checkout", 10, 900),
    "billing_cancel": ("checkout", 10, 900), "mcp_approve": ("approval", 30, 60),
    "mcp_consent": ("consent", 30, 60), "connect_linkedin": ("connection", 20, 900),
}


def enabled(name, *, default=False):
    value = os.getenv(name, str(default).lower())
    if value not in ("true", "false"):
        raise ValueError(f"{name} must be true or false.")
    return value == "true"


def csp_nonce():
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(24)
    return g.csp_nonce


def canonical_address(value):
    try:
        address = ip_address(value)
        return str(getattr(address, "ipv4_mapped", None) or address)
    except ValueError:
        return "unknown"


def limit_allowed(secret, area, identity, limit, window, *, at=None, global_limit=None):
    limit = bounded_setting("SECURITY_LIMIT_" + area.upper(), limit, 1, 100000)
    timestamp = int(time()) if at is None else at
    start = timestamp // window * window
    secret = secret if isinstance(secret, bytes) else secret.encode()
    with get_connection() as db:
        def consume(kind, key, ceiling):
            raw = f"{kind}\0{area}\0{start}\0{key}".encode()
            bucket = hmac.new(secret, raw, hashlib.sha256).hexdigest()
            return db.execute("""INSERT INTO security_rate_limits (bucket, count, expires_at) VALUES (?, 1, ?)
                                 ON CONFLICT(bucket) DO UPDATE SET count = security_rate_limits.count + 1
                                 WHERE security_rate_limits.count < ? RETURNING count""",
                              (bucket, start + window, ceiling)).fetchone() is not None

        if global_limit is not None and not consume("total", "", global_limit):
            return False
        return consume("actor", identity, limit)


def password_valid(password):
    return 12 <= len(password) <= 128


def password_matches(stored, password):
    return len(password) <= 128 and check_password_hash(stored, password)


def _advance_sessions(db, owner):
    return db.execute("""INSERT INTO account_security VALUES (?, 1) ON CONFLICT(user_id)
                         DO UPDATE SET session_version = account_security.session_version + 1
                         RETURNING session_version""", (owner,)).fetchone()["session_version"]


def revoke_browser_sessions(owner):
    with get_connection() as db:
        mcp_store._lock_user(db, owner)
        if is_postgres(db):
            entitlements.lock_user(db, owner)
        if db.execute("SELECT 1 FROM users WHERE id = ?", (owner,)).fetchone() is not None:
            _advance_sessions(db, owner)


def _close_authorizations(db, owner):
    db.execute("DELETE FROM mcp_oauth_codes WHERE user_id = ?", (owner,))
    db.execute("UPDATE mcp_action_approvals SET payload = NULL WHERE user_id = ?", (owner,))
    db.execute("DELETE FROM mcp_access_tokens WHERE user_id = ?", (owner,))
    db.execute("DELETE FROM mcp_refresh_families WHERE user_id = ?", (owner,))


def change_password(owner, old, new):
    replacement = generate_password_hash(new, method=AUTH_METHOD)
    with get_connection() as db:
        mcp_store._lock_user(db, owner)
        if is_postgres(db):
            entitlements.lock_user(db, owner)
        user = db.execute("SELECT password_hash FROM users WHERE id = ?", (owner,)).fetchone()
        if user is None or not password_matches(user["password_hash"], old):
            return None
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (replacement, owner))
        version = _advance_sessions(db, owner)
        _close_authorizations(db, owner)
        return version


def delete_account(owner, password):
    timestamp = int(time())
    retention = bounded_setting("FINANCIAL_RETENTION_DAYS", 2922, 1, 36525)
    with get_connection() as db:
        mcp_store._lock_user(db, owner)
        if is_postgres(db):
            entitlements.lock_user(db, owner)
        user = db.execute("SELECT password_hash FROM users WHERE id = ?", (owner,)).fetchone()
        if user is None or not password_matches(user["password_hash"], password):
            return "incorrect"
        if db.execute("""SELECT 1 FROM billing_subscriptions WHERE user_id = ? AND open_slot = 1
                         AND state NOT IN ('cancelled', 'expired') LIMIT 1""", (owner,)).fetchone():
            return "subscription_open"
        if db.execute("""SELECT 1 FROM payment_event_inbox AS i JOIN billing_subscriptions AS b ON b.id = i.checkout_ref
                         WHERE b.user_id = ? AND i.state <> 'done' LIMIT 1""", (owner,)).fetchone():
            return "subscription_open"
        db.execute("""INSERT INTO retained_financial_records
                      (payment_id, provider_subscription, amount_minor, currency, plan, paid_at, retain_until)
                      SELECT p.payment_id, s.provider_id, p.amount_minor, p.currency, s.plan, p.received_at, ?
                      FROM billing_payments AS p JOIN billing_subscriptions AS s ON s.id = p.subscription_id
                      WHERE s.user_id = ? ON CONFLICT(payment_id) DO NOTHING""", (timestamp + retention * DAY, owner))
        db.execute("DELETE FROM users WHERE id = ?", (owner,))
    return "deleted"


class ExportLimit(ValueError):
    pass


def account_export(owner, posts_after=0):
    queries = {
        "account": "SELECT email, created_at FROM users WHERE id = ?",
        "linkedin_connections": """SELECT id, linkedin_sub, name, linkedin_email, connected_at, expires_in
                                    FROM linkedin_connections WHERE user_id = ? ORDER BY id""",
        "posts": """SELECT id, connection_id, post_text, status, created_at, published_at,
                    linkedin_post_id, scheduled_at, schedule_timezone
                    FROM linkedin_posts WHERE user_id = ? AND id > ? ORDER BY id""",
        "mcp_authorizations": """SELECT client_id, scope, idle_until, absolute_until, revoked_at
                                 FROM mcp_refresh_families WHERE user_id = ? ORDER BY absolute_until""",
        "subscriptions": """SELECT plan, state, amount_minor, currency, created_at, paid_until
                             FROM billing_subscriptions WHERE user_id = ? ORDER BY created_at""",
        "payments": """SELECT p.payment_id, p.amount_minor, p.currency, p.received_at, p.period_end
                       FROM billing_payments AS p JOIN billing_subscriptions AS b ON b.id = p.subscription_id
                       WHERE b.user_id = ? ORDER BY p.received_at""",
    }
    entries = {}
    total = 0
    with get_connection() as db:
        for name, sql in queries.items():
            is_posts = name == "posts"
            limit = EXPORT_POSTS if is_posts else EXPORT_RELATED
            args = (owner, posts_after) if is_posts else (owner,)
            rows = []
            for row in db.execute(sql + " LIMIT ?", (*args, limit + 1)):
                if len(rows) == limit:
                    if not is_posts:
                        raise ExportLimit
                    entries["posts_next_cursor"] = rows[-1]["id"]
                    break
                record = dict(row)
                total += len(json.dumps(record, default=_serialize))
                if total > EXPORT_BYTES:
                    raise ExportLimit
                rows.append(record)
            entries[name] = rows
    return json.dumps(entries, default=_serialize)


def _serialize(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError("Unexpected export value.")


def register_account_controls(app, current_user, page, csrf_field):
    @app.before_request
    def abuse_controls():
        route = ROUTE_LIMITS.get(request.endpoint)
        if route and (request.method == "POST" or request.endpoint == "connect_linkedin"):
            name, limit, window = route
            user = session.get("user_id")
            identity = f"user:{user}" if user and name not in ("login", "registration") else canonical_address(request.remote_addr)
            global_limit = {"login": 600, "registration": 200}.get(name)
            if not limit_allowed(app.secret_key, name, identity, limit, window, global_limit=global_limit):
                log_event(app.logger, logging.WARNING, "rate_limited", area=name)
                return {"error": "rate_limited"}, 429, {"Retry-After": str(window)}

    @app.after_request
    def private_responses(response):
        if (response.status_code == 429 and request.endpoint in ROUTE_LIMITS
                and request.accept_mimetypes.best == "text/html" and response.is_json
                and response.get_json(silent=True) == {"error": "rate_limited"}):
            wait = escape(response.headers.get("Retry-After", "900"))
            response.set_data(page("Please wait", f"""
                <h1>Too many requests</h1>
                <p role="alert">Wait {wait} seconds before trying again.</p>
                <a href="/">Go back to Social Publisher</a>"""))
            response.mimetype = "text/html"
            response.headers["Cache-Control"] = "no-store"
            response.vary.add("Accept")
        if not indexing_enabled() or request.endpoint not in ("home", "pricing", "robots", "sitemap"):
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        if request.path.startswith(("/account", "/billing")) or session.get("user_id"):
            response.headers["Cache-Control"] = "no-store"
        if response.mimetype == "text/html":
            # Chromium applies form-action to the redirect from the consent POST.
            form_action = "'self'"
            if request.endpoint == "connect_linkedin" and request.method == "GET" and response.status_code == 200:
                form_action += f" {LINKEDIN_AUTHORIZATION_URL}"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
                f"form-action {form_action}; "
                f"script-src 'nonce-{csp_nonce()}'; style-src 'self' 'unsafe-inline'"
            )
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.get("/account")
    def account():
        owner = current_user()
        if owner is None:
            return redirect(url_for("login"))
        return page("Account settings", f"""<h1>Account settings</h1>
            <p>{escape(owner["email"])}</p>
            <fieldset class="choice"><legend>Appearance on this device</legend>
            <label><input type="radio" name="appearance" value="system">System</label>
            <label><input type="radio" name="appearance" value="light">Light</label>
            <label><input type="radio" name="appearance" value="dark">Dark</label></fieldset>
            <a href="/dashboard?view=integrations">Manage connected accounts and clients</a>
            <h2>Change password</h2>
            <form method="post" action="/account/password">{csrf_field()}
              <label>Current password <input type="password" name="old" autocomplete="current-password" required></label>
              <label>New password <input type="password" name="new" autocomplete="new-password" minlength="12" maxlength="128" required></label>
              <button>Change password</button>
            </form>
            <h2>Export account data</h2>
            <p>Post history is exported in pages. If the file contains a next-post cursor, enter it to download the next page.</p>
            <form method="post" action="/account/export">{csrf_field()}
              <label>Post cursor <input name="posts_after" value="0" inputmode="numeric" maxlength="19"></label>
              <button>Download account data</button>
            </form>
            <h2>Delete account</h2>
            <p>Deletion is irreversible. It removes the account, connections and posts stored here,
               stops pending publishing, and revokes MCP access. Requests already sent to LinkedIn may complete.
               LinkedIn posts, provider records, and encrypted backups may remain. Minimal financial records
               are retained. Cancel any open subscription or checkout before deleting.</p>
            <form method="post" action="/account/delete">{csrf_field()}
              <label>Current password <input type="password" name="password" autocomplete="current-password" required></label>
              <label>Type DELETE <input name="confirmation" required autocomplete="off"></label>
              <button class="danger">Delete account permanently</button>
            </form>""")

    @app.post("/account/password")
    def account_password():
        owner = current_user()
        if owner is None:
            abort(401)
        new = request.form.get("new", "")
        if not password_valid(new):
            return page("Password change", "<h1>Choose a password with 12 to 128 characters</h1>"), 400
        version = change_password(owner["id"], request.form.get("old", ""), new)
        if version is None:
            return page("Password change", "<h1>Current password was incorrect</h1>"), 403
        session.clear()
        session.permanent = True
        session.update(user_id=owner["id"], session_version=version, signed_in_at=int(time()))
        log_event(current_app.logger, logging.INFO, "password_changed")
        return redirect(url_for("account"), code=303)

    @app.post("/account/export", endpoint="account_export")
    def account_export_route():
        owner = current_user()
        if owner is None:
            abort(401)
        cursor = request.form.get("posts_after", "0")
        if not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 19 or int(cursor) >= 2**63:
            abort(400)
        try:
            data = account_export(owner["id"], int(cursor))
        except ExportLimit:
            return {"error": "export_size_limit", "message": "Contact the operator to arrange a larger export."}, 413
        return current_app.response_class(data, mimetype="application/json",
                                          headers={"Content-Disposition": 'attachment; filename="social-publisher-data.json"'})

    @app.post("/account/delete")
    def account_delete():
        owner = current_user()
        if owner is None:
            abort(401)
        if request.form.get("confirmation") != "DELETE":
            return page("Account deletion", "<h1>Type DELETE to confirm</h1>"), 400
        result = delete_account(owner["id"], request.form.get("password", ""))
        if result == "incorrect":
            return page("Account deletion", "<h1>Current password was incorrect</h1>"), 403
        if result == "subscription_open":
            return page("Account deletion", '<h1>Resolve your subscription before deleting</h1><p><a href="/billing">Open Billing</a></p>'), 409
        session.clear()
        log_event(current_app.logger, logging.INFO, "account_deleted")
        return redirect(url_for("home"), code=303)


def indexing_enabled():
    return (current_app.config["APP_ENV"] == "production"
            and os.getenv("PUBLIC_WEB_ACCESS") == "true" and os.getenv("PUBLIC_INDEXING") == "true")
