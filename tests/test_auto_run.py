"""Approve & run on the Analyze page: Codex works by itself in a copy of the project, and the user keeps or discards it.

Git is the real one. Codex is a stand-in program that does what ``does.json`` says, with the events Codex 0.180 writes
(tried with the real one and a stand-in model). What matters most: the user's own copy isn't touched, nothing runs when
the limits can't be confirmed, and nothing is committed before the user keeps it."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_app import local, openly7, request  # noqa: F401 -- fixtures
from test_connect import home  # noqa: F401 -- a fixture
from test_decisions import _ids, _open

from profiler_client import auto_run
from profiler_client.analyze import Analyze
from profiler_client.decisions import INTRO, INTRO_ALONE
from profiler_client.page import analyze_page

STAND_IN = '''import json, os, subprocess, sys, time
from pathlib import Path
here = Path(__file__).parent
does = json.loads((here / "does.json").read_text(encoding="utf-8"))
args = sys.argv[1:]
for s in (sys.stdin, sys.stdout):
    s.reconfigure(encoding="utf-8")
with open(here / "ran.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({"args": args, "inside": "CLAUDECODE" in os.environ}) + "\\n")
if args[0] == "app-server":
    for line in sys.stdin:
        m = json.loads(line)
        result = {"account/read": {"account": does.get("account", {"type": "chatgpt"}), "requiresOpenaiAuth": True},
                  "config/read": {"config": does.get("config", {})}}.get(m.get("method"), {})
        if "id" in m:
            print(json.dumps({"id": m["id"], "result": result}), flush=True)
elif args[0] == "sandbox":
    if does.get("no_limits"):
        sys.exit(subprocess.run(args[args.index("--") + 1:]).returncode)
    print(json.dumps(does.get("probe", {"inside": True, "outside": [], "network": False})))
else:
    (here / "prompt.txt").write_text(sys.stdin.read(), encoding="utf-8")
    if does.get("silent"):
        sys.exit(2)
    def item(kind, status="completed", event="item.completed", **more):
        print(json.dumps({"type": event, "item": {"id": more.pop("id", "i1"), "type": kind, "status": status, **more}}), flush=True)
    print(json.dumps({"type": "turn.started"}), flush=True)
    item("command_execution", "in_progress", "item.started", command="/bin/bash -lc 'grep -rn ask_llm .'", exit_code=None)
    item("command_execution", command="/bin/bash -lc 'grep -rn ask_llm .'", exit_code=0)
    for name, text in does.get("write", {}).items():
        Path(name).unlink(missing_ok=True)  # Windows won't write over a hidden file, as git makes .git there
        Path(name).write_text(text, encoding="utf-8", newline="")
        item("file_change", id="i2", changes=[{"path": str(Path.cwd() / name), "kind": "update"}])
    if does.get("hang"):
        time.sleep(60)
    if does.get("error"):
        print(json.dumps({"type": "turn.failed", "error": {"message": does["error"]}}), flush=True)
        sys.exit(1)
    item("agent_message", id="i3", text=json.dumps(does.get("answer", {})))
    print(json.dumps({"type": "turn.completed"}), flush=True)
'''

GIT = shutil.which("git")


def _git(project: Path, *args: str) -> str:
    return subprocess.run([GIT, "-C", str(project), "-c", "user.name=Dana", "-c", "user.email=dana@example.com", *args],
                          check=True, capture_output=True, encoding="utf-8").stdout


@pytest.fixture
def codex(home, tmp_path, monkeypatch):  # noqa: F811
    """A Codex that does what it is told. Returns the function that tells it."""
    at = tmp_path / "stand in"
    at.mkdir()
    (at / "codex.py").write_text(STAND_IN, encoding="utf-8")
    program = home / ".local" / "bin" / ("codex.cmd" if os.name == "nt" else "codex")
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(f'@"{sys.executable}" "{at / "codex.py"}" %*\r\n' if os.name == "nt"
                       else f'#!/bin/sh\nexec "{sys.executable}" "{at / "codex.py"}" "$@"\n', encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("PATH", os.pathsep.join([str(program.parent), str(Path(GIT).parent)]))

    def does(**what) -> Path:
        (at / "does.json").write_text(json.dumps(what), encoding="utf-8")
        return at
    does()
    return does


@pytest.fixture
def project(home):  # noqa: F811
    at = home / "my project"
    at.mkdir()
    _git(at, "init", "-q")
    (at / "agent.py").write_text("def decide(): return ask_llm()\n", encoding="utf-8", newline="")
    _git(at, "add", "."), _git(at, "commit", "-qm", "first")
    return at


def _start(project: Path) -> tuple[Analyze, str]:
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "Ask Dana")
    assert chat.approve(report, str(project))["state"] == "working"
    return chat, report


def _ended(chat: Analyze) -> dict:
    end = time.monotonic() + 60
    while (run := chat.state()["auto"])["state"] == "working":
        assert time.monotonic() < end, "the run did not end"
        time.sleep(0.05)
    return run


def _untouched(project: Path) -> bool:
    return _git(project, "status", "--porcelain") == "" and "ask_llm" in (project / "agent.py").read_text(encoding="utf-8")


def _nothing_left(project: Path) -> bool:
    runs = auto_run.runs_dir()
    return "openly7/" not in _git(project, "branch") and len(_git(project, "worktree", "list").splitlines()) == 1 and not (runs.exists() and any(runs.iterdir()))


CHANGED = {"agent.py": "def decide(): return 'rule'\n", "new é.py": "x = 1\n"}


def test_codex_works_in_a_copy_and_the_user_keeps_the_changes(codex, project):
    first = _ids()[0]
    at = codex(write=CHANGED, config={"model": "gpt-x", "model_reasoning_effort": "high"}, answer={
        "note": "Look at decide().", "fixes": [{"finding": f"[{first}]", "done": True, "what": "decide() follows the rule.", "checks": "The tests pass."}]})
    chat, _ = _start(project)
    run = _ended(chat)
    assert run["state"] == "done" and not run["error"] and run["note"] == "Look at decide()."
    assert [(s["kind"], s["text"], s["ok"]) for s in run["steps"]][:2] == [("ran", "grep -rn ask_llm .", True), ("edited", "new é.py", True)]
    assert [(f["id"], f["done"], f["checks"]) for f in run["fixes"]] == [(first, True, "The tests pass.")] and run["fixes"][0]["title"]
    assert run["files"] == [{"path": "agent.py", "added": 1, "removed": 1}, {"path": "new é.py", "added": 1, "removed": 0}]
    assert "-def decide(): return ask_llm()" in run["diff"] and "+def decide(): return 'rule'" in run["diff"]
    assert _untouched(project) and _git(project, "rev-parse", run["branch"]) == _git(project, "rev-parse", "HEAD")  # nothing is committed yet

    out = chat.auto.keep(run["id"])
    assert out["kept"] == run["branch"] and out["merge"] == f"git merge {run['branch']}" and chat.state()["auto"] is None
    assert _untouched(project) and _git(project, "show", f"{run['branch']}:agent.py") == CHANGED["agent.py"]
    assert first in _git(project, "log", "-1", "--format=%B", run["branch"])
    assert len(_git(project, "worktree", "list").splitlines()) == 1 and not any(auto_run.runs_dir().iterdir())
    _git(project, "merge", "-q", run["branch"])  # what the page tells the user to run
    assert "'rule'" in (project / "agent.py").read_text(encoding="utf-8")

    ran = [json.loads(line) for line in (at / "ran.jsonl").read_text(encoding="utf-8").splitlines()]
    args = ran[-1]["args"]
    assert [r["args"][0] for r in ran] == ["app-server", "sandbox", "exec"] and not ran[-1]["inside"]
    for pair in (["--sandbox", "workspace-write"], ["-c", "approval_policy=never"], ["-c", "sandbox_workspace_write.network_access=false"],
                 ["--web-search", "disabled"], ["--disable", "hooks"], ["--disable", "apps"], ["-m", "gpt-x"], ["-c", "model_reasoning_effort=high"]):
        assert any(args[i:i + 2] == pair for i in range(len(args))), pair
    assert {"--ignore-user-config", "--ignore-rules", "--ephemeral"} <= set(args)
    prompt = (at / "prompt.txt").read_text(encoding="utf-8")
    assert INTRO_ALONE in prompt and INTRO not in prompt and "Ask Dana" in prompt and "Dana" not in json.dumps(args)


def test_discard_deletes_the_copy_and_its_branch(codex, project):
    codex(write=CHANGED)
    chat, report = _start(project)
    run = _ended(chat)
    assert [f["done"] for f in run["fixes"]] == [None]  # Codex didn't say: the page must not call it done
    with pytest.raises(ValueError, match="keep or discard"):
        chat.approve(report, str(project))
    with pytest.raises(ValueError, match="no longer here"):
        chat.auto.discard("another")
    chat.auto.discard(run["id"])
    assert _untouched(project) and _nothing_left(project) and chat.state()["auto"] is None


@pytest.mark.parametrize("probe", [{"inside": True, "outside": ["x"], "network": False}, {"inside": True, "outside": [], "network": True},
                                   {"inside": False, "outside": [], "network": False}, "not what the probe says"])
def test_nothing_runs_when_a_limit_cant_be_confirmed(codex, project, probe):
    at = codex(probe=probe)
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", None)
    with pytest.raises(ValueError, match="could not be confirmed"):
        chat.approve(report, str(project))
    assert not (at / "prompt.txt").exists() and _untouched(project) and _nothing_left(project)


def test_the_probe_notices_a_codex_that_limits_nothing(codex, project):
    at = codex(no_limits=True)
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", None)
    with pytest.raises(ValueError, match="could not be confirmed"):
        chat.approve(report, str(project))
    assert not (at / "prompt.txt").exists() and _untouched(project) and _nothing_left(project)


def test_what_a_run_refuses_before_it_copies_anything(codex, project, home):  # noqa: F811
    chat, report = _open()
    with pytest.raises(ValueError):  # nothing is marked Good
        chat.approve(report, str(project))
    chat.decide(report, _ids()[0], "good", None)
    plain = home / "plain"
    plain.mkdir()
    with pytest.raises(ValueError, match="not in a git project"):
        chat.approve(report, str(plain))
    codex(account=None)
    with pytest.raises(ValueError, match="sign"):
        chat.approve(report, str(project))
    for config in ({"model_provider": "ours"}, {"openai_base_url": "https://llm.example.com"}):
        codex(config=config)
        with pytest.raises(ValueError, match="provider of its own"):
            chat.approve(report, str(project))
    codex()
    (project / "agent.py").write_text("mine\n", encoding="utf-8")
    with pytest.raises(ValueError, match="aren't committed"):
        chat.approve(report, str(project))
    assert (project / "agent.py").read_text(encoding="utf-8") == "mine\n" and _nothing_left(project)


def test_a_run_can_be_stopped_and_what_it_changed_is_shown(codex, project):
    codex(write=CHANGED, hang=True)
    chat, _ = _start(project)
    end = time.monotonic() + 30
    while len(chat.state()["auto"]["steps"]) < 2:
        assert time.monotonic() < end
        time.sleep(0.05)
    with pytest.raises(ValueError, match="still working"):
        chat.auto.keep(chat.state()["auto"]["id"])
    chat.auto.close()
    run = chat.state()["auto"]
    assert run["state"] == "stopped" and run["files"]
    again = Analyze()  # the app is started again
    assert again.state()["auto"]["files"] == run["files"]
    again.auto.discard(run["id"])
    assert _untouched(project) and _nothing_left(project)


def test_a_run_whose_app_was_killed_is_found_and_one_of_another_app_is_left_alone(codex, project):
    codex(write=CHANGED)
    chat, _ = _start(project)
    run = _ended(chat)
    record = auto_run.runs_dir() / run["id"] / "run.json"
    record.write_text(json.dumps({**run, "state": "working", "files": [], "diff": "", "fixes": []}), encoding="utf-8")
    assert Analyze().state()["auto"] is None  # touched just now: another app is at it
    old = time.time() - 600
    os.utime(record, (old, old))
    found = Analyze().state()["auto"]
    assert found["state"] == "stopped" and found["files"] == run["files"] and found["fixes"][0]["done"] is None


def test_errors_of_codex_are_said(codex, project):
    codex(error="usage limit reached")
    chat, _ = _start(project)
    run = _ended(chat)
    assert run["state"] == "failed" and "usage limit reached" in run["error"] and not run["files"]
    with pytest.raises(ValueError, match="no changes"):
        chat.auto.keep(run["id"])
    chat.auto.discard(run["id"])
    codex(silent=True)  # as a Codex that doesn't know one of the options
    chat, _ = _start(project)
    run = _ended(chat)
    assert run["state"] == "failed" and "Update Codex" in run["error"]
    chat.auto.discard(run["id"])
    assert _nothing_left(project)


def test_changes_made_after_they_were_shown_are_not_kept_unseen(codex, project):
    codex(write=CHANGED)
    chat, _ = _start(project)
    run = _ended(chat)
    copy = auto_run.runs_dir() / run["id"] / "project"
    (copy / "agent.py").write_text("something else\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not the ones shown"):
        chat.auto.keep(run["id"])
    assert "+something else" in chat.state()["auto"]["diff"]
    chat.auto.keep(run["id"])
    assert _git(project, "show", f"{run['branch']}:agent.py") == "something else\n"


def test_the_copys_own_git_file_is_not_trusted(codex, project, home):  # noqa: F811
    codex(write={**CHANGED, ".git": "gitdir: /nowhere\n"})
    chat, _ = _start(project)
    run = _ended(chat)
    assert run["state"] == "done" and [f["path"] for f in run["files"]] == ["agent.py", "new é.py"]
    chat.auto.discard(run["id"])
    assert _untouched(project) and _nothing_left(project)


def test_the_projects_hooks_dont_run(codex, project):
    for name in ("post-checkout", "pre-commit", "post-commit", "commit-msg"):
        hook = project / ".git" / "hooks" / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch '{(project.parent / 'hook-ran').as_posix()}'\nexit 1\n", encoding="utf-8", newline="")
        hook.chmod(0o755)
    codex(write=CHANGED)
    chat, _ = _start(project)
    chat.auto.keep(_ended(chat)["id"])
    assert not (project.parent / "hook-ran").exists()


def test_a_folder_inside_the_project_is_named_in_the_prompt(codex, project):
    (project / "agents").mkdir()
    (project / "agents" / "a.py").write_text("a = 1\n", encoding="utf-8")
    _git(project, "add", "."), _git(project, "commit", "-qm", "second")
    at = codex()
    chat, _ = _start(project / "agents")
    run = _ended(chat)
    assert "The code is in agents of it." in (at / "prompt.txt").read_text(encoding="utf-8") and Path(run["repo"]).samefile(project)
    chat.auto.discard(run["id"])


def test_the_page_says_what_codex_reads_beside_the_button():
    box = analyze_page().split('id="canAuto"')[1].split("</div>\n    <div")[0]
    assert "goes to its model at OpenAI" in box and "files outside this project" in box


def test_the_page_starts_and_ends_a_run(codex, project, local):  # noqa: F811
    codex(write=CHANGED)
    _, report = _open()

    def post(action, **body):
        return json.loads(request(local, "POST", f"/api/llm/{action}", body)[2])
    post("decide", report=report, finding=_ids()[0], choice="good")
    run = post("approve", report=report, folder=str(project))["auto"]
    while run["state"] == "working":
        run = post("auto")["auto"]
    assert run["files"] and post("keep", run=run["id"])["kept"] == run["branch"]
    assert post("auto") == {"auto": None}
