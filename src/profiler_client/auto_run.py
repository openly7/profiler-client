"""**Approve & run** on the Analyze page: the user's Codex makes the changes of the task by itself, and the user keeps
or discards them.

Nobody answers questions during the run, so what Codex can't do is not left to the text it gets:

- It works in a copy of the project (a git worktree) on a new branch. The user's own folder is not touched, and a project
  with changes that aren't committed is refused, because the copy wouldn't have them.
- The programs it runs are in Codex's own sandbox. They can write in the copy and in temporary folders, not in git's
  folder, so they can't commit, merge or push, and they have no network. It can't ask for more. The user's Codex settings,
  MCP servers, apps, hooks and rules are left out, because those could reach further.
- Before each run a small program tries those things in that sandbox on this computer (``PROBE``). If one of them works,
  nothing is run.

This client alone runs git: it makes the branch, shows the difference, and on Keep commits it there. It never merges or
pushes. Whether a change is right, and whether Codex really checked it, only the user can tell: the page says so.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import connect
from .codex_chat import CodexChat, end_with_children
from .llm import LlmError, _dict
from .report import decisions_dir, write_owner_only
from .run_task import INSIDE, folder

GIT_SECONDS = 120
PROBE_SECONDS = 60
RUN_SECONDS = 3600
BEAT_SECONDS = 20
MAX_STEPS = 300
MAX_DIFF = 200_000
MAX_TEXT = 2000
PREPARE = "Use Prepare to run instead"
LIMITS = ["-c", "sandbox_workspace_write.network_access=false", "-c", "sandbox_workspace_write.writable_roots=[]"]
# what a Codex can use that its sandbox doesn't hold
LEFT_OUT = ("apps", "plugins", "hooks", "computer_use", "browser_use")
OLD_CODEX = f"this Codex can't be started with the limits this needs, so nothing was run. Update Codex, or {PREPARE[0].lower()}{PREPARE[1:]}"
NO_LIMITS = f"Codex's limits could not be confirmed on this computer, so nothing was run. {PREPARE}"
CLOSED = "The app was stopped during this run."
# run in the sandbox, with: a file in the copy, files outside of it, and the port this client listens on
PROBE = '''import json, socket, sys
from pathlib import Path
def works(what):
    try:
        what()
        return True
    except OSError:
        return False
inside, port, *outside = sys.argv[1:]
print(json.dumps({"inside": works(lambda: Path(inside).write_text("x")), "outside": [f for f in outside if works(lambda: Path(f).write_text("x"))],
                  "network": works(lambda: socket.create_connection(("127.0.0.1", int(port)), 3).close())}))
'''
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["fixes", "note"], "properties": {
    "note": {"type": "string"},
    "fixes": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["finding", "done", "what", "checks"],
                                         "properties": {"finding": {"type": "string"}, "done": {"type": "boolean"},
                                                        "what": {"type": "string"}, "checks": {"type": "string"}}}}}}
RULES = """You work alone here: nobody can answer a question or approve anything during this run. This folder is a copy of the project, on a git branch made for this.{where} The user looks at your changes afterwards and keeps or discards them.

- Make one change at a time, as small as it can be, and nothing the task doesn't ask for.
- Do the checks each change names, and the project's own tests that cover it. If a check fails, or you can't find the code for sure, undo that change and leave it out.
- If a check can't be done here, such as a replay when there are no recorded calls, say that. Never report a check you didn't do.
- Don't commit, and don't work around a command that is refused.
- Answer at the end with every finding of the task by its id: done or not, what you changed or why you left it out, and which checks you did with their results, in plain words. Put what the user should look at in note.

The task:

"""


class Git:
    """Git in the user's project. Its hooks and helpers don't run: only the user's own commands should start those."""

    def __init__(self, at: Path) -> None:
        found = shutil.which("git")
        if not found or not os.path.isabs(found):
            raise ValueError(f"git was not found on this computer. {PREPARE}")
        self._start = [found, "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", "-C", str(at)]

    def __call__(self, *args: str, refused: str = "git refused") -> str:
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if connect.WINDOWS else {}
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        try:
            done = subprocess.run([*self._start, *args], capture_output=True, encoding="utf-8", errors="replace", check=False,
                                  timeout=GIT_SECONDS, stdin=subprocess.DEVNULL, env=env, **flags)
        except subprocess.TimeoutExpired:
            raise ValueError("git did not finish in time") from None
        if done.returncode:
            raise ValueError(f"{refused}: {' '.join(done.stderr.split())[:300]}")
        return done.stdout


def runs_dir() -> Path:
    return decisions_dir().parent / "runs"


def offered() -> bool:
    return connect.program("codex") is not None and shutil.which("git") is not None


class AutoRun:
    """One run at a time: the next one waits until the user kept or discarded the last."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._starting = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._watching: threading.Thread | None = None
        self._run: dict | None = None

    # --- what is kept on disk, so a run isn't lost when the app stops ---
    def _left(self) -> dict | None:
        """The run of an earlier app that nobody kept or discarded. Not one that another app is at right now."""
        for record in sorted(runs_dir().glob("*/run.json"), reverse=True):
            try:
                run = json.loads(record.read_text(encoding="utf-8"))
                good = all(isinstance(run[k], str) for k in ("id", "repo", "branch", "base", "state", "report")) and run["id"] == record.parent.name
                if not good or not (record.parent / "project").is_dir():
                    continue
                if run["state"] == "working":
                    if time.time() - record.stat().st_mtime < 3 * BEAT_SECONDS:
                        continue
                    run["state"], run["error"] = "stopped", CLOSED
                    self._answer(run, "")
                    self._try_look(run)
                    self._keep_record(run)
                return run
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                continue
        return None

    def _keep_record(self, run: dict) -> None:
        write_owner_only(runs_dir() / run["id"] / "run.json", json.dumps(run))

    def shown(self) -> dict | None:
        with self._lock:
            if self._run is None:
                self._run = self._left()
            return json.loads(json.dumps(self._run)) if self._run else None

    # --- the run ---
    def start(self, where: Any, report: str, task: str, findings: list[dict]) -> dict:
        """Check everything, make the copy and set Codex to work. Returns once it is working."""
        if not self._starting.acquire(blocking=False):
            raise ValueError("a run is already starting")
        try:
            with self._lock:
                if self.shown():
                    raise ValueError("keep or discard the changes of the last run first")
            program = connect.program("codex")
            if program is None:
                raise ValueError("Codex was not found on this computer")
            repo, inside, base = _project(folder(where))
            model = _model(program)
            run = {"id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3), "repo": str(repo), "report": report, "base": base,
                   "state": "working", "steps": [], "findings": findings, "fixes": [], "note": "", "files": [], "diff": "",
                   "cut": False, "tree": "", "error": ""}
            run["branch"] = f"openly7/fixes-{run['id']}"
            kept = runs_dir() / run["id"]
            runs_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
            kept.mkdir(mode=0o700)
            try:
                Git(repo)("worktree", "add", "-b", run["branch"], str(kept / "project"), base, refused="git could not copy the project")
                _probe(program, kept, repo)
                where = f" The code is in {inside} of it." if inside else ""
                process = self._codex(program, model, kept, RULES.format(where=where) + task)
            except BaseException:
                self._remove(run)
                raise
            with self._lock:
                self._run, self._process = run, process
                self._keep_record(run)
                self._watching = threading.Thread(target=self._follow, args=(run, process), daemon=True)
                self._watching.start()
            return self.shown()
        finally:
            self._starting.release()

    def _codex(self, program: Path, model: list[str], kept: Path, prompt: str) -> subprocess.Popen:
        schema = write_owner_only(kept / "answer.json", json.dumps(SCHEMA))
        command = [str(program), "exec", "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--sandbox", "workspace-write",
                   "-c", "approval_policy=never", *LIMITS, "--web-search", "disabled",
                   *(x for name in LEFT_OUT for x in ("--disable", name)), *model, "--output-schema", str(schema), "-C", str(kept / "project"), "-"]
        _plain(program, command)
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if connect.WINDOWS else {"start_new_session": True}
        process = subprocess.Popen(command, cwd=kept / "project", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   encoding="utf-8", errors="replace", env=_environment(), **flags)
        try:
            process.stdin.write(prompt)
            process.stdin.close()
        except OSError:  # it ended at once: _follow says so
            pass
        return process

    def _follow(self, run: dict, process: subprocess.Popen) -> None:
        """Show what Codex does as it does it, then look at what changed."""
        late = threading.Timer(RUN_SECONDS, self.stop, ["It took more than an hour, so it was stopped."])
        late.daemon = True
        late.start()
        threading.Thread(target=self._beat, args=(run, process), daemon=True).start()
        said, seen, error = "", False, ""
        for line in process.stdout:
            try:
                event = _dict(json.loads(line))
            except (ValueError, RecursionError):
                continue
            seen = True
            with self._lock:
                said = self._step(run, event) or said
            if event.get("type") in ("error", "turn.failed"):
                error = str(_dict(event.get("error")).get("message") or event.get("message") or "")
            elif event.get("type") == "turn.completed":
                error = ""  # it had only to try again
        process.wait()
        late.cancel()
        with self._lock:
            if run["state"] == "working":
                run["state"] = "done"
                if not seen:
                    run["state"], run["error"] = "failed", OLD_CODEX[0].upper() + OLD_CODEX[1:]
                elif error or process.returncode:
                    run["state"], run["error"] = "failed", f"Codex stopped with an error: {' '.join(error.split())[:300] or 'it gave none'}"
            for step in run["steps"]:
                step["ok"] = bool(step["ok"])
            self._answer(run, said)
            self._try_look(run)
            self._process = None
            self._keep_record(run)

    @staticmethod
    def _beat(run: dict, process: subprocess.Popen) -> None:
        """Tell another app on this computer that this run is still going."""
        while process.poll() is None:
            try:
                os.utime(runs_dir() / run["id"] / "run.json")
            except OSError:
                pass
            time.sleep(BEAT_SECONDS)

    @staticmethod
    def _step(run: dict, event: dict) -> str:
        """Add one event to the steps on the page. Returns the text when Codex said something."""
        item, steps = _dict(event.get("item")), run["steps"]
        kind, number = item.get("type"), item.get("id")
        if event.get("type") not in ("item.started", "item.updated", "item.completed"):
            return ""
        over = event["type"] == "item.completed"
        if kind == "agent_message":
            text = str(item.get("text") or "")
            if over and not text.lstrip().startswith("{") and len(steps) < MAX_STEPS:
                steps.append({"id": number, "kind": "said", "text": text[:MAX_TEXT], "ok": True})
            return text
        if kind == "command_execution":
            text, ok = _command(str(item.get("command") or "")), item.get("exit_code") == 0
        elif kind == "file_change":
            project = str(runs_dir() / run["id"] / "project")
            changed = [str(_dict(c).get("path") or "") for c in item.get("changes") or []]
            text, ok = ", ".join(c.removeprefix(project).lstrip("/\\") for c in changed), item.get("status") == "completed"
        else:
            return ""
        step = next((s for s in steps if s["id"] == number), None)
        if step is None and len(steps) < MAX_STEPS:
            steps.append(step := {"id": number, "kind": "ran" if kind == "command_execution" else "edited", "text": "", "ok": None})
        if step:
            step.update(text=text[:MAX_TEXT], ok=ok if over else None)
        return ""

    @staticmethod
    def _answer(run: dict, said: str) -> None:
        """What Codex says of each finding. A finding it doesn't name is said to be so."""
        try:
            answer = _dict(json.loads(said))
        except (ValueError, RecursionError):
            answer = {}
        told = {str(_dict(f).get("finding")).strip("[] "): _dict(f) for f in answer.get("fixes") or []} if isinstance(answer.get("fixes"), list) else {}
        run["fixes"] = [{**f, "done": told[f["id"]].get("done") is True if f["id"] in told else None,
                         **{k: str(told.get(f["id"], {}).get(k) or "")[:MAX_TEXT] for k in ("what", "checks")}} for f in run["findings"]]
        run["note"] = str(answer.get("note") or "")[:MAX_TEXT]

    @staticmethod
    def _at(run: dict) -> Git:
        """Git on the copy, by the paths this client made it with: not by the .git file in it, which is among the files
        that Codex worked on."""
        copy = runs_dir() / run["id"] / "project"
        known = Git(Path(run["repo"]))("worktree", "list", "--porcelain")
        if not any(line.startswith("branch ") and line.endswith("/" + run["branch"]) for line in known.splitlines()):
            raise ValueError("git no longer knows this copy of the project")
        common = Path(Git(Path(run["repo"]))("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        for folder_ in (common / "worktrees").iterdir():
            try:
                if Path((folder_ / "gitdir").read_text(encoding="utf-8").strip()).parent.samefile(copy):
                    git = Git(copy)
                    git._start += ["--git-dir", str(folder_), "--work-tree", str(copy)]
                    return git
            except OSError:
                continue
        raise ValueError("git no longer knows this copy of the project")

    def _try_look(self, run: dict) -> None:
        try:
            self._look(run)
        except (ValueError, OSError) as exc:
            run["state"], run["error"] = "failed", f"The changes can't be shown: {exc}"

    def _look(self, run: dict) -> None:
        git = self._at(run)
        git("add", "--all")
        run["tree"] = git("write-tree").strip()
        numbers = git("diff", "--cached", "--numstat", "-z", "--no-renames", run["base"])
        run["files"] = [{"path": path, "added": None if added == "-" else int(added), "removed": None if gone == "-" else int(gone)}
                        for added, gone, path in (row.split("\t", 2) for row in numbers.split("\0") if row)]
        diff = git("diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", run["base"])
        run["diff"], run["cut"] = diff[:MAX_DIFF], len(diff) > MAX_DIFF

    # --- what the user does with it ---
    def stop(self, why: str = "You stopped it.") -> dict | None:
        with self._lock:
            process, run = self._process, self._run
            if process and run and run["state"] == "working":
                run["state"], run["error"] = "stopped", why
        if process:
            end_with_children(process)
        return self.shown()

    def close(self) -> None:
        """The app is stopping: end Codex, and leave what it did for the next app to show."""
        self.stop(CLOSED)
        if self._watching:
            self._watching.join(10)

    def _over(self, given: Any) -> dict:
        """The run the page is about, when it has ended."""
        if not self._run or given != self._run["id"]:
            raise ValueError("this run is no longer here. Reload this page")
        if self._process:
            raise ValueError("Codex is still working; stop it first")
        return self._run

    def keep(self, given: Any) -> dict:
        """Commit the changes to their branch and delete the copy. The user merges the branch, or not."""
        with self._lock:
            run = self._over(given)
            shown = run["tree"]
            self._look(run)
            if run["tree"] != shown:  # someone worked in the copy since
                self._keep_record(run)
                raise ValueError("the changes are not the ones shown any more. Look at them again, then keep or discard them")
            if not run["files"]:
                raise ValueError("there are no changes to keep")
            git = self._at(run)
            done = [f"- {f['title']} ({f['id']}): {' '.join(f['what'].split())}" for f in run["fixes"] if f["done"]]
            try:
                git("config", "user.email")
                who = []
            except ValueError:  # git has no name to commit with here
                who = ["-c", "user.name=Openly7 profiler-client", "-c", "user.email=profiler-client@localhost"]
            git(*who, "-c", "commit.gpgSign=false", "commit", "--no-verify", "-m", "Changes from an Openly7 report, made by Codex", "-m", "\n".join(done) or "-")
            self._remove(run, branch=False)
            self._run = None
            return {"kept": run["branch"], "folder": run["repo"], "merge": f"git merge {run['branch']}"}

    def discard(self, given: Any) -> dict:
        with self._lock:
            self._remove(self._over(given))
            self._run = None
            return {"discarded": True}

    @staticmethod
    def _remove(run: dict, branch: bool = True) -> None:
        """Delete the copy that this client made, and its branch."""
        kept, git = runs_dir() / run["id"], None
        if Path(run["repo"]).is_dir():
            git = Git(Path(run["repo"]))
            try:
                git("worktree", "remove", "--force", "--force", str(kept / "project"))
            except ValueError:  # it wasn't made, or a file in it is open
                pass
        shutil.rmtree(kept, ignore_errors=True)
        if (kept / "project").exists():
            raise ValueError("the copy could not be deleted: a file in it is open in another program. Close it and try again")
        if git:
            git("worktree", "prune")
            if branch and git("branch", "--list", run["branch"]).strip():
                git("branch", "-D", run["branch"])


def _project(given: Path) -> tuple[Path, str, str]:
    """The git project a folder is in, the folder's place in it, and the commit it is on."""
    git = Git(given)
    try:
        repo = Path(git("rev-parse", "--show-toplevel").rstrip("\r\n"))
        inside = git("rev-parse", "--show-prefix").rstrip("\r\n").rstrip("/")
        base = git("rev-parse", "--verify", "HEAD^{commit}").strip()
    except ValueError:
        raise ValueError(f"this folder is not in a git project with a commit, and the changes need a branch of their own. {PREPARE}") from None
    if Git(repo)("status", "--porcelain").strip():
        raise ValueError("this project has changes that aren't committed, and Codex would work without them. Commit or stash them, then try again")
    return repo, inside, base


def _model(program: Path) -> list[str]:
    """The model the user's Codex is set to. The rest of its settings stay out of the run. A Codex that is set to another
    provider is refused: without that setting, the code would go to OpenAI instead."""
    try:
        codex = CodexChat(program)
    except OSError as exc:
        raise ValueError(f"Codex could not be started: {exc.strerror or 'the system refused'}") from None
    try:
        codex.open()
        settings = _dict(codex._request("config/read", {"includeLayers": False}).get("config"))
    except LlmError as exc:
        raise ValueError(str(exc)) from None
    finally:
        codex.close()
    if settings.get("model_provider") not in (None, "openai") or settings.get("openai_base_url"):
        raise ValueError(f"your Codex is set to a provider of its own, which this run can't use. {PREPARE}")
    model, effort = settings.get("model"), settings.get("model_reasoning_effort")
    plain = re.compile(r"[A-Za-z0-9][\w.:/-]{0,79}")
    return [*(["-m", model] if isinstance(model, str) and plain.fullmatch(model) else []),
            *(["-c", f"model_reasoning_effort={effort}"] if isinstance(effort, str) and plain.fullmatch(effort) else [])]


def _probe(program: Path, kept: Path, repo: Path) -> None:
    """Try in Codex's sandbox what a run must not be able to do, on this computer."""
    script = write_owner_only(kept / "probe.py", PROBE)
    common = Path(Git(repo)("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    inside, outside = kept / "project" / f".openly7-{kept.name}", [kept / "outside", common / f"openly7-{kept.name}", repo / f".openly7-{kept.name}"]
    with socket.create_server(("127.0.0.1", 0)) as listening:
        command = [str(program), "sandbox", "-c", "sandbox_mode=workspace-write", *LIMITS, "--", sys.executable, "-I", str(script),
                   str(inside), str(listening.getsockname()[1]), *map(str, outside)]
        _plain(program, command)
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if connect.WINDOWS else {}
        try:
            done = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=PROBE_SECONDS, check=False,
                                  cwd=kept / "project", stdin=subprocess.DEVNULL, env=_environment(), **flags)
            found = json.loads(done.stdout.strip().splitlines()[-1])
        except (subprocess.TimeoutExpired, OSError, ValueError, IndexError):
            found = None
        finally:
            for file in (inside, *outside):
                file.unlink(missing_ok=True)
    if found != {"inside": True, "outside": [], "network": False}:
        raise ValueError(NO_LIMITS)


def _plain(program: Path, command: list[str]) -> None:
    if program.suffix.lower() == ".cmd" and any(connect.CMD_SPECIAL & set(a) for a in command):
        raise ValueError(f"a folder's path has a character that Windows would read as a command. {PREPARE}")


def _environment() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in INSIDE} | {"PYTHONDONTWRITEBYTECODE": "1"}


def _command(text: str) -> str:
    """A command without the shell Codex runs it in."""
    match = re.fullmatch(r"\S*sh -l?c (['\"])(.*)\1", text, re.DOTALL)
    return match.group(2).replace("'\"'\"'", "'").replace("'\\''", "'") if match else text
