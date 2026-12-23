"""Terminal and JSON output."""

import json
from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .models import Course, Deadline, Section
from .service import Result

KINDS = {"resource": "file", "url": "link", "assign": "assignment", "lti": "external"}
STYLES = {"overdue": "bold red", "to do": "yellow", "opens": "cyan", "unlisted": "dim"}


def print_json(items: Sequence[BaseModel]) -> None:
    print(json.dumps([item.model_dump(mode="json") for item in items], indent=2))


def print_age(err: Console, result: Result) -> None:
    if result.age is None:
        return
    prefix = "Can't reach Moodle. Showing data" if result.offline else "Data"
    hint = "" if result.offline else " (--refresh to update)"
    err.print(Text(f"{prefix} from {_age(result.age)} ago{hint}", style="dim"))


def print_courses(out: Console, courses: list[Course]) -> None:
    if not courses:
        out.print("No courses found.")
        return
    table = Table(box=None, header_style="bold")
    table.add_column("CODE", no_wrap=True)
    table.add_column("NAME")
    for course in courses:
        table.add_row(Text(course.code), Text(course.name))
    out.print(table)


def print_contents(out: Console, sections: list[Section]) -> None:
    if not any(section.items for section in sections):
        out.print("Nothing to show in this course.")
        return
    for section in sections:
        if not section.items:
            continue
        out.print(Text("\n" + " / ".join(section.path), style="bold"))
        table = Table(box=None, show_header=False)
        table.add_column(justify="right", style="dim", width=4)
        table.add_column(style="cyan", width=10, no_wrap=True)
        table.add_column()
        for item in section.items:
            name = Text(item.name) if item.available else Text(f"{item.name} (locked)", style="dim")
            table.add_row(str(item.number), Text(KINDS.get(item.kind, item.kind)), name)
        out.print(table)


def print_deadlines(out: Console, deadlines: list[Deadline], days: int) -> None:
    if not deadlines:
        out.print(f"Nothing due in the next {days} days.")
        return
    table = Table(box=None, header_style="bold")
    for heading in ("WHEN", "COURSE", "TASK", "STATUS"):
        table.add_column(heading, no_wrap=heading == "WHEN")
    for item in deadlines:
        table.add_row(
            _when(item.when),
            Text(item.course),
            Text(item.title),
            Text("-" if item.state == "unlisted" else item.state, style=STYLES[item.state]),
        )
    out.print(table)
    if any(item.state == "unlisted" for item in deadlines):
        note = "-  not on Moodle's to-do list: already submitted, or nothing to submit online"
        out.print(Text(note, style="dim"))


def _when(value: datetime) -> str:
    return value.astimezone().strftime("%a %d %b %H:%M")


def _age(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    return f"{hours} h" if hours < 48 else f"{hours // 24} days"
