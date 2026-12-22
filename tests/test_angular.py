"""Angular: services come from an injector, form state lives in signals, and the client is a class too."""

import pytest

from conftest import found, params, run

CLIENT = """
class HttpClient{constructor(e){this.handler=e}
  request(e,t,n={}){return this.handler.handle(e,t,n)}
  get(e,t={}){return this.request("GET",e,t)}
  post(e,t,n={}){return this.request("POST",e,opts(n,t))}
  static \u0275fac=function(t){return new(t||HttpClient)(inj(Handler))}}
function opts(e,t){return{body:t,headers:e.headers}}
function inj(e){return current.get(e)}
"""
FIELDS = "http=inj(HttpClient);"
CONSTRUCTOR = "constructor(e){this.http=e}"


def app(service_style: str, arguments: str = "") -> str:
    return (
        CLIENT
        + """
var env={production:!0,hostServer:"."};
var Users=(()=>{class e{<FIELDS> host=env.hostServer+"/rest/user";
  login(t){return this.http.post(this.host+"/login",t).pipe(m(n=>n.data))}
  find(t){return this.http.get(`${this.host}/${t}`)}
  static \u0275fac=function(i){return new(i||e)(<ARGS>)}}return e})();
var Page=(()=>{class e{users=inj(Users);model=signal({email:"",password:""});user={};
  submit(){let t={email:this.model().email,password:this.model().password};this.users.login(t).subscribe()}
  static \u0275fac=function(i){return new(i||e)}}return e})();
""".replace("<FIELDS>", service_style).replace("<ARGS>", arguments)
    )


@pytest.mark.parametrize("code", [app(FIELDS), app(CONSTRUCTOR, "inj(HttpClient)")], ids=["inject()", "constructor"])
def test_injected_service(code: str) -> None:
    report = run(code)
    assert sorted(f"{e.method} {e.path}" for e in report.endpoints) == [
        "GET /rest/user/{userId}",
        "POST /rest/user/login",
    ]
    assert params(report, "body") == {"GET /rest/user/{userId}": [], "POST /rest/user/login": ["email", "password"]}


SPREAD = "var D=(e,t)=>{for(var n in t||(t={}))e[n]=t[n];return e};"


@pytest.mark.parametrize(
    "state",
    [
        'start={city:"",zip:""};model=signal(D({},this.start));save(){let t=D({},this.model());this.send(t)}',
        "model={};save(){this.model.city=this.a.value;this.model.zip=this.b.value;this.send(this.model)}",
        "save(){let f=new FormData;f.append('city',this.a);f.append('zip',this.b);this.send(f)}",
    ],
    ids=["signal", "field", "form-data"],
)
def test_body_built_from_component_state(state: str) -> None:
    code = SPREAD + 'class Page{send(b){return http.post("/api/address",b)}' + state + "}"
    assert params(run(code), "body") == {"POST /api/address": ["city", "zip"]}


def test_path_relative_to_the_page() -> None:
    assert found('var h=".";http.get(h+"/rest/captcha")') == ["GET /rest/captcha"]
    assert found('new Uploader({url:cfg.host+"/file-upload"});var cfg={host:"."}') == ["GET /file-upload"]
    assert found('load("./components/upload");import("./api/users.js")') == []


def test_maps_do_not_starve_real_requests() -> None:
    lookups = "function look(k){return cache.get(k)}" + "look(a.b);" * 2000
    assert found(lookups * 2 + 'function api(p){return client.get(p)}api("/api/a/b")') == ["GET /api/a/b"]
