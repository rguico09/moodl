"""What moodl can do, independent of how it is displayed."""

from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from .cache import Cache
from .client import MoodleClient
from .config import Config
from .errors import MoodlError, OfflineError
from .models import Course, Deadline, GradeReport, Item, NewsItem, Post, Section
from .sources.contents import fetch_contents
from .sources.courses import fetch_courses
from .sources.deadlines import fetch_deadlines
from .sources.grades import fetch_grades
from .sources.news import fetch_announcements, fetch_notifications, fetch_posts
from .sync import Change, download_item, sync_course

COURSES_MAX_AGE = 24 * 3600
CONTENTS_MAX_AGE = 3600
DEADLINES_MAX_AGE = 15 * 60
GRADES_MAX_AGE = 15 * 60
NEWS_MAX_AGE = 15 * 60
MAX_PARALLEL = 2  # Keeps the load on Moodle low.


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
        self._active: MoodleClient | None = None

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
        if not query.strip():
            raise MoodlError("Give a course code or part of its name")
        matches = _match_courses(self.courses().items, query)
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
        with self._session() as client:
            return download_item(client, item, folder)

    def sync(self, course: Course, report: Callable[[Change], None]) -> None:
        sections = self.contents(course, refresh=True)
        if sections.offline:
            raise OfflineError("Could not reach Moodle, so nothing was synced")
        with self._session() as client:
            sync_course(client, course, sections.items, self._config.sync_dir, report)

    def grades(self, course: Course | None = None, *, refresh: bool = False) -> Result[GradeReport]:
        """Return grades for one course, or for all of them."""
        chosen = [course] if course else self.courses().items
        return self._cached(
            f"grades:{course.id if course else 'all'}",
            TypeAdapter(list[GradeReport]),
            GRADES_MAX_AGE,
            refresh,
            lambda client: _in_parallel(lambda each: fetch_grades(client, each), chosen),
        )

    def news(self, course: Course | None = None, *, refresh: bool = False) -> Result[NewsItem]:
        """Return announcements, newest first, then unread notifications if not for one course."""
        chosen = [course] if course else self.courses().items

        def fetch(client: MoodleClient) -> list[NewsItem]:
            contents = _in_parallel(lambda each: self.contents(each).items, chosen)
            forums = [
                (each, item)
                for each, sections in zip(chosen, contents, strict=True)
                for section in sections
                for item in section.items
                if item.kind == "forum" and item.available and item.url
            ]
            found = _in_parallel(lambda pair: fetch_announcements(client, *pair), forums)
            announcements = [item for group in found for item in group]
            announcements.sort(key=lambda item: item.when, reverse=True)
            return announcements if course else announcements + fetch_notifications(client)

        return self._cached(
            f"news:{course.id if course else 'all'}",
            TypeAdapter(list[NewsItem]),
            NEWS_MAX_AGE,
            refresh,
            fetch,
        )

    def posts(self, discussion_id: int) -> Result[Post]:
        return self._cached(
            f"posts:{discussion_id}",
            TypeAdapter(list[Post]),
            NEWS_MAX_AGE,
            False,
            lambda client: fetch_posts(client, discussion_id),
        )

    # Shell completion uses these. They never contact Moodle, so pressing Tab stays quick.

    def saved_courses(self) -> list[Course]:
        return self._saved("courses", TypeAdapter(list[Course]))

    def saved_items(self, course_query: str) -> list[Item]:
        matches = _match_courses(self.saved_courses(), course_query)
        if len(matches) != 1:
            return []
        sections = self._saved(f"contents:{matches[0].id}", TypeAdapter(list[Section]))
        return [item for section in sections for item in section.items]

    def saved_announcements(self) -> list[NewsItem]:
        news = self._saved("news:all", TypeAdapter(list[NewsItem]))
        return [item for item in news if item.kind == "announcement"]

    def _saved[T](self, name: str, adapter: TypeAdapter[list[T]]) -> list[T]:
        result = self._load(name, adapter)
        return result.items if result else []

    def _load[T](self, name: str, adapter: TypeAdapter[list[T]]) -> Result[T] | None:
        row = self._cache.get(f"{self._config.host}:{name}")
        if row is None:
            return None
        try:
            return Result(adapter.validate_json(row[0]), row[1])
        except ValidationError:
            return None  # Saved by an older version of moodl.

    @contextmanager
    def _session(self) -> Iterator[MoodleClient]:
        """Connect to Moodle, sharing the connection when one task needs another."""
        if self._active is not None:
            yield self._active
            return
        with self._connect(self._config) as client:
            self._active = client
            try:
                yield client
            finally:
                self._active = None

    def _cached[T](
        self,
        name: str,
        adapter: TypeAdapter[list[T]],
        max_age: float,
        refresh: bool,
        fetch: Callable[[MoodleClient], list[T]],
    ) -> Result[T]:
        saved = self._load(name, adapter)
        if saved and saved.age is not None and saved.age < max_age and not refresh:
            return saved
        try:
            with self._session() as client:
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
        self._cache.set(f"{self._config.host}:{name}", adapter.dump_json(items))
        return Result(items)


def _match_courses(courses: list[Course], query: str) -> list[Course]:
    wanted = query.strip().casefold()
    exact = [c for c in courses if wanted in (str(c.id), c.code.casefold())]
    return exact or [c for c in courses if wanted in f"{c.code}\n{c.name}".casefold()]


def _in_parallel[A, B](function: Callable[[A], B], values: Iterable[A]) -> list[B]:
    """Run a few requests at once, keeping the order and stopping at the first failure."""
    pool = ThreadPoolExecutor(MAX_PARALLEL)
    try:
        return list(pool.map(function, values))
    finally:
        pool.shutdown(cancel_futures=True)
