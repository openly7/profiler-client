"""Which tools change something: listed in the dataset's seal by ``prepare``,
and declared to Openly7 with the analysis request by the app.

With names sent as pseudonyms, only this machine can read a tool's name, so
only this machine can tell ``send_letter`` from ``get_letter``. A tool whose
name starts with a verb that changes something is declared as changing
something. The declaration holds the tool's name as the dataset carries it
(its pseudonym, or the name itself when names are kept) and nothing else.
"""
from __future__ import annotations

import re

from .dataset import PrepareError
from .pseudonym import TOKEN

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


def changing_tools(events: list[dict], names: dict[str, str]) -> list[str]:
    """The tools of ``events`` that change something, each as the dataset
    names it. ``names`` maps a pseudonym to its real name; a name the
    dataset keeps as it is stands for itself. A pseudonym ``names`` doesn't
    hold raises ``PrepareError``: its tool can't be checked."""
    tools = {e["tool"].get("name") for e in events if isinstance(e.get("tool"), dict)}
    tools = {t for t in tools if isinstance(t, str)}
    if any(TOKEN.fullmatch(t) and t not in names for t in tools):
        # without the real name, a tool that changes something would go unmarked: stop rather than send that
        raise PrepareError("NAME_LIST_UNREADABLE", "the name list kept on this machine for this dataset could not be "
                           "read, so the app can't tell which tools change something. Nothing was sent. "
                           "Choose the files and prepare again.")
    return sorted(t for t in tools if changes_something(names.get(t, t)))


def context(tools: list[str]) -> dict:
    """The analysis setting that declares ``tools`` as changing something, in every workflow."""
    return {"workflows": {"*": {"side_effect_operations": list(tools)}}}
