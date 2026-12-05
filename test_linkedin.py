
import json
import requests

TOKEN_FILE = "linkedin_token.json"

with open(TOKEN_FILE, "r", encoding="utf-8") as file:
    token_data = json.load(file)

access_token = token_data.get("access_token")

if not access_token:
    print("No access token found. Please run linkedin_oauth.py again.")
    raise SystemExit(1)

response = requests.get(
    "https://api.linkedin.com/v2/userinfo",
    headers={
        "Authorization": f"Bearer {access_token}",
    },
    timeout=30,
)

if response.status_code == 200:
    profile = response.json()
    print("LinkedIn API connection successful!")
    print("Authenticated member:", profile.get("name", "Name unavailable"))
    print("Member ID received:", bool(profile.get("sub")))
else:
    print("LinkedIn API test failed.")
    print("Status code:", response.status_code)
    print("Response:", response.text[:500])
