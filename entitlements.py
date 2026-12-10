"""Shared plan policy and per-user serialization for durable usage."""

import json
import os
import re
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from time import time
from types import MappingProxyType

from database import is_postgres


@dataclass(frozen=True)
class Plan:
    name: str
    price_minor: int
    currency: str
    posts: int
    pending: int
    accounts: int = 1
    history_days: int | None = None
    mcp_access: bool = True


DEFAULT_PLANS = {
    "free": Plan("Free", 0, "INR", 5, 3, history_days=7),
    "pro": Plan("Pro", 29900, "INR", 100, 50),
    "business": Plan("Business", 79900, "INR", 500, 200),
}
PENDING = "status IN ('scheduled', 'claimed', 'publishing') AND scheduled_at IS NOT NULL"


@lru_cache(maxsize=8)
def _parse_plans(raw):
    try:
        overrides = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("Invalid BILLING_PLANS_JSON.") from None
    if not isinstance(overrides, dict) or not overrides.keys() <= DEFAULT_PLANS.keys():
        raise ValueError("Invalid BILLING_PLANS_JSON.")
    result = {}
    for key, default in DEFAULT_PLANS.items():
        result[key] = plan_with_changes(key, default, overrides.get(key, {}))
    return MappingProxyType(result)


def plan_with_changes(key, default, changes):
    if not isinstance(changes, dict) or not changes.keys() <= (asdict(default).keys() - {"name"}):
        raise ValueError("Invalid plan settings.")
    plan = replace(default, **changes)
    integers = (plan.price_minor, plan.posts, plan.pending, plan.accounts)
    if (any(type(value) is not int or not 0 <= value <= 10**8 for value in integers)
        or not 1 <= plan.accounts <= 20 or not isinstance(plan.currency, str)
        or not re.fullmatch(r"[A-Z]{3}", plan.currency)
        or (plan.history_days is not None and
            (type(plan.history_days) is not int or not 1 <= plan.history_days <= 3650))
        or type(plan.mcp_access) is not bool or (plan.price_minor == 0) != (key == "free")):
        raise ValueError("Invalid plan settings.")
    return plan


def freeze_plan(plan):
    terms = asdict(plan)
    del terms["name"]
    return json.dumps(terms, sort_keys=True)


def plans():
    return _parse_plans(os.getenv("BILLING_PLANS_JSON") or "{}")


def timestamp():
    return int(time())


def period(now):
    day = datetime.fromtimestamp(now, UTC)
    start = datetime(day.year, day.month, 1, tzinfo=UTC)
    end = (start + timedelta(days=32)).replace(day=1)
    return int(start.timestamp()), int(end.timestamp())


def lock_user(db, user_id):
    # A namespace distinct from the remote OAuth lock. SQLite serializes writers.
    if is_postgres(db):
        db.execute("SELECT pg_advisory_xact_lock(-CAST(? AS bigint))", (user_id,)).fetchone()
    else:
        db.execute("BEGIN IMMEDIATE")


def subscription(db, user_id):
    return db.execute(
        """SELECT * FROM billing_subscriptions WHERE user_id = ?
           ORDER BY CASE WHEN open_slot IS NOT NULL THEN 0 ELSE 1 END, created_at DESC, id DESC LIMIT 1""",
        (user_id,),
    ).fetchone()


def effective(db, user_id, now):
    row = subscription(db, user_id)
    sandbox = os.getenv("APP_ENV", "development").strip().lower() == "development"
    key = row["plan"] if sandbox and row and row["paid_until"] > now else "free"
    plan = plans()["free"] if key == "free" else plan_with_changes(key, DEFAULT_PLANS[key], json.loads(row["plan_terms"]))
    return key, plan, row


def count(db, statement, args):
    return db.execute(statement, args).fetchone()["count"]


def allowance(db, user_id, now):
    key, plan, row = effective(db, user_id, now)
    start, reset = period(now)
    used = count(db, "SELECT COUNT(*) AS count FROM publishing_usage WHERE user_id = ? AND period_start = ?",
                 (user_id, start))
    pending = count(db, f"SELECT COUNT(*) AS count FROM linkedin_posts WHERE user_id = ? AND {PENDING}", (user_id,))
    accounts = count(db, "SELECT COUNT(*) AS count FROM linkedin_connections WHERE user_id = ?", (user_id,))
    return {
        "plan": key, "status": ("expired" if row and key == "free" and row["state"] in ("active", "past_due")
                                else row["state"] if row else "free"),
        "posts_used": used, "posts_limit": plan.posts, "posts_remaining": max(0, plan.posts - used),
        "pending": pending, "pending_limit": plan.pending, "accounts": accounts, "accounts_limit": plan.accounts,
        "reset_at": datetime.fromtimestamp(reset, UTC).isoformat(), "upgrade_url": "/pricing",
    }


class LimitReached(ValueError):
    def __init__(self, kind, usage):
        self.kind = kind
        self.usage = usage
        super().__init__(f"Your {usage['plan'].title()} plan has reached its {kind} limit. See Billing for usage and reset details.")


def check_limit(db, user_id, now, kind):
    usage = allowance(db, user_id, now)
    used = usage["posts_used"] if kind == "posts" else usage[kind]
    if used >= usage[f"{kind}_limit"]:
        raise LimitReached(kind, usage)


def reserve(db, user_id, post_id, now):
    # Call with the same transaction and user lock as the dispatch state transition.
    if db.execute("SELECT 1 FROM publishing_usage WHERE post_id = ?", (post_id,)).fetchone():
        return
    check_limit(db, user_id, now, "posts")
    db.execute("INSERT INTO publishing_usage (post_id, user_id, period_start) VALUES (?, ?, ?)",
               (post_id, user_id, period(now)[0]))


def check_account(db, user_id, connection_id, now):
    _, plan, _ = effective(db, user_id, now)
    accounts = db.execute("SELECT id FROM linkedin_connections WHERE user_id = ? ORDER BY id LIMIT ?",
                          (user_id, plan.accounts)).fetchall()
    if not any(row["id"] == connection_id for row in accounts):
        raise LimitReached("accounts", allowance(db, user_id, now))


def release(db, post_id):
    db.execute("DELETE FROM publishing_usage WHERE post_id = ?", (post_id,))


def history_filter(db, user_id, now):
    _, plan, _ = effective(db, user_id, now)
    if plan.history_days is None:
        return "", ()
    created = "EXTRACT(EPOCH FROM COALESCE(published_at, created_at))" if is_postgres(db) else "unixepoch(COALESCE(published_at, created_at))"
    cutoff = now - plan.history_days * 86400
    return f" AND (({PENDING}) OR updated_at >= ? OR {created} >= ?)", (cutoff, cutoff)
