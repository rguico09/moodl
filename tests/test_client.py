import json

import httpx
import pytest

from moodl import client as client_module
from moodl.client import MoodleClient, SessionCookie
from moodl.config import Config, load_config
from moodl.errors import AjaxError, MoodlError, SessionExpired

SECRET = "cookie-secret"
KEY = "sess-secret"
DASHBOARD = (
    f'<script>M.cfg = {{"sesskey":"{KEY}"}};</script>'
    '<div class="usermenu"><span class="userinitials" title="Test Student">TS</span></div>'
    '<a href="https://moodle.bath.ac.uk/login/logout.php">Log out</a>'
)


def make(handler) -> MoodleClient:
    return MoodleClient(
        Config(), SessionCookie("MoodleSessiontest", SECRET), httpx.MockTransport(handler)
    )


def ajax_client(reply) -> MoodleClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/my/":
            return httpx.Response(200, text=DASHBOARD)
        assert request.url.params["sesskey"] == KEY
        assert json.loads(request.content)[0]["methodname"] == "some_method"
        return httpx.Response(200, json=reply)

    return make(handler)


def test_reads_user_name_and_sends_cookie():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["cookie"] == f"MoodleSessiontest={SECRET}"
        return httpx.Response(200, text=DASHBOARD)

    assert make(handler).user_name() == "Test Student"


def test_redirect_to_login_means_expired():
    client = make(lambda _: httpx.Response(303, headers={"location": "/login/index.php"}))
    with pytest.raises(SessionExpired):
        client.user_name()


def test_visitor_page_with_sesskey_means_expired():
    client = make(lambda _: httpx.Response(200, text='{"sesskey":"visitor"}'))
    with pytest.raises(SessionExpired):
        client.user_name()


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/x",
        "http://moodle.bath.ac.uk/x",
        "//evil.example/x",
        "https://moodle.bath.ac.uk.evil.example/x",
    ],
)
def test_never_contacts_another_origin(target):
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(302, headers={"location": target})

    with pytest.raises(MoodlError, match="away from Moodle"):
        make(handler).get("file")
    assert requested == ["https://moodle.bath.ac.uk/file"]
    with pytest.raises(MoodlError, match="away from Moodle"):
        make(handler).get(target)
    assert len(requested) == 1


def test_ajax_returns_data():
    assert ajax_client([{"error": False, "data": {"a": 1}}]).ajax("some_method") == {"a": 1}


def test_ajax_expired_session():
    reply = [{"error": True, "exception": {"errorcode": "servicerequireslogin"}}]
    with pytest.raises(SessionExpired):
        ajax_client(reply).ajax("some_method")


@pytest.mark.parametrize(
    "reply",
    [[{"error": True, "exception": {"errorcode": "nope"}}], {"error": "Bad", "errorcode": "nope"}],
)
def test_ajax_error_has_code(reply):
    with pytest.raises(AjaxError) as caught:
        ajax_client(reply).ajax("some_method")
    assert caught.value.code == "nope"


def test_retries_then_succeeds(monkeypatch):
    waits = []
    monkeypatch.setattr(client_module.time, "sleep", waits.append)
    replies = iter(
        [
            httpx.Response(503, headers={"retry-after": "999"}),
            httpx.Response(200, text="ok"),
        ]
    )
    assert make(lambda _: next(replies)).get("x").text == "ok"
    assert waits == [30.0]


def test_errors_and_repr_hide_secrets():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/my/":
            return httpx.Response(200, text=DASHBOARD)
        raise httpx.ConnectError(f"failed {request.url}")

    with pytest.raises(MoodlError) as caught:
        make(handler).ajax("some_method")
    assert KEY not in str(caught.value)
    assert SECRET not in repr(SessionCookie("n", SECRET))


def test_config(tmp_path):
    path = tmp_path / "config.toml"
    assert load_config(path) == Config()
    path.write_text('base_url = "https://moodle.example.ac.uk/"')
    assert load_config(path).host == "moodle.example.ac.uk"
    path.write_text('base_url = "http://moodle.example.ac.uk"')
    with pytest.raises(MoodlError):
        load_config(path)
