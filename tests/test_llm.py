import json

import pytest

from conftest import Received, Server
from jsveil import llm
from jsveil.models import SourceFile
from jsveil.pipeline import Options, analyze

KEY = "AKIA" + "Q7DEMO5FAKE3KEY2"
CODE = f'const a={{one:"/tenant/list",two:"/pricing/plans",key:"{KEY}"}};fetch("/api/sure/x")'


def scan(triage: llm.Triage):
    return analyze("t", [SourceFile("a.js", CODE)], Options("https://a.test", triage=triage))


def test_model_settles_borderline_strings_only() -> None:
    prompts = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        items = json.loads(prompt)["candidates"]
        verdicts = [
            {"id": i["id"], "verdict": "api" if "tenant" in i["url"] else "noise", "reason": "looks so"} for i in items
        ]
        verdicts.append({"id": 999, "verdict": "api", "reason": "invented"})
        return "Sure!\n```json\n" + json.dumps({"verdicts": verdicts}) + "\n```"

    report = scan(llm.Triage(ask))
    assert [e.path for e in report.endpoints] == ["/api/sure/x", "/tenant/list"]
    assert "LLM: api (looks so)" in report.endpoints[1].reasons
    assert "/api/sure/x" not in "".join(json.loads(prompts[0])["candidates"][0]["url"])
    assert KEY not in prompts[0]


@pytest.mark.parametrize("answer", ["", "no json here", '{"verdicts": 5}', '{"verdicts": [{"id": "0"}, 7]}', "[]"])
def test_bad_answers_fall_back_to_heuristics(answer: str) -> None:
    report = scan(llm.Triage(lambda _: answer))
    assert [e.path for e in report.endpoints] == ["/api/sure/x"]


def test_openai_compatible_server_without_structured_output(server: Server) -> None:
    def reply(r: Received):
        body = json.loads(r.body)
        if "response_format" in body:
            return 400, {}, "unsupported"
        answer = {"verdicts": [{"id": 0, "verdict": "api", "reason": "x"}, {"id": 1, "verdict": "api", "reason": "x"}]}
        content = json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]})
        return 200, {"Content-Type": "application/json"}, content

    server.fallback = reply
    report = scan(llm.Triage(llm.connect("custom", "tiny", server.url + "/v1")))
    assert len(report.endpoints) == 3
    assert server.log[-1].path == "/v1/chat/completions"


def test_unreachable_model_is_a_warning() -> None:
    report = scan(llm.Triage(llm.connect("custom", "tiny", "http://127.0.0.1:9/v1")))
    assert len(report.endpoints) == 1
    assert any("heuristics only" in w for w in report.warnings)
