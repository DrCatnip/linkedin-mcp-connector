"""Probe the container's local web readiness endpoint."""

import os
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit

from config import bounded_setting


def main():
    hostname = urlsplit(os.getenv("LINKEDIN_REDIRECT_URI", "")).hostname or "localhost"
    port = bounded_setting("WEB_PORT", 8000, 1, 65535)
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", "/health/ready", headers={"Host": hostname})
        return 0 if connection.getresponse().status == 200 else 1
    except (OSError, HTTPException):
        return 1
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
