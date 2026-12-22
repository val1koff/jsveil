"""Recover GraphQL operations from query strings and precompiled documents."""

from __future__ import annotations

import re

from jsveil.evaluate import Program, Ref, string_value, unescape
from jsveil.jsmodel import Module
from jsveil.models import GraphQLOperation

_OPERATION = re.compile(r"\b(query|mutation|subscription)\s+([A-Za-z_]\w*)\s*(\([^)]*\))?\s*(?:@\w+[^{]*)?\{")
_VARIABLE = re.compile(r"\$(\w+)\s*:\s*([\w\[\]!]+)")


def _root_fields(body: str) -> list[str]:
    """Names selected at depth one of a selection set."""
    fields, depth, parens = [], 0, 0
    for token in re.finditer(r"[{}()]|\.\.\.\s*\w*|[A-Za-z_]\w*(\s*:\s*[A-Za-z_]\w*)?|\S", body):
        t = token.group(0)
        if t == "(":
            parens += 1
        elif t == ")":
            parens -= 1
        elif t == "{":
            depth += 1
        elif t == "}":
            depth -= 1
            if depth <= 0:
                break
        elif depth == 1 and parens == 0 and re.match(r"[A-Za-z_]", t):
            fields.append(t.split(":")[-1].strip())
    return fields


def from_strings(module: Module) -> list[GraphQLOperation]:
    out = []
    for node in module.graphql_nodes:
        text = unescape(module.text(node)[1:-1])
        for m in _OPERATION.finditer(text):
            fields = _root_fields(text[m.end() - 1 :])
            if not fields:
                continue
            out.append(
                GraphQLOperation(
                    kind=m.group(1),
                    name=m.group(2),
                    variables=dict(_VARIABLE.findall(m.group(3) or "")),
                    fields=fields,
                    document=" ".join(re.sub(r"\$\{[^}]*\}", "", text).split()),
                    location=module.location(node),
                )
            )
    return out


def from_documents(program: Program, module: Module) -> list[GraphQLOperation]:
    """graphql-tag loaders and codegen ship parsed ASTs: {kind: "OperationDefinition", ...}."""
    out = []
    for node, scope in module.objects:
        if b"OperationDefinition" not in module.src[node.start_byte : node.start_byte + 60]:
            continue
        program.budget = 5000
        ref = Ref(node, scope)

        def text_at(r: Ref, *path: str) -> str | None:
            found = program.follow([r], path, 0)
            return string_value(found[0]) if found else None

        def items(r: Ref, *path: str) -> list[Ref]:
            found = program.follow([r], path, 0)
            if not found or found[0].type != "array":
                return []
            return [found[0].at(c) for c in found[0].node.named_children]

        def type_name(r: Ref) -> str:
            """``[ID!]!`` is NonNullType(ListType(NonNullType(NamedType)))."""
            kind, inner = text_at(r, "kind"), program.follow([r], ("type",), 0)
            if kind == "NonNullType" and inner:
                return type_name(inner[0]) + "!"
            if kind == "ListType" and inner:
                return f"[{type_name(inner[0])}]"
            return text_at(r, "name", "value") or "Unknown"

        kind, name = text_at(ref, "operation"), text_at(ref, "name", "value")
        if kind is None or name is None:
            continue
        variables = {}
        for v in items(ref, "variableDefinitions"):
            var = text_at(v, "variable", "name", "value")
            declared = program.follow([v], ("type",), 0)
            if var:
                variables[var] = type_name(declared[0]) if declared else "Unknown"
        fields = [f for s in items(ref, "selectionSet", "selections") if (f := text_at(s, "name", "value"))]
        signature = ", ".join(f"${k}: {v}" for k, v in variables.items())
        document = f"{kind} {name}{f'({signature})' if signature else ''} {{ {' '.join(fields)} }}"
        out.append(GraphQLOperation(kind, name, variables, fields, document, module.location(node)))
    return out


def extract(program: Program) -> list[GraphQLOperation]:
    seen: dict[tuple[str, str], GraphQLOperation] = {}
    for module in program.modules:
        for op in from_strings(module) + from_documents(program, module):
            seen.setdefault((op.kind, op.name), op)
    return sorted(seen.values(), key=lambda o: (o.kind, o.name))
