"""Langfuse and LangSmith exports: one synthetic LangGraph supervisor trace
(a supervisor and two workers, each worker built with a prebuilt agent
that has its own inner ``agent`` node) written in each tool's export
shape. Prompts, replies, tool inputs and outputs carry the canaries."""
import json

import pytest
from conftest import CANARIES, canary_forms

from profiler_client import cli
from profiler_client.contract import TraceEvent
from profiler_client.dataset import EVENTS, MANIFEST, detect, prepare, read_records, validate
from profiler_client.graph import build_graph
from profiler_client.lint import check_event
from profiler_client.names import Names
from profiler_client.pseudonym import Pseudonymizer, new_key

PROMPT = [{"role": "system", "content": "You work for acme-secret-project"},
          {"role": "user", "content": "customer list for Acme Corp"}]
REPLY = {"role": "assistant", "content": "Run deploy_acme_prod.py with ACME_TOKEN_9f8e7d"}

# (id, parent, kind, name, start s, end s, extra); kind: root / node / llm / tool / retriever
TREE = [
    ("r", None, "root", "acme-secret-project", 0, 30, {}),
    ("n1", "r", "node", "supervisor", 1, 3, {}),
    ("l1", "n1", "llm", "ChatAcme", 1, 2, {"model": "acme-finetune-v3", "in": 500, "out": 40, "cost": 0.002}),
    ("n2", "r", "node", "researcher", 4, 12, {}),
    ("n2a", "n2", "node", "agent", 4, 6, {}),
    ("l2", "n2a", "llm", "ChatOpenAI", 4, 5, {"model": "gpt-5.5", "in": 300, "out": 20}),  # no cost
    ("n2t", "n2", "node", "tools", 6, 8, {}),
    ("t1", "n2t", "tool", "deploy_acme_prod.py", 6, 7, {"args": {"customer": "Acme Corp"},
                                                         "result": "customer list for Acme Corp"}),
    ("n2b", "n2", "node", "agent", 9, 11, {}),
    ("l3", "n2b", "llm", "ChatOpenAI", 9, 10, {"model": "gpt-5.5", "in": 350, "out": 30, "cost": 0.001,
                                               "finish": "stop"}),
    ("n3", "r", "node", "supervisor", 13, 15, {}),
    ("l4", "n3", "llm", "ChatAcme", 13, 14, {"model": "acme-finetune-v3", "in": 600, "out": 10, "cost": 0.002}),
    ("n4", "r", "node", "coder", 16, 28, {}),
    ("n4a", "n4", "node", "agent", 16, 18, {}),
    ("l5", "n4a", "llm", "ChatOpenAI", 16, 17, {"model": "gpt-5.5", "in": 400, "out": 25, "cost": 0.001}),
    ("n4t", "n4", "node", "tools", 18, 20, {}),
    ("t2", "n4t", "retriever", "corp_cli", 18, 19, {"args": {"query": "make deploy-acme"}, "error": True}),
    ("n4b", "n4", "node", "agent", 21, 23, {}),
    ("l6", "n4b", "llm", "ChatOpenAI", 21, 22, {"model": "gpt-5.5", "in": 450, "out": 35, "cost": 0.001,
                                               "finish": "stop"}),
]
TRACE = "trace-acme-secret-project-1"
NODES = {"supervisor", "researcher", "agent", "tools", "coder"}


def _iso(seconds):
    return f"2026-11-21T10:00:{seconds:02d}.250000Z"


def _langfuse_observations():
    types = {"root": "CHAIN", "node": "CHAIN", "llm": "GENERATION", "tool": "TOOL", "retriever": "RETRIEVER"}
    rows = []
    for id_, parent, kind, name, start, end, x in TREE:
        o = {"id": f"obs-{id_}", "traceId": TRACE, "parentObservationId": f"obs-{parent}" if parent else None,
             "type": types[kind], "name": name, "startTime": _iso(start), "endTime": _iso(end),
             "traceName": "acme-secret-project", "sessionId": "acme-session-1", "level": "DEFAULT",
             "metadata": {"langgraph_node": name} if kind == "node" else {}}
        if kind == "llm":
            o.update(model=x["model"], input=PROMPT, output=REPLY,
                     usageDetails={"input": x["in"], "output": x["out"], "total": x["in"] + x["out"]})
            if "cost" in x:
                o["costDetails"] = {"total": x["cost"]}
                o["totalCost"] = x["cost"]
        if kind in ("tool", "retriever"):
            o.update(input=x["args"], output=x.get("result"))
            if x.get("error"):
                o.update(level="ERROR", statusMessage="ACME_TOKEN_9f8e7d rejected", output=None)
        rows.append(o)
    return rows


def _langsmith_runs():
    types = {"root": "chain", "node": "chain", "llm": "llm", "tool": "tool", "retriever": "retriever"}
    rows = []
    for id_, parent, kind, name, start, end, x in TREE:
        run = {"id": f"run-{id_}", "trace_id": "run-r", "parent_run_id": f"run-{parent}" if parent else None,
               "run_type": types[kind], "name": name, "start_time": _iso(start)[:-1], "end_time": _iso(end)[:-1],
               "extra": {"metadata": {"thread_id": "acme-session-1",
                                      **({"langgraph_node": name} if kind == "node" else {})}},
               "inputs": {}, "outputs": {}, "error": None, "status": "success"}
        if kind == "llm":
            run["extra"]["metadata"]["ls_model_name"] = x["model"]
            generation = {"message": {"kwargs": {"content": REPLY["content"],
                                                 "response_metadata": {"finish_reason": x.get("finish", "tool_calls")}}}}
            # the SDK writes costs as decimals, which JSON carries as strings
            run.update(inputs={"messages": [PROMPT]}, outputs={"generations": [[generation]]},
                       prompt_tokens=x["in"], completion_tokens=x["out"],
                       total_cost=str(x["cost"]) if "cost" in x else None)
        if kind in ("tool", "retriever"):
            run.update(inputs=x["args"], outputs={"output": x["result"]} if "result" in x else None)
            if x.get("error"):
                run.update(error="ACME_TOKEN_9f8e7d rejected", status="error")
        rows.append(run)
    return rows


def _write(path, rows, document=False):
    if document:
        path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    else:
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


SHAPES = {
    "langfuse-observations": ("langfuse", lambda tmp: _write(tmp / "observations.jsonl", _langfuse_observations())),
    "langfuse-api-page": ("langfuse", lambda tmp: _write(
        tmp / "page.json", {"data": _langfuse_observations(), "meta": {"cursor": None}}, document=True)),
    "langfuse-trace": ("langfuse", lambda tmp: _write(tmp / "trace.json", {
        "id": TRACE, "timestamp": _iso(0), "name": "acme-secret-project", "sessionId": "acme-session-1",
        "observations": [{k: v for k, v in o.items() if k not in ("traceName", "sessionId")}
                         for o in _langfuse_observations()]}, document=True)),
    "langfuse-offsets": ("langfuse", lambda tmp: _write(tmp / "local.jsonl", [
        {**o, "startTime": o["startTime"].replace("T10:", "T12:").replace("Z", "+02:00"),
         "endTime": o["endTime"].replace("T10:", "T12:").replace("Z", "+02:00")} for o in _langfuse_observations()])),
    "langsmith-runs": ("langsmith", lambda tmp: _write(tmp / "runs.json", _langsmith_runs(), document=True)),
    # json.dump with no indent, as a script dumping list_runs writes it: one array on one line
    "langsmith-one-line": ("langsmith", lambda tmp: _write(tmp / "dump.json", [_langsmith_runs()])),
    "langsmith-jsonl": ("langsmith", lambda tmp: _write(tmp / "runs.jsonl", _langsmith_runs())),
}


def _prepare(tmp_path, shape, keep=False, llm_inputs=False):
    _, write = SHAPES[shape]
    out = tmp_path / "ready"
    manifest = prepare([write(tmp_path)], out, Names(Pseudonymizer(new_key()), keep=keep, llm_inputs=llm_inputs))
    events = [json.loads(line) for line in (out / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    return out, manifest, events


@pytest.mark.parametrize("shape", SHAPES)
def test_each_export_shape_is_detected(tmp_path, shape):
    source, write = SHAPES[shape]
    assert detect(read_records(write(tmp_path))) == source


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("llm_inputs", [False, True])
def test_no_canary_reaches_the_dataset_in_any_form(tmp_path, shape, llm_inputs):
    out, manifest, events = _prepare(tmp_path, shape, llm_inputs=llm_inputs)
    assert manifest["source_format"] == SHAPES[shape][0]
    assert manifest["parent_relation"] == "invokes" and manifest["kept_names"] == []
    written = (out / EVENTS).read_text(encoding="utf-8") + (out / MANIFEST).read_text(encoding="utf-8")
    for canary in CANARIES:
        for form in canary_forms(canary):
            assert form not in written, f"a form of canary {canary!r} leaked from {shape}"
    for event in events:
        assert check_event(event) == []
    validate(out)


@pytest.mark.parametrize("shape", SHAPES)
def test_calls_tokens_cost_and_errors(tmp_path, shape):
    _, manifest, events = _prepare(tmp_path, shape, keep=True)
    assert [e["event_type"][0] for e in events] == list("ddtdddtd")  # in the order they ran
    llms = [e for e in events if e["event_type"] == "decision"]
    tools = [e for e in events if e["event_type"] == "tool_call"]
    assert len(llms) == 6 and len(tools) == 2
    first = llms[0]
    assert first["tokens"] == {"input": 500, "output": 40} and first["cost"] == 0.002
    assert first["latency_ms"] == 1000.0
    assert first["model"].startswith("h:")  # a custom model name is a pseudonym
    assert "cost" not in llms[1] and llms[1]["model"] == "gpt-5.5"
    if SHAPES[shape][0] == "langsmith":  # Langfuse records no finish reason
        assert llms[2]["result"] == "stop" and llms[0]["result"] == "tool_calls"
    deploy, lookup = tools
    assert deploy["input_complete"] is True and deploy["result"].startswith("success:")
    assert lookup["result"].startswith("error:")
    assert " (error)" in llms[5]["trigger"]
    assert all("input" not in e["input_state"] for e in llms)  # no fingerprint unless asked
    assert len({e["run_id"] for e in events}) == 1 and len({e["trace_id"] for e in events}) == 1
    assert {e["workflow"] for e in events} == {"acme-secret-project"}
    assert manifest["sessions"] == 1 and manifest["sessions_without_cost"] == 0


@pytest.mark.parametrize("shape", SHAPES)
def test_the_supervisor_hands_over_to_each_worker_and_the_workers_keep_their_names(tmp_path, shape):
    _, manifest, events = _prepare(tmp_path, shape, keep=True)
    # each worker's inner "agent" node is not an agent of its own
    assert {e["agent"] for e in events} == {"supervisor", "researcher", "coder"}
    by_id = {e["event_id"]: e for e in events}
    handed = [(by_id[e["parent"]]["agent"], e["agent"]) for e in events
              if e.get("parent") in by_id and by_id[e["parent"]]["agent"] != e["agent"]]
    assert handed == [("supervisor", "researcher"), ("researcher", "supervisor"), ("supervisor", "coder")]
    crossing = [e for e in events if e.get("parent") in by_id and by_id[e["parent"]]["agent"] != e["agent"]]
    assert all(e["parent_by"] == "order" for e in crossing)  # inferred from the order, not recorded

    graph = build_graph([TraceEvent.model_validate(e) for e in events], "acme-secret-project",
                        manifest["parent_relation"])["graph"]
    flow = graph["agent_graph"]
    assert {a["id"] for a in flow["agents"]} == {"supervisor", "researcher", "coder"}
    owner = {d["id"]: d["agent"] for d in flow["decisions"]}
    handoffs = {(owner[x["decision"]], x["to_agent"]) for x in flow["links"] if x["kind"] == "handoff"}
    assert handoffs == {("supervisor", "researcher"), ("researcher", "supervisor"), ("supervisor", "coder")}
    assert flow["router"] == "supervisor"


@pytest.mark.parametrize("shape", ["langfuse-observations", "langsmith-runs"])
def test_llm_fingerprint_is_one_pseudonym_of_what_the_model_read(tmp_path, shape):
    _, manifest, events = _prepare(tmp_path, shape, llm_inputs=True)
    llms = [e for e in events if e["event_type"] == "decision"]
    assert manifest["llm_inputs"] is True
    assert all(e["input_state"]["input"].startswith("h:") and e["input_complete"] is True for e in llms)
    same_model = [e["input_state"]["input"] for e in llms if e["model"] == "gpt-5.5"]
    assert len(set(same_model)) == 1  # the same prompt to the same model: the same fingerprint


def test_a_run_listed_flat_and_in_child_runs_is_read_once(tmp_path):
    runs = _langsmith_runs()
    root = {**runs[0], "child_runs": [r for r in runs if r["parent_run_id"] == "run-r"]}
    path = _write(tmp_path / "runs.json", [root, *runs[1:]], document=True)
    out = tmp_path / "ready"
    manifest = prepare([path], out, Names(Pseudonymizer(new_key())))
    assert manifest["events"] == 8


def test_other_json_is_not_taken_for_either_export(tmp_path):
    assert detect([{"id": "x", "type": "GENERATION"}]) != "langfuse"  # no trace id or start time
    assert detect([{"id": "x", "run_type": "llm"}]) != "langsmith"
    mixed = _langsmith_runs()[:2] + [{"hello": "world"}]
    assert detect(mixed) != "langsmith"


@pytest.mark.parametrize("shape", SHAPES)
def test_every_event_leads_back_to_its_own_record(tmp_path, monkeypatch, capsys, shape):
    from profiler_client.dataset import read_sealed
    from profiler_client.pseudonym import load_or_create_key

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    path, key, out = SHAPES[shape][1](tmp_path), tmp_path / "key", tmp_path / "ready"
    assert cli.main(["prepare", str(path), "-o", str(out), "--key-file", str(key)]) == 0
    seal, events = read_sealed((out / EVENTS).read_bytes())
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"payload_sha256": seal["payload_sha256"]}), encoding="utf-8")
    names = Names(Pseudonymizer(load_or_create_key(key)))
    for event in events:
        capsys.readouterr()
        assert cli.main(["show-event", str(report), event["event_id"]]) == 0
        shown = json.loads(capsys.readouterr().out)
        assert event["event_id"] == names.token("id", shown["id"])


@pytest.mark.parametrize("shape", ["langfuse-observations", "langsmith-runs"])
def test_check_names_the_format(tmp_path, monkeypatch, capsys, shape):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    path = SHAPES[shape][1](tmp_path)
    assert cli.main(["check", str(path)]) == 0
    out = capsys.readouterr().out
    assert SHAPES[shape][0] in out
    for canary in CANARIES:
        assert canary not in out


def test_a_recorded_zero_is_kept_over_the_older_langfuse_fields(tmp_path):
    rows = _langfuse_observations()
    first = next(o for o in rows if o["type"] == "GENERATION")
    first.update(usageDetails={"input": 500, "output": 0}, completionTokens=99,
                 totalCost=0, costDetails={"total": 0.5})
    out = tmp_path / "ready"
    prepare([_write(tmp_path / "zero.jsonl", rows)], out, Names(Pseudonymizer(new_key())))
    events = [json.loads(line) for line in (out / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    llm = next(e for e in events if e["event_type"] == "decision")
    assert llm["tokens"]["output"] == 0
    assert llm.get("cost", 0) == 0


def test_one_line_files_are_read_as_their_records(tmp_path):
    one = {"type": "anything", "n": 1}
    assert read_records(_write(tmp_path / "one.jsonl", [one])) == [one]  # one JSON Lines row stays one row
    assert read_records(_write(tmp_path / "array.json", [[one, one]])) == [one, one]  # a one-line array: its rows
    (tmp_path / "doc.json").write_text(json.dumps({"data": [one]}), encoding="utf-8")
    assert read_records(tmp_path / "doc.json") == [{"data": [one]}]  # a one-line object stays one row
