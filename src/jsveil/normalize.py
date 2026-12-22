"""Turn folded URL values into (origin, base expression, templated path, parameters)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import unquote

from jsveil.evaluate import Hole, Value
from jsveil.models import Param

_TOKEN = re.compile("\x00(\\d+)\x01")
_ORIGIN = re.compile(r"^(https?|wss?):(//[^/?#]*)", re.I)
_VALID_SEGMENT = re.compile(r"^[A-Za-z0-9_\-.~!$&'()*+,;=:@%\[\]{}]*$")
VERSION_SEGMENT = re.compile(r"api|apis|rest|v\d+(?:\.\d+)?", re.I)
_GENERIC = {
    "param", "this", "value", "arg", "args", "data", "key", "item", "props", "params", "e", "id", "toString",
    "encodeURIComponent", "current", "input", "path", "url", "endpoint", "uri", "href", "string", "str",
    "get", "call", "apply", "substr", "substring", "split", "at", "find", "map", "pop", "shift",
    "parseInt", "parseFloat", "Number", "String", "number", "getItem",
}  # fmt: skip


@dataclass
class ParsedUrl:
    origin: str | None = None
    base_expr: str | None = None
    path: str = ""
    params: list[Param] = field(default_factory=list)
    dynamic: bool = False  # nothing but holes: the URL is unknown
    open_ended: bool = False  # an unknown value is appended right after the path
    error: str | None = None


def is_minified(name: str) -> bool:
    return len(name.strip("_$")) <= 2


def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def camel(text: str) -> str:
    words = [w for w in re.split(r"[^A-Za-z0-9]+", text) if w]
    if not words:
        return ""
    return words[0][0].lower() + words[0][1:] + "".join(w[0].upper() + w[1:] for w in words[1:])


def param_name(raw: str, previous: str) -> str:
    """Readable placeholder name. Minified names borrow meaning from the segment before them."""
    clean = camel(raw)
    if clean and not is_minified(clean) and clean not in _GENERIC:
        return clean
    owner = camel(singular(previous)) if previous and "{" not in previous else ""
    if len(owner) > 1 and not re.fullmatch(r"v\d+|api|rest", owner):
        return f"{owner}Id" if not owner.lower().endswith("id") else owner
    return "id"


def parse_url(value: Value, query_params: Callable[[Hole], list[Param]]) -> ParsedUrl:
    holes: list[Hole] = []
    text = ""
    for part in value:
        if isinstance(part, str):
            text += part.replace("\x00", "")
        else:
            text += f"\x00{len(holes)}\x01"
            holes.append(part)
    text = text.strip()
    out = ParsedUrl()
    if not _TOKEN.sub("", text).strip("/?&=#:. "):
        out.dynamic = True
        return out

    def names(chunk: str) -> list[Hole]:
        return [holes[int(i)] for i in _TOKEN.findall(chunk)]

    # -- base ---------------------------------------------------------------
    m = _ORIGIN.match(text)
    if m is None and text.startswith("//") and "." in text.split("/")[2]:
        text = "https:" + text
        m = _ORIGIN.match(text)
    if m is not None:
        scheme, host = m.group(1).lower(), m.group(2)[2:]
        text = text[m.end() :]
        if _TOKEN.fullmatch(host) and names(host)[0].name.startswith("location"):
            pass  # same origin as the page
        elif _TOKEN.search(host):
            out.base_expr = scheme + "://" + _TOKEN.sub(lambda t: "{" + holes[int(t[1])].name + "}", host)
        elif not re.fullmatch(r"(?:[\w.-]+|\[[0-9a-fA-F:]+\])(?::\d+)?", host):
            out.error = "malformed host"
            return out
        else:
            out.origin = f"{scheme}://{host.lower()}"
    else:
        lead = re.match("^(?:\x00\\d+\x01|:?//)+(?=[/?]|[A-Za-z0-9_-]+/)", text)
        if lead is not None:
            used = [h.name for h in names(lead.group(0)) if not h.name.startswith("location")]
            out.base_expr = used[-1] if used else None
            text = text[lead.end() :]

    # -- query --------------------------------------------------------------
    text = text.split("#")[0]
    path, _, query = text.partition("?")
    for pair in re.split("&(?:amp;)?", query):
        if not pair:
            continue
        key, eq, raw = pair.partition("=")
        if _TOKEN.search(key):
            for h in names(key):
                out.params.extend(query_params(h))
            continue
        key = unquote(key).strip()
        if re.fullmatch(r"[\w.\-\[\]$:]+", key):
            example = unquote(raw) if eq and raw and not _TOKEN.search(raw) else None
            out.params.append(Param(key, "query", example=example))

    # A hole glued to the last segment ("/users" + suffix) is a query string, not a path parameter.
    glued = re.search("(?<=[A-Za-z0-9_-])((?:\x00\\d+\x01)+)$", path)
    if glued is not None:
        for h in names(glued.group(1)):
            out.params.extend(query_params(h))
            out.open_ended = out.open_ended or h.query is None
        path = path[: glued.start()]
    for m2 in list(_TOKEN.finditer(path)):  # serialised query without "?"
        if holes[int(m2.group(1))].query is not None:
            out.params.extend(query_params(holes[int(m2.group(1))]))
            path = path.replace(m2.group(0), "")

    # -- path ---------------------------------------------------------------
    if not path.startswith("/"):
        path = "/" + re.sub(r"^(?:\.{1,2}/)+", "", path)
    segments: list[str] = []
    taken: set[str] = set()
    previous = ""

    def placeholder(raw: str) -> str:
        name = param_name(raw, previous)
        unique, n = name, 2
        while unique in taken:
            unique, n = f"{name}{n}", n + 1
        taken.add(unique)
        out.params.append(Param(unique, "path"))
        return "{" + unique + "}"

    trailing = path.endswith("/") and len(path) > 1
    for seg in path.strip("/").split("/"):
        if not seg:
            continue
        seg = re.sub("(?:\x00\\d+\x01){2,}", lambda t: re.match("\x00\\d+\x01", t[0])[0], seg)  # type: ignore[index]
        seg = re.sub(r"\$?\{([^{}]*)\}", lambda t: placeholder(t[1]), seg)  # OpenAPI-style {id}
        seg = re.sub(r"^:([A-Za-z_]\w*)\??$", lambda t: placeholder(t[1]), seg)  # router-style :id
        seg = _TOKEN.sub(lambda t: placeholder(holes[int(t[1])].name), seg)
        if not _VALID_SEGMENT.match(seg):
            out.error = "characters that do not belong in a URL path"
        segments.append(seg)
        previous = seg
    out.path = "/" + "/".join(segments) + ("/" if trailing and segments else "")
    return out


def path_shape(path: str) -> str:
    """Path with parameter names erased, used to merge duplicates."""
    return re.sub(r"\{[^{}]*\}", "{}", path).rstrip("/") or "/"
