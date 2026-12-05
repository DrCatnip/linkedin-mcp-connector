
import json
import os
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlencode, urlparse, parse_qs

import requests
from dotenv import load_dotenv


load_dotenv()

CLIENT_ID = os.getenv("LINKEDIN_CLIENT_ID")
CLIENT_SECRET = os.getenv("LINKEDIN_CLIENT_SECRET")
REDIRECT_URI = os.getenv(
    "LINKEDIN_REDIRECT_URI",
    "http://127.0.0.1:3000/redirect",
)

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"

SCOPES = "openid profile email w_member_social"
TOKEN_FILE = "linkedin_token.json"

state_value = secrets.token_urlsafe(32)
received_result = {}


class OAuthCallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path != "/redirect":
            self.send_error(404, "Unknown callback path")
            return

        params = parse_qs(parsed.query)

        received_state = params.get("state", [""])[0]
        code = params.get("code", [""])[0]
        error = params.get("error", [""])[0]

        if received_state != state_value:
            received_result["error"] = "OAuth state did not match."
            self.send_error(400, "Invalid OAuth state")
            return

        if error:
            received_result["error"] = error
            self.send_response(400)
            self.end_headers()
            self.wfile.write(
                b"LinkedIn authorization was cancelled or failed. "
                b"You can close this tab."
            )
            return

        if not code:
            received_result["error"] = "No authorization code received."
            self.send_error(400, "Authorization code missing")
            return

        received_result["code"] = code

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(
            b"<html><body><h2>LinkedIn login received!</h2>"
            b"<p>You can close this browser tab and return to VS Code.</p>"
            b"</body></html>"
        )

    def log_message(self, format, *args):
        # Avoid printing callback query strings or authorization codes.
        return


def main():
    if not CLIENT_ID or not CLIENT_SECRET:
        print("Missing LinkedIn credentials in .env")
        return

    redirect = urlparse(REDIRECT_URI)

    if redirect.hostname != "127.0.0.1" or redirect.port != 3000:
        print("Redirect URI must match your registered local callback.")
        return

    try:
        server = HTTPServer(
            ("127.0.0.1", 3000),
            OAuthCallbackHandler,
        )
    except OSError as exc:
        print("Could not start local callback server:", exc)
        print("Check whether port 3000 is already in use.")
        return

    authorization_params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "state": state_value,
        "scope": SCOPES,
    }

    authorization_link = (
        AUTH_URL + "?" + urlencode(authorization_params)
    )

    print("Opening LinkedIn authorization in your browser...")
    print("Approve the requested permissions if you want to continue.")

    threading.Timer(
        0.5,
        lambda: webbrowser.open(authorization_link),
    ).start()

    try:
        while not received_result:
            server.handle_request()
    finally:
        server.server_close()

    if "error" in received_result:
        print("Login failed:", received_result["error"])
        return

    print("Authorization received. Exchanging code for token...")

    token_response = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": received_result["code"],
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "redirect_uri": REDIRECT_URI,
        },
        timeout=30,
    )

    if not token_response.ok:
        print("LinkedIn token exchange failed.")
        print("HTTP status:", token_response.status_code)
        print("Response:", token_response.text[:1000])
        return

    token_data = token_response.json()

    with open(TOKEN_FILE, "w", encoding="utf-8") as file:
        json.dump(token_data, file, indent=2)

    print("LinkedIn login successful!")
    print("Token saved locally to:", TOKEN_FILE)
    print("The token itself was not printed.")


if __name__ == "__main__":
    main()
