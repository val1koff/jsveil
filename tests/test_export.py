import json
from pathlib import Path

import pytest
from openapi_spec_validator import validate

from conftest import APP, run
from jsveil import export
from jsveil.export import burp, markdown, openapi, terminal
from jsveil.fetch import collect_local
from jsveil.models import Report
from jsveil.pipeline import Options, analyze


@pytest.fixture(scope="module")
def report() -> Report:
    return analyze("demo", collect_local(APP / "dist-vite").files, Options("https://app.acme-demo.test"))


def test_openapi_is_valid_and_burp_ready(report: Report) -> None:
    specs = openapi.build(report)
    assert list(specs) == ["https://app.acme-demo.test", "https://billing.acme-demo.test"]
    for origin, spec in specs.items():
        validate(spec)
        assert spec["servers"] == [{"url": origin}]  # absolute, one per file
        assert "$ref" not in json.dumps(spec)
    app = specs["https://app.acme-demo.test"]["paths"]
    patch = app["/api/v2/users/{userId}/role"]["patch"]
    schema = patch["requestBody"]["content"]["application/json"]["schema"]
    assert schema["properties"]["notify"] == {"type": "boolean", "example": True}
    assert {p["name"] for p in patch["parameters"]} == {"userId", "X-Workspace"}
    graphql = app["/graphql"]["post"]["requestBody"]["content"]["application/json"]["examples"]
    assert "query TeamMembers" in graphql["query_TeamMembers"]["value"]["query"]


def test_conflicting_parameter_names_share_one_path() -> None:
    (spec,) = openapi.build(run("fetch(`/api/u/${userId}`);fetch(`/api/u/${memberId}`,{method:'DELETE'})")).values()
    validate(spec)
    assert len(spec["paths"]) == 1


def test_scope_and_urls(report: Report) -> None:
    scope = burp.scope(report)["target"]["scope"]
    assert scope["advanced_mode"] is True
    assert {r["host"] for r in scope["include"]} == {r"^app\.acme\-demo\.test$", r"^billing\.acme\-demo\.test$"}
    assert {r["port"] for r in scope["include"]} == {"^443$"}
    urls = burp.urls(report)
    assert "https://app.acme-demo.test/api/v2/users?page=1&limit=50" in urls
    assert not any("{" in u for u in urls)


def test_unknown_host_is_not_exported_as_the_target() -> None:
    report = run("fetch(`https://${region}.acme.test/api/a/b`)")
    assert len(report.endpoints) == 1
    assert burp.urls(report) == []
    assert openapi.build(report) == {}


def test_hostile_content_is_neutralised() -> None:
    report = run('const a={password:"x7Kq2mVw|9`pLz4RtB"};fetch("/api/a/b?x|y=1")')
    assert terminal.clean("\x1b]0;pwned\x07a\u202eb") == "]0;pwnedab"
    rows = [line for line in markdown.render(report).splitlines() if line.startswith("| GET")]
    assert all(line.replace("\\|", "").count("|") == 7 for line in rows)


def test_files(report: Report, tmp_path: Path) -> None:
    names = {p.relative_to(tmp_path).as_posix() for p in export.write_all(report, tmp_path)}
    assert names == {
        "openapi/app.acme-demo.test.json",
        "openapi/billing.acme-demo.test.json",
        "burp-scope.json",
        "urls.txt",
        "report.md",
        "report.json",
    }


def test_library_base_url_is_not_the_target() -> None:
    """ethers.js calls `${baseUrl}/api?module=...` on Etherscan, not on whoever bundles it."""
    report = run("class E{f(m){return fetch(`${this.baseUrl}/api?module=${m}`)}}")
    assert len(report.endpoints) == 1
    assert burp.urls(report) == []
    assert openapi.build(report) == {}
    assert burp.urls(run("class E{f(){return fetch(`${this.baseUrl}/users/list`)}}")) == [
        "https://app.acme.test/users/list"
    ]
