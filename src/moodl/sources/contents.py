"""Sections and items within a course."""

import json
from typing import Any

from bs4 import BeautifulSoup

from ..client import MoodleClient
from ..models import Item, Section
from ..text import clean_text

HIDDEN_KINDS = {"label", "subsection"}  # Loose text, and containers handled separately.


def fetch_contents(client: MoodleClient, course_id: int) -> list[Section]:
    state = json.loads(client.ajax("core_courseformat_get_state", {"courseid": course_id}))
    sections = {str(s["id"]): s for s in state["section"]}
    modules = {str(m["id"]): m for m in state["cm"]}
    result: list[Section] = []
    count = 0

    def add(section: dict[str, Any], parents: list[str]) -> None:
        nonlocal count
        path = [*parents, clean_text(section["title"]) or "Untitled"]
        entry = Section(path=path, items=[])
        result.append(entry)
        for module_id in section["cmlist"]:
            module = modules.get(str(module_id))
            if module is None:
                continue
            child = sections.get(str(module.get("delegatesectionid")))
            if child is not None and not parents:
                add(child, path)
            if module["module"] in HIDDEN_KINDS:
                continue
            count += 1
            entry.items.append(
                Item(
                    number=count,
                    id=int(module["id"]),
                    name=clean_text(module["name"]) or "Untitled",
                    kind=module["module"],
                    url=module.get("url") or None,
                    available=bool(module.get("uservisible", True)),
                    incomplete=module.get("completionstate") == 0,
                )
            )

    for section_id in state["course"]["sectionlist"]:
        section = sections.get(str(section_id))
        if section and not section.get("component"):
            add(section, [])
    return result


def fetch_folder_links(client: MoodleClient, item: Item) -> list[str]:
    """Return the address of every file in a Moodle folder."""
    soup = BeautifulSoup(client.get(item.url or "").text, "lxml")
    links = soup.select("a[href*='/pluginfile.php/'][href*='/mod_folder/content/']")
    return list(dict.fromkeys(str(link["href"]) for link in links))
