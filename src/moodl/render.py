"""Terminal and JSON output."""

import json
from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel
from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from .models import Course, Deadline, GradeReport, NewsItem, Post, Section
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
    err.print(Text(f"{prefix} from {format_age(result.age)} ago{hint}", style="dim"))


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
            format_when(item.when),
            Text(item.course),
            Text(item.title),
            Text("-" if item.state == "unlisted" else item.state, style=STYLES[item.state]),
        )
    out.print(table)
    if any(item.state == "unlisted" for item in deadlines):
        note = "-  not on Moodle's to-do list: already submitted, or nothing to submit online"
        out.print(Text(note, style="dim"))


def print_grades(
    out: Console, reports: list[GradeReport], *, show_all: bool, full_feedback: bool
) -> None:
    hidden = 0
    shown = False
    for report in reports:
        grades = [g for g in report.grades if show_all or g.grade is not None]
        hidden += len(report.grades) - len(grades)
        if not report.available:
            note = "no grade report found (--refresh to try again)"
            out.print(Text(f"{report.course}: {note}", style="yellow"))
            shown = True
        if not grades:
            continue
        shown = True
        out.print(Text(f"\n{report.course}", style="bold"))
        for grade in grades:
            line = Text("  ")
            line.append(grade.name, style="bold" if grade.is_total else "")
            line.append("  ")
            line.append(grade.grade or "not graded", style="green" if grade.grade else "dim")
            facts = [f"range {grade.range}"] if grade.range else []
            # Skip the percentage when it only repeats a mark out of 100.
            if grade.percentage and grade.percentage.rstrip(" %") != grade.grade:
                facts.append(grade.percentage)
            if grade.weight:
                facts.append(f"weight {grade.weight}")
            if facts:
                line.append(f"  ({', '.join(facts)})", style="dim")
            if grade.feedback and not full_feedback:
                line.append("  has feedback", style="cyan")
            out.print(line)
            if grade.feedback and full_feedback:
                out.print(Padding(Text(grade.feedback), (0, 0, 1, 6)))
    if not shown:
        out.print("No grades yet.")
    if hidden:
        out.print(Text(f"{hidden} not graded yet (--all to list them)", style="dim"))
    if not full_feedback and any(g.feedback for r in reports for g in r.grades):
        out.print(Text("To read feedback: moodl grades <course>", style="dim"))


def print_news(out: Console, items: list[NewsItem], limit: int) -> None:
    announcements = [item for item in items if item.kind == "announcement"]
    notifications = [item for item in items if item.kind == "notification"]
    if not items:
        out.print("No announcements.")
        return
    if announcements:
        table = Table(box=None, header_style="bold")
        for heading in ("ID", "DATE", "COURSE", "TITLE", "FROM"):
            table.add_column(heading, no_wrap=heading in ("ID", "DATE"))
        for item in announcements[:limit]:
            table.add_row(
                str(item.id),
                _date(item.when),
                Text(item.course),
                Text(item.title),
                Text(item.author),
            )
        out.print(table)
        _print_more(out, len(announcements) - limit)
        out.print(Text("To read one: moodl read <id>", style="dim"))
    if notifications:
        out.print(Text("\nUnread notifications", style="bold"))
        for item in notifications[:limit]:
            out.print(Text(f"  {_date(item.when)}  {item.title}"))
        _print_more(out, len(notifications) - limit)


def print_posts(out: Console, posts: list[Post]) -> None:
    for post in posts:
        out.print(Text(post.title, style="bold"))
        out.print(
            Text(f"{post.author}, {_date(post.when)} {post.when.astimezone():%H:%M}", style="dim")
        )
        out.print()
        out.print(Text(post.text or "(no text)"))
        for name in post.attachments:
            out.print(Text(f"Attached: {name} (open in the browser to download)", style="cyan"))
        out.print(Text(f"\n{post.url}\n", style="dim"))


def _print_more(out: Console, count: int) -> None:
    if count > 0:
        out.print(Text(f"and {count} more (--limit to see more)", style="dim"))


def _date(value: datetime) -> str:
    return value.astimezone().strftime("%d %b %Y")


def format_when(value: datetime) -> str:
    return value.astimezone().strftime("%a %d %b %H:%M")


def format_age(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    return f"{hours} h" if hours < 48 else f"{hours // 24} days"
