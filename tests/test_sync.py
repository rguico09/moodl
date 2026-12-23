import hashlib
import json

import httpx
import pytest
from typer.testing import CliRunner

from moodl import cli
from moodl.cache import Cache
from moodl.client import MoodleClient, SessionCookie
from moodl.config import Config
from moodl.errors import MoodlError
from moodl.models import Course, Item
from moodl.service import Service
from moodl.sources.contents import fetch_contents
from moodl.sync import MANIFEST_NAME, download_item, safe_name, sync_course

BASE = "https://moodle.bath.ac.uk"
BUCKET = "bath-prod-sss1.s3.eu-west-1.amazonaws.com"
COURSE = Course(id=1, code="CM12345", name="Maths", url=f"{BASE}/course/view.php?id=1")
DASHBOARD = '"sesskey":"k" <a href="/login/logout.php">x</a>'


def cm(id: int, module: str, name: str, **extra):
    url = f"{BASE}/mod/{module}/view.php?id={id}"
    return {"id": str(id), "module": module, "name": name, "url": url, "uservisible": True, **extra}


class FakeMoodle:
    """Serves one course, storing files in S3 the way Bath does."""

    def __init__(self):
        self.files = {"10": ("Notes 1.pdf", b"one"), "11": ("Notes 2.pdf", b"two")}
        self.folder = {"a.txt": b"a", "sub/b.txt": b"b"}
        self.external = True
        self.corrupt = False
        self.log: list[str] = []

    def client(self) -> MoodleClient:
        return MoodleClient(
            Config(), SessionCookie("MoodleSession", "secret"), httpx.MockTransport(self.handle)
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.log.append(f"{request.url.host}{path}")
        if request.url.host == BUCKET:
            assert "cookie" not in request.headers
            everything = [d for _, d in self.files.values()] + list(self.folder.values())
            body = {hashlib.sha1(d).hexdigest(): d for d in everything}[path[1:]]
            return httpx.Response(200, content=b"bad" if self.corrupt else body)
        assert "cookie" in request.headers
        if path == "/my/":
            return httpx.Response(200, text=DASHBOARD)
        if path == "/lib/ajax/service.php":
            return httpx.Response(200, json=[{"error": False, "data": json.dumps(self.state())}])
        if path == "/mod/resource/view.php":
            assert request.url.params["redirect"] == "1"
            id = request.url.params["id"]
            return self.redirect(f"/pluginfile.php/{id}/mod_resource/content/1/{self.files[id][0]}")
        if path == "/mod/folder/view.php":
            links = [f"{BASE}/pluginfile.php/9/mod_folder/content/0/{n}" for n in self.folder]
            return httpx.Response(
                200, text="".join(f'<a href="{x}?forcedownload=1">' for x in links)
            )
        _, _, context, module, _, _, name = path.split("/", 6)
        if module == "mod_folder":
            data = self.folder[name]
        elif self.files[context][0] == name:
            data = self.files[context][1]
        else:
            return httpx.Response(404)
        if self.external:
            return self.redirect(f"https://{BUCKET}/{hashlib.sha1(data).hexdigest()}?sig=x")
        return httpx.Response(200, content=data)

    def redirect(self, url: str) -> httpx.Response:
        return httpx.Response(303, headers={"location": url})

    def state(self):
        return {
            "course": {"sectionlist": ["1", "2"]},
            "section": [
                {"id": "1", "title": "Week 1", "cmlist": ["10", "20", "30", "40"]},
                {"id": "2", "title": "Extra", "cmlist": ["11"], "component": "mod_subsection"},
            ],
            "cm": [
                cm(10, "resource", "Notes 1", completionstate=0),
                cm(20, "label", "text"),
                cm(30, "subsection", "Extra", delegatesectionid="2"),
                cm(40, "folder", "Code"),
                cm(11, "resource", "Notes 2"),
            ],
        }


@pytest.fixture
def moodle():
    return FakeMoodle()


@pytest.fixture
def sync(moodle, tmp_path):
    def run() -> list[tuple[str, str]]:
        moodle.log.clear()
        changes = []
        with moodle.client() as client:
            sync_course(client, COURSE, fetch_contents(client, 1), tmp_path, changes.append)
        return [(c.kind, c.name) for c in changes]

    return run


def kinds(changes):
    return sorted(kind for kind, _ in changes)


def test_contents_nests_subsections(moodle):
    with moodle.client() as client:
        sections = fetch_contents(client, 1)
    assert [s.path for s in sections] == [["Week 1"], ["Week 1", "Extra"]]
    assert [i.name for i in sections[0].items] == ["Notes 1", "Code"]
    assert sections[0].items[0].incomplete
    assert sorted(i.number for s in sections for i in s.items) == [1, 2, 3]


def test_first_sync_then_nothing_to_do(moodle, sync, tmp_path):
    assert kinds(sync()) == ["new"] * 4
    week = tmp_path / "CM12345" / "Week 1"
    assert (week / "Notes 1.pdf").read_bytes() == b"one"
    assert (week / "Extra" / "Notes 2.pdf").read_bytes() == b"two"
    assert (week / "Code" / "sub" / "b.txt").read_bytes() == b"b"
    assert not list(tmp_path.rglob(".moodl-[!s]*"))

    assert kinds(sync()) == ["unchanged"] * 4
    assert not any(BUCKET in line for line in moodle.log)
    assert not any("/mod/resource/view.php" in line for line in moodle.log)


def test_updates_unedited_file(moodle, sync, tmp_path):
    sync()
    moodle.files["10"] = ("Notes 1.pdf", b"newer")
    assert ("updated", "Notes 1.pdf") in sync()
    assert (tmp_path / "CM12345/Week 1/Notes 1.pdf").read_bytes() == b"newer"


def test_keeps_edited_file(moodle, sync, tmp_path):
    sync()
    local = tmp_path / "CM12345/Week 1/Notes 1.pdf"
    local.write_bytes(b"my notes")
    assert kinds(sync()) == ["unchanged"] * 4
    moodle.files["10"] = ("Notes 1.pdf", b"newer")
    assert ("kept", "Notes 1.pdf") in sync()
    assert local.read_bytes() == b"my notes"
    assert local.with_name("Notes 1 (new version).pdf").read_bytes() == b"newer"
    assert kinds(sync()) == ["unchanged"] * 4


def test_replacement_with_a_new_name_is_found(moodle, sync, tmp_path):
    sync()
    moodle.files["10"] = ("Renamed.pdf", b"newer")
    assert "updated" in kinds(sync())
    assert (tmp_path / "CM12345/Week 1/Notes 1.pdf").read_bytes() == b"newer"


def test_does_not_overwrite_unrelated_file(sync, tmp_path):
    own = tmp_path / "CM12345/Week 1/Notes 1.pdf"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"mine")
    assert ("new", "Notes 1 (2).pdf") in sync()
    assert own.read_bytes() == b"mine"


def test_lost_manifest_does_not_duplicate(sync, tmp_path):
    sync()
    (tmp_path / MANIFEST_NAME).unlink()
    assert kinds(sync()) == ["unchanged"] * 4


def test_same_name_in_one_section(moodle, sync, tmp_path):
    moodle.files = {"10": ("x.pdf", b"same"), "11": ("x.pdf", b"same")}
    original = moodle.state

    def state():
        value = original()
        value["section"][0]["cmlist"].append("11")
        value["section"][1]["cmlist"] = []
        return value

    moodle.state = state
    names = [name for _, name in sync()]
    assert "x.pdf" in names and "x (2).pdf" in names
    assert kinds(sync()) == ["unchanged"] * 4


def test_files_served_by_moodle_itself(moodle, sync):
    moodle.external = False
    assert kinds(sync()) == ["new"] * 4
    assert kinds(sync()) == ["unchanged"] * 4


def test_damaged_download_is_not_saved(moodle, sync, tmp_path):
    moodle.corrupt = True
    assert set(kinds(sync())) == {"failed"}
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_rejects_unknown_storage_host(moodle, tmp_path):
    moodle.redirect = lambda url: httpx.Response(
        303, headers={"location": url.replace(BUCKET, "s3.eu-west-1.amazonaws.com.evil.example")}
    )
    item = Item(
        number=1,
        id=10,
        name="n",
        kind="resource",
        available=True,
        incomplete=False,
        url=f"{BASE}/mod/resource/view.php?id=10",
    )
    with moodle.client() as client, pytest.raises(MoodlError, match="away from Moodle"):
        download_item(client, item, tmp_path)
    assert not any("evil" in line for line in moodle.log)


@pytest.mark.parametrize(
    ("raw", "safe"),
    [
        ("../../etc/passwd", "-..-etc-passwd"),
        ("..", "untitled"),
        (".zshrc", "zshrc"),
        ("a/b: c.pdf", "a-b- c.pdf"),
        ("", "untitled"),
    ],
)
def test_safe_name(raw, safe):
    assert safe_name(raw) == safe


def test_safe_name_shortens_but_keeps_extension():
    name = safe_name("é" * 300 + ".pdf")
    assert name.endswith(".pdf") and len(name.encode()) <= 180


@pytest.mark.parametrize("custom", [False, True])
def test_get_saves_where_sync_would(moodle, sync, tmp_path, monkeypatch, custom):
    service = Service(Config(), Cache(tmp_path / "cache"), lambda _: moodle.client())
    monkeypatch.setattr(service, "find_course", lambda _: COURSE)
    monkeypatch.setattr(cli, "_service", lambda: service)
    monkeypatch.setattr(cli, "load_config", lambda: Config(sync_dir=tmp_path))
    options = ["--to", str(tmp_path / "other")] if custom else []
    result = CliRunner().invoke(cli.app, ["get", "CM12345", "Notes 1", *options])
    assert result.exit_code == 0
    folder = tmp_path / ("other" if custom else "CM12345/Week 1")
    assert (folder / "Notes 1.pdf").read_bytes() == b"one"
    if not custom:
        assert ("unchanged", "Notes 1.pdf") in sync()  # No second copy.


@pytest.mark.parametrize("external", [True, False])
def test_get_twice_makes_no_copy(moodle, tmp_path, external):
    moodle.external = external
    item = Item(
        number=1,
        id=10,
        name="Notes 1",
        kind="resource",
        available=True,
        incomplete=False,
        url=f"{BASE}/mod/resource/view.php?id=10",
    )
    first, second = tmp_path / "Notes 1.pdf", tmp_path / "Notes 1 (2).pdf"
    with moodle.client() as client:
        assert download_item(client, item, tmp_path) == [(first, True)]
        moodle.log.clear()
        assert download_item(client, item, tmp_path) == [(first, False)]
        assert not any(BUCKET in line for line in moodle.log)

        first.write_bytes(b"my notes")
        assert download_item(client, item, tmp_path) == [(second, True)]
        assert download_item(client, item, tmp_path) == [(second, False)]
    assert first.read_bytes() == b"my notes"
    assert sorted(tmp_path.iterdir()) == sorted([first, second])
