"""Put your own names back into a report from the AI Agent Profiler.

``prepare`` keeps a name list on this machine -- each pseudonym of a
workflow, agent, step, tool or model name next to the name -- in
``$XDG_DATA_HOME/profiler-client/names/`` (``~/.local/share/...``), mode
0600, outside the dataset directory, so it is never uploaded. It holds
names, plus the values of event-log input fields that take only a few
short values (``Names.field_values``); outputs, ids, prompts and any
other input are never written.

``open`` reads a downloaded report JSON, replaces every pseudonym it finds
in the name lists, and writes a self-contained HTML page you can read or
print to PDF. Nothing is sent anywhere. A pseudonym is a keyed hash, so
one from another dataset never matches by mistake.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from . import page as shared
from .pseudonym import TOKEN

NAME_LIST_VERSION = 1


def name_list_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "profiler-client" / "names"


def last_report_path() -> Path:
    """The copy of the report the client showed last, which ``mcp`` reads when the user names no file."""
    return name_list_dir().parent / "last-report.json"


def keep_last_report(raw: bytes) -> None:
    """Keep ``raw``, the report JSON as downloaded, in place of the last one, owner-only (0600). Its names stay
    pseudonyms unless the dataset kept them. A disk that can't be written doesn't stop the report being shown."""
    path = last_report_path()
    part = path.with_name(f"{path.name}.{os.getpid()}.part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        part.unlink(missing_ok=True)
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
            f.write(raw)
        os.replace(part, path)  # an agent reading it never sees half a report
    except OSError:
        for old in (part, path):  # the report before this one would be taken for the last
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass


def write_private(directory: Path, payload_sha256: str, data: dict) -> Path:
    """Write ``<payload_sha256>.json`` in ``directory``, owner-only (0600)."""
    if not re.fullmatch(r"[a-f0-9]{64}", payload_sha256):
        raise ValueError("payload_sha256 must be a lowercase SHA-256 hex digest")
    return write_owner_only(directory / f"{payload_sha256}.json", json.dumps(data, ensure_ascii=False, sort_keys=True))


def write_owner_only(path: Path, text: str, mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def write_name_list(payload_sha256: str, names: dict[str, str], directory: Path | None = None) -> Path:
    return write_private(directory or name_list_dir(), payload_sha256,
                         {"version": NAME_LIST_VERSION, "payload_sha256": payload_sha256, "names": names})


def read_name_lists(directory: Path | None = None, payload_sha256: str | None = None) -> dict[str, str]:
    """The name mapping for one payload, by its hash.

    Without a valid ``payload_sha256`` this returns nothing: a report that
    carries no hash is never matched against the name lists of *other*
    datasets. (Earlier this merged every list on the machine when no hash
    was given, which could put one dataset's names into another's report.)
    """
    directory = directory or name_list_dir()
    names: dict[str, str] = {}
    if not isinstance(payload_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", payload_sha256):
        return names
    try:
        data = json.loads((directory / f"{payload_sha256}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return names
    if (isinstance(data, dict) and isinstance(data.get("names"), dict)
            and data.get("payload_sha256") == payload_sha256):
        names.update({k: v for k, v in data["names"].items()
                      if isinstance(k, str) and isinstance(v, str) and TOKEN.fullmatch(k)})
    return names


def forget_name_lists(directory: Path | None = None, payload_sha256: str | None = None,
                      *, everything: bool = False) -> int:
    """Delete name lists on this machine and return how many were removed:
    all of them with ``everything``, or the one for ``payload_sha256``."""
    directory = directory or name_list_dir()
    if not directory.is_dir():
        return 0
    if everything:
        paths = sorted(directory.glob("*.json"))
    elif isinstance(payload_sha256, str) and re.fullmatch(r"[a-f0-9]{64}", payload_sha256):
        path = directory / f"{payload_sha256}.json"
        paths = [path] if path.exists() else []
    else:
        return 0
    for path in paths:
        path.unlink()
    return len(paths)


def decisions_dir() -> Path:
    """What the user decided about findings on the Analyze page, one file per report (see decisions.py)."""
    return name_list_dir().parent / "decisions"


def task_dir(report: str) -> Path:
    """The task that Run gave a coding agent, with the real names in it, for one report (see run_task.py)."""
    return decisions_dir().parent / "tasks" / report


def read_decisions(path: Path) -> dict:
    """One report's file, or nothing when it isn't there or isn't one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    good = isinstance(data, dict) and isinstance(data.get("datasets"), list) and isinstance(data.get("decisions"), dict)
    return data if good else {}


def forget_decisions(payload_sha256: str | None = None, everything: bool = False) -> int:
    """Delete the decisions about every report, or about the reports made from one dataset. Returns how many files."""
    paths = [p for p in sorted(decisions_dir().glob("*.json"))
             if everything or (payload_sha256 and payload_sha256 in read_decisions(p).get("datasets", []))]
    for path in paths:
        path.unlink()
        shutil.rmtree(task_dir(path.stem), ignore_errors=True)
    return len(paths)


NAME_MAP_FORMAT = "openly7-name-map"
NAME_MAP_VERSION = 1


def name_map(hashes: list[str], directory: Path | None = None) -> dict:
    """The name map for a report's datasets: the same pseudonym-to-name pairs ``open`` restores from,
    for those datasets only. It stays on this machine. The Openly7 page doesn't load it; a page that
    does swaps the names in the browser (report.js ``restoreNames``) and never sends them."""
    names: dict[str, str] = {}
    listed = []
    for digest in hashes:
        found = read_name_lists(directory, digest)
        if found:
            listed.append(digest)
            names.update(found)
    return {"format": NAME_MAP_FORMAT, "version": NAME_MAP_VERSION, "datasets": listed, "names": names}


def translate(value: Any, names: dict[str, str], found: set[str], missing: set[str]) -> Any:
    """``value`` with every known pseudonym replaced, in strings and in keys."""
    def sub(match) -> str:
        token = match.group(0)
        if token in names:
            found.add(token)
            return names[token]
        missing.add(token)
        return token

    if isinstance(value, str):
        return TOKEN.sub(sub, value)
    if isinstance(value, list):
        return [translate(v, names, found, missing) for v in value]
    if isinstance(value, dict):
        return {translate(k, names, found, missing): translate(v, names, found, missing) for k, v in value.items()}
    return value


# --- the HTML page: drawn by report.js, the same renderer as the web report ---

STATIC = shared.STATIC

def _script_json(value: Any) -> str:
    """JSON that can sit inside a <script> element: no "<" can close it early."""
    return (json.dumps(value, ensure_ascii=False)
            .replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _pick(value: Any, keys: tuple[str, ...]) -> dict:
    return {k: value[k] for k in keys if k in value} if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def view(report: dict) -> dict:
    """Only the fields report.js draws. The page holds restored names, and a finding's
    matched inputs (``inputs``, ``groups``) are never drawn, so they are never written.
    A dataset overview keeps its rows and each workflow's report, each viewed the same way."""
    overview, reports = report.get("overview"), report.get("reports")
    screens = report.get("new_screens") is True
    if isinstance(overview, dict) and isinstance(reports, dict):
        return {
            "overview": {
                "workflows": [_pick(r, ("name", "runs", "spend", "replaceable", "share", "findings", "highest_risk"))
                              for r in _list(overview.get("workflows")) if isinstance(r, dict)],
                "totals": _pick(overview.get("totals"), ("spend", "replaceable", "share", "findings")),
                **_pick(overview, ("risk_labels",)),
                # savings held out of the headline because model outputs weren't recorded (a line beside it)
                "held_unrecorded": _held(overview.get("held_unrecorded")),
                # the risk tiers' counts and savings (the savings overview and the risk tiles)
                **({"risk_totals": {risk: _pick(t, ("count", "counted", "saving"))
                                    for risk, t in overview["risk_totals"].items() if isinstance(t, dict)}}
                   if isinstance(overview.get("risk_totals"), dict) else {}),
            },
            "reports": {name: _workflow_view(r, screens) for name, r in reports.items() if isinstance(r, dict)},
            "grade": _pick(report.get("grade"), ("grade", "word")) or None,
            **_new_screens(report),
        }
    return {**_workflow_view(report, screens), **_new_screens(report)}


_WORK = ("agents", "main", "top", "more", "tools", "tools_more")


def _new_screens(report: dict) -> dict:
    """Whether the report has Conversations and Expensive runs turned on, and the numbers Conversations draws: names,
    counts, tokens and costs, and a short code per conversation. Without ``new_screens`` nothing of it is written."""
    if report.get("new_screens") is not True:
        return {}
    c = report.get("conversations")
    if not isinstance(c, dict):
        return {"new_screens": True}

    def work(x: dict) -> dict:
        return {"work": _pick(x.get("work"), _WORK)}

    return {"new_screens": True, "conversations": {
        **_pick(c, ("count", "multi", "cost", "unpriced", "top")),
        "requests": [{**_pick(r, ("n", "plus", "conversations", "count", "calls", "cost", "input", "carried", "ratio")), **work(r)}
                     for r in _list(c.get("requests")) if isinstance(r, dict)],
        "rows": [{**_pick(r, ("code", "cost", "requests")),
                  "cells": [{**_pick(x, ("calls", "cost", "input", "carried", "workflow")), **work(x)}
                            for x in _list(r.get("cells")) if isinstance(x, dict)]}
                 for r in _list(c.get("rows")) if isinstance(r, dict)]}}


def _expensive_runs(report: dict) -> dict:
    """The Expensive runs screen's numbers: averages over runs, by step and by agent, never one run's own."""
    x = report.get("expensive_runs")
    if not isinstance(x, dict):
        return {}
    part = ("cost", "extra", "more", "tenths", "rest")

    def steps(p: dict) -> list:
        return [_pick(s, ("agent", "step", "extra", "cost", "calls", "input")) for s in _list(p.get("steps")) if isinstance(s, dict)]

    by_agent = x.get("by_agent")
    return {"expensive_runs": {
        **_pick(x, ("runs", "count", "share", "agents", "unpriced", *part)), "steps": steps(x),
        "by_agent": {a: {**_pick(p, part), "steps": steps(p)} for a, p in by_agent.items() if isinstance(p, dict)}
        if isinstance(by_agent, dict) else {}}}


def _usage(action: dict) -> dict:
    """A step's tokens and the models behind them (each model's calls and tokens), when the result has them:
    numbers and model names only. An older result has neither, and the step row is drawn as before."""
    out: dict = {}
    if isinstance(action.get("tokens"), dict):
        out["tokens"] = _pick(action["tokens"], ("input", "output"))
    if isinstance(action.get("models"), list):
        out["models"] = [_pick(m, ("model", "calls", "input", "output")) for m in action["models"] if isinstance(m, dict)]
    return out


def _held(held: Any) -> dict | None:
    return _pick(held, ("cost", "share", "findings", "text")) or None


def _workflow_view(report: dict, screens: bool = False) -> dict:
    summary = _pick(report.get("summary"), ("totals", "notes", "replaceable", "risk_labels", "highest_risk"))
    summary["held_unrecorded"] = _held(_pick(report.get("summary"), ("held_unrecorded",)).get("held_unrecorded"))
    risk_totals = _pick(report.get("summary"), ("risk_totals",)).get("risk_totals")
    if isinstance(risk_totals, dict):
        summary["risk_totals"] = {risk: _pick(t, ("count", "counted", "saving"))
                                  for risk, t in risk_totals.items() if isinstance(t, dict)}
    # every finding, for Costs and findings and the savings overview: what it is, where, its saving and risk, and
    # whether the headline counts it; never its inputs or outputs
    if "findings" in _pick(report.get("summary"), ("findings",)):
        summary["findings"] = [
            _pick(f, ("type", "title", "nodes", "action", "saving", "observations", "risk", "risk_reasons",
                      "counted", "covered_by", "held_out", "agent"))
            for f in _list(report["summary"]["findings"]) if isinstance(f, dict)]
    if "next_steps" in _pick(report.get("summary"), ("next_steps",)):
        summary["next_steps"] = [
            _pick(n, ("step", "do", "type", "title", "nodes", "saving", "risk", "risk_reasons", "observations", "lookup_entries",
                     "consistency", "covered_cost"))
            for n in _list(report["summary"]["next_steps"]) if isinstance(n, dict)]
    summary["opportunities"] = [
        {**_pick(o, ("type", "nodes", "title", "saving", "observations", "action", "agents",
                     "repeated_calls", "repeated_latency_ms", "consistency", "covered_cost")),
         "identity": _pick(o.get("identity"), ("agent",)),
         # a call agents also repeat between them within a run: which agents, in how many runs
         **({"between_agents": _pick(o["between_agents"], ("agents", "runs"))} if isinstance(o.get("between_agents"), dict) else {}),
         # a decision that is one lookup: how many inputs it holds, not the inputs themselves
         **({"lookup_entries": sum(1 for b in o["by_input"] if isinstance(b, dict) and b.get("confirmed") is True)}
            if isinstance(o.get("by_input"), list) else {})}
        for o in _list(_pick(report.get("summary"), ("opportunities",)).get("opportunities")) if isinstance(o, dict)]
    evidence = ("occurrences", "unique_inputs", "repeated_inputs", "repeated_observations", "determinism_confidence")
    by_agent = _pick(report.get("mine"), ("by_agent",)).get("by_agent")
    mine = {"by_agent": {agent: {"actions": [
        {**_pick(a, ("node", "occurrences", "total_cost", "decision_cost", "classification")), "evidence": _pick(a.get("evidence"), evidence),
         **_usage(a)}
        for a in _list(_pick(by, ("actions",)).get("actions")) if isinstance(a, dict)]}
        for agent, by in (by_agent.items() if isinstance(by_agent, dict) else ())}}
    observe = _pick(report.get("observe"), ("selected_workflow",))
    observe["workflows"] = [_pick(w, ("name", "num_runs")) for w in _list(_pick(report.get("observe"), ("workflows",)).get("workflows"))]
    graph = report.get("graph")
    # the held-out check: each finding's entry, joined by its row; an object of entries, or nothing. Never its input
    # slice (`where`), as for next steps: a card then joins on type and steps alone, and is left as it is when
    # that matches more than one entry
    entries = _pick(report.get("holdout_replay"), ("entries",)).get("entries")
    holdout = {"holdout_replay": {"entries": {
        k: _pick(e, ("row", "type", "nodes", "matched", "mismatched", "not_covered", "held_out_runs", "result",
                     "reason", "evidence", "bar"))
        for k, e in entries.items() if isinstance(e, dict)}}} if isinstance(entries, dict) else {}
    return {
        "mode": report.get("mode"),
        **holdout,
        **_capacity_view(report),
        **(_expensive_runs(report) if screens else {}),
        "summary": summary,
        "mine": mine,
        "observe": observe,
        "grade": _pick(report.get("grade"), ("grade", "word")) or None,
        "availability": {"graph": _pick(_pick(report.get("availability"), ("graph",)).get("graph"), ("available", "code")) or None},
        "graph": {
            "run_count": graph.get("run_count"),
            "nodes": [_pick(n, ("id", "step", "kind", "agent", "occurrences", "cost")) for n in _list(graph.get("nodes"))],
            "edges": [{**_pick(e, ("from", "to", "kind", "transition_count", "distinct_run_count", "fork", "loop")),
                       # only the event ids, for show-event: a pseudonym never restored, nothing of the call
                       "evidence_sample": [{"event_id": x["event_id"]} for x in _list(e.get("evidence_sample"))
                                           if isinstance(x, dict) and TOKEN.fullmatch(str(x.get("event_id")))]}
                      for e in _list(graph.get("edges"))],
            # agents, decisions and how they link: ids, counts, costs and the map's positions only
            "agent_graph": _pick(graph.get("agent_graph"), ("router", "agents", "decisions", "links", "layout")) or None,
        } if isinstance(graph, dict) else None,
        "data_quality": {"gaps": [_pick(g, ("key", "label", "status", "effect", "unpriced"))
                                  for g in _list(_pick(report.get("data_quality"), ("gaps",)).get("gaps"))]},
    }


def _capacity_view(report: dict) -> dict:
    """The capacity view's numbers (report.js ``renderCapacity``): the size per run and per agent, how it moves
    with the assumed value of a call, and which inputs came from the traces. Only the fields it reads; the
    solve's working and the notes written for developers are never written to the page."""
    profile, formula = report.get("profile"), report.get("formula")
    if not isinstance(profile, dict) or not _pick(profile.get("x"), ("x",)):
        return {}
    out = {"x": _pick(profile.get("x"), ("x",)), "y": _pick(profile.get("y"), ("y",)),
           "sensitivity": [{**_pick(s, ("ratio",)), "x": _pick(s.get("x"), ("x",))}
                           for s in _list(profile.get("sensitivity")) if isinstance(s, dict)]}
    agents = _pick(profile.get("by_agent"), ("agents",)).get("agents")
    if isinstance(agents, list):
        out["by_agent"] = {"agents": [_pick(a, ("agent", "demand", "x")) for a in agents if isinstance(a, dict)]}
    defaults = _pick(formula, ("defaults",)).get("defaults")
    provenance = _pick(defaults, ("provenance",)).get("provenance")
    return {"profile": out, "formula": {
        "used": _pick(_pick(formula, ("used",)).get("used"), ("unit_cost", "unit_value", "capacity_headroom", "demand_model")),
        "defaults": {
            **_pick(defaults, ("demand_model",)),
            "usage_stats": _pick(_pick(defaults, ("usage_stats",)).get("usage_stats"), ("count", "p50", "max")),
            "provenance": {k: _pick(provenance[k], ("label",))
                           for k in ("unit_cost", "unit_value", "capacity_headroom", "max_demand")
                           if isinstance(provenance, dict) and k in provenance},
        }}}


def _names_shown(value: Any, key: str = "") -> set[str]:
    """The pseudonyms the page shows as names: workflow, agent, step, tool and model names left unrestored.
    Event ids (never restored, only for show-event) and the pseudonymized output values inside a finding's
    action are not names, so they don't count."""
    if key in ("event_id", "action"):
        return set()
    if isinstance(value, str):
        return set(TOKEN.findall(value))
    if isinstance(value, list):
        return set().union(*(_names_shown(v, key) for v in value))
    if isinstance(value, dict):
        return set().union(*(_names_shown(k) | _names_shown(v, k) for k, v in value.items()))
    return set()


def render_html(report: dict, title: str, restored: int | None = None, source: str | None = None,
                app: bool = False, kept: str | None = None) -> str:
    """The report as one self-contained page. ``app``: the running app shows it, so its menu also has
    New report, My reports, Analyze, Connect your coding agent and Download JSON, which a saved copy has no app to
    answer. ``kept``: the id of the report when it was opened from My reports."""
    # say in the header what is on screen: your names, names as they were sent, or pseudonyms. Don't claim
    # "your own names" with nothing restored, and don't claim pseudonyms are shown when the names were sent as
    # they are (prepare --keep-names): count only the names the page draws, not ids or output values
    page = view(report)
    shown = len(_names_shown(page))
    meta = ["Opened on your machine"]  # with names restored, the header's chip says so
    if restored and shown:
        meta.append(f"{shown:,} name{'' if shown == 1 else 's'} not matched, shown as pseudonyms")
    elif not restored:
        meta.append("no names restored, pseudonyms shown" if shown else "names shown as they were sent")
    download = (f'<a class="tool" href="/report.json{f"?id={kept}" if kept else ""}" download="report.json" title="Keeps pseudonyms; profiler-client open '
                f'report.json shows it with your names">{shared.DOWNLOAD}Download JSON</a>')
    top = shared.top(
        new=f'<a class="tool" href="/">{shared.NEW}New report</a>' if app else "",
        rows=(f'<a class="tool row" href="/reports">{shared.REPORTS}My reports</a>'
              f'<a class="tool row" href="/analyze">{shared.ANALYZE}Analyze</a>'
              f'<a class="tool row" href="/analyze#agent">{shared.AGENT}Connect your coding agent</a>' if app else "")
        + '<div id="partsWrap" hidden><h2>This report</h2><div id="parts"></div></div>',
        foot=(download if app else "") + f'<button class="tool" id="print" type="button">{shared.PRINT}Print or save as PDF</button>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(TOKEN.sub(lambda m: m.group(0)[:9], title))}</title>
{shared.head(shared.static("report.css"))}</head>
<body>
{top}
<main class="wrap">
<article class="sheet" id="report"><noscript>This report is drawn by a script in this file. Allow scripts for this local page to see it.</noscript></article>
</main>
<script type="application/json" id="report-data">{_script_json({"report": page, "name": title, "meta": meta, "source": source, "restored": bool(restored)})}</script>
<script>
{shared.static("page.js")}
</script>
<script>
{shared.static("report.js")}
</script>
<script>
(function () {{
  const page = JSON.parse(document.getElementById('report-data').textContent);
  OpenlyPage.report(document.getElementById('report'), page.report, {{ name: page.name, meta: page.meta, showEvent: page.source, restored: page.restored, brand: true }});
  document.getElementById('print').addEventListener('click', () => {{ OpenlyPage.close(); window.print(); }});
}})();
</script>
</body></html>
"""
