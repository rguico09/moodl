from unittest.mock import MagicMock

import playwright.sync_api
import pytest
from keyring.errors import KeyringLocked, PasswordDeleteError

from moodl import auth
from moodl.client import SessionCookie
from moodl.config import Config
from moodl.errors import MoodlError


@pytest.fixture
def keychain(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr(auth, "keyring", fake)
    return fake


@pytest.fixture
def profile(tmp_path):
    folder = tmp_path / "chrome-profile"
    folder.mkdir()
    (folder / "Cookies").touch()
    return folder


def test_sign_out_removes_everything(keychain, profile):
    auth.sign_out(Config(), profile)
    keychain.delete_password.assert_called_once_with("moodl", "moodle.bath.ac.uk")
    assert not profile.exists()


def test_sign_out_when_nothing_is_saved(keychain, tmp_path):
    keychain.delete_password.side_effect = PasswordDeleteError
    keychain.get_password.return_value = None
    auth.sign_out(Config(), tmp_path / "none")


@pytest.mark.parametrize("check", [{"return_value": "saved"}, {"side_effect": KeyringLocked}])
def test_sign_out_reports_a_session_left_behind(keychain, profile, check):
    keychain.delete_password.side_effect = PasswordDeleteError
    keychain.get_password.configure_mock(**check)
    with pytest.raises(MoodlError, match="may still be saved"):
        auth.sign_out(Config(), profile)
    assert not profile.exists()


def test_sign_out_clears_keychain_if_profile_removal_fails(keychain, profile, monkeypatch):
    monkeypatch.setattr(auth.shutil, "rmtree", MagicMock(side_effect=PermissionError))
    with pytest.raises(MoodlError, match="delete it yourself"):
        auth.sign_out(Config(), profile)
    keychain.delete_password.assert_called_once()


def test_chrome_uses_the_real_keychain(keychain, profile, monkeypatch):
    playwright_mock = MagicMock()
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", playwright_mock)
    monkeypatch.setattr(auth, "_wait_for_session", lambda *_, **__: SessionCookie("name", "value"))
    auth.sign_in(Config(), profile=profile)
    launch = playwright_mock().__enter__().chromium.launch_persistent_context
    assert "--use-mock-keychain" in launch.call_args.kwargs["ignore_default_args"]
