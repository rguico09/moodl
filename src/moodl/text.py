"""Cleaning of text that comes from Moodle."""

import html
import unicodedata

from bs4 import BeautifulSoup


def clean_text(value: object) -> str:
    """Decode HTML entities, drop terminal control characters and tidy whitespace."""
    text = " ".join(html.unescape(str(value or "")).split())
    return "".join(c for c in text if unicodedata.category(c) != "Cc")


def html_to_text(source: str) -> str:
    """Turn formatted Moodle text into plain paragraphs and bullet points."""
    soup = BeautifulSoup(source, "lxml")
    for element in soup(["script", "style"]):
        element.decompose()
    for node in soup.find_all(string=True):
        node.replace_with(" ".join(node.split("\n")))  # Line breaks in HTML source mean nothing.
    for link in soup.select("a[href]"):
        href, label = str(link["href"]), link.get_text(strip=True)
        if href.startswith(("http://", "https://")) and href != label:
            link.append(f" ({href})")
    for item in soup("li"):
        item.insert(0, "\n- ")
    for element in soup(["br", "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "ul", "ol"]):
        element.insert_before("\n")
        element.insert_after("\n")
    for cell in soup(["td", "th"]):
        cell.append(" ")
    lines = (" ".join(line.split()) for line in soup.get_text().split("\n"))
    # The parser has already decoded entities, so only control characters are left to remove.
    clean = ("".join(c for c in line if unicodedata.category(c) != "Cc") for line in lines)
    result: list[str] = []
    for line in filter(None, clean):
        if result and result[-1] == "-":
            result[-1] = f"- {line}"  # The bullet's text began in a paragraph of its own.
        else:
            result.append(line)
    return "\n".join(line for line in result if line != "-")
