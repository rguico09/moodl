"""Enrolled courses."""

from ..client import MoodleClient
from ..models import Course
from ..text import clean_text


def fetch_courses(client: MoodleClient) -> list[Course]:
    data = client.ajax(
        "core_course_get_enrolled_courses_by_timeline_classification",
        {"classification": "all", "limit": 0, "offset": 0, "sort": "fullname"},
    )
    return [
        Course(
            id=item["id"],
            code=clean_text(item["shortname"]),
            name=clean_text(item["fullname"]),
            url=item["viewurl"],
        )
        for item in data["courses"]
    ]
