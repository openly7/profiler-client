"""Connect ``profiler-client mcp`` to the user's coding agent, for the Connect buttons of ``profiler-client app``.

Claude Code and Codex each keep their own list of MCP servers. A button runs the agent's own command, ``claude mcp add``
or ``codex mcp add``, so this client never edits another program's settings file. The server is added for the user, in
every project, under one name; connecting again replaces it. Any other agent gets the settings to paste.

Nothing here opens a connection. Every program is started from its full path with a list of arguments, never through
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
from .mcp_server import PSEUDONYMS, REAL, Tools

NAME = "openly7"
# each agent: its name, and what its own command takes to add and to remove a server for the user, in every project
AGENTS = {
    "claude": ("Claude Code", ["mcp", "add", "--scope", "user", NAME, "--"], ["mcp", "remove", "--scope", "user", NAME]),
    "codex": ("Codex", ["mcp", "add", NAME, "--"], ["mcp", "remove", NAME]),
}
WINDOWS = os.name == "nt"
SYSTEM_FOLDERS = [] if WINDOWS else [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
MAX_FOLDERS = 10
START_SECONDS = 60  # the server's first start on a slow disk
ADD_SECONDS = 60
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
    if importlib.util.find_spec("mcp"):
        return None
    return _line([sys.executable, "-m", "pip", "install", "mcp>=2,<3"])


def _line(command: list[str]) -> str:
    """``command`` as one line to paste: in Command Prompt on Windows, else in a terminal."""
    return subprocess.list2cmdline([str(c) for c in command]) if WINDOWS else shlex.join(map(str, command))


def _folders(given: object) -> list[Path]:
    if not isinstance(given, list) or not all(isinstance(f, str) for f in given):
        raise ValueError("give the folders as a list")
    folders = []
    for text in dict.fromkeys(f.strip().strip('"') for f in given):
        if not text:
            continue
        folder = Path(text).expanduser()
        if not folder.is_absolute():
            raise ValueError(f"give the whole path of the folder, not {text!r}")
        if not folder.is_dir():
            raise ValueError(f"there is no folder {text}")
        folders.append(folder)
    if not 1 <= len(folders) <= MAX_FOLDERS:
        raise ValueError(f"give 1 to {MAX_FOLDERS} folders, one on each line")
    return folders


def state() -> dict:
    """What the page shows before anything is connected."""
    downloads = Path.home() / "Downloads"  # where the browser puts a report's JSON
    return {"agents": {a: AGENTS[a][0] for a in AGENTS if program(a)}, "missing": missing(), "folder": str(downloads) if downloads.is_dir() else ""}


def connect(agent: object, folders: object, real_names: bool) -> dict:
    """Add the server to ``agent``, or without one say what to paste."""
    if agent is not None and agent not in list(AGENTS):
        raise ValueError(f"the agent must be one of {', '.join(AGENTS)}")
    allow = _folders(folders)
    names = REAL if real_names else PSEUDONYMS
    Tools(allow, names)  # the server's own check of the folders
    if need := missing():
        raise ValueError(f"one package is missing. Run this once in a terminal, then start this app again: {need}")
    server = [str(client()), "mcp", *(a for f in allow for a in ("--allow", str(f))), "--names", names]
    _check(server)
    out = {"connected": False, "folders": [str(f) for f in allow], "names": names,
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
        raise ValueError("a folder's path has a character that Windows would read as a command; choose another folder")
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
