"""Download a site's scripts. Only plain GETs, and only what the site itself links to."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from jsveil import __version__, discover
from jsveil.hosts import THIRD_PARTY, HostScope, hostname, matches
from jsveil.models import SourceFile

LOCAL_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".html", ".htm", ".map")
_IGNORED_DIRS = {"node_modules", ".git", "__pycache__", ".venv"}


class FetchError(Exception):
    pass


class OutOfScope(FetchError):
    def __init__(self, host: str):
        super().__init__(f"it redirects to {host}, which is out of scope")
        self.host = host


@dataclass
class FetchOptions:
    scope: list[str] = field(default_factory=list)
    strict_scope: bool = False
    headers: dict[str, str] = field(default_factory=dict)
    proxy: str | None = None
    insecure: bool = False
    timeout: float = 20.0
    concurrency: int = 8
    max_files: int = 500
    max_bytes: int = 30_000_000
    probe_maps: bool = False


@dataclass
class Collected:
    base_url: str | None
    files: list[SourceFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Response:
    url: str
    status: int
    text: str
    content_type: str
    source_map: str | None


class Crawler:
    def __init__(self, target: str, options: FetchOptions, progress: Callable[[str], None] = lambda _: None):
        self.target = target
        self.o = options
        self.progress = progress
        self.scope = HostScope(target, options.scope, options.strict_scope)
        self.client = httpx.Client(
            headers={"User-Agent": f"jsveil/{__version__}", "Accept": "*/*"},
            proxy=options.proxy,
            verify=not options.insecure,
            timeout=options.timeout,
        )

    def _get(self, url: str) -> _Response:
        """GET with redirects followed by hand: neither requests nor credentials may leave the scope.

        A redirect is the server's choice, and it could just as well name a cloud metadata address.
        """
        for _ in range(6):
            if not self.scope.contains(hostname(url)):
                raise OutOfScope(hostname(url))
            with self.client.stream("GET", url, headers=self.o.headers) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers.get("location", ""))
                    if urlsplit(url).scheme not in ("http", "https"):
                        raise FetchError(f"refusing to follow redirect to {url[:80]}")
                    continue
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > self.o.max_bytes:
                        raise FetchError(f"larger than {self.o.max_bytes // 1_000_000} MB")
                return _Response(
                    url,
                    r.status_code,
                    _decode(bytes(body), r.charset_encoding),
                    r.headers.get("content-type", ""),
                    r.headers.get("sourcemap") or r.headers.get("x-sourcemap"),
                )
        raise FetchError("too many redirects")

    def run(self) -> Collected:
        with self.client:
            return self._run()

    def _run(self) -> Collected:
        try:
            page = self._get(self.target)
        except OutOfScope as exc:
            hint = f"If that is a login page, pass a valid session with -H; otherwise add --scope {exc.host}."
            raise FetchError(f"cannot fetch {self.target}: {exc}. {hint}") from exc
        except (httpx.HTTPError, httpx.InvalidURL, FetchError) as exc:
            raise FetchError(f"cannot fetch {self.target}: {exc}") from exc
        out = Collected(base_url=_origin(page.url))
        if hostname(page.url) != hostname(self.target):
            out.warnings.append(f"The start page redirected to {hostname(page.url)}; that is the assumed API host.")
        if page.status >= 400:
            out.warnings.append(f"The start page answered HTTP {page.status}; results may be incomplete.")

        skipped: set[str] = set()
        maps: list[str] = []
        seen: set[str] = {page.url}
        failures = 0
        truncated = False

        if _is_html(page):
            queue, inline = discover.from_html(page.text, page.url)
            out.files.extend(inline)
            for f in inline:
                queue.extend(discover.from_script(f.text, page.url))
        else:
            queue = [page.url]
            seen.clear()

        with ThreadPoolExecutor(self.o.concurrency) as pool:
            while queue:
                batch: list[str] = []
                for url in queue:
                    clean = url.split("#")[0]
                    if clean in seen or urlsplit(clean).scheme not in ("http", "https"):
                        continue
                    seen.add(clean)
                    host = hostname(clean)
                    if not self.scope.contains(host):
                        if not matches(host, THIRD_PARTY):
                            skipped.add(host)
                        continue
                    if len(out.files) + len(batch) >= self.o.max_files:
                        truncated = True
                        break
                    batch.append(clean)
                queue = []
                for url, result in zip(batch, pool.map(self._try, batch), strict=True):
                    if isinstance(result, OutOfScope):
                        skipped.add(result.host)
                        continue
                    if isinstance(result, Exception) or result.status >= 400 or _is_html(result):
                        failures += 1
                        continue
                    self.progress(url)
                    out.files.append(SourceFile(result.url, result.text))
                    queue.extend(discover.from_script(result.text, result.url))
                    map_url = discover.source_map_url(result.text, result.url, result.source_map)
                    if map_url is None and self.o.probe_maps:
                        map_url = result.url.split("?")[0] + ".map"
                    if map_url is not None:
                        maps.append(map_url)
            out.files.extend(self._source_maps(maps, pool, out))
        if truncated:
            out.warnings.append(f"Stopped after {self.o.max_files} scripts (raise --max-files for more).")
        if failures:
            out.warnings.append(f"{failures} script reference(s) could not be fetched.")
        if skipped:
            hosts = ", ".join(sorted(skipped)[:12])
            out.warnings.append(f"Scripts on other hosts were skipped (add with --scope): {hosts}")
        if not out.files:
            out.warnings.append("No JavaScript found.")
        return out

    def _source_maps(self, urls: list[str], pool: ThreadPoolExecutor, out: Collected) -> list[SourceFile]:
        inline = [u for u in urls if u.startswith("data:")]
        remote = [u for u in dict.fromkeys(urls) if u not in inline and self.scope.contains(hostname(u))]
        texts = [t for u in inline if (t := discover.decode_data_uri(u)) is not None]
        exposed = []
        for url, r in zip(remote, pool.map(self._try, remote), strict=True):
            if not isinstance(r, Exception) and r.status < 400 and r.text.lstrip()[:1] in "{)":
                texts.append(r.text)
                exposed.append(url)
        files = {f.name: f for t in texts for f in discover.from_source_map(t)}
        if files:
            where = f" ({exposed[0]}{', …' if len(exposed) > 1 else ''})" if exposed else ""
            out.warnings.append(f"Source maps expose {len(files)} original source file(s){where}.")
        return list(files.values())

    def _try(self, url: str) -> _Response | Exception:
        try:
            return self._get(url)
        except (httpx.HTTPError, httpx.InvalidURL, FetchError) as exc:
            return exc


def _decode(body: bytes, encoding: str | None) -> str:
    try:
        return body.decode(encoding or "utf-8", "replace")
    except LookupError:  # a charset Python has never heard of
        return body.decode("utf-8", "replace")


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}"


def _is_html(r: _Response) -> bool:
    """SPAs answer unknown paths with index.html and status 200."""
    head = r.text[:300].lstrip("\ufeff \t\r\n").lower()
    return head.startswith(("<!doctype html", "<html", "<head", "<!--")) or "text/html" in r.content_type


def collect_local(path: Path, max_files: int = 5000, max_bytes: int = 100_000_000) -> Collected:
    """Read scripts from a file or directory. No network."""
    out = Collected(base_url=None)
    if path.is_file():
        paths, root = [path], path.parent
    else:
        root = path
        paths = []
        for folder, dirs, names in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d not in _IGNORED_DIRS)
            paths += [Path(folder, n) for n in sorted(names) if n.endswith(LOCAL_SUFFIXES)]
    if len(paths) > max_files:
        out.warnings.append(f"Read only the first {max_files} of {len(paths)} files.")
        paths = paths[:max_files]
    for p in paths:
        name = p.relative_to(root).as_posix()
        if p.stat().st_size > max_bytes:
            out.warnings.append(f"Skipped {name}: larger than {max_bytes // 1_000_000} MB.")
            continue
        text = p.read_text("utf-8", "replace")
        if p.suffix == ".map":
            out.files.extend(discover.from_source_map(text))
        elif not re.search(r"\.d\.[mc]?ts$", name):
            out.files.append(SourceFile(name, text, "local"))
    if not out.files:
        out.warnings.append("No JavaScript found.")
    return out
