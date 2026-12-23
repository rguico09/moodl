"""Browser sign-in and session storage."""

import json
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from .client import MoodleClient, SessionCookie
from .config import PROFILE_DIR, Config
from .errors import MoodlError, SessionExpired

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page

KEYCHAIN_SERVICE = "moodl"
COOKIE_PREFIX = "MoodleSession"
LOGIN_TIMEOUT = 300
RENEW_TIMEOUT = 12


def load_cookie(config: Config) -> SessionCookie | None:
    try:
        saved = keyring.get_password(KEYCHAIN_SERVICE, config.host)
    except KeyringError as exc:
        raise MoodlError("Could not read the session from Keychain") from exc
    if not saved:
        return None
    try:
        data = json.loads(saved)
        return SessionCookie(data["name"], data["value"])
    except (ValueError, KeyError, TypeError):
        return None


def save_cookie(config: Config, cookie: SessionCookie) -> None:
    value = json.dumps({"name": cookie.name, "value": cookie.value})
    try:
        keyring.set_password(KEYCHAIN_SERVICE, config.host, value)
    except KeyringError as exc:
        raise MoodlError("Could not save the session to Keychain") from exc


def sign_out(config: Config, profile: Path = PROFILE_DIR) -> None:
    """Remove everything moodl stored locally, trying both places even if one fails."""
    try:
        if profile.exists():
            shutil.rmtree(profile)
    except OSError as exc:
        raise MoodlError(f"Could not remove {profile}; delete it yourself") from exc
    finally:
        _delete_cookie(config)


def _delete_cookie(config: Config) -> None:
    try:
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, config.host)
        except PasswordDeleteError:
            # Raised both when nothing was saved and when macOS refused, so check which it was.
            if keyring.get_password(KEYCHAIN_SERVICE, config.host) is not None:
                raise
    except KeyringError as exc:
        raise MoodlError(
            "Could not remove the session from Keychain, so it may still be saved. "
            f"Delete '{KEYCHAIN_SERVICE}' in Keychain Access"
        ) from exc


def sign_in(config: Config, *, visible: bool = True, profile: Path = PROFILE_DIR) -> None:
    """Sign in through Chrome and save only the Moodle session cookie.

    With visible=False this succeeds only if Microsoft still remembers the user.
    """
    # Imported here because it is slow to load and most commands don't need it.
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    profile.mkdir(parents=True, exist_ok=True)
    profile.chmod(0o700)
    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                profile,
                channel="chrome",
                headless=not visible,
                no_viewport=True,
                # Otherwise Chrome doesn't protect the saved Microsoft sign-in with Keychain.
                ignore_default_args=["--use-mock-keychain"],
            )
            try:
                cookie = _wait_for_session(context, config, visible=visible)
            finally:
                context.close()
    except PlaywrightError as exc:
        raise MoodlError(_explain(str(exc))) from exc
    save_cookie(config, cookie)


def open_client(config: Config) -> MoodleClient:
    """Return a client with a working session, renewing it silently if possible."""
    cookie = load_cookie(config)
    if cookie is None:
        raise SessionExpired
    client = MoodleClient(config, cookie)
    try:
        client.user_name()
        return client
    except SessionExpired:
        client.__exit__()
    except BaseException:
        client.__exit__()
        raise
    try:
        sign_in(config, visible=False)
    except MoodlError:
        raise SessionExpired from None
    cookie = load_cookie(config)
    if cookie is None:
        raise SessionExpired
    return MoodleClient(config, cookie)


def _wait_for_session(context: "BrowserContext", config: Config, *, visible: bool) -> SessionCookie:
    page = context.pages[0] if context.pages else context.new_page()
    page.goto(f"{config.base_url}/login/index.php")
    if not _signed_in(page, config):
        button = page.locator("a[href*='/auth/oauth2/login.php']").first
        if button.count():
            button.click(no_wait_after=True)

    deadline = time.monotonic() + (LOGIN_TIMEOUT if visible else RENEW_TIMEOUT)
    while time.monotonic() < deadline:
        if any(_signed_in(candidate, config) for candidate in context.pages):
            for cookie in context.cookies(config.base_url):
                name, value = cookie.get("name", ""), cookie.get("value", "")
                if name.startswith(COOKIE_PREFIX) and value:
                    return SessionCookie(name, value)
        if not context.pages:
            raise MoodlError("The sign-in window was closed before you finished")
        if not visible and any(_needs_person(candidate.url) for candidate in context.pages):
            raise MoodlError("Microsoft needs you to confirm it's you")
        context.pages[0].wait_for_timeout(500)
    raise MoodlError("Sign-in timed out")


def _signed_in(page: "Page", config: Config) -> bool:
    from playwright.sync_api import Error as PlaywrightError

    if not page.url.startswith(config.base_url + "/"):
        return False
    try:
        return page.locator("a[href*='/login/logout.php']").count() > 0
    except PlaywrightError:
        return False  # The page is mid-navigation; the caller polls again.


def _needs_person(url: str) -> bool:
    """Whether Microsoft is asking for a passkey, which only the user can provide."""
    parts = urlsplit(url)
    return parts.hostname == "login.microsoft.com" and "/fido/" in parts.path


def _explain(problem: str) -> str:
    """Turn a browser error into advice. The original can contain private addresses."""
    if "is not found at" in problem or "Executable doesn't exist" in problem:
        return "Google Chrome isn't installed. Get it from https://www.google.com/chrome"
    if "ProcessSingleton" in problem or "existing browser session" in problem:
        return "Another moodl sign-in window is already open. Finish or close it first"
    if "net::ERR_" in problem:
        return "Chrome could not reach Moodle. Check your internet connection"
    return "The sign-in window closed before you finished. Run: moodl login"
