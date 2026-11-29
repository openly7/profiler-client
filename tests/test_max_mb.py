import json
import os

import pytest
from test_check import _log

from profiler_client.cli import main
from profiler_client.dataset import EVENTS, MANIFEST, validate


def _prepare(tmp_path, log, out, *extra):
    return main(["prepare", str(log), "-o", str(tmp_path / out), "--no-name-list", *extra])


def _runs(events):
    runs = {}
    for e in events:
        runs.setdefault(e["run_id"], []).append(e)
    return runs


def test_unset_changes_nothing(tmp_path):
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
    kept, every = _runs(events), _runs(all_events)
    assert len(kept) == t["runs_kept"] and manifest["events"] == len(events)
    for run, evs in kept.items():
        assert evs == every[run]  # whole, unchanged
    order = list(every)  # the log lists runs oldest first
    assert list(kept) == order[-len(kept):]  # the dropped ones are the oldest


def test_the_newer_file_wins(tmp_path):
    old, new = _log(tmp_path, runs=40, name="old.json"), _log(tmp_path, runs=40, name="new.json")
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    key = tmp_path / "key"
    main(["prepare", str(old), str(new), "-o", str(tmp_path / "full"), "--key-file", str(key), "--no-name-list"])
    size = (tmp_path / "full" / EVENTS).stat().st_size
    main(["prepare", str(new), str(old), "-o", str(tmp_path / "cut"), "--key-file", str(key), "--no-name-list",
          "--max-mb", str(size * 0.6 / 1024 / 1024)])
    _, kept = validate(tmp_path / "cut")
    _, new_only = validate(tmp_path / "full")
    assert {e["event_id"] for e in kept} <= {e["event_id"] for e in new_only}
    assert any(e["run_id"] for e in kept)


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
