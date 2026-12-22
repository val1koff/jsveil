"""Send the recovered requests through a proxy, so Burp's site map and history fill up.

This is the only part of jsveil that talks to the API itself. It sends GET, HEAD and OPTIONS unless told
otherwise, because a guessed DELETE is still a DELETE.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from jsveil import __version__
from jsveil.export.burp import PLACEHOLDER_ORIGIN, concrete_path, origin_of
from jsveil.models import Endpoint, Param, Report

SAFE = {"GET", "HEAD", "OPTIONS"}


@dataclass
class PlannedRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    json: Any = None
    data: dict[str, str] | None = None


def load(text: str) -> Report:
    raw = json.loads(text)
    if not isinstance(raw, dict) or raw.get("schema") != 1:
        raise ValueError("not a jsveil report.json")

    def param(p: dict[str, Any]) -> Param:
        return Param(p["name"], p["in"], p["type"], p.get("example"), [param(c) for c in p.get("children", [])])

    report = Report(target=raw["target"], base_url=raw["base_url"])
    for e in raw["endpoints"]:
        report.endpoints.append(
            Endpoint(
                method=e["method"],
                path=e["path"],
                origin=e["origin"],
                base_expr=e["base_expression"],
                params=[param(p) for p in e["params"]],
                body_type=e["body_type"],
                sinks=set(e["sinks"]),
                method_inferred=e["method_inferred"],
            )
        )
    return report


def _sample(p: Param) -> Any:
    if p.type == "object":
        return {c.name: _sample(c) for c in p.children}
    if p.example is not None:
        return p.example
    return {"integer": 1, "number": 1.0, "boolean": True, "array": []}.get(p.type, "test")


def plan(report: Report, unsafe: bool = False) -> Iterator[PlannedRequest]:
    for e in report.endpoints:
        origin = origin_of(e, report)
        if origin is None or origin == PLACEHOLDER_ORIGIN or "WebSocket" in e.sinks:
            continue
        if e.method not in SAFE and not unsafe:
            continue
        r = PlannedRequest(e.method, origin + concrete_path(e))
        r.headers = {p.name: str(_sample(p)) for p in e.params if p.location == "header"}
        body = {p.name: _sample(p) for p in e.params if p.location == "body"}
        if body and e.method not in SAFE:
            if e.body_type == "json" or e.body_type is None:
                r.json = body
            else:
                r.data = {k: str(v) for k, v in body.items()}
        yield r


def run(
    requests: list[PlannedRequest],
    proxy: str | None,
    headers: dict[str, str],
    delay: float,
    report: Callable[[PlannedRequest, str], None],
) -> int:
    """Send the requests one by one. Returns how many got an answer."""
    # Burp re-signs TLS with its own CA, so verification cannot succeed behind it.
    client = httpx.Client(
        proxy=proxy, verify=proxy is None, timeout=20, headers={"User-Agent": f"jsveil/{__version__}"}
    )
    answered = 0
    with client:
        for i, r in enumerate(requests):
            if i and delay:
                time.sleep(delay)
            try:
                response = client.request(r.method, r.url, headers={**r.headers, **headers}, json=r.json, data=r.data)
            except (httpx.HTTPError, httpx.InvalidURL, ValueError, UnicodeError) as exc:
                report(r, f"failed: {exc}")
                if isinstance(exc, (httpx.ProxyError, httpx.ConnectError)) and proxy and answered == 0:
                    break  # the proxy itself is down
                continue
            answered += 1
            report(r, str(response.status_code))
    return answered
