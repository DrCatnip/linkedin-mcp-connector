import logging
import os
import secrets
from html import escape
from time import time
from urllib.parse import urlencode
from uuid import UUID, uuid4

import requests
from cryptography.fernet import InvalidToken
from dotenv import load_dotenv

from flask import (
    Flask,
    abort,
    flash,
    get_flashed_messages,
    redirect,
    request,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFProtect, generate_csrf
from markupsafe import Markup
from werkzeug.security import generate_password_hash

from config import load_config
import billing
from billing_dashboard import register_billing
from database import DATABASE_ERRORS
from entitlements import LimitReached
from operational_health import log_event
from remote_dashboard import register_dashboard as register_remote_dashboard
from security_controls import (
    AUTH_METHOD, DUMMY_HASH, csp_nonce, enabled, limit_allowed, password_matches, password_valid,
    register_account_controls, revoke_browser_sessions,
)
from launch_web import landing, register_launch_pages, registration_open
from saas_db import (
    authorize_post_dispatch,
    check_database_readiness,
    create_user,
    decrypt_access_token,
    delete_connection_for_user,
    get_connections_for_user,
    get_or_create_post_submission,
    get_posts_for_user,
    get_user_by_email,
    get_user_by_id,
    initialize_database,
    save_connection,
    update_post_attempt,
)
from linkedin_client import (
    MAX_POST_LENGTH,
    LinkedInPublishError,
    LinkedInPublishUncertainError,
    publish_text_post_for_member,
    validate_post_text,
)
from scheduling import (
    ScheduleError,
    cancel_scheduled_post,
    create_scheduled_post,
    edit_scheduled_post,
    get_scheduled_post,
    get_upcoming_posts,
    local_datetime,
    parse_schedule,
)

if os.getenv("APP_ENV", "").strip().casefold() != "production":
    load_dotenv()

app = Flask(__name__)
app.config.from_mapping(load_config())

csrf = CSRFProtect(app)

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"

SCOPES = "openid profile w_member_social"


def csrf_field():
    return Markup(
        '<input type="hidden" name="csrf_token" value="'
        + escape(generate_csrf())
        + '">'
    )


app.jinja_env.globals["csrf_field"] = csrf_field


def page(title, content, *, head=""):
    return f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport"
              content="width=device-width, initial-scale=1.0">
        <title>{escape(title)} - Social Publisher</title>
        {head}
        <style>
            * {{ box-sizing: border-box; }}
            body {{
                font-family: Arial, sans-serif;
                background: #f3f6fb;
                margin: 0;
                padding: 35px 15px;
                color: #172033;
            }}
            .card {{
                background: white;
                width: 100%;
                max-width: 980px;
                margin: 30px auto;
                padding: 32px;
                border-radius: 16px;
                box-shadow: 0 8px 30px rgba(0,0,0,.07);
            }}
            h1 {{ color: #1d4ed8; }}
            label {{
                display: block;
                margin: 16px 0 6px;
                font-weight: bold;
            }}
            input {{
                width: 100%;
                padding: 12px;
                border: 1px solid #ccd3df;
                border-radius: 7px;
            }}
            select, textarea {{
                width: 100%;
                padding: 12px;
                border: 1px solid #ccd3df;
                border-radius: 7px;
                font: inherit;
            }}
            textarea {{
                min-height: 180px;
                resize: vertical;
            }}
            input[type="checkbox"] {{ width: auto; }}
            button, .button {{
                display: inline-block;
                border: 0;
                background: #0a66c2;
                color: white;
                padding: 12px 18px;
                border-radius: 7px;
                text-decoration: none;
                cursor: pointer;
                margin-top: 16px;
                font-weight: bold;
            }}
            .secondary {{
                background: #475569;
            }}
            .danger {{
                background: #b91c1c;
            }}
            .muted {{ color: #64748b; }}
            .connection {{
                border: 1px solid #e2e8f0;
                padding: 16px;
                border-radius: 10px;
                margin: 14px 0;
            }}
            .inline {{ display: inline; }}
            .composer-grid {{
                display: grid;
                grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
                gap: 20px;
                align-items: start;
                margin-top: 20px;
            }}
            .post-preview {{
                min-height: 180px;
                padding: 16px;
                border: 1px solid #e2e8f0;
                border-radius: 10px;
                background: #f8fafc;
                white-space: pre-wrap;
                overflow-wrap: anywhere;
            }}
            .post-text {{ white-space: pre-wrap; overflow-wrap: anywhere; }}
            .notice {{
                padding: 12px 16px;
                border-radius: 8px;
                margin: 16px 0;
            }}
            .notice-success {{ background: #dcfce7; color: #166534; }}
            .notice-error {{ background: #fee2e2; color: #991b1b; }}
            .notice-warning {{ background: #fef3c7; color: #92400e; }}
            .history-item {{
                border-top: 1px solid #e2e8f0;
                padding: 18px 0;
            }}
            .status {{ font-weight: bold; text-transform: capitalize; }}
            @media (max-width: 680px) {{
                .card {{ padding: 22px; }}
                .composer-grid {{ grid-template-columns: 1fr; }}
            }}
        </style>
    </head>
    <body>
        <main class="card">
            {content}
        </main>
    </body>
    </html>
    """


def current_user():
    user_id = session.get("user_id")

    if not user_id:
        return None

    user = get_user_by_id(user_id)
    signed_in = session.get("signed_in_at")
    expired = signed_in is not None and time() - signed_in >= app.permanent_session_lifetime.total_seconds()
    if user is None or expired or user["session_version"] != session.get("session_version", 0):
        session.clear()
        return None
    return user


def login_required():
    if not current_user():
        return redirect(url_for("login"))

    return None


@app.get("/health/live")
def liveness():
    return {"status": "ok"}, 200, {"Cache-Control": "no-store"}


@app.get("/health/ready")
def readiness():
    try:
        check_database_readiness()
    except (*DATABASE_ERRORS, RuntimeError):
        return {"status": "unavailable"}, 503, {"Cache-Control": "no-store"}
    return {"status": "ready"}, 200, {"Cache-Control": "no-store"}


@app.get("/health/mcp")
def mcp_readiness():
    if app.config.get("REMOTE_MCP") is None:
        return {"status": "disabled"}, 404, {"Cache-Control": "no-store"}
    return readiness()


@app.route("/")
def home():
    if current_user():
        return redirect(url_for("dashboard"))

    return landing(page)


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if not registration_open():
        abort(404)
    if current_user():
        return redirect(url_for("dashboard"))

    error = ""

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        local, _, domain = email.partition("@")
        if not local or not domain or len(email) > 254 or email.count("@") != 1 or any(char.isspace() for char in email):
            error = "Please enter a valid email address."
        elif not password_valid(password):
            error = "Password must have 12 to 128 characters."
        else:
            password_hash = generate_password_hash(password, method=AUTH_METHOD)
            try:
                user_id = create_user(email, password_hash)
                session.clear()
                session.permanent = True
                session.update(user_id=user_id, session_version=0, signed_in_at=int(time()))
                return redirect(url_for("dashboard"))
            except DATABASE_ERRORS:
                log_event(app.logger, logging.WARNING, "signup_failed")
                error = "Could not create your account."

    content = f"""
        <h1>Create your account</h1>
        <p>Start on the Free plan without payment details.</p>
        <p>{escape(error)}</p>

        <form method="POST">
            { csrf_field() }
            <label>Email</label>
            <input type="email" name="email"
                   autocomplete="email" required>

            <label>Password</label>
            <input type="password" name="password"
                   autocomplete="new-password"
                   minlength="12" maxlength="128" required>

            <button type="submit">Sign up</button>
        </form>

        <p>Already registered? <a href="/login">Log in</a></p>
    """

    return page("Sign up", content)


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("dashboard"))

    error = ""

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not limit_allowed(app.secret_key, "login_account", email[:254], 12, 900):
            log_event(app.logger, logging.WARNING, "login_throttled")
            return {"error": "rate_limited"}, 429, {"Retry-After": "900"}
        user = get_user_by_email(email) if len(email) <= 254 else None
        matches = password_matches(user["password_hash"] if user else DUMMY_HASH, password)
        if user and matches:
            return_path = session.get("mcp_login_path")
            session.clear()
            session.permanent = True
            session.update(user_id=user["id"], session_version=user["session_version"], signed_in_at=int(time()))

            if return_path and return_path.startswith("/integrations/mcp/"):
                return redirect(return_path)
            return redirect(url_for("dashboard"))

        log_event(app.logger, logging.WARNING, "authentication_failed")
        error = "Email or password is incorrect."

    content = f"""
        <h1>Log in</h1>
        <p>{escape(error)}</p>

        <form method="POST">
            { csrf_field() }
            <label>Email</label>
            <input type="email" name="email"
                   autocomplete="email" required>

            <label>Password</label>
            <input type="password" name="password"
                   autocomplete="current-password" required>

            <button type="submit">Log in</button>
        </form>

        {'<p>New here? <a href="/signup">Create an account</a></p>' if registration_open() else ''}
    """

    return page("Log in", content)


@app.route("/logout", methods=["POST"])
def logout():
    owner = current_user()
    if owner is not None:
        revoke_browser_sessions(owner["id"])
    session.clear()
    return redirect(url_for("home"))


@app.route("/dashboard")
def dashboard():
    user = current_user()

    if not user:
        return redirect(url_for("login"))

    connections = get_connections_for_user(user["id"])

    connection_html = ""
    connection_options = ""

    if connections:
        for connection in connections:
            name = escape(connection["name"] or "LinkedIn member")
            email = escape(connection["linkedin_email"] or "")
            connected_at = escape(str(connection["connected_at"]))
            connection_options += (
                f'<option value="{connection["id"]}">{name}'
                f'{(" - " + email) if email else ""}</option>'
            )

            connection_html += f"""
                <div class="connection">
                    <strong>{name}</strong>
                    <p>{email}</p>
                    <p class="muted">Connected: {connected_at}</p>

                    <form method="POST" action="/disconnect/{connection['id']}">
                        { csrf_field() }
                        <button class="danger" type="submit">
                            Disconnect
                        </button>
                    </form>
                </div>
            """
    else:
        connection_html = """
            <p>No LinkedIn accounts connected yet.</p>
        """

    if connections:
        composer_html = f"""
            <section aria-labelledby="composer-heading">
                <h2 id="composer-heading">Create a LinkedIn post</h2>
                <p class="muted">Write, review your preview, then confirm to publish.</p>
                <form method="POST" action="/publish" id="publish-form">
                    { csrf_field() }
                    <input type="hidden" name="submission_id" value="{uuid4()}">
                    <label for="connection-id">Publish from</label>
                    <select id="connection-id" name="connection_id" required>
                        {connection_options}
                    </select>

                    <label for="post-text">Post text</label>
                    <textarea id="post-text" name="text" required
                              aria-describedby="character-count"></textarea>
                    <p id="character-count" class="muted">0 / {MAX_POST_LENGTH} characters</p>

                    <div class="composer-grid">
                        <div>
                            <h3>Preview</h3>
                            <div id="post-preview" class="post-preview"
                                 aria-live="polite">Your post preview will appear here.</div>
                        </div>
                        <div>
                            <p class="muted">Review the preview before publishing.
                               LinkedIn may not allow a published post to be recalled.</p>
                            <input type="hidden" name="confirm_publish"
                                   id="confirm-publish" value="">
                            <button type="submit">Publish to LinkedIn</button>
                        </div>
                    </div>
                </form>
            </section>
            <script nonce="{csp_nonce()}">
                (function () {{
                    const form = document.getElementById("publish-form");
                    const textarea = document.getElementById("post-text");
                    const preview = document.getElementById("post-preview");
                    const count = document.getElementById("character-count");
                    const confirmation = document.getElementById("confirm-publish");
                    const publishButton = form.querySelector('button[type="submit"]');

                    function updatePreview() {{
                        const text = textarea.value;
                        const characterCount = Array.from(text).length;
                        preview.textContent = text || "Your post preview will appear here.";
                        count.textContent = characterCount + " / {MAX_POST_LENGTH} characters";
                        count.classList.toggle(
                            "notice-error",
                            characterCount > {MAX_POST_LENGTH}
                        );
                    }}

                    textarea.addEventListener("input", updatePreview);
                    form.addEventListener("submit", function (event) {{
                        if (!textarea.value.trim()) {{
                            event.preventDefault();
                            textarea.focus();
                            return;
                        }}
                        if (Array.from(textarea.value).length > {MAX_POST_LENGTH}) {{
                            event.preventDefault();
                            window.alert("Posts must be {MAX_POST_LENGTH} characters or fewer.");
                            return;
                        }}
                        if (!window.confirm("Publish this post to the selected LinkedIn account?")) {{
                            event.preventDefault();
                            return;
                        }}
                        confirmation.value = "yes";
                        publishButton.disabled = true;
                        publishButton.textContent = "Publishing...";
                    }});
                }})();
            </script>
        """
    else:
        composer_html = """
            <section>
                <h2>Create a LinkedIn post</h2>
                <p class="muted">Connect a LinkedIn account before composing a post.</p>
            </section>
        """

    messages_html = "".join(
        f'<div class="notice notice-{escape(category)}" role="status">'
        f'{escape(message)}</div>'
        for category, message in get_flashed_messages(with_categories=True)
    )
    usage = billing.summary(user["id"])
    settings = app.config.get("REMOTE_MCP")
    directory_safe = settings is not None and settings.directory_safe
    commercial_links = "" if directory_safe else '<a href="/billing">Billing and usage</a> · <a href="/pricing">Compare plans</a>'
    plan_label = "" if directory_safe else f'{escape(usage["plan"].title())} plan · '

    history_html = ""
    for post in get_posts_for_user(user["id"], include_upcoming=False):
        status = escape(post["status"].replace("_", " "))
        post_text = escape(post["post_text"])
        created_at = escape(str(post["created_at"]))
        published_at = escape(str(post["published_at"] or ""))
        post_id = escape(post["linkedin_post_id"] or "")
        error_message = escape(post["error_message"] or "")
        unresolved = post["status"] in ("pending_dispatch", "publishing")
        history_html += f"""
            <article class="history-item">
                <p class="status">{status}</p>
                <p class="post-text">{post_text}</p>
                <p class="muted">Attempt #{post["id"]} · {created_at}</p>
                {schedule_timing(post) if post["scheduled_at"] is not None else ""}
                {f'<p class="muted">Published: {published_at}</p>' if published_at else ""}
                {f'<p class="muted">LinkedIn post ID: {post_id}</p>' if post_id else ""}
                {f'<p class="notice notice-warning">{error_message}</p>' if error_message else ""}
                {'<p class="notice notice-warning">The outcome is not recorded yet. '
                 'Check LinkedIn before submitting again.</p>' if unresolved else ""}
            </article>
        """
    if not history_html:
        history_html = '<p class="muted">Your published posts will appear here.</p>'

    content = f"""
        <h1>Your dashboard</h1>
        <p>Logged in as <strong>{escape(user['email'])}</strong></p>
        {messages_html}
        <p>{plan_label}{usage["posts_remaining"]} posts remaining. {commercial_links}</p>
        <p><a href="/account">Account, export, and deletion</a> · <a href="/onboarding">Publishing and connection help</a></p>
        {'<p><a href="/integrations/mcp">Manage ChatGPT and MCP access</a></p>' if app.config.get("REMOTE_MCP") else ""}

        <a class="button" href="/connect/linkedin">
            Connect LinkedIn
        </a>

        <h2>Your connections</h2>
        {connection_html}

        {composer_html}

        <section aria-labelledby="scheduled-heading">
            <h2 id="scheduled-heading">Scheduled posts</h2>
            {f'<a class="button" href="{url_for("new_schedule")}">Schedule a post</a>' if connections else ""}
            {upcoming_schedule_html(user["id"])}
        </section>

        <section aria-labelledby="history-heading">
            <h2 id="history-heading">Publishing history</h2>
            {history_html}
        </section>

        <form method="POST" action="/logout">
            { csrf_field() }
            <button class="secondary" type="submit">Log out</button>
        </form>
    """

    return page("Dashboard", content)


def save_publish_outcome(post_id, user_id, status, message, linkedin_post_id=None):
    for _ in range(2):
        try:
            if update_post_attempt(
                post_id,
                user_id,
                status,
                linkedin_post_id=linkedin_post_id,
                error_message=None if status == "published" else message,
            ):
                return True
        except DATABASE_ERRORS:
            continue
        break

    log_event(app.logger, logging.ERROR, "immediate_outcome_write_failed", post_id=post_id, status=status)
    return False


def finish_publish(post_id, user_id, status, message, linkedin_post_id=None):
    saved = save_publish_outcome(post_id, user_id, status, message, linkedin_post_id)
    if not saved:
        if status == "published":
            message = (
                "LinkedIn confirmed the post, but its history could not be saved. "
                "Check LinkedIn before trying again."
            )
        else:
            message += " The outcome could not be saved to history."
        return page(
            "Publishing outcome",
            f'<h1>Publishing outcome</h1>'
            f'<p class="notice notice-warning" role="status">{escape(message)} Attempt #{post_id}.</p>'
            f'<a class="button" href="{url_for("dashboard")}">Back to dashboard</a>',
        )
    category = {"published": "success", "failed": "error", "uncertain": "warning"}
    flash(message, category[status])
    return redirect(url_for("dashboard"))


def send_immediate_post(linked_account, post_text):
    expires_at = linked_account["expires_at"]
    if expires_at is not None and expires_at <= time():
        return "failed", "The LinkedIn connection expired. Reconnect your account.", None
    try:
        access_token = decrypt_access_token(linked_account["encrypted_access_token"])
    except InvalidToken:
        message = "The saved LinkedIn connection could not be unlocked. Reconnect the account."
        return "failed", message, None
    except (RuntimeError, ValueError):
        return "failed", "Publishing is not configured on this server. Please try again later.", None

    try:
        linkedin_post_id = publish_text_post_for_member(
            post_text, access_token, linked_account["linkedin_sub"]
        )
    except LinkedInPublishError as error:
        if error.status_code == 401:
            message = "LinkedIn rejected the connection. Reconnect your account and try again."
        elif error.status_code == 403:
            message = "LinkedIn denied publishing. Check the account's permissions and reconnect if needed."
        else:
            message = f"LinkedIn rejected the post (HTTP {error.status_code}). Review it and try again."
        return "failed", message, None
    except LinkedInPublishUncertainError:
        pass
    except Exception:
        log_event(app.logger, logging.ERROR, "immediate_dispatch_uncertain")
    else:
        return "published", "Your LinkedIn post was published successfully.", linkedin_post_id

    return "uncertain", (
        "LinkedIn's response was inconclusive. The post may have been "
        "published. Check LinkedIn before trying again."
    ), None


@app.route("/publish", methods=["POST"])
def publish_post():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    user_id = user["id"]

    raw_text = request.form.get("text", "")
    try:
        post_text = validate_post_text(raw_text)
    except ValueError:
        flash(
            f"Posts must be {MAX_POST_LENGTH} characters or fewer."
            if raw_text.strip() else "Write a post before publishing.",
            "error",
        )
        return redirect(url_for("dashboard"))
    if request.form.get("confirm_publish") != "yes":
        flash("Confirm the publishing prompt before submitting.", "error")
        return redirect(url_for("dashboard"))

    try:
        connection_id = int(request.form.get("connection_id", ""))
        if not 0 < connection_id < 2**63:
            raise ValueError
    except ValueError:
        flash("Select a connected LinkedIn account.", "error")
        return redirect(url_for("dashboard"))

    try:
        submission_id = UUID(request.form.get("submission_id", ""))
        if submission_id.version != 4:
            raise ValueError
    except ValueError:
        flash("Open the dashboard and confirm the post again.", "error")
        return redirect(url_for("dashboard"))

    return execute_immediate_publish(user_id, connection_id, post_text, str(submission_id))


def execute_immediate_publish(user_id, connection_id, post_text, submission_id):
    """Run the same durable dispatch workflow after dashboard or MCP approval."""
    try:
        attempt, created = get_or_create_post_submission(
            user_id, connection_id, post_text, submission_id
        )
    except DATABASE_ERRORS:
        log_event(app.logger, logging.ERROR, "immediate_reservation_failed")
        flash(
            "The publishing attempt could not be saved. This request did not send a "
            "LinkedIn post. Check publishing history before trying again.",
            "error",
        )
        return redirect(url_for("dashboard"))

    if attempt is None:
        flash("That LinkedIn account is unavailable. Select one of your connected accounts.", "error")
        return redirect(url_for("dashboard"))

    post_id = attempt["id"]
    if not created:
        if (
            attempt["scheduled_at"] is not None
            or attempt["post_text"] != post_text
            or attempt["submission_connection_id"] != connection_id
        ):
            flash("This confirmation is already tied to a different post or account. Confirm again.", "error")
            return redirect(url_for("dashboard"))
        status = attempt["status"]
        if status in ("pending_dispatch", "publishing", "uncertain"):
            flash(
                f"Attempt #{post_id} already exists. Its outcome may be unresolved. "
                "Check LinkedIn before submitting again.",
                "warning",
            )
        else:
            flash(f"Attempt #{post_id} was already submitted. See publishing history for its result.")
        return redirect(url_for("dashboard"))

    try:
        linked_account = authorize_post_dispatch(post_id, user_id)
    except LimitReached as error:
        settings = app.config.get("REMOTE_MCP")
        message = "Your publishing allowance has been reached." if settings and settings.directory_safe else str(error)
        return finish_publish(post_id, user_id, "failed", message)
    except DATABASE_ERRORS:
        return finish_publish(
            post_id, user_id, "failed",
            "Publishing could not be authorized. No request was sent for this attempt.",
        )
    if linked_account is None:
        return finish_publish(
            post_id, user_id, "failed",
            "That LinkedIn account was disconnected before publishing. Reconnect it before trying again.",
        )

    status, message, linkedin_post_id = send_immediate_post(linked_account, post_text)
    return finish_publish(post_id, user_id, status, message, linkedin_post_id)


def schedule_timing(post):
    timezone = post["schedule_timezone"]
    scheduled = local_datetime(post["scheduled_at"], timezone)
    display_format = "%Y-%m-%d %H:%M %Z (UTC%z)"
    detail = f"Scheduled for {scheduled.strftime(display_format)} · {timezone}"
    if post["status"] == "scheduled" and post["attempt_count"]:
        retry = local_datetime(post["next_attempt_at"], timezone)
        detail += f" · Next retry {retry.strftime(display_format)}"
    return f'<p class="muted">{escape(detail)}</p>'


def schedule_is_editable(post):
    return post["status"] in ("scheduled", "claimed") and post["attempt_count"] == 0


def upcoming_schedule_html(user_id):
    cards = []
    for post in get_upcoming_posts(user_id):
        status = {
            "scheduled": "Retry scheduled" if post["attempt_count"] else "Scheduled",
            "claimed": "Preparing to publish",
            "publishing": "Publishing outcome pending",
        }[post["status"]]
        account = post["account_name"] or "LinkedIn member"
        if post["connection_id"] is None:
            account = "LinkedIn account disconnected"
        controls = ""
        if schedule_is_editable(post):
            controls = f"""
                <a class="button secondary" href="{url_for("edit_schedule", post_id=post["id"])}">Edit</a>
                <form class="inline" method="POST" action="{url_for("cancel_schedule", post_id=post["id"])}">
                    {csrf_field()}
                    <button type="submit" class="danger">Cancel schedule</button>
                </form>
            """
        cards.append(f"""
            <article class="history-item">
                <p class="status">{status}</p>
                <p class="post-text">{escape(post["post_text"])}</p>
                {schedule_timing(post)}
                <p class="muted">{escape(account)} · Post #{post["id"]}</p>
                {controls}
            </article>
        """)
    return "".join(cards) or '<p class="muted">No upcoming posts.</p>'


def schedule_form(connections, values, *, editing=False, error=""):
    title = "Edit scheduled post" if editing else "Schedule a LinkedIn post"
    confirm = "Confirm these schedule changes" if editing else "Confirm this scheduled publication"
    button = "Save schedule" if editing else "Schedule post"
    selected_id = values.get("connection_id", "")
    options = "".join(
        f'<option value="{account["id"]}" {"selected" if str(account["id"]) == selected_id else ""}>'
        f'{escape(account["name"] or "LinkedIn member")}'
        f'{escape(" · " + account["linkedin_email"]) if account["linkedin_email"] else ""}</option>'
        for account in connections
    )
    if not options:
        return page(title, f"""
            <h1>{title}</h1>
            <p>Connect a LinkedIn account before choosing a schedule.</p>
            <a class="button secondary" href="{url_for("dashboard")}">Back to dashboard</a>
        """)
    submission = "" if editing else (
        f'<input type="hidden" name="submission_id" value="{escape(values.get("submission_id") or str(uuid4()))}">'
    )
    notice = f'<p class="notice notice-error" role="alert">{escape(error)}</p>' if error else ""
    return page(title, f"""
        <h1>{title}</h1>
        {notice}
        <form method="POST">
            {csrf_field()}
            {submission}
            <label for="schedule-account">Publish from</label>
            <select id="schedule-account" name="connection_id" required>
                <option value="">Select a LinkedIn account</option>
                {options}
            </select>
            <label for="schedule-text">Post text</label>
            <textarea id="schedule-text" name="text" required>{escape(values.get("text", ""))}</textarea>
            <p class="muted">Up to {MAX_POST_LENGTH} characters</p>
            <label for="schedule-time">Local publishing time</label>
            <input type="datetime-local" id="schedule-time" name="local_time"
                   value="{escape(values.get("local_time", ""))}" required>
            <label for="schedule-zone">Timezone (IANA name)</label>
            <input id="schedule-zone" name="timezone" list="schedule-zones"
                   value="{escape(values.get("timezone", "UTC"))}" required>
            <datalist id="schedule-zones">
                <option value="UTC"><option value="Asia/Kolkata"><option value="Asia/Singapore">
                <option value="Europe/London"><option value="Europe/Paris">
                <option value="America/New_York"><option value="America/Los_Angeles">
                <option value="Australia/Sydney">
            </datalist>
            <label for="schedule-occurrence">If the local time occurs twice</label>
            <select id="schedule-occurrence" name="occurrence">
                <option value="">Choose only for a repeated time</option>
                <option value="earlier" {"selected" if values.get("occurrence") == "earlier" else ""}>
                    Earlier occurrence
                </option>
                <option value="later" {"selected" if values.get("occurrence") == "later" else ""}>
                    Later occurrence
                </option>
            </select>
            <label>
                <input type="checkbox" name="confirm_schedule" value="yes" required>
                {confirm}
            </label>
            <button type="submit">{button}</button>
            <a class="button secondary" href="{url_for("dashboard")}">Back to dashboard</a>
        </form>
    """)


def schedule_from_form():
    if request.form.get("confirm_schedule") != "yes":
        raise ScheduleError("Confirm the schedule before submitting.")
    return parse_schedule(
        request.form.get("connection_id", ""), request.form.get("text", ""),
        request.form.get("local_time", ""), request.form.get("timezone", ""),
        request.form.get("occurrence", ""),
    )


@app.route("/schedule", methods=["GET", "POST"])
def new_schedule():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    connections = get_connections_for_user(user["id"])
    if request.method == "GET":
        return schedule_form(connections, {})

    try:
        _, created = create_scheduled_post(
            user["id"], request.form.get("submission_id", ""), schedule_from_form(), int(time())
        )
    except (ScheduleError, LimitReached) as error:
        return schedule_form(connections, request.form, error=str(error)), 400
    except DATABASE_ERRORS:
        return schedule_form(connections, request.form, error="The schedule could not be saved. Try again."), 503
    flash("Post scheduled." if created else "This confirmation was already submitted.", "success")
    return redirect(url_for("dashboard"))


@app.route("/schedule/<int:post_id>/edit", methods=["GET", "POST"])
def edit_schedule(post_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    post = get_scheduled_post(user["id"], post_id, visible_only=True) if post_id < 2**63 else None
    if post is None or not schedule_is_editable(post):
        flash("This schedule is unavailable for editing.", "warning")
        return redirect(url_for("dashboard"))
    connections = get_connections_for_user(user["id"])
    if request.method == "GET":
        local_time = local_datetime(post["scheduled_at"], post["schedule_timezone"])
        values = {
            "text": post["post_text"], "connection_id": str(post["connection_id"] or ""),
            "local_time": local_time.strftime("%Y-%m-%dT%H:%M"),
            "timezone": post["schedule_timezone"],
        }
        if local_time.replace(fold=0).utcoffset() != local_time.replace(fold=1).utcoffset():
            values["occurrence"] = "later" if local_time.fold else "earlier"
        return schedule_form(connections, values, editing=True)

    try:
        changed = edit_scheduled_post(user["id"], post_id, schedule_from_form(), int(time()))
    except (ScheduleError, LimitReached) as error:
        return schedule_form(connections, request.form, editing=True, error=str(error)), 400
    except DATABASE_ERRORS:
        return schedule_form(
            connections, request.form, editing=True, error="The schedule could not be updated. Try again."
        ), 503
    if changed:
        flash("Schedule updated.", "success")
    else:
        flash("This schedule or LinkedIn account is no longer available for editing.", "warning")
    return redirect(url_for("dashboard"))


@app.route("/schedule/<int:post_id>/cancel", methods=["POST"])
def cancel_schedule(post_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    try:
        cancelled = post_id < 2**63 and cancel_scheduled_post(user["id"], post_id, int(time()))
    except DATABASE_ERRORS:
        flash("The schedule could not be cancelled. Check its status before trying again.", "error")
    else:
        if cancelled:
            flash("Schedule cancelled.", "success")
        else:
            flash("This schedule is unavailable for cancellation.", "warning")
    return redirect(url_for("dashboard"))


@app.route("/connect/linkedin", methods=["GET", "POST"])
def connect_linkedin():
    if not current_user():
        return redirect(url_for("login"))
    if not enabled("LINKEDIN_CONNECT_ENABLED", default=app.config["APP_ENV"] == "development"):
        return page("LinkedIn connection", "<h1>LinkedIn connection is currently closed</h1>"), 403
    if request.method == "GET":
        return page("Connect LinkedIn", f"""<h1>Connect your LinkedIn profile</h1>
            <p>Social Publisher retrieves your LinkedIn profile ID and name when you connect or reconnect.
               It stores the access token encrypted and sends your approved text and member identifier
               to LinkedIn when your post is due. The app does not refresh your profile in the background.</p>
            <p>Disconnect in the dashboard to remove the stored profile and credential.
               From <a href="/account">account settings</a> you can export or delete your account data.
               Posts already sent to LinkedIn remain subject to LinkedIn's controls.</p>
            <form method="post">{csrf_field()}<button name="consent" value="yes">Agree and continue to LinkedIn</button></form>""")
    if request.form.get("consent") != "yes":
        abort(400)
    if not app.config["LINKEDIN_CLIENT_ID"] or not app.config["LINKEDIN_CLIENT_SECRET"]:
        return "LinkedIn credentials are missing from .env", 500

    state = secrets.token_urlsafe(32)

    session["oauth_state"] = state
    session["oauth_user_id"] = session["user_id"]

    params = {
        "response_type": "code",
        "client_id": app.config["LINKEDIN_CLIENT_ID"],
        "redirect_uri": app.config["LINKEDIN_REDIRECT_URI"],
        "state": state,
        "scope": SCOPES,
    }

    return redirect(AUTH_URL + "?" + urlencode(params))


@app.route("/redirect")
def linkedin_callback():
    if not enabled("LINKEDIN_CONNECT_ENABLED", default=app.config["APP_ENV"] == "development"):
        abort(404)
    error = request.args.get("error")

    if error:
        session.pop("oauth_state", None)
        session.pop("oauth_user_id", None)
        return "LinkedIn authorization was cancelled or failed.", 400

    code = request.args.get("code")
    returned_state = request.args.get("state")

    expected_state = session.get("oauth_state")
    oauth_user_id = session.get("oauth_user_id")

    if (
        not code
        or not expected_state
        or returned_state != expected_state
        or not oauth_user_id
        or session.get("user_id") != oauth_user_id
        or current_user() is None
    ):
        session.pop("oauth_state", None)
        session.pop("oauth_user_id", None)
        return "Invalid OAuth session. Please try again.", 400

    session.pop("oauth_state", None)
    session.pop("oauth_user_id", None)

    if not app.config["LINKEDIN_CLIENT_ID"] or not app.config["LINKEDIN_CLIENT_SECRET"]:
        return "LinkedIn credentials are not configured.", 500

    try:
        token_response = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": app.config["LINKEDIN_CLIENT_ID"],
                "client_secret": app.config["LINKEDIN_CLIENT_SECRET"],
                "redirect_uri": app.config["LINKEDIN_REDIRECT_URI"],
            },
            timeout=30,
            allow_redirects=False,
        )

        if not token_response.ok:
            app.logger.error(
                "LinkedIn token exchange failed: HTTP %s",
                token_response.status_code,
            )
            return "LinkedIn token exchange failed.", 400

        token_data = token_response.json()
        access_token = token_data.get("access_token")
        expires_in = token_data.get("expires_in")

        if not access_token:
            return "LinkedIn did not return an access token.", 400

        profile_response = requests.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30,
            allow_redirects=False,
        )

        if not profile_response.ok:
            app.logger.error(
                "LinkedIn userinfo failed: HTTP %s",
                profile_response.status_code,
            )
            return "Could not retrieve LinkedIn profile.", 400

        profile = profile_response.json()
        linkedin_sub = profile.get("sub")

        if not linkedin_sub:
            return "LinkedIn profile ID was missing.", 400

        save_connection(
            user_id=oauth_user_id,
            linkedin_sub=linkedin_sub,
            name=profile.get("name"),
            email=None,
            access_token=access_token,
            expires_in=expires_in,
            expected_session_version=session.get("session_version", 0),
        )

        return redirect(url_for("dashboard"))

    except LimitReached as error:
        flash(str(error), "warning")
        return redirect(url_for("dashboard"))
    except PermissionError:
        return "Account session expired. Sign in and reconnect LinkedIn.", 403
    except requests.RequestException:
        log_event(app.logger, logging.ERROR, "linkedin_oauth_transport_failed")
        return "Could not contact LinkedIn. Please try again.", 502

    except ValueError:
        log_event(app.logger, logging.ERROR, "linkedin_oauth_invalid_response")
        return "LinkedIn returned an unexpected response.", 502

    except Exception:
        log_event(app.logger, logging.ERROR, "linkedin_oauth_save_failed")
        return "Could not save the LinkedIn connection.", 500


@app.route("/disconnect/<int:connection_id>", methods=["POST"])
def disconnect(connection_id):
    user = current_user()

    if not user:
        return redirect(url_for("login"))

    # Ownership check: only this user can remove their connection.
    delete_connection_for_user(
        connection_id=connection_id,
        user_id=user["id"],
    )

    return redirect(url_for("dashboard"))


register_remote_dashboard(app, current_user, page, csrf_field, execute_immediate_publish)
register_billing(app, csrf, current_user, page, csrf_field)
register_account_controls(app, current_user, page, csrf_field)
register_launch_pages(app, page)


if __name__ == "__main__":
    if app.config["APP_ENV"] != "development":
        raise RuntimeError(
            "The Flask development server can only run with APP_ENV=development."
        )

    try:
        initialize_database()
    except RuntimeError as error:
        raise SystemExit(str(error)) from None

    app.run(
        host="127.0.0.1",
        port=3000,
        debug=False,
    )
