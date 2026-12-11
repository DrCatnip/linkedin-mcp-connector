"""Process one-time scheduled LinkedIn posts outside Flask."""

import argparse
from datetime import UTC
from email.utils import parsedate_to_datetime
import logging
import os
import signal
from threading import Event
import time

from dotenv import load_dotenv

from config import ConfigurationError, load_worker_poll_seconds, log_level, postgres_url
from database import DATABASE_ERRORS, is_database_contention
import mcp_store
import payment_inbox
from payment_provider import configured_provider
from linkedin_client import (
    LinkedInPublishError,
    LinkedInPublishUncertainError,
    publish_text_post_for_member,
)
from saas_db import get_cipher, initialize_database
from operational_health import (
    log_event,
    report_heartbeat,
    worker_health_max_age,
    worker_health_path,
    worker_is_healthy,
)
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
        log_event(LOG, logging.WARNING, "interrupted_dispatches", count=recovered)
    claim = claim_due_post(clock(), CLAIM_SECONDS)
    if claim is None:
        return bool(recovered)

    dispatch = authorize_scheduled_dispatch(claim, clock, DISPATCH_SECONDS)
    if dispatch is None:
        log_event(LOG, logging.INFO, "dispatch_not_authorized", post_id=claim.post_id)
        return True

    outcome = publish_dispatch(dispatch, clock)
    for _ in range(2):
        try:
            saved = finish_dispatch(claim, outcome, clock())
        except DATABASE_ERRORS:
            continue
        if saved:
            log_event(LOG, logging.INFO, "outcome_saved", post_id=claim.post_id, status=outcome.status)
        else:
            log_event(LOG, logging.WARNING, "dispatch_already_closed", post_id=claim.post_id)
        return True

    log_event(LOG, logging.ERROR, "outcome_write_failed", post_id=claim.post_id, status=outcome.status)
    return True


def run_worker(stop: Event, poll_seconds: int, *, once: bool = False, heartbeat=None) -> int:
    next_maintenance = time.monotonic() + 60
    provider = configured_provider()
    while not stop.is_set():
        try:
            did_work = process_one()
            if provider is not None:
                did_work = payment_inbox.process_one(provider) or did_work
            if time.monotonic() >= next_maintenance:
                mcp_store.maintenance()
                next_maintenance = time.monotonic() + 60
        except DATABASE_ERRORS as error:
            if not is_database_contention(error):
                log_event(LOG, logging.ERROR, "database_operation_failed")
                return 1
            log_event(LOG, logging.WARNING, "database_busy")
            if once:
                return 1
            stop.wait(poll_seconds)
        except (RuntimeError, ValueError):
            log_event(LOG, logging.ERROR, "worker_operation_failed")
            return 1
        else:
            if heartbeat is not None:
                report_heartbeat(heartbeat)
            if not did_work:
                if once:
                    break
                stop.wait(poll_seconds)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Drain currently eligible work and exit.")
    mode.add_argument("--healthcheck", action="store_true", help="Check the local worker heartbeat and exit.")
    parser.add_argument("--poll-interval", help="Polling interval in seconds, overriding the environment.")
    args = parser.parse_args(argv)
    if args.healthcheck:
        try:
            return 0 if worker_is_healthy(worker_health_path(), worker_health_max_age()) else 1
        except ConfigurationError:
            return 1
    if os.getenv("APP_ENV", "").strip().casefold() != "production":
        load_dotenv()
    try:
        logging.basicConfig(level=log_level(), format="%(message)s")
        interval = load_worker_poll_seconds(args.poll_interval)
        health_age = worker_health_max_age()
        if health_age <= interval:
            raise ConfigurationError("Worker heartbeat max age must exceed the polling interval.")
        if os.getenv("APP_ENV", "").strip().casefold() == "production":
            postgres_url(required=True)
        get_cipher()
        initialize_database()
    except ConfigurationError as error:
        parser.error(str(error))
    except (*DATABASE_ERRORS, RuntimeError, ValueError):
        log_event(LOG, logging.ERROR, "worker_startup_failed",
                  guidance="Check token key configuration and the migrated database. See MIGRATIONS.md.")
        return 1

    stop = Event()

    def stop_after_current_job(_signal, _frame):
        stop.set()

    signal.signal(signal.SIGINT, stop_after_current_job)
    signal.signal(signal.SIGTERM, stop_after_current_job)
    heartbeat = None if args.once else worker_health_path()
    log_event(LOG, logging.INFO, "worker_started", once=args.once)
    try:
        return run_worker(stop, interval, once=args.once, heartbeat=heartbeat)
    finally:
        if heartbeat is not None:
            try:
                heartbeat.unlink(missing_ok=True)
            except OSError:
                log_event(LOG, logging.ERROR, "worker_heartbeat_cleanup_failed")
        log_event(LOG, logging.INFO, "worker_stopped")


if __name__ == "__main__":
    raise SystemExit(main())
