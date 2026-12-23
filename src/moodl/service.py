"""What moodl can do, independent of how it is displayed."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from .cache import Cache
from .client import MoodleClient
from .config import Config
from .errors import MoodlError, OfflineError
from .models import Course, Deadline, Item, Section
from .sources.contents import fetch_contents
from .sources.courses import fetch_courses
from .sources.deadlines import fetch_deadlines
from .sync import Change, download_item, sync_course

COURSES_MAX_AGE = 24 * 3600
CONTENTS_MAX_AGE = 3600
DEADLINES_MAX_AGE = 15 * 60


@dataclass(frozen=True)
class Result[T]:
    items: list[T]
    age: float | None = None  # Seconds since saved; None when just fetched.
    offline: bool = False


class Service:
    def __init__(
        self, config: Config, cache: Cache, connect: Callable[[Config], MoodleClient]
    ) -> None:
        self._config = config
        self._cache = cache
        self._connect = connect

    def courses(self, *, refresh: bool = False) -> Result[Course]:
        return self._cached(
            "courses", TypeAdapter(list[Course]), COURSES_MAX_AGE, refresh, fetch_courses
        )

    def deadlines(self, days: int, *, refresh: bool = False) -> Result[Deadline]:
        now = datetime.now().astimezone()
        return self._cached(
            f"deadlines:{days}",
            TypeAdapter(list[Deadline]),
            DEADLINES_MAX_AGE,
            refresh,
            lambda client: fetch_deadlines(client, now, days),
        )

    def find_course(self, query: str) -> Course:
        """Find one course by ID, exact code, or part of its code or name."""
        courses = self.courses().items
        wanted = query.strip().casefold()
        if not wanted:
            raise MoodlError("Give a course code or part of its name")
        exact = [c for c in courses if wanted in (str(c.id), c.code.casefold())]
        partial = [c for c in courses if wanted in f"{c.code}\n{c.name}".casefold()]
        matches = exact or partial
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise MoodlError(f"No course matches '{query}'. Run: moodl courses")
        codes = ", ".join(c.code for c in matches)
        raise MoodlError(f"'{query}' matches several courses: {codes}")

    def contents(self, course: Course, *, refresh: bool = False) -> Result[Section]:
        return self._cached(
            f"contents:{course.id}",
            TypeAdapter(list[Section]),
            CONTENTS_MAX_AGE,
            refresh,
            lambda client: fetch_contents(client, course.id),
        )

    def find_item(self, course: Course, query: str) -> tuple[Section, Item]:
        """Find one item by its number in `moodl show`, or part of its name."""
        pairs = [(s, i) for s in self.contents(course).items for i in s.items]
        wanted = query.strip().casefold()
        if not wanted:
            raise MoodlError("Give an item number or part of its name")
        matches = (
            [p for p in pairs if str(p[1].number) == wanted]
            or [p for p in pairs if p[1].name.casefold() == wanted]
            or [p for p in pairs if wanted in p[1].name.casefold()]
        )
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise MoodlError(f"Nothing in {course.code} matches '{query}'")
        listed = "\n".join(f"  {i.number}  {i.name}" for _, i in matches[:10])
        more = f"\n  and {len(matches) - 10} more" if len(matches) > 10 else ""
        raise MoodlError(f"'{query}' matches several items. Use a number:\n{listed}{more}")

    def get(self, course: Course, item: Item, folder: Path) -> list[tuple[Path, bool]]:
        with self._connect(self._config) as client:
            return download_item(client, item, folder)

    def sync(self, course: Course, report: Callable[[Change], None]) -> None:
        sections = self.contents(course, refresh=True)
        if sections.offline:
            raise OfflineError("Could not reach Moodle, so nothing was synced")
        with self._connect(self._config) as client:
            sync_course(client, course, sections.items, self._config.sync_dir, report)

    def _cached[T](
        self,
        name: str,
        adapter: TypeAdapter[list[T]],
        max_age: float,
        refresh: bool,
        fetch: Callable[[MoodleClient], list[T]],
    ) -> Result[T]:
        key = f"{self._config.host}:{name}"
        saved: Result[T] | None = None
        if row := self._cache.get(key):
            try:
                saved = Result(adapter.validate_json(row[0]), row[1])
            except ValidationError:
                pass  # Saved by an older version of moodl.
        if saved and saved.age is not None and saved.age < max_age and not refresh:
            return saved
        try:
            with self._connect(self._config) as client:
                items = fetch(client)
        except OfflineError:
            if saved:
                return Result(saved.items, saved.age, offline=True)
            raise
        except (KeyError, TypeError, ValueError) as exc:
            problem: Any = type(exc).__name__
            raise MoodlError(
                f"Moodle's {name} data wasn't in the expected form ({problem})"
            ) from exc
        self._cache.set(key, adapter.dump_json(items))
        return Result(items)
