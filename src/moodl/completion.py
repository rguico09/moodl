"""Shell completion, using only data moodl has already saved."""

import re

import typer

from .cache import Cache
from .config import CACHE_FILE, load_config
from .errors import MoodlError
from .service import Service

UNSAFE = re.compile(r"[^\w .,&+/-]")

type Suggestions = list[tuple[str, str]]


def complete_course(incomplete: str) -> Suggestions:
    try:
        service = _service()
        courses = service.saved_courses() if service else []
    except MoodlError:
        return []
    return _starting_with(incomplete, [(c.code, c.name) for c in courses])


def complete_item(ctx: typer.Context, incomplete: str) -> Suggestions:
    try:
        service = _service()
        items = service.saved_items(ctx.params.get("course") or "") if service else []
    except MoodlError:
        return []
    if incomplete and not incomplete.isdecimal():
        return _starting_with(incomplete, [(i.name, i.kind) for i in items])
    return _starting_with(incomplete, [(str(i.number), i.name) for i in items])


def complete_announcement(incomplete: str) -> Suggestions:
    try:
        service = _service()
        news = service.saved_announcements() if service else []
    except MoodlError:
        return []
    return _starting_with(incomplete, [(str(n.id), n.title) for n in news])


def _service() -> Service | None:
    if not CACHE_FILE.exists():
        return None

    def refuse(_: object):
        raise MoodlError("Completion must not contact Moodle")

    return Service(load_config(), Cache(), refuse)


def _starting_with(incomplete: str, choices: Suggestions) -> Suggestions:
    """Pick matching suggestions, limited to characters that mean nothing to the shell.

    Typer's zsh script passes suggestions to `eval` and does not escape backslashes, so a name
    set by someone else on Moodle could otherwise run a command when the user presses Tab.
    """
    size = len(incomplete)
    # Keep the user's own capitals, because Typer drops suggestions that don't match them.
    # moodl ignores case when it looks a name up, so the result still works.
    return [
        (incomplete + value[size:], UNSAFE.sub(" ", description))
        for value, description in choices
        if value[:size].casefold() == incomplete.casefold()
        and not UNSAFE.search(incomplete + value)
    ]
