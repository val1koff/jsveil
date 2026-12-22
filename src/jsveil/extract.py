"""Find HTTP requests in the program and describe them as endpoints."""

from __future__ import annotations

import re
from dataclasses import dataclass

from jsveil.evaluate import Env, Hole, Program, Ref, Value, literal, string_value
from jsveil.jsmodel import STRINGS, Func, Scope
from jsveil.models import Endpoint, Location, Param, merge_params
from jsveil.normalize import VERSION_SEGMENT, ParsedUrl, is_minified, parse_url, path_shape

METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
VERBS = {m.lower(): m for m in METHODS} | {"del": "DELETE", "getJSON": "GET", "postForm": "POST"}
FETCHERS = {"fetch", "$fetch", "ofetch", "ky", "got", "axios", "request", "useFetch", "authFetch", "apiFetch"}
URL_KEYS = ("url", "uri", "endpoint", "path")
METHOD_KEYS = ("method", "type", "httpMethod", "verb")
BODY_KEYS = ("body", "data", "json", "payload", "requestBody")
QUERY_KEYS = ("params", "query", "searchParams", "qs")
BASE_KEYS = ("baseURL", "baseUrl", "prefixUrl", "baseUri", "base")
ROUTE_KEYS = {
    "component", "Component", "element", "children", "loader", "lazy", "redirect", "meta", "beforeEnter",
    "exact", "errorElement", "handle", "loadComponent", "loadChildren", "canActivate", "getComponent",
}  # fmt: skip
_NAV_CALLEES = {
    "push",
    "navigate",
    "navigateTo",
    "redirect",
    "useMatch",
    "matchPath",
    "replaceState",
    "pushState",
}
_PATHLIKE = re.compile(r"^(?:https?:/)?/|^(?:api|rest|graphql|v\d+)/", re.I)
_MAX_EXPANSIONS = 40_000
_MAX_PER_REQUEST = 10_000
_ENRICH_SITES = 5
_FRUITLESS = 300  # give up on `x.get(key)` after this many callers without a URL: it is a Map or a cache
_COLLECTIONS = {
    "Map", "Set", "WeakMap", "WeakSet", "URLSearchParams", "Headers", "FormData", "LRUCache", "Cache", "QuickLRU",
}  # fmt: skip


@dataclass
class Request:
    """A request-shaped expression; every part is still an unevaluated reference."""

    sink: str
    node: Ref
    url: Ref
    method: Ref | str | None = None
    options: Ref | None = None
    body: Ref | None = None
    query: Ref | None = None
    base: Ref | None = None
    receiver: Ref | None = None  # `client` in client.get(...); its base URL is looked up when it matters
    base_searched: bool = False


class Extractor:
    def __init__(self, program: Program):
        self.p = program
        self.found: list[Endpoint] = []
        self.routes: set[str] = set()
        self.global_base: Value | None = None
        self.expansions = 0
        self.allowance = 0
        self.trial: tuple[int, int] | None = None
        self.handled: set[int] = set()

    @property
    def exhausted(self) -> bool:
        return self.expansions >= _MAX_EXPANSIONS

    def run(self) -> list[Endpoint]:
        self._find_global_base()
        direct: list[Request] = []
        generic: list[Request] = []
        for module in self.p.modules:
            for node, scope in module.calls:
                req = self._call(Ref(node, scope))
                if req is not None:
                    (generic if req.sink.startswith(".") else direct).append(req)
        configs = [
            req
            for module in self.p.modules
            for node, scope in module.objects
            if (req := self._object(Ref(node, scope))) is not None
        ]
        # `client.get("/x")` and `send({url: "/x"})` on code we can see into are reported through the
        # wrapper's own request, with its base URL and headers. Without a wrapper they stand on their own.
        for req in (*direct, *configs, *generic):
            if self._call_around(req) not in self.handled:
                self._emit(req)
        self._loose_strings()
        return merge(self.found)

    @staticmethod
    def _call_around(req: Request) -> int:
        node = req.node.node
        if node.type == "object" and node.parent is not None and node.parent.type == "arguments":
            node = node.parent.parent or node
        return node.id

    # -- recognising requests -----------------------------------------------

    def _find_global_base(self) -> None:
        for m in self.p.modules:
            for obj, value, scope in m.member_assigns.get("baseURL", []):
                if m.text(obj).endswith("defaults"):
                    self.p.budget = 300
                    found = self.p.strings(Ref(value, scope))
                    if found and isinstance(found[0][0] if found[0] else None, str):
                        self.global_base = found[0]
                        return

    def _call(self, ref: Ref) -> Request | None:
        callee = ref.child("function") or ref.child("constructor")
        args = ref.args()
        if callee is None or not args:
            return None
        while callee.type == "parenthesized_expression":
            callee = callee.at(callee.node.named_children[0])
        if callee.type == "sequence_expression":
            callee = callee.at(callee.node.named_children[-1])

        if ref.type == "new_expression":
            name = callee.text.split(".")[-1]
            if name in ("WebSocket", "EventSource", "Request") and callee.scope.lookup(name) is None:
                options = args[1] if name == "Request" and len(args) > 1 else None
                return Request(name, ref, args[0], None if name == "Request" else "GET", options)
            return None

        if callee.type == "identifier":
            name = callee.text
            b = callee.scope.lookup(name)
            local = b is not None and b.kind != "import"
            if name in FETCHERS and not local:
                options = args[1] if len(args) > 1 else None
                return Request(name, ref, args[0], None, options)
            return None
        if callee.type != "member_expression":
            return None

        prop, obj = callee.child("property"), callee.child("object")
        if prop is None or obj is None:
            return None
        name = prop.text
        if name in ("fetch", "$fetch", "apiFetch"):
            return Request("fetch", ref, args[0], None, args[1] if len(args) > 1 else None)
        if name == "sendBeacon":
            return Request("sendBeacon", ref, args[0], "POST", None, args[1] if len(args) > 1 else None)
        if name == "open" and len(args) >= 2:
            verb = string_value(args[0])
            if verb is not None and verb.upper() in METHODS:
                return Request("XMLHttpRequest", ref, args[1], verb.upper())
            is_async = len(args) >= 3 and args[2].text in ("!0", "!1", "true", "false")  # not window.open
            if args[0].type in ("identifier", "member_expression", "call_expression") and is_async:
                return Request("XMLHttpRequest", ref, args[1], args[0])
            return None
        if name == "ajax" and args[0].type != "object":
            return Request("$.ajax", ref, args[0], None, args[1] if len(args) > 1 else None)
        if name in VERBS or name == "request":
            return self._verb_call(ref, obj, name, args)
        return None

    def _verb_call(self, ref: Ref, obj: Ref, name: str, args: list[Ref]) -> Request | None:
        """client.get(url, config), client.post(url, data, config), client.request("GET", url, {body})."""
        if name == "request":
            verb = string_value(args[0])
            if verb is None or verb.upper() not in METHODS or len(args) < 2:
                return None
            return Request(".request", ref, args[1], verb.upper(), args[2] if len(args) > 2 else None)
        if args[0].type in ("number", "object", "array", *("arrow_function", "function_expression")):
            return None
        method = VERBS[name]
        rest = args[1:]
        jquery = obj.text in ("$", "jQuery")
        if rest and rest[-1].type in ("arrow_function", "function_expression"):
            if not jquery:
                return None  # Express-style route handler, not a request
            rest = rest[:-1]
        body = query = options = None
        if jquery:
            body, query = (rest[0], None) if rest and method == "POST" else (None, rest[0] if rest else None)
        elif method in ("POST", "PUT", "PATCH"):
            body = rest[0] if rest else None
            options = rest[1] if len(rest) > 1 else None
        else:
            options = rest[0] if rest else None
        return Request(f".{name}", ref, args[0], method, options, body, query, None, obj)

    def _base(self, req: Request) -> Ref | None:
        """Explicit base URL of a request, or the one its client was created with."""
        if req.receiver is not None and not req.base_searched:
            free = set(self.p.free)
            req.base, req.base_searched = self._client_base(req.receiver), True
            self.p.free = free
        return req.base

    def _client_base(self, obj: Ref) -> Ref | None:
        """baseURL of ``axios.create({baseURL})`` and friends behind the receiver."""
        self.p.budget = 300
        for r in self.p.resolve(obj):
            if r.type not in ("call_expression", "new_expression"):
                continue
            for arg in r.args()[:2]:
                for o in self.p.objects(arg):
                    props = self.p.props(o)
                    for key in BASE_KEYS:
                        if key in props:
                            return props[key]
        return None

    def _object(self, ref: Ref) -> Request | None:
        """{url, method, ...}: axios(config), $.ajax, RTK Query, generated clients. Also route tables."""
        keys = {
            ref.module.text(k)
            for c in ref.node.named_children
            if (k := c.child_by_field_name("key") or (c if c.type.startswith("shorthand") else None))
        }
        if "path" in keys and keys & ROUTE_KEYS:
            self._route(ref)
            return None
        url_key = next((k for k in URL_KEYS if k in keys), None)
        if url_key is None:
            return None
        method_key = next((k for k in METHOD_KEYS if k in keys), None)
        self.p.budget = 300
        props = self.p.props(ref)
        method: Ref | str | None = props.get(method_key) if method_key else None
        if isinstance(method, Ref):
            verb = string_value(method)
            if verb is not None and verb.upper() not in METHODS:
                return None
            if verb is None and method_key == "type":
                return None
        elif not (url_key == "url" and keys & {*BODY_KEYS, *QUERY_KEYS, *BASE_KEYS, "headers"}):
            return None
        base = next((props[k] for k in BASE_KEYS if k in props), None)
        return Request("request config", ref, props[url_key], method, ref, base=base)

    def _route(self, ref: Ref) -> None:
        self.p.budget = 200
        path = self.p.props(ref).get("path")
        if path is None:
            return
        for value in self.p.strings(path):
            if len(value) == 1 and isinstance(value[0], str) and value[0].strip("/*"):
                self.routes.add("/" + value[0].lstrip("/"))

    # -- evaluating them ----------------------------------------------------

    def _emit(self, req: Request) -> None:
        if req.sink.startswith(".") and req.receiver is not None and self._is_collection(req.receiver):
            return  # new Map().get(key)
        self.allowance = min(_MAX_EXPANSIONS, self.expansions + _MAX_PER_REQUEST)
        self.trial = (self.expansions + _FRUITLESS, len(self.found)) if req.sink.startswith(".") else None
        self._expand(req, {}, None, (req.node.scope,))

    def _is_collection(self, receiver: Ref) -> bool:
        self.p.budget = 200
        for r in self.p.resolve(receiver):
            ctor = r.child("constructor") if r.type == "new_expression" else None
            if ctor is not None and ctor.text in _COLLECTIONS:
                return True
        return False

    def _expand(self, req: Request, env: Env, site: Ref | None, scopes: tuple[Scope, ...]) -> bool:
        """Report ``req`` under ``env``; when parameters stay unknown, retry from each call site."""
        endpoints, free = self._evaluate(req, env, site)
        # Only callers of the code around the request (or of its class constructor) can complete it.
        free = [
            f
            for f in free
            if f.node.id not in env and ("constructor" in f.names or any(_encloses(f, s) for s in scopes))
        ]
        free.sort(key=lambda f: (f.module.name, f.node.start_byte))  # sets have no stable order
        expanded = False
        if free and len(scopes) < 5 and self.expansions < self.allowance:
            baseline = {(e.method, e.origin, path_shape(e.path)) for e in endpoints}
            # A wrapper needs every caller. A finished URL only gains body fields and better names.
            complete = bool(endpoints) and not any(self._is_wrapper(e) for e in endpoints)
            for func in free:
                sites = self.p.call_sites(func)
                if complete:
                    sites = sites[:_ENRICH_SITES]
                for call in sites:
                    if self.expansions >= self.allowance or self._fruitless():
                        break
                    self.expansions += 1
                    args = call.args()
                    inner: Env = {**env, func.node.id: args}
                    before = len(self.found)
                    self._expand(req, inner, site if complete else call, (*scopes, call.scope))
                    fresh = {(e.method, e.origin, path_shape(e.path)) for e in self.found[before:]}
                    if any(not e.method_inferred for e in self.found[before:]):
                        self.handled.add(call.node.id)
                        expanded = expanded or not fresh <= baseline
                if sites:
                    break
        # Once call sites give real paths, the wrapper's own half-known URL is only noise.
        keep = [e for e in endpoints if not (expanded and self._is_wrapper(e))]
        self.found.extend(keep)
        return bool(keep) or expanded

    def _fruitless(self) -> bool:
        return self.trial is not None and self.expansions >= self.trial[0] and len(self.found) == self.trial[1]

    @staticmethod
    def _is_wrapper(e: Endpoint) -> bool:
        """The URL or method is still mostly decided by whoever calls the enclosing function."""
        fixed = [s for s in e.path.split("/") if s and "{" not in s and not VERSION_SEGMENT.fullmatch(s)]
        return e.open_ended or e.method_inferred or not fixed

    def _evaluate(self, req: Request, env: Env, site: Ref | None) -> tuple[list[Endpoint], list[Func]]:
        self.p.budget, self.p.free = 3000, set()

        def bind(r: Ref | None) -> Ref | None:
            return Ref(r.node, r.scope, {**r.env, **env}) if r is not None else None

        url_ref = bind(req.url)
        assert url_ref is not None
        touched, self.p.touched = self.p.touched, set()
        values = self.p.strings(url_ref)
        free = list(self.p.free)
        if req.sink.startswith("."):
            # Map.get("a/b"), headers.get("content-type"): only URL-looking arguments count, unless the
            # receiver is a client with a base URL.
            likely = [v for v in values if self._looks_like_url(v) or self._is_dot_relative(v)]
            if len(likely) == len(values) or not any(map(_has_text, values)) or self._base(req) is None:
                values = likely
            if not values:
                self.p.touched = touched  # not a request, so its strings stay available as loose ones
                return [], free
        touched |= self.p.touched
        self.p.touched = touched

        def refill() -> None:
            """A huge request body must not eat the steps needed to find the base URL."""
            self.p.budget = max(self.p.budget, 500)

        client_base = bind(self._base(req))
        refill()
        options = bind(req.options)
        props: dict[str, Ref] = {}
        for o in self.p.objects(options)[:2] if options is not None else []:
            for k, v in self.p.props(o).items():
                props.setdefault(k, v)

        method, inferred, defaulted = self._method(req, bind, props)
        body = bind(req.body) or next((props[k] for k in BODY_KEYS if k in props), None)
        query = bind(req.query) or next((props[k] for k in QUERY_KEYS if k in props), None)
        base = client_base or next((props[k] for k in BASE_KEYS if k in props), None)
        refill()
        body_params, body_type = self._body(body) if body is not None else ([], None)
        if body_params and (inferred or (defaulted and req.sink in FETCHERS)):
            method, inferred = "POST", True  # fetch() refuses a GET body, so the method was set elsewhere
        if body_type == "json" and method in ("GET", "HEAD") and "data" in props and body_params:
            body_params = [Param(p.name, "query", p.type, p.example) for p in body_params]  # $.ajax GET
            body_type = None
        elif method in ("GET", "HEAD"):
            body_params = []  # whatever that object was, it is not sent
        extra = list(body_params)
        refill()
        if query is not None:
            extra += self._object_params(query, "query")
        if "headers" in props:
            extra += [p for p in self._object_params(props["headers"], "header") if _is_custom_header(p.name)]

        refill()
        out: list[Endpoint] = []
        where = site if site is not None else req.node
        for value in values:
            parsed = parse_url(value, self._query_params)
            if parsed.dynamic or parsed.error or (parsed.path == "/" and parsed.origin is None):
                continue
            if parsed.origin is None and parsed.base_expr is None:
                self._apply_base(parsed, base, value)
            e = Endpoint(
                method=method,
                path=parsed.path,
                origin=parsed.origin,
                base_expr=parsed.base_expr,
                body_type=body_type if body_params else None,
                sinks={req.sink.lstrip(".") + "()" if req.sink.startswith(".") else req.sink},
                locations=[where.module.location(where.node)],
                snippet=where.module.snippet(where.node),
                method_inferred=inferred,
                method_defaulted=defaulted,
                open_ended=parsed.open_ended,
            )
            merge_params(e.params, parsed.params)
            merge_params(e.params, extra)
            out.append(e)
        return out, list(self.p.free)

    @staticmethod
    def _looks_like_url(value: Value) -> bool:
        if not value:
            return False
        if isinstance(value[0], str):
            return _PATHLIKE.search(value[0]) is not None
        return len(value) > 1 and isinstance(value[1], str) and value[1].startswith("/")

    @staticmethod
    def _is_dot_relative(value: Value) -> bool:
        """``./rest/user``: what a client built for the page's own directory sends (hostServer = ".")."""
        return bool(value) and isinstance(value[0], str) and value[0].startswith(("./", "../"))

    def _apply_base(self, parsed: ParsedUrl, base: Ref | None, value: Value) -> None:
        candidates = self.p.strings(base) if base is not None else []
        if not candidates and self.global_base is not None:
            candidates = [self.global_base]
        for candidate in candidates[:1]:
            b = parse_url(candidate, self._query_params)
            if b.dynamic:
                hole = next((h for h in candidate if isinstance(h, Hole)), None)
                parsed.base_expr = hole.name if hole else None
            elif not b.error:
                parsed.origin, parsed.base_expr = b.origin, b.base_expr
                parsed.path = b.path.rstrip("/") + parsed.path

    def _method(self, req: Request, bind: object, props: dict[str, Ref]) -> tuple[str, bool, bool]:
        """(method, whether it is a guess, whether the code never states one)."""
        if isinstance(req.method, str):
            return req.method, False, False
        ref = bind(req.method) if req.method is not None else None  # type: ignore[operator]
        if ref is None:
            ref = next((props[k] for k in METHOD_KEYS if k in props), None)
        if ref is None:
            opaque = not props and req.options is not None and self._is_opaque(bind(req.options))  # type: ignore[operator]
            return "GET", opaque, not opaque
        verbs = [v[0].upper() for v in self.p.strings(ref) if len(v) == 1 and isinstance(v[0], str)]
        verbs = [v for v in verbs if v in METHODS]
        if not verbs:
            return "GET", True, False
        # `typeof o === "string" ? "GET" : o.method`: GET is the fallback, the other verb is the answer.
        return next((v for v in verbs if v != "GET"), "GET"), False, False

    def _is_opaque(self, options: Ref) -> bool:
        """Options exist but their content is unknown, as opposed to a wrapper called without any."""
        if options.type == "identifier":
            b = options.scope.lookup(options.text)
            if b is not None and b.kind == "param" and b.func is not None:
                args = options.env.get(b.func.node.id)
                if args is not None and b.index >= len(args):
                    return False
        return options.type != "object"

    # -- parameters ---------------------------------------------------------

    def _query_params(self, hole: Hole) -> list[Param]:
        out: list[Param] = []
        for item in hole.query or ():
            if isinstance(item, str):
                out.append(Param(item, "query"))
            else:
                text = string_value(item)
                if text is not None:
                    pairs = [kv.partition("=") for kv in text.lstrip("?").split("&")]
                    out.extend(Param(k, "query", example=v or None) for k, _, v in pairs if k)
                else:
                    out.extend(self._object_params(item, "query"))
        return out

    def _object_params(self, ref: Ref, where: str, depth: int = 0) -> list[Param]:
        out: list[Param] = []
        for r in self.p.resolve(ref):
            if r.type == "identifier" and (b := r.scope.lookup(r.text)) is not None and b.fields:
                out.extend(Param(k, where) for k, _, _ in b.fields)
            if r.type == "new_expression" and r.args():
                out.extend(self._object_params(r.args()[0], where, depth + 1))
        for o in self.p.objects(ref)[:3]:
            new = []
            for name, value in self.p.props(o).items():
                if not re.fullmatch(r"[\w$.\-\[\]]+", name) or (is_minified(name) and depth == 0 and len(name) < 2):
                    continue
                new.append(self._typed(name, where, value, depth))
            merge_params(out, new)
        return out

    def _typed(self, name: str, where: str, ref: Ref, depth: int) -> Param:
        param = Param(name, where)
        if depth > 3:
            return param
        for r in self.p.resolve(ref):
            value = literal(r)
            if isinstance(value, bool):
                param.type, param.example = "boolean", value
            elif isinstance(value, int):
                param.type, param.example = "integer", value
            elif isinstance(value, float):
                param.type, param.example = "number", value
            elif isinstance(value, str):
                param.example = value if len(value) < 120 else None
            elif r.type == "object":
                param.type = "object"
                param.children = self._object_params(r, where, depth + 1)
            elif r.type == "array":
                param.type = "array"
            elif r.type in ("binary_expression", "ternary_expression", "template_string"):
                continue
            else:
                continue
            break
        return param

    def _body(self, ref: Ref) -> tuple[list[Param], str | None]:
        """Fields of a request body, looking through JSON.stringify, FormData and URLSearchParams."""
        ref = self.p.origin(ref)
        if ref.type == "identifier" and (b := ref.scope.lookup(ref.text)) is not None and b.fields:
            multipart = any("FormData" in s.module.text(n) for n, s, _ in b.inits)
            params = [self._typed(k, "body", Ref(v, s), 1) if v else Param(k, "body") for k, v, s in b.fields]
            return params, "multipart" if multipart else "form"
        for r in self.p.resolve(ref):
            if r.type == "object":
                return self._object_params(r, "body"), "json"
            if r.type == "call_expression":
                callee = r.child("function")
                name = callee.text if callee is not None else ""
                if name.endswith("stringify") and r.args():
                    kind = "json" if name.startswith("JSON") else "form"
                    return self._object_params(r.args()[0], "body"), kind
            if r.type == "new_expression":
                ctor = r.child("constructor")
                if ctor is not None and ctor.text.endswith("URLSearchParams"):
                    return self._object_params(r, "body"), "form"
        params = self._object_params(ref, "body")
        return params, "json" if params else None

    # -- bare strings -------------------------------------------------------

    def _loose_strings(self) -> None:
        """URLs that never reach a request we understand. The scorer decides whether they matter."""
        seen: set[tuple[str, int]] = set()
        for module in self.p.modules:
            for top, node, scope in module.strings:
                key = (module.name, top.start_byte)
                if key in seen or (module.name, node.start_byte) in self.p.touched:
                    continue
                context = self._context(Ref(top, scope))
                seen.add(key)
                saved = self.p.touched
                self.p.touched, self.p.budget, self.p.free = set(), 400, set()
                values = self.p.strings(Ref(top, scope))
                self.p.touched = saved
                for value in values[:3]:
                    if self._is_dot_relative(value) and top.type not in STRINGS:
                        value = (str(value[0]).lstrip("."), *value[1:])  # "." + "/upload", not "./module"
                    if not self._looks_like_url(value):
                        continue
                    if context in _NAV_CALLEES or context in ("to", "href"):
                        text = "".join(p if isinstance(p, str) else ":" + p.name for p in value)
                        if text.startswith("/") and "/api/" not in text:
                            self.routes.add(text.split("?")[0])
                            continue
                    parsed = parse_url(value, self._query_params)
                    if parsed.dynamic or parsed.error or (parsed.path == "/" and not parsed.params):
                        continue
                    e = Endpoint(
                        method="GET",
                        path=parsed.path,
                        origin=parsed.origin,
                        base_expr=parsed.base_expr,
                        sinks={"string"},
                        locations=[module.location(top)],
                        snippet=module.snippet(top),
                        method_inferred=True,
                        open_ended=parsed.open_ended,
                        context=context,
                    )
                    merge_params(e.params, parsed.params)
                    self.found.append(e)

    @staticmethod
    def _context(ref: Ref) -> str:
        """Property key or callee that a string is handed to."""
        node = ref.node.parent
        hops = 0
        while node is not None and hops < 3:
            if node.type == "pair":
                key = node.child_by_field_name("key")
                return ref.module.text(key).strip("\"'") if key is not None else ""
            if node.type == "arguments" and node.parent is not None:
                return Program._callee_name(ref.module, node.parent) or ""
            if node.type in ("ternary_expression", "parenthesized_expression", "binary_expression", "array"):
                node, hops = node.parent, hops + 1
                continue
            if node.type == "jsx_attribute" and node.named_children:
                return ref.module.text(node.named_children[0])
            if node.type in ("import_statement", "export_statement"):
                return "import"
            return ""
        return ""


def _encloses(func: Func, scope: Scope | None) -> bool:
    while scope is not None:
        if scope.func is func:
            return True
        scope = scope.parent
    return False


def _has_text(value: Value) -> bool:
    return any(isinstance(part, str) and part.strip("/?&=#:. ") for part in value)


def _is_custom_header(name: str) -> bool:
    return name.lower() not in {"accept", "content-type", "user-agent", "accept-language", "cache-control"}


def merge(found: list[Endpoint]) -> list[Endpoint]:
    """Collapse duplicates. A bare string is dropped when a real request covers the same path."""
    merged: dict[tuple[str, str | None, str], Endpoint] = {}
    ordered = sorted(found, key=lambda e: ("string" in e.sinks, e.method_inferred, e.method_defaulted))
    by_shape: dict[str, Endpoint] = {}
    by_site: dict[tuple[Location, str], Endpoint] = {}
    for e in ordered:
        shape = path_shape(e.path)
        key = (e.method, e.origin, shape)
        target = merged.get(key)
        if target is None and ("string" in e.sinks or e.method_inferred):
            target = by_shape.get(shape)
            if target is not None and e.origin is not None and target.origin not in (None, e.origin):
                target = None
        if target is None and e.method_defaulted:
            # The same call seen twice: once as {url, method}, once as fetch(url, <opaque options>).
            target = by_site.get((e.locations[0], shape))
        if target is None:
            merged[key] = e
            by_site.setdefault((e.locations[0], shape), e)
            by_shape.setdefault(shape, e)
            continue
        _absorb(target, e)
    return _drop_unresolved_twins(list(merged.values()))


def _drop_unresolved_twins(endpoints: list[Endpoint]) -> list[Endpoint]:
    """``{baseUrl}/invoices`` says nothing new once ``https://billing.host/v1/invoices`` is known."""
    resolved: dict[str, list[Endpoint]] = {}
    for e in endpoints:
        if e.base_expr is None and "string" not in e.sinks:
            resolved.setdefault(e.method, []).append(e)
    out = []
    for e in endpoints:
        shape = path_shape(e.path)
        twin = None
        if e.base_expr is not None and e.origin is None:
            # The original source reads `${process.env.API_URL}/users`; its bundle has the value inlined.
            original = all(loc.file.startswith("source://") for loc in e.locations)
            twin = next(
                (
                    r
                    for r in resolved.get(e.method, [])
                    if path_shape(r.path).endswith(shape) and (original or not set(r.locations).isdisjoint(e.locations))
                ),
                None,
            )
        if twin is None:
            out.append(e)
        else:
            _absorb(twin, e)
            twin.base_expr = None
    return out


def _absorb(target: Endpoint, other: Endpoint) -> None:
    ours = [p for p in target.params if p.location == "path"]
    theirs = [p for p in other.params if p.location == "path"]
    if len(ours) == len(theirs):
        for a, b in zip(ours, theirs, strict=True):
            if a.name in ("id",) or (a.name.startswith("id") and b.name not in ("id",)):
                if all(p.name != b.name for p in ours):
                    target.path = target.path.replace("{" + a.name + "}", "{" + b.name + "}")
                    a.name = b.name
    merge_params(target.params, [p for p in other.params if p.location != "path"])
    target.sinks |= other.sinks - {"string"}
    target.base_expr = target.base_expr or other.base_expr
    target.open_ended = target.open_ended and other.open_ended
    target.body_type = target.body_type or other.body_type
    for loc in other.locations:
        if loc not in target.locations and len(target.locations) < 5:
            target.locations.append(loc)
