"""Burp Suite helpers: target scope and a flat URL list."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlsplit

from jsveil.models import Endpoint, Param, Report
from jsveil.noise import specific

PLACEHOLDER_ORIGIN = "https://target.invalid"  # RFC 2606: guaranteed to resolve nowhere


def origin_of(e: Endpoint, report: Report) -> str | None:
    """Where to send a request. None when the host is only known at runtime."""
    if e.origin:
        return re.sub(r"^ws", "http", e.origin)
    if e.base_expr and ("://{" in e.base_expr or e.vendor or not specific(e)):
        return None  # `${baseUrl}/api` in a library belongs to anyone but the target
    return report.base_url or PLACEHOLDER_ORIGIN


def example_value(p: Param) -> str:
    if p.example is not None:
        return str(p.example).lower() if isinstance(p.example, bool) else str(p.example)
    return {"boolean": "true", "string": "1"}.get(p.type, "1")


def concrete_path(e: Endpoint, with_query: bool = True) -> str:
    path = e.path
    for p in e.params:
        if p.location == "path":
            path = path.replace("{" + p.name + "}", quote(example_value(p), safe=""))
    query = [p for p in e.params if p.location == "query"]
    if with_query and query:
        path += "?" + "&".join(f"{quote(p.name, safe='[]')}={quote(example_value(p), safe='')}" for p in query)
    return path


def urls(report: Report) -> list[str]:
    out = []
    for e in report.endpoints:
        origin = origin_of(e, report)
        if origin is not None:
            out.append(origin + concrete_path(e))
    return list(dict.fromkeys(out))


def scope(report: Report) -> dict[str, Any]:
    """Advanced target scope, in the shape Burp uses for its own settings files."""
    origins = {o for e in report.endpoints if (o := origin_of(e, report))} or {report.base_url or PLACEHOLDER_ORIGIN}
    include = []
    for origin in sorted(origins):
        parts = urlsplit(origin)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        include.append(
            {
                "enabled": True,
                "protocol": parts.scheme,
                "host": f"^{re.escape(parts.hostname or '')}$",
                "port": f"^{port}$",
                "file": "^/.*",
            }
        )
    return {"target": {"scope": {"advanced_mode": True, "include": include, "exclude": []}}}
