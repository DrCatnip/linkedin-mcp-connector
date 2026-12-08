"""Process one-time scheduled LinkedIn posts outside Flask."""

import argparse
from datetime import UTC
from email.utils import parsedate_to_datetime
import json
import logging
import signal
import sqlite3
from threading import Event
import time

from dotenv import load_dotenv

from config import ConfigurationError, load_worker_poll_seconds
from linkedin_client import (
    LinkedInPublishError,
    LinkedInPublishUncertainError,
    publish_text_post_for_member,
)
from saas_db import get_cipher, initialize_database
from scheduling import (
    Outcome,
    RECONNECT_MESSAGE,
    UNCERTAIN_MESSAGE,
    authorize_scheduled_dispatch,
    claim_due_post,
    finish_dispatch,
    recover_interrupted_dispatches,
)


LOG = logging.getLogger(__name__)
CLAIM_SECONDS = 60
DISPATCH_SECONDS = 180
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 900
MAX_RETRY_DELAY = 86_400


def utc_now() -> int:
    return int(time.time())


def log_event(level, event, **fields):
    LOG.log(level, json.dumps({"event": event, **fields}))


def retry_delay(header: str | None, now: int) -> int:
    if not header:
        return 0
    try:
        if header.isascii() and header.isdecimal():
            return int(header) if len(header) <= 10 else MAX_RETRY_DELAY + 1
        retry_time = parsedate_to_datetime(header)
        if retry_time.tzinfo is None:
            retry_time = retry_time.replace(tzinfo=UTC)
        return max(0, int(retry_time.timestamp()) - now)
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def publish_dispatch(dispatch, clock) -> Outcome:
    try:
        post_id = publish_text_post_for_member(
            dispatch.text, dispatch.access_token, dispatch.member_id
        )
    except LinkedInPublishUncertainError:
        return Outcome("uncertain", UNCERTAIN_MESSAGE)
    except LinkedInPublishError as error:
        if error.status_code in (401, 403):
            return Outcome("failed", f"LinkedIn rejected the connection or its permissions. {RECONNECT_MESSAGE}")
        if error.status_code == 429:
            now = clock()
            delay = max(BACKOFF_SECONDS * 2 ** (dispatch.attempt_count - 1),
                        retry_delay(error.retry_after, now))
            if dispatch.attempt_count < MAX_ATTEMPTS and delay <= MAX_RETRY_DELAY:
                return Outcome("scheduled", "LinkedIn rate limited this attempt.", retry_at=now + delay)
            return Outcome("failed", "LinkedIn rate limited this post. No further retries are scheduled.")
        return Outcome("failed", f"LinkedIn rejected the post (HTTP {error.status_code}).")
    except Exception:
        return Outcome("uncertain", UNCERTAIN_MESSAGE)
    return Outcome("published", linkedin_post_id=post_id)


def process_one(clock=utc_now) -> bool:
    """Process one due job and report whether there may be more work."""
    recovered = recover_interrupted_dispatches(clock())
    if recovered:
        log_event(logging.WARNING, "interrupted_dispatches", count=recovered)
    claim = claim_due_post(clock(), CLAIM_SECONDS)
    if claim is None:
        return bool(recovered)

    dispatch = authorize_scheduled_dispatch(claim, clock, DISPATCH_SECONDS)
    if dispatch is None:
        log_event(logging.INFO, "dispatch_not_authorized", post_id=claim.post_id)
        return True

    outcome = publish_dispatch(dispatch, clock)
    for _ in range(2):
        try:
            saved = finish_dispatch(claim, outcome, clock())
        except sqlite3.Error:
            continue
        if saved:
            log_event(logging.INFO, "outcome_saved", post_id=claim.post_id, status=outcome.status)
        else:
            log_event(logging.WARNING, "dispatch_already_closed", post_id=claim.post_id)
        return True

    log_event(logging.ERROR, "outcome_write_failed", post_id=claim.post_id, status=outcome.status)
    return True


def run_worker(stop: Event, poll_seconds: int, *, once: bool = False) -> int:
    while not stop.is_set():
        try:
            did_work = process_one()
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", 0) & 255
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                log_event(logging.ERROR, "database_operation_failed")
                return 1
            log_event(logging.WARNING, "database_busy")
            if once:
                return 1
            stop.wait(poll_seconds)
        except (sqlite3.Error, RuntimeError, ValueError):
            log_event(logging.ERROR, "worker_operation_failed")
            return 1
        else:
            if not did_work:
                if once:
                    break
                stop.wait(poll_seconds)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Drain currently eligible work and exit.")
    parser.add_argument("--poll-interval", help="Polling interval in seconds, overriding the environment.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    load_dotenv()
    try:
        interval = load_worker_poll_seconds(args.poll_interval)
        get_cipher()
        initialize_database()
    except ConfigurationError as error:
        parser.error(str(error))
    except (RuntimeError, ValueError):
        log_event(logging.ERROR, "worker_startup_failed",
                  guidance="Check token key configuration and the migrated database. See MIGRATIONS.md.")
        return 1

    stop = Event()

    def stop_after_current_job(_signal, _frame):
        stop.set()

    signal.signal(signal.SIGINT, stop_after_current_job)
    signal.signal(signal.SIGTERM, stop_after_current_job)
    return run_worker(stop, interval, once=args.once)


if __name__ == "__main__":
    raise SystemExit(main())
