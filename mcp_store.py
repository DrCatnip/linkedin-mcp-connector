"""Server-side state for OAuth and browser approvals."""

import hashlib
import json
import secrets
from time import time
from uuid import uuid4

from database import is_postgres
from saas_db import get_connection

OAUTH_REQUEST_TTL = 600
CODE_TTL = 120
ACCESS_TTL = 1800
APPROVAL_TTL = 600
APPROVAL_RETENTION = 30 * 86400
MAX_APPROVALS_PER_HOUR = 30


def _lock_user(db, user_id):
    # Serialize grants and approval claims for this user, without holding a lock during dispatch.
    if is_postgres(db):
        db.execute("SELECT pg_advisory_xact_lock(CAST(? AS bigint))", (user_id,)).fetchone()
    else:
        db.execute("BEGIN IMMEDIATE")


def _prune_expired(db, timestamp):
    db.execute("""DELETE FROM mcp_oauth_codes WHERE request_id IN (
                   SELECT request_id FROM mcp_oauth_codes WHERE expires_at <= ? ORDER BY expires_at LIMIT 250)
                   AND expires_at <= ?""", (timestamp, timestamp))
    db.execute("""DELETE FROM mcp_access_tokens WHERE token_hash IN (
                   SELECT token_hash FROM mcp_access_tokens WHERE expires_at <= ? ORDER BY expires_at LIMIT 250)""",
               (timestamp,))
    db.execute("""UPDATE mcp_action_approvals SET payload = NULL WHERE approval_id IN (
                   SELECT approval_id FROM mcp_action_approvals
                   WHERE expires_at <= ? AND payload IS NOT NULL ORDER BY expires_at LIMIT 250)
                   AND expires_at <= ? AND payload IS NOT NULL""", (timestamp, timestamp))
    db.execute("""DELETE FROM mcp_action_approvals WHERE approval_id IN (
                   SELECT approval_id FROM mcp_action_approvals WHERE expires_at <= ? ORDER BY expires_at LIMIT 250)""",
               (timestamp - APPROVAL_RETENTION,))


def now():
    return int(time())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def begin_authorization(client_id, redirect_uri, state, challenge, issuer, resource, scope):
    request_id = secrets.token_urlsafe(32)
    timestamp = now()
    with get_connection() as db:
        _prune_expired(db, timestamp)
        db.execute(
            """INSERT INTO mcp_oauth_codes
               (request_id, client_id, redirect_uri, state, challenge, issuer, resource, scope, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (request_id, client_id, redirect_uri, state, challenge, issuer, resource, scope,
             timestamp + OAUTH_REQUEST_TTL),
        )
    return request_id


def pending_authorization(request_id):
    with get_connection() as db:
        return db.execute(
            """SELECT client_id, redirect_uri, state, scope FROM mcp_oauth_codes
               WHERE request_id = ? AND code_hash IS NULL AND expires_at > ?""",
            (request_id, now()),
        ).fetchone()


def approve_authorization(request_id, user_id):
    code = secrets.token_urlsafe(32)
    with get_connection() as db:
        _lock_user(db, user_id)
        timestamp = now()
        row = db.execute(
            """UPDATE mcp_oauth_codes SET code_hash = ?, user_id = ?, expires_at = ?
               WHERE request_id = ? AND code_hash IS NULL AND expires_at > ?
               RETURNING redirect_uri, state, issuer""",
            (digest(code), user_id, timestamp + CODE_TTL, request_id, timestamp),
        ).fetchone()
    return (code, row) if row is not None else None


def load_code(code, client_id, issuer, resource):
    with get_connection() as db:
        return db.execute(
            """SELECT * FROM mcp_oauth_codes
               WHERE code_hash = ? AND client_id = ? AND issuer = ? AND resource = ?
                 AND user_id IS NOT NULL AND expires_at > ?""",
            (digest(code), client_id, issuer, resource, now()),
        ).fetchone()


def exchange_code(code, client_id, issuer, resource):
    token = secrets.token_urlsafe(32)
    candidate = load_code(code, client_id, issuer, resource)
    if candidate is None:
        return None
    with get_connection() as db:
        _lock_user(db, candidate["user_id"])
        timestamp = now()
        row = db.execute(
            """DELETE FROM mcp_oauth_codes WHERE code_hash = ? AND client_id = ?
               AND issuer = ? AND resource = ? AND user_id IS NOT NULL AND expires_at > ?
               RETURNING user_id, scope""",
            (digest(code), client_id, issuer, resource, timestamp),
        ).fetchone()
        if row is None:
            return None
        db.execute("DELETE FROM mcp_access_tokens WHERE user_id = ? AND expires_at <= ?",
                   (row["user_id"], timestamp))
        db.execute(
            """INSERT INTO mcp_access_tokens
               (token_hash, user_id, client_id, issuer, resource, scope, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (digest(token), row["user_id"], client_id, issuer, resource, row["scope"],
             timestamp + ACCESS_TTL),
        )
    return token, row["scope"]


def load_token(token, client_id, issuer, resource):
    with get_connection() as db:
        return db.execute(
            """SELECT user_id, scope, expires_at FROM mcp_access_tokens WHERE token_hash = ?
               AND client_id = ? AND issuer = ? AND resource = ? AND expires_at > ?""",
            (digest(token), client_id, issuer, resource, now()),
        ).fetchone()


def active_grants(user_id, issuer, resource):
    with get_connection() as db:
        return db.execute(
            """SELECT client_id, scope, MAX(expires_at) AS expires_at FROM mcp_access_tokens
               WHERE user_id = ? AND issuer = ? AND resource = ? AND expires_at > ?
               GROUP BY client_id, scope ORDER BY client_id, scope LIMIT 25""",
            (user_id, issuer, resource, now()),
        ).fetchall()


def revoke_grants(user_id, issuer, resource):
    with get_connection() as db:
        _lock_user(db, user_id)
        db.execute("DELETE FROM mcp_oauth_codes WHERE user_id = ? AND issuer = ? AND resource = ?",
                   (user_id, issuer, resource))
        removed = db.execute(
            """DELETE FROM mcp_access_tokens WHERE user_id = ? AND issuer = ? AND resource = ?
               RETURNING token_hash""", (user_id, issuer, resource),
        ).fetchall()
        for token in removed:
            db.execute("UPDATE mcp_action_approvals SET payload = NULL WHERE user_id = ? AND token_hash = ?",
                       (user_id, token["token_hash"]))


def create_approval(user_id, token, submission_id, action, payload):
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    fingerprint = digest(canonical)
    token_hash = digest(token)
    with get_connection() as db:
        _lock_user(db, user_id)
        timestamp = now()
        db.execute("UPDATE mcp_action_approvals SET payload = NULL WHERE user_id = ? AND expires_at <= ? AND payload IS NOT NULL",
                   (user_id, timestamp))
        db.execute(
            """INSERT INTO mcp_action_approvals
               (approval_id, user_id, token_hash, submission_id, action, payload, payload_hash, expires_at)
               SELECT ?, user_id, token_hash, ?, ?, ?, ?, ?
               FROM mcp_access_tokens WHERE token_hash = ? AND user_id = ? AND expires_at > ?
                 AND (SELECT COUNT(*) FROM mcp_action_approvals
                      WHERE user_id = ? AND expires_at > ?) < ?
               ON CONFLICT(user_id, submission_id) DO NOTHING""",
            (str(uuid4()), submission_id, action, canonical, fingerprint, timestamp + APPROVAL_TTL,
             token_hash, user_id, timestamp, user_id, timestamp - 3600 + APPROVAL_TTL,
             MAX_APPROVALS_PER_HOUR),
        )
        row = db.execute(
            """SELECT approval_id, token_hash, action, payload_hash, consumed_at, expires_at
               FROM mcp_action_approvals WHERE user_id = ? AND submission_id = ?""",
            (user_id, submission_id),
        ).fetchone()
    if row is None or (row["token_hash"], row["action"], row["payload_hash"]) != (token_hash, action, fingerprint):
        return None
    return row


def get_approval(user_id, approval_id):
    with get_connection() as db:
        return db.execute(
            """SELECT a.action, a.payload FROM mcp_action_approvals AS a
               JOIN mcp_access_tokens AS t ON t.token_hash = a.token_hash AND t.user_id = a.user_id
               WHERE a.user_id = ? AND a.approval_id = ? AND a.expires_at > ?
                 AND t.expires_at > ? AND a.consumed_at IS NULL AND a.payload IS NOT NULL""",
            (user_id, approval_id, now(), now()),
        ).fetchone()


def consume_approval(user_id, approval_id):
    with get_connection() as db:
        _lock_user(db, user_id)
        timestamp = now()
        entry = db.execute(
            """SELECT action, payload, submission_id FROM mcp_action_approvals
               WHERE user_id = ? AND approval_id = ? AND payload IS NOT NULL""",
            (user_id, approval_id),
        ).fetchone()
        if entry is None:
            return None
        result = db.execute(
            """UPDATE mcp_action_approvals SET consumed_at = ?, payload = NULL
               WHERE user_id = ? AND approval_id = ? AND expires_at > ? AND consumed_at IS NULL
                 AND payload IS NOT NULL
                 AND EXISTS (SELECT 1 FROM mcp_access_tokens AS t
                             WHERE t.token_hash = mcp_action_approvals.token_hash
                               AND t.user_id = ? AND t.expires_at > ?)
               RETURNING approval_id""",
            (timestamp, user_id, approval_id, timestamp, user_id, timestamp),
        ).fetchone()
        return entry if result is not None else None
