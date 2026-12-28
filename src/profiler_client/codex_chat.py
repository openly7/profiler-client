"""The chat with the user's own Codex on the Analyze page, through ``codex app-server``.

Codex is a coding agent: it can open files and run programs. Here it may do neither. Its thread is started with
``isolatedDynamicTools``, which leaves out every tool of its own, the user's MCP servers and instruction files, and
with no environment, so it has only the report's tools of ``analyze``, which run in this client and answer with codes.
Codex says in its answer that it did so. One that doesn't, an older one, is refused before it gets a word.

Codex uses the sign-in it already has. This client never reads it. The thread is kept in Codex's memory only.
"""
from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import __version__, connect
from .llm import DECLINED, MAX_ERROR, TIMEOUT, Call, Format, LlmError, Turn, _dict, _test

START_SECONDS = 60
STOP_SECONDS = 5
# what a thread with only our tools can hold. Anything else means Codex did more than it was allowed
KNOWN_ITEMS = {"userMessage", "hookPrompt", "agentMessage", "plan", "reasoning", "functionCallOutput", "dynamicToolCall", "contextCompaction"}
OLD_CODEX = ("this Codex can't be limited to the report's tools, so nothing was sent to it. Update Codex and try again, or "
             "use it in its own window")
STOPPED = "Codex stopped. Disconnect, then connect it again"


class CodexChat(Format):
    """One conversation with Codex. Codex keeps it; ``messages`` only counts what was asked."""

    rounds = 40  # Codex asks for one tool at a time

    def __init__(self, program: Path) -> None:
        super().__init__("", "", "", {})
        self._inbox: queue.Queue[dict | None] = queue.Queue()
        self._ids, self._thread, self._turn = 0, "", ""
        self._running = False  # a turn that Codex hasn't finished
        self._early: list[dict] = []  # what a turn said before Codex answered that it had started
        self._stopped = False
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if connect.WINDOWS else {"start_new_session": True}
        # from the home folder, so that no project's settings are in the way
        self._process = subprocess.Popen([str(program), "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, cwd=Path.home(), encoding="utf-8", errors="replace", **flags)
        threading.Thread(target=self._read, daemon=True).start()

    def open(self) -> None:
        """Say hello, and see that Codex is signed in."""
        self._request("initialize", {"clientInfo": {"name": "openly7_profiler_client", "title": "Openly7 profiler-client",
                                                    "version": __version__}, "capabilities": {"experimentalApi": True}})
        self._send({"method": "initialized"})
        account = self._request("account/read", {})
        if account.get("account") is None and account.get("requiresOpenaiAuth") is not False:
            raise LlmError("Codex is not signed in on this computer. Run this in a terminal, then connect again: codex login")

    def close(self) -> None:
        try:
            self._process.stdin.close()  # Codex stops by itself then, also behind a .cmd file on Windows
        except OSError:
            pass
        try:
            self._process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            self._stop()

    def _stop(self) -> None:
        self._stopped = True
        end_with_children(self._process)
        self._process.wait()

    # --- the conversation, as llm.Format has it ---
    def start(self, system: str, tools: list[tuple[str, str, dict]]) -> None:
        super().start(system, tools)
        self._interrupt()
        self._thread = ""  # the new one is made with the first question

    def ask(self, text: str) -> None:
        if not self._thread:
            self._new_thread()
        self.messages.append({"role": "user"})
        self._early.clear()
        started = self._request("turn/start", {"threadId": self._thread, "input": [{"type": "text", "text": text}]})
        self._turn, self._running = str(_dict(started.get("turn")).get("id") or ""), True

    def turn(self) -> Turn:
        """Codex's next tool call, or its answer. It runs on by itself in between."""
        said, final, tokens = "", "", 0
        end = time.monotonic() + TIMEOUT
        while True:
            message = self._early.pop(0) if self._early else self._next(end)
            method, given = message.get("method"), _dict(message.get("params"))
            of = given.get("turnId") or _dict(given.get("turn")).get("id") or self._turn
            if given.get("threadId") != self._thread or of != self._turn:  # from a question that was given up
                self._refuse_old(message)
                continue
            if method == "item/tool/call":
                arguments = given.get("arguments")
                return Turn("", [Call(message["id"], str(given.get("tool")), arguments if isinstance(arguments, dict) else None)], tokens)
            item = _dict(given.get("item"))
            if method in ("item/started", "item/completed") and item.get("type") not in KNOWN_ITEMS:
                self._stop()
                raise LlmError("Codex tried to use something other than the report, so it was stopped. Disconnect to go on")
            if method == "item/completed" and item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                said = str(item.get("text") or "")
                final = said if item.get("phase") == "final_answer" else final
            elif method == "thread/tokenUsage/updated":
                used = _dict(_dict(given.get("tokenUsage")).get("last")).get("totalTokens")
                tokens += used if isinstance(used, int) else 0
            elif method == "turn/completed":
                self._running = False
                turn = _dict(given.get("turn"))
                if turn.get("status") != "completed":
                    raise _failure(_dict(turn.get("error")))
                return Turn(final or said, [], tokens)

    def answer(self, results: list[tuple[Call, str, bool]]) -> None:
        for call, text, failed in results:
            self._send({"id": call.id, "result": {"contentItems": [{"type": "inputText", "text": text}], "success": not failed}})

    def take_back(self, before: int) -> None:
        """A question failed. Codex may still know that it was asked: its thread can't be cut."""
        super().take_back(before)
        self._interrupt()

    # --- the protocol: one JSON object a line ---
    def _new_thread(self) -> None:
        done = self._request("thread/start", {
            "isolatedDynamicTools": True, "ephemeral": True, "environments": [], "sandbox": "read-only", "approvalPolicy": "never",
            "cwd": str(Path.home()), "baseInstructions": self.system,
            "developerInstructions": "Use only the tools you were given. You have no files, no terminal and no web here.",
            "dynamicTools": [{"type": "function", "name": n, "description": d, "inputSchema": s} for n, d, s in self.tools]})
        thread = _dict(done.get("thread"))
        if done.get("isolatedDynamicTools") is not True or thread.get("environments") or not thread.get("id"):
            raise LlmError(OLD_CODEX)
        self._thread, self.model = str(thread["id"]), str(done.get("model") or "")[:80]

    def _interrupt(self) -> None:
        if self._running:
            self._running = False
            try:
                self._request("turn/interrupt", {"threadId": self._thread, "turnId": self._turn})
            except LlmError:  # it ended by itself, or Codex is gone: the next question says so
                pass

    def _read(self) -> None:
        try:
            for line in self._process.stdout:
                try:
                    message = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(message, dict):
                    self._inbox.put(message)
        except (OSError, ValueError):  # closed while reading
            pass
        self._inbox.put(None)

    def _send(self, message: dict) -> None:
        if self._stopped:
            raise LlmError(STOPPED)
        try:
            self._process.stdin.write(json.dumps(message) + "\n")
            self._process.stdin.flush()
        except (OSError, ValueError):
            raise LlmError(STOPPED) from None

    def _next(self, end: float) -> dict:
        """The next message. What Codex asks for besides our tools, such as an approval, is refused here."""
        while True:
            try:
                message = self._inbox.get(timeout=max(0.0, end - time.monotonic()))
            except queue.Empty:
                raise LlmError("Codex did not answer in time") from None
            if message is None:
                self._inbox.put(None)  # for whoever asks next
                raise LlmError(STOPPED)
            if "id" in message and "method" in message and message["method"] != "item/tool/call":
                self._send({"id": message["id"], "error": {"code": -32601, "message": "not available here"}})
                continue
            return message

    def _refuse_old(self, message: dict) -> None:
        if "id" in message:  # a tool call: Codex waits for an answer. The rest is only news
            self._send({"id": message["id"], "error": {"code": -32600, "message": "this question was given up"}})

    def _request(self, method: str, params: dict) -> dict:
        self._ids += 1
        self._send({"id": self._ids, "method": method, "params": params})
        end = time.monotonic() + START_SECONDS
        while True:
            message = self._next(end)
            if "method" in message:
                if method == "turn/start":
                    self._early.append(message)
                else:
                    self._refuse_old(message)
                continue
            if message.get("id") != self._ids:
                continue
            if "error" in message:
                if method == "thread/start":
                    raise LlmError(OLD_CODEX)
                raise _failure(_dict(message["error"]))
            return _dict(message.get("result"))


def end_with_children(process: subprocess.Popen) -> None:
    """End Codex at once, with the programs it started: ``codex`` itself is often a small script that starts the
    real one, which would live on."""
    try:
        if connect.WINDOWS:
            taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
            subprocess.run([str(taskkill), "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False,
                           timeout=STOP_SECONDS, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):  # it ended by itself, or only this program can be ended
        pass
    process.kill()


def _failure(error: dict) -> LlmError:
    kind = error.get("codexErrorInfo")
    if kind == "usageLimitExceeded":
        return LlmError("your Codex plan has reached its usage limit; try again later")
    if kind == "unauthorized":
        return LlmError("Codex's sign-in has ended. Run this in a terminal, then connect again: codex login")
    if isinstance(kind, str) and kind.endswith("Policy"):
        return LlmError(DECLINED)
    why = " ".join(str(error.get("message") or "").split())[:MAX_ERROR]
    return LlmError(f"Codex gave no answer: {why}" if why else "Codex gave no answer")


def join() -> tuple[str, CodexChat]:
    """Codex's name on the page and a connection that passed the same short test as any LLM."""
    program: Any = connect.program("codex")
    if program is None:
        raise LlmError("Codex was not found on this computer")
    try:
        chat = CodexChat(program)
    except OSError as exc:
        raise LlmError(f"Codex could not be started: {exc.strerror or 'the system refused'}") from None
    try:
        chat.open()
        _test(chat)
    except BaseException:
        chat.close()
        raise
    return f"Codex, {chat.model}" if chat.model else "Codex", chat
