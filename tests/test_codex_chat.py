"""The Analyze page's chat with the user's own Codex.

A stand-in program speaks the part of ``codex app-server`` that is used, as Codex 0.180 does it (tried with the real
one and a stand-in model). What matters most: Codex gets the report's tools and nothing else, or gets nothing."""
import json
import os
import sys
import time

import pytest
from test_analyze import CODE, KEPT, _names
from test_app import local, openly7, request  # noqa: F401 -- fixtures
from test_connect import home  # noqa: F401 -- a fixture

from profiler_client import codex_chat, llm
from profiler_client.analyze import Analyze
from profiler_client.page import analyze_page
from profiler_client.report import keep_last_report

STAND_IN = '''import itertools, json, sys, threading, time
from pathlib import Path
here = Path(__file__).parent
does = json.loads((here / "does.json").read_text(encoding="utf-8"))
log = open(here / "got.jsonl", "a", encoding="utf-8")
log.write(json.dumps({"started": sys.argv[1:]}) + "\\n")
def beat():
    for n in itertools.count():
        (here / "beat").write_text(str(n))
        time.sleep(0.1)
threading.Thread(target=beat, daemon=True).start()
sys.stdin.reconfigure(encoding="utf-8")
threads = turns = 0
def send(**message):
    print(json.dumps(message), flush=True)
def get():
    line = sys.stdin.readline()
    if not line:
        log.write(json.dumps({"closed": True}) + "\\n")
        log.flush()
        sys.exit()
    log.write(line)
    log.flush()
    return json.loads(line)
def item(kind, **more):
    send(method="item/completed", params={"threadId": thread, "turnId": f"turn{turns}", "item": {"type": kind, **more}})
def ended(**turn):
    send(method="turn/completed", params={"threadId": thread, "turn": {"id": f"turn{turns}", **turn}})
while True:
    m = get()
    method, params = m.get("method"), m.get("params") or {}
    if method == "account/read":
        send(id=m["id"], result={"account": does.get("account", {"type": "chatgpt"}), "requiresOpenaiAuth": True})
    elif method == "thread/start":
        threads += 1
        thread = f"thread{threads}"
        send(id=m["id"], result={"thread": {"id": thread, "environments": []}, "model": "gpt-x",
                                 **({} if does.get("old") else {"isolatedDynamicTools": True})})
        tools = [t["name"] for t in params["dynamicTools"]]
    elif method == "turn/start":
        turns += 1
        send(id=m["id"], result={"turn": {"id": f"turn{turns}"}})
        testing = tools == ["connection_test"]
        if not testing and does.get("dies"):
            sys.exit(1)
        if not testing and does.get("error"):
            ended(status="failed", error=does["error"])
            continue
        if not testing and does.get("item"):
            item(does["item"])
        if not testing and does.get("asks"):
            send(id=900, method=does["asks"], params={"threadId": thread})
            get()
        item("agentMessage", phase="commentary", text="Let me look.")
        said = does.get("says", "Fix the first one.")
        for n, (name, given) in enumerate([["connection_test", {}]] if testing else does.get("plan", [["list_findings", {}]])):
            send(id=f"call{n}", method="item/tool/call", params={"threadId": thread, "turnId": f"turn{turns}", "tool": name, "arguments": given})
            answer = get()
            while answer.get("method") == "turn/interrupt":
                send(id=answer["id"], result={})
                answer = get()
            if testing:
                said = answer["result"]["contentItems"][0]["text"]
        send(method="thread/tokenUsage/updated", params={"threadId": thread, "tokenUsage": {"last": {"totalTokens": 7}}})
        item("agentMessage", phase="final_answer", text=said)
        ended(status="completed")
    elif "id" in m and method:
        send(id=m["id"], result={})
'''


@pytest.fixture
def codex(home):  # noqa: F811
    """Where the stand-in is, and what it should do. ``got()`` is what it was sent."""
    folder = home / ".local" / "bin"
    folder.mkdir(parents=True)
    script = folder / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8")
    if os.name == "nt":
        (folder / "codex.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        (folder / "codex").write_text(f'#!/bin/sh\n"{sys.executable}" "{script}" "$@"\nexit $?\n', encoding="utf-8")
        (folder / "codex").chmod(0o755)

    class Codex:
        def does(self, **what):
            (folder / "does.json").write_text(json.dumps(what), encoding="utf-8")

        def got(self, method: str | None = None) -> list[dict]:
            rows = [json.loads(x) for x in (folder / "got.jsonl").read_text(encoding="utf-8").splitlines()]
            return [r for r in rows if r.get("method") == method] if method else rows

        def runs(self) -> bool:
            """Whether the program itself still runs: it writes a file over and over."""
            before = (folder / "beat").read_text()
            time.sleep(1)
            return (folder / "beat").read_text() != before

    stand_in = Codex()
    stand_in.does()
    return stand_in


@pytest.fixture
def chat(codex):
    keep_last_report(KEPT)
    made = Analyze()
    yield made
    made.disconnect()


def test_codex_gets_the_reports_tools_and_nothing_else(codex, chat):
    codex.does(plan=[["list_findings", {"limit": 3}], ["explain_costs", {}]])
    state = chat.connect("codex", {})
    assert (state["connected"], state["with"], state["codex_found"]) == ("Codex, gpt-x", "codex", True)
    test = json.dumps(codex.got())
    assert "connection_test" in test and "list_findings" not in test and not CODE.search(test)  # nothing from the report
    out = chat.ask("What first?")
    assert out["message"]["answer"] == "Fix the first one." and out["tokens"] == 7
    assert [r["tool"] for r in out["message"]["read"]] == ["list_findings", "explain_costs"]
    chat.ask("And then?")
    assert codex.got()[0] == {"started": ["app-server"]}
    asked = codex.got("thread/start")
    assert len(asked) == 2 and len(codex.got("turn/start")) == 3  # one thread for the test, one for the whole chat
    for thread in (t["params"] for t in asked):
        assert thread["isolatedDynamicTools"] is True and thread["environments"] == [] and thread["ephemeral"] is True
        assert (thread["sandbox"], thread["approvalPolicy"]) == ("read-only", "never")
    assert [t["name"] for t in asked[1]["params"]["dynamicTools"]] == [
        "list_findings", "get_finding", "explain_costs", "show_flow", "plan_fixes", "report_quality"]


def test_no_name_of_the_report_reaches_codex(codex, chat):
    names = _names(KEPT)
    codex.does(plan=[["list_findings", {}], ["get_finding", {"finding": "1-1"}], ["explain_costs", {}], ["show_flow", {}],
                     ["plan_fixes", {"findings": ["1-1"]}], ["report_quality", {}]])
    chat.connect("codex", {})
    chat.ask(f"What about {', '.join(sorted(names))}?")
    answers = json.dumps([r["result"] for r in codex.got() if "result" in r], ensure_ascii=False)
    questions = json.dumps(codex.got("turn/start"), ensure_ascii=False)
    assert len(CODE.findall(answers)) > 10 and len(CODE.findall(questions)) >= len(names) / 2
    for name in names - {"llm_call ← user_prompt"}:  # that one is of the public vocabulary
        if len(name) == 1:
            continue
        assert name not in questions and name not in answers


def test_a_codex_that_cannot_be_limited_gets_nothing(codex, chat):
    codex.does(old=True)
    with pytest.raises(llm.LlmError, match="can't be limited.*nothing was sent"):
        chat.connect("codex", {})
    assert not codex.got("turn/start") and codex.got()[-1] == {"closed": True} and chat.state()["connected"] is None


@pytest.mark.parametrize("kind", ["commandExecution", "fileChange", "mcpToolCall", "webSearch"])
def test_codex_is_stopped_when_it_uses_anything_else(codex, chat, kind):
    chat.connect("codex", {})
    chat.disconnect()
    codex.does(item=kind)
    chat.connect("codex", {})
    with pytest.raises(llm.LlmError, match="something other than the report"):
        chat.ask("What first?")
    asked = len(codex.got("turn/start"))
    with pytest.raises(llm.LlmError, match="Codex stopped"):
        chat.ask("What first?")
    assert chat.state()["messages"] == [] and len(codex.got("turn/start")) == asked
    assert not codex.runs()  # not only the script that started it


def test_what_codex_asks_of_the_user_is_refused(codex, chat):
    codex.does(asks="item/commandExecution/requestApproval")
    chat.connect("codex", {})
    assert chat.ask("What first?")["message"]["answer"] == "Fix the first one."
    assert [r["error"]["message"] for r in codex.got() if r.get("id") == 900] == ["not available here"]


@pytest.mark.parametrize("does, says", [
    ({"error": {"message": "x", "codexErrorInfo": "usageLimitExceeded"}}, "usage limit"),
    ({"error": {"message": "x", "codexErrorInfo": "unauthorized"}}, "codex login"),
    ({"error": {"message": "the model\nis away"}}, "Codex gave no answer: the model is away"),
    ({"dies": True}, "Codex stopped"),
])
def test_why_codex_gave_no_answer_is_said(codex, chat, does, says):
    codex.does(**does)
    chat.connect("codex", {})
    with pytest.raises(llm.LlmError, match=says):
        chat.ask("What first?")
    assert chat.state()["messages"] == [] and chat.state()["busy"] is False


def test_a_codex_without_a_sign_in_is_said(codex, chat):
    codex.does(account=None)
    with pytest.raises(llm.LlmError, match="codex login"):
        chat.connect("codex", {})
    assert not codex.got("thread/start")


def test_a_codex_that_never_answers_is_given_up_and_can_be_asked_again(codex, chat, monkeypatch):
    chat.connect("codex", {})
    monkeypatch.setattr(codex_chat.CodexChat, "rounds", 0)
    with pytest.raises(llm.LlmError, match="something narrower"):
        chat.ask("What first?")
    monkeypatch.setattr(codex_chat.CodexChat, "rounds", 9)
    codex_said = chat.ask("And now?")["message"]
    assert codex_said["answer"] == "Fix the first one." and len(codex_said["read"]) == 1  # not the first question's
    assert len(codex.got("turn/interrupt")) == 1 and len(chat.state()["messages"]) == 1


def test_codex_stops_when_the_chat_ends_or_another_llm_takes_over(codex, chat):
    chat.connect("codex", {})
    first = chat._connection._process
    chat.connect("codex", {})
    assert first.poll() is not None and chat._connection._process.poll() is None
    second = chat._connection._process
    assert chat.disconnect()["connected"] is None and second.poll() is not None


def test_a_new_chat_is_a_new_thread(codex, chat):
    chat.connect("codex", {})
    chat.ask("What first?")
    chat.clear()
    chat.ask("What first?")
    assert len(codex.got("thread/start")) == 3 and len(chat.state()["messages"]) == 1


def test_the_page_offers_codex_only_where_it_is(home, local):  # noqa: F811
    keep_last_report(KEPT)
    assert json.loads(request(local, "GET", "/api/llm")[2])["codex_found"] is False
    code, _, answer = request(local, "POST", "/api/llm/connect", {"llm": "codex", "fields": {}})
    assert code == 400 and "not found" in json.loads(answer)["error"]
    page = analyze_page()
    assert 'id="codexCard"' in page and 'id="codexMissing" hidden' in page
    # what the page promises about Codex is what the tests above hold it to
    assert "no files, no terminal, no web" in page
