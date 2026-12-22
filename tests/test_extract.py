import pytest

from conftest import found, params, run, signature


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ('fetch("/api/users")', "GET /api/users"),
        ('window.fetch("/api/users",{method:"post"})', "POST /api/users"),
        ("fetch(`/api/users/${userId}/posts`)", "GET /api/users/{userId}/posts"),
        ('fetch("/api/users/".concat(e.id,"/posts"))', "GET /api/users/{userId}/posts"),
        ('var x=new XMLHttpRequest;x.open("PUT","/api/a/b",!0)', "PUT /api/a/b"),
        ('axios({url:"/api/a/b",method:"DELETE"})', "DELETE /api/a/b"),
        ('$.ajax({url:"/api/a/b",type:"POST",data:{x:1}})', "POST /api/a/b"),
        ('$.getJSON("/api/a/b",function(d){})', "GET /api/a/b"),
        ('navigator.sendBeacon("/api/track/e",d)', "POST /api/track/e"),
        ('new WebSocket("wss://ws.acme.test/v1/live")', "GET wss://ws.acme.test/v1/live"),
        ('fetch(["/api","users",id].join("/"))', "GET /api/users/{userId}"),
        ('fetch(new URL("/api/a/b","https://api.acme.test/x"))', "GET https://api.acme.test/api/a/b"),
        ('const E={users:{one:"/api/users/:id"}};fetch(E.users.one.replace(":id",u))', "GET /api/users/{userId}"),
        ('b.query({query:e=>({url:`/api/posts/${e}`,method:"DELETE"})})', "DELETE /api/posts/{postId}"),
        ("fetch(`${location.origin}/api/a/b`)", "GET /api/a/b"),
        ("fetch(`${location.protocol}//${location.host}/api/a/b`)", "GET /api/a/b"),
        ('fetch("/api/\\u0061dmin/x")', "GET /api/admin/x"),
    ],
)
def test_request_styles(code: str, expected: str) -> None:
    assert found(code) == [expected]


def test_base_url_of_an_axios_instance() -> None:
    code = 'const c=ax.create({baseURL:"https://api.acme.test/v1"});c.get("/me");c.post("/me/keys",{name:"x"})'
    assert found(code) == ["GET https://api.acme.test/v1/me", "POST https://api.acme.test/v1/me/keys"]


def test_axios_defaults() -> None:
    assert found('ax.defaults.baseURL="/api/v3";ax.get("/orders/recent")') == ["GET /api/v3/orders/recent"]


def test_wrapper_reports_callers_and_not_itself() -> None:
    code = """
      const B="/api/v2";function r(m,p,d){return fetch(B+p,{method:m,body:JSON.stringify(d)})}
      const c={get:p=>r("GET",p),post:(p,d)=>r("POST",p,d)};
      c.get("/users/"+e.id);c.post("/users",{email:x,admin:!1});
    """
    report = run(code)
    assert sorted(f"{e.method} {e.path}" for e in report.endpoints) == [
        "GET /api/v2/users/{userId}",
        "POST /api/v2/users",
    ]
    assert params(report, "body")["POST /api/v2/users"] == ["email", "admin"]


def test_wrapper_taking_one_options_object() -> None:
    code = """
      async function send({method:m,path:p,query:q}){return fetch(`/api${p}`,{method:m})}
      send({method:"PATCH",path:`/teams/${t}/name`});
    """
    assert found(code) == ["PATCH /api/teams/{teamId}/name"]


def test_same_minified_name_in_different_scopes() -> None:
    code = 'function a(){var e="/api/one/x";fetch(e)}function b(){var e="/api/two/x";fetch(e)}'
    assert found(code) == ["GET /api/one/x", "GET /api/two/x"]


def test_class_client() -> None:
    code = """
      class Base{constructor(u){this.root=u}send(p,o){return fetch(this.root+p,o)}}
      class Api extends Base{drop(id){return this.send(`/jobs/${id}`,{method:"DELETE"})}}
      new Api("/internal/v1").drop(jobId);
    """
    assert found(code) == ["DELETE /internal/v1/jobs/{jobId}"]


def test_base_url_passed_through_super() -> None:
    code = """
      class Base{constructor(u){this.root=u}send(p){return fetch(this.root+p)}}
      class Api extends Base{constructor(){super("/internal/v2")}list(){return this.send("/jobs/all")}}
      new Api().list();
    """
    assert found(code) == ["GET /internal/v2/jobs/all"]


def test_url_built_in_steps() -> None:
    report = run('let u="/api/search";u+="?q="+encodeURIComponent(q);if(p)u+="&page="+p;fetch(u)')
    assert params(report, "query") == {"GET /api/search": ["q", "page"]}


def test_query_from_url_search_params() -> None:
    report = run("const s=new URLSearchParams({from:a,to:b});fetch(`/api/audit/log?${s}`)")
    assert params(report, "query") == {"GET /api/audit/log": ["from", "to"]}


def test_form_data_fields() -> None:
    report = run(
        'const f=new FormData;f.append("file",x);f.append(`note`,y);fetch("/api/up/load",{method:"POST",body:f})'
    )
    (endpoint,) = report.endpoints
    assert endpoint.body_type == "multipart"
    assert [p.name for p in endpoint.params] == ["file", "note"]


def test_body_types_and_nesting() -> None:
    report = run('ax.post("/api/orders/new",{count:3,gift:!0,note:"hi",address:{city:c}})')
    types = {p.name: p.type for p in report.endpoints[0].params}
    assert types == {"count": "integer", "gift": "boolean", "note": "string", "address": "object"}


def test_linking_across_es_modules() -> None:
    client = 'const r=(m,p)=>fetch("/api"+p,{method:m});export{r as t}'
    page = 'import{t as n}from"./client.js";n("DELETE",`/files/${f}`)'
    assert found(client_js=client, page_js=page) == ["DELETE /api/files/{fileId}"]


def test_linking_through_reexports() -> None:
    assert found(
        base_js='export const ROOT="/api/v9";',
        index_js='export*from"./base.js"',
        page_js='import{ROOT as r}from"./index.js";fetch(r+"/health/deep")',
    ) == ["GET /api/v9/health/deep"]


def test_babel_es5_class_and_default_arguments() -> None:
    code = """
      var A=function(){function e(){_classCallCheck(this,e)}return _createClass(e,[{key:"request",value:function(e){
        var t=arguments.length>1&&void 0!==arguments[1]?arguments[1]:"GET";return fetch(e,{method:t})}}]),e}();
      var a=new A;a.request("/api/pkg/list");a.request("/api/pkg/drop","DELETE");
    """
    assert found(code) == ["DELETE /api/pkg/drop", "GET /api/pkg/list"]


@pytest.mark.parametrize(
    "code",
    [
        'const m=new Map;m.get("/api/a/b")',
        'app.get("/api/a/b",(req,res)=>res.end())',
        'cache.get("content/type")',
        'window.open("/api/help","_blank")',
        "function get(k){return store.get(k)}get('react')",
    ],
)
def test_lookalikes_are_not_requests(code: str) -> None:
    assert not [e for e in run(code).endpoints if e.sinks != {"string"}]


def test_localhost_default_becomes_the_target() -> None:
    report = run('const b="http://localhost:3000";fetch(b+"/api/a/b")')
    assert report.endpoints[0].origin is None
    assert report.endpoints[0].base_expr == "http://localhost:3000"


def test_routes_are_kept_apart_from_the_api() -> None:
    report = run('const r=[{path:"/admin/users",component:X}];nav.push("/billing/plans");fetch("/api/a/b")')
    assert report.routes == ["/admin/users", "/billing/plans"]
    assert [e.path for e in report.endpoints] == ["/api/a/b"]


def test_graphql_from_string_and_from_compiled_document() -> None:
    report = run(
        "const q=`mutation DropUser($id: ID!) { dropUser(id: $id) { ok } audit { id } }`",
        'const d={kind:"Document",definitions:[{kind:"OperationDefinition",operation:"query",name:{kind:"Name",'
        'value:"Me"},variableDefinitions:[],selectionSet:{kind:"SelectionSet",selections:[{kind:"Field",'
        'name:{kind:"Name",value:"viewer"}}]}}]}',
    )
    assert [(g.kind, g.name, g.fields) for g in report.graphql] == [
        ("mutation", "DropUser", ["dropUser", "audit"]),
        ("query", "Me", ["viewer"]),
    ]
    assert report.graphql[0].variables == {"id": "ID!"}


def test_typescript_and_vue_sources() -> None:
    assert found(
        api_ts="export const load = async (id: string): Promise<U> => (await fetch(`/api/u/${id}` as string)).json()",
        page_vue="<template><a href='/x'/></template>\n<script setup lang='ts'>\nfetch('/api/vue/x')\n</script>",
    ) == ["GET /api/u/{id}", "GET /api/vue/x"]


def test_hostile_input_terminates() -> None:
    cyclic = "var a=b,b=a;fetch(a);function f(x){return f(x)}fetch(f(1));class A extends A{};new A().get('/api/x/y')"
    deep = "fetch(" + "(" * 3000 + '"/api/deep/x"' + ")" * 3000 + ")"
    concat = "fetch(" + "+".join(['"/api/a"', *(["x"] * 5000)]) + ")"
    broken = 'fetch("/api/still/works");function({{{'
    assert "GET /api/still/works" in found(cyclic, deep, concat, broken)


def test_long_concatenation_keeps_its_tail() -> None:
    code = "fetch(" + "+".join(['"/api/a"', *(f'"/s{i}x"' for i in range(30))]) + ")"
    assert found(code)[0].endswith("/s29x")


def test_unknown_options_do_not_pass_for_get() -> None:
    (endpoint,) = run("fetch(`/api/jobs/${jobId}/run`,options)").endpoints
    assert endpoint.method_inferred
    code = """
      const send=c=>{const o={headers:{}};c.method&&(o.method=c.method);return fetch(c.url,build(o))};
      send({method:"POST",url:`/api/jobs/${jobId}/run`});
    """
    assert found(code) == ["POST /api/jobs/{jobId}/run"]


def test_verb_chosen_by_argument_type() -> None:
    code = """
      const send=async e=>{
        const o={method:typeof e=="string"?"GET":e.method};
        return fetch(typeof e=="string"?e:e.url,o)};
      send({method:"POST",url:"/api/v1/vector/upsert/"+flowId});
    """
    assert found(code) == ["POST /api/v1/vector/upsert/{flowId}"]


def test_example_values_travel_through_two_wrappers() -> None:
    code = """
      const send=(m,p,b)=>fetch("/api"+p,{method:m,body:JSON.stringify(b)});
      const http={patch:(p,b)=>send("PATCH",p,b)};
      const setRole=(u,r)=>http.patch(`/users/${u}/role`,{role:r});
      setRole(user.id,"owner");
    """
    (endpoint,) = run(code).endpoints
    assert [p.example for p in endpoint.params if p.name == "role"] == ["owner"]


def test_es5_class_with_accessors() -> None:
    """Methods after a getter or setter were lost once."""
    code = """
      var A=function(){function e(){}return _createClass(e,[{key:"root",get:function(){return "/api/v3"}},
        {key:"mode",set:function(t){}},{key:"drop",value:function(p){return fetch(p,{method:"DELETE"})}}]),e}();
      var a=new A;a.drop("/api/users/42");fetch(a.root+"/teams");
    """
    assert found(code) == ["DELETE /api/users/42", "GET /api/v3/teams"]


def test_getters_are_evaluated() -> None:
    code = 'class C{get root(){return "/api/v3"}list(){return fetch(this.root+"/teams")}}'
    assert found(code) == ["GET /api/v3/teams"]
    assert found('const c={get root(){return "/api/v3"}};fetch(c.root+"/teams")') == ["GET /api/v3/teams"]


def test_huge_body_does_not_cost_the_base_url() -> None:
    fields = ",".join(f"k{i}:{{a:x{i},b:[1],c:{{d:y{i},...z{i}}}}}" for i in range(900))
    report = run(
        f"""const api=axios.create({{baseURL:"https://api.acme.test/v2"}});const big={{{fields}}};
        api.post("/orders",big)"""
    )
    assert [signature(e) for e in report.endpoints] == ["POST https://api.acme.test/v2/orders"]


def test_get_request_has_no_body() -> None:
    report = run('fetch("/api/a/b",{method:"GET",body:{name:1}})')
    assert params(report, "body") == {"GET /api/a/b": []}


def test_graphql_document_variable_types() -> None:
    def typ(*wrappers: str) -> str:
        out = '{kind:"NamedType",name:{kind:"Name",value:"ID"}}'
        for w in reversed(wrappers):
            out = f'{{kind:"{w}",type:{out}}}'
        return out

    variables = ",".join(
        f'{{kind:"VariableDefinition",variable:{{kind:"Variable",name:{{kind:"Name",value:"{name}"}}}},type:{t}}}'
        for name, t in [
            ("ids", typ("NonNullType", "ListType", "NonNullType")),
            ("tags", typ("ListType")),
            ("one", typ("NonNullType")),
        ]
    )
    (op,) = run(
        f"""const d={{kind:"Document",definitions:[{{kind:"OperationDefinition",operation:"subscription",
        name:{{kind:"Name",value:"Watch"}},variableDefinitions:[{variables}],selectionSet:{{kind:"SelectionSet",
        selections:[{{kind:"Field",name:{{kind:"Name",value:"events"}}}}]}}}}]}}"""
    ).graphql
    assert op.variables == {"ids": "[ID!]!", "tags": "[ID]", "one": "ID!"}
    assert op.document == "subscription Watch($ids: [ID!]!, $tags: [ID], $one: ID!) { events }"
