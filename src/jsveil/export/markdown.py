"""Human-readable report."""

from __future__ import annotations

from jsveil.models import Endpoint, Param, Report


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("`", "'").replace("\n", " ")


def _code(text: str) -> str:
    return f"`{_cell(text)}`" if text else ""


def describe_params(params: list[Param]) -> str:
    groups = []
    for where in ("query", "body", "header"):
        names = [p.name for p in params if p.location == where]
        if names:
            groups.append(f"{where}: {', '.join(names)}")
    return "; ".join(groups)


def _table(endpoints: list[Endpoint]) -> list[str]:
    lines = ["| Method | URL | Parameters | Score | Tags | Source |", "|---|---|---|---|---|---|"]
    for e in endpoints:
        base = "" if e.origin or not e.base_expr else f"{{{e.base_expr}}}"
        method = e.method + ("?" if e.method_inferred else "")
        source = str(e.locations[0]) if e.locations else ""
        cells = [
            method,
            _code(base + e.url),
            _code(describe_params(e.params)),
            str(e.score),
            ", ".join(e.tags),
            _code(source),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def render(report: Report, reveal: bool = False) -> str:
    out = [f"# API map of {_cell(report.target)}", ""]
    out += [
        f"{len(report.files)} scripts, {len(report.endpoints)} endpoints, {len(report.secrets)} potential secret(s), "
        f"{len(report.filtered)} strings filtered as noise.",
        "",
    ]
    if report.warnings:
        out += ["## Warnings", "", *(f"- {_cell(w)}" for w in report.warnings), ""]
    if report.secrets:
        out += [
            "## Potential secrets",
            "",
            "| Severity | Kind | Value | Note | Source |",
            "|---|---|---|---|---|",
        ]
        for s in report.secrets:
            value = s.value if reveal else s.masked
            key = f"{s.key} = " if s.key else ""
            out.append(
                f"| {s.severity} | {s.rule} | {_code(key + value)} | {_cell(s.note)} | {_code(str(s.location))} |"
            )
        out.append("")
    out += [
        "## Endpoints",
        "",
        "`GET?` marks a guessed method. `{name}` in front of a path is an unresolved base URL.",
        "",
    ]
    out += [*_table(report.endpoints), ""]
    if report.graphql:
        out += ["## GraphQL operations", ""]
        for g in report.graphql:
            args = ", ".join(f"${k}: {v}" for k, v in g.variables.items())
            out.append(f"- {g.kind} {_code(f'{g.name}({args})')}: {_cell(', '.join(g.fields))}")
        out.append("")
    if report.third_party:
        out += ["## Requests to other hosts", "", *_table(report.third_party), ""]
    if report.routes:
        out += ["## Client-side routes", "", *(f"- {_code(r)}" for r in report.routes), ""]
    return "\n".join(out)
