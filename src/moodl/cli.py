"""Command-line interface."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape

from . import auth, render
from .cache import Cache
from .config import load_config
from .errors import MoodlError
from .service import Service

app = typer.Typer(
    help="Read-only terminal client for University of Bath Moodle.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,  # Locals can contain the session cookie.
)
out = Console()
err = Console(stderr=True)

JsonOption = Annotated[bool, typer.Option("--json", help="Print JSON for use in scripts.")]
RefreshOption = Annotated[bool, typer.Option("--refresh", help="Ignore saved data.")]


def _service() -> Service:
    return Service(load_config(), Cache(), auth.open_client)


@contextmanager
def _friendly_errors() -> Iterator[None]:
    try:
        yield
    except MoodlError as exc:
        err.print(f"[red]Error:[/red] {escape(str(exc))}")
        raise typer.Exit(1) from None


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
    with _friendly_errors(), auth.open_client(load_config()) as client:
        out.print(f"Signed in as {escape(client.user_name())}")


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
        result = _service().deadlines(days, refresh=refresh)
        if as_json:
            render.print_json(result.items)
        else:
            render.print_deadlines(out, result.items, days)
        render.print_age(err, result)


@app.command("open")
def open_course(
    course: Annotated[str, typer.Argument(help="Course code or part of its name.")],
) -> None:
    """Open a course in your web browser."""
    with _friendly_errors():
        found = _service().find_course(course)
        out.print(f"Opening {escape(found.code)}")
        typer.launch(found.url)
