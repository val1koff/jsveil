"""Report writers."""

from __future__ import annotations

import json
from pathlib import Path

from jsveil.export import burp, markdown, openapi
from jsveil.models import Report


def write_all(report: Report, out: Path, reveal: bool = False) -> list[Path]:
    """Write every format into ``out``. Returns the files, most useful first."""
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    def save(name: str, content: str) -> None:
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, "utf-8")
        written.append(path)

    for origin, spec in openapi.build(report).items():
        save(f"openapi/{openapi.file_name(origin)}.json", json.dumps(spec, indent=2, ensure_ascii=False))
    save("burp-scope.json", json.dumps(burp.scope(report), indent=2))
    save("urls.txt", "".join(u + "\n" for u in burp.urls(report)))
    save("report.md", markdown.render(report, reveal))
    save("report.json", json.dumps(report.to_dict(reveal), indent=2, ensure_ascii=False))
    return written
