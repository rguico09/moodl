from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest

from moodl.cache import Cache
from moodl.client import MoodleClient
from moodl.config import Config
from moodl.errors import MoodlError, OfflineError
from moodl.service import Service
from moodl.sources.deadlines import fetch_deadlines
from moodl.text import clean_text

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


def event(id: int, days: float, kind: str = "due") -> dict[str, Any]:
    return {
        "id": id,
        "name": f"E{id} is due",
        "activityname": f"E{id} &amp; more",
        "eventtype": kind,
        "timesort": int((NOW + timedelta(days=days)).timestamp()),
        "course": {"shortname": "CM12345"},
        "url": "https://moodle.bath.ac.uk/x",
    }


class FakeClient:
    def __init__(self, todo=(), calendar=(), courses=()):
        self.todo, self.calendar, self.courses = list(todo), list(calendar), list(courses)
        self.months = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def ajax(self, method: str, args: dict[str, Any]) -> Any:
        if "action_events" in method:
            ids = [e["id"] for e in self.todo]
            start = ids.index(args["aftereventid"]) + 1 if "aftereventid" in args else 0
            return {"events": self.todo[start : start + args["limitnum"]]}
        if "monthly_view" in method:
            self.months.append((args["year"], args["month"]))
            events = self.calendar if len(self.months) == 1 else []
            return {"weeks": [{"days": [{"events": events}]}]}
        return {"courses": self.courses}


def deadlines(fake: FakeClient, days: int = 14):
    return fetch_deadlines(cast(MoodleClient, fake), NOW, days)


def test_combines_todo_and_calendar():
    fake = FakeClient(
        todo=[event(1, -2), event(2, 3), event(3, -5, "open")],
        calendar=[event(2, 3), event(4, 5), event(5, -1), event(6, 60), event(7, 1, "open")],
    )
    assert [(d.id, d.state) for d in deadlines(fake)] == [
        (1, "overdue"),
        (7, "opens"),
        (2, "to do"),
        (4, "unlisted"),
    ]
    assert fake.months == [(2026, 12), (2027, 1)]


def test_fetches_every_page():
    assert len(deadlines(FakeClient(todo=[event(i, 1) for i in range(1, 121)]))) == 120


def test_clean_text_removes_terminal_escapes():
    assert clean_text("A &amp; B\x1b[31m\n C&#27;]0;x\x07") == "A & B[31m C]0;x"


def course(id: int, code: str, name: str) -> dict[str, Any]:
    return {"id": id, "shortname": code, "fullname": name, "viewurl": f"https://x/{id}"}


def test_cache_refresh_and_offline(tmp_path):
    calls = []
    online = True

    def connect(_: Config) -> MoodleClient:
        calls.append(1)
        if not online:
            raise OfflineError("offline")
        return cast(MoodleClient, FakeClient(courses=[course(1, "CM1", "Maths")]))

    path = tmp_path / "data" / "cache.sqlite3"
    service = Service(Config(), Cache(path), connect)
    assert service.courses().age is None
    assert path.stat().st_mode & 0o777 == 0o600
    assert service.courses().age is not None
    assert len(calls) == 1
    service.courses(refresh=True)
    assert len(calls) == 2
    online = False
    result = service.courses(refresh=True)
    assert result.offline and result.items[0].code == "CM1"
    with pytest.raises(OfflineError):
        service.deadlines(14)


def test_find_course(tmp_path):
    listed = [course(1, "CM1", "Maths one"), course(2, "CM12", "Maths two")]
    service = Service(
        Config(),
        Cache(tmp_path / "c"),
        lambda _: cast(MoodleClient, FakeClient(courses=listed)),
    )
    assert service.find_course("cm1").id == 1
    assert service.find_course("two").id == 2
    for query, message in [("maths", "several"), ("art", "No course"), (" ", "Give")]:
        with pytest.raises(MoodlError, match=message):
            service.find_course(query)
