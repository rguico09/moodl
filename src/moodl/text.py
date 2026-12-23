"""Cleaning of text that comes from Moodle."""

import html
import unicodedata


def clean_text(value: object) -> str:
    """Decode HTML entities, drop terminal control characters and tidy whitespace."""
    text = " ".join(html.unescape(str(value or "")).split())
    return "".join(c for c in text if unicodedata.category(c) != "Cc")
