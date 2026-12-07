import os
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_DIRECTORY = Path(__file__).resolve().parent


class LinkedInSmokeImportSafetyTests(unittest.TestCase):
    def test_import_does_not_read_files_or_use_the_network(self):
        script = r"""
import builtins
import importlib
import io
import pathlib
import requests
import socket

def fail_if_used(*args, **kwargs):
    raise AssertionError("Import attempted file or network access")

builtins.open = fail_if_used
io.open = fail_if_used
pathlib.Path.open = fail_if_used
requests.get = fail_if_used
requests.post = fail_if_used
requests.sessions.Session.request = fail_if_used
socket.socket.connect = fail_if_used

importlib.import_module("test_linkedin")
"""
        environment = os.environ.copy()
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_DIRECTORY,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
