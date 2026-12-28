"""Prepare to run on the Analyze page: the user's coding agent opens on the task, in a window of its own.

The agents are stand-in programs that write down how they were started, and the terminal is one that runs what it gets."""
import json
import os
import sys
import time
from pathlib import Path

import pytest
from conftest import UNIX_MODES
from test_analyze import KEPT
from test_app import local, openly7, request  # noqa: F401 -- fixtures
from test_connect import home  # noqa: F401 -- a fixture
from test_decisions import _ids, _open

from profiler_client import cli, run_task
from profiler_client.mcp_server import PSEUDONYMS, Report
from profiler_client.report import task_dir

STAND_IN = '''import json, os, sys
from pathlib import Path
out = Path(__file__).with_name("started.json")
out.with_suffix(".tmp").write_text(json.dumps({"args": sys.argv[1:], "cwd": os.getcwd(), "inside": "CLAUDECODE" in os.environ}), encoding="utf-8")
os.replace(out.with_suffix(".tmp"), out)
'''


def _program(path: Path, lines: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(lines, encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def agents(home, tmp_path, monkeypatch):  # noqa: F811
    """Both agents and a terminal. Returns what the agent was started with."""
    stand_in = tmp_path / "stand in.py"
    stand_in.write_text(STAND_IN, encoding="utf-8")
    for name in ("claude", "codex"):
        if os.name == "nt":
            _program(home / ".local" / "bin" / f"{name}.cmd", f'@"{sys.executable}" "{stand_in}" %*\r\n')
        else:
            _program(home / ".local" / "bin" / name, f'#!/bin/sh\nexec "{sys.executable}" "{stand_in}" "$@"\n')
    if os.name != "nt":
        terminal = tmp_path / "terminal"
        _program(terminal, '#!/bin/sh\n[ "$1" = -e ] && shift\nexec /bin/sh "$1"\n')
        monkeypatch.setattr(run_task, "MAC", False)
        monkeypatch.setattr(run_task, "_terminals", lambda: [[str(terminal), "-e"]])
    monkeypatch.setenv("CLAUDECODE", "1")

    def started() -> dict:
        end = time.monotonic() + 20
        while not (found := stand_in.with_name("started.json")).exists():
            assert time.monotonic() < end, "the agent was not started"
            time.sleep(0.05)
        return json.loads(found.read_text(encoding="utf-8"))
    return started


@pytest.mark.parametrize("agent, asks", [("claude", ["--permission-mode", "plan"]),
                                         ("codex", ["--sandbox", "read-only", "--ask-for-approval", "on-request"])])
def test_the_agent_opens_in_the_project_and_can_only_plan(agents, home, agent, asks):  # noqa: F811
    project = home / "my project's code"
    project.mkdir()
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "Ask Dana")
    assert chat.run(report, agent, str(project))["folder"] == str(project)
    seen = agents()
    task = task_dir(report) / "task.md"
    assert Path(seen["cwd"]).samefile(project) and not seen["inside"]
    assert seen["args"] == [*asks, run_task.PROMPT.format(task)]
    assert task.read_text(encoding="utf-8") == chat.task(report)["task"] + "\n"  # what the page showed
    assert "Dana" not in json.dumps(seen["args"])  # others on this computer can read a program's arguments


@UNIX_MODES
def test_the_task_is_the_users_alone_and_forget_deletes_it(agents, home):  # noqa: F811
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "")
    chat.run(report, "codex", str(home))
    assert (task_dir(report) / "task.md").stat().st_mode & 0o777 == 0o600
    assert cli.main(["forget", Report(KEPT, PSEUDONYMS).hashes[0]]) == 0 and not task_dir(report).exists()


def test_taking_back_the_last_decision_deletes_the_task(agents, home):  # noqa: F811
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "")
    chat.run(report, "codex", str(home))
    agents()
    chat.decide(report, _ids()[0], None, None)
    assert not (task_dir(report) / "task.md").exists()


@pytest.mark.parametrize("agent, folder, says", [("rm", "~", "must be one of"), ("codex", "", "choose the project"), ("codex", None, "choose the project"),
                                                 ("codex", "no/such", "no such folder"), ("codex", "\0", "no such folder")])
def test_a_wrong_start_is_refused(agents, agent, folder, says):
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "")
    with pytest.raises(ValueError, match=says):
        chat.run(report, agent, folder)
    assert not task_dir(report).exists()


def test_nothing_runs_without_a_good_finding(agents, home):  # noqa: F811
    chat, report = _open()
    with pytest.raises(ValueError, match="mark a finding as Good"):
        chat.run(report, "codex", str(home))


@pytest.mark.skipif(os.name == "nt", reason="Windows opens the window itself")
def test_a_terminal_that_cant_open_is_said_and_the_next_one_is_tried(agents, home, tmp_path, monkeypatch):  # noqa: F811
    bad = tmp_path / "bad"
    _program(bad, "#!/bin/sh\nexit 1\n")
    [good] = run_task._terminals()
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "")
    monkeypatch.setattr(run_task, "_terminals", lambda: [[str(bad)]])
    with pytest.raises(ValueError, match="no terminal window opened for Codex. Copy the task"):
        chat.run(report, "codex", str(home))
    monkeypatch.setattr(run_task, "_terminals", lambda: [[str(bad)], good])
    assert chat.run(report, "codex", str(home))["opened"] == "Codex"


@pytest.mark.skipif(os.name == "nt" or sys.platform == "darwin", reason="only Linux may have no screen")
def test_without_a_screen_run_is_not_offered(home, monkeypatch):  # noqa: F811
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    assert run_task.offered() == {}


def test_the_folder_list_starts_at_home_and_leaves_hidden_folders_out(home):  # noqa: F811
    (home / ".secret").mkdir()
    (home / "a file").write_text("x", encoding="utf-8")
    (home / "Code").mkdir()
    out = run_task.folders(None)
    assert (out["folder"], out["up"]) == (str(home), str(home.parent)) and [f["name"] for f in out["folders"]] == ["Code", "Downloads"]
    assert run_task.folders(out["folders"][0]["folder"])["folders"] == []


def test_only_the_apps_own_page_can_list_folders_or_run(local):  # noqa: F811
    for action, body in (("folders", {}), ("run", {"agent": "codex", "folder": "/"})):
        assert request(local, "POST", f"/api/llm/{action}", body, cookie=False)[0] == 403
        assert request(local, "POST", f"/api/llm/{action}", body, origin=False)[0] == 403
