"""Parse JavaScript and index what the evaluator needs: scopes, bindings, functions, classes, calls.

Everything is collected in a single cursor pass, because bundles easily reach millions of AST nodes.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from jsveil.models import Location

_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())

FUNCTIONS = {
    "function_declaration",
    "function_expression",
    "arrow_function",
    "generator_function",
    "generator_function_declaration",
    "method_definition",
}
BLOCKS = {"statement_block", "for_statement", "for_in_statement", "catch_clause", "switch_body"}
STRINGS = {"string", "template_string"}
CLASSES = {"class_declaration", "class", "abstract_class_declaration"}
_SCRIPT_BLOCK = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S | re.I)


@dataclass(eq=False)
class Func:
    node: Node
    scope: Scope
    module: Module
    names: set[str] = field(default_factory=set)
    params: int = 0
    returns: list[tuple[Node, Scope]] = field(default_factory=list)
    webpack_exports: dict[str, tuple[Node, Scope]] = field(default_factory=dict)
    getter: bool = False  # reading the property runs the function


@dataclass(eq=False)
class Cls:
    node: Node
    scope: Scope
    methods: dict[str, Func] = field(default_factory=dict)
    fields: dict[str, list[tuple[Node, Scope]]] = field(default_factory=dict)
    superclass: Node | None = None
    field_props: dict[str, dict[str, tuple[Node, Scope]]] = field(default_factory=dict)  # this.form.email = ...


@dataclass(eq=False)
class Binding:
    name: str
    kind: str  # var | param | func | class | import | opaque
    scope: Scope
    # (value node, scope to evaluate it in, property path when destructured)
    inits: list[tuple[Node, Scope, tuple[str, ...]]] = field(default_factory=list)
    appends: list[tuple[Node, Scope]] = field(default_factory=list)  # x += ...
    props: dict[str, tuple[Node, Scope]] = field(default_factory=dict)  # x.foo = ...
    fields: list[tuple[str, Node | None, Scope]] = field(default_factory=list)  # x.append("k", v)
    func: Func | None = None
    cls: Cls | None = None
    index: int = 0
    path: tuple[str, ...] = ()
    imported: tuple[str, str] | None = None  # (specifier, exported name)


class Scope:
    __slots__ = ("bindings", "cls", "func", "is_function", "module", "parent")

    def __init__(self, parent: Scope | None, module: Module, func: Func | None, cls: Cls | None):
        self.parent = parent
        self.module = module
        self.func = func
        self.cls = cls
        self.is_function = False
        self.bindings: dict[str, Binding] = {}

    def lookup(self, name: str) -> Binding | None:
        scope: Scope | None = self
        while scope is not None:
            found = scope.bindings.get(name)
            if found is not None:
                return found
            scope = scope.parent
        return None

    def hoist_target(self) -> Scope:
        scope = self
        while not scope.is_function and scope.parent is not None:
            scope = scope.parent
        return scope


class Module:
    """One parsed script plus the indexes built from it."""

    def __init__(self, name: str, text: str, origin: str = "bundle"):
        self.name = name
        self.origin = origin
        if name.endswith((".vue", ".svelte", ".html")):
            text = _keep_scripts(text)
        self.src = text.encode("utf-8", "replace")
        language = _JS
        if name.endswith((".tsx", ".jsx")):
            language = _TSX
        elif name.endswith((".ts", ".mts", ".cts", ".vue", ".svelte")):
            language = _TS
        self.tree = Parser(language).parse(self.src)
        self._line_starts: list[int] | None = None

        self.root = Scope(None, self, None, None)
        self.root.is_function = True
        self.funcs: dict[int, Func] = {}
        self.classes: dict[int, Cls] = {}
        self.calls: list[tuple[Node, Scope]] = []
        self.objects: list[tuple[Node, Scope]] = []
        self.strings: list[tuple[Node, Node, Scope]] = []  # (outermost concat, string, scope)
        self.graphql_nodes: list[Node] = []
        self.object_binding: dict[int, Binding] = {}
        self.exports: dict[str, tuple[Node, Scope]] = {}
        self.reexports: list[tuple[str | None, str, str]] = []  # (exported as, name, specifier)
        self.member_assigns: dict[str, list[tuple[Node, Node, Scope]]] = {}
        self.webpack_modules: dict[str, Func] = {}
        _Indexer(self).run()

    def text(self, node: Node) -> str:
        return self.src[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def location(self, node: Node) -> Location:
        return self.location_at(node.start_byte)

    def location_at(self, offset: int) -> Location:
        if self._line_starts is None:
            self._line_starts = [0] + [m.end() for m in re.finditer(rb"\n", self.src)]
        line = bisect.bisect_right(self._line_starts, offset)
        return Location(self.name, line, offset - self._line_starts[line - 1] + 1)

    def snippet(self, node: Node, before: int = 40, limit: int = 240) -> str:
        start = max(0, node.start_byte - before)
        raw = self.src[start : min(len(self.src), max(node.start_byte + limit - before, start))]
        return " ".join(raw.decode("utf-8", "replace").split())


def _keep_scripts(text: str) -> str:
    """Blank out markup but keep offsets, so reported line numbers stay right."""
    out = [c if c == "\n" else " " for c in text]
    for m in _SCRIPT_BLOCK.finditer(text):
        out[m.start(1) : m.end(1)] = text[m.start(1) : m.end(1)]
    return "".join(out)


class _Indexer:
    def __init__(self, module: Module):
        self.m = module
        self.pending_assigns: list[tuple[Scope, str, Node]] = []
        self.pending_appends: list[tuple[Scope, str, Node]] = []
        self.pending_props: list[tuple[Scope, str, str, Node]] = []
        self.pending_fields: list[tuple[Scope, str, str, Node | None]] = []
        self.pending_webpack: list[tuple[str, Node]] = []
        self.names: dict[int, str] = {}
        self.es5_names: dict[int, str] = {}
        self.es5_getters: list[int] = []
        self.concat_top: Node | None = None
        self.concat_end = -1

    def run(self) -> None:
        cursor = self.m.tree.walk()
        scope = self.m.root
        stack: list[tuple[int, Scope]] = []
        depth = 0
        enter = {
            "variable_declarator": self.declarator,
            "assignment_expression": self.assignment,
            "augmented_assignment_expression": self.augmented,
            "pair": self.pair,
            "call_expression": self.call,
            "new_expression": self.new,
            "object": self.object,
            "string": self.string,
            "template_string": self.string,
            "binary_expression": self.binary,
            "return_statement": self.returns,
            "import_statement": self.imports,
            "export_statement": self.export,
            "field_definition": self.class_field,
            "public_field_definition": self.class_field,
        }
        while True:
            node = cursor.node
            assert node is not None
            kind = node.type
            if kind in FUNCTIONS and node.is_named:
                stack.append((depth, scope))
                scope = self.function(node, kind, scope)
            elif kind in CLASSES and node.is_named:
                stack.append((depth, scope))
                scope = self.klass(node, scope)
            elif kind in BLOCKS:
                stack.append((depth, scope))
                scope = Scope(scope, self.m, scope.func, scope.cls)
                if kind == "catch_clause":
                    self.pattern(node.child_by_field_name("parameter"), "opaque", scope)
                elif kind == "for_in_statement":
                    self.pattern(node.child_by_field_name("left"), "opaque", scope)
            else:
                handler = enter.get(kind)
                if handler is not None:
                    handler(node, scope)
            if cursor.goto_first_child():
                depth += 1
                continue
            while True:
                if stack and stack[-1][0] == depth:
                    scope = stack.pop()[1]
                if cursor.goto_next_sibling():
                    break
                if not cursor.goto_parent():
                    self.finish()
                    return
                depth -= 1

    def text(self, node: Node) -> str:
        return self.m.text(node)

    def finish(self) -> None:
        """Assignments can precede the declaration they target, so they are bound last."""
        for scope, name, value in self.pending_assigns:
            b = scope.lookup(name)
            if b is None:
                b = self.m.root.bindings[name] = Binding(name, "var", self.m.root)
            if b.kind in ("var", "param") and len(b.inits) < 8:
                b.inits.append((value, scope, ()))
                self.name_value(value, name)
                self.m.object_binding.setdefault(value.id, b)
        for scope, name, value in self.pending_appends:
            if (b := scope.lookup(name)) and len(b.appends) < 12:
                b.appends.append((value, scope))
        for scope, name, prop, value in self.pending_props:
            if b := scope.lookup(name):
                b.props.setdefault(prop, (value, scope))
        for scope, name, key, field_value in self.pending_fields:
            if b := scope.lookup(name):
                b.fields.append((key, field_value, scope))
        for key, node in self.pending_webpack:
            if node.id in self.m.funcs:
                self.m.webpack_modules.setdefault(key, self.m.funcs[node.id])
        for func in self.m.funcs.values():
            for name in func.names:
                b = func.scope.lookup(name)
                if b is not None and b.func is func:
                    self.m.object_binding.setdefault(func.node.id, b)
        for node_id, name in (*self.names.items(), *self.es5_names.items()):
            if node_id in self.m.funcs:
                self.m.funcs[node_id].names.add(name)
        for node_id in self.es5_getters:
            if node_id in self.m.funcs:
                self.m.funcs[node_id].getter = True

    def name_value(self, value: Node, name: str) -> None:
        """Remember what a function expression is called, to find its call sites later."""
        if value.type in FUNCTIONS:
            self.names[value.id] = name

    # -- declarations -------------------------------------------------------

    def bind(self, scope: Scope, name: str, kind: str) -> Binding:
        existing = scope.bindings.get(name)
        if existing is not None and existing.kind == kind:
            return existing
        b = scope.bindings[name] = Binding(name, kind, scope)
        return b

    def pattern(
        self,
        node: Node | None,
        kind: str,
        scope: Scope,
        value: tuple[Node, Scope] | None = None,
        path: tuple[str, ...] = (),
        func: Func | None = None,
        index: int = 0,
    ) -> None:
        """Bind every name in a (possibly destructuring) pattern."""
        if node is None:
            return
        t = node.type
        if t in ("identifier", "shorthand_property_identifier_pattern"):
            b = self.bind(scope, self.text(node), kind)
            if value is not None:
                b.inits.append((value[0], value[1], path))
            if func is not None:
                b.func, b.index, b.path = func, index, path
        elif t == "object_pattern":
            for child in node.named_children:
                if child.type == "pair_pattern":
                    key = child.child_by_field_name("key")
                    name = self.text(key).strip("\"'") if key else ""
                    self.pattern(child.child_by_field_name("value"), kind, scope, value, (*path, name), func, index)
                elif child.type == "shorthand_property_identifier_pattern":
                    self.pattern(child, kind, scope, value, (*path, self.text(child)), func, index)
                elif child.type == "object_assignment_pattern":
                    left = child.child_by_field_name("left")
                    if left is not None:
                        self.pattern(left, kind, scope, value, (*path, self.text(left)), func, index)
                elif child.type == "rest_pattern" and child.named_children:
                    self.pattern(child.named_children[0], kind, scope, value, path, func, index)
        elif t == "array_pattern":
            for i, child in enumerate(node.named_children):
                self.pattern(child, kind, scope, value, (*path, str(i)), func, index)
        elif t == "assignment_pattern":
            self.pattern(node.child_by_field_name("left"), kind, scope, value, path, func, index)
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and right is not None and left.type == "identifier":
                b2 = scope.bindings.get(self.text(left))
                if b2 is not None:
                    b2.inits.append((right, scope, ()))
        elif t in ("required_parameter", "optional_parameter"):
            inner = node.child_by_field_name("pattern")
            self.pattern(inner, kind, scope, value, path, func, index)
            default = node.child_by_field_name("value")
            if default is not None and inner is not None and inner.type == "identifier":
                b3 = scope.bindings.get(self.text(inner))
                if b3 is not None:
                    b3.inits.append((default, scope, ()))
        elif t == "rest_pattern" and node.named_children:
            self.pattern(node.named_children[0], "opaque", scope)

    def function(self, node: Node, kind: str, scope: Scope) -> Scope:
        func = Func(node, scope, self.m)
        name = node.child_by_field_name("name")
        inner = Scope(scope, self.m, func, scope.cls)
        inner.is_function = True
        if name is not None:
            text = self.text(name)
            func.names.add(text)
            if kind == "method_definition":
                func.getter = any(c.type == "get" for c in node.children)
                if scope.cls is not None and node.parent and node.parent.type == "class_body":
                    scope.cls.methods.setdefault(text, func)
            else:
                # A named function expression is only visible inside itself.
                owner = scope.hoist_target() if kind.endswith("declaration") else inner
                self.bind(owner, text, "func").func = func
        self.m.funcs[node.id] = func
        func.scope = inner
        params = node.child_by_field_name("parameters")
        if params is not None:
            named = [c for c in params.named_children if c.type != "comment"]
            func.params = len(named)
            for i, p in enumerate(named):
                self.pattern(p, "param", inner, func=func, index=i)
        else:
            single = node.child_by_field_name("parameter")
            if single is not None:
                func.params = 1
                self.pattern(single, "param", inner, func=func)
        body = node.child_by_field_name("body")
        if body is not None and body.type != "statement_block":
            func.returns.append((body, inner))
        return inner

    def klass(self, node: Node, scope: Scope) -> Scope:
        inner = Scope(scope, self.m, scope.func, None)
        cls = Cls(node, inner)
        inner.cls = cls
        self.m.classes[node.id] = cls
        name = node.child_by_field_name("name")
        if name is not None:
            owner = scope if node.type.endswith("declaration") else inner
            self.bind(owner, self.text(name), "class").cls = cls
        for child in node.children:
            if child.type == "class_heritage" and child.named_children:
                parent = child.named_children[0]
                if parent.type == "extends_clause":
                    parent = parent.child_by_field_name("value") or parent
                cls.superclass = parent
        return inner

    def class_field(self, node: Node, scope: Scope) -> None:
        name = node.child_by_field_name("property") or node.child_by_field_name("name")
        value = node.child_by_field_name("value")
        if name is None or value is None or scope.cls is None:
            return
        text = self.text(name)
        scope.cls.fields.setdefault(text, []).append((value, scope))
        self.name_value(value, text)

    def declarator(self, node: Node, scope: Scope) -> None:
        name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
        parent = node.parent
        owner = scope.hoist_target() if parent and parent.type == "variable_declaration" else scope
        self.pattern(name, "var", owner, (value, scope) if value is not None else None)
        if name is not None and value is not None and name.type == "identifier":
            text = self.text(name)
            self.name_value(value, text)
            self.m.object_binding[value.id] = owner.bindings[text]

    def assignment(self, node: Node, scope: Scope) -> None:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is None or right is None:
            return
        if left.type == "identifier":
            self.pending_assigns.append((scope, self.text(left), right))
        elif left.type == "member_expression":
            obj, prop = left.child_by_field_name("object"), left.child_by_field_name("property")
            if obj is None or prop is None:
                return
            name = self.text(prop)
            self.name_value(right, name)
            if obj.type == "identifier":
                self.pending_props.append((scope, self.text(obj), name, right))
            elif obj.type == "this" and scope.cls is not None:
                scope.cls.fields.setdefault(name, []).append((right, scope))
            elif obj.type == "member_expression" and scope.cls is not None:
                owner, inner = obj.child_by_field_name("object"), obj.child_by_field_name("property")
                if owner is not None and inner is not None and owner.type == "this":
                    scope.cls.field_props.setdefault(self.text(inner), {}).setdefault(name, (right, scope))
            if name in ("baseURL", "baseUrl", "u", "p"):
                self.m.member_assigns.setdefault(name, []).append((obj, right, scope))

    def augmented(self, node: Node, scope: Scope) -> None:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        op = node.child_by_field_name("operator")
        if left is not None and right is not None and left.type == "identifier":
            if op is not None and op.type == "+=":
                self.pending_appends.append((scope, self.text(left), right))
            elif op is not None and op.type in ("||=", "??="):
                self.pending_assigns.append((scope, self.text(left), right))

    def pair(self, node: Node, scope: Scope) -> None:
        key, value = node.child_by_field_name("key"), node.child_by_field_name("value")
        if key is not None and value is not None and value.type in FUNCTIONS:
            name = self.text(key).strip("\"'")
            self.names[value.id] = name

    def imports(self, node: Node, scope: Scope) -> None:
        source = node.child_by_field_name("source")
        if source is None:
            return
        spec = self.text(source).strip("\"'`")
        clause = next((c for c in node.children if c.type == "import_clause"), None)
        for child in clause.named_children if clause is not None else []:
            if child.type == "identifier":
                self.bind(self.m.root, self.text(child), "import").imported = (spec, "default")
            elif child.type == "namespace_import" and child.named_children:
                self.bind(self.m.root, self.text(child.named_children[0]), "import").imported = (spec, "*")
            elif child.type == "named_imports":
                for item in child.named_children:
                    name, alias = item.child_by_field_name("name"), item.child_by_field_name("alias")
                    if name is not None:
                        local = self.text(alias or name)
                        self.bind(self.m.root, local, "import").imported = (
                            spec,
                            self.text(name).strip("\"'"),
                        )

    def export(self, node: Node, scope: Scope) -> None:
        source = node.child_by_field_name("source")
        spec = self.text(source).strip("\"'`") if source is not None else None
        clause = next((c for c in node.children if c.type == "export_clause"), None)
        if clause is not None:
            for item in clause.named_children:
                name, alias = item.child_by_field_name("name"), item.child_by_field_name("alias")
                if name is None:
                    continue
                public = self.text(alias or name).strip("\"'")
                if spec is None:
                    self.m.exports[public] = (name, self.m.root)
                else:
                    self.m.reexports.append((public, self.text(name).strip("\"'"), spec))
            return
        if spec is not None:
            self.m.reexports.append((None, "*", spec))
            return
        declaration = node.child_by_field_name("declaration")
        value = node.child_by_field_name("value")
        is_default = any(c.type == "default" for c in node.children)
        if value is not None:
            self.m.exports["default"] = (value, self.m.root)
        elif declaration is not None:
            name = declaration.child_by_field_name("name")
            if name is not None:
                self.m.exports["default" if is_default else self.text(name)] = (name, self.m.root)
            for d in declaration.named_children:
                if d.type == "variable_declarator":
                    ident = d.child_by_field_name("name")
                    if ident is not None and ident.type == "identifier":
                        self.m.exports[self.text(ident)] = (ident, self.m.root)

    # -- uses ---------------------------------------------------------------

    def returns(self, node: Node, scope: Scope) -> None:
        if scope.func is not None and node.named_children and len(scope.func.returns) < 6:
            scope.func.returns.append((node.named_children[0], scope))

    def binary(self, node: Node, scope: Scope) -> None:
        if node.start_byte >= self.concat_end:
            op = node.child_by_field_name("operator")
            if op is not None and op.type == "+":
                self.concat_top, self.concat_end = node, node.end_byte

    def string(self, node: Node, scope: Scope) -> None:
        raw = self.m.src[node.start_byte : node.end_byte]
        if len(raw) < 4 or len(raw) > 20000:
            return
        if b"{" in raw and (b"query" in raw or b"mutation" in raw or b"subscription" in raw):
            self.m.graphql_nodes.append(node)
        if b"/" not in raw or len(raw) > 600:
            return
        top = self.concat_top if node.start_byte < self.concat_end and self.concat_top else node
        self.m.strings.append((top, node, scope))

    def object(self, node: Node, scope: Scope) -> None:
        self.m.objects.append((node, scope))
        # Webpack bundles are objects of `id: (module, exports, require) => {...}`.
        for child in node.named_children:
            if child.type == "pair":
                key, value = child.child_by_field_name("key"), child.child_by_field_name("value")
                if key is None or value is None or value.type not in FUNCTIONS:
                    return
                if key.type in ("number", "string"):
                    self.pending_webpack.append((self.text(key).strip("\"'"), value))
            elif child.type == "method_definition":
                key = child.child_by_field_name("name")
                if key is not None and key.type in ("number", "string"):
                    self.pending_webpack.append((self.text(key).strip("\"'"), child))

    def new(self, node: Node, scope: Scope) -> None:
        self.m.calls.append((node, scope))

    def es5_class(self, args: list[Node], scope: Scope) -> None:
        """Babel's ``_createClass(Foo, [{key: "bar", value: function () {}}, {key: "baz", get: ...}])``."""
        if len(args) < 2 or args[0].type != "identifier" or args[1].type != "array":
            return
        for item in args[1].named_children:
            fields = {
                self.text(k): v
                for c in item.named_children
                if (k := c.child_by_field_name("key")) and (v := c.child_by_field_name("value"))
            }
            key, value = fields.get("key"), fields.get("value") or fields.get("get")
            if key is None or key.type not in STRINGS:
                return  # not a list of property descriptors
            if value is None:
                continue  # a setter
            if "value" not in fields:
                self.es5_getters.append(value.id)
            name = self.text(key)[1:-1]
            self.pending_props.append((scope, self.text(args[0]), name, value))
            self.es5_names[value.id] = name

    def call(self, node: Node, scope: Scope) -> None:
        self.m.calls.append((node, scope))
        callee, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
        if callee is None or args is None:
            return
        self.es5_class(args.named_children, scope)
        if callee.type != "member_expression":
            return
        obj, prop = callee.child_by_field_name("object"), callee.child_by_field_name("property")
        if obj is None or prop is None:
            return
        name = self.text(prop)
        if name == "concat" and obj.type in (*STRINGS, "call_expression", "identifier"):
            if node.start_byte >= self.concat_end:
                self.concat_top, self.concat_end = node, node.end_byte
        elif name in ("append", "set"):
            # FormData / URLSearchParams / URL.searchParams
            values = args.named_children
            if not values or values[0].type not in STRINGS:
                return
            if obj.type == "member_expression":
                inner = obj.child_by_field_name("property")
                if inner is None or self.text(inner) != "searchParams":
                    return
                obj = obj.child_by_field_name("object")
            if obj is not None and obj.type == "identifier":
                value = values[1] if len(values) > 1 else None
                self.pending_fields.append((scope, self.text(obj), self.text(values[0])[1:-1], value))
        elif name == "d" and scope.func is not None:
            values = args.named_children
            if len(values) == 2:
                self.webpack_exports(values[1], scope)

    def webpack_exports(self, node: Node, scope: Scope) -> None:
        """``require.d(exports, {name: () => value})``, or in recent webpack a flat array:
        ``["name", getter, "other", 0, value]``."""
        assert scope.func is not None
        out = scope.func.webpack_exports
        if node.type == "object":
            for child in node.named_children:
                key, value = child.child_by_field_name("key"), child.child_by_field_name("value")
                if key is not None and value is not None and (body := self.getter_body(value)) is not None:
                    out[self.text(key).strip("\"'`")] = (body, scope)
        elif node.type == "array":
            items = node.named_children
            i = 0
            while i + 1 < len(items) and items[i].type in STRINGS:
                name = self.text(items[i])[1:-1]
                if items[i + 1].type == "number" and i + 2 < len(items):
                    value, i = items[i + 2], i + 3
                    out[name] = (value, scope)
                    self.name_value(value, name)
                else:
                    body = self.getter_body(items[i + 1])
                    i += 2
                    if body is not None:
                        out[name] = (body, scope)

    @staticmethod
    def getter_body(value: Node) -> Node | None:
        if value.type not in FUNCTIONS:
            return None
        body = value.child_by_field_name("body")
        if body is not None and body.type == "statement_block":
            ret = next((c for c in body.named_children if c.type == "return_statement"), None)
            return ret.named_children[0] if ret is not None and ret.named_children else None
        return body
