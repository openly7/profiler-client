"""Which tools change something: listed in the dataset's seal by ``prepare``,
and declared to Openly7 with the analysis request by the app.

With names sent as pseudonyms, only this machine can read a tool's name, so
only this machine can tell ``send_letter`` from ``get_letter``. A tool whose
name starts with a verb that changes something is declared as changing
something. The declaration holds the tool's name as the dataset carries it
(its pseudonym, or the name itself when names are kept) and nothing else.

The name is a guess, so the user sees every tool and says what it does:
"write" or "read" (``tools``). The answers are kept on this machine by the
tools' real names and offered again the next time (``read_answers``).
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path

from .dataset import PrepareError
from .pseudonym import TOKEN
from .report import name_list_dir, write_owner_only

OPERATIONS = ("write", "read", "unknown")
MAX_LIST_BYTES = 1024 * 1024

CHANGING_VERBS = frozenset({
    "add", "append", "apply", "approve", "archive", "assign", "book", "cancel", "charge", "close", "commit",
    "create", "delete", "deploy", "disable", "edit", "email", "enable", "execute", "grant", "insert", "issue",
    "merge", "move", "notify", "order", "patch", "pay", "place", "post", "publish", "purchase", "push", "put",
    "refund", "register", "reject", "remove", "rename", "reserve", "reset", "revoke", "save", "schedule", "send",
    "set", "submit", "transfer", "update", "upload", "upsert", "write",
})
_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


def changes_something(name: str) -> bool:
    """True if ``name`` starts with a verb that changes something:
    ``send_letter``, ``updateStatus``, ``Write``, ``mcp__crm__create_ticket``,
    ``messaging.send_reply``. A server or service prefix (before ``__`` or the
    last ``.``) is not part of the verb."""
    words = [w.lower() for w in _WORD.findall(name.rsplit("__", 1)[-1].rsplit(".", 1)[-1])]
    return bool(words) and words[0] in CHANGING_VERBS


def _calls(events: list[dict], names: dict[str, str]) -> Counter[str]:
    """How often ``events`` call each tool, by the name the dataset gives it. ``names`` maps a
    pseudonym to its real name; a name the dataset keeps as it is stands for itself. A pseudonym
    ``names`` doesn't hold raises ``PrepareError``: its tool can't be checked."""
    tools = Counter(e["tool"].get("name") for e in events if isinstance(e.get("tool"), dict))
    tools = Counter({t: n for t, n in tools.items() if isinstance(t, str)})
    if any(TOKEN.fullmatch(t) and t not in names for t in tools):
        # without the real name, a tool that changes something would go unmarked: stop rather than send that
        raise PrepareError("NAME_LIST_UNREADABLE", "the name list kept on this machine for this dataset could not be "
                           "read, so the app can't tell which tools change something. Nothing was sent. "
                           "Choose the files and prepare again.")
    return tools


def changing_tools(events: list[dict], names: dict[str, str], answers: dict[str, str] | None = None) -> list[str]:
    """The tools of ``events`` that change something, each as the dataset names it: by the user's
    answer (``answers``, by real name), else by what the name says."""
    def writes(name: str) -> bool:
        answer = (answers or {}).get(name)
        return answer == "write" or (answer != "read" and changes_something(name))

    return sorted(t for t in _calls(events, names) if writes(names.get(t, t)))


def tools(events: list[dict], names: dict[str, str], answers: dict[str, str] | None = None) -> list[dict]:
    """Every tool of ``events`` for the user to check, the ones that write first. ``tool`` is the name
    the dataset carries and ``name`` the real one; ``operation`` is write, read or unknown, and ``known_from``
    says how we know: ``you`` (``answers``), ``trace``, ``name`` or nothing. ``without_answer`` is the
    operation if the user says nothing. ``fixed``: the trace itself says it writes, which no answer changes."""
    flags: dict[str, set] = {}
    for e in events:
        if isinstance(e.get("tool"), dict):
            flags.setdefault(e["tool"].get("name"), set()).add(e.get("has_side_effects"))
    rows = []
    for tool, calls in _calls(events, names).items():
        name = names.get(tool, tool)
        fixed = True in flags[tool]
        if fixed:
            operation, source = "write", "trace"
        elif changes_something(name):
            operation, source = "write", "name"
        elif flags[tool] == {False}:
            operation, source = "read", "trace"
        else:
            operation, source = "unknown", ""
        rows.append({"tool": tool, "name": name, "operation": operation, "known_from": source, "calls": calls,
                     "fixed": fixed, "without_answer": operation, "approved": False})
    answer_rows(rows, answers or {})
    return sorted(rows, key=lambda r: (("write", "unknown", "read").index(r["operation"]), r["name"]))


def answer_rows(rows: list[dict], answers: dict[str, str]) -> None:
    """Put the user's answers, by real name, in the rows of ``tools``."""
    for row in rows:
        answer = None if row["fixed"] else answers.get(row["name"])
        if answer is not None:
            row["approved"] = True
            if answer != "unknown":  # not knowing takes no mark away
                row.update(operation=answer, known_from="you")


def apply(events: list[dict], names: dict[str, str], answers: dict[str, str]) -> None:
    """Write the user's answers on the calls of each tool (``has_side_effects``). A call the trace
    itself says changes something stays so."""
    for e in events:
        tool = e.get("tool")
        answer = answers.get(names.get(tool.get("name"), tool.get("name"))) if isinstance(tool, dict) else None
        if answer == "write" or (answer == "read" and e.get("has_side_effects") is None):
            e["has_side_effects"] = answer == "write"


def context(writes: list[str], reads: list[str] | None = None) -> dict:
    """The analysis setting that declares ``writes`` as changing something and ``reads`` as only reading, in every workflow."""
    return {"workflows": {"*": {"side_effect_operations": list(writes),
                                **({"read_only_operations": list(reads)} if reads else {})}}}


def parse_list(text: str) -> dict[str, str]:
    """A list of tools the user wrote: one on each line, by its real name, then optionally a comma and
    write, read or unknown. A name alone writes. Empty lines, lines that start with # and a first line
    ``name,operation`` are skipped. ``ValueError`` names the line, never its text."""
    if len(text.encode()) > MAX_LIST_BYTES:
        raise ValueError("the list of tools is larger than 1 MB")
    found: dict[str, str] = {}
    for number, line in enumerate(text.removeprefix("\ufeff").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            name, *rest = (cell.strip() for cell in next(csv.reader([line])))
        except csv.Error:  # a cell too long to be a name: a trace, not a list
            name, rest = "", []
        while rest and not rest[-1]:  # a spreadsheet pads its rows
            rest.pop()
        operation = rest[0].lower() if rest else "write"
        if not found and (name.lower(), operation) in (("name", "operation"), ("tool", "operation")):
            continue
        if not name or len(rest) > 1 or operation not in OPERATIONS:
            raise ValueError(f"line {number} of the list of tools should be a tool's name, then a comma and "
                             "write, read or unknown (a name alone means write)")
        if found.get(name, operation) != operation:
            raise ValueError(f"line {number} of the list of tools says something else about a tool than a line above it")
        found[name] = operation
    if not found:
        raise ValueError("the list of tools is empty")
    return found


def answers_path() -> Path:
    """What the user said about each tool, by its real name: on this machine only."""
    return name_list_dir().parent / "tools.json"


def read_answers() -> dict[str, str]:
    try:
        kept = json.loads(answers_path().read_text(encoding="utf-8"))["tools"]
        return {k: v for k, v in kept.items() if v in OPERATIONS}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}


def keep_answers(rows: list[dict], answers: dict[str, str]) -> None:
    """Keep ``answers`` for the next time. A tool of ``rows`` without one loses the answer it had."""
    shown = {r["name"] for r in rows}
    kept = {k: v for k, v in read_answers().items() if k not in shown} | {k: v for k, v in answers.items() if k in shown}
    if kept or answers_path().exists():
        write_owner_only(answers_path(), json.dumps({"version": 1, "tools": kept}, ensure_ascii=False, sort_keys=True))


def forget_answers() -> bool:
    there = answers_path().exists()
    answers_path().unlink(missing_ok=True)
    return there
