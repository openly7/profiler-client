"""Codex, OpenTelemetry, OpenAI chat and generic event logs: the same
privacy guarantees as Claude Code transcripts, and ``--keep-names``."""
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from conftest import CANARIES, canary_forms

from profiler_client import cli
from profiler_client.dataset import EVENTS, MANIFEST, PrepareError, prepare, read_sealed, validate
from profiler_client.lint import check_event
from profiler_client.names import Names
from profiler_client.otel import convert_otel_export
from profiler_client.pseudonym import Pseudonymizer, new_key

CWD = "/home/alice/acme-secret-project"


def _codex_rows():
    def item(payload, ts="2026-10-01T10:00:00.000Z"):
        return {"timestamp": ts, "type": "response_item", "payload": payload}

    def call(call_id, name, args, ts, namespace=None):
        payload = {"type": "function_call", "call_id": call_id, "name": name, "arguments": json.dumps(args)}
        if namespace:
            payload["namespace"] = namespace
        return item(payload, ts)

    def output(call_id, text, ts):
        return item({"type": "function_call_output", "call_id": call_id, "output": text}, ts)

    def shell_out(chunk, code, body):
        return f"Chunk ID: {chunk}\nWall time: 0.{chunk} seconds\nProcess exited with code {code}\n" \
               f"Original token count: 9\nOutput:\n{body}"

    tokens = {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 1000, "output_tokens": 50}}}
    return [
        {"timestamp": "2026-10-01T10:00:00.000Z", "type": "session_meta",
         "payload": {"id": "sess-acme-secret-project-1", "cwd": CWD, "cli_version": "0.50.0",
                     "originator": "codex_cli_rs"}},
        {"type": "turn_context", "payload": {"turn_id": "turn-1", "model": "gpt-5.5", "cwd": CWD}},
        item({"type": "message", "role": "user",
              "content": [{"type": "input_text", "text": "customer list for Acme Corp, ACME_TOKEN_9f8e7d"}]}),
        item({"type": "reasoning", "summary": [], "encrypted_content": "acme-secret-project"}),
        call("c1", "exec_command", {"cmd": "git status", "workdir": CWD, "justification": "acme"},
             "2026-10-01T10:00:01.000Z"),
        call("c2", "exec_command", {"cmd": "python deploy_acme_prod.py", "workdir": CWD}, "2026-10-01T10:00:01.000Z"),
        call("c3", "_lookup", {"customer": "Acme Corp"}, "2026-10-01T10:00:01.000Z",
             namespace="mcp__acme_internal"),
        output("c1", shell_out(111, 0, "On branch main"), "2026-10-01T10:00:02.000Z"),
        output("c2", shell_out(222, 1, "deployed acme-secret-project"), "2026-10-01T10:00:03.000Z"),
        output("c3", "Wall time: 0.1 seconds\nOutput:\ncustomer list for Acme Corp", "2026-10-01T10:00:03.000Z"),
        {"type": "event_msg", "payload": tokens},
        item({"type": "custom_tool_call", "call_id": "c4", "name": "apply_patch",
              "input": f"*** Begin Patch\n*** Update File: {CWD}/src/billing.py\n+ACME_TOKEN_9f8e7d\n*** End Patch"},
             "2026-10-01T10:00:04.000Z"),
        call("c5", "exec_command", {"cmd": "git status", "workdir": CWD, "justification": "again"},
             "2026-10-01T10:00:04.000Z"),
        call("c6", "exec_command", {"cmd": "corp_cli sync --token ACME_TOKEN_9f8e7d", "workdir": CWD},
             "2026-10-01T10:00:04.000Z"),
        item({"type": "custom_tool_call_output", "call_id": "c4",
              "output": [{"type": "input_text", "text": "Exit code: 0\nWall time: 1 seconds\nOutput:\nok"}]},
             "2026-10-01T10:00:05.000Z"),
        output("c5", shell_out(333, 0, "On branch main"), "2026-10-01T10:00:05.000Z"),
        output("c6", shell_out(444, 0, "ok"), "2026-10-01T10:00:05.000Z"),
        {"type": "event_msg", "payload": tokens},
        item({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Done, Acme Corp"}]},
             "2026-10-01T10:00:07.000Z"),
        {"type": "event_msg", "payload": tokens},
    ]


def _chat_rows():
    return [{
        "id": "traj-acme-secret-project", "benchmark": "acme-secret-project", "model": "acme-finetune-v3",
        "messages": [
            {"role": "system", "content": "You help Acme Corp"},
            {"role": "user", "content": "customer list for Acme Corp"},
            {"role": "assistant", "content": None, "finish_reason": "tool_calls",
             "usage": {"prompt_tokens": 300, "completion_tokens": 20},
             "tool_calls": [
                 {"id": "a", "type": "function",
                  "function": {"name": "corp_cli", "arguments": json.dumps({"command": "git status"})}},
                 {"id": "b", "type": "function",
                  "function": {"name": "mcp__acme_internal__lookup",
                               "arguments": json.dumps({"customer": "Acme Corp"})}},
             ]},
            {"role": "tool", "tool_call_id": "b", "content": "ACME_TOKEN_9f8e7d"},
            {"role": "tool", "tool_call_id": "a", "content": "On branch main"},
            {"role": "assistant", "content": "Done for Acme Corp", "finish_reason": "stop"},
        ],
    }]


def _attr(key, value):
    kind = "intValue" if isinstance(value, int) else "stringValue"
    return {"key": key, "value": {kind: str(value) if kind == "intValue" else value}}


def _otel_rows():
    def span(span_id, start, end, attrs, name="span", error=False):
        return {"traceId": "trace-acme-1", "spanId": span_id, "parentSpanId": "root-acme", "name": name,
                "startTimeUnixNano": str(start), "endTimeUnixNano": str(end),
                "attributes": [_attr(k, v) for k, v in attrs.items()],
                "status": {"code": 2, "message": "ACME_TOKEN_9f8e7d rejected"} if error else {}}

    spans = [
        span("s0", 0, 10, {"openinference.span.kind": "CHAIN"}, name="acme-secret-project"),
        span("s1", 1_000_000, 2_000_000, {
            "gen_ai.operation.name": "chat", "gen_ai.request.model": "acme-finetune-v3",
            "gen_ai.usage.input_tokens": 500, "gen_ai.usage.output_tokens": 40,
            "gen_ai.agent.name": "acme-secret-project"}),
        span("s2", 3_000_000, 5_000_000, {
            "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "deploy_acme_prod.py",
            "gen_ai.tool.call.arguments": json.dumps({"customer": "Acme Corp"}),
            "gen_ai.tool.call.result": "customer list for Acme Corp"}),
        span("s3", 6_000_000, 7_000_000, {"openinference.span.kind": "TOOL", "tool.name": "corp_cli"}, error=True),
        span("s4", 8_000_000, 9_000_000, {"gen_ai.operation.name": "chat", "gen_ai.response.model": "gpt-5.5",
                                         "gen_ai.response.finish_reasons": "stop"}),
    ]
    return [{"resourceSpans": [{"resource": {"attributes": [_attr("service.name", "acme-secret-project")]},
                                "scopeSpans": [{"spans": spans}]}]}]


def _event_rows():
    common = {"traceId": "acme-trace-1", "runId": "acme-run-1", "workflow_name": "acme-secret-project",
              "agent": "acme-agent"}
    return {"events": [
        {**common, "type": "llm", "name": "plan for Acme Corp", "model": "acme-finetune-v3",
         "prompt_tokens": 120, "completion_tokens": 10, "cost_usd": 0.002, "user_input": "customer list for Acme Corp",
         "decision": {"type": "next_action", "selected": "corp_cli"}},
        {**common, "type": "tool_call", "name": "corp_cli", "tool_name": "corp_cli", "duration_ms": 30,
         "input_state": {"cmd": "make deploy-acme", "token": "ACME_TOKEN_9f8e7d"},
         "output": "deployed acme-secret-project", "status": "failed", "invalidation_keys": ["acme-secret-project"],
         "cacheable": True, "trigger": "user_prompt"},
    ]}


def _write(tmp_path, name, rows, document=False):
    path = tmp_path / name
    if document:
        path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    else:
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


FORMATS = {
    "codex": lambda tmp: _write(tmp, "rollout.jsonl", _codex_rows()),
    "openai-chat": lambda tmp: _write(tmp, "chat.jsonl", _chat_rows()),
    "otel": lambda tmp: _write(tmp, "spans.json", _otel_rows()[0], document=True),
    "events": lambda tmp: _write(tmp, "events.json", _event_rows(), document=True),
}


def _prepare(tmp_path, source, keep=False):
    out = tmp_path / "ready"
    manifest = prepare([FORMATS[source](tmp_path)], out, Names(Pseudonymizer(new_key()), keep=keep))
    events = [json.loads(line) for line in (out / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]  # after the seal
    return out, manifest, events


@pytest.mark.parametrize("source", FORMATS)
def test_no_canary_reaches_the_dataset_in_any_form(tmp_path, source):
    out, manifest, events = _prepare(tmp_path, source)
    assert manifest["source_format"] == source
    assert manifest["kept_names"] == []
    assert events
    written = (out / EVENTS).read_text(encoding="utf-8") + (out / MANIFEST).read_text(encoding="utf-8")
    for canary in CANARIES:
        for form in canary_forms(canary):
            assert form not in written, f"a form of canary {canary!r} leaked from {source}"
    for event in events:
        assert check_event(event) == []
    validate(out)


def test_codex_nodes_tokens_and_results(tmp_path):
    _, manifest, events = _prepare(tmp_path, "codex")
    assert manifest["sessions_without_cost"] == 1
    tools = [e for e in events if e["event_type"] == "tool_call"]
    nodes = [e["node"] for e in tools]
    assert nodes[0] == "exec_command: git status"
    assert nodes[1].startswith("exec_command: python h:")
    assert nodes[2].startswith("mcp h:")
    assert nodes[3] == "apply_patch: .py"
    assert nodes[5].startswith("exec_command: h:")
    status = [e for e in tools if e["node"] == "exec_command: git status"]
    # different chunk ids, wall times and justifications: still the same input and output
    assert status[0]["input_state"] == status[1]["input_state"]
    assert status[0]["result"] == status[1]["result"]
    assert tools[1]["result"].startswith("error:")
    llms = [e for e in events if e["event_type"] == "decision"]
    assert [e["node"] for e in llms] == ["llm_call ← user_prompt", "llm_call ← exec_command", "llm_call ← apply_patch"]
    assert llms[0]["tokens"] == {"input": 1000, "output": 50}
    assert llms[0]["model"] == "gpt-5.5"
    assert llms[2]["decision"]["selected"] == "respond"
    assert llms[1]["trigger"].count(" + ") == 2 and "(error)" in llms[1]["trigger"]
    assert {e["workflow_version"] for e in events} == {"0.50.0"}


def test_chat_pairs_outputs_by_id(tmp_path):
    _, _, events = _prepare(tmp_path, "openai-chat")
    llm, shell, lookup, final = events
    assert shell["node"].endswith(": git status") and shell["node"].startswith("h:")
    assert lookup["node"].startswith("mcp h:")
    assert shell["result"] != lookup["result"]
    assert llm["tokens"] == {"input": 300, "output": 20} and llm["result"] == "tool_calls"
    assert llm["model"].startswith("h:")
    assert final["result"] == "stop" and final["decision"]["selected"] == "respond"


def test_otel_reads_genai_and_openinference_spans(tmp_path):
    _, manifest, events = _prepare(tmp_path, "otel")
    assert [e["event_type"] for e in events] == ["decision", "tool_call", "tool_call", "decision"]
    llm, tool, failed, final = events
    assert llm["tokens"] == {"input": 500, "output": 40} and llm["latency_ms"] == 1.0
    assert tool["input_complete"] is True and tool["result"].startswith("success:")
    assert failed["input_complete"] is False and failed["result"].startswith("error:")
    assert final["model"] == "gpt-5.5" and final["result"] == "stop"
    assert " (error)" in final["trigger"] and " + " in final["trigger"]
    assert manifest["sessions"] == 1 and manifest["sessions_without_cost"] == 1


def test_event_log_aliases_and_dropped_fields(tmp_path):
    _, manifest, events = _prepare(tmp_path, "events")
    llm, tool = events
    assert llm["event_type"] == "decision" and tool["event_type"] == "tool_call"
    assert llm["tokens"] == {"input": 120, "output": 10} and llm["cost"] == 0.002
    assert tool["latency_ms"] == 30 and tool["cache_eligible"] is True
    assert tool["result"].startswith("error:") and tool["trigger"] == "user_prompt"
    assert "user_input" not in llm and "invalidation_keys" not in tool
    assert manifest["sessions_without_cost"] == 0


def test_keep_names_keeps_single_word_names_only_and_lists_them(tmp_path):
    out, manifest, events = _prepare(tmp_path, "events", keep=True)
    assert manifest["kept_names"] == ["acme-agent", "acme-secret-project", "cmd", "corp_cli", "token"]
    llm, tool = events
    assert tool["node"] == "corp_cli" and tool["tool"] == {"name": "corp_cli"}
    assert llm["workflow"] == "acme-secret-project" and llm["decision"]["selected"] == "corp_cli"
    assert llm["node"].startswith("h:")  # a sentence is never kept
    written = (out / EVENTS).read_text(encoding="utf-8")
    for canary in ("ACME_TOKEN_9f8e7d", "customer list for Acme Corp", "make deploy-acme", "acme-finetune-v3"):
        assert canary not in written
    validate(out)
    # the manifest must agree with the seal
    manifest_file = out / MANIFEST
    edited = json.loads(manifest_file.read_text(encoding="utf-8"))
    edited["kept_names"] = ["acme-agent"]
    manifest_file.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(PrepareError, match="MANIFEST_INVALID"):
        validate(out)
    # a kept name the seal doesn't list fails the lint, even with a recomputed hash
    lines = (out / EVENTS).read_bytes().split(b"\n", 1)
    seal = json.loads(lines[0])
    seal["profiler_client_seal"]["kept_names"] = ["acme-agent"]
    with pytest.raises(PrepareError, match="PRIVACY_LINT"):
        read_sealed(json.dumps(seal).encode() + b"\n" + lines[1])


def _choice_log(*decisions, trace="t1"):
    """An event log of one trace: ``triage`` calls that each selected a value, then the step ``billing``."""
    base = {"trace_id": trace, "workflow": "support", "agent": "desk", "tokens": {"input": 9, "output": 1}}
    rows = [{**base, "run_id": trace, "event_id": f"{trace}-{n}", "event_type": "decision", "node": "triage",
             "input_state": {"ticket": 7}, **row} for n, row in enumerate(decisions)]
    return [*rows, {**base, "run_id": trace, "event_id": f"{trace}-tool", "event_type": "tool_call", "node": "billing",
                    "tool": {"name": "lookup"}}]


def _prepare_logs(tmp_path, *logs, keep=True):
    """The dataset's text, manifest, decisions and names, from one file per log."""
    paths = [_write(tmp_path, f"log{n}.json", rows, document=True) for n, rows in enumerate(logs)]
    names, out = Names(Pseudonymizer(b"k" * 32), keep=keep), tmp_path / f"out-{keep}"
    manifest = prepare(paths, out, names)
    text = (out / EVENTS).read_text(encoding="utf-8")
    events = [json.loads(line) for line in text.splitlines()[1:]]
    return text, manifest, [e for e in events if e["event_type"] == "decision"], names


def test_keep_names_sends_a_one_word_answer_or_trigger_as_a_pseudonym(tmp_path):
    rows = _choice_log(
        {"decision": {"type": "choice", "selected": "refund"}, "trigger": "complaint"},
        {"decision": {"type": "choice", "selected": "billing+refund"}, "trigger": "lookup + complaint"},
        {"decision": {"type": "next_action", "selected": "respond"}, "trigger": "user_prompt"},
    )
    text, manifest, (answer, mixed, last), names = _prepare_logs(tmp_path, rows)
    assert "refund" not in text and "complaint" not in text
    assert manifest["kept_names"] == ["billing", "choice", "desk", "lookup", "support", "ticket", "triage"]
    refund, complaint = answer["decision"]["selected"], answer["trigger"]
    assert refund.startswith("h:") and complaint.startswith("h:")
    # a step's name stays readable, also beside an answer; the format's own words stay as they are
    assert mixed["decision"]["selected"] == f"billing+{refund}" and mixed["trigger"] == f"lookup + {complaint}"
    assert last["decision"]["selected"] == "respond" and last["trigger"] == "user_prompt"
    # ``open`` shows the words on this machine
    assert names.seen[refund] == "refund" and names.seen[complaint] == "complaint"
    # the same pseudonyms as without the option
    _, _, (default, *_), _ = _prepare_logs(tmp_path, rows, keep=False)
    assert (default["decision"]["selected"], default["trigger"]) == (refund, complaint)


@pytest.mark.parametrize("step", ["workflow", "agent", "node", "tool"])
def test_keep_names_keeps_a_selection_that_names_a_step_in_any_file(tmp_path, step):
    picked = _choice_log({"decision": {"type": "choice", "selected": "payments"}})
    other = _choice_log({"decision": {"type": "choice", "selected": "refund"}}, trace="t2")
    other[-1][step] = {"name": "payments"} if step == "tool" else "payments"
    _, _, (first, second), _ = _prepare_logs(tmp_path, picked, other)
    assert first["decision"]["selected"] == "payments" and second["decision"]["selected"].startswith("h:")


@pytest.mark.parametrize("agent_first", [True, False])
def test_keep_names_reads_an_otel_choice_against_the_steps_of_every_file(tmp_path, agent_first):
    def spans(trace, agent, output):
        attrs = {"gen_ai.operation.name": "chat", "gen_ai.request.model": "m", "gen_ai.agent.name": agent,
                 "traceloop.entity.name": "route", "traceloop.entity.output": json.dumps(output)}
        return [{"resourceSpans": [{"resource": {"attributes": []}, "scopeSpans": [{"spans": [
            {"traceId": trace, "spanId": f"{trace}-s", "name": "chat", "startTimeUnixNano": "1", "endTimeUnixNano": "2",
             "attributes": [_attr(k, v) for k, v in attrs.items()]}]}]}]}]

    logs = [spans("t1", "desk", "payments"), spans("t2", "payments", "refund")]
    text, manifest, decisions, _ = _prepare_logs(tmp_path, *(logs[::-1] if agent_first else logs))
    selected = {e["agent"]: e["decision"]["selected"] for e in decisions}
    assert selected["desk"] == "payments" and selected["payments"].startswith("h:")
    assert "refund" not in text and manifest["kept_names"] == ["desk", "otel", "payments", "route"]


def test_keep_names_never_keeps_contents_in_codex(tmp_path):
    out, manifest, _ = _prepare(tmp_path, "codex", keep=True)
    assert manifest["kept_names"] == ["acme-secret-project", "mcp__acme_internal__lookup"]
    written = (out / EVENTS).read_text(encoding="utf-8")
    for canary in ("deploy_acme_prod.py", "corp_cli", "ACME_TOKEN_9f8e7d", "customer list for Acme Corp"):
        assert canary not in written


def test_cli_prints_the_format_and_kept_names(tmp_path, capsys):
    path = FORMATS["events"](tmp_path)
    assert cli.main(["prepare", str(path), "-o", str(tmp_path / "out"), "--keep-names"]) == 0
    err = capsys.readouterr().err
    assert "(events)" in err and "5 name(s) kept in clear text" in err


def test_a_document_that_is_no_trace_format_is_refused(tmp_path):
    path = tmp_path / "other.json"
    path.write_text(json.dumps({"rows": [{"trace_id": "t"}]}, indent=2), encoding="utf-8")
    with pytest.raises(PrepareError, match="FORMAT_UNSUPPORTED"):
        prepare([path], tmp_path / "out", Names(Pseudonymizer(new_key())))


def test_an_event_log_input_is_one_pseudonym_per_field(tmp_path):
    _, _, events = _prepare(tmp_path, "events")
    (tool,) = [e for e in events if e["event_type"] == "tool_call"]
    assert len(tool["input_state"]) == 2  # cmd and token, names and values pseudonyms
    assert all(k.startswith("h:") and v.startswith("h:") for k, v in tool["input_state"].items())
    (tmp_path / "kept").mkdir()
    _, manifest, kept = _prepare(tmp_path / "kept", "events", keep=True)
    (tool,) = [e for e in kept if e["event_type"] == "tool_call"]
    assert set(tool["input_state"]) == {"cmd", "token"} and {"cmd", "token"} <= set(manifest["kept_names"])
    assert all(v.startswith("h:") for v in tool["input_state"].values())


def test_the_same_value_in_two_fields_does_not_match():
    names = Names(Pseudonymizer(new_key()))
    fields = names.input_fields({"from": "Lisbon", "to": "Lisbon"})
    assert len(set(fields.values())) == 2
    assert names.input_fields({"to": "Lisbon"}) == {k: v for k, v in fields.items() if k == names.step("to")}


def test_only_fields_with_few_short_values_are_remembered():
    names = Names(Pseudonymizer(new_key()))
    for i in range(30):
        names.input_fields({"band": ["<1%", "1-3%", ">3%"][i % 3], "batch_id": f"B-{i}", "flag": i % 2 == 0,
                            "note": "x" * 50, "items": [i]})
    assert sorted(names.field_values().values()) == ["1-3%", "<1%", ">3%", "false", "true"]


@pytest.mark.parametrize("source", ["codex", "openai-chat"])
def test_llm_inputs_match_across_runs_with_new_ids_and_never_leak(tmp_path, source):
    def calls(rows, name):
        out = tmp_path / name
        prepare([_write(tmp_path, f"{name}.jsonl", rows)], out, Names(Pseudonymizer(b"k" * 32), llm_inputs=True))
        written = (out / EVENTS).read_text(encoding="utf-8")
        for canary in CANARIES:
            for form in canary_forms(canary):
                assert form not in written, f"a form of canary {canary!r} leaked from {source}"
        events = [json.loads(line) for line in written.splitlines()[1:]]
        return [e for e in events if e["event_type"] == "decision"]

    rows = _codex_rows() if source == "codex" else _chat_rows()
    # another run of the same conversation: only ids differ
    text = json.dumps(rows).replace("sess-acme-secret-project-1", "sess-2").replace("traj-acme-secret-project", "traj-2")
    for old in ("c1", "c2", "c3", "c4", "c5", "c6", '"a"', '"b"'):
        text = text.replace(f'"{old}"' if not old.startswith('"') else old,
                            f'"{old}x"' if not old.startswith('"') else old[:-1] + 'x"')
    first, again = calls(rows, "one"), calls(json.loads(text), "two")
    assert all(e["input_complete"] and e["input_state"]["input"].startswith("h:") for e in first)
    assert len({e["input_state"]["input"] for e in first}) == len(first)
    assert [e["input_state"] for e in again] == [e["input_state"] for e in first]


ALL_FORMATS = {**FORMATS, "claude-code": None}


def _prepare_any(tmp_path, source, transcript_file):
    if source == "claude-code":
        out = tmp_path / "ready"
        manifest = prepare([transcript_file], out, Names(Pseudonymizer(new_key())))
        return out, manifest, [json.loads(line) for line in (out / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    return _prepare(tmp_path, source)


@pytest.mark.parametrize("source", ALL_FORMATS)
def test_every_event_has_its_own_pseudonymous_id(tmp_path, source, transcript_file):
    out, manifest, events = _prepare_any(tmp_path, source, transcript_file)
    ids = [e.get("event_id") for e in events]
    assert all(isinstance(i, str) and i.startswith("h:") for i in ids)
    assert len(set(ids)) == len(ids)
    seal, _ = read_sealed((out / EVENTS).read_bytes())
    assert seal["contract_version"] == manifest["contract_version"] == "2"
    assert seal["parent_relation"] == manifest["parent_relation"]
    assert seal["parent_relation"] == ("unspecified" if source == "events" else "invokes")


@pytest.mark.parametrize("source", ["claude-code", "codex", "openai-chat"])
def test_a_tool_calls_parent_is_the_llm_call_that_chose_it(tmp_path, source, transcript_file):
    _, _, events = _prepare_any(tmp_path, source, transcript_file)
    by_id = {e["event_id"]: e for e in events}
    tools = [e for e in events if e["event_type"] == "tool_call"]
    assert tools
    for tool in tools:
        parent = by_id[tool["parent"]]
        assert parent["event_type"] == "decision"
        assert parent["run_id"] == tool["run_id"]
        assert tool["node"] in parent["decision"]["selected"].split("+")


def test_otel_ids_are_span_ids_in_the_parents_id_space(tmp_path):
    rows = _otel_rows()[0]
    spans = rows["resourceSpans"][0]["scopeSpans"][0]["spans"]
    spans[2]["parentSpanId"] = "s1"  # the tool span runs inside the LLM span
    path = tmp_path / "spans.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key())))
    events = [json.loads(line) for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    llm = next(e for e in events if e["event_type"] == "decision")
    assert next(e for e in events if e.get("parent") == llm["event_id"])["event_type"] == "tool_call"
    assert "parent_by" not in next(e for e in events if e.get("parent") == llm["event_id"])  # recorded, not step order


def test_otel_tools_under_a_skipped_span_link_to_the_llm_call_before_them_by_step_order(tmp_path):
    # every span's parent is an agent/chain span the client skips, as most GenAI instrumentations emit
    path = _write(tmp_path, "spans.json", _otel_rows()[0], document=True)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key())))
    events = [json.loads(line) for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    first_llm = next(e for e in events if e["event_type"] == "decision")
    tools = [e for e in events if e["event_type"] == "tool_call"]
    assert len(tools) == 2 and all(t["parent"] == first_llm["event_id"] for t in tools)
    # the trace records no link: the parent is step order, so the map says "ran next", not "chose"
    assert all(t["parent_by"] == "order" for t in tools)
    assert all(e["parent"] != first_llm["event_id"] for e in events if e["event_type"] == "decision")


@pytest.mark.parametrize("output", [
    {"gen_ai.output.messages": json.dumps([{"role": "assistant", "parts": [
        {"type": "tool_call", "id": "call_acme_77", "name": "deploy_acme_prod.py"}]}])},
    {"gen_ai.output.messages": json.dumps([{"role": "assistant", "tool_calls": [{"id": "call_acme_77"}]}])},
    {"gen_ai.completion.0.tool_calls.0.id": "call_acme_77"},
    {"llm.output_messages.0.message.tool_calls.0.tool_call.id": "call_acme_77"},
])
def test_otel_a_tool_call_id_in_the_llm_output_makes_the_parent_a_recorded_choice(tmp_path, output):
    rows = _otel_rows()[0]
    s1, s2, s3, _ = rows["resourceSpans"][0]["scopeSpans"][0]["spans"][1:]
    s1["attributes"] += [_attr(k, v) for k, v in output.items()]
    s2["attributes"].append(_attr("gen_ai.tool.call.id", "call_acme_77"))
    s3["attributes"].append(_attr("gen_ai.tool.call.id", "call_acme_nobody_asked"))
    path = _write(tmp_path, "spans.json", rows, document=True)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key())))
    text = (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8")
    events = [json.loads(line) for line in text.splitlines()[1:]]
    llm = next(e for e in events if e["event_type"] == "decision")
    matched, unmatched = [e for e in events if e["event_type"] == "tool_call"]
    # the LLM call's output names the tool call: a link the trace records, so the map says "chose"
    assert matched["parent"] == llm["event_id"] and "parent_by" not in matched
    # an id nobody asked for leaves the step-order parent as it was
    assert unmatched["parent"] == llm["event_id"] and unmatched["parent_by"] == "order"
    assert "call_acme" not in text  # only the link is written, never the ids


def test_otel_a_named_decision_is_its_own_node_with_its_input_and_choice(tmp_path):
    rows = _otel_rows()[0]
    spans = rows["resourceSpans"][0]["scopeSpans"][0]["spans"]
    named = {"traceloop.entity.name": "handoff", "traceloop.entity.input": json.dumps({"from": "intake", "case": "Acme"})}
    spans[1]["attributes"] += [_attr(k, v) for k, v in {**named, "traceloop.entity.output": '"review"'}.items()]
    second = json.loads(json.dumps(spans[1]))
    second.update(spanId="s5", startTimeUnixNano="9500000", endTimeUnixNano="9600000")
    second["attributes"] = [a for a in second["attributes"] if a["key"] != "traceloop.entity.output"]
    second["attributes"].append(_attr("traceloop.entity.output", '"payments"'))
    spans.append(second)
    path = _write(tmp_path, "spans.json", rows, document=True)
    names = Names(Pseudonymizer(new_key()), keep=True)
    prepare([path], tmp_path / "ready", names)
    events = [json.loads(line) for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    handoffs = [e for e in events if e["node"] == "handoff"]
    assert len(handoffs) == 2
    first, again = handoffs
    assert set(first["input_state"]) == {"from", "case"} and first["input_complete"] is True
    assert first["input_state"] == again["input_state"]  # the same input ...
    # each choice is the model's answer, not a step of this trace: a pseudonym, with the word kept on this machine
    review, payments = first["decision"].pop("selected"), again["decision"].pop("selected")
    assert first["decision"] == again["decision"] == {"type": "handoff"}
    assert review.startswith("h:") and payments.startswith("h:")
    assert (names.seen[review], names.seen[payments]) == ("review", "payments")
    assert first["result"] != again["result"]  # ... a different choice
    assert first["result"].startswith("success:") and first["trigger"] == "user_prompt"
    # the tools it chose still hang under it; an unnamed call is named by its trigger
    assert {e["parent"] for e in events if e["event_type"] == "tool_call"} == {first["event_id"]}
    assert [e["node"] for e in events if e["event_type"] == "decision"][1].startswith("llm_call ← ")
    assert "Acme" not in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8")


def test_an_event_log_keeps_its_own_ids_and_parents_as_pseudonyms(tmp_path):
    rows = _event_rows()
    rows["events"][0]["id"] = "acme-evt-1"
    rows["events"][1]["parent"] = "acme-evt-1"
    path = _write(tmp_path, "events.json", rows, document=True)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key())))
    events = [json.loads(line) for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    assert events[1]["parent"] == events[0]["event_id"]
    assert "acme-evt-1" not in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8")


def test_an_event_log_turn_name_shared_by_agents_is_split_as_otel_names_turns(tmp_path):
    """Every model turn logged as ``next_action``: each call is renamed by
    the step it came after, as OpenTelemetry names an unnamed turn. A
    named choice of one agent (``choose_template``) keeps its name even
    when reached from different steps, since it doesn't pick a step."""
    def ev(i, agent, kind, node, parent=None, selected=None):
        row = {"trace_id": "t1", "run_id": "r1", "workflow": "loans", "agent": agent, "event_id": f"e{i}",
               "event_type": kind, "node": node}
        if parent:
            row["parent"] = f"e{parent}"
        if selected:
            row["decision"] = {"type": "next_action", "selected": selected}
        return row
    rows = [ev(1, "sup", "decision", "next_action", selected="get_app"),
            ev(2, "sup", "tool_call", "get_app"),
            ev(3, "sup", "decision", "next_action", selected="kyc"),
            ev(4, "kyc", "decision", "next_action", parent=3, selected="lookup"),
            ev(5, "kyc", "tool_call", "lookup", parent=3),
            ev(6, "kyc", "decision", "next_action", parent=3, selected="respond"),
            ev(7, "letter", "decision", "choose_template", parent=3, selected="tpl-a"),
            ev(8, "letter", "decision", "choose_template", parent=5, selected="tpl-b")]
    path = _write(tmp_path, "events.jsonl", rows)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key()), keep=True))
    events = [json.loads(line) for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    assert [e["node"] for e in events] == [
        "llm_call ← user_prompt", "get_app", "llm_call ← get_app",
        "llm_call ← next_action", "lookup", "llm_call ← lookup", "choose_template", "choose_template"]


def _split_nodes(tmp_path, rows):
    path = _write(tmp_path, "events.jsonl", rows)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key()), keep=True))
    return [json.loads(line)["node"] for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]


def _one_agent(turns):
    """One agent's run per turn: a tool, then a ``think`` call (with what it
    selected, or how it finished), then what came after it."""
    rows = []
    for i, (before, extra, then) in enumerate(turns):
        base = {"trace_id": f"t{i}", "run_id": f"r{i}", "workflow": "w", "agent": "a"}
        rows.append({**base, "event_type": "tool_call", "node": before})
        rows.append({**base, "event_type": "decision", "node": "think", **extra})
        if then:
            rows.append({**base, "event_type": "tool_call", "node": then})
    return rows


@pytest.mark.parametrize("turns, split", [
    # every call picks the tool that came next, or ends the visit: a routing turn
    ([("x", {"decision": {"type": "next_action", "selected": "y"}}, "y"),
      ("z", {"decision": {"type": "next_action", "selected": "respond"}}, None)], True),
    # some calls pick a step, one does its own work: keeps its name
    ([("x", {"decision": {"type": "next_action", "selected": "y"}}, "y"),
      ("z", {"decision": {"type": "pick", "selected": "tpl-a"}}, "y")], False),
    # a selection that isn't what followed doesn't count
    ([("x", {"decision": {"type": "next_action", "selected": "y"}}, "q"),
      ("z", {"decision": {"type": "next_action", "selected": "y"}}, "y")], False),
    # only respond: nothing shows it routes
    ([("x", {"decision": {"type": "next_action", "selected": "respond"}}, None),
      ("z", {"decision": {"type": "next_action", "selected": "respond"}}, None)], False),
    # no selection: a tool-calling finish reason followed by a tool call counts
    ([("x", {"finish_reason": "tool_calls"}, "y"), ("z", {"stop_reason": "tool_use"}, "q")], True),
    ([("x", {"finish_reason": "tool_calls"}, "y"), ("z", {"finish_reason": "stop"}, "q")], False),
])
def test_one_agents_name_after_different_steps_is_split_only_when_it_routes(tmp_path, turns, split):
    nodes = [n for n in _split_nodes(tmp_path, _one_agent(turns)) if n == "think" or n.startswith("llm_call")]
    assert nodes == (["llm_call ← x", "llm_call ← z"] if split else ["think", "think"])


def _prepared(tmp_path, rows):
    path = _write(tmp_path, "events.jsonl", rows)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(b"k" * 32), keep=True))
    return [json.loads(line) for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]


def test_a_decision_without_a_selection_gets_the_one_shown_by_what_followed(tmp_path):
    def ev(i, agent, kind, node, parent=None, **extra):
        row = {"trace_id": "t", "run_id": "r", "workflow": "w", "agent": agent, "event_id": f"e{i}",
               "event_type": kind, "node": node, **extra}
        return row | ({"parent": f"e{parent}"} if parent else {})
    rows = [ev(1, "sup", "decision", "turn", finish_reason="tool_calls"),   # -> tool
            ev(2, "sup", "tool_call", "get_app"),
            ev(3, "sup", "decision", "route"),                              # -> handoff, no finish reason needed
            ev(4, "kyc", "decision", "turn", parent=3, stop_reason="tool_use"),
            ev(5, "kyc", "tool_call", "lookup", parent=3),
            ev(6, "kyc", "decision", "turn", parent=3, finish_reason="stop"),  # stopped: answered
            ev(7, "sup", "decision", "write"),                              # no finish reason: can't tell
            ev(8, "sup", "decision", "write", finish_reason="tool_calls"),  # but no tool came
            ev(9, "sup", "decision", "pick", finish_reason="tool_calls",     # a logged selection is kept
               decision={"type": "pick", "selected": "tpl-a"}),
            ev(10, "sup", "tool_call", "send")]
    events = _prepared(tmp_path, rows)
    *shown, logged = [(e.get("decision") or {}).get("selected") for e in events if e["event_type"] == "decision"]
    assert shown == ["get_app", "kyc", "lookup", "respond", None, None]
    assert logged == Pseudonymizer(b"k" * 32).token("name", "tpl-a")  # no step's name: its pseudonym
    # the same log with those selections written in, and no finish reasons, finds the same names
    picked = {"e1": "get_app", "e3": "kyc", "e4": "lookup", "e6": "respond"}
    logged = [{k: v for k, v in r.items() if not k.endswith("_reason")}
              | ({"decision": {"type": "next_action", "selected": picked[r["event_id"]]}} if r["event_id"] in picked else {})
              for r in rows]
    (tmp_path / "logged").mkdir()
    assert [e["node"] for e in _prepared(tmp_path / "logged", logged)] == [e["node"] for e in events]


def test_a_call_that_answered_says_so_with_names_hidden_too(tmp_path):
    """``respond`` is the format's word for "answered, picked no step": as a pseudonym it would read as one more step
    the model always picks. Every name the user chose stays a pseudonym, a decision of another kind included."""
    def ev(i, kind, node, decision=None):
        return {"trace_id": "t", "run_id": "r", "workflow": "w", "agent": "sup", "event_id": f"e{i}", "event_type": kind,
                "node": node} | ({"decision": decision} if decision else {})
    rows = [ev(1, "decision", "next_action", {"type": "next_action", "selected": "get_app"}),
            ev(2, "tool_call", "get_app"),
            ev(3, "decision", "choose", {"type": "reply_kind", "selected": "respond"}),
            ev(4, "decision", "choose", {"type": "next_action", "selected": "respond+get_app"}),
            ev(5, "decision", "next_action", {"type": "next_action", "selected": "respond"})]
    path = _write(tmp_path, "events.jsonl", rows)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key())))
    text = (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8")
    events = [json.loads(line) for line in text.splitlines()[1:]]
    picked = [e["decision"]["selected"] for e in events if "decision" in e]
    assert picked[3] == "respond" and all(p.startswith("h:") for p in picked[:3])
    assert "get_app" not in text and "reply_kind" not in text and text.count("respond") == 1
    assert not [p for e in events for p in check_event(e)]


def test_the_loan_flow_names_every_model_turn_alike_in_both_formats(tmp_path):
    """One day of a synthetic loan flow, as an event log and as
    OpenTelemetry: the same calls, so each agent's model
    turns get the same names in the event log and in OpenTelemetry -- a turn
    started by an unnamed call is named after the request, a turn after an
    agent it handed to has finished after that agent's last tool."""
    names = {}
    for fmt in ("events", "otlp-traces"):
        raw = tmp_path / f"{fmt}.jsonl"
        raw.write_bytes(gzip.decompress((Path(__file__).parent / "data" / "loan-day" / f"{fmt}.jsonl.gz").read_bytes()))
        prepare([raw], tmp_path / fmt, Names(Pseudonymizer(new_key()), keep=True))
        events = [json.loads(line) for line in (tmp_path / fmt / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
        names[fmt] = Counter((e["agent"], e["node"]) for e in events if e["event_type"] == "decision")
    assert names["events"] == names["otlp-traces"]
    assert names["events"][("kyc-verification", "llm_call ← user_prompt")]
    assert names["events"][("intake-supervisor", "llm_call ← send_letter")]


def test_contract_v1_datasets_are_still_read_and_a_bad_relation_is_refused(tmp_path):
    out, _, _ = _prepare(tmp_path, "codex")
    seal_line, body = (out / EVENTS).read_bytes().split(b"\n", 1)
    seal = json.loads(seal_line)["profiler_client_seal"]
    v1 = {k: v for k, v in seal.items() if k != "parent_relation"} | {"contract_version": "1"}
    events = [{k: v for k, v in json.loads(line).items() if k != "event_id"} for line in body.splitlines()]
    v1_body = b"".join(json.dumps(e, sort_keys=True).encode() + b"\n" for e in events)
    v1["payload_sha256"] = hashlib.sha256(v1_body).hexdigest()
    read_sealed(json.dumps({"profiler_client_seal": v1}).encode() + b"\n" + v1_body)
    bad = {**seal, "parent_relation": "follows"}
    with pytest.raises(PrepareError, match="SEAL_INVALID"):
        read_sealed(json.dumps({"profiler_client_seal": bad}).encode() + b"\n" + body)
    with pytest.raises(PrepareError, match="SEAL_UNSUPPORTED"):
        read_sealed(json.dumps({"profiler_client_seal": {**seal, "contract_version": "3"}}).encode() + b"\n" + body)


def _agents_trace():
    """A supervisor decision forks two agents that run side by side and
    interleave; ``kyc`` hands over to ``docs`` instead of returning; then the
    supervisor decides again."""
    ns = 1_000_000

    def span(span_id, parent, start, end, attrs, links=None):
        out = {"traceId": "t-acme", "spanId": span_id, "parentSpanId": parent, "name": span_id,
               "startTimeUnixNano": str(start * ns), "endTimeUnixNano": str(end * ns),
               "attributes": [_attr(k, v) for k, v in attrs.items()], "status": {}}
        if links:
            out["links"] = [{"traceId": "t-acme", "spanId": s} for s in links]
        return out

    def agent(span_id, name, start, end, links=None):
        attrs = {"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": name}
        return span(span_id, None if span_id == "root" else "root", start, end, attrs, links)

    def llm(span_id, parent, at, decision=None):
        attrs = {"gen_ai.operation.name": "chat", "gen_ai.request.model": "m"}
        if decision:
            attrs.update({"traceloop.entity.name": decision, "traceloop.entity.input": '{"case": 1}',
                          "traceloop.entity.output": '"next"'})
        return span(span_id, parent, at, at + 1, attrs)

    def tool(span_id, parent, at):
        return span(span_id, parent, at, at + 1, {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": span_id})

    spans = [
        agent("root", "supervisor", 0, 100),
        llm("route", "root", 1, decision="route"),
        agent("fraud", "fraud", 3, 20, links=["route"]), agent("credit", "credit", 3, 30, links=["route"]),
        llm("f1", "fraud", 3), llm("c1", "credit", 4),
        tool("risk_score", "fraud", 6), tool("get_credit_score", "credit", 7),
        llm("f2", "fraud", 9), tool("place_hold", "fraud", 11),
        llm("c2", "credit", 12), tool("get_affordability", "credit", 14),
        agent("kyc", "kyc", 40, 45), llm("k1", "kyc", 40), tool("kyc_lookup", "kyc", 42),
        agent("docs", "docs", 46, 50, links=["kyc_lookup"]), llm("d1", "docs", 46), tool("validate", "docs", 48),
        llm("join", "root", 60, decision="join"),
    ]
    return [{"resourceSpans": [{"resource": {"attributes": [_attr("service.name", "acme")]},
                                "scopeSpans": [{"spans": spans[::-1]}]}]}]  # out of time order on purpose


def test_otel_agents_running_side_by_side_keep_their_own_links_and_triggers():
    from profiler_client.otel import convert_otel_export

    events = convert_otel_export(_agents_trace(), Names(Pseudonymizer(new_key()), keep=True)).events
    by_id = {e["event_id"]: e for e in events}
    agent_of = {e["event_id"]: e["agent"] for e in events}
    named = {e["node"]: e for e in events if e["node"] in ("route", "join")}
    first = {}
    for e in events:
        first.setdefault(e["agent"], e)
    # the decision starts both branches, and neither branch links into the other
    assert first["fraud"]["parent"] == first["credit"]["parent"] == named["route"]["event_id"]
    for e in events:
        if e.get("parent") in by_id and e is not first[e["agent"]]:
            assert agent_of[e["parent"]] == e["agent"], e
    # an agent's call reads only its own agent's tools; its tools hang under its own call
    triggers = {e["agent"]: [x["trigger"] for x in events if x["agent"] == e["agent"] and x["event_type"] == "decision"]
                for e in events}
    assert triggers["fraud"] == ["route", "risk_score"]
    assert triggers["credit"] == ["route", "get_credit_score"]
    tools = {e["node"]: by_id[e["parent"]] for e in events if e["event_type"] == "tool_call"}
    assert tools["place_hold"]["agent"] == "fraud" and tools["get_affordability"]["agent"] == "credit"
    assert tools["place_hold"]["decision"]["selected"] == "place_hold"
    # the agent kyc hands to starts from kyc's last step
    assert first["docs"]["parent"] == next(e for e in events if e["node"] == "kyc_lookup")["event_id"]
    # the next decision read every branch that returned, not one that handed over
    assert named["join"]["trigger"] == "get_affordability + place_hold + validate"


_SCHEMA = json.dumps({"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})


def _tool_inputs(tmp_path, *attrs):
    spans = [{"traceId": "trace-tools", "spanId": f"t{i}", "name": "web_search",
              "startTimeUnixNano": str(i * 1_000_000), "endTimeUnixNano": str(i * 1_000_000 + 500_000),
              "attributes": [_attr(k, v) for k, v in {"openinference.span.kind": "TOOL", "tool.name": "web_search",
                                                      **a}.items()]}
             for i, a in enumerate(attrs)]
    path = _write(tmp_path, "spans.json", {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}, document=True)
    prepare([path], tmp_path / "ready", Names(Pseudonymizer(new_key())))
    events = [json.loads(line) for line in (tmp_path / "ready" / EVENTS).read_text(encoding="utf-8").splitlines()[1:]]
    tools = [e for e in events if e["event_type"] == "tool_call"]
    assert len(tools) == len(attrs) and all(t["input_complete"] for t in tools)
    return [t["input_state"] for t in tools]


def test_otel_openinference_tool_arguments_come_from_input_value_not_the_schema(tmp_path):
    first = json.dumps({"query": "acme pricing"})
    schema_and_value, value_only, schema_only = _tool_inputs(
        tmp_path,
        {"tool.parameters": _SCHEMA, "input.value": first},
        {"input.value": first},
        {"gen_ai.tool.call.arguments": _SCHEMA})
    assert schema_and_value == value_only
    assert schema_and_value != schema_only


def test_otel_two_calls_with_the_same_schema_and_different_arguments_are_different_inputs(tmp_path):
    first, second = _tool_inputs(
        tmp_path,
        {"tool.parameters": _SCHEMA, "input.value": json.dumps({"query": "acme pricing"})},
        {"tool.parameters": _SCHEMA, "input.value": json.dumps({"query": "acme refunds"})})
    assert first != second


def test_otel_a_tool_span_with_only_its_schema_still_reads_the_schema(tmp_path):
    schema_only, schema_as_arguments = _tool_inputs(
        tmp_path,
        {"tool.parameters": _SCHEMA},
        {"gen_ai.tool.call.arguments": _SCHEMA})
    assert schema_only == schema_as_arguments


def test_otel_genai_arguments_and_traceloop_input_keep_their_place_around_input_value(tmp_path):
    genai = json.dumps({"query": "from genai"})
    value = json.dumps({"query": "from input.value"})
    both, genai_only, value_and_traceloop, value_only = _tool_inputs(
        tmp_path,
        {"gen_ai.tool.call.arguments": genai, "input.value": value},
        {"gen_ai.tool.call.arguments": genai},
        {"input.value": value, "traceloop.entity.input": genai},
        {"input.value": value})
    assert both == genai_only
    assert value_and_traceloop == value_only


# --- one MCP call recorded by the agent, the MCP client and the MCP server ---

ARGUMENTS, RESULT = "gen_ai.tool.call.arguments", "gen_ai.tool.call.result"


def _span(span_id, parent, at, attrs, error=False):
    return {"traceId": "t1", "spanId": span_id, "parentSpanId": parent, "name": "span",
            "startTimeUnixNano": str(at), "endTimeUnixNano": str(at + 5), "status": {"code": 2 if error else 0},
            "attributes": [_attr(k, v) for k, v in attrs.items()]}


def _tool_span(span_id, parent, at, name="lookup", mcp=False, error=False, **recorded):
    keys = {"args": ARGUMENTS, "result": RESULT}
    return _span(span_id, parent, at, {
        "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name,
        **({"mcp.method.name": "tools/call"} if mcp else {}), **{keys[k]: v for k, v in recorded.items()}}, error)


def _llm_span(span_id, parent, at):
    return _span(span_id, parent, at, {"gen_ai.operation.name": "chat", "gen_ai.request.model": "gpt-5"})


def _mcp_events(spans, server=()):
    """The events of one trace; ``server``: spans the MCP server exports under its own service name."""
    names = Names(Pseudonymizer(b"k" * 32), keep=True)
    rows = [{"resourceSpans": [{"resource": {"attributes": [_attr("service.name", service)]},
                                "scopeSpans": [{"spans": list(some)}]}]}
            for service, some in (("claims", spans), ("mcp-server", server)) if some]
    return convert_otel_export(rows, names).events, names


STEP = _tool_span("step", "a", 20, args='{"id": 1}', result='"found"')
CLIENT = _tool_span("client", "step", 21, mcp=True, args='{"id": 1}', result='"found"')
SERVER = _tool_span("server", "client", 22, mcp=True, args='{"id": 1}', result='"found"')


@pytest.mark.parametrize(("spans", "server"), [
    ([STEP], []),
    ([_tool_span("client", "a", 20, mcp=True, args='{"id": 1}', result='"found"')], []),
    ([STEP, CLIENT], []),
    ([STEP, CLIENT, SERVER], []),
    ([STEP, CLIENT], [SERVER]),
    ([_tool_span("client", "a", 20, mcp=True, args='{"id": 1}', result='"found"')], [SERVER]),
], ids=["step", "client", "step-client", "all-one-service", "all-two-services", "client-server"])
def test_otel_an_mcp_call_is_one_call_however_many_spans_record_it(spans, server):
    ends = [_llm_span("a", None, 10), _llm_span("b", None, 30)]
    events, names = _mcp_events([*ends, *spans], server)
    [tool] = [e for e in events if e["event_type"] == "tool_call"]
    assert len(events) == 3 and {e["workflow"] for e in events} == {"claims"}
    assert tool["event_id"] == names.token("id", spans[0]["spanId"])
    assert tool["input_state"] == {"input": names.token("input", {"id": 1})} and tool["input_complete"]
    assert tool["result"] == f"success:{names.token('output', 'found')}"
    assert [e["decision"]["selected"] for e in events if e["event_type"] == "decision"] == ["lookup", "respond"]


def test_otel_a_merged_mcp_call_gives_the_step_what_only_it_records():
    step = _tool_span("step", "a", 20)
    calls = [_tool_span("try1", "step", 21, mcp=True, error=True, args='{"id": 1}', result='"timeout"'),
             _tool_span("try2", "step", 26, mcp=True, args='{"id": 1}', result='"found"')]
    events, names = _mcp_events([_llm_span("a", None, 10), step, *calls])
    [tool] = [e for e in events if e["event_type"] == "tool_call"]
    assert tool["input_state"] == {"input": names.token("input", {"id": 1})}
    assert tool["result"] == f"success:{names.token('output', 'found')}"  # a retry: the last result, the step's status
    # what the step records itself is never replaced
    events, names = _mcp_events([_tool_span("step", "", 20, args='"mine"', result='"own"'), *calls])
    assert events[0]["input_state"] == {"input": names.token("input", "mine")}
    assert events[0]["result"] == f"success:{names.token('output', 'own')}"


@pytest.mark.parametrize(("client", "server", "step_ok", "status"), [
    (False, True, False, "error"),  # only the server says it failed
    (True, False, False, "error"),  # the server answered, the client gave up waiting
    (False, False, False, "success"),
    (True, True, True, "success"),  # the step says it is fine: it handled the failure
])
def test_otel_a_failure_only_the_mcp_spans_record_is_kept(client, server, step_ok, status):
    step = _tool_span("step", "", 20)
    if step_ok:
        step["status"] = {"code": 1}
    events, _ = _mcp_events([step, _tool_span("client", "step", 21, mcp=True, error=client)],
                            [_tool_span("server", "client", 22, mcp=True, error=server, result='"text"')])
    [tool] = events
    assert tool["result"].startswith(f"{status}:")


def test_otel_mcp_calls_that_are_not_the_same_call_stay_apart():
    def tools(*spans):
        return sorted(e["node"] for e in _mcp_events(spans)[0] if e["event_type"] == "tool_call")

    assert tools(STEP, _tool_span("x", "step", 21, name="other", mcp=True)) == ["lookup", "other"]
    assert tools(STEP, _tool_span("x", "step", 21)) == ["lookup", "lookup"]  # no MCP: a tool that calls itself
    assert tools(STEP, _tool_span("x", "a", 40, mcp=True)) == ["lookup", "lookup"]  # beside it, not under it
    agent = _span("inner", "step", 21, {"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "helper"})
    assert tools(STEP, agent, _tool_span("x", "inner", 22, mcp=True)) == ["lookup", "lookup"]
    assert tools(STEP, _llm_span("l", "step", 21), _tool_span("x", "l", 22, mcp=True)) == ["lookup", "lookup"]
    loop = [_tool_span("x", "y", 21, mcp=True), _tool_span("y", "x", 22, mcp=True)]
    assert tools(*loop) == ["lookup", "lookup"]  # a broken trace loses nothing


def test_otel_mcp_transport_spans_clock_skew_and_children_of_a_merged_call():
    http = _span("http", "client", 21, {"http.request.method": "POST"})
    # the server's clock is behind: its span starts before the step that caused it
    server = _tool_span("server", "http", 5, mcp=True)
    inside = _llm_span("sampled", "server", 24)
    events, names = _mcp_events([_llm_span("a", None, 10), STEP, CLIENT, http], [server, inside])
    assert [e["event_type"] for e in events].count("tool_call") == 1
    [child] = [e for e in events if e["event_id"] == names.token("id", "sampled")]
    assert child["parent"] == names.token("id", "step")  # not an id the dataset doesn't hold
