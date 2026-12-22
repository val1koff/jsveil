"""Work out which other scripts a page or bundle refers to."""

from __future__ import annotations

import base64
import binascii
import json
import re
from html.parser import HTMLParser
from urllib.parse import unquote_to_bytes, urljoin, urlsplit

from jsveil.evaluate import Program, Ref, string_value
from jsveil.jsmodel import Module
from jsveil.models import SourceFile

_SCRIPT_PATH = re.compile(rb"""["'`]((?:https?://|/|\.{1,2}/)?[\w@./~+\-\[\]()%]+\.m?js)(?:\?[\w=&.-]*)?["'`]""")
_SOURCE_MAP = re.compile(r"//[#@]\s*sourceMappingURL=(\S+)\s*(?:\*/)?\s*$")
_SKIP_SOURCES = re.compile(
    r"node_modules|/webpack/|webpack/(?:runtime|bootstrap)|\(webpack\)|\.(?:css|scss|less|svg|json)$"
)


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self.inline: list[tuple[int, str]] = []
        self.base: str | None = None
        self._capture = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "script":
            if a.get("src"):
                self.scripts.append(a["src"])
            self._capture = not a.get("src") and a.get("type", "") in (
                "",
                "module",
                "text/javascript",
                "application/javascript",
            )
        elif tag == "link" and a.get("href"):
            rel = a.get("rel", "").lower()
            if "modulepreload" in rel or (a.get("as") == "script" and ("preload" in rel or "prefetch" in rel)):
                self.scripts.append(a["href"])
        elif tag == "base" and a.get("href") and self.base is None:
            self.base = a["href"]

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._capture = False

    def handle_data(self, data: str) -> None:
        if self._capture and data.strip():
            self.inline.append((self.getpos()[0], data))


def from_html(html: str, url: str) -> tuple[list[str], list[SourceFile]]:
    """Script URLs of a page, plus its inline scripts."""
    page = _Page()
    page.feed(html)
    base = urljoin(url, page.base) if page.base else url
    links = [urljoin(base, s.strip()) for s in page.scripts]
    inline = [SourceFile(f"{url}#inline-{n}", text, "inline") for n, (_, text) in enumerate(page.inline, 1)]
    return list(dict.fromkeys(links)), inline


def from_script(text: str, url: str) -> list[str]:
    """Chunks that a script loads lazily: import(), Vite preload lists, Next.js manifests, webpack."""
    out: list[str] = []
    for m in _SCRIPT_PATH.finditer(text.encode("utf-8", "replace")):
        ref = m.group(1).decode()
        if ref.startswith(("http://", "https://", "/", "./", "../")):
            out.append(urljoin(url, ref))
        elif "/_next/" in url and ref.startswith("static/"):
            out.append(url.split("/_next/")[0] + "/_next/" + ref)
        elif "/" in ref:
            # Vite lists "assets/x.js" relative to the public base, not to the script.
            folder = ref.split("/")[0]
            path = urlsplit(url).path
            if f"/{folder}/" in path:
                out.append(urljoin(url, path[: path.rindex(f"/{folder}/") + 1] + ref))
    if re.search(r"\.u\s*=", text):
        out.extend(_webpack_chunks(text, url))
    return list(dict.fromkeys(u for u in out if u != url))


def _webpack_chunks(text: str, url: str) -> list[str]:
    """Run webpack's chunk-name function (``require.u = id => ...``) for every id it knows."""
    module = Module(url, text)
    program = Program([module])
    public = ""
    for _, value, scope in module.member_assigns.get("p", []):
        found = string_value(Ref(value, scope))
        if found is not None:
            public = found
    out: list[str] = []
    for _, value, _ in module.member_assigns.get("u", []):
        func = module.funcs.get(value.id)
        if func is None:
            continue
        ids = _keys_inside(module, value.start_byte, value.end_byte)
        # A single lazy chunk is not listed in the name function, only in its import: require.e(447)
        ids += re.findall(r"""\.e\(\s*["'`]?([\w-]+)["'`]?\s*\)""", text)
        ids = list(dict.fromkeys(ids))
        for chunk in ids[:2000]:
            program.budget = 500
            arg = Ref(value, func.scope, const=chunk)
            for node, scope in func.returns:
                for parts in program.strings(Ref(node, scope, {func.node.id: [arg]})):
                    if len(parts) == 1 and isinstance(parts[0], str) and re.search(r"\.m?js$", parts[0]):
                        name = parts[0]
                        if "undefined" in name:
                            continue
                        base = urljoin(url, public) if public and public != "auto" else None
                        out.append(urljoin(base or _webpack_root(url, name), name))
    return out


def _webpack_root(url: str, chunk: str) -> str:
    """Without a public path, line the chunk's folder up with the folder of the runtime script."""
    folder = chunk.rpartition("/")[0]
    path = urlsplit(url).path
    if folder and f"/{folder}/" in path:
        return urljoin(url, path[: path.index(f"/{folder}/") + 1])
    return url


def _keys_inside(module: Module, start: int, end: int) -> list[str]:
    ids: list[str] = []
    for node, _ in module.objects:
        if start <= node.start_byte < end:
            for child in node.named_children:
                key = child.child_by_field_name("key")
                if key is not None:
                    ids.append(module.text(key).strip("\"'"))
    source = module.src[start:end].decode("utf-8", "replace")
    ids += re.findall(r"""(?:^|[^\w.])["']?([\w-]+)["']?\s*===?\s*[A-Za-z_$][\w$]*""", source)
    ids += re.findall(r"""[A-Za-z_$][\w$]*\s*===?\s*["']?([\w-]+)["']?""", source)
    return list(dict.fromkeys(ids))


def source_map_url(text: str, url: str, header: str | None = None) -> str | None:
    if header:
        return urljoin(url, header)
    m = _SOURCE_MAP.search(text[-4096:])
    if m is None:
        return None
    ref = m.group(1)
    return ref if ref.startswith("data:") else urljoin(url, ref)


def decode_data_uri(uri: str) -> str | None:
    head, _, body = uri.partition(",")
    try:
        raw = base64.b64decode(body) if head.endswith(";base64") else unquote_to_bytes(body)
    except (binascii.Error, ValueError):
        return None
    return raw.decode("utf-8", "replace")


def from_source_map(text: str) -> list[SourceFile]:
    """Original application sources embedded in a source map, without dependencies."""
    try:
        data = json.loads(text.removeprefix(")]}'"))
    except ValueError:
        return []
    maps = [data]
    if isinstance(data, dict) and isinstance(data.get("sections"), list):
        maps = [s.get("map") for s in data["sections"] if isinstance(s, dict)]
    out = []
    for m in maps:
        if not isinstance(m, dict):
            continue
        sources, contents = m.get("sources") or [], m.get("sourcesContent") or []
        for name, content in zip(sources, contents, strict=False):
            if isinstance(name, str) and isinstance(content, str) and content and not _SKIP_SOURCES.search(name):
                out.append(SourceFile(_clean_source_name(name), content, "sourcemap"))
    return out


def _clean_source_name(name: str) -> str:
    name = re.sub(r"^webpack:/{2,3}(?:[^/]*/)?\.?/*", "", name.split("?")[0])
    name = re.sub(r"^(?:\.{1,2}/)+", "", name)
    return "source://" + re.sub(r"[\x00-\x1f]", "", name)
