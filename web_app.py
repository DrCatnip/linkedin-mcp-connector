
import os
import secrets
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv
from flask import Flask, redirect, request, session

from saas_db import initialize_database, save_connection


load_dotenv()

app = Flask(__name__)

# For local development only.
# Set FLASK_SECRET_KEY in .env before deployment.
app.secret_key = os.getenv(
    "FLASK_SECRET_KEY",
    secrets.token_hex(32),
)

CLIENT_ID = os.getenv("LINKEDIN_CLIENT_ID")
CLIENT_SECRET = os.getenv("LINKEDIN_CLIENT_SECRET")

REDIRECT_URI = os.getenv(
    "LINKEDIN_REDIRECT_URI",
    "http://127.0.0.1:3000/redirect",
)

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"

SCOPES = "openid profile email w_member_social"


@app.route("/")
def home():
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">

        <title>Social Publisher</title>

        <style>
            * {
                box-sizing: border-box;
            }

            body {
                font-family: Arial, sans-serif;
                background: #f3f6fb;
                display: flex;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                margin: 0;
            }

            .card {
                background: white;
                padding: 42px;
                border-radius: 18px;
                text-align: center;
                width: 90%;
                max-width: 480px;
                box-shadow: 0 8px 30px rgba(0, 0, 0, 0.08);
            }

            h1 {
                color: #1d4ed8;
                margin-bottom: 12px;
            }

            p {
                color: #555;
                line-height: 1.6;
            }

            .linkedin-button {
                display: inline-block;
                margin-top: 22px;
                padding: 14px 26px;
                background: #0a66c2;
                color: white;
                text-decoration: none;
                border-radius: 8px;
                font-weight: bold;
            }

            .linkedin-button:hover {
                background: #004182;
            }

            .note {
                font-size: 12px;
                color: #888;
                margin-top: 25px;
            }
        </style>
    </head>

    <body>
        <div class="card">
            <h1>Social Publisher</h1>

            <p>
                Connect your LinkedIn account to get started
                with AI-assisted social publishing.
            </p>

            <a class="linkedin-button" href="/connect/linkedin">
                Connect LinkedIn
            </a>

            <p class="note">
                Local development prototype
            </p>
        </div>
    </body>
    </html>
    """


@app.route("/connect/linkedin")
def connect_linkedin():
    if not CLIENT_ID or not CLIENT_SECRET:
        return "LinkedIn credentials are missing from .env", 500

    state = secrets.token_urlsafe(32)

    session["oauth_state"] = state

    authorization_params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "state": state,
        "scope": SCOPES,
    }

    authorization_url = (
        AUTH_URL + "?" + urlencode(authorization_params)
    )

    return redirect(authorization_url)


@app.route("/redirect")
def linkedin_callback():
    # Handle authorization errors from LinkedIn.
    error = request.args.get("error")

    if error:
        session.pop("oauth_state", None)
        return (
            "LinkedIn authorization was cancelled or failed.",
            400,
        )

    # Retrieve the authorization code and returned state.
    code = request.args.get("code")
    returned_state = request.args.get("state")

    if not code:
        return "Authorization code was not received.", 400

    # Validate OAuth state to protect against CSRF.
    expected_state = session.get("oauth_state")

    if not expected_state or returned_state != expected_state:
        session.pop("oauth_state", None)
        return "Invalid OAuth state. Please try again.", 400

    session.pop("oauth_state", None)

    if not CLIENT_ID or not CLIENT_SECRET:
        return "LinkedIn credentials are not configured.", 500

    try:
        # Exchange authorization code for access token.
        token_response = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "redirect_uri": REDIRECT_URI,
            },
            timeout=30,
        )

        if not token_response.ok:
            app.logger.error(
                "LinkedIn token exchange failed: HTTP %s",
                token_response.status_code,
            )
            return (
                "LinkedIn token exchange failed. "
                "Please try connecting again.",
                400,
            )

        token_data = token_response.json()

        access_token = token_data.get("access_token")
        expires_in = token_data.get("expires_in")

        if not access_token:
            return "LinkedIn did not return an access token.", 400

        # Retrieve the authorized LinkedIn member's profile.
        profile_response = requests.get(
            USERINFO_URL,
            headers={
                "Authorization": f"Bearer {access_token}"
            },
            timeout=30,
        )

        if not profile_response.ok:
            app.logger.error(
                "LinkedIn userinfo failed: HTTP %s",
                profile_response.status_code,
            )
            return (
                "Could not retrieve your LinkedIn profile.",
                400,
            )

        profile = profile_response.json()

        linkedin_sub = profile.get("sub")

        if not linkedin_sub:
            return (
                "LinkedIn profile identifier was missing.",
                400,
            )

        # Save the connection to the local SQLite database.
        save_connection(
            linkedin_sub=linkedin_sub,
            name=profile.get("name"),
            email=profile.get("email"),
            access_token=access_token,
            expires_in=expires_in,
        )

        return """
        <!DOCTYPE html>
        <html>
        <head>
            <title>LinkedIn Connected</title>
        </head>
        <body style="font-family: Arial; text-align: center; padding: 60px;">
            <h2>LinkedIn connected successfully!</h2>
            <p>Your LinkedIn connection was saved locally.</p>
            <p>You can close this browser tab.</p>
            <a href="/">Return to Social Publisher</a>
        </body>
        </html>
        """

    except requests.RequestException:
        app.logger.exception("Could not contact LinkedIn")
        return (
            "Could not contact LinkedIn. Please try again.",
            502,
        )

    except ValueError:
        app.logger.exception("Invalid response from LinkedIn")
        return (
            "LinkedIn returned an unexpected response.",
            502,
        )


if __name__ == "__main__":
    initialize_database()

    app.run(
        host="127.0.0.1",
        port=3000,
        debug=False,
    )
