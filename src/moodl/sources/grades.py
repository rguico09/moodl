"""Grades, read from each course's user report because Moodle's API for them is switched off."""

from bs4 import BeautifulSoup, Tag

from ..client import MoodleClient
from ..errors import HttpStatusError
from ..models import Course, Grade, GradeReport
from ..text import clean_text, html_to_text

ATTEMPTS = 2  # Moodle occasionally sends the page without its table.
CONTROLS = "a, button, .action-menu, .dropdown, .moodle-actionmenu"


def fetch_grades(client: MoodleClient, course: Course) -> GradeReport:
    missing = GradeReport(course=course.code, available=False, grades=[])
    table = None
    for _ in range(ATTEMPTS):
        try:
            page = client.get(f"grade/report/user/index.php?id={course.id}")
        except HttpStatusError as exc:
            if exc.status in (403, 404):
                return missing
            raise
        table = BeautifulSoup(page.text, "lxml").select_one("table.user-grade")
        if table is not None:
            break
    if table is None:
        return missing
    grades = [grade for row in table.select("tbody tr") if (grade := _read_row(row))]
    return GradeReport(course=course.code, available=True, grades=grades)


def _read_row(row: Tag) -> Grade | None:
    cell = row.select_one("td.column-grade")
    heading = row.select_one("th.column-itemname")
    if cell is None or heading is None:
        return None  # A category heading or spacer.
    title = heading.select_one(".gradeitemheader") or heading.select_one(".rowtitle") or heading
    link = heading.select_one("a.gradeitemheader[href]")
    feedback = row.select_one("td.column-feedback")
    return Grade(
        name=clean_text(title.get_text(" ")) or "Untitled",
        grade=_value(row, "grade"),
        range=_value(row, "range") or "",
        percentage=_value(row, "percentage"),
        weight=_value(row, "weight"),
        feedback=html_to_text(feedback.decode_contents()) if feedback else "",
        is_total="baggt" in (heading.get("class") or []) or "baggb" in (heading.get("class") or []),
        url=str(link["href"]) if link else None,
    )


def _value(row: Tag, column: str) -> str | None:
    cell = row.select_one(f"td.column-{column}")
    if cell is None:
        return None
    for control in cell.select(CONTROLS):
        control.extract()  # Menus sit in the same cell as the grade.
    text = clean_text(cell.get_text(" "))
    return None if text in ("", "-") else text
