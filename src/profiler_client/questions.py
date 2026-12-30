"""The questions the Analyze page offers about a report, picked from the report itself. No LLM is asked for them.

A question holds codes, never a name of the report, like everything else that is sent (``analyze.Names``). The page
shows the names in their place, and sends the question only when the user picks it.
"""
from __future__ import annotations

from typing import Any

from .mcp_server import Report, Tools

FIRST = 5  # offered before the first question
NEXT = 3  # and after an answer

MONEY = "Where does most of the money go?"
REPEATS = "Which calls repeat themselves?"
FIX = "What should I fix first?"
RISK = "Which savings are low risk, and which need review?"
NO_SAVING = "Why does the report count no savings?"
TRUST = "How reliable are these numbers?"
TOGETHER = "What do I save if I do the first two fixes together?"
FLOW = "How do my agents hand work to each other?"


def about(report: Report, tools: Tools, names_lost: bool) -> list[str]:
    """Every question worth asking about ``report``, the best ``FIRST`` of them first. With ``names_lost`` the user would
    see only codes, so no question is about one agent or step."""
    numbers = range(1, len(report.workflows) + 1)
    flows = [tools.show_flow(workflow=n) for n in numbers]
    findings = [(n, f) for n in numbers for f in report.findings(n)]

    def where(number: int) -> str | None:
        """Which workflow, when there are several: without it the LLM looks at the one that spends the most."""
        return f" in {name}" if (name := _whole(report.shown.name(report.workflows[number - 1][0]))) else None

    def one(text: str, name: Any, number: int) -> str | None:
        place = where(number) if len(numbers) > 1 else ""
        return None if names_lost or place is None or not _whole(name) else text.format(name) + place + "?"

    loops = [(n, link) for n, flow in zip(numbers, flows) for link in flow.get("links", []) if link.get("loop") and link.get("to_agent")]
    loop = None
    if loops:
        number, link = max(loops, key=lambda x: (x[1]["loop"].get("repeats_cost_usd") or 0, x[1]["loop"].get("runs") or 0))
        cost = link["loop"].get("repeats_cost_usd")
        loop = one("What does it cost when work comes back to {}" if cost else "How often does work come back to {}", link["to_agent"], number) \
            or ("Where do agents loop, and what does it cost?" if cost else "Where do agents loop?")

    unstable = None
    if hidden := [(n, f) for n, f in findings if f.get("type") == "REVIEW_HIDDEN_STATE" and isinstance(f.get("nodes"), list) and f["nodes"]]:
        number, finding = max(hidden, key=lambda x: x[1]["observations"] if isinstance(x[1].get("observations"), (int, float)) else 0)
        unstable = one("Why does {} give different results for the same input", report.shown.name(finding["nodes"][0]), number)

    saves = any(report.replaceable(n) for n in numbers)
    fixes = len(tools.list_findings(limit=1)["fix_first"])
    asks = [MONEY, loop or REPEATS, FIX, RISK if saves else NO_SAVING, unstable or TRUST,
            TRUST if unstable else None, TOGETHER if saves and fixes > 1 else None, REPEATS if loop else None,
            FLOW if any(flow.get("links") for flow in flows) else None]
    return [text for text in asks if text]


def _whole(name: Any) -> str | None:
    """A name that isn't cut short: a code that was cut stands for nothing."""
    return name if isinstance(name, str) and name and not name.endswith("…") else None
