
import json
from pathlib import Path

import requests


TOKEN_FILE = Path(__file__).parent / "linkedin_token.json"

# LinkedIn's versioned Posts API.
POSTS_URL = "https://api.linkedin.com/rest/posts"
LINKEDIN_VERSION = "202610"
MAX_POST_LENGTH = 3000


class LinkedInPublishError(RuntimeError):
    def __init__(self, status_code: int, *, retry_after: str | None = None):
        super().__init__(f"LinkedIn publishing failed with HTTP {status_code}.")
        self.status_code = status_code
        self.retry_after = retry_after


class LinkedInPublishUncertainError(RuntimeError):
    def __init__(self, status_code: int = 0):
        message = "LinkedIn's response was inconclusive; the post may have been published."
        if status_code:
            message = (
                "LinkedIn's response was inconclusive "
                f"(HTTP {status_code}); the post may have been published."
            )
        super().__init__(message)
        self.status_code = status_code


def validate_post_text(text: str) -> str:
    post_text = text.strip() if text else ""
    if not post_text:
        raise ValueError("Post text cannot be empty.")
    if len(post_text) > MAX_POST_LENGTH:
        raise ValueError(
            f"Post text cannot exceed {MAX_POST_LENGTH} characters."
        )
    return post_text


def publish_text_post_for_member(text: str, access_token: str, member_id: str) -> str | None:
    """Publish a text post using an explicitly selected LinkedIn member."""
    post_text = validate_post_text(text)
    if not access_token:
        raise ValueError("LinkedIn access token is missing.")
    if not member_id:
        raise ValueError("LinkedIn member ID is missing.")

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Linkedin-Version": LINKEDIN_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }

    post_data = {
        "author": f"urn:li:person:{member_id}",
        "commentary": post_text,
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }

    try:
        response = requests.post(
            POSTS_URL,
            headers=headers,
            json=post_data,
            timeout=30,
            allow_redirects=False,
        )
    except requests.RequestException as error:
        raise LinkedInPublishUncertainError() from error

    if response.status_code == 201:
        return response.headers.get("x-restli-id")
    if response.status_code < 400 or response.status_code == 408 or response.status_code >= 500:
        raise LinkedInPublishUncertainError(response.status_code)
    retry_after = response.headers.get("Retry-After") if response.status_code == 429 else None
    raise LinkedInPublishError(response.status_code, retry_after=retry_after)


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

    post_id = publish_text_post_for_member(
        text,
        access_token,
        member_id,
    )
    return (
        "LinkedIn post published successfully. Post ID: "
        f"{post_id or 'ID unavailable'}"
    )
