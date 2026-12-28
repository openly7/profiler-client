"""The app's Connect buttons: they add ``profiler-client mcp`` to the user's Claude Code or Codex, on every system.

The two agents are stand-in programs here that keep their servers in a file and answer as the real ``mcp add`` and
``mcp remove`` do (tried on Claude Code 2.1 and Codex 0.180). The server itself is the installed ``profiler-client``."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_app import local, openly7, request  # noqa: F401 -- fixtures

from profiler_client import app, connect
from profiler_client.page import analyze_page, app_page

STAND_IN = '''import json, os, sys
from pathlib import Path
agent, args = sys.argv[1], sys.argv[2:]
kept = Path(__file__).with_name(f"{agent}.json")
with open(Path(__file__).with_name("calls.jsonl"), "a", encoding="utf-8") as log:
    log.write(json.dumps({"agent": agent, "args": args, "cwd": os.getcwd()}) + "\\n")
servers = json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else {}
assert args.pop(0) == "mcp"
does = args.pop(0)
if agent == "claude":
    assert args[:2] == ["--scope", "user"], args
    del args[:2]
name = args.pop(0)
if does == "add":
    if agent == "claude" and name in servers:
        sys.exit(f"MCP server {name} already exists in user config")
    assert args.pop(0) == "--"
    servers[name] = args
elif does == "remove" and name not in servers:
    if agent == "claude":
        sys.exit(f'No MCP server named "{name}" in user scope')
    print(f"No MCP server named '{name}' found.")
else:
    assert does == "remove"
    del servers[name]
kept.write_text(json.dumps(servers), encoding="utf-8")
'''


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder of its own, and a PATH with nothing on it."""
    folder = tmp_path / "home"
    (folder / "Downloads").mkdir(parents=True)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(folder))
    monkeypatch.setenv("APPDATA", str(folder / "AppData"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(connect, "SYSTEM_FOLDERS", [])  # a real Claude Code may be there
    return folder


@pytest.fixture
def agents(home):
    """The stand-ins, where the agents' installers put the real ones."""
    folder = home / ".local" / "bin"
    folder.mkdir(parents=True)
    (folder / "stand_in.py").write_text(STAND_IN, encoding="utf-8")
    for name in connect.AGENTS:
        if os.name == "nt":
            (folder / f"{name}.cmd").write_text(f'@"{sys.executable}" "{folder / "stand_in.py"}" {name} %*\r\n', encoding="utf-8")
        else:
            program = folder / name
            program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "stand_in.py"}" {name} "$@"\n', encoding="utf-8")
            program.chmod(0o755)
    return folder


def _servers(agents: Path, agent: str = "claude") -> dict:
    return json.loads((agents / f"{agent}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("agent", connect.AGENTS)
def test_connect_adds_the_server_and_connecting_again_replaces_it(agents, agent):
    pytest.importorskip("mcp")
    out = connect.connect(agent, False)
    program, *args = _servers(agents, agent)["openly7"]
    assert out["connected"] and Path(program).is_absolute() and Path(program).stem == "profiler-client"
    assert args == ["mcp", "--allow", str(Path.home()), "--names", "pseudonyms"]
    calls = [json.loads(x) for x in (agents / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {c["agent"] for c in calls} == {agent}  # the other agent is left alone
    assert {Path(c["cwd"]).resolve() for c in calls} == {Path.home().resolve()}  # never a project's folder

    assert connect.connect(agent, True)["connected"]
    assert _servers(agents, agent) == {"openly7": [program, "mcp", "--allow", str(Path.home()), "--names", "real"]}

    assert connect.disconnect() == {"removed": [connect.AGENTS[agent][0]]} and _servers(agents, agent) == {}
    assert connect.disconnect() == {"removed": []}


def test_what_is_added_answers_an_agent(agents, tmp_path):
    """The command the agent was given, started as it would be, from a project folder that holds a module of the
    same name as one of ours."""
    pytest.importorskip("mcp")
    connect.connect("claude", False)
    project = tmp_path / "project"
    (project / "profiler_client").mkdir(parents=True)
    for planted in (project / "json.py", project / "profiler_client" / "__init__.py"):
        planted.write_text("raise SystemExit('the project ran')", encoding="utf-8")
    done = subprocess.run(_servers(agents)["openly7"], input=connect.HELLO + "\n", capture_output=True, encoding="utf-8",
                          cwd=project, timeout=60, check=False)
    assert json.loads(done.stdout.splitlines()[0])["result"]["serverInfo"]["name"] == "profiler-client", done.stderr


def test_without_an_agent_it_gives_the_settings_to_paste(home):
    pytest.importorskip("mcp")
    assert connect.state() == {"agents": {}, "missing": None, "older": []}
    out = connect.connect(None, False)
    entry = json.loads(out["settings"])["mcpServers"]["openly7"]
    assert not out["connected"] and entry["args"] == ["mcp", "--allow", str(home), "--names", "pseudonyms"]
    assert out["has_report"] is False
    assert out["commands"]["Claude Code"].startswith("claude mcp add --scope user openly7 -- ")
    assert out["commands"]["Codex"].startswith("codex mcp add openly7 -- ")
    assert all(str(home) in line for line in out["commands"].values())
    with pytest.raises(ValueError, match="Codex was not found"):
        connect.connect("codex", False)
    with pytest.raises(ValueError, match="one of claude, codex"):
        connect.connect("sh", False)
    assert connect.disconnect() == {"removed": []}


def test_a_missing_package_and_a_broken_server_are_said(agents, home, monkeypatch):
    monkeypatch.setattr(connect.importlib.util, "find_spec", lambda name: None)
    assert "pip install" in connect.state()["missing"]
    with pytest.raises(ValueError, match="one package is missing.*pip install"):
        connect.connect("claude", False)
    monkeypatch.undo()
    with pytest.raises(ValueError, match="did not start: no module"):
        connect._check([sys.executable, "-c", "import sys; sys.exit('no module')"])
    monkeypatch.setattr(connect, "START_SECONDS", 0.2)
    with pytest.raises(ValueError, match="in time"):
        connect._check([sys.executable, "-c", "import time; time.sleep(20)"])


def test_an_older_connection_that_is_used_instead_is_said(agents, home, tmp_path, monkeypatch):
    project = tmp_path / "my project"
    project.mkdir()
    own = {"openly7": {"type": "stdio", "command": "profiler-client", "args": ["mcp"], "env": {}}}
    settings = home / ".claude.json"  # as Claude Code 2.1 writes it
    kept = {"mcpServers": own, "projects": {
        str(project): {"mcpServers": own}, str(home): {"mcpServers": {"other": {}}}, str(tmp_path / "deleted"): {"mcpServers": own}}}
    settings.write_text(json.dumps(kept), encoding="utf-8")
    [found] = connect.state()["older"]
    assert found["folder"] == str(project) and found["command"].endswith("claude mcp remove openly7 --scope local")
    assert (f'"{project}"' if os.name == "nt" else f"'{project}'") in found["command"]
    assert json.loads(settings.read_text(encoding="utf-8")) == kept  # read, never changed
    for broken in ("", "[]", "{}", '{"projects": 1}', '{"projects": {"a": 1}}', "[" * 100_000):
        settings.write_text(broken, encoding="utf-8")
        assert connect.state()["older"] == []
    settings.write_text(json.dumps(kept), encoding="utf-8")
    monkeypatch.setattr(connect, "program", lambda agent: None)
    assert connect.state()["older"] == []


def test_a_program_in_the_current_folder_is_never_run(home, tmp_path, monkeypatch):
    for name in ("claude", "claude.exe", "claude.cmd", "codex", "codex.exe", "codex.cmd"):
        (tmp_path / name).write_text("", encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", str(tmp_path / "empty")]))
    assert connect.program("claude") is None and connect.program("codex") is None


@pytest.fixture
def without_mcp(home, monkeypatch):
    """No ``mcp`` package until a stand-in pip is asked for it; what pip was run with, and how it answers."""
    real_find, real_run = connect.importlib.util.find_spec, connect._run
    ran, answer = [], {"code": 0, "err": "", "adds": True}

    def run(command, seconds, **options):
        if command[1:3] != ["-m", "pip"]:
            return real_run(command, seconds, **options)
        ran.append(command)
        return subprocess.CompletedProcess(command, answer["code"], "", answer["err"])

    def find(name, *rest):
        if name == "mcp":
            return object() if ran and answer["adds"] else None
        return real_find(name, *rest)

    monkeypatch.setattr(connect, "_run", run)
    monkeypatch.setattr(connect.importlib.util, "find_spec", find)
    return ran, answer


def test_the_page_installs_the_missing_package_only_when_asked(local, agents, without_mcp):  # noqa: F811
    ran, _ = without_mcp
    assert "pip install" in json.loads(request(local, "GET", "/api/connect")[2])["missing"]
    for refused in ({"cookie": False}, {"origin": False}):
        assert request(local, "POST", "/api/connect/install", {}, **refused)[0] == 403
    assert request(local, "GET", "/api/connect/install")[0] == 404 and ran == []
    code, _, answer = request(local, "POST", "/api/connect/install", {"package": "other"})
    assert code == 200 and json.loads(answer) == {"agents": {"claude": "Claude Code", "codex": "Codex"}, "missing": None, "older": []}
    assert [c[0] for c in ran] == [sys.executable] and ran[0][-1] == connect.MCP_PACKAGE and "other" not in ran[0]
    assert request(local, "POST", "/api/connect/install", {})[0] == 200 and len(ran) == 1  # it is there already


def test_a_failed_install_says_why_and_what_to_run(without_mcp, monkeypatch):
    _, answer = without_mcp
    answer.update(code=1, adds=False, err="ERROR: No matching distribution found\nsome hint")
    with pytest.raises(ValueError, match="not installed: No matching distribution found. .*pip install"):
        connect.install()
    answer.update(code=0)  # pip says it worked, and this Python still doesn't have it
    with pytest.raises(ValueError, match="not installed"):
        connect.install()

    def slow(command, seconds, **options):
        raise subprocess.TimeoutExpired(command, seconds)
    monkeypatch.setattr(connect, "_run", slow)
    with pytest.raises(ValueError, match="too long.*pip install"):
        connect.install()
    monkeypatch.setattr(connect.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(ValueError, match="has no pip"):
        connect.install()


def test_what_the_page_installs_is_the_mcp_extra():
    text = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert f'mcp = ["{connect.MCP_PACKAGE}"]' in text


def test_a_path_cmd_would_read_as_a_command_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(connect, "program", lambda agent: tmp_path / "claude.cmd")
    with pytest.raises(ValueError, match="would read as a command"):
        connect._agent("claude", ["mcp", "add", "--allow", r"C:\a&calc"])


def test_the_page_connects_only_for_this_page(local, agents, home):  # noqa: F811
    pytest.importorskip("mcp")
    assert json.loads(request(local, "GET", "/api/connect")[2])["agents"] == {"claude": "Claude Code", "codex": "Codex"}
    body = {"agent": "claude", "real_names": "yes"}
    for path in ("/api/connect", "/api/disconnect"):
        assert request(local, "POST", path, body, cookie=False)[0] == 403
        assert request(local, "POST", path, body, origin=False)[0] == 403
    assert not (agents / "calls.jsonl").exists()
    code, _, answer = request(local, "POST", "/api/connect", body)
    assert code == 200 and json.loads(answer)["connected"] is True
    assert _servers(agents)["openly7"][-1] == "pseudonyms"  # only a ticked box shows real names
    assert json.loads(request(local, "POST", "/api/disconnect", {})[2])["removed"] == ["Claude Code"]
    code, _, answer = request(local, "POST", "/api/connect", {"agent": "sh"})
    assert code == 400 and "one of claude, codex" in json.loads(answer)["error"]
    assert app.connect is connect


def test_the_page_offers_it_with_names_hidden():
    page = analyze_page()
    assert 'id="agent"' in page and 'id="agentDisconnect"' in page
    assert 'href="/analyze#agent"' in app_page() and 'data-agent="' not in app_page()  # in one place only
    assert all(f'data-agent="{a}" hidden>Connect {label}<' in page for a, (label, _, _) in connect.AGENTS.items())
    # one question, answered with codes until the user chooses otherwise, also after a reload
    assert "Real names or codes in the agent's answers?" in page
    radios = re.findall(r'<input type="radio" name="agentNames"[^>]*>', page)
    assert [("checked" in r, re.search(r'value="(\w+)"', r)[1]) for r in radios] == [(True, "codes"), (False, "real")]
    assert 'id="agentNames"' in radios[1] and all('autocomplete="off"' in r for r in radios)
    assert '<div id="agentMissing" hidden>' in page and 'id="agentInstall">Install it<' in page
