import json
from datetime import UTC, datetime

import httpx
import pytest
from rich.console import Console

from moodl import render
from moodl.cache import Cache
from moodl.client import MoodleClient, SessionCookie
from moodl.config import Config
from moodl.errors import AjaxError, MoodlError
from moodl.models import Course, GradeReport
from moodl.service import Service
from moodl.sources.grades import fetch_grades
from moodl.text import html_to_text

BASE = "https://moodle.bath.ac.uk"
COURSE = Course(id=1, code="CM12345", name="Maths", url=f"{BASE}/course/view.php?id=1")


def grade_row(name, grade, feedback="", kind="item"):
    return f"""<tr><th class="level2 {kind} column-itemname">
    <span title="Assignment">Assignment</span>
    <div class="rowtitle">
    <a class="gradeitemheader" href="{BASE}/mod/assign/view.php?id=5">{name}</a>
    </div></th><td class="column-weight">-</td><td class="column-grade">{grade}</td>
    <td class="column-range">0–100</td><td class="column-percentage">65.00 %</td>
    <td class="column-feedback">{feedback}</td></tr>"""


GRADES = f"""<table class="user-grade"><tbody>
<tr><th class="category column-itemname">CM12345</th></tr><tr class="spacer"><td></td></tr>
{grade_row("CW1 &amp; report", "65.00", "<p>Good\nwork</p><ul><li>Cite <b>more</b></li></ul>")}
{grade_row("CW2", '- <div class="action-menu">Actions <a href="#">Grade analysis</a></div>')}
{grade_row("Quiz", "Merit")}
{grade_row("Course total", "-", kind="baggt")}
</tbody></table>"""


def discussion(id, title, timestamp):
    return f"""<tr data-region="discussion-list-item" data-discussionid="{id}">
    <th class="topic"><a href="{BASE}/mod/forum/discuss.php?d={id}">{title}</a></th>
    <td class="author"><div class="author-info"><div>Dr Example</div>
    <div><time data-timestamp="{timestamp}">x</time></div></div></td>
    <td><time data-timestamp="1">last reply</time></td></tr>"""


def forum(kind, *rows):
    return f'<body class="forumtype-{kind}"><table>{"".join(rows)}</table></body>'


FORUMS = {
    "10": forum("news", discussion(100, "Old", 1000), discussion(101, "New &amp; big", 3000)),
    "11": forum("general", discussion(102, "Student question", 4000)),
}


def notification(id, component="mod_assign", read=False):
    return {
        "id": id,
        "component": component,
        "read": read,
        "subject": f"N{id}",
        "timecreated": 2000,
        "contexturl": None,
    }


AJAX = {
    "message_popup_get_popup_notifications": {
        "notifications": [notification(1), notification(2, "mod_forum"), notification(3, read=True)]
    },
    "core_courseformat_get_state": json.dumps(
        {
            "course": {"sectionlist": ["1"]},
            "section": [{"id": "1", "title": "Top", "cmlist": ["10", "11"]}],
            "cm": [
                {
                    "id": i,
                    "module": "forum",
                    "name": "Module news",
                    "url": f"{BASE}/mod/forum/view.php?id={i}",
                }
                for i in ("10", "11")
            ],
        }
    ),
    "core_course_get_enrolled_courses_by_timeline_classification": {
        "courses": [{"id": 1, "shortname": "CM12345", "fullname": "Maths", "viewurl": COURSE.url}]
    },
    "mod_forum_get_discussion_posts": {
        "posts": [
            {
                "subject": "Hello",
                "author": {"fullname": "Dr Example"},
                "timecreated": 1000,
                "message": "<p>Room <a href='https://x.example/map'>map</a></p>",
                "attachments": [{"filename": "map.pdf"}],
                "urls": {"view": BASE},
            }
        ]
    },
}


def handle(request: httpx.Request) -> httpx.Response:
    path, params = request.url.path, request.url.params
    if path == "/my/":
        return httpx.Response(200, text='"sesskey":"k" <a href="/login/logout.php">x</a>')
    if path == "/lib/ajax/service.php":
        method = json.loads(request.content)[0]["methodname"]
        return httpx.Response(200, json=[{"error": False, "data": AJAX[method]}])
    if path == "/mod/forum/view.php":
        return httpx.Response(200, text=FORUMS[params["id"]])
    assert path == "/grade/report/user/index.php"
    pages = {"1": GRADES, "2": "<p>Nothing here</p>"}
    return (
        httpx.Response(200, text=pages[params["id"]])
        if params["id"] in pages
        else (httpx.Response(404 if params["id"] == "3" else 500))
    )


def connect(_: Config = Config()) -> MoodleClient:  # noqa: B008
    return MoodleClient(Config(), SessionCookie("MoodleSession", "s"), httpx.MockTransport(handle))


@pytest.fixture
def service(tmp_path):
    connections = []

    def counted(config):
        connections.append(1)
        return connect(config)

    result = Service(Config(), Cache(tmp_path / "cache"), counted)
    result.connections = connections  # type: ignore[attr-defined]
    return result


def shown(function, *args, **kwargs) -> str:
    console = Console(width=200, record=True, quiet=False, file=open("/dev/null", "w"))  # noqa: SIM115
    function(console, *args, **kwargs)
    return console.export_text()


def test_reads_grades():
    with connect() as client:
        report = fetch_grades(client, COURSE)
    assert [(g.name, g.grade, g.is_total) for g in report.grades] == [
        ("CW1 & report", "65.00", False),
        ("CW2", None, False),
        ("Quiz", "Merit", False),
        ("Course total", None, True),
    ]
    assert report.grades[0].feedback == "Good work\n- Cite more"
    assert report.grades[0].weight is None


@pytest.mark.parametrize("id", [2, 3])
def test_course_without_grade_report(id):
    with connect() as client:
        assert not fetch_grades(client, COURSE.model_copy(update={"id": id})).available


def test_retries_when_table_is_missing(service, monkeypatch):
    pages = iter(["<p>Nothing here</p>", GRADES])
    with connect() as client:
        monkeypatch.setattr(client, "get", lambda _: httpx.Response(200, text=next(pages)))
        assert len(fetch_grades(client, COURSE).grades) == 4


def test_missing_report_is_always_mentioned():
    report = GradeReport(course="CM12345", available=False, grades=[])
    text = shown(render.print_grades, [report], show_all=False, full_feedback=False)
    assert "CM12345: no grade report found" in text


def test_server_error_is_not_mistaken_for_no_grades():
    with connect() as client, pytest.raises(MoodlError, match="500"):
        fetch_grades(client, COURSE.model_copy(update={"id": 4}))


def test_grades_display(service):
    reports = service.grades().items
    brief = shown(render.print_grades, reports, show_all=False, full_feedback=False)
    assert "has feedback" in brief and "Good work" not in brief
    assert "CW2" not in brief and "2 not graded yet" in brief
    full = shown(render.print_grades, reports, show_all=True, full_feedback=True)
    assert "Good work" in full and "CW2  not graded" in full


def test_news_uses_forum_type_and_one_connection(service):
    items = service.news().items
    assert [(i.kind, i.title) for i in items] == [
        ("announcement", "New & big"),
        ("announcement", "Old"),
        ("notification", "N1"),
    ]
    assert items[0].when == datetime.fromtimestamp(3000, UTC)
    assert items[0].author == "Dr Example"
    assert len(service.connections) == 2  # One for the course list, one for everything else.
    text = shown(render.print_news, items, 1)
    assert "and 1 more" in text and "N1" in text


def test_course_news_leaves_out_notifications(service):
    assert {i.kind for i in service.news(COURSE).items} == {"announcement"}


def test_reads_post(service):
    text = shown(render.print_posts, service.posts(100).items)
    assert "Room map (https://x.example/map)" in text
    assert "Attached: map.pdf" in text


def test_unknown_announcement_is_explained(service, monkeypatch):
    def refuse(_, method, args):
        raise AjaxError(method, "invalidrecord")

    monkeypatch.setattr(MoodleClient, "ajax", refuse)
    with pytest.raises(MoodlError, match="Check the ID with: moodl news"):
        service.posts(1)


def test_html_to_text():
    source = "<script>x()</script>a<br>b &lt;tag&gt;\x1b[31m<ul><li><p>one</p></li><li></li></ul>"
    assert html_to_text(source) == "a\nb <tag>[31m\n- one"
