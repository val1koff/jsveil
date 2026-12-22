"""Static evaluation of JavaScript expressions, just deep enough to rebuild URLs and payloads.

``resolve`` follows names to the expression that defines them. ``strings`` folds an expression into
literal text and holes (runtime values). Both understand function arguments through an ``Env``, which
is how a call such as ``get("/users")`` reaches the ``fetch(BASE + path)`` inside a wrapper.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import product

from tree_sitter import Node

from jsveil.jsmodel import FUNCTIONS, Binding, Cls, Func, Module, Scope

MAX_DEPTH = 14
MAX_ALTERNATIVES = 6

Env = dict[int, "list[Ref]"]  # Func node id -> call arguments


@dataclass(eq=False)
class Ref:
    """An expression together with everything needed to evaluate it later."""

    node: Node
    scope: Scope
    env: Env = field(default_factory=dict)
    const: str | None = None  # synthetic value, used to enumerate webpack chunk ids

    @property
    def module(self) -> Module:
        return self.scope.module

    @property
    def type(self) -> str:
        return self.node.type if self.const is None else "const"

    @property
    def text(self) -> str:
        return self.module.text(self.node)

    def at(self, node: Node) -> Ref:
        return Ref(node, self.scope, self.env)

    def child(self, name: str) -> Ref | None:
        node = self.node.child_by_field_name(name)
        return None if node is None else self.at(node)

    def args(self) -> list[Ref]:
        node = self.node.child_by_field_name("arguments")
        if node is None or node.type != "arguments":
            return []
        return [self.at(c) for c in node.named_children if c.type != "comment"]


@dataclass(frozen=True)
class Hole:
    """A value only known at runtime. ``query`` marks a serialised query string."""

    name: str
    query: tuple[Ref | str, ...] | None = None


Part = str | Hole
Value = tuple[Part, ...]

_UNWRAP = {
    "parenthesized_expression",
    "await_expression",
    "as_expression",
    "satisfies_expression",
    "non_null_expression",
    "spread_element",
}
_PASS_ARG = {"encodeURIComponent", "encodeURI", "String", "decodeURIComponent", "escape", "unref", "toValue"}
_PASS_SELF = {"toString", "trim", "toLowerCase", "replace", "replaceAll", "valueOf", "normalize", "slice"}
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
_ESCAPE = re.compile(r"\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|\r?\n|.)", re.S)
_EXTENSIONS = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", "/index.ts", "/index.tsx", "/index.js")


def unescape(text: str) -> str:
    def sub(m: re.Match[str]) -> str:
        e = m.group(1)
        if e[0] in "ux" and len(e) > 1:
            code = int(e[1:].strip("{}"), 16)
            return chr(code) if code < 0x110000 else ""
        return "" if e in ("\n", "\r\n") else _ESCAPES.get(e, e)

    return _ESCAPE.sub(sub, text) if "\\" in text else text


def string_value(ref: Ref) -> str | None:
    """Exact value of a string literal without substitutions."""
    if ref.const is not None:
        return ref.const
    if ref.type == "string" or (
        ref.type == "template_string" and not any(c.type == "template_substitution" for c in ref.node.named_children)
    ):
        return unescape(ref.text[1:-1])
    return None


_WEBPACK_LOADER = re.compile(r"=\s*\{(?:id:[^{}]*|[\s\w:,!]*)?exports:\s*\{\}\s*\}")


class Program:
    """All modules of a target, linked together."""

    def __init__(self, modules: list[Module]):
        self.modules = modules
        self.by_name = {m.name: m for m in modules}
        self.by_basename: dict[str, list[Module]] = {}
        for m in modules:
            self.by_basename.setdefault(posixpath.basename(m.name.split("?")[0]), []).append(m)
        self.webpack: dict[str, Func] = {}
        for m in modules:
            for key, func in m.webpack_modules.items():
                self.webpack.setdefault(key, func)
        self.inline_classes: dict[int, Ref] = {}
        self.super_calls: list[Ref] = []
        self._class_names: dict[int, set[str]] | None = None
        self.calls_by_name: dict[str, list[Ref]] = {}
        for m in modules:
            for node, scope in m.calls:
                name = self._callee_name(m, node)
                ctor = node.child_by_field_name("constructor")
                if ctor is not None and ctor.type == "class":
                    self.inline_classes[ctor.id] = Ref(node, scope)
                callee = node.child_by_field_name("function")
                if callee is not None and callee.type == "super":
                    self.super_calls.append(Ref(node, scope))
                if name:
                    self.calls_by_name.setdefault(name, []).append(Ref(node, scope))
        self._aliases: dict[tuple[str, int], set[str]] | None = None
        self._calls_opaque = False
        self._factories: dict[int, list[Ref]] | None = None
        self.late_props: dict[int, dict[str, tuple[Node, Scope]]] = {}  # object literal -> later writes
        for m in modules:
            for cls in m.classes.values():
                for name, written in cls.field_props.items():
                    for node, _ in cls.fields.get(name, []):
                        if node.type == "object":
                            self.late_props[node.id] = written
        self.free: set[Func] = set()  # functions whose parameters stayed unknown
        self.touched: set[tuple[str, int]] = set()  # literals used so far
        self.budget = 0
        self._sites: dict[str, dict[int, list[Ref]]] = {}
        self._exports: dict[tuple[str, str], Ref | None] = {}

    @staticmethod
    def _callee_name(m: Module, node: Node) -> str | None:
        callee = node.child_by_field_name("function") or node.child_by_field_name("constructor")
        while callee is not None and callee.type in ("parenthesized_expression", "sequence_expression"):
            callee = callee.named_children[-1] if callee.named_children else None
        if callee is None:
            return None
        if callee.type == "member_expression":
            callee = callee.child_by_field_name("property")
        if callee is None or callee.type not in (
            "identifier",
            "property_identifier",
            "private_property_identifier",
        ):
            return None
        return m.text(callee)

    # -- module linking -----------------------------------------------------

    def find_module(self, spec: str, importer: Module) -> Module | None:
        spec = spec.split("?")[0]
        if spec.startswith("."):
            base = posixpath.dirname(importer.name.split("?")[0])
            scheme, sep, rest = base.partition("://")
            path = posixpath.normpath(posixpath.join(rest if sep else base, spec))
            path = f"{scheme}://{path}" if sep else path
            for ext in _EXTENSIONS:
                if path + ext in self.by_name:
                    return self.by_name[path + ext]
        elif not spec.startswith(("@/", "~/", "/")):
            return None
        tail = spec.lstrip("@~./")
        for ext in _EXTENSIONS:
            for m in self.by_basename.get(posixpath.basename(tail + ext), []):
                if m is not importer and m.name.split("?")[0].endswith("/" + tail + ext):
                    return m
        return None

    def export_of(self, module: Module, name: str) -> Ref | None:
        key = (module.name, name)
        if key not in self._exports:
            self._exports[key] = self._find_export(module, name, set())
        return self._exports[key]

    def _find_export(self, module: Module, name: str, seen: set[tuple[str, str]]) -> Ref | None:
        if name in module.exports:
            node, scope = module.exports[name]
            return Ref(node, scope)
        if (module.name, name) in seen:
            return None
        seen.add((module.name, name))
        for public, source_name, spec in module.reexports:
            if public in (None, name):
                target = self.find_module(spec, module)
                if target is not None:
                    found = self._find_export(target, name if public is None else source_name, seen)
                    if found is not None:
                        return found
        return None

    # -- resolve ------------------------------------------------------------

    def resolve(self, ref: Ref, depth: int = 0) -> list[Ref]:
        """Follow names, properties and calls to defining expressions. Returns alternatives."""
        self.budget -= 1
        if depth > MAX_DEPTH or self.budget < 0 or ref.const is not None:
            return [ref]
        t = ref.type
        if t in _UNWRAP and ref.node.named_children:
            return self.resolve(ref.at(ref.node.named_children[0]), depth + 1)
        if t == "sequence_expression":
            return self.resolve(ref.at(ref.node.named_children[-1]), depth + 1)
        if t in ("identifier", "shorthand_property_identifier"):
            b = ref.scope.lookup(ref.text)
            return self.resolve_binding(b, ref, depth) if b is not None else [ref]
        if t in ("member_expression", "subscript_expression"):
            name = self.member_name(ref, depth)
            obj = ref.child("object")
            if name is None or obj is None:
                return [ref]
            if obj.type == "identifier" and obj.text == "arguments":
                return self._argument(ref, int(name) if name.isdigit() else -1, depth)
            found = self.follow(self.resolve(obj, depth + 1), (name,), depth)
            return found or [ref]
        if t == "ternary_expression":
            branch = self._known_condition(ref.child("condition"), depth)
            picks = ["consequence", "alternative"]
            if branch is not None:
                picks = picks[:1] if branch else picks[1:]
            return self._alternatives([ref.child(p) for p in picks], ref, depth)
        if t == "binary_expression":
            op = self._operator(ref)
            if op in ("||", "??"):
                return self._alternatives([ref.child("left"), ref.child("right")], ref, depth)
            if op == "&&":
                return self._alternatives([ref.child("right")], ref, depth)
            return [ref]
        if t == "assignment_expression":
            return self._alternatives([ref.child("right")], ref, depth)
        if t == "call_expression":
            return self._resolve_call(ref, depth) or [ref]
        if t in FUNCTIONS and (func := ref.module.funcs.get(ref.node.id)) is not None and func.getter:
            values = self._alternatives([Ref(n, s, ref.env) for n, s in func.returns[:4]], ref, depth)
            # An unresolved call says less than the name of the property.
            return [v for v in values if v.type != "call_expression"] or [ref]
        return [ref]

    def _argument(self, ref: Ref, index: int, depth: int) -> list[Ref]:
        """``arguments[1]``: how Babel compiles default parameters."""
        func = ref.scope.func
        if func is None or index < 0:
            return [ref]
        args = ref.env.get(func.node.id)
        if args is None:
            self.free.add(func)
        elif index < len(args):
            return self.resolve(args[index], depth + 1)
        return [ref]

    def _alternatives(self, refs: Iterable[Ref | None], fallback: Ref, depth: int) -> list[Ref]:
        out: list[Ref] = []
        for r in refs:
            if r is not None and not _is_undefined(r):
                out.extend(self.resolve(r, depth + 1))
        return out[:MAX_ALTERNATIVES] or [fallback]

    @staticmethod
    def _operator(ref: Ref) -> str:
        op = ref.node.child_by_field_name("operator")
        return op.type if op is not None else ""

    def _known_condition(self, cond: Ref | None, depth: int) -> bool | None:
        """Decide `"x" === id` style tests. Webpack picks chunk names with them."""
        while cond is not None and cond.type == "parenthesized_expression":
            cond = cond.at(cond.node.named_children[0])
        if cond is None or cond.type != "binary_expression" or self._operator(cond) not in ("===", "=="):
            return None
        sides = [cond.child("left"), cond.child("right")]
        values = []
        for side in sides:
            if side is None:
                return None
            r = self.resolve(side, depth + 1)[0]
            v = string_value(r)
            values.append(r.text if v is None and r.type == "number" else v)
        return None if None in values else values[0] == values[1]

    @staticmethod
    def _bound(b: Binding, args: list[Ref], ref: Ref) -> Ref:
        """The argument passed for parameter ``b``. It may mention parameters known further out."""
        assert b.func is not None
        arg = args[b.index]
        outer = {k: v for k, v in ref.env.items() if k != b.func.node.id}
        return Ref(arg.node, arg.scope, {**outer, **arg.env}) if outer else arg

    def origin(self, ref: Ref) -> Ref:
        """Follow parameters back to the variable a caller passed, without evaluating it."""
        for _ in range(12):
            b = ref.scope.lookup(ref.text) if ref.type == "identifier" else None
            if b is None or b.kind != "param" or b.func is None or b.path or b.fields:
                break
            args = ref.env.get(b.func.node.id)
            if args is None or b.index >= len(args):
                break
            ref = self._bound(b, args, ref)
        return ref

    def resolve_binding(self, b: Binding, ref: Ref, depth: int) -> list[Ref]:
        if b.kind == "param" and b.func is not None:
            args = ref.env.get(b.func.node.id)
            if args is not None and b.index < len(args):
                arg = self._bound(b, args, ref)
                if not b.path:
                    return self.resolve(arg, depth + 1)
                found = self.follow(self.resolve(arg, depth + 1), b.path, depth)
                if found:
                    return found
            elif args is None:
                self.free.add(b.func)
        if b.func is not None and b.kind == "func":
            return [Ref(b.func.node, b.func.scope, ref.env)]
        if b.cls is not None:
            return [Ref(b.cls.node, b.cls.scope, ref.env)]
        if b.imported is not None:
            spec, name = b.imported
            target = self.find_module(spec, ref.module)
            if target is None or name == "*":
                return [ref]
            exported = self.export_of(target, name)
            return self.resolve(exported, depth + 1) if exported is not None else [ref]
        out: list[Ref] = []
        for node, scope, path in b.inits[:4]:
            if node.id == ref.node.id:
                continue
            init = Ref(node, scope, ref.env)
            if _is_undefined(init):
                continue
            targets = self.resolve(init, depth + 1)
            out.extend(self.follow(targets, path, depth) if path else targets)
        return out[:MAX_ALTERNATIVES] or [ref]

    def member_name(self, ref: Ref, depth: int = 0) -> str | None:
        prop = ref.child("property")
        if prop is not None:
            return prop.text
        index = ref.child("index")
        if index is None:
            return None
        for r in self.resolve(index, depth + 1):
            v = string_value(r)
            if v is not None:
                return v
            if r.type == "number":
                return r.text
        return None

    def follow(self, refs: list[Ref], path: tuple[str, ...], depth: int) -> list[Ref]:
        for name in path:
            step: list[Ref] = []
            for r in refs:
                step.extend(self.prop(r, name, depth + 1))
            refs = step[:MAX_ALTERNATIVES]
        return refs

    def prop(self, ref: Ref, name: str, depth: int = 0) -> list[Ref]:
        """Value of ``ref.name`` as resolved alternatives, or [] when unknown."""
        self.budget -= 1
        if depth > MAX_DEPTH or self.budget < 0:
            return []
        t = ref.type
        if t == "object":
            found = self.props(ref, depth, only=name).get(name)
            return self.resolve(found, depth + 1) if found is not None else []
        if t == "array" and name.isdigit():
            items = ref.node.named_children
            return self.resolve(ref.at(items[int(name)]), depth + 1) if int(name) < len(items) else []
        if t == "this" and ref.scope.cls is not None:
            return self._class_member(ref.scope.cls, name, ref.env, depth)
        if t == "new_expression":
            ctor = ref.child("constructor")
            for c in self.resolve(ctor, depth + 1) if ctor is not None else []:
                cls = c.module.classes.get(c.node.id)
                if cls is not None:
                    env = {**ref.env}
                    init = self.constructor(cls)
                    if init is not None:
                        env[init.node.id] = ref.args()
                    return self._class_member(cls, name, env, depth)
                es5 = c.module.object_binding.get(c.node.id)
                if es5 is not None and name in es5.props:
                    node, scope = es5.props[name]
                    return self.resolve(Ref(node, scope, ref.env), depth + 1)
            return []
        if t in ("class", "class_declaration"):
            cls = ref.module.classes.get(ref.node.id)
            return self._class_member(cls, name, ref.env, depth) if cls is not None else []
        if t == "identifier":
            b = ref.scope.lookup(ref.text)
            if b is not None and b.imported is not None and b.imported[1] == "*":
                target = self.find_module(b.imported[0], ref.module)
                exported = self.export_of(target, name) if target is not None else None
                return self.resolve(exported, depth + 1) if exported is not None else []
            if b is not None and name in b.props:
                node, scope = b.props[name]
                return self.resolve(Ref(node, scope, ref.env), depth + 1)
        if t == "call_expression":
            wp = self._webpack_require(ref, depth)
            if wp is not None and name in wp.webpack_exports:
                node, scope = wp.webpack_exports[name]
                return self.resolve(Ref(node, scope), depth + 1)
            service = self._injected(ref, depth)
            if service is not None:
                return self._class_member(service, name, ref.env, depth)
            args = ref.args()
            if len(args) > 1 and args[0].type == "object":
                for o in self.objects(ref, depth):
                    found = self.props(o, depth, only=name).get(name)
                    if found is not None:
                        return self.resolve(found, depth + 1)
        b2 = ref.module.object_binding.get(ref.node.id)
        if b2 is not None and name in b2.props:
            node, scope = b2.props[name]
            return self.resolve(Ref(node, scope, ref.env), depth + 1)
        return []

    @property
    def factories(self) -> dict[int, list[Ref]]:
        """Classes built by Angular's injector, with what it passes to their constructor.

        Every injectable is compiled to ``static ɵfac = t => new (t || Service)(inject(Dep), ...)``.
        """
        if self._factories is None:
            self._factories = {}
            saved, saved_free = self.budget, set(self.free)
            for m in self.modules:
                for node, scope in m.calls:
                    ctor = node.child_by_field_name("constructor")
                    if ctor is None or ctor.type != "parenthesized_expression" or not ctor.named_children:
                        continue
                    choice = Ref(ctor.named_children[0], scope)
                    fallback = choice.child("right")
                    if choice.type != "binary_expression" or self._operator(choice) != "||" or fallback is None:
                        continue
                    given = choice.child("left")
                    b = scope.lookup(given.text) if given is not None and given.type == "identifier" else None
                    if (
                        b is None
                        or b.kind != "param"
                        or b.func is not scope.func
                        or b.func is None
                        or b.func.params != 1
                    ):
                        continue
                    self.budget = 50
                    for r in self.resolve(fallback):
                        if r.node.id in r.module.classes:
                            self._factories.setdefault(r.node.id, Ref(node, scope).args())
            self.budget, self.free = saved, saved_free
        return self._factories

    def _injected(self, ref: Ref, depth: int) -> Cls | None:
        """The service behind ``inject(Service)``, whatever the minifier called ``inject``."""
        if not self.factories:
            return None
        args = ref.args()
        if not 1 <= len(args) <= 2 or args[0].type not in ("identifier", "member_expression"):
            return None
        for r in self.resolve(args[0], depth + 1):
            if r.node.id in self.factories:
                return r.module.classes.get(r.node.id)
        return None

    def _class_member(self, cls: Cls, name: str, env: Env, depth: int) -> list[Ref]:
        provided = self.factories.get(cls.node.id)
        init = cls.methods.get("constructor")
        if provided and init is not None and init.node.id not in env:
            env = {**env, init.node.id: provided}
        method = cls.methods.get(name)
        if method is not None:
            return self.resolve(Ref(method.node, method.scope, env), depth + 1)
        out: list[Ref] = []
        for node, scope in cls.fields.get(name, [])[:3]:
            out.extend(self.resolve(Ref(node, scope, env), depth + 1))
        if out or cls.superclass is None:
            return out
        for parent in self.resolve(Ref(cls.superclass, cls.scope, env), depth + 1):
            up = parent.module.classes.get(parent.node.id)
            if up is not None and up is not cls:
                return self._class_member(up, name, env, depth + 1)
        return []

    def props(self, ref: Ref, depth: int = 0, only: str | None = None) -> dict[str, Ref]:
        """Properties of an object literal, following spreads and later ``x.key = value`` writes."""
        out: dict[str, Ref] = {}
        for child in ref.node.named_children:
            t = child.type
            if t == "pair":
                key, value = child.child_by_field_name("key"), child.child_by_field_name("value")
                if key is None or value is None or key.type == "computed_property_name":
                    continue
                name = ref.module.text(key)
                out[unescape(name[1:-1]) if key.type == "string" else name] = ref.at(value)
            elif t == "shorthand_property_identifier":
                out[ref.module.text(child)] = ref.at(child)
            elif t == "method_definition":
                key = child.child_by_field_name("name")
                func = ref.module.funcs.get(child.id)
                if key is not None and func is not None:
                    out[ref.module.text(key).strip("\"'")] = Ref(child, func.scope, ref.env)
            elif t == "spread_element" and depth < MAX_DEPTH and child.named_children:
                for target in self.resolve(ref.at(child.named_children[0]), depth + 1):
                    for r in self.objects(target, depth + 1):
                        for k, v in self.props(r, depth + 1).items():
                            out.setdefault(k, v)
        b = ref.module.object_binding.get(ref.node.id)
        if b is not None:
            for k, (node, scope) in b.props.items():
                out.setdefault(k, Ref(node, scope, ref.env))
        for k, (node, scope) in self.late_props.get(ref.node.id, {}).items():
            out.setdefault(k, Ref(node, scope, ref.env))
        return out if only is None else {k: v for k, v in out.items() if k == only}

    def _signal(self, ref: Ref, depth: int) -> list[Ref]:
        """``this.form()`` reads a signal. Returns the initial value in ``this.form = signal({...})``."""
        getter = ref.child("function") if ref.type == "call_expression" else None
        if getter is None or getter.type != "member_expression" or ref.args():
            return []
        self._calls_opaque = True
        found = self.resolve(getter, depth + 1)
        self._calls_opaque = False
        return [g.args()[0] for g in found if g.type == "call_expression" and g.args()]

    def objects(self, ref: Ref, depth: int = 0) -> list[Ref]:
        """Object literals behind an expression, looking through Object.assign and spread helpers."""
        out: list[Ref] = []
        for initial in self._signal(ref, depth) if depth < 6 else []:
            out.extend(self.objects(initial, depth + 2))
        if out:
            return out[:MAX_ALTERNATIVES]
        for r in self.resolve(ref, depth + 1):
            if r.type == "object":
                out.append(r)
            elif r.type == "call_expression" and depth < 6:
                for arg in r.args()[:4]:
                    out.extend(self.objects(arg, depth + 2))
        return out[:MAX_ALTERNATIVES]

    # -- calls --------------------------------------------------------------

    def _webpack_require(self, ref: Ref, depth: int) -> Func | None:
        """``require(123)``: the third parameter of a webpack module, or, in an entry module inlined
        next to the runtime, the runtime's own loader function."""
        callee, args = ref.child("function"), ref.args()
        if not self.webpack or callee is None or callee.type != "identifier" or len(args) != 1:
            return None
        if args[0].type not in ("number", "string", "template_string"):
            return None
        b = callee.scope.lookup(callee.text)
        if b is None:
            return None
        if b.kind == "func" and b.func is not None:
            if not _WEBPACK_LOADER.search(b.func.module.text(b.func.node)[:400]):
                return None
        elif b.kind != "param" or b.index != 2:
            return None
        return self.webpack.get(args[0].text.strip("\"'`"))

    def callees(self, ref: Ref, depth: int = 0) -> list[Func]:
        """Functions a call expression can reach."""
        callee = ref.child("function") or ref.child("constructor")
        if callee is None:
            return []
        out = []
        for r in self.resolve(callee, depth + 1):
            func = r.module.funcs.get(r.node.id)
            if func is not None:
                out.append(func)
            elif ref.type == "new_expression":
                cls = r.module.classes.get(r.node.id)
                init = self.constructor(cls) if cls is not None else None
                if init is not None:
                    out.append(init)
        return out

    def superclass(self, cls: Cls) -> Cls | None:
        if cls.superclass is None:
            return None
        for r in self.resolve(Ref(cls.superclass, cls.scope), MAX_DEPTH - 6):
            up = r.module.classes.get(r.node.id)
            if up is not None and up is not cls:
                return up
        return None

    def constructor(self, cls: Cls) -> Func | None:
        """The constructor that ``new cls()`` runs, own or inherited."""
        current: Cls | None = cls
        for _ in range(6):
            if current is None or "constructor" in current.methods:
                break
            current = self.superclass(current)
        return current.methods.get("constructor") if current is not None else None

    def _constructor_sites(self, func: Func) -> list[Ref]:
        """``new Foo()``, ``new Subclass()``, ``new class {}()`` and ``super()`` calls that run ``func``."""
        if self._class_names is None:
            self._class_names = {}
            for m in self.modules:
                names: dict[int, set[str]] = {}
                for name, b in m.root.bindings.items():
                    if b.cls is not None:
                        names.setdefault(b.cls.node.id, set()).add(name)
                for node_id, cls in m.classes.items():
                    self.budget = 100
                    init = self.constructor(cls)
                    if init is None:
                        continue
                    known = set(names.get(node_id, ()))
                    known |= {b.name for b in (m.object_binding.get(node_id),) if b is not None}
                    ident = cls.node.child_by_field_name("name")
                    if ident is not None:
                        known.add(m.text(ident))
                    known |= self._public_names(m, node_id, known)
                    self._class_names.setdefault(init.node.id, set()).update(known)
        out = []
        for site in self.inline_classes.values():
            self.budget = 200
            if site.node.child_by_field_name("constructor") is not None and func in self.callees(site):
                out.append(site)
        for site in self.super_calls:
            self.budget = 200
            up = self.superclass(site.scope.cls) if site.scope.cls is not None else None
            if up is not None and self.constructor(up) is func:
                out.append(site)
        for name in sorted(self._class_names.get(func.node.id, ())):
            out.extend(self._sites_of(name).get(func.node.id, []))
        return out

    def _resolve_call(self, ref: Ref, depth: int) -> list[Ref]:
        callee = ref.child("function")
        if callee is None or depth > MAX_DEPTH - 2:
            return []
        if callee.type == "member_expression":
            obj = callee.child("object")
            if obj is not None and obj.text == "Object" and callee.text in ("Object.freeze", "Object.seal"):
                args = ref.args()
                return self.resolve(args[0], depth + 1) if args else []
        if self._webpack_require(ref, depth) is not None or self._injected(ref, depth) is not None:
            return [ref]
        if self._calls_opaque:
            return []
        out: list[Ref] = []
        for func in self.callees(ref, depth)[:2]:
            if func.node.id in ref.env:  # recursion
                continue
            args = ref.args()
            if len(args) > 1 and args[0].type == "object" and self._returns_first_param(func):
                return [ref]  # a compiled `{...a, ...b}`: objects() merges the arguments
            env = {**ref.env, func.node.id: args}
            for node, scope in func.returns[:4]:
                r = Ref(node, scope, env)
                if not _is_undefined(r):
                    out.extend(self.resolve(r, depth + 2))
        return out[:MAX_ALTERNATIVES]

    @staticmethod
    def _returns_first_param(func: Func) -> bool:
        for node, scope in func.returns:
            b = scope.lookup(func.module.text(node)) if node.type == "identifier" else None
            if b is not None and b.kind == "param" and b.func is func and b.index == 0 and not b.path:
                return True
        return False

    def call_sites(self, func: Func, limit: int = 2000) -> list[Ref]:
        """Every call in the program that provably reaches ``func``."""
        names = func.names | self._public_names(func.module, func.node.id, func.names)
        around: Scope | None = func.scope
        while around is not None:  # the webpack module that contains the function
            if around.is_function and around.func is not None and around.func.webpack_exports:
                names |= {
                    public
                    for public, (node, _) in around.func.webpack_exports.items()
                    if node.id == func.node.id or func.module.text(node) in func.names
                }
            around = around.parent
        out: list[Ref] = []
        if "constructor" in names:
            saved, saved_free = self.budget, set(self.free)
            out.extend(self._constructor_sites(func))
            self.budget, self.free = saved, saved_free
            names.discard("constructor")
        for name in sorted(names):
            out.extend(self._sites_of(name).get(func.node.id, []))
        return out[:limit]

    def _public_names(self, module: Module, node_id: int, names: set[str]) -> set[str]:
        """What a function or class is called outside: its export names, and its names where it is imported."""
        if self._aliases is None:
            self._aliases = {}
            for m in self.modules:
                for local, b in m.root.bindings.items():
                    target = self.find_module(b.imported[0], m) if b.imported is not None else None
                    exported = self.export_of(target, b.imported[1]) if target is not None and b.imported else None
                    if exported is not None:
                        self._aliases.setdefault((exported.module.name, exported.node.id), set()).add(local)
        out: set[str] = set()
        for public, (node, _) in module.exports.items():
            if node.id == node_id or module.text(node) in names:
                out |= {public} | self._aliases.get((module.name, node.id), set())
        return out

    def _sites_of(self, name: str) -> dict[int, list[Ref]]:
        """Calls spelled ``name``, grouped by the function they reach. Built once per name."""
        index = self._sites.get(name)
        if index is not None:
            return index
        index = self._sites[name] = {}
        saved, saved_free = self.budget, set(self.free)
        by_variable: dict[tuple[Binding, str], list[Func]] = {}
        for ref in self.calls_by_name.get(name, []):
            callee = ref.child("function") or ref.child("constructor")
            if callee is None:
                continue
            # `name(...)` and `obj.name(...)` reach the same function wherever the same variable is used.
            variable = callee.child("object") if callee.type == "member_expression" else callee
            b = variable.scope.lookup(variable.text) if variable is not None and variable.type == "identifier" else None
            self.budget = 300
            if b is None:
                funcs = self.callees(ref) if callee.type != "identifier" else []
            else:
                key = (b, callee.type)
                if key not in by_variable:
                    by_variable[key] = self.callees(ref)
                funcs = by_variable[key]
            for func in funcs:
                index.setdefault(func.node.id, []).append(ref)
        self.budget, self.free = saved, saved_free
        return index

    # -- strings ------------------------------------------------------------

    def strings(self, ref: Ref, depth: int = 0) -> list[Value]:
        """Fold an expression into alternatives of literal text and holes."""
        self.budget -= 1
        if depth > MAX_DEPTH or self.budget < 0:
            return [(Hole(_hole_name(ref)),)]
        literal = string_value(ref)
        if literal is not None:
            if ref.const is None:
                self.touched.add((ref.module.name, ref.node.start_byte))
            return [(literal,)]
        t = ref.type
        if t == "template_string":
            return self._template(ref, depth)
        if t in ("number", "true", "false"):
            return [(ref.text,)]
        if t in _UNWRAP and ref.node.named_children:
            return self.strings(ref.at(ref.node.named_children[0]), depth + 1)
        if t == "binary_expression" and self._operator(ref) == "+":
            return self._concat(ref, depth)
        if t in ("ternary_expression", "binary_expression", "sequence_expression", "assignment_expression"):
            # resolve() already knows which operands matter
            return self._from_resolved(ref, depth)
        if t in ("call_expression", "new_expression"):
            return self._call_string(ref, depth)
        if t == "identifier" and (b := ref.scope.lookup(ref.text)) is not None:
            return self._with_updates(b, self._from_resolved(ref, depth), ref, depth)
        if t in ("identifier", "member_expression", "subscript_expression", "shorthand_property_identifier"):
            text = ref.text
            if text.endswith("location.origin"):
                return [(Hole("location.origin"),)]
            if text.endswith(("location.host", "location.hostname")):
                return [(Hole("location.host"),)]
            if text.endswith("location.protocol"):
                return [(Hole("location.protocol"),)]
            if text.endswith(".href"):
                obj = ref.child("object")
                return self.strings(obj, depth + 1) if obj is not None else []
            return self._from_resolved(ref, depth)
        return [(Hole(_hole_name(ref)),)]

    def _concat(self, ref: Ref, depth: int) -> list[Value]:
        """``a + b + c`` nests to the left; walk it flat so that long chains keep their tail."""
        terms: list[Ref] = []
        current: Ref | None = ref
        while current is not None and current.type == "binary_expression" and self._operator(current) == "+":
            right = current.child("right")
            if right is not None:
                terms.append(right)
            current = current.child("left")
        if current is not None:
            terms.append(current)
        terms.reverse()
        return _join([self.strings(t, depth + 1) for t in terms[:60]])

    def _from_resolved(self, ref: Ref, depth: int) -> list[Value]:
        out: list[Value] = []
        for r in self.resolve(ref, depth + 1):
            if r.node.id == ref.node.id and r.const is None:
                value: list[Value] = [(Hole(_hole_name(ref)),)]
            elif r.type in ("identifier", "member_expression", "object", "array", *FUNCTIONS):
                # Prefer the caller's vocabulary: `userId` beats a minified inner name.
                inner, outer = _hole_name(r), _hole_name(ref)
                value = [(Hole(inner if len(outer) <= 2 and inner else outer),)]
            else:
                value = self.strings(r, depth + 1)
            out.extend(v for v in value if v not in out)
        return out[:MAX_ALTERNATIVES] or [(Hole(_hole_name(ref)),)]

    def _with_updates(self, b: Binding, values: list[Value], ref: Ref, depth: int) -> list[Value]:
        """Apply ``url += ...`` and ``url.searchParams.set(...)`` recorded for a variable."""
        if b.kind == "param" and b.func is not None and b.func.node.id in ref.env and not b.appends:
            return values
        for node, scope in b.appends:
            values = _join([values, self.strings(Ref(node, scope, ref.env), depth + 2)[:1]])
        if b.fields:
            values = [(*v, Hole("query", tuple(k for k, _, _ in b.fields))) for v in values]
        return values

    def _template(self, ref: Ref, depth: int) -> list[Value]:
        self.touched.add((ref.module.name, ref.node.start_byte))
        pieces: list[list[Value]] = []
        src, pos, end = ref.module.src, ref.node.start_byte + 1, ref.node.end_byte - 1
        for child in ref.node.named_children:
            if child.type != "template_substitution":
                continue
            pieces.append([(unescape(src[pos : child.start_byte].decode("utf-8", "replace")),)])
            inner = child.named_children
            pieces.append(self.strings(ref.at(inner[0]), depth + 1) if inner else [("",)])
            pos = child.end_byte
        pieces.append([(unescape(src[pos:end].decode("utf-8", "replace")),)])
        return _join(pieces)

    def _call_string(self, ref: Ref, depth: int) -> list[Value]:
        callee = ref.child("function") or ref.child("constructor")
        args = ref.args()
        if callee is None:
            return [(Hole("param"),)]
        name = callee.text
        if ref.type == "new_expression":
            if name.endswith("URL") and args:
                path = self.strings(args[0], depth + 1)
                if len(args) == 1 or any(isinstance(v[0], str) and "://" in v[0] for v in path if v):
                    return path
                return [_url_join(b, p) for b in self.strings(args[1], depth + 1)[:2] for p in path[:3]]
            if name.endswith("URLSearchParams"):
                return [(Hole("query", tuple(args[:1])),)]
            return [(Hole(_hole_name(ref)),)]
        if name in _PASS_ARG and args:
            return self.strings(args[0], depth + 1)
        if callee.type == "member_expression":
            prop, obj = callee.child("property"), callee.child("object")
            method = prop.text if prop is not None else ""
            if obj is not None:
                if method == "concat" and obj.type != "array":
                    return _join([self.strings(x, depth + 1) for x in (obj, *args)])
                if method == "join" and args and (sep := string_value(args[0])) is not None:
                    for r in self.resolve(obj, depth + 1):
                        if r.type == "array":
                            pieces: list[list[Value]] = []
                            for c in r.node.named_children:
                                pieces += [[(sep,)], self.strings(r.at(c), depth + 1)]
                            return _join(pieces[1:])
                if method == "stringify" and args and obj.text != "JSON":
                    return [(Hole("query", tuple(args[:1])),)]
                if method in _PASS_SELF:
                    return self._replace(self.strings(obj, depth + 1), method, args, depth)
        resolved = self._resolve_call(ref, depth)
        if resolved:
            # Evaluate return expressions as strings so that concatenations survive.
            out: list[Value] = []
            for func in self.callees(ref, depth)[:2]:
                env = {**ref.env, func.node.id: args}
                for node, scope in func.returns[:4]:
                    r = Ref(node, scope, env)
                    if not _is_undefined(r):
                        out.extend(v for v in self.strings(r, depth + 2) if v not in out)
            if any(isinstance(p, str) and p for v in out for p in v):
                return out[:MAX_ALTERNATIVES]
        return [(Hole(_hole_name(ref)),)]

    def _replace(self, values: list[Value], method: str, args: list[Ref], depth: int) -> list[Value]:
        """``"/users/:id".replace(":id", x)`` keeps its placeholder, so the path stays templated."""
        if method in ("replace", "replaceAll") and len(args) == 2:
            old, new = string_value(args[0]), string_value(args[1])
            if old and new is not None:
                return [tuple(p.replace(old, new) if isinstance(p, str) else p for p in v) for v in values]
        return values


def _is_undefined(ref: Ref) -> bool:
    if ref.const is not None:
        return False
    t = ref.type
    if t in ("undefined", "null"):
        return True
    return (t == "unary_expression" and ref.text.startswith("void")) or (t == "identifier" and ref.text == "undefined")


def _hole_name(ref: Ref, depth: int = 0) -> str:
    """The name a reader would give to a runtime value."""
    if ref.const is not None or depth > 20:
        return "param"
    t = ref.type
    if t in ("identifier", "shorthand_property_identifier"):
        return ref.text
    if t == "member_expression":
        prop = ref.child("property")
        name = prop.text if prop is not None else "param"
        obj = ref.child("object")
        if name in ("value", "current") and obj is not None:  # Vue refs, React refs
            return _hole_name(obj, depth + 1)
        if name == "id" and obj is not None and obj.type != "this":
            owner = _hole_name(obj, depth + 1)
            return f"{owner}Id" if len(owner) > 2 and owner.isidentifier() else "id"
        return name.lstrip("#")
    if t == "subscript_expression":
        obj = ref.child("object")
        return _hole_name(obj, depth + 1) if obj is not None else "param"
    if t in ("call_expression", "new_expression"):
        callee = ref.child("function") or ref.child("constructor")
        name = _hole_name(callee, depth + 1) if callee is not None else "param"
        m = re.match(r"(?:get|fetch|use|to)([A-Z]\w*)$", name)
        return m.group(1)[0].lower() + m.group(1)[1:] if m else name
    if t == "this":
        return "this"
    if ref.node.named_children and t in ("binary_expression", "ternary_expression", "unary_expression"):
        return _hole_name(ref.at(ref.node.named_children[0]), depth + 1)
    return "param"


def _join(pieces: list[list[Value]]) -> list[Value]:
    """Concatenate alternatives, bounding the combinations."""
    out: list[Value] = [()]
    for alternatives in pieces:
        out = [a + b for a, b in product(out, alternatives or [("",)])][:MAX_ALTERNATIVES]
    return [_compact(v) for v in out]


def _compact(value: Value) -> Value:
    out: list[Part] = []
    for part in value:
        if isinstance(part, str) and out and isinstance(out[-1], str):
            out[-1] += part
        elif part != "":
            out.append(part)
    return tuple(out)


def _url_join(base: Value, path: Value) -> Value:
    first = path[0] if path else ""
    if isinstance(first, str) and first.startswith("/") and base and isinstance(base[0], str):
        m = re.match(r"\w+://[^/]*", base[0])
        if m:  # an absolute path replaces the path of the base URL
            return _compact((m.group(0), *path))
    if base and isinstance(base[-1], str) and not base[-1].endswith("/"):
        if not (isinstance(first, str) and first.startswith("/")):
            base = (*base, "/")
    return _compact((*base, *path))


def literal(ref: Ref) -> object:
    """Python value of a primitive literal, or None."""
    text = string_value(ref)
    if text is not None:
        return text
    if ref.type == "number":
        try:
            return json.loads(ref.text)
        except ValueError:
            return None
    if ref.type in ("true", "false"):
        return ref.type == "true"
    if ref.type == "unary_expression" and ref.text in ("!0", "!1"):
        return ref.text == "!0"
    return None
