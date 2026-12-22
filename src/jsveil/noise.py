"""Score how likely an endpoint is a real API call, and say why.

The score starts from *how* the URL was found and moves with evidence. Each rule leaves a readable
reason, so a wrong decision can be traced to the rule that caused it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from jsveil.hosts import REFERENCE, THIRD_PARTY, hostname, matches
from jsveil.models import Endpoint
from jsveil.normalize import VERSION_SEGMENT

DEFAULT_THRESHOLD = 50

_API = re.compile(
    r"(?:^|/)(?:api|apis|rest|graphql|gql|rpc|jsonrpc|ajax|webhooks?|wp-json|odata|_api|trpc)(?:/|$|\.)|(?:^|/)v\d+(?:\.\d+)?/",
    re.I,
)
_BACKEND_EXT = re.compile(r"\.(?:php|aspx?|ashx|asmx|jspx?|do|action|cgi|json|xml|cfm|svc)$", re.I)
_ASSET = re.compile(
    r"\.(?:m?jsx?|tsx?|cjs|css|scss|less|map|png|jpe?g|gif|svg|ico|webp|avif|bmp|woff2?|ttf|eot|otf|mp[34]|webm|ogg|"
    r"wav|pdf|wasm|md|mdx|txt|vue|svelte|html?|py|rb|go|rs|java|sh|ya?ml|toml|lock|zip|gz|tar|proto|sql)$",
    re.I,
)
_MIME = re.compile(r"^/?(?:application|audio|font|image|message|model|multipart|text|video|chemical)/[\w.+*-]+$", re.I)
_SOCKET = re.compile(r"^/(?:socket\.io|signalr|sockjs-node|cable)/?$")
_DATE = re.compile(r"^/?(?:[DMYHhmsdy]{1,4}[/\-.: ]?){2,}$|^/(?:MM|DD|dd|YYYY|yyyy)/")
_TIMEZONE = re.compile(
    r"^/?(?:Africa|America|Antarctica|Arctic|Asia|Atlantic|Australia|Europe|Indian|Pacific|Etc|US)/[A-Z]"
)
_SENSITIVE = re.compile(
    r"(?:^|[/_-])(?:admin|internal|debug|private|backoffice|staff|root|superuser|impersonate|sudo|secret|token|"
    r"credential|password|export|import|backup|config|settings|billing|payment|upload|exec|eval|webhook|"
    r"api-?keys?|users?|roles?|permissions?)s?(?:[/_-]|$)",
    re.I,
)
_VENDOR_FILE = re.compile(
    r"(?:^|[/._-])(?:vendors?|polyfills?|node_modules|framework|runtime|chunk-vendors|third-?party|"
    r"workbox|jquery|lodash|moment|monaco|worker|mermaid|codemirror|pdf)(?:[/._~-]|$)",
    re.I,
)
_DOCS_HOST = re.compile(r"^(?:docs?|help|support|community|blog|learn|wiki|forum|status|developers?)\.")
CSS_MODULE = re.compile(r"(?:^|/)_[\w-]+_[a-z0-9]{4,8}_\d+$")
_NAV_CONTEXT = {
    "to", "href", "push", "navigate", "redirect", "redirectTo", "icon", "src", "image", "img", "logo", "link",
    "docs", "docsUrl", "documentation", "homepage", "help", "helpUrl", "import", "require", "logoUrl", "iconUrl",
}  # fmt: skip
_URL_CONTEXT = {"url", "uri", "endpoint", "apiUrl", "uploadUrl", "uploadURL", "serverUrl"}
_TEST_CONTEXT = {
    "test", "match", "startsWith", "endsWith", "includes", "indexOf", "split", "replace", "join", "Error", "error",
    "warn", "log", "invariant", "TypeError", "t", "describe", "querySelector", "RegExp", "description", "title",
    "label", "placeholder", "message", "example", "examples", "template", "pattern", "regex", "displayName", "name",
}  # fmt: skip


def entropy(text: str) -> float:
    if not text:
        return 0.0
    return -sum((n := text.count(c) / len(text)) * math.log2(n) for c in set(text))


def _fixed(e: Endpoint) -> list[str]:
    return [s for s in e.path.split("/") if s and "{" not in s]


def _looks_encoded(e: Endpoint) -> bool:
    """Base64 fragments and alphabets such as ``/abcdef...`` that merely contain a slash."""
    for seg in _fixed(e):
        mixed = re.search(r"[a-z]", seg) and re.search(r"[A-Z]", seg) and re.search(r"\d", seg)
        if (len(seg) >= 20 and mixed and entropy(seg) > 4.0 and "-" not in seg) or len(seg) > 80:
            return True
    return bool(re.search(r"[=+]{2}|\+/|/\+", e.path))


def _odd_characters(e: Endpoint) -> bool:
    return bool(re.search(r"[*\\\[\]()$!'\",;]|\{\}|%[sdio](?![0-9a-f])|^/[^\w{@~.-]", e.path))


def _meaningless(e: Endpoint) -> bool:
    fixed = "".join(_fixed(e))
    return not re.search(r"[A-Za-z]{2}", fixed)


@dataclass(frozen=True)
class Rule:
    points: int
    reason: str
    test: Callable[[Endpoint], object]


def _bare(e: Endpoint) -> bool:
    return e.sinks == {"string"}


def _query(e: Endpoint) -> bool:
    return any(p.location in ("query", "body") for p in e.params)


RULES: list[Rule] = [
    # Where it was found
    Rule(60, "passed to an HTTP client", lambda e: e.sinks - {"string"} and not e.method_inferred),
    Rule(50, "request config with an unknown method", lambda e: not _bare(e) and e.method_inferred),
    Rule(20, "bare string", _bare),
    # What it looks like
    Rule(30, "value of a url option", lambda e: _bare(e) and not e.origin and e.context in _URL_CONTEXT),
    Rule(40, "API-style path", lambda e: _API.search(e.path) or hostname(e.origin).startswith("api.")),
    Rule(40, "default path of a WebSocket library", lambda e: _bare(e) and _SOCKET.match(e.path)),
    Rule(20, "server-side extension", lambda e: _BACKEND_EXT.search(e.path)),
    Rule(10, "writes data", lambda e: e.method in ("POST", "PUT", "PATCH", "DELETE")),
    Rule(10, "has query or body parameters", _query),
    Rule(10, "templated path parameter", lambda e: "{" in e.path and len(_fixed(e)) >= 2),
    Rule(10, "sensitive keyword", lambda e: _SENSITIVE.search(e.path)),
    # Known noise. fetch("/message/send"), fetch("/my") and fetch("/us/Orders") are requests, so what merely
    # looks like a MIME type, a date or a time zone counts only while nothing is known to send it.
    Rule(-100, "MIME type", lambda e: _bare(e) and _MIME.match(e.path)),
    Rule(-100, "date format", lambda e: _bare(e) and _DATE.match(e.path)),
    Rule(-100, "time zone", lambda e: _bare(e) and _TIMEZONE.match(e.path)),
    Rule(-100, "documentation or schema host", lambda e: matches(hostname(e.origin), REFERENCE)),
    Rule(-80, "static asset or source file", lambda e: _ASSET.search(e.path)),
    Rule(-80, "no readable path segment", _meaningless),
    Rule(-80, "generated CSS class", lambda e: CSS_MODULE.search(e.path)),
    Rule(-70, "encoded data", _looks_encoded),
    Rule(-60, "characters unusual in an API path", _odd_characters),
    Rule(-30, "used for navigation or as a link", lambda e: _bare(e) and e.context in _NAV_CONTEXT),
    Rule(-30, "used as text or in a comparison", lambda e: _bare(e) and e.context in _TEST_CONTEXT),
    Rule(
        -40,
        "base URL prefix only",
        lambda e: (e.open_ended or _bare(e)) and "{" not in e.path and not specific(e),
    ),
    Rule(-40, "documentation site", lambda e: _DOCS_HOST.match(hostname(e.origin))),
    Rule(-20, "found in third-party library code", lambda e: _bare(e) and e.vendor),
    Rule(-20, ".get() inside library code", lambda e: e.vendor and e.sinks == {"get()"} and e.origin is None),
    Rule(-10, "single segment", lambda e: _bare(e) and len(_fixed(e)) == 1),
]


def specific(e: Endpoint) -> list[str]:
    """Path segments that say more than ``/api/v1``."""
    return [s for s in _fixed(e) if not VERSION_SEGMENT.fullmatch(s)]


def is_vendor_file(name: str) -> bool:
    return _VENDOR_FILE.search(name.split("?")[0].removeprefix("https://").partition("/")[2] or name) is not None


def score(e: Endpoint) -> int:
    """Set ``score`` and ``reasons`` on the endpoint."""
    total = 0
    e.reasons = []
    for rule in RULES:
        if rule.test(e):
            total += rule.points
            e.reasons.append(f"{rule.points:+d} {rule.reason}")
    e.score = max(0, min(100, total))
    e.tags = tags(e)
    return e.score


def tags(e: Endpoint) -> list[str]:
    out = []
    if m := _SENSITIVE.search(e.path):
        out.append(re.sub(r"[^a-z-]", "", m.group(0).lower()).strip("-"))
    if re.search(r"graphql|gql", e.path, re.I):
        out.append("graphql")
    if e.body_type == "multipart":
        out.append("file-upload")
    if "WebSocket" in e.sinks or (e.origin or "").startswith("ws") or _SOCKET.match(e.path):
        out.append("websocket")
    for p in e.params:
        if p.location == "query" and re.fullmatch(
            r"(?:redirect|return|next|callback|continue|dest|url|uri|target|to)(?:_?(?:url|uri|to|path))?",
            p.name,
            re.I,
        ):
            out.append("url-parameter")  # open redirect / SSRF candidate
            break
    return list(dict.fromkeys(out))


def is_third_party(host: str) -> bool:
    return matches(host, THIRD_PARTY)
