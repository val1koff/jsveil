"""Command line interface."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from rich.console import Console

from jsveil import __version__, export, llm, replay
from jsveil.export import terminal
from jsveil.fetch import Collected, Crawler, FetchError, FetchOptions, collect_local
from jsveil.noise import DEFAULT_THRESHOLD
from jsveil.pipeline import Options, analyze


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="jsveil",
        description="Map the API hidden in a site's JavaScript. Use it only on systems you are allowed to test.",
    )
    p.add_argument("--version", action="version", version=f"jsveil {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scan", help="analyse a URL, a file or a directory")
    s.add_argument("target", help="URL of a page or script, or a local file or directory")
    s.add_argument("-o", "--output", type=Path, metavar="DIR", help="write OpenAPI, Burp scope, Markdown and JSON here")
    s.add_argument("--base-url", help="origin to assume for relative URLs (default: the target's own)")
    s.add_argument("--scope", action="append", default=[], metavar="HOST", help="extra in-scope host, repeatable")
    s.add_argument(
        "--strict-scope",
        action="store_true",
        help="only the exact target host and --scope hosts, not the target's other subdomains",
    )

    f = s.add_argument_group("fetching")
    f.add_argument(
        "-H",
        "--header",
        action="append",
        default=[],
        metavar="'K: V'",
        help="extra header, sent to in-scope hosts only",
    )
    f.add_argument("--proxy", help="HTTP proxy for downloads, e.g. http://127.0.0.1:8080")
    f.add_argument("--insecure", action="store_true", help="do not verify TLS certificates")
    f.add_argument("--timeout", type=float, default=20.0, metavar="SEC")
    f.add_argument("--concurrency", type=int, default=8, metavar="N")
    f.add_argument("--max-files", type=int, default=500, metavar="N")
    f.add_argument("--probe-maps", action="store_true", help="also try <script>.map when no source map is announced")

    n = s.add_argument_group("noise filter")
    n.add_argument(
        "--min-score",
        type=int,
        default=DEFAULT_THRESHOLD,
        metavar="0-100",
        help=f"keep endpoints from this score (default {DEFAULT_THRESHOLD})",
    )
    n.add_argument("--show-noise", action="store_true", help="list what was filtered, and why")
    n.add_argument("--llm", choices=[*llm.PRESETS, "claude", "custom"], help="let a model judge borderline candidates")
    n.add_argument("--llm-model", metavar="NAME")
    n.add_argument("--llm-url", metavar="URL", help="OpenAI-compatible base URL, e.g. http://localhost:8000/v1")

    o = s.add_argument_group("display")
    o.add_argument("--limit", type=int, default=60, metavar="N", help="rows to print (files always contain everything)")
    o.add_argument("--reveal-secrets", action="store_true", help="print and save secrets unmasked")
    o.add_argument("-q", "--quiet", action="store_true", help="print only warnings and the summary")

    r = sub.add_parser("replay", help="send recovered requests through Burp to fill its site map")
    r.add_argument("report", type=Path, help="report.json written by scan -o")
    r.add_argument("--proxy", default="http://127.0.0.1:8080", help="Burp listener (default %(default)s)")
    r.add_argument("--no-proxy", dest="proxy", action="store_const", const=None, help="send directly, without Burp")
    r.add_argument(
        "-H",
        "--header",
        action="append",
        default=[],
        metavar="'K: V'",
        help="extra header, sent to in-scope hosts only",
    )
    r.add_argument("--delay", type=float, default=0.1, metavar="SEC", help="pause between requests")
    r.add_argument(
        "--unsafe-methods", action="store_true", help="also send POST, PUT, PATCH and DELETE with sample data"
    )
    r.add_argument("--dry-run", action="store_true", help="print the requests without sending them")
    return p


def _headers(values: list[str]) -> dict[str, str]:
    out = {}
    for v in values:
        name, sep, value = v.partition(":")
        if not sep or not re.fullmatch(r"[\w!#$%&'*+.^`|~-]+", name.strip()):
            raise SystemExit(f"jsveil: invalid header {v!r}, expected 'Name: value'")
        out[name.strip()] = value.strip()
    return out


def _origin(value: str) -> str:
    parts = urlsplit(value if "://" in value else "https://" + value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SystemExit(f"jsveil: invalid --base-url {value!r}")
    return f"{parts.scheme}://{parts.netloc}"


def _collect(args: argparse.Namespace, console: Console) -> Collected:
    path = Path(args.target)
    if "://" not in args.target and path.exists():
        return collect_local(path)
    url = args.target if "://" in args.target else "https://" + args.target
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise FetchError(f"{args.target} is neither an existing path nor an http(s) URL")
    options = FetchOptions(
        scope=args.scope,
        strict_scope=args.strict_scope,
        headers=_headers(args.header),
        proxy=args.proxy,
        insecure=args.insecure,
        timeout=args.timeout,
        concurrency=max(1, args.concurrency),
        max_files=max(1, args.max_files),
        probe_maps=args.probe_maps,
    )
    with console.status("Downloading scripts…") as status:
        crawler = Crawler(url, options, lambda u: status.update(f"Downloading {terminal.clean(u)[-80:]}"))
        return crawler.run()


def scan(args: argparse.Namespace) -> int:
    console = Console(stderr=False)
    triage = None
    if args.llm:
        if not args.llm_model:
            raise SystemExit("jsveil: --llm needs --llm-model")
        try:
            triage = llm.Triage(llm.connect(args.llm, args.llm_model, args.llm_url))
        except llm.LLMError as exc:
            raise SystemExit(f"jsveil: {exc}") from exc
    try:
        collected = _collect(args, console)
    except FetchError as exc:
        print(f"jsveil: {exc}", file=sys.stderr)
        return 2
    base_url = _origin(args.base_url) if args.base_url else collected.base_url
    with console.status(f"Analysing {len(collected.files)} scripts…"):
        options = Options(base_url, args.scope, args.strict_scope, args.min_score, triage)
        report = analyze(args.target, collected.files, options)
    report.warnings[:0] = collected.warnings
    if base_url is None and args.output:
        report.warnings.append(
            "No base URL known: relative endpoints are exported under https://target.invalid. Set --base-url."
        )
    # Files first: `jsveil scan ... | head` must not cost the user the export.
    written = export.write_all(report, args.output, args.reveal_secrets) if args.output else []
    terminal.render(report, console, 0 if args.quiet else args.limit, args.show_noise, args.reveal_secrets)
    for path in written:
        console.print(f"[dim]wrote[/dim] {path}", highlight=False, soft_wrap=True)
    return 0 if collected.files else 1


def run_replay(args: argparse.Namespace) -> int:
    console = Console()
    try:
        report = replay.load(args.report.read_text("utf-8"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"jsveil: cannot read {args.report}: {exc}", file=sys.stderr)
        return 2
    requests = list(replay.plan(report, args.unsafe_methods))
    skipped = len(report.endpoints) - len(requests)
    if args.dry_run:
        for r in requests:
            print(f"{r.method} {terminal.clean(r.url)}")
        return 0

    def show(r: replay.PlannedRequest, outcome: str) -> None:
        console.print(
            f"{outcome:>8}  {r.method} {terminal.clean(r.url)}", markup=False, highlight=False, soft_wrap=True
        )

    answered = replay.run(requests, args.proxy, _headers(args.header), args.delay, show)
    via = f"via {args.proxy}" if args.proxy else "directly"
    console.print(f"{answered} of {len(requests)} requests answered {via}, {skipped} endpoints not sent")
    return 0 if answered or not requests else 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return scan(args) if args.command == "scan" else run_replay(args)
    except KeyboardInterrupt:
        return 130
    except httpx.InvalidURL as exc:
        print(f"jsveil: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
