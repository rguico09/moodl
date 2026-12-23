"""Authenticated HTTP access to Moodle."""

import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Self
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from . import __version__
from .config import Config
from .errors import AjaxError, HttpStatusError, MoodlError, OfflineError, SessionExpired
from .text import clean_text

RETRY_STATUSES = {429, 502, 503, 504}
MAX_ATTEMPTS = 3
MAX_REDIRECTS = 5
MAX_RETRY_WAIT = 30.0
# Bath keeps uploaded files in Amazon S3, named by their SHA-1.
STORAGE_HOST = re.compile(r"[a-z0-9.-]+\.s3[.-][a-z0-9-]+\.amazonaws\.com")
SHA1 = re.compile(r"[0-9a-f]{40}")
EXPIRED_CODES = {"servicerequireslogin", "invalidsesskey", "requireloginerror"}


@dataclass(frozen=True)
class SessionCookie:
    name: str
    value: str

    def __repr__(self) -> str:
        return f"SessionCookie(name={self.name!r}, value=<hidden>)"


@dataclass(frozen=True)
class RemoteFile:
    url: httpx.URL  # Its address on Moodle.
    storage_url: httpx.URL | None = field(default=None, repr=False)  # Signed, so secret.
    sha1: str | None = None  # Known before downloading only when kept in external storage.

    @property
    def name(self) -> str:
        return self.url.path.rsplit("/", 1)[-1]


class MoodleClient:
    def __init__(
        self, config: Config, cookie: SessionCookie, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._config = config
        self._origin = httpx.URL(config.base_url)
        self._sesskey: str | None = None
        self._http = httpx.Client(
            timeout=30,
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": f"moodl/{__version__}"},
        )
        self._storage = httpx.Client(timeout=60, follow_redirects=False, transport=transport)
        self._http.cookies.set(cookie.name, cookie.value, domain=config.host, path="/")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()
        self._storage.close()

    def get(self, path: str) -> httpx.Response:
        """Fetch a Moodle page, refusing to follow redirects to other sites."""
        url = self._checked_url(self._config.base_url + "/", path)
        for _ in range(MAX_REDIRECTS + 1):
            response = self._send("GET", url)
            if not response.has_redirect_location:
                return response
            url = self._checked_url(str(response.url), response.headers["location"])
            if url.path.startswith("/login/"):
                raise SessionExpired
        raise MoodlError("Moodle redirected too many times")

    def find_file(self, path: str) -> RemoteFile:
        """Work out where a file is stored, without downloading it."""
        url = self._checked_url(self._config.base_url + "/", path)
        for _ in range(MAX_REDIRECTS + 1):
            response = self._send("GET", url, stream=True)
            response.close()
            is_file = url.path.startswith("/pluginfile.php/")
            if not response.has_redirect_location:
                if not is_file:
                    raise MoodlError("This item doesn't lead straight to a file")
                return RemoteFile(url)
            target = httpx.URL(urljoin(str(url), response.headers["location"]))
            if is_file and target.scheme == "https" and STORAGE_HOST.fullmatch(target.host):
                name = target.path.rsplit("/", 1)[-1]
                return RemoteFile(url, target, name if SHA1.fullmatch(name) else None)
            url = self._checked_url(str(url), str(target))
            if url.path.startswith("/login/"):
                raise SessionExpired
        raise MoodlError("Moodle redirected too many times")

    def download(self, file: RemoteFile, output: BinaryIO) -> str:
        """Write a file to output and return its SHA-1, checking it arrived intact."""
        digest = hashlib.sha1(usedforsecurity=False)
        try:
            if file.storage_url is None:
                response = self._send("GET", file.url, stream=True)
            else:
                # A separate client, so the Moodle cookie never reaches the storage host.
                request = self._storage.build_request("GET", file.storage_url)
                response = self._storage.send(request, stream=True)
            try:
                if response.status_code != 200:
                    raise MoodlError(f"The download failed (HTTP {response.status_code})")
                for chunk in response.iter_bytes():
                    digest.update(chunk)
                    output.write(chunk)
            finally:
                response.close()
        except httpx.HTTPError as exc:
            raise OfflineError(f"The download was interrupted ({type(exc).__name__})") from None
        if file.sha1 and digest.hexdigest() != file.sha1:
            raise MoodlError("The download was damaged; try again")
        return digest.hexdigest()

    def ajax(self, method: str, args: dict[str, Any] | None = None) -> Any:
        """Call one of the read-only functions Moodle's own web pages use."""
        response = self._send(
            "POST",
            self._checked_url(self._config.base_url + "/", "lib/ajax/service.php"),
            params={"sesskey": self.sesskey, "info": method},
            json=[{"index": 0, "methodname": method, "args": args or {}}],
        )
        try:
            body = response.json()
        except ValueError as exc:
            raise MoodlError(f"Moodle sent an unreadable reply to {method}") from exc
        result = body[0] if isinstance(body, list) and body else body
        if not isinstance(result, dict):
            raise MoodlError(f"Moodle sent an unexpected reply to {method}")
        if result.get("error"):
            details = result.get("exception")
            if not isinstance(details, dict):
                details = result
            code = str(details.get("errorcode", "unknown"))
            if code in EXPIRED_CODES:
                raise SessionExpired
            raise AjaxError(method, code)
        if "data" not in result:
            raise MoodlError(f"Moodle sent an unexpected reply to {method}")
        return result["data"]

    @property
    def sesskey(self) -> str:
        if self._sesskey is None:
            self._load_dashboard()
        assert self._sesskey is not None  # noqa: S101
        return self._sesskey

    def user_name(self) -> str:
        """Check the session and return the signed-in user's display name."""
        soup = self._load_dashboard()
        if element := soup.select_one(".usermenu .userinitials[title]"):
            return clean_text(element["title"])
        if element := soup.select_one(".usermenu .usertext"):
            return clean_text(element.get_text())
        return "unknown name"

    def _load_dashboard(self) -> BeautifulSoup:
        html = self.get("my/").text
        soup = BeautifulSoup(html, "lxml")
        match = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html)
        # Moodle also issues a sesskey to visitors, so require a logout link too.
        if not match or not soup.select_one("a[href*='/login/logout.php']"):
            raise SessionExpired
        self._sesskey = match.group(1)
        return soup

    def _checked_url(self, base: str, target: str) -> httpx.URL:
        url = httpx.URL(urljoin(base, target))
        if (url.scheme, url.host, url.port) != (
            self._origin.scheme,
            self._origin.host,
            self._origin.port,
        ):
            raise MoodlError(f"Refused to follow a link away from Moodle, to {url.host}")
        return url

    def _send(
        self, method: str, url: httpx.URL, *, stream: bool = False, **kwargs: Any
    ) -> httpx.Response:
        attempt = 1
        while True:
            try:
                request = self._http.build_request(method, url, **kwargs)
                response = self._http.send(request, stream=stream)
            except httpx.HTTPError as exc:
                raise OfflineError(
                    f"Could not reach Moodle. Check your internet connection ({type(exc).__name__})"
                ) from None
            if response.status_code not in RETRY_STATUSES or attempt == MAX_ATTEMPTS:
                break
            response.close()
            time.sleep(_retry_wait(response, attempt))
            attempt += 1
        if response.status_code >= 400:
            response.close()
            raise HttpStatusError(response.status_code)
        return response


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    header = response.headers.get("retry-after", "")
    return min(float(header) if header.isdecimal() else 2.0**attempt, MAX_RETRY_WAIT)
