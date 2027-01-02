"""Compare: two kept reports of one workflow, before and after a change, for the app's Compare page.

Everything is read from the two reports on this machine, with the names this machine's name lists put back; nothing is
sent. Steps are matched by agent and name. A name that is still a pseudonym matches only the same pseudonym, so two
datasets made with different keys are never paired by chance.

A model call without a name of its own is named after the tool it reacted to, and after several at once that is
whichever pseudonym sorts first: the same call can have another name under another key. So an agent's model calls are
one row here, and none of them can be picked as the step that says a run did its job.

A difference in a share of runs has the 95% range of Newcombe's method (Wilson's range for each share), which stays
honest at 0% and 100% and with few runs.
"""
from __future__ import annotations

import math
from typing import Any

from . import kept
from .analyze import _OneReport
from .claude_code import is_llm_node
from .mcp_server import MAX_FINDINGS, MAX_PLAN, REAL, SAVINGS_NOTE, Report, ToolProblem, _dict, _dicts
from .pseudonym import TOKEN

MARGIN = 0.02  # a share of runs whose whole range is within this is the same
MIN_RUNS = 25  # of each report, before any answer
Z = 1.959964
MODEL_CALLS = "Model calls"
TOO_FEW = f"Each report needs at least {MIN_RUNS} runs for an answer."


def _raw(value: Any) -> int | float | None:
    """A number as the report has it, unrounded: a run can cost a small part of a cent."""
    good = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return value if good else None


def _wilson(x: int, n: int) -> tuple[float, float]:
    p, z2 = x / n, Z * Z
    middle = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, middle - half), min(1.0, middle + half)


def share(x1: int, n1: int, x2: int, n2: int, more_is_good: bool) -> dict:
    """Two shares of runs, the range of their difference, and what it says."""
    x1, x2 = min(x1, n1), min(x2, n2)
    p, q = x1 / n1, x2 / n2
    (l1, u1), (l2, u2) = _wilson(x1, n1), _wilson(x2, n2)
    low = q - p - math.sqrt((q - l2) ** 2 + (u1 - p) ** 2)
    high = q - p + math.sqrt((u2 - q) ** 2 + (p - l1) ** 2)
    if min(n1, n2) < MIN_RUNS:
        says = "unknown"
    elif -MARGIN < low and high < MARGIN:
        says = "same"
    elif high < 0 or low > 0:
        says = "better" if (low > 0) is more_is_good else "worse"
    else:
        says = "unknown"
    return {"before": p, "after": q, "low": low, "high": high, "says": says}


class _Side:
    """One of the two reports."""

    def __init__(self, report: Any) -> None:
        from .cli import parse_report, restore_names  # cli imports the app, which imports this module
        self.id, self.raw = report, kept.read(report)
        self.data, _, _, self.hashes, _ = restore_names(parse_report(self.raw))
        self.on = self.data.get("compare_reports") is True
        reports = self.data.get("reports")
        found = reports.items() if isinstance(reports, dict) else [(_dict(self.data.get("observe")).get("selected_workflow"), self.data)]
        self.workflows = {name: r for name, r in found if isinstance(name, str) and isinstance(r, dict)}
        # as the report numbers them, which a finding's id starts with
        self.numbers = {name: i for i, (name, _) in enumerate(found, 1) if isinstance(name, str)}


def _numbers(report: dict) -> dict:
    """A workflow's totals, and the counts Compare adds when the report has them."""
    totals = _dict(_dict(report.get("summary")).get("totals"))
    runs, cost = _raw(totals.get("runs")) or 0, _raw(totals.get("cost")) or 0
    if runs < 1:
        raise ValueError("one of these reports doesn't say how many runs it has")
    gaps = _dicts(_dict(report.get("data_quality")).get("gaps"))
    return {"runs": runs, "cost": cost / runs, "calls": ((_raw(totals.get("llm_calls")) or 0) + (_raw(totals.get("tool_calls")) or 0)) / runs,
            "prices": next((g.get("status") for g in gaps if g.get("key") == "cost"), None), "counts": _dict(report.get("run_counts"))}


def _rows(report: dict, counted: bool) -> dict[tuple, dict]:
    """Each step's calls, cost and, when ``counted``, the runs that reached it, by agent and step."""
    if counted:
        found = [(s.get("agent"), s.get("step"), s.get("calls"), s.get("cost"), s.get("runs"))
                 for s in _dicts(_dict(report.get("run_counts")).get("steps"))]
    else:
        by_agent = _dict(_dict(report.get("mine")).get("by_agent"))
        found = [(agent, a.get("node"), a.get("occurrences"), a.get("total_cost"), None)
                 for agent, g in by_agent.items() for a in _dicts(_dict(g).get("actions"))]
    rows: dict[tuple, dict] = {}
    for agent, step, calls, cost, runs in found:
        if not isinstance(step, str):
            continue
        model = is_llm_node(step)
        row = rows.setdefault((agent if isinstance(agent, str) else None, MODEL_CALLS if model else step, model),
                              {"calls": 0, "cost": 0.0, "runs": None if model else 0})
        row["calls"] += _raw(calls) or 0
        row["cost"] += _raw(cost) or 0
        if not model:
            row["runs"] += _raw(runs) or 0
    return rows


def _cost(a: dict, b: dict) -> dict:
    """The cost of a run, and the range of the difference when both reports say how much it varies. ``missing``: the
    two costs can't be compared, and ``why``."""
    out = {"before": a["cost"], "after": b["cost"], "says": "missing"}
    if a["cost"] <= 0 or b["cost"] <= 0:
        return {**out, "why": "One of the reports has no cost."}
    if {a["prices"], b["prices"]} & {"partial", "missing"}:
        return {**out, "why": "Some model calls have no cost in one of the reports, so a lower cost may only be a missing one."}
    if a["prices"] != b["prices"]:
        return {**out, "why": "One report's costs are estimated and the other's are not, so the difference may be only in the prices."}
    spread = [_raw(x["counts"].get("cost_sd")) for x in (a, b)]
    if None in spread:
        return {**out, "why": "An older report doesn't say how much the cost varies between runs."}
    half = Z * math.sqrt(spread[0] ** 2 / a["runs"] + spread[1] ** 2 / b["runs"])
    change = b["cost"] - a["cost"]
    out |= {"low": change - half, "high": change + half}
    if min(a["runs"], b["runs"]) < MIN_RUNS:
        return {**out, "says": "unknown", "why": TOO_FEW}
    if a["prices"] == "estimated":
        out["why"] = "Both costs are estimated. Check that both reports used the same prices."
    return {**out, "says": "lower" if change + half < 0 else "higher" if change - half > 0 else "unknown"}


def _failed(a: dict, b: dict) -> dict:
    """The runs with a failed tool call. Most sources write success for a call they know nothing about, so no failure
    at all in a report is never shown as 0%."""
    x, y = a["counts"], b["counts"]
    if not x or not y:
        return {"says": "missing", "why": "An older report doesn't count failed calls."}
    if not _raw(x.get("tool_results")) or not _raw(y.get("tool_results")):
        return {"says": "missing", "why": "Not recorded: one of the reports has no tool call with a result."}
    if not _raw(x.get("failed_runs")) or not _raw(y.get("failed_runs")):
        which = "either report" if not x.get("failed_runs") and not y.get("failed_runs") else \
            "the Before report" if not x.get("failed_runs") else "the After report"
        if y.get("failed_runs") and share(0, a["runs"], y["failed_runs"], b["runs"], more_is_good=False)["says"] == "worse":
            return {"says": "new", "after": y["failed_runs"] / b["runs"],
                    "why": f"{y['failed_runs'] / b['runs']:.1%} of runs had a failed tool call in the After report, and none in the Before report. "
                           "Either they are new, or the Before report didn't record them."}
        return {"says": "missing", "why": f"No failed calls in {which}. Some tracing tools don't record failures, so this can't be compared."}
    return share(x["failed_runs"], a["runs"], y["failed_runs"], b["runs"], more_is_good=False)


def _answer(cost: dict, failed: dict, job: dict | None, step: str | None, few: bool, steps: bool = True) -> dict:
    """The page's headline. ``job`` is None until the user picks the step that says a run did its job."""
    percent = round(100 * abs(cost["after"] / cost["before"] - 1)) if cost["before"] > 0 else 0
    money = {"lower": f"Each run costs {percent}% less", "higher": f"Each run costs {percent}% more",
             "missing": "The cost of a run can't be compared"}.get(
        cost["says"], "No clear change in the cost of a run")
    if few:
        return {"tone": "wait", "title": "Too few runs to tell", "text": f"{TOO_FEW} Collect more runs and compare again."}
    if job and job["says"] == "worse":
        return {"tone": "bad", "title": f"{money}, {'but' if cost['says'] == 'lower' else 'and'} fewer runs do the job",
                "text": f"{job['after']:.1%} of runs reached {step}, against {job['before']:.1%} before. Check the change before you count a saving."}
    if failed["says"] == "worse":
        return {"tone": "bad", "title": f"{money}, {'but' if cost['says'] == 'lower' else 'and'} more runs have a failed call",
                "text": f"{failed['after']:.1%} of runs had a failed tool call, against {failed['before']:.1%} before. Check the change before you count a saving."}
    if job and job["says"] == "gone":
        return {"tone": "bad", "title": f"{money}, {'but' if cost['says'] == 'lower' else 'and'} no run reached {step}", "text": job["why"]}
    if failed["says"] == "new":
        return {"tone": "wait", "title": f"{money}, {'but' if cost['says'] == 'lower' else 'and'} there are failed calls now",
                "text": f"{failed['why']} Check that before you count a saving."}
    if job is None and not steps:
        return {"tone": "wait", "title": money, "text": "One of the reports is from before Compare was added, so it can't show whether the job is still done."}
    if job is None:
        return {"tone": "wait", "title": money, "text": "Pick the step that says a run did its job, to see whether the job is still done."}
    if job["says"] == "missing":
        return {"tone": "wait", "title": f"{money}. This step can't be compared", "text": job["why"]}
    if job["says"] == "unknown":
        return {"tone": "wait", "title": f"{money}. Too early to say the job is still done",
                "text": "The range is too wide for an answer. Collect more runs and compare again."}
    same = f"{'As many' if job['says'] == 'same' else 'More'} runs do the job"
    return {"tone": "good" if cost["says"] == "lower" else "wait",
            "title": f"{money}, and {same[0].lower()}{same[1:]}",
            "text": f"{job['after']:.1%} of runs reached {step}, against {job['before']:.1%} before."
                    + (f" The difference is within {100 * MARGIN:.0f} points." if job["says"] == "same" else "")}


def _fixes(side: _Side, workflow: str, saved: float) -> dict:
    """The Before report's findings about this workflow, which of them the user made, and what those were expected to
    save in a run, each call counted once."""
    report = Report(side.raw, REAL)
    report.about, report.notes = "", [SAVINGS_NOTE]
    tools, number, runs = _OneReport(report), side.numbers[workflow], _numbers(side.workflows[workflow])["runs"]
    found = tools.list_findings(workflow=number, limit=MAX_FINDINGS)["findings"]
    done = kept.done(side.id)
    made = [f["id"] for f in found if f["id"] in done]
    out = {"list": [{"id": f["id"], "title": f["what_to_do"], "where": " · ".join(filter(None, [f.get("agent"), ", ".join(f.get("steps") or [])])),
                     "made": f["id"] in made} for f in found]}
    if made:
        together = tools.plan_fixes(made)["saving_together_usd"]
        low, high = (together.get(k, together.get("exactly")) or 0 for k in ("at_least", "at_most"))
        out |= {"expected": [low / runs, high / runs], "measured": saved}
    return out


def compare(before: Any, after: Any, workflow: Any = None) -> dict:
    """What the page shows of two kept reports. ``workflow`` is one that both have; None is the one that cost the most."""
    if before == after:
        raise ValueError("pick two different reports")
    a, b = _Side(before), _Side(after)
    if not a.on and not b.on:
        raise ValueError("Compare isn't turned on for these reports")
    if set(a.hashes) & set(b.hashes):
        raise ValueError("these two reports were made from the same dataset")
    both = sorted(set(a.workflows) & set(b.workflows), key=lambda w: -(_raw(_dict(_dict(a.workflows[w].get("summary")).get("totals")).get("cost")) or 0))
    if not both:
        hidden = any(TOKEN.search(w) for w in (*a.workflows, *b.workflows))
        raise ValueError("these two reports have no workflow in common" + (
            ". Some workflow names are still codes, because this computer has no name list for that dataset, so they can't be matched" if hidden else ""))
    if workflow is not None and workflow not in both:
        raise ValueError("only one of these reports has this workflow")
    name = workflow if workflow is not None else both[0]
    x, y = _numbers(a.workflows[name]), _numbers(b.workflows[name])
    counted, few = bool(x["counts"] and y["counts"]), min(x["runs"], y["runs"]) < MIN_RUNS
    old, new = (_rows(s.workflows[name], counted) for s in (a, b))
    cost, failed = _cost(x, y), _failed(x, y)

    steps, goals = [], []
    for key in dict.fromkeys((*old, *new)):
        agent, step, model = key
        p, q = old.get(key), new.get(key)
        steps.append({"agent": agent, "step": step, "only": None if p and q else "before" if p else "after",
                      "calls": [(r["calls"] if r else 0) / n["runs"] for r, n in ((p, x), (q, y))],
                      "cost": [(r["cost"] if r else 0) / n["runs"] for r, n in ((p, x), (q, y))]})
        if counted and not model:
            if p and q:
                job = share(p["runs"], x["runs"], q["runs"], y["runs"], more_is_good=True)
            else:
                coded = TOKEN.search(f"{agent} {step}") or any(TOKEN.search(f"{k[0]} {k[1]}") for k in (new if p else old))
                job = {"says": "gone" if p and not coded else "missing",
                       "why": f"Only the {'Before' if p else 'After'} report has {step}. Either no run reached it in the other report, or it has another name there."}
            goals.append({"agent": agent, "step": step, "job": job, "answer": _answer(cost, failed, job, step, few)})
    steps.sort(key=lambda s: -max(s["cost"]))
    goals.sort(key=lambda g: (g["step"], g["agent"] or ""))
    hidden = any(s["only"] and TOKEN.search(f"{s['agent']} {s['step']}") for s in steps)
    return {
        "workflow": name, "workflows": both, "runs": [x["runs"], y["runs"]], "counted": counted, "margin": MARGIN,
        "cost": cost, "calls": [x["calls"], y["calls"]], "failed": failed, "steps": steps, "goals": goals,
        "answer": _answer(cost, failed, None, None, few, bool(goals)), "hidden": hidden,
        "fixes": _fixes(a, name, x["cost"] - y["cost"]),
    }


def mark(report: Any, finding: Any, made: Any) -> None:
    """Remember that the user made the fix of a finding, or didn't."""
    if not isinstance(finding, str) or not isinstance(made, bool):
        raise TypeError("say which finding, and whether it was made")
    try:
        Report(kept.read(report), REAL).row(finding)
    except ToolProblem as exc:
        raise ValueError(str(exc)) from None
    if made and len({*kept.done(report), finding}) > MAX_PLAN:
        raise ValueError(f"mark up to {MAX_PLAN} fixes: their saving together can't be worked out for more")
    kept.set_done(report, finding, made)
