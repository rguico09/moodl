import asyncio
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from moodl.config import Config
from moodl.errors import MoodlError, SessionExpired
from moodl.models import Course, Deadline, Item, Section
from moodl.service import Result, Service
from moodl.tui import MoodlApp
from moodl.tui import app as app_module

BASE = "https://moodle.bath.ac.uk"


def item(number: int, name: str, kind: str = "resource", **extra: Any) -> Item:
    values = {"available": True, "incomplete": False, "url": f"{BASE}/{number}", **extra}
    return Item(number=number, id=number, name=name, kind=kind, **values)


class FakeService:
    def __init__(self) -> None:
        self.calls: list[Any] = []
        self.error: Exception | None = None
        self.gates: dict[int, threading.Event] = {}

    def courses(self, *, refresh: bool = False) -> Result[Course]:
        self.calls.append(("courses", refresh))
        if self.error:
            raise self.error
        return Result(
            [
                Course(id=1, code="CM1", name="[red]Programming[/]", url=f"{BASE}/c1"),
                Course(id=2, code="MA2", name="Maths", url=f"{BASE}/c2"),
            ]
        )

    def deadlines(self, days: int, *, refresh: bool = False) -> Result[Deadline]:
        when = datetime(2027, 1, 8, 17, tzinfo=UTC)
        due = Deadline(id=9, title="CW1", course="CM1", when=when, state="to do", url=f"{BASE}/d")
        return Result([due], age=120)

    def contents(self, course: Course, *, refresh: bool = False) -> Result[Section]:
        self.calls.append(("contents", course.id, refresh))
        if gate := self.gates.get(course.id):
            gate.wait(5)
        return Result(
            [
                Section(
                    path=["Week 1"],
                    items=[item(1, f"Notes for {course.code}"), item(2, "Reading [/b]", "url")],
                ),
                Section(path=["Week 2"], items=[item(3, "Slides")]),
            ]
        )

    def get(self, course: Course, chosen: Item, folder: Path) -> list[tuple[Path, bool]]:
        self.calls.append(("get", chosen.name, folder))
        return [(folder / "Slides.pdf", True)]


@pytest.fixture
def opened(monkeypatch):
    urls: list[str | None] = []
    monkeypatch.setattr(app_module, "open_page", urls.append)
    return urls


def drive(service: FakeService, steps) -> None:
    async def run() -> None:
        app = MoodlApp(cast(Service, service), Config(sync_dir=Path("/files")))
        async with app.run_test(size=(110, 32)) as pilot:

            async def press(*keys: str) -> None:
                await pilot.press(*keys)
                await app.workers.wait_for_complete()
                await pilot.pause()

            await app.workers.wait_for_complete()
            await pilot.pause()
            await steps(app, press, pilot)

    asyncio.run(run())


def text(app: MoodlApp, pane: str) -> str:
    widget = app._pane(pane)
    return "\n".join(str(widget.get_option_at_index(i).prompt) for i in range(widget.option_count))


def test_browse_filter_and_download(opened):
    service = FakeService()

    async def steps(app, press, pilot):
        assert "[red]Programming[/]" in text(app, "courses")  # Shown as written, not as colour.
        assert "CW1" in text(app, "deadlines")
        assert app._pane("deadlines").border_subtitle == "2 min ago"
        await press("j", "enter")
        assert "Notes for MA2" in text(app, "contents")
        assert app.focused is app._pane("contents")
        await press("j", "j")  # Skips the "Week 2" heading.
        await press("d")
        assert service.calls[-1] == ("get", "Slides", Path("/files/MA2/Week 2"))
        await press("enter")
        assert opened == [f"{BASE}/3"]
        await press("slash", *"read", "enter")
        assert "Slides" not in text(app, "contents")
        await press("d")
        assert service.calls[-1][0] == "get" and service.calls[-1][1] == "Slides"  # Not a file.
        await press("escape")
        assert "Slides" in text(app, "contents")
        await press("r")
        assert service.calls[-1] == ("contents", 2, True)

    drive(service, steps)


def test_opens_courses_and_deadlines_in_browser(opened):
    async def steps(app, press, pilot):
        await press("o", "tab", "enter")
        assert opened == [f"{BASE}/c1", f"{BASE}/d"]

    drive(FakeService(), steps)


def test_slow_course_does_not_replace_a_newer_choice():
    service = FakeService()
    service.gates[1] = threading.Event()

    async def steps(app, press, pilot):
        await pilot.press("enter", "h", "j", "enter")
        service.gates[1].set()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert "Notes for MA2" in text(app, "contents")

    drive(service, steps)


@pytest.mark.parametrize(
    ("error", "shown"), [(SessionExpired(), "moodl login"), (KeyError("private"), "KeyError")]
)
def test_errors_appear_in_the_pane(error, shown, monkeypatch):
    monkeypatch.delenv("MOODL_DEBUG", raising=False)
    service = FakeService()
    service.error = error

    async def steps(app, press, pilot):
        assert shown in text(app, "courses") and "private" not in text(app, "courses")
        await press("enter", "o", "d", "slash")  # Nothing to act on, so nothing should break.
        service.error = None
        await press("r")
        assert "CM1" in text(app, "courses")

    drive(service, steps)


def test_only_opens_secure_pages(monkeypatch):
    from moodl import browser

    launched = []
    monkeypatch.setattr(browser.typer, "launch", launched.append)
    for url in ("file:///etc/passwd", "http://x.example", "", None):
        with pytest.raises(MoodlError):
            browser.open_page(url)
    browser.open_page(f"{BASE}/x")
    assert launched == [f"{BASE}/x"]
