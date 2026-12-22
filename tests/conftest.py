from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from jsveil.models import Endpoint, Report, SourceFile
from jsveil.pipeline import Options, analyze

APP = Path(__file__).parent / "fixtures" / "app"


@dataclass
class Received:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


Reply = tuple[int, dict[str, str], str]


@dataclass
class Server:
    """Minimal HTTP server: a path-to-reply table and a log of what was asked."""

    routes: dict[str, Reply] = field(default_factory=dict)
    fallback: Callable[[Received], Reply] = lambda _: (404, {}, "")
    log: list[Received] = field(default_factory=list)
    url: str = ""

    def add(
        self, path: str, body: str, content_type: str = "text/javascript", status: int = 200, **headers: str
    ) -> None:
        extra = {k.replace("_", "-"): v for k, v in headers.items()}
        self.routes[path] = (status, {"Content-Type": content_type, **extra}, body)


@pytest.fixture
def make_server() -> Iterator[Callable[[], Server]]:
    running: list[ThreadingHTTPServer] = []

    def make() -> Server:
        state = Server()

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                request = Received(self.command, self.path, dict(self.headers), self.rfile.read(length))
                state.log.append(request)
                status, headers, body = state.routes.get(self.path) or state.fallback(request)
                payload = body.encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                if self.command != "HEAD":
                    with suppress(ConnectionError):  # the client may have read enough
                        self.wfile.write(payload)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = handle_any

            def log_message(self, *args: object) -> None:
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        running.append(httpd)
        state.url = f"http://127.0.0.1:{httpd.server_port}"
        return state

    yield make
    for httpd in running:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def server(make_server: Callable[[], Server]) -> Server:
    return make_server()


def run(*sources: str, base_url: str | None = "https://app.acme.test", **files: str) -> Report:
    """Analyse snippets. Keyword names become file names: ``client_js`` is ``client.js``."""
    inputs = [SourceFile(f"s{i}.js", s) for i, s in enumerate(sources)]
    inputs += [SourceFile(k.replace("_", "."), v) for k, v in files.items()]
    return analyze("test", inputs, Options(base_url=base_url))


def signature(e: Endpoint) -> str:
    return f"{e.method} {e.url}"


def found(*sources: str, **files: str) -> list[str]:
    return sorted(signature(e) for e in run(*sources, **files).endpoints)


def params(report: Report, where: str) -> dict[str, list[str]]:
    return {signature(e): [p.name for p in e.params if p.location == where] for e in report.endpoints}
