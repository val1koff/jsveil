"""One application, three real bundlers: the recovered API must not depend on the build tool."""

import json
from pathlib import Path

import pytest

from conftest import APP, Server, signature
from jsveil.fetch import Crawler, FetchOptions, collect_local
from jsveil.models import Report, SourceFile
from jsveil.pipeline import Options, analyze

BUILDS = ["src", "dist-esbuild", "dist-vite", "dist-webpack", "dist-webpack-default"]
BILLING = "https://billing.acme-demo.test/v1"
EXPECTED = {
    "GET /api/internal/audit-log": {"since", "actor"},
    "POST /api/internal/import": {"file", "dryRun"},
    "GET /api/v2/admin/feature-flags": {"X-Workspace"},
    "POST /api/v2/admin/users/{userId}/impersonate": {"reason", "ttlMinutes", "X-Workspace"},
    "GET /api/v2/users": {"page", "limit", "X-Workspace"},
    "GET /api/v2/users/{userId}": {"X-Workspace"},
    "GET /api/v2/users/me": {"X-Workspace"},
    "DELETE /api/v2/users/{userId}": {"X-Workspace"},
    "PATCH /api/v2/users/{userId}/role": {"role", "notify", "X-Workspace"},
    "POST /graphql": {"query", "variables"},
    f"GET {BILLING}/accounts/{{accountId}}/invoices": set(),
    f"POST {BILLING}/invoices/{{invoiceId}}/refund": {"amount", "reason"},
}


def check(report: Report) -> None:
    got = {signature(e): {p.name for p in e.params if p.location != "path"} for e in report.endpoints}
    assert got == EXPECTED
    assert not any(e.method_inferred for e in report.endpoints)
    assert [g.name for g in report.graphql] == ["TeamMembers"]
    assert [s.rule for s in report.secrets] == ["AWS access key ID"]
    assert {"/settings/profile", "/admin/console"} <= set(report.routes)


@pytest.mark.parametrize("build", BUILDS)
def test_local_build(build: str) -> None:
    check(analyze(build, collect_local(APP / build).files, Options(scope=["billing.acme-demo.test"])))


@pytest.mark.parametrize("build", BUILDS[1:])
def test_crawled_build(build: str, server: Server) -> None:
    """The page links only the entry script; the admin chunk has to be discovered."""
    root = APP / build
    entry = next(p for p in root.rglob("main*.js")).relative_to(root).as_posix()
    server.add("/", f'<!doctype html><script type="module" src="/{entry}"></script>', "text/html")
    for path in root.rglob("*.js"):
        server.add("/" + path.relative_to(root).as_posix(), path.read_text())
    collected = Crawler(server.url + "/", FetchOptions(scope=["billing.acme-demo.test"])).run()
    assert len(collected.files) == len(list(root.rglob("*.js")))
    check(analyze(server.url, collected.files, Options(collected.base_url, ["billing.acme-demo.test"])))


def test_webpack_chunk_ids_in_every_shape(server: Server) -> None:
    runtime = """
      r.p="/";r.u=e=>1===e?"static/js/fixed-1.js":"static/js/"+({7:"admin"}[e]||e)+"."+{7:"aa",9:"bb"}[e]+".js";
    """
    server.add("/static/js/main.js", runtime)
    for name in ("fixed-1", "admin.aa", "9.bb"):
        server.add(f"/static/js/{name}.js", f'fetch("/api/chunk/{name}")')
    files = Crawler(server.url + "/static/js/main.js", FetchOptions()).run().files
    assert {Path(f.name).name for f in files} == {"main.js", "fixed-1.js", "admin.aa.js", "9.bb.js"}


def test_source_map_is_analysed(server: Server) -> None:
    source_map = {
        "version": 3,
        "sources": ["webpack://app/./src/api/client.ts", "webpack://app/./node_modules/x/index.js"],
        "sourcesContent": ["export const f = (orderId: string) => fetch(`/api/orders/${orderId}/cancel`)", "x"],
    }
    server.add("/a.js", "var a=1;\n//# sourceMappingURL=a.js.map")
    server.add("/a.js.map", json.dumps(source_map), "application/json")
    collected = Crawler(server.url + "/a.js", FetchOptions()).run()
    assert [f.name for f in collected.files][1:] == ["source://src/api/client.ts"]
    assert any("Source maps expose 1" in w for w in collected.warnings)
    report = analyze("x", collected.files, Options(collected.base_url))
    assert [e.path for e in report.endpoints] == ["/api/orders/{orderId}/cancel"]


def test_bundle_and_its_original_source_tell_one_story() -> None:
    """The bundle knows the inlined host, the source knows the names. Each request is listed once."""
    report = analyze(
        "x",
        [
            SourceFile("https://a.test/m.js", 'const b="https://a.test/v1";(e=>fetch(`${b}/users/${e}`))(u.x)'),
            SourceFile("source://api.ts", "(userId: string) => fetch(`${process.env.API_URL}/users/${userId}`)"),
        ],
        Options("https://a.test"),
    )
    assert [signature(e) for e in report.endpoints] == ["GET https://a.test/v1/users/{userId}"]


def test_webpack_exports_are_looked_up_in_their_own_module() -> None:
    """Minified modules all have a local `a` exported as `Z`; callers of one must not count for another."""
    modules = [f"{i}:(e,t,r)=>{{r.d(t,{{Z:()=>a}});function a(e){{return fetch('/api/m{i}'+e)}}}}" for i in range(3)]
    calls = "9:(e,t,r)=>{var x=r(0),y=r(1);x.Z('/one');y.Z('/two')}"
    code = "(()=>{var e={" + ",".join([*modules, calls]) + "}})()"
    paths = {e.path for e in analyze("x", [SourceFile("m.js", code)], Options("https://a.test")).endpoints}
    assert {"/api/m0/one", "/api/m1/two"} <= paths
    assert not paths & {"/api/m0/two", "/api/m1/one", "/api/m2/one", "/api/m2/two"}
