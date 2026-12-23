"""Local copies of Moodle data, to keep commands fast and traffic low."""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import CACHE_FILE
from .errors import MoodlError


class Cache:
    def __init__(self, path: Path = CACHE_FILE) -> None:
        self._path = path

    def get(self, key: str) -> tuple[bytes, float] | None:
        """Return the saved value and its age in seconds."""
        with self._open() as db:
            row = db.execute("SELECT value, saved FROM cache WHERE key = ?", (key,)).fetchone()
        return (row[0], max(0.0, time.time() - row[1])) if row else None

    def set(self, key: str, value: bytes) -> None:
        with self._open() as db:
            db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?)", (key, value, time.time()))

    def clear(self) -> None:
        self._path.unlink(missing_ok=True)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.touch(mode=0o600)
            db = sqlite3.connect(self._path)
            try:
                with db:
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS cache "
                        "(key TEXT PRIMARY KEY, value BLOB, saved REAL)"
                    )
                    yield db
            finally:
                db.close()
        except (sqlite3.Error, OSError) as exc:
            raise MoodlError(f"Problem with the cache; try deleting {self._path}") from exc
