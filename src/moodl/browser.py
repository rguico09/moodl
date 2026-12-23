"""Opening Moodle pages in the user's web browser."""

from urllib.parse import urlsplit

import typer

from .errors import MoodlError


def open_page(url: str | None) -> None:
    if not url:
        raise MoodlError("This has no page of its own to open")
    if urlsplit(url).scheme != "https":  # Addresses come from Moodle, so allow web pages only.
        raise MoodlError("Refused to open an address that isn't a secure web page")
    typer.launch(url)
