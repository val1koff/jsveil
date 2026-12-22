from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import Server
from jsveil import discover
from jsveil.fetch import Crawler, FetchError, FetchOptions, collect_local


def test_credentials_stay_on_the_target(make_server: Callable[[], Server], monkeypatch: pytest.MonkeyPatch) -> None:
    """Custom headers must survive neither a cross-site script nor a cross-site redirect."""
    app, other = make_server(), make_server()
    port = other.url.rsplit(":", 1)[1]
    elsewhere = f"http://localhost:{port}"  # another host name for the same machine
    app.add("/", f'<script src="/own.js"></script><script src="{elsewhere}/lib.js"></script>', "text/html")
    app.add("/own.js", "", status=302, Location=f"{elsewhere}/moved.js")
    other.add("/moved.js", "1")
    other.add("/lib.js", "1")
    Crawler(app.url, FetchOptions(headers={"Cookie": "session=1"})).run()
    assert all(r.headers.get("Cookie") == "session=1" for r in app.log)
    assert [r.path for r in other.log] == ["/moved.js"]  # lib.js is out of scope and never requested
    assert all("Cookie" not in r.headers for r in other.log)


def test_out_of_scope_hosts_are_reported(server: Server) -> None:
    server.add("/", '<script src="https://static.acme-cdn.test/app.js"></script>', "text/html")
    warnings = Crawler(server.url, FetchOptions()).run().warnings
    assert any("static.acme-cdn.test" in w for w in warnings)


def test_spa_fallback_is_not_javascript(server: Server) -> None:
    page = '<!doctype html><script>fetch("/api/inline/x")</script><script src="/gone.js"></script>'
    server.fallback = lambda _: (200, {"Content-Type": "text/html"}, page)
    collected = Crawler(server.url, FetchOptions()).run()
    assert [f.origin for f in collected.files] == ["inline"]
    assert any("could not be fetched" in w for w in collected.warnings)


def test_limits(server: Server) -> None:
    server.add("/", "".join(f'<script src="/{i}.js"></script>' for i in range(9)), "text/html")
    for i in range(9):
        server.add(f"/{i}.js", "x" * (5000 if i == 0 else 5))
    collected = Crawler(server.url, FetchOptions(max_files=4, max_bytes=2000)).run()
    assert len(collected.files) == 3  # one of the four was too large
    assert any("Stopped after 4" in w for w in collected.warnings)


def test_unreachable_target() -> None:
    with pytest.raises(FetchError):
        Crawler("http://127.0.0.1:9", FetchOptions(timeout=2)).run()


def test_redirect_loop(server: Server) -> None:
    server.add("/", "", status=302, Location="/")
    with pytest.raises(FetchError, match="too many redirects"):
        Crawler(server.url + "/", FetchOptions()).run()


@pytest.mark.parametrize(
    ("url", "code", "expected"),
    [
        ("https://a.test/assets/i.js", 'import("./x-1.js")', "https://a.test/assets/x-1.js"),
        ("https://a.test/assets/i.js", '["assets/x-1.js"]', "https://a.test/assets/x-1.js"),
        ("https://a.test/sub/assets/i.js", '["assets/x-1.js"]', "https://a.test/sub/assets/x-1.js"),
        ("https://a.test/_next/static/b/_m.js", '["static/chunks/p.js"]', "https://a.test/_next/static/chunks/p.js"),
        ("https://a.test/js/i.js", 'import"/js/y.mjs"', "https://a.test/js/y.mjs"),
    ],
)
def test_script_references(url: str, code: str, expected: str) -> None:
    assert discover.from_script(code, url) == [expected]


def test_html_parsing() -> None:
    links, inline = discover.from_html(
        '<base href="/app/"><link rel="modulepreload" href="p.js"><script src="m.js"></script>'
        '<script type="application/ld+json">{"a":1}</script><script>let a</script>',
        "https://a.test/x/y",
    )
    assert links == ["https://a.test/app/p.js", "https://a.test/app/m.js"]
    assert [f.text for f in inline] == ["let a"]


def test_local_directory(tmp_path: Path) -> None:
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("1")
    (tmp_path / "types.d.ts").write_text("1")
    (tmp_path / "app.js").write_text("1")
    assert [f.name for f in collect_local(tmp_path).files] == ["app.js"]
