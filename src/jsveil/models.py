"""Plain data types shared by every stage of the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Location:
    file: str
    line: int
    column: int

    def __str__(self) -> str:
        return f"{self.file}:{self.line}:{self.column}"


@dataclass
class Param:
    name: str
    location: str  # path | query | body | header
    type: str = "string"
    example: Any = None
    children: list[Param] = field(default_factory=list)

    def merge(self, other: Param) -> None:
        if self.type in ("string", "any") and other.type not in ("string", "any"):
            self.type = other.type
        if self.example is None:
            self.example = other.example
        merge_params(self.children, other.children)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "in": self.location, "type": self.type}
        if self.example is not None:
            out["example"] = self.example
        if self.children:
            out["children"] = [c.to_dict() for c in self.children]
        return out


def merge_params(into: list[Param], new: list[Param]) -> None:
    known = {(p.location, p.name): p for p in into}
    for p in new:
        key = (p.location, p.name)
        if key in known:
            known[key].merge(p)
        else:
            into.append(p)
            known[key] = p


@dataclass
class Endpoint:
    """One HTTP operation, merged from every place in the code that mentions it."""

    method: str
    path: str
    origin: str | None = None  # "https://host[:port]" when the code spells it out
    base_expr: str | None = None  # name of an unresolved base-URL variable
    params: list[Param] = field(default_factory=list)
    body_type: str | None = None  # json | form | multipart
    sinks: set[str] = field(default_factory=set)
    locations: list[Location] = field(default_factory=list)
    snippet: str = ""
    method_inferred: bool = False
    method_defaulted: bool = False  # the code never names a method, so GET applies
    open_ended: bool = False  # more path may follow: the code appends an unknown value
    context: str = ""  # property key or callee around a bare string
    vendor: bool = False
    third_party: bool = False
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    @property
    def url(self) -> str:
        return (self.origin or "") + self.path

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "method_inferred": self.method_inferred,
            "origin": self.origin,
            "base_expression": self.base_expr,
            "path": self.path,
            "params": [p.to_dict() for p in self.params],
            "body_type": self.body_type,
            "third_party": self.third_party,
            "vendor": self.vendor,
            "score": self.score,
            "reasons": self.reasons,
            "tags": self.tags,
            "sinks": sorted(self.sinks),
            "locations": [str(loc) for loc in self.locations],
        }


@dataclass
class GraphQLOperation:
    kind: str
    name: str
    variables: dict[str, str]
    fields: list[str]
    document: str
    location: Location

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "variables": self.variables,
            "fields": self.fields,
            "document": self.document,
            "location": str(self.location),
        }


@dataclass
class Secret:
    rule: str
    severity: str  # critical | high | medium | low | info
    value: str
    location: Location
    key: str = ""
    note: str = ""

    @property
    def masked(self) -> str:
        return mask(self.value)

    def to_dict(self, reveal: bool) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "key": self.key,
            "value": self.value if reveal else self.masked,
            "note": self.note,
            "location": str(self.location),
        }


def mask(value: str) -> str:
    if len(value) <= 12:
        return value[:2] + "*" * 6
    return f"{value[:6]}…{value[-3:]} ({len(value)} chars)"


@dataclass
class SourceFile:
    """One script to analyse. ``origin`` tells how we got hold of it."""

    name: str
    text: str
    origin: str = "bundle"  # bundle | inline | sourcemap | local


@dataclass
class Report:
    target: str
    base_url: str | None
    scope: list[str] = field(default_factory=list)  # hosts added by the user
    strict_scope: bool = False
    files: list[str] = field(default_factory=list)
    endpoints: list[Endpoint] = field(default_factory=list)
    third_party: list[Endpoint] = field(default_factory=list)
    filtered: list[Endpoint] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    graphql: list[GraphQLOperation] = field(default_factory=list)
    secrets: list[Secret] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self, reveal: bool = False) -> dict[str, Any]:
        return {
            "schema": 1,
            "target": self.target,
            "base_url": self.base_url,
            "scope": self.scope,
            "strict_scope": self.strict_scope,
            "files": self.files,
            "endpoints": [e.to_dict() for e in self.endpoints],
            "third_party": [e.to_dict() for e in self.third_party],
            "graphql": [g.to_dict() for g in self.graphql],
            "client_routes": self.routes,
            "secrets": [s.to_dict(reveal) for s in self.secrets],
            "filtered": [
                {
                    "method": e.method,
                    "url": e.url,
                    "score": e.score,
                    "reasons": e.reasons,
                    "location": str(e.locations[0]) if e.locations else None,
                }
                for e in self.filtered
            ],
            "warnings": self.warnings,
        }
