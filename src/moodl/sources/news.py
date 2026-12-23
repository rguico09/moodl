"""Announcements and notifications."""

from datetime import datetime

from bs4 import BeautifulSoup

from ..client import MoodleClient
from ..errors import AjaxError, HttpStatusError, MoodlError
from ..models import Course, Item, NewsItem, Post
from ..text import clean_text, html_to_text

NOTIFICATION_LIMIT = 50


def fetch_announcements(client: MoodleClient, course: Course, forum: Item) -> list[NewsItem]:
    """Return the discussions in a forum if it is an announcements forum, else nothing."""
    try:
        page = client.get(forum.url or "")
    except HttpStatusError as exc:
        if exc.status in (403, 404):
            return []  # Not open to this user, so there is nothing to show.
        raise
    soup = BeautifulSoup(page.text, "lxml")
    # Lecturers rename these forums, so go by type and not by name.
    if not soup.select_one(".forumtype-news"):
        return []
    found = []
    for row in soup.select("tr[data-region='discussion-list-item']"):
        discussion = int(str(row["data-discussionid"]))
        link = row.select_one("th a[href*='discuss.php']")
        time = row.select_one("time[data-timestamp]")
        author = row.select_one(".author-info div")
        if link is None or time is None:
            raise ValueError("unrecognised discussion list")
        found.append(
            NewsItem(
                id=discussion,
                kind="announcement",
                title=clean_text(link.get_text()),
                course=course.code,
                author=clean_text(author.get_text()) if author else "",
                when=_time(int(str(time["data-timestamp"]))),
                url=str(link["href"]),
            )
        )
    return found


def fetch_notifications(client: MoodleClient) -> list[NewsItem]:
    """Return unread notifications, without marking them as read."""
    data = client.ajax(
        "message_popup_get_popup_notifications",
        {"useridto": 0, "limit": NOTIFICATION_LIMIT},  # 0 means the signed-in user.
    )
    return [
        NewsItem(
            id=item["id"],
            kind="notification",
            title=clean_text(item["subject"]),
            course="",
            author="",
            when=_time(item["timecreated"]),
            url=item.get("contexturl") or "",
        )
        for item in data["notifications"]
        # Forum notifications would repeat the announcements.
        if not item["read"] and item.get("component") != "mod_forum"
    ]


def fetch_posts(client: MoodleClient, discussion_id: int) -> list[Post]:
    try:
        data = client.ajax(
            "mod_forum_get_discussion_posts",
            {"discussionid": discussion_id, "sortby": "created", "sortdirection": "ASC"},
        )
    except AjaxError as exc:
        raise MoodlError(
            f"Couldn't open announcement {discussion_id} ({exc.code}). "
            "Check the ID with: moodl news"
        ) from exc
    return [
        Post(
            title=clean_text(post["subject"]),
            author=clean_text((post.get("author") or {}).get("fullname")),
            when=_time(post["timecreated"]),
            text=html_to_text(post["message"]),
            attachments=[clean_text(a.get("filename")) for a in post.get("attachments") or []],
            url=(post.get("urls") or {}).get("view") or "",
        )
        for post in data["posts"]
        if not post.get("isdeleted")
    ]


def _time(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp).astimezone()
