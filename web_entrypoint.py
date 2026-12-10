"""Select the web transport using the existing production container."""

import os
import sys

from config import web_server_settings


def main():
    if not os.environ.get("REMOTE_MCP_ORIGIN", "").strip():
        command = ["gunicorn", "-c", "gunicorn.conf.py", "wsgi:create_app()"]
    else:
        settings = web_server_settings()
        host, port = settings["bind"].rsplit(":", 1)
        command = [
            sys.executable, "-m", "uvicorn", "remote_mcp:create_production_app", "--factory",
            "--host", host.strip("[]"), "--port", port, "--proxy-headers",
            "--forwarded-allow-ips", settings["forwarded_allow_ips"],
            "--no-access-log", "--ws", "none",
            "--limit-concurrency", "128", "--timeout-keep-alive", "5",
            "--timeout-graceful-shutdown", str(settings["graceful_timeout"]),
        ]
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
