"""Glue: source files in, report out."""

from __future__ import annotations

import gc
from collections.abc import Callable
from dataclasses import dataclass, field

from jsveil import graphql, noise, secrets
from jsveil.evaluate import Program
from jsveil.extract import Extractor
from jsveil.hosts import HostScope, hostname, is_local
from jsveil.jsmodel import Module
from jsveil.models import Endpoint, Report, SourceFile

Triage = Callable[[list[Endpoint], int], list[str]]


@dataclass
class Options:
    base_url: str | None = None
    scope: list[str] = field(default_factory=list)
    strict_scope: bool = False
    threshold: int = noise.DEFAULT_THRESHOLD
    triage: Triage | None = None


def analyze(target: str, files: list[SourceFile], options: Options) -> Report:
    report = Report(target, options.base_url, options.scope, options.strict_scope, files=[f.name for f in files])
    # Millions of small, long-lived objects: the cyclic GC only slows this down.
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        modules = [Module(f.name, f.text, f.origin) for f in files]
        program = Program(modules)
        extractor = Extractor(program)
        endpoints = extractor.run()
        report.graphql = graphql.extract(program)
        report.secrets = secrets.scan_all(modules)
    finally:
        if was_enabled:
            gc.enable()
    report.routes = sorted(extractor.routes)
    if extractor.exhausted:
        report.warnings.append("Call-site expansion hit its limit; some wrapped requests may be missing.")
    _classify(report, endpoints, options)
    return report


def _classify(report: Report, endpoints: list[Endpoint], options: Options) -> None:
    scope = HostScope(options.base_url, options.scope, options.strict_scope)
    routes = set(report.routes)
    for e in endpoints:
        host = hostname(e.origin)
        if is_local(host) and scope.base_host != host:
            # A developer default such as http://localhost:3000: production uses the target's origin.
            e.base_expr, e.origin, host = e.origin, None, ""
        e.vendor = bool(e.locations) and noise.is_vendor_file(e.locations[0].file)
        e.third_party = bool(host) and not scope.contains(host)
        noise.score(e)
        if e.sinks == {"string"} and e.path.rstrip("/") in routes:
            e.score = min(e.score, 20)
            e.reasons.append("also a client-side route")

    if options.triage is not None:
        report.warnings.extend(options.triage(endpoints, options.threshold))

    for e in endpoints:
        if e.score < options.threshold:
            report.filtered.append(e)
        elif e.third_party:
            report.third_party.append(e)
        else:
            report.endpoints.append(e)
    for group in (report.endpoints, report.third_party):
        group.sort(key=lambda e: (e.origin or "", e.path, e.method))
    report.filtered.sort(key=lambda e: -e.score)
    hosts = sorted({hostname(e.origin) for e in report.third_party} - {""})
    unknown = [h for h in hosts if not noise.is_third_party(h)]
    if unknown:
        report.warnings.append(
            "Other hosts, left out of the Burp export (add with --scope): "
            + ", ".join(unknown[:4])
            + (f" and {len(unknown) - 4} more, see the report" if len(unknown) > 4 else "")
        )
