"""User configuration and file locations."""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .errors import MoodlError

CONFIG_FILE = Path.home() / ".config" / "moodl" / "config.toml"
DATA_DIR = Path.home() / ".local" / "share" / "moodl"
PROFILE_DIR = DATA_DIR / "chrome-profile"
CACHE_FILE = DATA_DIR / "cache.sqlite3"
DEFAULT_BASE_URL = "https://moodle.bath.ac.uk"


@dataclass(frozen=True)
class Config:
    base_url: str = DEFAULT_BASE_URL
    sync_dir: Path = Path.home() / "Moodle"

    def __post_init__(self) -> None:
        parts = urlsplit(self.base_url)
        if parts.scheme != "https" or not parts.hostname or parts.path or parts.query:
            raise MoodlError("base_url must look like https://moodle.example.ac.uk")

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or ""


def load_config(path: Path = CONFIG_FILE) -> Config:
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise MoodlError(f"Could not read {path}: {exc}") from exc
    if unknown := sorted(data.keys() - {"base_url", "sync_dir"}):
        raise MoodlError(
            f"Unknown setting in {path}: {', '.join(unknown)}. Use base_url or sync_dir"
        )
    for name, value in data.items():
        if not isinstance(value, str) or not value.strip():
            raise MoodlError(f'{name} in {path} must be text in quotes, like {name} = "..."')
    return Config(
        base_url=str(data.get("base_url", DEFAULT_BASE_URL)).rstrip("/"),
        sync_dir=Path(str(data.get("sync_dir", "~/Moodle"))).expanduser().absolute(),
    )
