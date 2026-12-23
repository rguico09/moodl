"""Milestone 0: report which Moodle data sources work, without printing personal data.

Only field names, types, counts and error codes are shown. Delete once sources are built.
"""

import time
from typing import Any

from bs4 import BeautifulSoup

from moodl.auth import open_client
from moodl.client import MoodleClient
from moodl.config import load_config
from moodl.errors import MoodlError


def shape(value: Any, depth: int = 0) -> Any:
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in value.items()} if depth < 4 else "{...}"
    if isinstance(value, list):
        return [f"{len(value)} items", shape(value[0], depth + 1)] if value else []
    return type(value).__name__


def ajax(client: MoodleClient, method: str, args: dict[str, Any]) -> Any:
    try:
        data = client.ajax(method, args)
    except MoodlError as exc:
        print(f"\nFAIL {method}: {exc}")
        return None
    if isinstance(data, str):  # Some functions return JSON inside a string.
        import json

        try:
            data = json.loads(data)
        except ValueError:
            pass
    print(f"\nOK   {method}\n     {shape(data)}")
    return data


def page(client: MoodleClient, label: str, path: str, selectors: list[str]) -> None:
    try:
        soup = BeautifulSoup(client.get(path).text, "lxml")
    except MoodlError as exc:
        print(f"\nFAIL {label}: {exc}")
        return
    print(f"\nOK   {label}\n     { {s: len(soup.select(s)) for s in selectors} }")


def main() -> None:
    with open_client(load_config()) as client:
        courses = ajax(
            client,
            "core_course_get_enrolled_courses_by_timeline_classification",
            {"classification": "all", "limit": 0, "offset": 0, "sort": "fullname"},
        )
        ajax(
            client,
            "core_calendar_get_action_events_by_timesort",
            {"timesortfrom": int(time.time()), "limitnum": 20},
        )
        ajax(client, "message_popup_get_popup_notifications", {"useridto": 0, "limit": 5})
        page(
            client,
            "grade overview",
            "grade/report/overview/index.php",
            ["table#overview-grade", "table#overview-grade tbody tr"],
        )
        listed = courses.get("courses", []) if isinstance(courses, dict) else []
        if not listed:
            print("\nNo courses returned, so course pages were not tested.")
            return
        course = int(listed[0]["id"])
        ajax(client, "core_courseformat_get_state", {"courseid": course})
        page(
            client,
            "course page",
            f"course/view.php?id={course}",
            ["li.section", "li.activity", "li.modtype_resource", "li.modtype_forum"],
        )
        page(
            client,
            "course grades",
            f"grade/report/user/index.php?id={course}",
            ["table.user-grade", "table.user-grade tr", "td.column-grade", "td.column-feedback"],
        )


if __name__ == "__main__":
    try:
        main()
    except MoodlError as exc:
        raise SystemExit(f"Error: {exc}") from None
