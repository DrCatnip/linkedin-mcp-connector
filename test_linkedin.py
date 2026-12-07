"""Manual live LinkedIn integration smoke test.

Running this module reads ``linkedin_token.json`` and makes an authenticated
request to LinkedIn's userinfo endpoint. Importing it does neither.
"""

TOKEN_FILE = "linkedin_token.json"


def main() -> int:
    import json

    import requests

    print(
        "LIVE LINKEDIN INTEGRATION TEST: this reads the local token file "
        "and contacts LinkedIn."
    )
    try:
        with open(TOKEN_FILE, "r", encoding="utf-8") as file:
            token_data = json.load(file)
    except FileNotFoundError:
        print("No access token found. Please run linkedin_oauth.py again.")
        return 1

    access_token = token_data.get("access_token")
    if not access_token:
        print("No access token found. Please run linkedin_oauth.py again.")
        return 1

    try:
        response = requests.get(
            "https://api.linkedin.com/v2/userinfo",
            headers={
                "Authorization": f"Bearer {access_token}",
            },
            timeout=30,
        )
    except requests.RequestException as error:
        print(
            "LinkedIn live integration request failed:",
            type(error).__name__,
        )
        return 1

    if response.status_code == 200:
        profile = response.json()
        print("LinkedIn API connection successful!")
        print("Authenticated member:", profile.get("name", "Name unavailable"))
        print("Member ID received:", bool(profile.get("sub")))
        return 0

    print("LinkedIn API test failed.")
    print("Status code:", response.status_code)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
