"""Console output."""

from __future__ import annotations

import re

from rich.console import Console
from rich.table import Table
from rich.text import Text

from jsveil.export.markdown import describe_params
from jsveil.models import Endpoint, Report

_METHOD = {"GET": "green", "POST": "yellow", "PUT": "blue", "PATCH": "cyan", "DELETE": "red"}
_SEVERITY = {
    "critical": "bold white on red",
    "high": "bold red",
    "medium": "yellow",
    "low": "cyan",
    "info": "dim",
}


def clean(text: str) -> str:
    """Site content must not be able to drive the terminal with escape sequences."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", text)


def _path(e: Endpoint) -> Text:
    text = Text()
    if e.origin:
        text.append(clean(e.origin), "dim")
    elif e.base_expr:
        text.append(clean(f"{{{e.base_expr}}}"), "dim italic")
    for piece in re.split(r"(\{[^{}]*\})", clean(e.path)):
        text.append(piece, "magenta" if piece.startswith("{") else "bold")
    return text


def _endpoints(title: str, endpoints: list[Endpoint]) -> Table:
    table = Table(title=title, title_justify="left", title_style="bold", box=None, pad_edge=False, header_style="dim")
    table.add_column("Method", no_wrap=True)
    table.add_column("URL", overflow="fold", ratio=5)
    table.add_column("Parameters", overflow="fold", ratio=4)
    table.add_column("Score", justify="right", no_wrap=True)
    table.add_column("Tags", overflow="fold", ratio=2)
    for e in endpoints:
        method = Text(e.method + ("?" if e.method_inferred else ""), _METHOD.get(e.method, ""))
        table.add_row(
            method,
            _path(e),
            Text(clean(describe_params(e.params))),
            str(e.score),
            Text(", ".join(e.tags), "dim"),
        )
    return table


def render(report: Report, console: Console, limit: int = 60, show_noise: bool = False, reveal: bool = False) -> None:
    if report.secrets:
        table = Table(
            title="Potential secrets",
            title_justify="left",
            title_style="bold",
            box=None,
            pad_edge=False,
            header_style="dim",
        )
        for name in ("Severity", "Kind", "Value", "Note", "Source"):
            table.add_column(name, overflow="fold")
        for s in report.secrets:
            value = s.value if reveal else s.masked
            table.add_row(
                Text(s.severity, _SEVERITY[s.severity]),
                s.rule,
                Text(clean(f"{s.key} = {value}" if s.key else value)),
                Text(clean(s.note), "dim"),
                Text(clean(str(s.location).rsplit("/", 1)[-1]), "dim"),
            )
        console.print(table, "")
    shown = report.endpoints[:limit]
    if shown:
        console.print(_endpoints("API endpoints", shown))
        if len(report.endpoints) > limit:
            console.print(f"[dim]… and {len(report.endpoints) - limit} more in the report files[/dim]")
        console.print()
    if report.graphql:
        names = ", ".join(f"{g.kind} {g.name}" for g in report.graphql[:20])
        console.print(Text.assemble(("GraphQL operations: ", "bold"), clean(names)), "")
    if show_noise and report.filtered:
        table = Table(
            title="Filtered as noise",
            title_justify="left",
            title_style="bold",
            box=None,
            pad_edge=False,
            header_style="dim",
        )
        table.add_column("Score", justify="right")
        table.add_column("String", overflow="fold", ratio=3)
        table.add_column("Why", overflow="fold", ratio=4)
        for e in report.filtered[:limit]:
            table.add_row(str(e.score), Text(clean(e.url)), Text(clean("; ".join(e.reasons)), "dim"))
        console.print(table, "")
    for w in report.warnings:
        console.print(Text.assemble(("! ", "yellow"), clean(w)), soft_wrap=True)
    parts = [
        count(len(report.endpoints), "endpoint"),
        count(len(report.graphql), "GraphQL operation"),
        count(len(report.secrets), "potential secret"),
        count(len(report.routes), "client route"),
    ]
    summary = f"{count(len(report.files), 'script')} → {', '.join(parts)}; "
    summary += f"{count(len(report.filtered), 'string')} filtered as noise"
    console.print(Text(summary, "bold"), soft_wrap=True)


def count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")
