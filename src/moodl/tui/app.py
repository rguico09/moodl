"""Courses, deadlines and course contents side by side.

Moodle requests run one at a time in background threads, so the screen never freezes and the
service's shared connection is never used by two tasks at once.
"""

import os
from collections.abc import Callable
from pathlib import Path
from threading import Lock
from typing import ClassVar

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Input, OptionList
from textual.widgets.option_list import Option

from ..browser import open_page
from ..config import Config
from ..errors import MoodlError
from ..models import Course, Deadline, Item, Section
from ..render import KINDS, STYLES, format_age, format_when
from ..service import Result, Service
from ..sync import KINDS as DOWNLOADABLE
from ..sync import course_folder

DAYS = 30


class Pane(OptionList):
    """A list that also moves with Vim keys and shows a message when it has nothing to list."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("j", "cursor_down", "Down"),
        Binding("k", "cursor_up", "Up"),
        Binding("tab", "app.focus_next", "Next pane", key_display="tab"),
        Binding("enter", "select", "Open", key_display="enter"),
        Binding("g", "first", "Top", show=False),
        Binding("G", "last", "Bottom", show=False),
    ]

    def message(self, text: str, style: str = "dim") -> None:
        self.clear_options()
        self.add_option(Option(Text(text, style=style), disabled=True))

    def fill(self, options: list[Option]) -> None:
        """Replace the list, staying on the same entry if it is still there."""
        previous = self.selected_id()
        self.clear_options()
        self.add_options(options)
        if previous in {option.id for option in options if option.id}:
            self.highlighted = self.get_option_index(previous or "")
        else:
            self.action_first()

    def selected_id(self) -> str | None:
        if self.highlighted is None:
            return None
        return self.get_option_at_index(self.highlighted).id


class MoodlApp(App[None]):
    TITLE = "moodl"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    #left { width: 2fr; min-width: 26; max-width: 48; }
    #right { width: 5fr; }
    #courses { height: 3fr; }
    #deadlines { height: 2fr; }
    #contents { height: 1fr; }
    Pane { border: round $foreground 40%; background: transparent; padding: 0 1; }
    Pane:focus { border: round $accent; }
    #deadlines { text-wrap: wrap; }
    #courses, #contents { text-wrap: nowrap; text-overflow: ellipsis; }
    #filter { display: none; }
    #filter.shown { display: block; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("h", "focus_pane('courses')", "Courses", show=False),
        Binding("l", "focus_pane('contents')", "Contents", show=False),
        Binding("o", "browse", "Browser"),
        Binding("d", "download", "Download"),
        Binding("slash", "filter", "Filter", key_display="/"),
        Binding("escape", "clear_filter", "Clear filter", show=False),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, service: Service, config: Config) -> None:
        super().__init__()
        self._service = service
        self._config = config
        self._lock = Lock()
        self._courses: dict[str, Course] = {}
        self._deadlines: dict[str, Deadline] = {}
        self._items: dict[str, tuple[Section, Item]] = {}
        self._sections: list[Section] = []
        self._course: Course | None = None

    def compose(self) -> ComposeResult:
        with Horizontal():
            with Vertical(id="left"):
                yield Pane(id="courses")
                yield Pane(id="deadlines")
            with Vertical(id="right"):
                yield Input(placeholder="Filter by name", id="filter")
                yield Pane(id="contents")
        yield Footer()

    def on_mount(self) -> None:
        self._pane("courses").border_title = "Courses"
        self._pane("deadlines").border_title = f"Due in {DAYS} days"
        self._pane("contents").border_title = "Contents"
        self._pane("contents").message("Choose a course and press enter")
        self._pane("courses").focus()
        self._load_courses()
        self._load_deadlines()

    # Loading

    def _load_courses(self, *, refresh: bool = False) -> None:
        def show(result: Result[Course]) -> None:
            self._courses = {str(c.id): c for c in result.items}
            options = [
                Option(Text.assemble((c.code, "bold"), "  ", c.name), id=key)
                for key, c in self._courses.items()
            ]
            self._show("courses", options, result, "No courses found")

        self._load("courses", lambda: self._service.courses(refresh=refresh), show)

    def _load_deadlines(self, *, refresh: bool = False) -> None:
        def show(result: Result[Deadline]) -> None:
            self._deadlines = {str(d.id): d for d in result.items}
            options = []
            for key, item in self._deadlines.items():
                note = f" ({item.state})" if item.state in ("overdue", "opens") else ""
                label = Text()
                label.append(format_when(item.when) + note, style=STYLES[item.state])
                label.append(f"\n{item.title}")
                label.append(f"\n{item.course}", style="dim")
                options.append(Option(label, id=key))
            self._show("deadlines", options, result, "Nothing due")

        self._load("deadlines", lambda: self._service.deadlines(DAYS, refresh=refresh), show)

    def _load_contents(self, course: Course, *, refresh: bool = False) -> None:
        self._course = course
        if not refresh:
            self._sections, self._items = [], {}
            self._pane("contents").message("Loading...")
        self._pane("contents").border_title = Text(f"{course.code}  {course.name}")
        self._reset_filter()

        def current() -> bool:
            return self._course is course  # False once the user has moved to another course.

        def show(result: Result[Section]) -> None:
            self._sections = result.items
            self._show_contents(result)

        self._load(
            "contents", lambda: self._service.contents(course, refresh=refresh), show, current
        )

    def _show_contents(self, result: Result[Section] | None = None) -> None:
        wanted = self.query_one("#filter", Input).value.strip().casefold()
        self._items = {}
        options: list[Option] = []
        for section in self._sections:
            items = [i for i in section.items if wanted in i.name.casefold()]
            if not items:
                continue
            gap = "\n" if options else ""
            title = Text(gap + " / ".join(section.path), style="bold magenta")
            options.append(Option(title, disabled=True))
            for item in items:
                self._items[str(item.number)] = (section, item)
                label = Text(f"  {KINDS.get(item.kind, item.kind):<11}", style="cyan")
                label.append(item.name, style="default" if item.available else "dim")
                if not item.available:
                    label.append(" (locked)", style="dim")
                options.append(Option(label, id=str(item.number)))
        self._show("contents", options, result, "Nothing matches" if wanted else "Nothing here")

    def _show(self, name: str, options: list[Option], result: Result | None, empty: str) -> None:
        pane = self._pane(name)
        if options:
            pane.fill(options)
        else:
            pane.message(empty)
        if result is not None:
            age = "" if result.age is None else f"{format_age(result.age)} ago"
            pane.border_subtitle = f"offline, {age}" if result.offline else age

    def _load[T](
        self,
        name: str,
        fetch: Callable[[], T],
        show: Callable[[T], None],
        current: Callable[[], bool] = lambda: True,
    ) -> None:
        # Textual's own loading overlay would take the keyboard focus away from the pane.
        pane = self._pane(name)
        pane.border_subtitle = "loading..."

        def done(result: T) -> None:
            if current():
                show(result)

        def failed(problem: str) -> None:
            if current():
                pane.border_subtitle = ""
                pane.message(problem, "red")

        self._run_task(fetch, done, failed)

    @work(thread=True)
    def _run_task[T](
        self, task: Callable[[], T], done: Callable[[T], None], failed: Callable[[str], None]
    ) -> None:
        try:
            with self._lock:
                if not self.is_running:
                    return
                result = task()
        except MoodlError as exc:
            problem = str(exc)
        except Exception as exc:
            if os.environ.get("MOODL_DEBUG"):
                raise
            problem = f"moodl hit a bug ({type(exc).__name__})"
        else:
            if self.is_running:
                self.call_from_thread(done, result)
            return
        if self.is_running:
            self.call_from_thread(failed, problem)

    # Actions

    @on(OptionList.OptionSelected, "#courses")
    def _choose_course(self, event: OptionList.OptionSelected) -> None:
        self._load_contents(self._courses[event.option.id or ""])
        self._pane("contents").focus()

    @on(OptionList.OptionSelected, "#contents")
    @on(OptionList.OptionSelected, "#deadlines")
    def _choose_other(self) -> None:
        self.action_browse()

    def action_browse(self) -> None:
        """Open whatever is highlighted in the web browser."""
        pane = self.focused
        key = pane.selected_id() if isinstance(pane, Pane) else None
        if pane is None or key is None:
            return
        if pane.id == "courses":
            url = self._courses[key].url
        elif pane.id == "deadlines":
            url = self._deadlines[key].url
        else:
            url = self._items[key][1].url
        try:
            open_page(url)
        except MoodlError as exc:
            self._tell(str(exc), error=True)

    def action_download(self) -> None:
        key = self._pane("contents").selected_id()
        course = self._course
        if self.focused is not self._pane("contents") or course is None or key is None:
            self._tell("Choose a file in a course first")
            return
        section, item = self._items[key]
        if item.kind not in DOWNLOADABLE:
            self._tell("Only files and folders can be downloaded. Press o to open this instead")
            return
        folder = self._config.sync_dir / course_folder(course, section)
        self._tell(f"Downloading {item.name}")

        def done(saved: list[tuple[Path, bool]]) -> None:
            verb = "Saved" if any(is_new for _, is_new in saved) else "Already have"
            what = saved[0][0].name if len(saved) == 1 else f"{len(saved)} files"
            self._tell(f"{verb} {what}\nin {saved[0][0].parent}")

        self._run_task(
            lambda: self._service.get(course, item, folder),
            done,
            lambda problem: self._tell(problem, error=True),
        )

    def action_refresh(self) -> None:
        """Fetch the focused pane again."""
        name = self.focused.id if self.focused else None
        if name == "courses":
            self._load_courses(refresh=True)
        elif name == "deadlines":
            self._load_deadlines(refresh=True)
        elif self._course:
            self._load_contents(self._course, refresh=True)

    def action_focus_pane(self, name: str) -> None:
        self._pane(name).focus()

    # Filter

    def action_filter(self) -> None:
        if self._sections:
            box = self.query_one("#filter", Input)
            box.add_class("shown")
            box.focus()

    @on(Input.Changed, "#filter")
    def _filter_changed(self) -> None:
        if self._sections:
            self._show_contents()

    @on(Input.Submitted, "#filter")
    def _filter_done(self) -> None:
        self._pane("contents").focus()

    def action_clear_filter(self) -> None:
        if self.query_one("#filter", Input).has_class("shown"):
            self._reset_filter()
            self._pane("contents").focus()

    def _reset_filter(self) -> None:
        box = self.query_one("#filter", Input)
        box.value = ""
        box.remove_class("shown")

    # Helpers

    def _pane(self, name: str) -> Pane:
        return self.query_one(f"#{name}", Pane)

    def _tell(self, message: str, *, error: bool = False) -> None:
        # Names from Moodle must not be read as formatting instructions.
        self.notify(message, severity="error" if error else "information", markup=False)
