"""What the user decided about a report's findings, and the task for a coding agent made from it.

Decisions are kept on this computer, one file per report, and no LLM of the Analyze page gets them. The task carries
the real names, because a coding agent has to find the code: the user reads it, then pastes it or presses Run (run_task.py), and this client sends it nowhere.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from collections.abc import Callable
from typing import Any

from .mcp_server import MAX_PLAN, Report, ToolProblem, Tools
from .report import decisions_dir, read_decisions, task_dir, write_private

CHOICES = {"good": "Good", "check": "Check first", "no": "Not for us"}
MAX_NOTE = 500
MAX_ROWS = 20  # of a decision table, in the task
VERSION = 1
HIDDEN = ("A name or value written as a code, such as h:1a2b3c4d5e6f, is hidden in the report. Ask me what it stands for, and don't "
          "guess it.")
HIDDEN_ALONE = ("A name or value written as a code, such as h:1a2b3c4d5e6f, is hidden in the report. Don't guess it: leave a change out "
                "if you can't make it without knowing.")
_HIDDEN = re.compile(r"\b(?:h|name|value):[0-9a-f]{12}\b")
_ID = re.compile(r"[1-9]\d{0,5}-[1-9]\d{0,5}")

INTRO = (
    "Make the changes below to our AI agents, one at a time and in this order. They come from an Openly7 report on recorded "
    "runs of these agents. Each one is a candidate, not a proven fix.\n\n"
    "For each change: find the code first, check what is listed under Check first, and test the change on past calls. Show me "
    "the change before you apply it, and stop and tell me if a check fails. The names are as the traces recorded them, so they "
    "may be written differently in the code.")

INTRO_ALONE = (
    "Make the changes below to our AI agents, one at a time and in this order. They come from an Openly7 report on recorded "
    "runs of these agents. Each one is a candidate, not a proven fix. The names are as the traces recorded them, so they may be "
    "written differently in the code.")


class Decisions:
    """The decisions about one report. ``tools`` answer about it in codes, and ``restore`` puts the names back."""

    def __init__(self, raw: bytes, report: Report, tools: Tools, restore: Callable[[Any], Any]) -> None:
        self.report = hashlib.sha256(raw).hexdigest()
        self._about, self._tools, self._restore = report, tools, restore
        self._made: dict[str, dict] = {}
        kept = read_decisions(decisions_dir() / f"{self.report}.json").get("decisions", {})
        for finding, one in kept.items():
            if self.has(finding) and isinstance(one, dict) and one.get("choice") in CHOICES and isinstance(one.get("note"), str):
                self._made[finding] = {"choice": one["choice"], "note": one["note"][:MAX_NOTE]}

    def has(self, finding: str) -> bool:
        if not _ID.fullmatch(finding):
            return False
        try:
            self._tools.get_finding(finding)
        except ToolProblem:
            return False
        return True

    def card(self, finding: str) -> dict:
        """What the page shows of a finding, with its real names."""
        found = self._tools.get_finding(finding)
        kept = ("id", "what_to_do", "steps", "agent", "saving_usd", "risk")
        workflow = self._about.shown.name(self._about.workflows[found["workflow"] - 1][0])
        return self._restore({**{k: found[k] for k in kept if k in found}, "workflow": workflow})

    def decide(self, finding: Any, choice: Any, note: Any) -> None:
        if not isinstance(finding, str) or not self.has(finding):
            raise ValueError("this report has no such finding")
        if choice is not None and choice not in list(CHOICES):
            raise ValueError(f"choose one of: {', '.join(CHOICES.values())}")
        note = " ".join(note.split()) if isinstance(note, str) else ""
        if len(note) > MAX_NOTE:
            raise ValueError(f"the note is longer than {MAX_NOTE} characters")
        made = {k: v for k, v in self._made.items() if k != finding or choice is not None}
        if choice is not None:
            made[finding] = {"choice": choice, "note": note}
        if sum(d["choice"] == "good" for d in made.values()) > MAX_PLAN:
            raise ValueError(f"mark up to {MAX_PLAN} findings as Good: one task can't hold more")
        path = decisions_dir() / f"{self.report}.json"
        if made:
            write_private(path.parent, self.report, {"version": VERSION, "datasets": self._about.hashes, "decisions": made})
        else:
            path.unlink(missing_ok=True)
            shutil.rmtree(task_dir(self.report), ignore_errors=True)
        self._made = made

    def _good(self) -> list[str]:
        return [f for f, d in self._made.items() if d["choice"] == "good"]

    def shown(self) -> dict:
        """The decisions for the page, and what the Good ones save together, with each call counted once."""
        good = self._good()
        return {"made": [{**self.card(f), **d} for f, d in self._made.items()],
                "saving": self._tools.plan_fixes(good)["saving_together_usd"] if good else None}

    def titles(self) -> list[dict]:
        """The Good findings in short, for the page of a run."""
        cards = [self.card(f) for f in self._good()]
        return [{"id": c["id"], "title": c["what_to_do"], "where": " · ".join(filter(None, [c.get("workflow"), c.get("agent"), ", ".join(c.get("steps") or [])]))}
                for c in cards]

    def task(self, alone: bool = False) -> str:
        """The task for a coding agent: the Good findings in the order to try them, with their real names. ``alone``:
        for an agent that nobody answers while it works (see auto_run.py)."""
        good = self._good()
        if not good:
            raise ValueError("mark a finding as Good first")
        plan = self._tools.plan_fixes(good)
        parts, covered = [INTRO_ALONE if alone else INTRO], []
        for step in plan["plan"]:
            if "covered_by" in step:
                covered.append(f"{step['id']} (covered by {step['covered_by']})")
                continue
            parts.append(self._change(len(parts), step))
        if _HIDDEN.search("\n".join(parts)):
            parts.insert(1, HIDDEN_ALONE if alone else HIDDEN)
        if covered:
            parts.append(f"Leave these out, another change above already covers the same calls: {', '.join(covered)}.")
        parts.append(f"Together these changes would have saved {_together(plan['saving_together_usd'])} in the recorded runs. "
                     "That is what the removed calls cost, not a forecast.")
        return "\n\n".join(parts)

    def _change(self, number: int, step: dict) -> str:
        found = self._tools.get_finding(step["id"])
        card = self.card(step["id"])
        where = [f"workflow {card['workflow']}"] if card.get("workflow") else []
        where += [f"agent {card['agent']}"] if card.get("agent") else []
        where += [f"{'steps' if len(card['steps']) > 1 else 'step'} {', '.join(card['steps'])}"] if card.get("steps") else []
        seen = found["evidence"]
        facts = [seen["seen"], f"Seen {seen['times']:,} times." if seen.get("times") else "",
                 f"Cost of the calls it removes: {_usd(found['saving_usd'])}." if found.get("saving_usd") else "",
                 f"Risk: {found['risk']}." if found.get("risk") else ""]
        lines = [f"{number}. {found['what_to_do']} (finding {step['id']})", f"   Where: {'; '.join(where)}",
                 f"   What the report saw: {' '.join(filter(None, facts))}"]
        lines += _listed("How", found["how_to_act"])
        if found.get("rule"):
            lines += _listed("The rule the report found", _rule(self._restore(found["rule"])))
        changing = [f"{x} changes something." for x in self._restore(found.get("steps_that_change_something", []))]
        lines += _listed("Check first", [*changing, *step["check_first"]])
        if note := self._made[step["id"]]["note"]:
            lines.append(f"   My note: {note}")
        return "\n".join(lines)


def _listed(title: str, rows: list[str]) -> list[str]:
    return [f"   {title}:", *(f"   - {row}" for row in rows)] if rows else []


def _usd(value: float) -> str:
    return f"${value:,.2f}" if value >= 0.01 else f"${value:.4f}"


def _together(saving: dict) -> str:
    if saving.get("exactly") is not None:
        return _usd(saving["exactly"])
    return f"{_usd(saving.get('at_least') or 0)} to {_usd(saving.get('at_most') or 0)}"


def _rule(rule: dict) -> list[str]:
    """A rule or a decision table of ``get_finding`` in lines to read."""
    def when(inputs: list[dict]) -> str:
        return " and ".join(f"{i['field']} = {i['value']}" for i in inputs)

    def choice(one: dict | None) -> str:
        return f"{one['step']} ({one['result']})" if one and one.get("result") else (one or {}).get("step") or "not recorded"

    if "table" not in rule:
        given = [f"after {rule['after']}"] if rule.get("after") else []
        given += [f"when {when(rule[k])}" for k in ("input", "when") if rule.get(k)]
        return [f"{', '.join(given) or 'always'}: {choice(rule.get('choice'))}"]
    rows = [f"Only when {when(rule['when'])}."] if rule.get("when") else []
    for row in rule["table"][:MAX_ROWS]:
        given = [f"after {row['after']}"] if row.get("after") else []
        given += [f"when {when(row['input'])}"] if row.get("input") else []
        times = f", {row['times']:,} times" if row.get("times") else ""
        rows.append(f"{', '.join(given) or 'always'}: {choice(row.get('choice'))}{times}"
                    + (", not confirmed: leave it to the model" if row.get("confirmed") is False else ""))
    if (left := rule.get("table_rows", 0) - min(len(rule["table"]), MAX_ROWS)) > 0:
        rows.append(f"{left:,} more rows are in the report. Leave those inputs to the model until you have them.")
    return rows
