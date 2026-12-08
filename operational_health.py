"""Health reporting with no application data in responses or heartbeat files."""

import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, gettempdir
import time

from config import bounded_setting


def log_event(logger, level, event, **fields):
    logger.log(level, json.dumps({"event": event, **fields}))


def worker_health_path():
    default = str(Path(gettempdir()) / "linkedin-worker-heartbeat")
    path = os.getenv("WORKER_HEARTBEAT_PATH", default)
    return Path(path)


def worker_health_max_age():
    return bounded_setting("WORKER_HEARTBEAT_MAX_AGE_SECONDS", 420, 60, 3600)


def write_heartbeat(path):
    # Replace a complete heartbeat on the same filesystem.
    with NamedTemporaryFile(dir=path.parent, prefix=".heartbeat-", delete=False) as temporary:
        pending = Path(temporary.name)
        temporary.write(str(int(time.time())).encode("ascii"))
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def worker_is_healthy(path, max_age):
    try:
        with path.open("rb") as heartbeat:
            value = heartbeat.read(32)
        age = int(time.time()) - int(value)
        return 0 <= age <= max_age
    except (OSError, ValueError):
        return False


LOG = logging.getLogger(__name__)


def report_heartbeat(path):
    try:
        write_heartbeat(path)
    except OSError:
        log_event(LOG, logging.ERROR, "worker_heartbeat_write_failed")
