"""Many files in one dataset: a trace cut across files comes out as it does
from one file, and a file the dataset can do without is left out by name."""
import io
import json
import random
import urllib.parse
import zipfile

import pytest
from test_app import local, openly7, request  # noqa: F401 -- fixtures
from test_exports import _langfuse_observations, _langsmith_runs

from profiler_client import app
from profiler_client.cli import main, prepare_dataset
from profiler_client.dataset import Intake, PrepareError

KEY = b"k" * 32


@pytest.fixture(autouse=True)
def private_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


def event_log(runs=6, step_time=1.0):
    """Runs of two agents whose model turns are all named ``next_action``, so
    a step's name depends on what came before it and on the other agent."""
    rows = []
    for run in range(runs):
        at = 1_760_000_000 + run * 1000
        for agent in ("planner", "checker"):
            for tool in ("look_up", "write_note", None):
                base = {"trace_id": f"t{run}", "run_id": f"r{run}", "workflow": "w", "agent": agent}
                rows.append({**base, "event_type": "llm", "node": "next_action", "timestamp": at, "cost": 0.01,
                             "finish_reason": "tool_calls" if tool else "stop"})
                at += step_time
                if tool:
                    rows.append({**base, "event_type": "tool", "node": tool, "timestamp": at, "result": "ok"})
                    at += step_time
    return [{**r, "event_id": f"e{i}"} for i, r in enumerate(rows)]


def otlp():
    spans = []
    for t in range(3):
        for i, (kind, name) in enumerate([("chat", None), ("execute_tool", "look_up"), ("chat", None),
                                          ("execute_tool", "write_note"), ("chat", None)]):
            attrs = {"gen_ai.operation.name": kind, **({"gen_ai.tool.name": name} if name else {})}
            spans.append({"traceId": f"{t:032x}", "spanId": f"{t * 10 + i + 1:016x}", "name": "s",
                          "startTimeUnixNano": str(10**18 + t * 10**12 + i * 10**9),
                          "endTimeUnixNano": str(10**18 + t * 10**12 + i * 10**9 + 10**8),
                          "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()]})
    return [{"resourceSpans": [{"scopeSpans": [{"spans": [s]}]}]} for s in spans]


def write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def prepared(tmp_path, name, paths, **options):
    manifest, events = prepare_dataset(paths, tmp_path / name, keep_names=True, key=KEY, **options)
    return manifest, sorted(events, key=lambda e: e["event_id"]), events


@pytest.mark.parametrize("rows", [event_log(), otlp(), _langfuse_observations(), _langsmith_runs()],
                         ids=["events", "otel", "langfuse", "langsmith"])
def test_a_trace_cut_across_files_comes_out_as_from_one_file(tmp_path, rows):
    whole, expected, _ = prepared(tmp_path, "whole", [write(tmp_path / "all.jsonl", rows)])
    cut = [write(tmp_path / f"part-{i}.jsonl", [r]) for i, r in enumerate(rows)]
    random.Random(3).shuffle(cut)  # a browser hands files over in any order
    manifest, events, _ = prepared(tmp_path, "cut", cut)
    assert events == expected
    assert manifest["sessions"] == whole["sessions"]


def test_the_steps_of_a_cut_run_stay_in_the_order_they_ran(tmp_path):
    rows = event_log(step_time=0)  # equal times: only the order in the files tells
    half = len(rows) // 12  # in the middle of the first run
    _, _, expected = prepared(tmp_path, "whole", [write(tmp_path / "all.jsonl", rows)])
    a, b = write(tmp_path / "a.jsonl", rows[:half]), write(tmp_path / "b.jsonl", rows[half:])
    _, _, events = prepared(tmp_path, "cut", [a, b])
    assert events == expected


def test_show_event_finds_the_record_in_its_own_file(tmp_path):
    from profiler_client.dataset import read_sealed
    from profiler_client.trace_refs import original_record, read_refs

    rows = otlp()
    paths = [write(tmp_path / "empty.jsonl", [])] + [write(tmp_path / f"{i}.jsonl", [r]) for i, r in enumerate(rows)]
    prepare_dataset(paths, tmp_path / "out", key=KEY)
    seal, events = read_sealed((tmp_path / "out" / "events.jsonl").read_bytes())
    refs = read_refs(seal["payload_sha256"])
    found = {json.dumps(original_record(refs, e["event_id"]), sort_keys=True) for e in events}
    assert len(found) == len(rows)
    assert json.dumps(rows[0]["resourceSpans"][0]["scopeSpans"][0]["spans"][0], sort_keys=True)[:40] in " ".join(found)


def test_files_without_anything_new_are_left_out_and_named(tmp_path):
    good = write(tmp_path / "good.jsonl", event_log())
    empty, copy = write(tmp_path / "empty.jsonl", []), write(tmp_path / "copy.jsonl", event_log())
    quiet = write(tmp_path / "quiet.jsonl", [{"type": "user", "sessionId": "s", "timestamp": "2026-10-01T00:00:00Z",
                                              "message": {"content": "hi"}}])
    intake = Intake()
    manifest, events, _ = prepared(tmp_path, "out", [empty, good, copy, quiet], intake=intake)
    assert (manifest["files"], len(events), intake.repeated) == (1, len(event_log()), 0)
    assert [(p.name, code) for p, code, _ in intake.left_out] == [
        ("empty.jsonl", "INPUT_EMPTY"), ("copy.jsonl", "DUPLICATE_FILE"), ("quiet.jsonl", "NO_EVENTS")]
    for alone, code in ((empty, "INPUT_EMPTY"), (quiet, "NO_EVENTS")):
        with pytest.raises(PrepareError, match=code):
            prepared(tmp_path, code, [alone])


def test_prepare_still_refuses_a_named_file_it_cannot_read(tmp_path):
    good, bad = write(tmp_path / "good.jsonl", event_log()), tmp_path / "bad.jsonl"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(PrepareError, match="INPUT_NOT_JSON"):
        prepared(tmp_path, "out", [good, bad])


def test_the_command_line_says_what_it_left_out_and_what_is_repeated(tmp_path, capsys):
    rows = event_log()
    paths = [write(tmp_path / "a.jsonl", rows), write(tmp_path / "b.jsonl", rows[-3:]), write(tmp_path / "c.jsonl", [])]
    assert main(["prepare", *map(str, paths), "-o", str(tmp_path / "out")]) == 0
    err = capsys.readouterr().err
    assert "left out:" in err and "c.jsonl is empty" in err
    assert "3 events are in more than one file" in err


def put(server, name, data):
    return request(server, "PUT", f"/api/raw?name={urllib.parse.quote(name)}", data)


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def lines(rows):
    return "".join(json.dumps(r) + "\n" for r in rows).encode()


def test_a_folder_and_a_zip_make_one_dataset_and_the_page_hears_what_was_left_out(local):  # noqa: F811
    rows = event_log()
    archive = zipped({"logs/b.jsonl": lines(rows[20:40]), "../../escape.jsonl": lines(rows[40:]), "notes.txt": b"x",
                      "__MACOSX/logs/._b.jsonl": b"x", "logs/settings.json": b'{"theme": "dark"}'})
    assert put(local, "traces/a.jsonl", lines(rows[:20]))[0] == 200
    assert put(local, "day.zip", archive)[0] == 200
    copied = [p for p in local.session.raw.rglob("*") if p.is_file()]
    assert sorted(p.name for p in copied) == ["a.jsonl", "b.jsonl", "escape.jsonl", "settings.json"]
    assert put(local, "traces/none.jsonl", b"")[0] == 200
    code, _, body = request(local, "POST", "/api/prepare", {})
    out = json.loads(body)
    assert code == 200, body
    assert (out["files"], out["events"], out["repeated"]) == (3, len(rows), None)
    assert sorted((f["name"], f["why"]) for f in out["left_out"]) == [
        ("day.zip/logs/settings.json", "not a supported trace format"), ("traces/none.jsonl", "empty")]


@pytest.mark.parametrize("name, data, said", [
    ("a.zip", b"not a zip", "can't be read as a ZIP"),
    ("a.zip", zipped({"readme.txt": b"x"}), "has no .json or .jsonl file"),
])
def test_a_zip_with_no_traces_is_said_plainly(local, name, data, said):  # noqa: F811
    code, _, body = put(local, name, data)
    assert code == 400 and said in json.loads(body)["error"]
    assert not [p for p in local.session.raw.rglob("*") if p.is_file()]


def test_a_zip_that_unpacks_past_the_limit_is_stopped(local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app, "MAX_RAW_BYTES", 2 * 1024 * 1024)
    code, _, body = put(local, "bomb.zip", zipped({"a.jsonl": b"0" * (20 * 1024 * 1024)}))
    assert code == 400 and "larger than" in json.loads(body)["error"]


def test_when_every_file_is_left_out_the_page_names_the_file_not_its_copy(local):  # noqa: F811
    put(local, "logs/empty.jsonl", b"")
    code, _, body = request(local, "POST", "/api/prepare", {})
    assert code == 400 and json.loads(body)["error"] == "INPUT_EMPTY: logs/empty.jsonl is empty"


