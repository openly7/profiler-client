"""**Prepare to run** on the Analyze page: open the user's Claude Code or Codex on the task, in a window of its own.

The agent starts in the project folder the user picked, in a mode of its own that changes no file before the user's OK:
it finds the code and shows a plan. This client answers none of its questions and reads nothing of what it does. The task is in a file, because a program's arguments can be read by others on the
computer; the agent only gets the file's path. The window is a terminal of the user's: this client starts it and leaves
it alone, so it stays open when the app stops.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .connect import AGENTS, CMD_SPECIAL, WINDOWS, program
from .report import task_dir, write_owner_only

MAC = sys.platform == "darwin"
# what holds each agent to that, whatever the text says or its settings are: Claude Code's plan mode, and a sandbox without
# writing for Codex, which has to ask for each edit then. In its usual workspace-write sandbox it edits without asking
PLAN_ONLY = {"claude": ["--permission-mode", "plan"], "codex": ["--sandbox", "read-only", "--ask-for-approval", "on-request"]}
PROMPT = ("Read the task in {} and prepare it: find the code for each change, go through its checks, and show me a plan with the "
          "exact edits. Change nothing before I say go.")
# Linux terminals, the user's own choice first, and what each takes before the command to run
TERMINALS = {"xdg-terminal-exec": [], "ptyxis": ["--new-window", "--"], "gnome-terminal": ["--"], "kgx": ["--"], "konsole": ["-e"],
             "xfce4-terminal": ["-x"], "mate-terminal": ["-x"], "ghostty": ["-e"], "alacritty": ["-e"], "kitty": [], "foot": [],
             "x-terminal-emulator": ["-e"], "xterm": ["-e"]}
# set when the app itself was started by an agent: Claude Code would refuse to start inside another
INSIDE = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
OPEN_SECONDS = 15  # for a window to open
FAIL_SECONDS = 2  # a program that can't start has stopped by then
MAX_FOLDERS = 500
COPY = "Copy the task instead"
_opened: list[subprocess.Popen] = []  # so a window's process is collected when it ends


def _terminals() -> list[list[str]]:
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return []
    return [[found, *before] for name, before in TERMINALS.items() if (found := shutil.which(name)) and os.path.isabs(found)]


def offered() -> dict[str, str]:
    """The agents Run can open here, by their names. None without a window to open them in."""
    if not (WINDOWS or MAC or _terminals()):
        return {}
    return {a: label for a, (label, _, _) in AGENTS.items() if program(a)}


def folder(given: Any) -> Path:
    """The folder the user means, when it is one."""
    if not isinstance(given, str) or not given.strip():
        raise ValueError("choose the project's folder first")
    try:
        path = Path(given.strip()).expanduser()
        if path.is_absolute() and path.is_dir():
            return Path(os.path.abspath(path))
    except (OSError, ValueError, RuntimeError):  # a path the system can't read
        pass
    raise ValueError("there is no such folder on this computer; give its full path")


def folders(given: Any) -> dict:
    """What the page's folder list shows: ``given``, or the home folder, and the folders in it. Hidden ones are left out."""
    here = folder(given) if given else Path.home()
    try:
        with os.scandir(here) as entries:
            names = [e.name for e in entries if not e.name.startswith(".") and _is_folder(e)]
    except OSError:
        raise ValueError("this folder can't be read") from None
    names.sort(key=str.lower)
    return {"folder": str(here), "up": str(here.parent) if here.parent != here else None,
            "folders": [{"name": n, "folder": str(here / n)} for n in names[:MAX_FOLDERS]], "more": len(names) > MAX_FOLDERS}


def _is_folder(entry: os.DirEntry) -> bool:
    try:
        return entry.is_dir()
    except OSError:
        return False


def run(agent: Any, where: Any, report: str, task: str) -> dict:
    """Open ``agent`` in the folder ``where``, on ``task``. Returns when its window has opened."""
    if agent not in list(AGENTS):
        raise ValueError(f"the agent must be one of {', '.join(AGENTS)}")
    label, found, project = AGENTS[agent][0], program(agent), folder(where)
    if found is None:
        raise ValueError(f"{label} was not found on this computer. {COPY}")
    kept = task_dir(report)
    file = write_owner_only(kept / "task.md", task + "\n")
    # Claude Code asks before it reads this file. With --add-dir it would ask to trust the whole folder instead
    command = [str(found), *PLAN_ONLY[agent], PROMPT.format(file)]
    if WINDOWS:
        _open_windows(command, project, label)
    else:
        _open_unix(command, project, label, kept)
    return {"opened": label, "folder": str(project)}


def _open_windows(command: list[str], project: Path, label: str) -> None:
    if Path(command[0]).suffix.lower() == ".cmd" and any(CMD_SPECIAL & set(a) for a in command):
        raise ValueError(f"your user folder's path has a character that Windows would read as a command. {COPY}")
    env = {k: v for k, v in os.environ.items() if k not in INSIDE}
    window = subprocess.Popen(command, cwd=project, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
    _opened.append(window)
    time.sleep(FAIL_SECONDS)
    if window.poll():
        raise ValueError(f"{label} stopped as soon as it started. {COPY}")


def _open_unix(command: list[str], project: Path, label: str, kept: Path) -> None:
    """Through a small script: a terminal that is already running starts it, without this app's PATH."""
    started = kept / "started"
    started.unlink(missing_ok=True)
    script = write_owner_only(kept / "run.command", "\n".join([
        "#!/bin/sh", f": > {shlex.quote(str(started))}", f"unset {' '.join(INSIDE)}",
        *(f"export {k}={shlex.quote(os.environ[k])}" for k in ("PATH", "CLAUDE_CONFIG_DIR", "CODEX_HOME") if k in os.environ),
        f"cd {shlex.quote(str(project))} && {shlex.join(command)}", "code=$?",
        f"[ $code -eq 0 ] || {{ printf '\\n%s\\n' {shlex.quote(f'{label} stopped with an error. Press Enter to close.')}; read -r _; }}", ""]),
        0o700)
    for terminal in [["/usr/bin/open"]] if MAC else _terminals():
        window = subprocess.Popen([*terminal, str(script)], cwd=project, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, start_new_session=True)  # Ctrl+C in the app's terminal isn't for it
        _opened.append(window)
        end = time.monotonic() + OPEN_SECONDS
        while time.monotonic() < end:
            if started.exists():
                return
            if window.poll():  # it can't: try the next one
                break
            time.sleep(0.05)
        else:  # it may still open, and a second window would run the task twice
            break
    raise ValueError(f"no terminal window opened for {label}. {COPY}")
