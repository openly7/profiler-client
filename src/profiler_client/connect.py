"""Connect ``profiler-client mcp`` to the user's coding agent, for the Connect buttons of ``profiler-client app``.

Claude Code and Codex each keep their own list of MCP servers. A button runs the agent's own command, ``claude mcp add``
or ``codex mcp add``, so this client never edits another program's settings file. It reads one, Claude Code's, to say
when a project has an ``openly7`` server of its own, which Claude Code uses there instead of the one added here. The server is added for the user, in
every project, under one name; connecting again replaces it. Any other agent gets the settings to paste.

The server needs the ``mcp`` package, which a plain install of the client leaves out. **Install it** on the page adds it
with this Python's own pip. That download is the only connection made here, and only that button starts it.

Every program is started from its full path with a list of arguments, never through
a shell line, and from the user's home folder, so a project folder can't put its own program or settings in the way.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import sysconfig
from pathlib import Path

from . import __version__
from .mcp_server import PSEUDONYMS, REAL
from .report import last_report_path

NAME = "openly7"
# each agent: its name, and what its own command takes to add and to remove a server for the user, in every project
AGENTS = {
    "claude": ("Claude Code", ["mcp", "add", "--scope", "user", NAME, "--"], ["mcp", "remove", "--scope", "user", NAME]),
    "codex": ("Codex", ["mcp", "add", NAME, "--"], ["mcp", "remove", NAME]),
}
WINDOWS = os.name == "nt"
SYSTEM_FOLDERS = [] if WINDOWS else [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
START_SECONDS = 60  # the server's first start on a slow disk
ADD_SECONDS = 60
MAX_OLDER = 5
MCP_PACKAGE = "mcp>=2,<3"  # as the ``mcp`` extra in pyproject.toml
INSTALL_SECONDS = 300  # a dozen small packages, on a slow line
# cmd.exe reads these inside a .cmd file's arguments, even in quotes
CMD_SPECIAL = set('%&|<>^"!')
HELLO = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "profiler-client", "version": __version__}}})


def _run(command: list[str], seconds: int, **options) -> subprocess.CompletedProcess:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
    return subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=seconds, check=False,
                          cwd=Path.home(), **flags, **options)


def program(agent: str) -> Path | None:
    """The agent's program: on PATH, or where its installers put it. A relative PATH entry is skipped, and on
    Windows the current folder isn't searched, which ``shutil.which`` would do."""
    home = Path.home()
    folders = [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p] + [home / ".local" / "bin", home / ".claude" / "local"]
    if WINDOWS:
        folders += [Path(os.environ["APPDATA"]) / "npm"] if os.environ.get("APPDATA") else []
    folders += SYSTEM_FOLDERS
    for folder in folders:
        if not folder.is_absolute():
            continue
        for name in (f"{agent}.exe", f"{agent}.cmd") if WINDOWS else (agent,):
            found = folder / name
            try:
                if found.is_file() and os.access(found, os.X_OK):
                    return found
            except OSError:  # a PATH folder that can't be read
                continue
    return None


def client() -> Path:
    """The ``profiler-client`` program that is running, by its full path. Not ``python -m``: that would load modules
    from whatever project folder the agent starts it in."""
    name = "profiler-client.exe" if WINDOWS else "profiler-client"
    here = Path(sys.argv[0])
    for found in (here.with_name(name) if here.stem == "profiler-client" else None,
                  Path(sys.executable).with_name(name), Path(sysconfig.get_path("scripts")) / name):
        if found and found.is_file():
            return Path(os.path.abspath(found))
    raise ValueError("the profiler-client program was not found beside this Python; install the client again with pip")


def missing() -> str | None:
    """The command that adds the ``mcp`` package, when it isn't installed."""
    importlib.invalidate_caches()  # it may have been installed after the app started
    if importlib.util.find_spec("mcp"):
        return None
    return _line([sys.executable, "-m", "pip", "install", MCP_PACKAGE])


def install() -> dict:
    """Add the ``mcp`` package to the Python this client runs in, with its pip. What is installed never comes from
    the page."""
    need = missing()
    if need is None:
        return state()
    if importlib.util.find_spec("pip") is None:
        raise ValueError("this Python has no pip; install the client again with its mcp extra, as How it works shows")
    try:
        done = _run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", MCP_PACKAGE],
                    INSTALL_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise ValueError(f"the download took too long. Try again, or run this in a terminal: {need}") from None
    if done.returncode or missing():
        errors = [x for x in done.stderr.splitlines() if x.startswith("ERROR:")]
        why = errors[-1].removeprefix("ERROR:").strip()[:300] if errors else _last(done)
        raise ValueError(f"it was not installed: {why}. To see more, run this in a terminal: {need}")
    return state()


def _line(command: list[str]) -> str:
    """``command`` as one line to paste: in Command Prompt on Windows, else in a terminal."""
    return subprocess.list2cmdline([str(c) for c in command]) if WINDOWS else shlex.join(map(str, command))


def state() -> dict:
    """What the page shows before anything is connected."""
    return {"agents": {a: AGENTS[a][0] for a in AGENTS if program(a)}, "missing": missing(), "older": older()}


def older() -> list[dict]:
    """The projects where Claude Code uses an ``openly7`` server added by hand for that project alone, instead of the
    one added here, each with the line that removes it."""
    if program("claude") is None:
        return []
    settings = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json"
    try:
        projects = json.loads(settings.read_text(encoding="utf-8")).get("projects")
        folders = [f for f, p in projects.items() if NAME in (p.get("mcpServers") or {}) and Path(f).is_dir()]
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):  # not there, or not as known
        return []
    remove = f"claude mcp remove {NAME} --scope local"
    return [{"folder": f, "command": f"cd /d {_line([f])} && {remove}" if WINDOWS else f"cd {_line([f])} && {remove}"}
            for f in folders[:MAX_OLDER]]


def connect(agent: object, real_names: bool) -> dict:
    """Add the server to ``agent``, or without one say what to paste.

    The agent asks about the report the client showed last, so the user gives no path. A question can name another
    file, anywhere in the user's home folder."""
    if agent is not None and agent not in list(AGENTS):
        raise ValueError(f"the agent must be one of {', '.join(AGENTS)}")
    names = REAL if real_names else PSEUDONYMS
    if need := missing():
        raise ValueError(f"one package is missing. Press Install it, or run this in a terminal: {need}")
    server = [str(client()), "mcp", "--allow", str(Path.home()), "--names", names]
    _check(server)
    out = {"connected": False, "has_report": last_report_path().is_file(), "names": names,
           "commands": {label: _line([a, *add, *server]) for a, (label, add, _) in AGENTS.items()},
           "settings": json.dumps({"mcpServers": {NAME: {"command": server[0], "args": server[1:]}}}, indent=2)}
    if agent is None:
        return out
    label, add, remove = AGENTS[agent]
    done = _agent(agent, [*add, *server])
    if done.returncode and "already exists" in done.stdout + done.stderr:  # Codex replaces it by itself
        _agent(agent, remove)
        done = _agent(agent, [*add, *server])
    if done.returncode:
        raise ValueError(f"{label} did not add it: {_last(done)}")
    return {**out, "connected": True}


def disconnect() -> dict:
    """Take the server out of every agent found here. Your files and reports are not touched."""
    removed = []
    for agent, (label, _, remove) in AGENTS.items():
        if program(agent) is None:
            continue
        done = _agent(agent, remove)
        if "No MCP server" in done.stdout + done.stderr:  # it was not there: Claude Code fails, Codex doesn't
            continue
        if done.returncode:
            raise ValueError(f"{label} did not remove it: {_last(done)}")
        removed.append(label)
    return {"removed": removed}


def _agent(agent: str, args: list[str]) -> subprocess.CompletedProcess:
    found, label = program(agent), AGENTS[agent][0]
    if found is None:
        raise ValueError(f"{label} was not found on this computer")
    if found.suffix.lower() == ".cmd" and any(CMD_SPECIAL & set(a) for a in args):
        raise ValueError("your home folder's path has a character that Windows would read as a command; use Set up by hand")
    try:
        return _run([str(found), *args], ADD_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise ValueError(f"{label} did not answer; try again") from None


def _check(server: list[str]) -> None:
    """Start the server as the agent will and see that it answers, so a broken install is said here."""
    try:
        done = _run(server, START_SECONDS, input=HELLO + "\n")
    except subprocess.TimeoutExpired:
        raise ValueError("the server did not answer in time; try again") from None
    if '"serverInfo"' not in done.stdout:
        raise ValueError(f"the server did not start: {_last(done)}")


def _last(done: subprocess.CompletedProcess) -> str:
    lines = [x.strip() for x in (done.stderr + "\n" + done.stdout).splitlines() if x.strip()]
    return lines[-1][:300] if lines else f"it stopped with code {done.returncode}"
