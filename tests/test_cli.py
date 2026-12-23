from typing import Any

import pytest
from pydantic import TypeAdapter
from typer.testing import CliRunner

from moodl import cli, completion
from moodl.auth import _explain, _needs_person
from moodl.cache import Cache
from moodl.config import Config, load_config
from moodl.errors import HttpStatusError, MoodlError
from moodl.models import Course, Item, Section

EVIL = "x\\$(touch pwned)`id`\"';y"


def save(cache: Cache, name: str, items: list[Any]) -> None:
    cache.set(f"moodle.bath.ac.uk:{name}", TypeAdapter(list[Any]).dump_json(items))


def item(number: int, name: str) -> Item:
    return Item(
        number=number,
        id=number,
        name=name,
        kind="resource",
        url=None,
        available=True,
        incomplete=False,
    )


@pytest.fixture
def saved(tmp_path, monkeypatch):
    path = tmp_path / "cache.sqlite3"
    cache = Cache(path)
    courses = [
        Course(id=1, code="CM12345", name=EVIL, url=""),
        Course(id=2, code="MA1", name="Maths", url=""),
        Course(id=3, code=EVIL, name="Evil", url=""),
    ]
    save(cache, "courses", courses)
    sections = [Section(path=["Week 1"], items=[item(1, "Notes"), item(2, EVIL)])]
    save(cache, "contents:1", sections)
    monkeypatch.setattr(completion, "CACHE_FILE", path)
    monkeypatch.setattr(completion, "Cache", lambda: cache)
    monkeypatch.setattr(completion, "load_config", Config)


def complete(line: str) -> str:
    environment = {"_MOODL_COMPLETE": "complete_zsh", "_TYPER_COMPLETE_ARGS": line}
    return CliRunner().invoke(cli.app, [], env=environment, prog_name="moodl").output


def test_completes_courses_and_items(saved):
    assert "CM12345" in complete("moodl show CM") and "MA1" not in complete("moodl show CM")
    assert "cm12345" in complete("moodl show cm")
    assert "Notes" in complete("moodl get CM12345 ")
    assert "notes" in complete("moodl get CM12345 no")


@pytest.mark.parametrize("line", ["moodl show ", "moodl get CM12345 ", "moodl get CM12345 x"])
def test_completion_is_safe_to_evaluate(saved, line):
    output = complete(line)
    assert not set("\\$`;") & set(output)


def test_completion_without_saved_data(tmp_path, monkeypatch):
    monkeypatch.setattr(completion, "CACHE_FILE", tmp_path / "none")
    assert completion.complete_course("") == []
    assert not list(tmp_path.iterdir())


def test_version():
    result = CliRunner().invoke(cli.app, ["--version"])
    assert result.exit_code == 0 and result.output.startswith("moodl ")


def test_unexpected_error_hides_details(monkeypatch):
    def broken():
        raise RuntimeError("private detail")

    monkeypatch.setattr(cli, "_service", broken)
    result = CliRunner().invoke(cli.app, ["courses"])
    assert result.exit_code == 1
    assert "RuntimeError" in result.output and "private" not in result.output
    monkeypatch.setenv("MOODL_DEBUG", "1")
    assert isinstance(CliRunner().invoke(cli.app, ["courses"]).exception, RuntimeError)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('sync_folder = "x"', "Unknown setting"),
        ("sync_dir = 3", "text in quotes"),
        ('sync_dir = ""', "text in quotes"),
        ("sync_dir = ~/x", "Could not read"),
    ],
)
def test_config_mistakes_are_explained(tmp_path, text, message):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(MoodlError, match=message):
        load_config(path)


def test_advice_matches_the_problem():
    assert "busy or down" in str(HttpStatusError(503))
    assert "access" in str(HttpStatusError(403))
    assert "isn't installed" in _explain("Chromium distribution 'chrome' is not found at /x")
    assert "secret" not in _explain("net::ERR_FAILED at https://x/?sesskey=secret")


def test_recognises_passkey_page():
    assert _needs_person("https://login.microsoft.com/common/fido/get?uiflavor=Web")
    assert not _needs_person("https://login.microsoftonline.com/common/oauth2/authorize")
    assert not _needs_person("https://moodle.bath.ac.uk/fido/")
