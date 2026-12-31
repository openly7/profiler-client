import json
import os

import pytest
from test_check import _log

from profiler_client import dataset
from profiler_client.cli import main
from profiler_client.dataset import EVENTS, MANIFEST, read_sealed, trim_runs, validate


def _prepare(tmp_path, log, out, *extra):
    return main(["prepare", str(log), "-o", str(tmp_path / out), "--no-name-list", *extra])


def _runs(events):
    runs = {}
    for e in events:
        runs.setdefault(e["trace_id"], []).append(e)
    return runs


def test_unset_changes_nothing(tmp_path, monkeypatch):
    def never(*args):
        raise AssertionError("trim_runs ran without --max-mb")

    monkeypatch.setattr(dataset, "trim_runs", never)  # the trimming code is never reached
    log = _log(tmp_path, runs=30)
    key = tmp_path / "key"
    for out in ("a", "b"):
        assert _prepare(tmp_path, log, out, "--key-file", str(key)) == 0
    a = (tmp_path / "a" / EVENTS).read_bytes()
    assert a == (tmp_path / "b" / EVENTS).read_bytes()
    assert "trimmed" not in json.loads((tmp_path / "a" / MANIFEST).read_text())


def test_a_cap_that_is_not_hit_changes_nothing(tmp_path):
    log = _log(tmp_path, runs=30)
    key = tmp_path / "key"
    _prepare(tmp_path, log, "a", "--key-file", str(key))
    _prepare(tmp_path, log, "b", "--key-file", str(key), "--max-mb", "100")
    assert (tmp_path / "a" / EVENTS).read_bytes() == (tmp_path / "b" / EVENTS).read_bytes()


def test_keeps_the_newest_whole_runs_that_fit(tmp_path, capsys):
    log = _log(tmp_path, runs=200)
    key = tmp_path / "key"
    _prepare(tmp_path, log, "full", "--key-file", str(key))
    full = (tmp_path / "full" / EVENTS).read_bytes()
    _, all_events = validate(tmp_path / "full")
    limit_mb = len(full) / 2 / 1024 / 1024
    capsys.readouterr()
    assert _prepare(tmp_path, log, "cut", "--key-file", str(key), "--max-mb", str(limit_mb)) == 0
    err = capsys.readouterr().err
    manifest, events = validate(tmp_path / "cut")  # seal, hash and contract hold
    assert (tmp_path / "cut" / EVENTS).stat().st_size <= limit_mb * 1024 * 1024
    t = manifest["trimmed"]
    assert t["runs_total"] == 200 and 0 < t["runs_kept"] < 200
    assert f"kept the newest {t['runs_kept']:,} of 200 runs (" in err and f"to fit --max-mb {limit_mb:g}" in err
    assert t["bytes_total"] > t["bytes_kept"] > 0 and t["bytes_kept"] <= limit_mb * 1024 * 1024
    kept, every = _runs(events), _runs(all_events)
    assert len(kept) == t["runs_kept"] and manifest["events"] == len(events)
    for run, evs in kept.items():
        assert evs == every[run]  # whole, unchanged
    order = list(every)  # the log lists runs oldest first
    assert list(kept) == order[-len(kept):]  # the dropped ones are the oldest


def _renamed(path, prefix):
    """``path``'s runs under trace ids of their own, so two files' runs don't merge."""
    data = json.loads(path.read_text())
    for e in data["events"]:
        e["traceId"], e["runId"] = prefix + e["traceId"], prefix + e["runId"]
    path.write_text(json.dumps(data))
    return path


def test_the_newer_file_wins(tmp_path):
    old = _renamed(_log(tmp_path, runs=40, name="old.json"), "old-")
    new = _renamed(_log(tmp_path, runs=40, name="new.json"), "new-")
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    key = tmp_path / "key"
    main(["prepare", str(old), str(new), "-o", str(tmp_path / "full"), "--key-file", str(key), "--no-name-list"])
    size = (tmp_path / "full" / EVENTS).stat().st_size
    main(["prepare", str(new), str(old), "-o", str(tmp_path / "cut"), "--key-file", str(key), "--no-name-list",
          "--max-mb", str(size * 0.4 / 1024 / 1024)])  # under half: only newer runs fit
    _, kept = validate(tmp_path / "cut")
    main(["prepare", str(new), "-o", str(tmp_path / "new"), "--key-file", str(key), "--no-name-list"])
    _, new_only = validate(tmp_path / "new")
    kept_traces = {e["trace_id"] for e in kept}
    assert kept_traces and kept_traces <= {e["trace_id"] for e in new_only}  # nothing from the older file


def test_too_small_a_cap_is_refused(tmp_path, capsys):
    log = _log(tmp_path, runs=5)
    with pytest.raises(SystemExit) as exc:
        main(["prepare", str(log), "-o", str(tmp_path / "x"), "--max-mb", "0"])
    assert exc.value.code == 2
    capsys.readouterr()


def test_check_says_when_over(tmp_path, capsys):
    log = _log(tmp_path, runs=30)
    capsys.readouterr()
    main(["check", str(log), "--max-mb", "0.01", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert out["size"]["over"] and any("prepare --max-mb 0.01" in r for r in out["remediation"])
    main(["check", str(log), "--max-mb", "100", "--json"])
    assert json.loads(capsys.readouterr().out)["size"]["over"] is False


def test_a_session_is_never_cut_when_run_ids_are_spans(tmp_path):
    """An event log with no run id: each span is its own ``run_id``, but a run
    kept or dropped is the whole trace."""
    rows = [{"traceId": f"t-{i}", "spanId": f"s-{i}-{j}", "workflow_name": "wf", "agent": "a",
             "type": "tool_call", "name": "corp_cli", "tool_name": "corp_cli", "duration_ms": 30}
            for i in range(100) for j in range(4)]
    log = tmp_path / "spans.json"
    log.write_text(json.dumps({"events": rows}))
    key = tmp_path / "key"
    _prepare(tmp_path, log, "full", "--key-file", str(key))
    _, every = validate(tmp_path / "full")
    assert len({e["run_id"] for e in every}) > len({e["trace_id"] for e in every})  # run ids are finer
    size = (tmp_path / "full" / EVENTS).stat().st_size
    assert _prepare(tmp_path, log, "cut", "--key-file", str(key), "--max-mb", str(size * 0.4713 / 1024 / 1024)) == 0
    manifest, events = validate(tmp_path / "cut")
    kept = _runs(events)
    assert 0 < len(kept) < 100 and manifest["trimmed"]["runs_total"] == 100
    assert all(len(evs) == 4 for evs in kept.values())  # every kept trace has all four spans
    assert manifest["sessions"] == len(kept)


def test_kept_names_fit_and_only_those_of_kept_runs_are_sent(tmp_path):
    """With ``--keep-names`` the seal lists the names kept in clear text; it
    must still fit, and names used only by dropped runs must not be in it."""
    rows = []
    for i in range(400):
        tool = f"tool_{i:04d}_" + "x" * 60
        rows.append({"traceId": f"t-{i}", "runId": f"r-{i}", "workflow_name": "wf", "agent": "a",
                     "type": "tool_call", "name": tool, "tool_name": tool, "duration_ms": 30})
    log = tmp_path / "names.json"
    log.write_text(json.dumps({"events": rows}))
    key = tmp_path / "key"
    assert _prepare(tmp_path, log, "full", "--key-file", str(key), "--keep-names") == 0
    full = json.loads((tmp_path / "full" / MANIFEST).read_text())
    assert len(full["kept_names"]) >= 400  # the seal is far over the 2 KB set aside for it
    cap = (tmp_path / "full" / EVENTS).stat().st_size / 2
    assert _prepare(tmp_path, log, "cut", "--key-file", str(key), "--keep-names", "--max-mb", str(cap / 1024 / 1024)) == 0
    payload = (tmp_path / "cut" / EVENTS).read_bytes()
    assert len(payload) <= cap
    seal, events = read_sealed(payload)
    used = {e[f] for e in events for f in ("tool", "node") if isinstance(e.get(f), str)}
    assert set(seal["kept_names"]) <= used | {"wf", "a"}
    assert len(seal["kept_names"]) < len(full["kept_names"])


def test_a_workflow_with_no_run_that_fits_is_reported(capsys):
    def event(workflow, trace, size):
        return {"workflow": workflow, "trace_id": trace, "pad": "x" * size}

    events = [event("A", "a1", 500), event("B", "b1", 600), event("B", "b2", 10)]
    ages = [(1,), (3,), (2,)]  # B's runs are newer, so B goes first
    kept, t = trim_runs(events, ages, 800)  # b1 (~650 B) fits; a1 (~550 B) then doesn't; b2 (~60 B) does
    assert {e["trace_id"] for e in kept} == {"b1", "b2"}
    assert t["workflows_dropped"] == 1
    from profiler_client.cli import _trimmed_line
    assert "1 workflow(s) had no run that fit and are left out" in _trimmed_line(t, 1)


def test_the_line_gives_both_sizes():
    from profiler_client.cli import _trimmed_line
    t = {"runs_kept": 1200, "runs_total": 3600, "bytes_kept": 287 * 1024 * 1024, "bytes_total": 862 * 1024 * 1024,
         "workflows_dropped": 0}
    assert _trimmed_line(t, 300) == "kept the newest 1,200 of 3,600 runs (287 of 862 MB) to fit --max-mb 300"


def test_nothing_fits_is_refused():
    events = [{"workflow": "A", "trace_id": "a1", "pad": "x" * 500}]
    with pytest.raises(dataset.PrepareError) as exc:
        trim_runs(events, [(1,)], 100)
    assert exc.value.code == "OVER_MAX_MB"


def test_a_cut_dataset_lists_only_the_marked_tools_it_still_has_and_fits(tmp_path):
    """Every run calls a tool of its own that sends something: many marks, and one per run that is left out."""
    log = tmp_path / "many.jsonl"
    log.write_text("".join(json.dumps({"trace_id": f"t{r}", "run_id": f"r{r}", "workflow": "w", "agent": "a", "event_type": kind,
                                       "node": node, "cost": 0.1, "result": "ok", **more}) + "\n"
                           for r in range(200) for kind, node, more in
                           (("llm_call", "plan", {"model": "gpt-5"}),
                            ("tool_call", f"send_{r}", {"tool": {"name": f"send_{r}"}}))), encoding="utf-8")
    key = tmp_path / "key"
    _prepare(tmp_path, log, "full", "--key-file", str(key))
    full = (tmp_path / "full" / EVENTS).read_bytes()
    assert len(read_sealed(full)[0]["changing_tools"]) == 200
    for limit in (len(full) - 1, len(full) // 2):
        out = f"cut{limit}"
        assert _prepare(tmp_path, log, out, "--key-file", str(key), "--max-mb", str(limit / 1024 / 1024)) == 0
        data = (tmp_path / out / EVENTS).read_bytes()
        seal, events = read_sealed(data)
        assert len(data) <= limit and 0 < len(seal["changing_tools"]) < 200
        assert set(seal["changing_tools"]) == {e["tool"]["name"] for e in events if e.get("tool")}
