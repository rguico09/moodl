"""Downloading files, without ever deleting or overwriting the user's own work."""

import hashlib
import json
import os
import tempfile
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import count
from pathlib import Path, PurePosixPath
from typing import Literal

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from .client import MoodleClient, RemoteFile
from .errors import HttpStatusError, MoodlError, OfflineError, SessionExpired
from .models import Course, Item, Section
from .sources.contents import fetch_folder_links
from .text import clean_text

MANIFEST_NAME = ".moodl-sync.json"
MAX_NAME_BYTES = 180
KINDS = {"resource", "folder"}


@dataclass(frozen=True)
class Change:
    kind: Literal["new", "updated", "kept", "unchanged", "failed"]
    name: str
    detail: str = ""


class Entry(BaseModel):
    path: str  # Relative to the sync folder.
    url: str
    sha1: str  # Of the version last seen on Moodle.


class Manifest:
    """Remembers which local file came from which Moodle item."""

    _adapter = TypeAdapter(dict[str, Entry])

    def __init__(self, root: Path) -> None:
        self._file = root / MANIFEST_NAME
        self.entries: dict[str, Entry] = {}
        if self._file.exists():
            try:
                self.entries = self._adapter.validate_json(self._file.read_bytes())
            except (ValidationError, OSError) as exc:
                raise MoodlError(f"Could not read {self._file}; delete it to start again") from exc

    def save(self, key: str, entry: Entry) -> None:
        self.entries[key] = entry
        data = {k: v.model_dump() for k, v in self.entries.items()}
        with _temporary_file(self._file.parent) as temporary:
            temporary.write_text(json.dumps(data, indent=1))
            temporary.replace(self._file)


def download_item(client: MoodleClient, item: Item, folder: Path) -> list[tuple[Path, bool]]:
    """Download one file or folder, returning each path and whether it is new.

    Identical files are left alone. If a different file has the name, a number is added.
    """
    _check_downloadable(item)
    saved = []
    try:
        for _, link, subfolder in _files_in(client, item):
            remote = client.find_file(link)
            target = folder / subfolder / safe_name(remote.name)
            _make_folder(target.parent, folder)
            if remote.sha1 and (existing := _find_copy(target, remote.sha1)):
                saved.append((existing, False))
                continue
            with _temporary_file(target.parent) as temporary:
                sha1 = _fetch(client, remote, temporary)
                if existing := _find_copy(target, sha1):
                    saved.append((existing, False))
                else:
                    saved.append((_place_new(temporary, target), True))
    except OSError as exc:
        raise MoodlError(f"Could not save the file ({exc.strerror})") from exc
    if not saved:
        raise MoodlError(f"'{item.name}' is empty")
    return saved


def course_folder(course: Course, section: Section) -> Path:
    """Where a section's files belong, relative to the sync folder."""
    return Path(safe_name(course.code), *map(safe_name, section.path))


def sync_course(
    client: MoodleClient,
    course: Course,
    sections: list[Section],
    root: Path,
    report: Callable[[Change], None],
) -> None:
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MoodlError(f"Could not create {root} ({exc.strerror})") from exc
    manifest = Manifest(root)
    for section in sections:
        folder = course_folder(course, section)
        for item in section.items:
            if item.kind not in KINDS or not item.available:
                continue
            try:
                _check_downloadable(item)
                for key, link, subfolder in _files_in(client, item):
                    report(_sync_file(client, manifest, root, key, link, folder / subfolder))
            except (SessionExpired, OfflineError):
                raise
            except MoodlError as exc:
                report(Change("failed", item.name, str(exc)))
            except OSError as exc:
                report(Change("failed", item.name, exc.strerror or "could not save"))


def _sync_file(
    client: MoodleClient, manifest: Manifest, root: Path, key: str, link: str, folder: Path
) -> Change:
    entry = manifest.entries.get(key)
    remote = _find_file(client, link, entry)
    target = root / (entry.path if entry else folder / safe_name(remote.name))
    exists = target.is_file()
    if entry and exists and remote.sha1 == entry.sha1:
        return Change("unchanged", target.name)

    _make_folder(target.parent, root)
    with _temporary_file(target.parent) as temporary:
        # An untracked file may already hold this version, for example if the manifest was lost.
        claimed = any(root / e.path == target for k, e in manifest.entries.items() if k != key)
        local = _sha1(target) if exists else None
        adoptable = local is not None and not claimed
        if remote.sha1 and adoptable and local == remote.sha1:
            sha1 = remote.sha1
        else:
            sha1 = _fetch(client, remote, temporary)

        kind: Literal["new", "updated", "kept", "unchanged"]
        detail = ""
        if (adoptable and local == sha1) or (entry and exists and entry.sha1 == sha1):
            kind = "unchanged"
        elif not exists:
            target = _place_new(temporary, target)
            kind = "new"
        elif entry and local == entry.sha1:
            temporary.replace(target)
            kind = "updated"
        elif entry:
            newer = _place_new(temporary, target.with_stem(f"{target.stem} (new version)"))
            kind, detail = "kept", f"you edited this, so the update is in '{newer.name}'"
        else:
            target = _place_new(temporary, target)
            kind = "new"
    path = str(target.relative_to(root))
    manifest.save(key, Entry(path=path, url=_plain_url(remote.url), sha1=sha1))
    return Change(kind, target.name, detail)


def _find_file(client: MoodleClient, link: str, entry: Entry | None) -> RemoteFile:
    # Going straight to a known file avoids recording another view of its Moodle page.
    if entry and "/mod_resource/" in entry.url:
        try:
            return client.find_file(entry.url)
        except HttpStatusError as exc:
            if exc.status not in (403, 404):
                raise
    return client.find_file(link)


def _files_in(client: MoodleClient, item: Item) -> Iterator[tuple[str, str, Path]]:
    """Yield a stable key, address and subfolder for each file in an item."""
    if item.kind == "resource":
        # Without redirect=1 Moodle may show the file inside a web page.
        yield (
            f"{item.id}",
            str(httpx.URL(item.url or "").copy_merge_params({"redirect": 1})),
            Path(),
        )
        return
    for link in fetch_folder_links(client, item):
        # /pluginfile.php/<context>/mod_folder/content/<revision>/<path within the folder>
        inside = PurePosixPath(*PurePosixPath(httpx.URL(link).path).parts[6:])
        subfolder = Path(safe_name(item.name), *map(safe_name, inside.parent.parts))
        yield f"{item.id}/{inside}", link, subfolder


def _check_downloadable(item: Item) -> None:
    if item.kind not in KINDS:
        raise MoodlError(f"'{item.name}' isn't a file or folder. Try: moodl open")
    if not item.available:
        raise MoodlError(f"'{item.name}' is locked on Moodle")
    if not item.url:
        raise MoodlError("this only appears on the course page. Try: moodl open")


def safe_name(name: str) -> str:
    """Make a name from Moodle safe to use as a single file or folder name."""
    name = unicodedata.normalize("NFC", clean_text(name))
    for character in "/\\:":
        name = name.replace(character, "-")
    name = name.strip(" .") or "untitled"
    if len(name.encode()) <= MAX_NAME_BYTES:
        return name
    stem, suffix = os.path.splitext(name)
    if len(suffix.encode()) > 20:
        stem, suffix = name, ""
    room = MAX_NAME_BYTES - len(suffix.encode())
    return stem.encode()[:room].decode(errors="ignore").rstrip(" .") + suffix


def _make_folder(folder: Path, root: Path) -> None:
    if not folder.resolve().is_relative_to(root.resolve()):
        raise MoodlError("Refused to save outside the chosen folder")
    folder.mkdir(parents=True, exist_ok=True)


def _fetch(client: MoodleClient, remote: RemoteFile, path: Path) -> str:
    with path.open("wb") as output:
        return client.download(remote, output)


@contextmanager
def _temporary_file(folder: Path) -> Iterator[Path]:
    """Provide a file in the same folder, so moving it into place is instant."""
    handle, name = tempfile.mkstemp(prefix=".moodl-", dir=folder)
    os.close(handle)
    path = Path(name)
    path.chmod(0o644)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def _place_new(temporary: Path, target: Path) -> Path:
    """Move a file into place under the first free name, never replacing another file."""
    for candidate in _numbered(target):
        try:
            os.link(temporary, candidate)  # Unlike rename, this fails if the name is taken.
            return candidate
        except FileExistsError:
            continue
    raise AssertionError("unreachable")


def _find_copy(target: Path, sha1: str) -> Path | None:
    """Find an identical file already saved as target, or as a numbered copy of it."""
    for candidate in _numbered(target):
        if not candidate.exists():
            return None
        if candidate.is_file() and _sha1(candidate) == sha1:
            return candidate
    return None


def _numbered(target: Path) -> Iterator[Path]:
    """Yield 'x.pdf', 'x (2).pdf', 'x (3).pdf' and so on."""
    yield target
    for number in count(2):
        yield target.with_stem(f"{target.stem} ({number})")


def _sha1(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, lambda: hashlib.sha1(usedforsecurity=False)).hexdigest()


def _plain_url(url: httpx.URL) -> str:
    return str(url.copy_with(query=None))
