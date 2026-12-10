"""Persistence and state transitions for one-time scheduled posts."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import InvalidToken

from database import is_postgres, lock_dispatch_account
import entitlements
from linkedin_client import validate_post_text
from saas_db import decrypt_access_token, get_connection


UNCERTAIN_MESSAGE = "The post may have been published. Check LinkedIn before submitting again."
RECONNECT_MESSAGE = "Reconnect your LinkedIn account before scheduling a new attempt."


class ScheduleError(ValueError):
    """A scheduling validation error safe to show in the dashboard."""


@dataclass(frozen=True)
class Schedule:
    connection_id: int
    text: str
    timestamp: int
    timezone: str


@dataclass(frozen=True)
class Claim:
    post_id: int
    token: str


@dataclass(frozen=True)
class Dispatch:
    text: str = field(repr=False)
    access_token: str = field(repr=False)
    member_id: str = field(repr=False)
    attempt_count: int


@dataclass(frozen=True)
class Outcome:
    status: str
    message: str | None = None
    linkedin_post_id: str | None = None
    retry_at: int | None = None


def local_datetime(timestamp: int, timezone: str) -> datetime:
    return datetime.fromtimestamp(timestamp, UTC).astimezone(ZoneInfo(timezone))


def parse_schedule(connection, text, local_time, timezone, occurrence="") -> Schedule:
    try:
        connection_id = int(connection)
        if not 0 < connection_id < 2**63:
            raise ValueError
    except (TypeError, ValueError):
        raise ScheduleError("Select one of your connected LinkedIn accounts.") from None
    try:
        text = validate_post_text(text)
    except ValueError as error:
        raise ScheduleError(str(error)) from None
    timezone = timezone.strip()
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ScheduleError("Enter a valid IANA timezone, such as Asia/Kolkata or UTC.") from None
    try:
        wall_time = datetime.strptime(local_time, "%Y-%m-%dT%H:%M")
        candidates = set()
        for fold in (0, 1):
            timestamp = int(wall_time.replace(tzinfo=zone, fold=fold).timestamp())
            checked = datetime.fromtimestamp(timestamp, zone).replace(tzinfo=None)
            if checked == wall_time:
                candidates.add(timestamp)
    except (ValueError, OverflowError, OSError):
        raise ScheduleError("Enter a valid local date and time.") from None
    if not candidates:
        raise ScheduleError("That local time does not exist. Choose a different time.")
    if len(candidates) == 2 and occurrence not in ("earlier", "later"):
        raise ScheduleError("That local time occurs twice. Select the earlier or later occurrence.")
    timestamp = max(candidates) if occurrence == "later" else min(candidates)
    return Schedule(connection_id, text, timestamp, timezone)


def create_scheduled_post(user_id, submission_id, schedule: Schedule, now: int):
    try:
        identifier = UUID(submission_id)
        if identifier.version != 4:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ScheduleError("Open the scheduling form and confirm again.") from None
    submission_id = str(identifier)
    # Keep the original confirmation binding across edits, cancellation, and disconnection.
    fingerprint = hashlib.sha256(json.dumps(
        [schedule.connection_id, schedule.text, schedule.timestamp, schedule.timezone],
        ensure_ascii=False,
    ).encode()).hexdigest()
    with get_connection() as db:
        entitlements.lock_user(db, user_id)
        existing = db.execute(
            "SELECT id, schedule_request_hash FROM linkedin_posts WHERE user_id = ? AND submission_id = ?",
            (user_id, submission_id),
        ).fetchone()
        if existing is not None:
            if existing["schedule_request_hash"] != fingerprint:
                raise ScheduleError("This confirmation belongs to another submission. Confirm again.")
            return existing["id"], False
        if schedule.timestamp <= now:
            raise ScheduleError("Choose a publishing time in the future.")
        if db.execute("SELECT 1 FROM linkedin_connections WHERE id = ? AND user_id = ?",
                      (schedule.connection_id, user_id)).fetchone() is None:
            raise ScheduleError("That LinkedIn account is unavailable.")
        entitlements.check_account(db, user_id, schedule.connection_id, now)
        entitlements.check_limit(db, user_id, now, "pending")
        cursor = db.execute(
            """
            INSERT INTO linkedin_posts (
                user_id, connection_id, post_text, status, submission_id,
                submission_connection_id, scheduled_at, next_attempt_at, updated_at,
                schedule_timezone, schedule_request_hash
            )
            SELECT user_id, id, ?, 'scheduled', ?, id, ?, ?, ?, ?, ?
            FROM linkedin_connections
            WHERE id = ? AND user_id = ? AND ? > ?
            ON CONFLICT(user_id, submission_id) DO NOTHING
            """,
            (schedule.text, submission_id, schedule.timestamp, schedule.timestamp, now,
             schedule.timezone, fingerprint, schedule.connection_id, user_id, schedule.timestamp, now),
        )
        existing = db.execute(
            """
            SELECT id, schedule_request_hash FROM linkedin_posts
            WHERE user_id = ? AND submission_id = ?
            """,
            (user_id, submission_id),
        ).fetchone()
        if existing is None:
            if schedule.timestamp <= now:
                raise ScheduleError("Choose a publishing time in the future.")
            raise ScheduleError("That LinkedIn account is unavailable.")
        if existing["schedule_request_hash"] != fingerprint:
            raise ScheduleError("This confirmation belongs to another submission. Confirm again.")
        return existing["id"], cursor.rowcount == 1


def get_scheduled_post(user_id, post_id, *, visible_only=False):
    with get_connection() as db:
        policy, args = entitlements.history_filter(db, user_id, entitlements.timestamp()) if visible_only else ("", ())
        return db.execute(
            f"""
            SELECT id, connection_id, post_text, status, error_message, scheduled_at,
                   schedule_timezone, next_attempt_at, attempt_count, published_at, linkedin_post_id
            FROM linkedin_posts
            WHERE id = ? AND user_id = ? AND scheduled_at IS NOT NULL {policy}
            """,
            (post_id, user_id, *args),
        ).fetchone()


def get_upcoming_posts(user_id, limit=-1):
    with get_connection() as db:
        return db.execute(
            """
            SELECT post.id, post.connection_id, post.post_text, post.status,
                   post.attempt_count, post.scheduled_at, post.next_attempt_at,
                   post.schedule_timezone, account.name AS account_name
            FROM linkedin_posts AS post
            LEFT JOIN linkedin_connections AS account
              ON account.id = post.connection_id AND account.user_id = post.user_id
            WHERE post.user_id = ? AND post.scheduled_at IS NOT NULL
              AND post.status IN ('scheduled', 'claimed', 'publishing')
            ORDER BY post.next_attempt_at, post.scheduled_at, post.id
            LIMIT ?
            """,
            (user_id, None if limit == -1 and is_postgres(db) else limit),
        ).fetchall()


def schedule_snapshot(post):
    return [post["connection_id"], post["post_text"], post["scheduled_at"], post["schedule_timezone"]]


def edit_scheduled_post(user_id, post_id, schedule: Schedule, now: int, *, expected=None) -> bool:
    if schedule.timestamp <= now:
        raise ScheduleError("Choose a publishing time in the future.")
    with get_connection() as db:
        entitlements.lock_user(db, user_id)
        key_lock = " FOR KEY SHARE" if is_postgres(db) else ""
        if db.execute(
            "SELECT id FROM linkedin_connections WHERE id = ? AND user_id = ?" + key_lock,
            (schedule.connection_id, user_id),
        ).fetchone() is None:
            return False
        entitlements.check_account(db, user_id, schedule.connection_id, now)
        condition = "" if expected is None else "AND connection_id = ? AND post_text = ? AND scheduled_at = ? AND schedule_timezone = ?"
        cursor = db.execute(
            f"""
            UPDATE linkedin_posts
            SET connection_id = ?, post_text = ?, scheduled_at = ?, next_attempt_at = ?,
                schedule_timezone = ?, status = 'scheduled', updated_at = ?,
                claim_id = NULL, claim_expires_at = NULL
            WHERE id = ? AND user_id = ? AND scheduled_at IS NOT NULL
              AND status IN ('scheduled', 'claimed') AND attempt_count = 0
              AND EXISTS (SELECT 1 FROM linkedin_connections WHERE id = ? AND user_id = ?)
              {condition}
            """,
            (schedule.connection_id, schedule.text, schedule.timestamp, schedule.timestamp,
             schedule.timezone, now, post_id, user_id, schedule.connection_id, user_id, *(expected or ())),
        )
        return cursor.rowcount == 1


def cancel_scheduled_post(user_id, post_id, now: int, *, expected=None) -> bool:
    with get_connection() as db:
        entitlements.lock_user(db, user_id)
        condition = "" if expected is None else "AND connection_id = ? AND post_text = ? AND scheduled_at = ? AND schedule_timezone = ?"
        cursor = db.execute(
            f"""
            UPDATE linkedin_posts
            SET status = 'cancelled', next_attempt_at = NULL, updated_at = ?,
                claim_id = NULL, claim_expires_at = NULL
            WHERE id = ? AND user_id = ? AND scheduled_at IS NOT NULL
              AND status IN ('scheduled', 'claimed') AND attempt_count = 0
              {condition}
            """,
            (now, post_id, user_id, *(expected or ())),
        )
        return cursor.rowcount == 1


def claim_due_post(now: int, lease_seconds: int):
    token = str(uuid4())
    with get_connection() as db:
        locking = "FOR UPDATE SKIP LOCKED" if is_postgres(db) else ""
        row = db.execute(
            f"""
            UPDATE linkedin_posts
            SET status = 'claimed', claim_id = ?, claim_expires_at = ?, updated_at = ?
            WHERE id = (
                SELECT id FROM linkedin_posts WHERE scheduled_at IS NOT NULL
                  AND ((status = 'scheduled' AND next_attempt_at <= ?)
                    OR (status = 'claimed' AND claim_expires_at <= ?))
                ORDER BY next_attempt_at, id LIMIT 1 {locking}
            )
            RETURNING id
            """,
            (token, now + lease_seconds, now, now, now),
        ).fetchone()
        return Claim(row["id"], token) if row else None


def authorize_scheduled_dispatch(claim: Claim, clock, dispatch_seconds: int):
    """Check current credentials and commit dispatch authorization before sending."""
    with get_connection() as db:
        postgres = is_postgres(db)
        owner = db.execute("SELECT user_id FROM linkedin_posts WHERE id = ?", (claim.post_id,)).fetchone()
        if owner is None:
            return None
        user_id = owner["user_id"]
        entitlements.lock_user(db, user_id)
        if postgres:
            lock_dispatch_account(db, claim.post_id)
        now = clock()
        expiry = "EXTRACT(EPOCH FROM account.connected_at)" if postgres else "unixepoch(account.connected_at)"
        locking = "FOR UPDATE OF post" if postgres else ""
        row = db.execute(
            f"""
            SELECT post.post_text, post.attempt_count, post.scheduled_at, account.id AS account_id,
                   account.linkedin_sub, account.encrypted_access_token,
                   {expiry} + account.expires_in AS expires_at
            FROM linkedin_posts AS post
            LEFT JOIN linkedin_connections AS account
              ON account.id = post.connection_id AND account.user_id = post.user_id
            WHERE post.id = ? AND post.scheduled_at IS NOT NULL AND post.status = 'claimed'
              AND post.claim_id = ? AND post.claim_expires_at > ?
            {locking}
            """,
            (claim.post_id, claim.token, now),
        ).fetchone()
        if row is None:
            return None

        if row["account_id"] is None:
            message = f"The LinkedIn account was disconnected. {RECONNECT_MESSAGE}"
        elif row["expires_at"] is not None and row["expires_at"] <= now:
            message = f"The LinkedIn token expired. {RECONNECT_MESSAGE}"
        else:
            try:
                token = decrypt_access_token(row["encrypted_access_token"])
            except (InvalidToken, AttributeError):
                message = f"The LinkedIn connection could not be unlocked. {RECONNECT_MESSAGE}"
            else:
                try:
                    _, plan, _ = entitlements.effective(db, user_id, now)
                    entitlements.check_account(db, user_id, row["account_id"], now)
                    earlier = entitlements.count(
                        db, f"""SELECT COUNT(*) AS count FROM linkedin_posts
                            WHERE user_id = ? AND {entitlements.PENDING}
                              AND (scheduled_at < ? OR (scheduled_at = ? AND id < ?))""",
                        (user_id, row["scheduled_at"], row["scheduled_at"], claim.post_id),
                    )
                    if earlier >= plan.pending:
                        raise entitlements.LimitReached("pending", entitlements.allowance(db, user_id, now))
                    entitlements.reserve(db, user_id, claim.post_id, now)
                except entitlements.LimitReached as error:
                    message = str(error) + " Review this post and schedule it again when allowance is available."
                else:
                    db.execute(
                        """UPDATE linkedin_posts
                           SET status = 'publishing', attempt_count = attempt_count + 1,
                               claim_expires_at = ?, updated_at = ?, error_message = NULL
                           WHERE id = ?""",
                        (now + dispatch_seconds, now, claim.post_id),
                    )
                    return Dispatch(row["post_text"], token, row["linkedin_sub"], row["attempt_count"] + 1)

        db.execute(
            """
            UPDATE linkedin_posts
            SET status = 'failed', error_message = ?, next_attempt_at = NULL,
                updated_at = ?, claim_id = NULL, claim_expires_at = NULL
            WHERE id = ?
            """,
            (message, now, claim.post_id),
        )
        return None


def finish_dispatch(claim: Claim, outcome: Outcome, now: int) -> bool:
    with get_connection() as db:
        timestamp = "to_timestamp(CAST(? AS double precision))" if is_postgres(db) else "datetime(?, 'unixepoch')"
        cursor = db.execute(
            f"""
            UPDATE linkedin_posts
            SET status = ?, error_message = ?, linkedin_post_id = ?, next_attempt_at = ?,
                published_at = CASE WHEN ? = 'published' THEN {timestamp} END,
                updated_at = ?, claim_id = NULL, claim_expires_at = NULL
            WHERE id = ? AND scheduled_at IS NOT NULL AND status = 'publishing' AND claim_id = ?
            """,
            (outcome.status, outcome.message, outcome.linkedin_post_id, outcome.retry_at,
             outcome.status, now, now, claim.post_id, claim.token),
        )
        if cursor.rowcount == 1 and outcome.status in ("failed", "scheduled"):
            entitlements.release(db, claim.post_id)
        return cursor.rowcount == 1


def recover_interrupted_dispatches(now: int) -> int:
    with get_connection() as db:
        locking = "FOR UPDATE SKIP LOCKED" if is_postgres(db) else ""
        cursor = db.execute(
            f"""
            UPDATE linkedin_posts
            SET status = 'uncertain', error_message = ?, next_attempt_at = NULL,
                claim_id = NULL, claim_expires_at = NULL, updated_at = ?
            WHERE id IN (
                SELECT id FROM linkedin_posts WHERE scheduled_at IS NOT NULL
                  AND status = 'publishing' AND claim_expires_at <= ?
                ORDER BY claim_expires_at LIMIT 100 {locking}
            )
              AND status = 'publishing' AND claim_expires_at <= ?
            """,
            (f"The worker did not record a publishing result. {UNCERTAIN_MESSAGE}", now, now, now),
        )
        return cursor.rowcount
