
import argparse
import json
import logging
import os
import tempfile
from datetime import date
from pathlib import Path

from linkedin_client import publish_text_post


BASE_DIR = Path(__file__).parent
CALENDAR_FILE = BASE_DIR / "posts.json"
LOG_FILE = BASE_DIR / "daily_publish.log"


logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)


def save_calendar(data):
    """Save calendar safely using a temporary file."""
    fd, temp_path = tempfile.mkstemp(
        dir=BASE_DIR,
        prefix="posts_",
        suffix=".tmp",
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2, ensure_ascii=False)

        os.replace(temp_path, CALENDAR_FILE)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check today's post without publishing or changing the calendar.",
    )
    args = parser.parse_args()

    if not CALENDAR_FILE.exists():
        print("posts.json was not found.")
        logging.error("Calendar file not found.")
        return

    with CALENDAR_FILE.open("r", encoding="utf-8") as file:
        calendar = json.load(file)

    today = date.today().isoformat()

    due_posts = [
        post for post in calendar.get("posts", [])
        if post.get("date") == today
    ]

    if not due_posts:
        print(f"No post scheduled for {today}.")
        logging.info("No post scheduled for %s.", today)
        return

    if len(due_posts) > 1:
        print("Multiple posts scheduled for today. Please fix posts.json.")
        logging.error("Multiple posts scheduled for %s.", today)
        return

    post = due_posts[0]
    text = post.get("text", "").strip()

    if not text or text == "Your first pre-approved LinkedIn post goes here.":
        print("Today's post is empty or still a placeholder.")
        logging.warning("Empty or placeholder post for %s.", today)
        return

    if post.get("published", False):
        print("Today's post is already marked as published.")
        logging.info("Already published for %s.", today)
        return

    status = post.get("status", "pending")

    if status in ("publishing", "uncertain"):
        print(
            f"Post status is '{status}'. "
            "Check LinkedIn manually before changing it."
        )
        logging.warning("Post not retried; status is %s.", status)
        return

    if args.dry_run:
        print("Dry run: today's scheduled post is ready.")
        print("Date:", today)
        print("Preview:\n")
        print(text)
        print("\nNothing was published or changed.")
        return

    # Record the attempt before sending, to reduce duplicate risk.
    post["status"] = "publishing"
    save_calendar(calendar)

    try:
        result = publish_text_post(text)

        post["published"] = True
        post["status"] = "published"
        post["result"] = result

        save_calendar(calendar)

        logging.info("Published for %s: %s", today, result)
        print(result)

    except Exception as error:
        # The request may have reached LinkedIn before an error occurred.
        # Do not retry automatically; inspect LinkedIn first.
        post["status"] = "uncertain"
        post["error"] = str(error)

        save_calendar(calendar)

        logging.exception("Publishing outcome uncertain for %s.", today)
        print("Publishing encountered an error.")
        print("Check LinkedIn manually before retrying.")
        print("Details are in daily_publish.log.")


if __name__ == "__main__":
    main()
