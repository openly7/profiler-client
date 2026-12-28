"""The Analyze page: the chat with the user's own LLM, against stand-ins that speak each request format.

What matters most is what leaves the computer: codes and figures, never a name from the report."""
import gzip
import itertools
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from test_app import local, openly7, request  # noqa: F401 -- fixtures

from profiler_client import llm
from profiler_client.analyze import _SPECS, SYSTEM, Analyze, _checked
from profiler_client.mcp_server import ToolProblem, Tools
from profiler_client.page import STATIC, analyze_page
from profiler_client.pseudonym import TOKEN
from profiler_client.report import keep_last_report, last_report_path, write_name_list

DATA = Path(__file__).parent / "data"
KEY = "sk-secret-0123456789"
CODE = re.compile(r"(?:h|name):[0-9a-f]{12}")


def _raw(which: str) -> bytes:
    return gzip.decompress((DATA / which / "report.json.gz").read_bytes())


KEPT, SEALED = _raw("agent-flow"), _raw("savings-overview")  # names as they are, and pseudonyms


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for spec in llm.PROVIDERS.values():
        for name in spec["env"]:
            monkeypatch.delenv(name, raising=False)


class StandIn(BaseHTTPRequestHandler):
    """An LLM in the format of the path asked for. It calls the connection test, or each tool in ``server.plan``,
    then answers: with the test's word, or with ``server.says``."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        server, body = self.server, json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        server.seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        time.sleep(server.wait)
        code, reply = 200, None
        if server.refuses:
            code, reply = server.refuses(self.path, body) or (200, None)
        if reply is None:
            reply = self._reply(body)
        out = json.dumps(reply).encode()
        self.send_response(code)
        if code == 302:
            self.send_header("Location", reply["to"])
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def _reply(self, body):
        text = json.dumps(body)
        testing = "connection_test" in text
        done = sum(text.count(f'"{m}"') for m in ("tool_result", "function_call_output", "tool_call_id", "toolResult"))
        if testing and self.server.no_tools:
            return self._say("Hello!", None)
        if testing:
            words = re.findall(r"ready\d{4}", text)
            return self._say(words[-1], None) if words else self._say("", ("connection_test", {}))
        asked = done - self.server.before
        if asked < len(self.server.plan):
            return self._say("Let me look.", self.server.plan[asked])
        self.server.before = done
        return self._say(self.server.says, None)

    def _say(self, text, call):
        name, given = call or (None, None)
        if self.path.endswith("/v1/messages"):
            content = [{"type": "thinking", "thinking": "", "signature": "s1"}, {"type": "text", "text": text}]
            if call:
                content.append({"type": "tool_use", "id": "t1", "name": name, "input": given})
            return {"content": content, "stop_reason": "tool_use" if call else "end_turn", "usage": {"input_tokens": 5, "output_tokens": 2}}
        if self.path.endswith("/responses"):
            out = [{"type": "reasoning", "id": "r1", "encrypted_content": "e1"},
                   {"type": "message", "content": [{"type": "output_text", "text": text}]}]
            if call:
                out.append({"type": "function_call", "call_id": "t1", "name": name, "arguments": json.dumps(given)})
            return {"status": "completed", "output": out, "usage": {"input_tokens": 5, "output_tokens": 2}}
        if self.path.endswith("/converse"):
            content = [{"reasoningContent": {"reasoningText": {"text": "", "signature": "s1"}}}, {"text": text}]
            if call:
                content.append({"toolUse": {"toolUseId": "t1", "name": name, "input": given}})
            return {"output": {"message": {"role": "assistant", "content": content}}, "usage": {"inputTokens": 5, "outputTokens": 2},
                    "stopReason": "tool_use" if call else "end_turn"}
        message = {"role": "assistant", "content": text, "annotations": []}
        if call:
            message["tool_calls"] = [{"id": "t1", "type": "function", "function": {"name": name, "arguments": json.dumps(given)},
                                      "extra_content": {"google": {"thought_signature": "s1"}}}]
        return {"choices": [{"message": message, "finish_reason": "tool_calls" if call else "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}


@pytest.fixture
def stand_in():
    server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    server.seen, server.plan, server.says, server.before, server.wait = [], [("list_findings", {})], "Fix the first one.", 0, 0
    server.refuses, server.no_tools = None, False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()
    server.server_close()


def _fields(stand_in, **more) -> dict:
    return {"address": f"{stand_in.url}/v1", "model": "m1", **more}


def _connected(stand_in, raw: bytes = KEPT) -> Analyze:
    keep_last_report(raw)
    chat = Analyze()
    assert chat.connect("other", _fields(stand_in, key=KEY, title="Bank LLM"))["connected"] == "Bank LLM, m1"
    stand_in.seen.clear()
    return chat


def _sent(stand_in) -> str:
    return "\n".join(json.dumps(r["body"], ensure_ascii=False) for r in stand_in.seen)


def _names(raw: bytes) -> set[str]:
    """The workflow, agent and step names a report holds, as its flow and its findings give them."""
    data, found = json.loads(raw), set()
    for flow, report in data.get("reports", {"": data}).items():
        found.add(flow)
        for node in (report.get("graph") or {}).get("nodes", []):
            found |= {node.get("agent"), node.get("step", node["id"])}
    return {n for n in found if n and not n.startswith("@")}


# --- the formats ---

FORMATS = {
    "anthropic": (llm.Messages, "", {"x-api-key": KEY}),
    "openai": (llm.Responses, "/v1", {"authorization": f"Bearer {KEY}"}),
    "chat": (llm.ChatCompletions, "/v1", {"authorization": f"Bearer {KEY}"}),
    "bedrock": (llm.Converse, "", {"authorization": f"Bearer {KEY}"}),
}


@pytest.mark.parametrize("which", FORMATS)
def test_a_question_goes_to_the_report_and_back_in_every_format(which, stand_in, monkeypatch):
    kind, path, headers = FORMATS[which]
    monkeypatch.setattr(llm, "_formats", lambda provider, given, key: [kind(stand_in.url + path, given["model"], key, headers)])
    keep_last_report(KEPT)
    chat = Analyze()
    chat.connect("other", _fields(stand_in, key=KEY))
    test = _sent(stand_in)
    assert "connection_test" in test and "list_findings" not in test and not CODE.search(test)  # nothing from the report
    stand_in.seen.clear()
    stand_in.plan = [("list_findings", {"limit": 2}), ("explain_costs", {})]
    for question in ("What first?", "And then?"):
        out = chat.ask(question)
        assert out["message"]["answer"] == "Fix the first one."  # not what it said before it had read the report
        assert [r["tool"] for r in out["message"]["read"]] == ["list_findings", "explain_costs"]
    assert len(stand_in.seen) == 6 and out["tokens"] == 6 * 7
    assert all(headers.items() <= r["headers"].items() for r in stand_in.seen)
    # every request holds the one before it unchanged, with the LLM's own reasoning and signatures
    talks = [r["body"].get("messages") or r["body"]["input"] for r in stand_in.seen]
    assert all(later[:len(earlier)] == earlier for earlier, later in itertools.pairwise(talks))
    assert {"openai": '"e1"'}.get(which, '"s1"') in json.dumps(talks[-1])


def test_openai_is_asked_to_store_nothing(stand_in):
    call = llm.Responses(stand_in.url, "m1", KEY, {})
    call.start("s", _SPECS)
    call.ask("hi")
    call.turn()
    assert stand_in.seen[0]["body"]["store"] is False


def test_where_each_llm_is_and_how_its_key_goes(monkeypatch):
    def first(provider, **given):
        found = llm._formats(provider, {"model": "a/b", **given}, KEY)[0]
        return type(found), found.base, found.headers

    assert first("anthropic")[:2] == (llm.Messages, "https://api.anthropic.com")
    assert first("anthropic")[2]["x-api-key"] == KEY
    assert first("openai")[:2] == (llm.Responses, "https://api.openai.com/v1")
    assert first("gemini")[:2] == (llm.ChatCompletions, "https://generativelanguage.googleapis.com/v1beta/openai")
    assert first("azure", address="https://x.openai.azure.com/") == (llm.Responses, "https://x.openai.azure.com/openai/v1", {"api-key": KEY})
    assert first("bedrock", region="us-east-1")[:2] == (llm.Converse, "https://bedrock-runtime.us-east-1.amazonaws.com")
    assert first("other", address="https://llm.corp.example/v1/chat/completions")[1] == "https://llm.corp.example/v1"
    posted = []
    monkeypatch.setattr(llm, "_post", lambda url, *a: posted.append(url) or {"output": {"message": {"content": [{"text": "x"}]}}})
    llm._formats("bedrock", {"model": "a/b:1", "region": "eu-west-1"}, KEY)[0].turn()
    assert posted == ["https://bedrock-runtime.eu-west-1.amazonaws.com/model/a%2Fb%3A1/converse"]


@pytest.mark.parametrize("provider,given", [
    ("other", {"address": "http://llm.corp.example/v1"}), ("other", {"address": "https://u:p@llm.example/v1"}),
    ("other", {"address": "https://llm.example/v1?key=1"}), ("other", {"address": "file:///etc/passwd"}),
    ("other", {"address": "https://[bad/v1"}), ("local", {"address": "https://llm.corp.example/v1"}),
    ("azure", {"address": "https://openai.azure.com.evil.example"}), ("azure", {"address": "http://x.openai.azure.com"}),
    ("bedrock", {"region": "evil.example/"}), ("bedrock", {"region": ""}), ("nobody", {}), (None, {}), (["other"], {})])
def test_a_wrong_address_is_refused_before_anything_is_sent(provider, given, monkeypatch):
    monkeypatch.setattr(llm, "_post", lambda *a: pytest.fail("sent"))
    with pytest.raises(llm.LlmError):
        llm.connect(provider, {"model": "m", "key": KEY, **given})


def test_another_format_is_tried_when_the_server_does_not_know_the_first(stand_in):
    stand_in.refuses = lambda path, body: (404, {"error": {"message": "no such route"}}) if "chat" in path else None
    _, connection = llm.connect("other", _fields(stand_in))
    assert type(connection) is llm.Responses
    stand_in.refuses = lambda path, body: (400, {"error": {"message": "no reasoning"}}) if "chat" in path or "include" in body else None
    assert type(llm.connect("other", _fields(stand_in))[1]) is llm.PlainResponses
    stand_in.refuses = lambda path, body: (404, {"error": {"message": f"unknown model at {path}"}})
    with pytest.raises(llm.LlmError, match="404: unknown model at /v1/chat"):  # the likeliest format's own words
        llm.connect("other", _fields(stand_in))


@pytest.mark.parametrize("code", [401, 429])
def test_a_refused_key_is_said_at_once_and_never_shown(stand_in, code):
    stand_in.refuses = lambda path, body: (code, {"error": {"message": f"bad key {KEY}\nsee help"}})
    with pytest.raises(llm.LlmError) as said:
        llm.connect("other", _fields(stand_in, key=KEY))
    assert len(stand_in.seen) == 1 and KEY not in str(said.value) and "bad key [key] see help" in str(said.value)


def test_a_redirect_is_refused_so_the_key_goes_nowhere_else(stand_in):
    stand_in.refuses = lambda path, body: (302, {"to": f"{stand_in.url}/elsewhere"})
    with pytest.raises(llm.LlmError, match="redirect"):
        llm.connect("other", _fields(stand_in, key=KEY))
    assert len(stand_in.seen) == 1


def test_a_model_without_tools_is_not_connected(stand_in):
    stand_in.no_tools = True
    chat = Analyze()
    with pytest.raises(llm.LlmError, match="can use tools"):
        chat.connect("other", _fields(stand_in))
    assert chat.state()["connected"] is None and len(stand_in.seen) == 1


# --- the key ---

def test_a_key_on_this_computer_is_named_and_used_only_after_connect(stand_in, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setattr(llm, "_formats", lambda provider, given, key: [llm.Responses(stand_in.url, "m", key, {"x-key": key})])
    chat = Analyze()
    state = chat.state()
    assert {p["id"]: p["key_found"] for p in state["llms"]}["openai"] == "OPENAI_API_KEY" and stand_in.seen == []
    assert KEY not in json.dumps(state)
    state = chat.connect("openai", {"model": "m"})
    assert stand_in.seen[0]["headers"]["x-key"] == KEY and KEY not in json.dumps(state)
    # an address the user typed never gets a key they didn't give
    monkeypatch.undo()
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    stand_in.seen.clear()
    Analyze().connect("other", _fields(stand_in))
    assert KEY not in json.dumps(stand_in.seen)


def test_disconnect_forgets_the_llm_and_the_chat(stand_in):
    chat = _connected(stand_in)
    chat.ask("What first?")
    state = chat.disconnect()
    assert state["connected"] is None and state["messages"] == [] and chat._connection is None
    with pytest.raises(ValueError, match="connect your LLM"):
        chat.ask("again")


# --- names stay here ---

@pytest.mark.parametrize("raw", [KEPT, SEALED], ids=["kept names", "pseudonyms"])
def test_no_name_of_the_report_reaches_the_llm(raw, stand_in):
    names = _names(raw)
    if raw is SEALED:  # give every pseudonym a name, as this computer's name list does
        tokens = sorted(set(TOKEN.findall(raw.decode())))
        listed = {t: f"acme step{i}" for i, t in enumerate(tokens)}
        write_name_list(json.loads(raw)["payload_sha256"], listed)
        names = {listed[n] for n in names if n in listed}
    assert len(names) > 5
    chat = _connected(stand_in, raw)
    listed = Tools([last_report_path().parent]).list_findings(str(last_report_path()), limit=100)
    ids = [f["id"] for f in listed["findings"]][:20]
    flows = [w["workflow"] for w in listed["workflows"]][:5]
    stand_in.plan = [("list_findings", {"limit": 100}), ("plan_fixes", {"findings": ids}), ("report_quality", {}),
                     *(("get_finding", {"finding": i}) for i in ids[:4])]
    chat.ask("Tell me about " + ", ".join(sorted(names)))
    stand_in.plan = [(tool, {"workflow": n}) for n in flows for tool in ("explain_costs", "show_flow")]
    out = chat.ask("And the rest?")["message"]
    sent = _sent(stand_in)
    assert len(out["read"]) == len(stand_in.plan) and all(r["answer"].startswith("{") for r in out["read"])
    private = {n for n in names if chat.seal(n)["sealed"] != n}
    assert len(private) >= len(names) * 0.8, names - private  # the others are public words, such as Read
    leaked = {n for n in private if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(n)}(?![A-Za-z0-9_-])", sent)}
    assert not leaked
    # and every code the LLM got has its name back here
    codes = set(CODE.findall(sent)) - set(CODE.findall(SYSTEM))  # its two examples
    assert len(codes) > 5 and codes == set(chat._chat.names.real(" ".join(codes)))


def test_the_answer_comes_back_with_the_names_beside_its_codes(stand_in):
    chat = _connected(stand_in)
    name = next(n for n in sorted(_names(KEPT)) if "-" in n or "_" in n)
    code = chat.seal(name)["sealed"]
    assert CODE.fullmatch(code)
    stand_in.says = f"Start with **{code}**, not name:000000000000."
    message = chat.ask(f"Why is {name} expensive?")["message"]
    assert message["question"] == f"Why is {code} expensive?" and message["answer"] == stand_in.says
    assert message["names"] == {code: name}
    assert chat.state()["messages"] == [message]  # a reload shows the same chat


def _report_with(*steps: str) -> bytes:
    data = json.loads(KEPT)
    report = next(iter(data["reports"].values()))
    report["graph"]["nodes"] = [{"id": s, "step": s, "kind": "step", "agent": "claim-assistant", "occurrences": 1, "cost": 1} for s in steps]
    return json.dumps(data).encode()


def test_a_name_is_found_however_it_is_typed():
    keep_last_report(_report_with("claim", "get_open_claims", "from", "5", "x", "a.b*c"))
    chat = Analyze()

    def seal(text):
        return chat.seal(text)["sealed"]

    code = seal("claim-assistant")
    for typed in ("Claim-Assistant", "claim assistant", "claim_assistant", "CLAIM  ASSISTANT"):
        assert seal(f"why {typed}?") == f"why {code}?"
    assert seal("למה ב-claim-assistant ובclaim-assistant?") == f"למה ב-{code} וב{code}?"  # a Hebrew prefix touches the name
    assert chat._chat.names.real(f"וב{code}") == {code: "claim-assistant"}
    assert seal("claim") != code and CODE.fullmatch(seal("claim"))  # the longer name first, and the shorter on its own
    assert seal("a.b*c") != "a.b*c" and seal("aXbc") == "aXbc"
    assert seal("my reclaimed top 5 from x to 10") == "my reclaimed top 5 from x to 10"  # not names, or words any question needs
    assert seal("h:" + "a" * 64) == "h:" + "a" * 12


def test_two_codes_of_one_name_are_both_sent():
    tokens = ["h:" + c * 64 for c in "ab"]
    keep_last_report(_report_with(*tokens))
    write_name_list(json.loads(KEPT)["payload_sha256"], {tokens[0]: "triage", tokens[1]: "triage", "h:" + "c" * 64: "other data"})
    chat = Analyze()
    assert chat.seal("triage")["sealed"] == f"{tokens[0][:14]} or {tokens[1][:14]}"
    assert chat.seal("other data")["sealed"] == "h:" + "c" * 12  # a name this computer knows, though the report hasn't its code


def test_a_report_without_its_name_list_says_so():
    keep_last_report(SEALED)
    assert Analyze().state()["report"]["names_lost"] is True
    keep_last_report(KEPT)
    assert Analyze().state()["report"]["names_lost"] is False


# --- the chat ---

@pytest.mark.parametrize("name,given,says", [
    ("forget", {}, "no such tool"), ("check_traces", {"files": ["/etc/passwd"]}, "no such tool"), ("__init__", {}, "no such tool"),
    ("list_findings", {"report": "/etc/passwd"}, "takes only"), ("list_findings", {"limit": "5"}, "integer"),
    ("list_findings", {"limit": True}, "integer"), ("get_finding", {}, "give finding"), ("plan_fixes", {"findings": [1]}, "array"),
    ("explain_costs", None, "JSON object")])
def test_the_llm_can_only_read_this_report(name, given, says):
    with pytest.raises(ToolProblem, match=says):
        _checked(name, given)


def test_the_llm_is_told_what_was_wrong_with_its_call(stand_in):
    assert _checked("list_findings", {"limit": 2.0, "agent": None}) == {"limit": 2}
    chat = _connected(stand_in)
    stand_in.plan = [("get_finding", {"finding": "9-999"}), ("forget", {})]
    read = chat.ask("What first?")["message"]["read"]
    assert "no such finding" in read[0]["answer"] and read[1]["tool"] == "unknown"
    assert last_report_path().is_file()


def test_every_tool_offered_takes_what_its_schema_says():
    for name, _, schema in _SPECS:
        params = set(getattr(Tools, name).__annotations__) - {"return", "report"}
        assert set(schema["properties"]) == params


def test_a_question_that_fails_leaves_the_chat_as_it_was(stand_in):
    chat = _connected(stand_in)
    chat.ask("What first?")
    before = json.dumps(chat._connection.messages)
    stand_in.refuses = lambda path, body: (500, {"error": {"message": "down"}}) if "tool_call_id" in json.dumps(body["messages"][-1]) else None
    with pytest.raises(llm.LlmError, match="500: down"):
        chat.ask("And then?")
    assert json.dumps(chat._connection.messages) == before and len(chat.state()["messages"]) == 1
    stand_in.refuses = None
    stand_in.before = 1
    assert chat.ask("And then?")["message"]["answer"]


def test_an_llm_that_never_answers_is_stopped(stand_in):
    chat = _connected(stand_in)
    stand_in.plan = [("report_quality", {})] * 100
    with pytest.raises(llm.LlmError, match="narrower"):
        chat.ask("What first?")
    assert len(stand_in.seen) == llm.Format.rounds and chat.state()["messages"] == []


def test_another_report_starts_another_chat(stand_in):
    chat = _connected(stand_in)
    chat.ask("What first?")
    keep_last_report(SEALED)
    with pytest.raises(ValueError, match="another report"):
        chat.ask("And then?")
    state = chat.state()
    assert state["messages"] == [] and state["connected"]
    stand_in.seen.clear()
    stand_in.before = 0
    chat.ask("What first?")
    assert len(stand_in.seen[0]["body"]["messages"]) == 2  # the system text and the question: nothing of the other report


def test_one_question_at_a_time(stand_in):
    chat = _connected(stand_in)
    stand_in.wait = 0.5
    first = threading.Thread(target=chat.ask, args=("What first?",))
    first.start()
    while not chat.state()["busy"]:
        time.sleep(0.01)
    for again in (lambda: chat.ask("And then?"), chat.clear, chat.disconnect):
        with pytest.raises(ValueError, match="still working"):
            again()
    assert chat.seal("hi") == {"sealed": "hi"}
    first.join()
    assert len(chat.state()["messages"]) == 1 and chat.clear()["messages"] == []


# --- the page ---

def test_the_app_serves_the_chat(local, stand_in):  # noqa: F811
    assert request(local, "GET", "/api/llm", cookie=False)[0] == 403
    assert request(local, "POST", "/api/llm/ask", {"text": "x"}, origin=False)[0] == 403
    code, headers, body = request(local, "GET", "/analyze")
    assert code == 200 and "connect-src 'self'" in headers["Content-Security-Policy"] and body.decode() == analyze_page()
    assert json.loads(request(local, "GET", "/api/llm")[2])["report"] is None
    keep_last_report(KEPT)
    assert request(local, "POST", "/api/llm/ask", {"text": "x"})[0] == 400
    code, _, body = request(local, "POST", "/api/llm/connect", {"llm": "other", "fields": _fields(stand_in, key=KEY)})
    assert code == 200 and KEY.encode() not in body
    code, _, body = request(local, "POST", "/api/llm/ask", {"text": "What first?"})
    assert code == 200 and json.loads(body)["message"]["answer"] == "Fix the first one."
    assert json.loads(request(local, "POST", "/api/llm/seal", {"text": "hi"})[2]) == {"sealed": "hi"}
    for bad in ({"text": "x" * 4001}, {"text": 5}, {"text": "  "}, {}):
        assert request(local, "POST", "/api/llm/ask", bad)[0] == 400
    assert request(local, "POST", "/api/llm/disconnect", {})[0] == 200
    assert request(local, "POST", "/api/llm/_take", {})[0] == 404
    stand_in.refuses = lambda path, body: (500, {})
    code, _, body = request(local, "POST", "/api/llm/connect", {"llm": "other", "fields": _fields(stand_in)})
    assert code == 400 and "500" in json.loads(body)["error"]


def test_the_page_draws_an_llms_words_as_text_and_stores_nothing():
    page = (STATIC / "analyze.html").read_text(encoding="utf-8")
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "localStorage", "sessionStorage"):
        assert banned not in page
    docs = '<a href="https://github.com/openly7/profiler-client/blob/main/docs/mcp.md" target="_blank" rel="noopener">'
    assert page.count(docs) == 1  # the one address in it: a link, opened only when it is pressed
    assert not re.findall(r"""<link|<script[^>]+src=|https?://(?!www\.w3\.org)""", page.replace(docs, ""))


def test_no_name_reaches_the_log(stand_in, capfd):
    _connected(stand_in).ask("What first?")
    assert capfd.readouterr() == ("", "")
    assert not [p for p in last_report_path().parent.rglob("*") if p.is_file() and p != last_report_path()], os.listdir(last_report_path().parent)


# --- the model and how much it reasons ---

def _listing(monkeypatch, answer) -> list:
    asked = []
    monkeypatch.setattr(llm, "_post", lambda url, headers, body, key: asked.append((url, headers, body)) or answer)
    return asked


@pytest.mark.parametrize("provider, ids, shown, address", [
    ("openai", ["gpt-6-luna", "text-embedding-3-large", "gpt-realtime-2", "gpt-image-2", "o3", "whisper-1", "gpt-5.5"],
     ["gpt-5.5", "gpt-6-luna", "o3"], "https://api.openai.com/v1/models"),
    ("gemini", ["models/gemini-3.8-flash", "models/gemini-embedding-001", "models/gemini-3.1-flash-image"], ["gemini-3.8-flash"],
     "https://generativelanguage.googleapis.com/v1beta/openai/models"),
    ("anthropic", ["claude-b", "claude-a"], ["claude-b", "claude-a"], "https://api.anthropic.com/v1/models?limit=1000"),
])
def test_the_models_of_a_key_are_listed_and_nothing_else_is_sent(provider, ids, shown, address, monkeypatch):
    asked = _listing(monkeypatch, {"data": [{"id": i} for i in ids] + [{"id": 5}, {"id": "x\ny"}, "z"]})
    assert [m["id"] for m in llm.models(provider, {"key": KEY})][:len(shown)] == shown
    [(url, headers, body)] = asked
    assert url == address and body is None and KEY in json.dumps(headers)


def test_a_list_that_cannot_be_had_is_said(monkeypatch):
    _listing(monkeypatch, {"data": []})
    for provider, given, says in (("openai", {"key": KEY}, "type the model's name"), ("bedrock", {"key": KEY, "region": "us-east-1"}, "no list"),
                                  ("openai", {}, "fill in: API key"), ("other", {"address": "http://llm.corp.example/v1"}, "https")):
        with pytest.raises(llm.LlmError, match=says):
            llm.models(provider, given)


def test_the_app_lists_models_without_connecting(local, stand_in, monkeypatch):  # noqa: F811
    monkeypatch.setattr(StandIn, "do_GET", lambda self: (self.server.seen.append(self.path), self.send_response(200), self.end_headers(),
                                                         self.wfile.write(b'{"data": [{"id": "m1"}]}')), raising=False)
    body = {"llm": "local", "fields": {"address": f"{stand_in.url}/v1"}}
    assert request(local, "POST", "/api/llm/models", body, cookie=False)[0] == 403 and stand_in.seen == []
    code, _, answer = request(local, "POST", "/api/llm/models", body)
    assert code == 200 and json.loads(answer) == {"models": [{"id": "m1", "name": "m1"}]} and stand_in.seen == ["/v1/models"]
    assert json.loads(request(local, "GET", "/api/llm")[2])["connected"] is None


@pytest.mark.parametrize("kind, where", [
    (llm.Messages, lambda b: b["output_config"]["effort"]), (llm.Responses, lambda b: b["reasoning"]["effort"]),
    (llm.ChatCompletions, lambda b: b["reasoning_effort"])])
def test_the_effort_goes_with_every_request_only_when_chosen(kind, where, stand_in, monkeypatch):
    monkeypatch.setattr(llm, "_formats", lambda *a: [kind(stand_in.url + ("" if kind is llm.Messages else "/v1"), "m1", KEY, {})])
    name, _ = llm.connect("openai", {"key": KEY, "model": "gpt-6-luna", "effort": "high"})
    assert name == "OpenAI, gpt-6-luna, high effort" and [where(r["body"]) for r in stand_in.seen] == ["high", "high"]
    stand_in.seen.clear()
    llm.connect("openai", {"key": KEY, "model": "gpt-6-luna", "effort": ""})
    assert "effort" not in _sent(stand_in)
    with pytest.raises(llm.LlmError, match="choose from the list"):
        llm.connect("openai", {"key": KEY, "model": "gpt-6-luna", "effort": "huge"})


def test_a_refused_effort_is_said_and_not_dropped(stand_in, monkeypatch):
    monkeypatch.setattr(llm, "_formats", lambda *a: [f(f"{stand_in.url}/v1", "m1", KEY, {}) for f in llm.OPENAI_FIRST])
    stand_in.refuses = lambda path, body: (400, {"error": {"message": "no effort here"}}) if "reasoning" in body else None
    with pytest.raises(llm.LlmError, match="no effort here"):
        llm.connect("openai", {"key": KEY, "model": "gpt-4.1", "effort": "high"})
    assert len(stand_in.seen) == 1
