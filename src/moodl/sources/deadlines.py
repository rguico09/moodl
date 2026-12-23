"""Deadlines, combining Moodle's to-do list with its calendar.

The to-do list leaves out work that is submitted or has no online submission. The calendar
has those dates but does not say what is outstanding, so both are needed.
"""

from datetime import datetime, timedelta
from typing import Any

from ..client import MoodleClient
from ..models import Deadline
from ..text import clean_text

OVERDUE_DAYS = 14
PAGE_SIZE = 50
IGNORED_TYPES = {"gradingdue"}


def fetch_deadlines(client: MoodleClient, now: datetime, days: int) -> list[Deadline]:
    end = now + timedelta(days=days)
    found: dict[int, Deadline] = {}
    for event in _calendar_events(client, now, end):
        deadline = _to_deadline(event, now, outstanding=False)
        if deadline and now <= deadline.when <= end:
            found[deadline.id] = deadline
    for event in _outstanding_events(client, now - timedelta(days=OVERDUE_DAYS), end):
        deadline = _to_deadline(event, now, outstanding=True)
        if deadline:
            found[deadline.id] = deadline
    return sorted(found.values(), key=lambda item: (item.when, item.title))


def _outstanding_events(
    client: MoodleClient, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    args = {
        "timesortfrom": int(start.timestamp()),
        "timesortto": int(end.timestamp()),
        "limitnum": PAGE_SIZE,
    }
    while True:
        page = client.ajax("core_calendar_get_action_events_by_timesort", args)["events"]
        events += page
        if len(page) < PAGE_SIZE:
            return events
        args["aftereventid"] = page[-1]["id"]


def _calendar_events(client: MoodleClient, start: datetime, end: datetime) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        data = client.ajax(
            "core_calendar_get_calendar_monthly_view",
            {"year": year, "month": month, "day": 1, "courseid": 1},  # 1 means every course.
        )
        events += [e for week in data["weeks"] for day in week["days"] for e in day["events"]]
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return events


def _to_deadline(event: dict[str, Any], now: datetime, *, outstanding: bool) -> Deadline | None:
    kind = str(event.get("eventtype", ""))
    when = datetime.fromtimestamp(event["timesort"]).astimezone()
    if kind in IGNORED_TYPES:
        return None
    if kind.startswith("open"):
        if when < now:
            return None
        state = "opens"
    elif outstanding:
        state = "overdue" if when < now else "to do"
    else:
        state = "unlisted"
    return Deadline(
        id=event["id"],
        title=clean_text(event.get("activityname") or event["name"]),
        course=clean_text((event.get("course") or {}).get("shortname")),
        when=when,
        state=state,
        url=event.get("url") or event.get("viewurl") or "",
    )
