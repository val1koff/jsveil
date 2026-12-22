import json
from pathlib import Path

import pytest

from conftest import APP, Server
from jsveil.cli import main


@pytest.fixture
def report_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    assert main(["scan", str(APP / "dist-esbuild"), "-o", str(tmp_path), "--base-url", "http://api.acme.test"]) == 0
    # The billing API lives on another domain, so it is listed separately and never replayed.
    assert "10 endpoints" in capsys.readouterr().out
    return tmp_path / "report.json"


def test_replay_is_read_only_by_default(report_file: Path, server: Server) -> None:
    """The proxy receives absolute URLs, as Burp would."""
    server.fallback = lambda _: (200, {}, "ok")
    assert main(["replay", str(report_file), "--proxy", server.url, "--delay", "0", "-H", "Cookie: a=b"]) == 0
    assert {r.method for r in server.log} == {"GET"}
    paths = {r.path for r in server.log}
    assert "http://api.acme.test/api/v2/users?page=1&limit=50" in paths
    assert all(r.headers["Cookie"] == "a=b" for r in server.log)


def test_replay_unsafe_sends_bodies(report_file: Path, server: Server) -> None:
    server.fallback = lambda _: (200, {}, "ok")
    main(["replay", str(report_file), "--proxy", server.url, "--delay", "0", "--unsafe-methods"])
    bodies = {r.path.removeprefix("http://api.acme.test"): r.body for r in server.log if r.method == "PATCH"}
    assert json.loads(bodies["/api/v2/users/1/role"]) == {"role": "owner", "notify": True}


def test_replay_dry_run_sends_nothing(report_file: Path, server: Server, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["replay", str(report_file), "--proxy", server.url, "--dry-run"]) == 0
    assert "GET http://api.acme.test/api/v2/admin/feature-flags" in capsys.readouterr().out
    assert server.log == []


def test_replay_without_known_host_sends_nothing(tmp_path: Path, server: Server) -> None:
    (tmp_path / "a.js").write_text('fetch("/api/a/b")')
    main(["scan", str(tmp_path / "a.js"), "-o", str(tmp_path / "out")])
    assert main(["replay", str(tmp_path / "out" / "report.json"), "--proxy", server.url]) == 0
    assert server.log == []


def test_scan_url(server: Server, capsys: pytest.CaptureFixture[str]) -> None:
    server.add("/", '<script>fetch("/api/a/b")</script>', "text/html")
    assert main(["scan", server.url, "--show-noise"]) == 0
    assert "/api/a/b" in capsys.readouterr().out


@pytest.mark.parametrize("target", ["ftp://a.test/x", "http://127.0.0.1:9/"])
def test_bad_target(target: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["scan", target]) == 2
    assert capsys.readouterr().err.startswith("jsveil: ")


def test_bad_arguments() -> None:
    with pytest.raises(SystemExit):
        main(["scan", "x", "--llm", "ollama"])
    with pytest.raises(SystemExit):
        main(["scan", "http://a.test", "-H", "broken"])


def test_replay_rejects_other_json(tmp_path: Path) -> None:
    (tmp_path / "x.json").write_text("[]")
    assert main(["replay", str(tmp_path / "x.json")]) == 2
