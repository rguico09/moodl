"""Browser sign-in and session storage."""

import json
import shutil
import time
from pathlib import Path

import keyring
from keyring.errors import KeyringError, PasswordDeleteError
from playwright.sync_api import BrowserContext, Page, sync_playwright
from playwright.sync_api import Error as PlaywrightError

from .client import MoodleClient, SessionCookie
from .config import PROFILE_DIR, Config
from .errors import MoodlError, SessionExpired

KEYCHAIN_SERVICE = "moodl"
COOKIE_PREFIX = "MoodleSession"
LOGIN_TIMEOUT = 300
RENEW_TIMEOUT = 25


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
    """Remove everything moodl stored locally."""
    try:
        keyring.delete_password(KEYCHAIN_SERVICE, config.host)
    except PasswordDeleteError:
        pass  # Nothing was saved.
    except KeyringError as exc:
        raise MoodlError("Could not remove the session from Keychain") from exc
    if profile.exists():
        try:
            shutil.rmtree(profile)
        except OSError as exc:
            raise MoodlError(f"Could not remove {profile}; delete it yourself") from exc


def sign_in(config: Config, *, visible: bool = True, profile: Path = PROFILE_DIR) -> None:
    """Sign in through Chrome and save only the Moodle session cookie.

    With visible=False this succeeds only if Microsoft still remembers the user.
    """
    profile.mkdir(parents=True, exist_ok=True)
    profile.chmod(0o700)
    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                profile, channel="chrome", headless=not visible, no_viewport=True
            )
            try:
                cookie = _wait_for_session(
                    context, config, LOGIN_TIMEOUT if visible else RENEW_TIMEOUT
                )
            finally:
                context.close()
    except PlaywrightError as exc:
        reason = "is Google Chrome installed, and is another moodl login open?"
        raise MoodlError(f"The sign-in window closed or could not open ({reason})") from exc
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


def _wait_for_session(context: BrowserContext, config: Config, timeout: int) -> SessionCookie:
    page = context.pages[0] if context.pages else context.new_page()
    page.goto(f"{config.base_url}/login/index.php")
    if not _signed_in(page, config):
        button = page.locator("a[href*='/auth/oauth2/login.php']").first
        if button.count():
            button.click(no_wait_after=True)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(_signed_in(candidate, config) for candidate in context.pages):
            for cookie in context.cookies(config.base_url):
                name, value = cookie.get("name", ""), cookie.get("value", "")
                if name.startswith(COOKIE_PREFIX) and value:
                    return SessionCookie(name, value)
        if not context.pages:
            raise MoodlError("The sign-in window was closed before you finished")
        context.pages[0].wait_for_timeout(500)
    raise MoodlError("Sign-in timed out")


def _signed_in(page: Page, config: Config) -> bool:
    if not page.url.startswith(config.base_url + "/"):
        return False
    try:
        return page.locator("a[href*='/login/logout.php']").count() > 0
    except PlaywrightError:
        return False  # The page is mid-navigation; the caller polls again.
