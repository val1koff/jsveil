import base64
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import Server
from jsveil import discover
from jsveil.fetch import Crawler, FetchError, FetchOptions, collect_local


def test_requests_stay_in_scope(make_server: Callable[[], Server]) -> None:
    """Neither a script tag nor a redirect may take the crawler, or its credentials, to another host."""
    app, other = make_server(), make_server()
    port = other.url.rsplit(":", 1)[1]
    elsewhere = f"http://localhost:{port}"  # another host name for the same machine
    app.add("/", f'<script src="/own.js"></script><script src="{elsewhere}/lib.js"></script>', "text/html")
    app.add("/own.js", "", status=302, Location=f"{elsewhere}/moved.js")
    other.add("/moved.js", "1")
    other.add("/lib.js", "1")
    warnings = Crawler(app.url, FetchOptions(headers={"Cookie": "session=1"})).run().warnings
    assert [r.headers.get("Cookie") for r in app.log] == ["session=1"] * 2
    assert other.log == []
    assert any("skipped" in w and "localhost" in w for w in warnings)
    Crawler(app.url, FetchOptions(scope=["localhost"])).run()
    assert {r.path for r in other.log} == {"/moved.js", "/lib.js"}


def test_login_redirect_does_not_move_the_scope(make_server: Callable[[], Server]) -> None:
    """An expired session sends the start page to an identity provider. Its scripts are not the target's."""
    app, sso = make_server(), make_server()
    login = f"http://localhost:{sso.url.rsplit(':', 1)[1]}/login"
    app.add("/", "", status=302, Location=login)
    with pytest.raises(FetchError, match=r"redirects to localhost.*--scope localhost"):
        Crawler(app.url + "/", FetchOptions(headers={"Authorization": "Bearer x"})).run()
    assert sso.log == []


def test_source_maps_in_every_place(server: Server) -> None:
    def source_map(name: str) -> str:
        return json.dumps({"version": 3, "sources": [name], "sourcesContent": [f'fetch("/api/{name}")']})

    inline = base64.b64encode(source_map("inline.ts").encode()).decode()
    sections = {"version": 3, "sections": [{"map": json.loads(source_map("part.ts"))}, {"url": "x"}]}
    server.add("/", "".join(f'<script src="/{n}.js"></script>' for n in ("a", "b", "c", "d")), "text/html")
    server.add("/a.js", f"1\n//# sourceMappingURL=data:application/json;base64,{inline}")
    server.add("/b.js", "1\n//# sourceMappingURL=b.map")
    server.add("/b.map", json.dumps(sections), "application/json")
    server.add("/c.js", "1", SourceMap="/header.map")
    server.add("/header.map", source_map("header.ts"), "application/json")
    server.add("/d.js", "1")
    server.add("/d.js.map", source_map("probed.ts"), "application/json")
    files = Crawler(server.url + "/", FetchOptions(probe_maps=True)).run().files
    originals = {f.name for f in files if f.origin == "sourcemap"}
    assert originals == {f"source://{n}.ts" for n in ("inline", "part", "header", "probed")}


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
    (tmp_path / "huge.js").write_text("1" * 99)
    collected = collect_local(tmp_path, max_bytes=50)
    assert [f.name for f in collected.files] == ["app.js"]
    assert any("huge.js" in w for w in collected.warnings)
