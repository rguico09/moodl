"""Command-line interface."""

import os
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.status import Status
from rich.text import Text

from . import __version__, auth, render
from .browser import open_page
from .cache import Cache
from .completion import complete_announcement, complete_course, complete_item
from .config import load_config
from .errors import MoodlError
from .service import Service
from .sync import Change, course_folder

app = typer.Typer(
    help="Read-only terminal client for University of Bath Moodle.",
    pretty_exceptions_show_locals=False,  # Locals can contain the session cookie.
)
out = Console()
err = Console(stderr=True)

JsonOption = Annotated[bool, typer.Option("--json", help="Print JSON for use in scripts.")]
CourseArgument = Annotated[
    str, typer.Argument(help="Course code or part of its name.", autocompletion=complete_course)
]
OptionalCourse = Annotated[
    str | None,
    typer.Argument(
        help="Course code or part of its name. Default: all.", autocompletion=complete_course
    ),
]
ITEM_HELP = "Number from 'moodl show', or part of its name."
RefreshOption = Annotated[bool, typer.Option("--refresh", help="Ignore saved data.")]


def _service() -> Service:
    return Service(load_config(), Cache(), auth.open_client)


@contextmanager
def _friendly_errors() -> Iterator[None]:
    try:
        yield
    except MoodlError as exc:
        err.print(Text.assemble(("Error: ", "red"), str(exc)))
        raise typer.Exit(1) from None
    except (typer.Exit, typer.Abort, BrokenPipeError):
        raise
    except Exception as exc:
        if os.environ.get("MOODL_DEBUG"):
            raise
        # The message is left out because it could contain private data.
        err.print(Text.assemble(("Error: ", "red"), f"moodl hit a bug ({type(exc).__name__})."))
        err.print("To see where, run the command again with MOODL_DEBUG=1 in front of it.")
        raise typer.Exit(1) from None


def _waiting() -> Status:
    """Show that moodl is working. Appears only in a terminal, never in piped output."""
    return err.status("Asking Moodle...")


def _show_version(wanted: bool) -> None:
    if wanted:
        out.print(f"moodl {__version__}", highlight=False)
        raise typer.Exit


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option("--version", help="Show the version.", callback=_show_version, is_eager=True),
    ] = False,
) -> None:
    """Read-only terminal client for University of Bath Moodle.

    Run without a command to browse in full screen.
    """
    if ctx.invoked_subcommand is not None:
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        out.print(ctx.get_help())
        return
    with _friendly_errors():
        from .tui import MoodlApp  # Slow to load, and other commands don't need it.

        MoodlApp(_service(), load_config()).run()


@app.command()
def login() -> None:
    """Sign in through a Chrome window."""
    with _friendly_errors():
        config = load_config()
        out.print("Opening Chrome. Sign in there; this window will wait up to 5 minutes.")
        auth.sign_in(config)
        Cache().clear()  # It may belong to a different account.
        with auth.open_client(config) as client:
            out.print(f"Signed in as {escape(client.user_name())}")


@app.command()
def status() -> None:
    """Check whether the saved session works."""
    with _friendly_errors():
        with _waiting(), auth.open_client(load_config()) as client:
            name = client.user_name()
        out.print(f"Signed in as {escape(name)}")


@app.command()
def logout() -> None:
    """Remove the saved session, data and Chrome profile from this Mac."""
    with _friendly_errors():
        Cache().clear()
        auth.sign_out(load_config())
        out.print("Signed out on this Mac.")


@app.command()
def courses(as_json: JsonOption = False, refresh: RefreshOption = False) -> None:
    """List your courses."""
    with _friendly_errors():
        with _waiting():
            result = _service().courses(refresh=refresh)
        render.print_json(result.items) if as_json else render.print_courses(out, result.items)
        render.print_age(err, result)


@app.command()
def due(
    days: Annotated[int, typer.Option(min=1, max=365, help="How far ahead to look.")] = 14,
    as_json: JsonOption = False,
    refresh: RefreshOption = False,
) -> None:
    """Show upcoming deadlines, plus unsubmitted work from the last 14 days."""
    with _friendly_errors():
        with _waiting():
            result = _service().deadlines(days, refresh=refresh)
        if as_json:
            render.print_json(result.items)
        else:
            render.print_deadlines(out, result.items, days)
        render.print_age(err, result)


@app.command()
def show(
    course: CourseArgument, as_json: JsonOption = False, refresh: RefreshOption = False
) -> None:
    """List a course's files, links and activities."""
    with _friendly_errors():
        service = _service()
        with _waiting():
            result = service.contents(service.find_course(course), refresh=refresh)
        render.print_json(result.items) if as_json else render.print_contents(out, result.items)
        render.print_age(err, result)


@app.command()
def get(
    course: CourseArgument,
    item: Annotated[str, typer.Argument(help=ITEM_HELP, autocompletion=complete_item)],
    to: Annotated[
        Path | None, typer.Option(help="Folder to save in. Default: the same place as sync.")
    ] = None,
) -> None:
    """Download one file or folder. Moodle records this as you viewing it."""
    with _friendly_errors():
        service = _service()
        with _waiting():
            found = service.find_course(course)
            section, match = service.find_item(found, item)
            folder = to or load_config().sync_dir / course_folder(found, section)
        with err.status("Downloading..."):
            saved = service.get(found, match, folder)
        for path, is_new in saved:
            out.print(Text(f"{'Saved' if is_new else 'Already have'} {path}"))


@app.command()
def sync(
    course: OptionalCourse = None,
) -> None:
    """Download new and changed files to your Moodle folder.

    Moodle records each new file as viewed, and may mark it as done if the course tracks that.
    Files you have edited are never overwritten, and nothing is ever deleted.
    """
    counts: Counter[str] = Counter()

    def report(change: Change) -> None:
        counts[change.kind] += 1
        if change.kind != "unchanged":
            detail = f": {change.detail}" if change.detail else ""
            style = "red" if change.kind == "failed" else ""
            out.print(Text(f"  {change.kind:<8} {change.name}{detail}", style=style))

    with _friendly_errors():
        service = _service()
        chosen = [service.find_course(course)] if course else service.courses().items
        for each in chosen:
            out.print(Text(each.code, style="bold"))
            service.sync(each, report)
        summary = ", ".join(f"{n} {kind}" for kind, n in counts.items()) or "no files found"
        out.print(Text(f"Done: {summary}. Folder: {load_config().sync_dir}"))
        if counts["failed"]:
            raise typer.Exit(1)


@app.command()
def grades(
    course: OptionalCourse = None,
    show_all: Annotated[bool, typer.Option("--all", help="Include work not graded yet.")] = False,
    as_json: JsonOption = False,
    refresh: RefreshOption = False,
) -> None:
    """Show your grades. Name a course to read its feedback in full."""
    with _friendly_errors():
        service = _service()
        with _waiting():
            found = service.find_course(course) if course else None
            result = service.grades(found, refresh=refresh)
        if as_json:
            render.print_json(result.items)
        else:
            render.print_grades(
                out, result.items, show_all=show_all, full_feedback=found is not None
            )
        render.print_age(err, result)


@app.command()
def news(
    course: OptionalCourse = None,
    limit: Annotated[int, typer.Option(min=1, help="How many to show.")] = 10,
    as_json: JsonOption = False,
    refresh: RefreshOption = False,
) -> None:
    """List announcements and unread notifications."""
    with _friendly_errors():
        service = _service()
        with _waiting():
            found = service.find_course(course) if course else None
            result = service.news(found, refresh=refresh)
        if as_json:
            render.print_json(result.items)
        else:
            render.print_news(out, result.items, limit)
        render.print_age(err, result)


@app.command()
def read(
    announcement: Annotated[
        int, typer.Argument(help="ID from 'moodl news'.", autocompletion=complete_announcement)
    ],
    as_json: JsonOption = False,
) -> None:
    """Read an announcement."""
    with _friendly_errors():
        with _waiting():
            result = _service().posts(announcement)
        render.print_json(result.items) if as_json else render.print_posts(out, result.items)
        render.print_age(err, result)


@app.command("open")
def open_in_browser(
    course: CourseArgument,
    item: Annotated[
        str | None, typer.Argument(help=ITEM_HELP, autocompletion=complete_item)
    ] = None,
) -> None:
    """Open a course, or one item in it, in your web browser."""
    with _friendly_errors():
        service = _service()
        found = service.find_course(course)
        name, url = found.code, found.url
        if item:
            match = service.find_item(found, item)[1]
            name, url = match.name, match.url
        out.print(Text(f"Opening {name}"))
        open_page(url)
