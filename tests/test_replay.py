"""What leaves the machine during replay, and what must not."""

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import Server
from jsveil import replay
from jsveil.cli import main


@pytest.fixture
def scan(tmp_path: Path) -> Callable[..., Path]:
    def run(code: str, *options: str) -> Path:
        (tmp_path / "a.js").write_text(code)
        assert main(["scan", str(tmp_path / "a.js"), "-o", str(tmp_path / "out"), *options]) == 0
        return tmp_path / "out" / "report.json"

    return run


def test_hosts_found_in_local_files_are_not_contacted(scan: Callable[..., Path], server: Server) -> None:
    code = 'fetch("http://api.partner-bank.test/v1/accounts");fetch("http://api.acme.test/v1/me")'
    path = scan(code)
    assert (path.parent / "urls.txt").read_text().strip() == ""
    main(["replay", str(path), "--proxy", server.url, "--delay", "0"])
    assert server.log == []
    main(["replay", str(scan(code, "--scope", "api.acme.test")), "--proxy", server.url, "--delay", "0"])
    assert [r.path for r in server.log] == ["http://api.acme.test/v1/me"]


def test_scope_is_checked_again(scan: Callable[..., Path], server: Server) -> None:
    """A report written by an older version, or edited by hand, cannot widen the scope."""
    path = scan('fetch("/api/a/b")', "--base-url", "http://app.acme.test")
    raw = json.loads(path.read_text())
    raw["endpoints"].append({**raw["endpoints"][0], "origin": "http://api.partner-bank.test"})
    del raw["scope"], raw["strict_scope"]
    path.write_text(json.dumps(raw))
    main(["replay", str(path), "--proxy", server.url, "--delay", "0", "-H", "Cookie: a=b"])
    assert [r.path for r in server.log] == ["http://app.acme.test/api/a/b"]


def test_strict_scope_survives_the_report(scan: Callable[..., Path]) -> None:
    code = 'fetch("/api/a/b");fetch("https://prod.acme.test/v1/me")'
    base = ("--base-url", "http://staging.acme.test")
    assert len(list(replay.plan(replay.load(scan(code, *base).read_text())))) == 2
    strict = replay.load(scan(code, *base, "--strict-scope").read_text())
    assert [r.url for r in replay.plan(strict)] == ["http://staging.acme.test/api/a/b"]


def test_streams_do_not_hang(scan: Callable[..., Path], server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    """EventSource is never opened. An endless answer to a normal request is cut off."""
    monkeypatch.setattr(replay, "_MAX_BODY", 1000)
    server.fallback = lambda _: (200, {}, "x" * 5_000_000)
    path = scan('new EventSource("/api/live/feed");fetch("/api/big/file")', "--base-url", server.url)
    started = time.monotonic()
    assert main(["replay", str(path), "--no-proxy", "--delay", "0"]) == 0
    assert time.monotonic() - started < 5
    assert [r.path for r in server.log] == ["/api/big/file"]


def test_direct_replay_sends_forms_and_headers(
    scan: Callable[..., Path], server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    server.fallback = lambda _: (200, {}, "ok")
    code = """const f=new FormData;f.append("title","x");fetch("/api/doc/add",{method:"POST",body:f});
              fetch("/api/a/b",{headers:{"X-Tenant":"acme"}})"""
    main(["replay", str(scan(code, "--base-url", server.url)), "--no-proxy", "--delay", "0", "--unsafe-methods"])
    sent = {r.path: r for r in server.log}
    assert sent["/api/doc/add"].body == b"title=x"
    assert sent["/api/a/b"].headers["X-Tenant"] == "acme"
    assert "2 of 2 requests answered directly" in capsys.readouterr().out


def test_dead_proxy_stops_early(scan: Callable[..., Path], capsys: pytest.CaptureFixture[str]) -> None:
    path = scan('fetch("/api/a/b");fetch("/api/c/d")', "--base-url", "http://app.acme.test")
    assert main(["replay", str(path), "--proxy", "http://127.0.0.1:9", "--delay", "0"]) == 1
    assert capsys.readouterr().out.count("failed:") == 1
