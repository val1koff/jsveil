import pytest

from conftest import run

NOISE = [
    "application/json", "/image/svg+xml", "MM/DD/YYYY", "/DD/MM/YYYY", "America/New_York", "/Europe/Moscow",
    "http://www.w3.org/2000/svg", "https://reactjs.org/docs/error-decoder.html", "https://docs.acme.test/guide/x",
    "/static/img/logo.svg", "/assets/index-4f2a.js", "./components/Button", "/home/runner/work/app/src/App.tsx",
    "/ABCDEFGHijklmnop0123456789qrstuvwxyzABC", "//", "/", "/_", "/[^/]+/", "M0/0L10/10", "_button_x1y2z_12/a",
    "https://github.com/acme/app", "/100%/x", "and/or", "/api/", "/api/v1",
]  # fmt: skip


@pytest.mark.parametrize("text", NOISE)
def test_noise_is_filtered(text: str) -> None:
    assert run(f"const x={{k:{text!r}}}").endpoints == []


@pytest.mark.parametrize(
    "text",
    [
        "/api/v2/admin/users",
        "/graphql",
        "/rest/session/current",
        "/legacy/export.php?id=1",
        "https://api.acme.test/v1/me",
    ],
)
def test_api_strings_are_kept(text: str) -> None:
    assert len(run(f"const x={{k:{text!r}}}").endpoints) == 1


def test_every_decision_is_explained() -> None:
    report = run('const x={k:"/static/logo.png"};fetch("/api/a/b")')
    assert report.filtered[0].reasons == ["+20 bare string", "-80 static asset or source file"]
    assert report.endpoints[0].reasons[0] == "+60 passed to an HTTP client"


def test_third_party_requests_are_separate() -> None:
    report = run(
        'fetch("https://api.stripe.com/v1/tokens");fetch("https://eu.acme.test/v1/me");fetch("https://other.test/v1/me")'
    )
    assert [e.origin for e in report.endpoints] == ["https://eu.acme.test"]
    assert {e.origin for e in report.third_party} == {"https://api.stripe.com", "https://other.test"}
    assert any("other.test" in w and "stripe" not in w for w in report.warnings)


def test_tags() -> None:
    report = run('fetch("/api/admin/x");fetch("/api/login?redirect_uri="+u)')
    assert [e.tags for e in report.endpoints] == [["admin"], ["url-parameter"]]


@pytest.mark.parametrize(
    ("code", "path"),
    [
        ('fetch("/message/send",{method:"POST"})', "/message/send"),
        ('fetch("/video/upload",{method:"POST"})', "/video/upload"),
        ("fetch(`/image/${imageId}`)", "/image/{imageId}"),
        ('fetch("/model/gpt-4")', "/model/gpt-4"),
        ('fetch("/application/settings")', "/application/settings"),
        ('fetch("/dms")', "/dms"),  # also spells a date format
        ('axios.get("/US/Orders")', "/US/Orders"),  # also spells a time zone
    ],
)
def test_requests_that_look_like_noise(code: str, path: str) -> None:
    assert [e.path for e in run(code).endpoints] == [path]


def test_socket_io_is_part_of_the_surface() -> None:
    (e,) = run('const o={path:"/socket.io"}').endpoints
    assert e.tags == ["websocket"]
