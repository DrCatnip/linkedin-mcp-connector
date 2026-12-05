
import json
from pathlib import Path

import requests


TOKEN_FILE = Path(__file__).parent / "linkedin_token.json"

# LinkedIn's versioned Posts API.
POSTS_URL = "https://api.linkedin.com/rest/posts"
LINKEDIN_VERSION = "202610"


def publish_text_post(text: str) -> str:
    """Publish a text post to the authenticated member's LinkedIn profile."""

    if not text or not text.strip():
        raise ValueError("Post text cannot be empty.")

    if not TOKEN_FILE.exists():
        raise FileNotFoundError(
            "LinkedIn token not found. Run linkedin_oauth.py first."
        )

    with TOKEN_FILE.open("r", encoding="utf-8") as file:
        token_data = json.load(file)

    access_token = token_data.get("access_token")

    if not access_token:
        raise ValueError("Access token is missing. Please log in again.")

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Linkedin-Version": LINKEDIN_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }

    # Get the authenticated member's LinkedIn ID.
    profile_response = requests.get(
        "https://api.linkedin.com/v2/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30,
    )

    if not profile_response.ok:
        raise RuntimeError(
            "Could not identify the authenticated LinkedIn member. "
            f"HTTP {profile_response.status_code}"
        )

    member_id = profile_response.json().get("sub")

    if not member_id:
        raise RuntimeError("LinkedIn did not return a member ID.")

    post_data = {
        "author": f"urn:li:person:{member_id}",
        "commentary": text.strip(),
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }

    response = requests.post(
        POSTS_URL,
        headers=headers,
        json=post_data,
        timeout=30,
    )

    if response.status_code == 201:
        post_id = response.headers.get("x-restli-id", "ID unavailable")
        return f"LinkedIn post published successfully. Post ID: {post_id}"

    raise RuntimeError(
        f"LinkedIn publishing failed. HTTP {response.status_code}: "
        f"{response.text[:1000]}"
    )
