"""The report page, run in Node with a stand-in for the page: every share of spend it shows for one
step is the same figure, worked out from cost and total cost, on the agent map, the hot spots, the
details panel and the steps table."""
import json
import os
import re
import subprocess
from pathlib import Path

from test_graph import _agent_ev, _decision, _ev

from profiler_client.contract import TraceEvent
from profiler_client.graph import build_graph

JS = Path(__file__).parent.parent / "src" / "profiler_client" / "static" / "report.js"

# a page with no browser: each [data-r] slot keeps what the report writes into it
HARNESS = """
const el = () => { const kids = new Map(); return { innerHTML: '', textContent: '', hidden: false, dataset: {}, style: {},
  classList: { toggle() {}, add() {}, remove() {} }, on: {}, addEventListener(t, f) { this.on[t] = f; }, setAttribute() {}, kids,
  querySelector: sel => { if (/data-r=/.test(sel)) return root.querySelector(sel);  // a workflow's report drawn inside the page (the Workflows tab) fills the page's slots
    if (!kids.has(sel)) kids.set(sel, el()); return kids.get(sel); },
  querySelectorAll: () => [], focus() {}, scrollIntoView() {}, childNodes: [], append() {} }; };
const text = e => [e.innerHTML || e.textContent, ...[...e.kids.values()].map(text)].join('');
const slots = new Map(), root = el(), tools = el();  // .tools: where the host's buttons go
root.querySelector = sel => { const k = (sel.match(/data-r="?([^"\\]]+)/) || [])[1];
  if (!k) return sel === '.tools' ? tools : null; if (!slots.has(k)) slots.set(k, el()); return slots.get(k); };
globalThis.window = {};
globalThis.CSS = { escape: x => x };
require(process.argv[1]);
let input = ''; process.stdin.on('data', d => { input += d; }).on('end', () => {
  // a host that takes declarations; "declare <workflow>" opens that workflow and clicks the first button
  const declared = [], declareReadOnly = process.argv[2] === 'declare' ? (...args) => declared.push(args) : null;
  window.ProfilerReport.render(root, JSON.parse(input), { name: 'wf', declareReadOnly, workflow: process.argv[3] || null });
  if (process.argv[3]) slots.get('steps').on.click({ target: { closest: () => ({ dataset: { declare: '0' } }) } });
  // CLICK: a button's dataset to click in the steps table, after the first draw
  if (process.env.CLICK) slots.get('steps').on.click({ target: { closest: () => ({ dataset: JSON.parse(process.env.CLICK) }) } });
  // TYPED: runs a minute typed into the capacity calculator
  if (process.env.TYPED != null) slots.get('capTop').querySelector('.cap-calc input').on.input({ target: { value: process.env.TYPED } });
  console.log(JSON.stringify({ ...Object.fromEntries([...slots].map(([k, e]) => [k, text(e)])), declared }));
});
"""


def _render(report: dict, *host: str, click: dict | None = None, typed: str | None = None) -> dict:
    env = {**os.environ, **({"CLICK": json.dumps(click)} if click else {}), **({"TYPED": typed} if typed is not None else {})}
    out = subprocess.run(["node", "-e", HARNESS, str(JS), *host], input=json.dumps(report), capture_output=True,
                         text=True, check=True, env=env, encoding="utf-8")
    return json.loads(out.stdout)


def _report() -> dict:
    # route_kyc: 4 calls at $1.462, of $10 in all: 58.48%, which a share stored to three places (0.585) shows as 59%
    events = []
    for run in ("r1", "r2", "r3"):
        events += [_agent_ev(run, f"{run}k", "kyc", "kyc_lookup"), _decision(run, f"{run}d1", "route_kyc", "kyc_lookup", 1.462)]
        d = f"{run}d1"
        if run == "r3":
            events += [_agent_ev(run, f"{run}v", "docs", "validate", d), _agent_ev(run, f"{run}k2", "kyc", "kyc_lookup", f"{run}v"),
                       _decision(run, f"{run}d1b", "route_kyc", "kyc_lookup", 1.462)]
            d = f"{run}d1b"
        events += [_agent_ev(run, f"{run}f", "fraud", "balance", d), _agent_ev(run, f"{run}c", "credit", "score", d),
                   _decision(run, f"{run}d2", "route_checks", "balance + score", 1.384),
                   _agent_ev(run, f"{run}l", "letter", "send", f"{run}d2")]
    graph = build_graph(events, "wf", "invokes")["graph"]
    actions = [{"node": "route_kyc", "total_cost": 5.848, "occurrences": 4},
               {"node": "route_checks", "total_cost": 4.152, "occurrences": 3}]
    return {"availability": {"graph": {"available": True}}, "graph": graph,
            "summary": {"totals": {"cost": 10.0, "runs": 3}, "opportunities": [], "next_steps": []},
            "mine": {"by_agent": {"sup": {"actions": actions}}}}


def test_one_share_of_spend_for_a_step_everywhere_it_is_shown():
    report = _report()
    stored = next(d for d in report["graph"]["agent_graph"]["decisions"] if d["id"] == "route_kyc")["share"]
    assert stored == 0.585  # rounded to three places, it would show as 59%
    page = _render(report)
    box = re.search(r'aria-label="Hot spot 1: route_kyc, ([^ ]+) of spend', page["map"])
    figures = re.search(r'data-an="route_kyc"[^>]*>.*?<text class="f"[^>]*>([^ ]+) ·', page["map"])
    hot = re.search(r'<button type="button" data-an="route_kyc">.*?<span class="k">([^ ]+) of spend', page["map"])
    panel = re.search(r"([0-9<]+%) of spend\.", page["amPanel"])
    table = re.search(r'data-node="route_kyc".*?data-label="Cost">[^<]*<span class="note">([^<]+)</span>', page["steps"], re.DOTALL)
    assert [x and x.group(1) for x in (box, figures, hot, panel, table)] == ["58%"] * 5


def test_print_has_the_hot_spots_then_one_section_per_agent_with_spend():
    page = _render(_report())
    hot = re.findall(r"<tr><td class=\"num\">(\d)</td><td>([^<]+)</td><td class=\"num\">([^<]+)</td>", page["amPrint"])
    assert hot == [("1", "route_kyc", "58%"), ("2", "route_checks", "42%")]
    # only the supervisor has spend; the specialists have neither spend nor findings, so get no section
    assert re.findall(r'<div class="agent"><h3>([^<]+)</h3>', page["amPrint"]) == ["sup"]
    # its two steps have no link between them in the trace: a table, not an empty map
    assert '<table class="tbl agsteps">' in page["pm0"] and "<svg" not in page["pm0"]
    assert re.findall(r'<span class="step">([^<]+)</span>', page["pm0"]) == ["route_kyc", "route_checks"]


def _step(type_, nodes, saving, step="declare"):
    return {"type": type_, "step": step, "nodes": nodes, "observations": 4, "saving": saving, "risk": "low", "risk_reasons": []}


def test_the_summary_gives_the_headline_figure_not_the_sum_of_the_rows_repeats():
    report = _report()
    report["summary"]["replaceable"] = {"cost": 2.5, "findings": 2}
    report["summary"]["opportunities"] = [_step("CACHE_RESULT", ["route_kyc"], 3.0), _step("CACHE_RESULT", ["route_checks"], 1.0)]
    says = _render(report)["says"]
    assert "<b>$2.50</b> (25%) went to calls a rule, a script or a cache could replace, from 2 findings" in says
    assert "$4.00" not in says


def test_two_findings_on_the_same_calls_are_one_card_with_one_amount():
    report = _report()
    report["summary"]["next_steps"] = [_step("CACHE_RESULT", ["route_kyc"], 1.6), _step("CONDITIONAL_LLM_BYPASS", ["route_kyc"], 1.6, "review"),
                                       _step("CACHE_RESULT", ["route_checks"], 0.5)]
    first = _render(report)["first"]
    assert first.count('<li class="card">') == 2
    assert first.count("$1.60") == 1
    assert "Reuse a repeated result, or replace an LLM decision with a rule" in first
    assert 'data-first="2"' in first  # the second card still points at its own next step


def test_where_the_money_went_is_grouped_by_agent_with_the_agent_map_figures():
    report = _report()
    report["mine"]["by_agent"]["kyc"] = {"actions": [{"node": "kyc_lookup", "total_cost": 0, "occurrences": 4}]}
    rows = re.findall(r'<tr class="(agent|fold)">.*?</tr>', _render(report)["steps"])
    assert rows == ["agent", "agent", "fold"]
    steps = _render(report)["steps"]
    assert re.search(r'<th colspan="4" scope="rowgroup"><span class="step">sup</span> <span class="k">\$10\.00, 100% of spend', steps)
    assert "1 more step recorded no cost and no repeats." in steps


def test_handoffs_are_listed_in_run_order():
    rows = re.findall(r'<tr><td data-label="From">([^<]+)</td><td data-label="To">([^<]+)</td>', _render(_report())["handoffs"])
    assert rows == [("route_kyc", "credit"), ("route_kyc", "fraud"), ("route_kyc", "docs"), ("docs", "kyc"), ("route_checks", "letter")]
    assert "back to an earlier agent, 1 pass each" in _render(_report())["handoffs"]


def test_a_return_handoff_row_says_what_its_repeats_cost_only_when_the_graph_gives_an_amount():
    report = _report()
    loop = next(x for x in report["graph"]["agent_graph"]["links"] if x.get("mode") == "return")["loop"]
    loop.update(cost=2.5, cost_per_run=2.5, share_of_cost=0.25)
    assert ("Loop in 33% of runs, repeats cost $2.50: check why it goes back", None) == _todo(report)[("docs", "kyc")]
    loop.update(cost=None, cost_per_run=None, share_of_cost=None)
    assert ("Loop in 33% of runs: check why it goes back", None) == _todo(report)[("docs", "kyc")]


def _todo(report: dict) -> dict:
    """The Handoffs table's "What to do", by (from, to): its text, and the finding it opens."""
    rows = re.findall(r'data-label="From">([^<]+)</td><td data-label="To">([^<]+)<.*?data-label="What to do">(?:<button[^>]*data-finding="(\d+)">)?([^<]+)<',
                      _render(report)["handoffs"])
    return {(a, b): (text, int(f) if f else None) for a, b, f, text in rows}


def _found(type_: str, node: str, **more) -> dict:
    return {**_step(type_, [node], 1.0), "counted": True, "held_out": None, "covered_by": None, **more}


def test_each_handoff_says_what_to_do_and_a_rule_only_when_a_finding_backs_it():
    report = _report()
    todo = _todo(report)
    assert todo[("docs", "kyc")] == ("Loop in 33% of runs: check why it goes back", None)
    assert todo[("route_kyc", "credit")] == ("Nothing to do: the choice varies", None)  # it also goes to docs
    assert todo[("route_checks", "letter")] == ("Same choice in every run, but no finding backs a rule yet", None)
    report["summary"]["findings"] = [_found("CACHE_RESULT", "route_checks"), _found("CONDITIONAL_LLM_BYPASS", "route_checks"),
                                     _found("CONDITIONAL_LLM_BYPASS", "route_kyc")]
    todo = _todo(report)
    assert todo[("route_checks", "letter")] == ("Always the same choice: try a rule", 1)
    assert todo[("route_kyc", "credit")] == todo[("route_kyc", "docs")] == ("Same choice for some inputs: try a rule for those", 2)


def test_a_handoffs_held_finding_is_never_offered_as_a_rule_to_try():
    for held, type_, text in (("needs_review", "PARTIAL_LLM_BYPASS", "Mostly the same choice: review before trying a rule"),
                              ("unrecorded", "CONDITIONAL_LLM_BYPASS", "A rule may fit: review the finding first"),
                              ("overlap", "CONDITIONAL_LLM_BYPASS", "Covered by a larger finding: see which")):
        report = _report()
        report["summary"]["findings"] = [_found(type_, "route_checks", counted=False, held_out=held)]
        assert _todo(report)[("route_checks", "letter")] == (text, 0)
    report["summary"]["findings"].append(_found("CONDITIONAL_LLM_BYPASS", "route_checks"))
    assert _todo(report)[("route_checks", "letter")] == ("Always the same choice: try a rule", 1)  # a counted one comes first


def test_a_long_step_name_wraps_on_the_map_and_is_never_cut():
    events = []
    for run in ("r1", "r2"):
        events += [_ev(run, f"{run}a", "llm", cost=1.0), _ev(run, f"{run}b", "approve_transaction_after_review", f"{run}a")]
    report = {"availability": {"graph": {"available": True}}, "graph": build_graph(events, "wf", "invokes")["graph"],
              "summary": {"totals": {"cost": 2.0, "runs": 2}, "opportunities": [], "next_steps": []}, "mine": {"by_agent": {}}}
    page = _render(report)["map"]
    assert "…" not in page
    # the second line is in the title's type; what still overflows is squeezed to the box
    assert re.search(r'<text class="t"[^>]*>approve_</text><text class="t"[^>]*textLength[^>]*>transaction_after_review</text>', page)


def test_a_step_or_agent_with_no_recorded_cost_shows_a_dash_not_zero_dollars():
    report = _report()
    report["mine"]["by_agent"]["kyc"] = {"actions": [{"node": "kyc_lookup", "total_cost": 0, "occurrences": 4}]}
    page = _render(report)
    assert "$0<" not in page["steps"] and "$0," not in page["steps"]
    assert "kyc</span> <span class=\"k\">no cost recorded" in page["steps"]
    assert "$0" not in page["amPrint"] and "$0" not in page["amPanel"]


def test_a_decision_that_follows_from_its_input_is_a_lookup_card():
    report = _report()
    report["summary"]["next_steps"] = [{**_step("CONDITIONAL_LLM_BYPASS", ["route_checks"], 2.5, "replay"), "observations": 1242, "lookup_entries": 6}]
    first = _render(report)["first"]
    assert "Replace an LLM decision with a lookup" in first
    assert "6 different inputs, each always given the same choice, across 1,242 calls." in first


def test_the_page_gets_how_many_inputs_a_lookup_holds_not_the_inputs():
    from profiler_client.report import view
    lookup = {**_step("CONDITIONAL_LLM_BYPASS", ["route_checks"], 2.5), "by_input": [
        {"input": {"tier": "h:secret1"}, "choice": "reject", "observations": 40, "confirmed": True},
        {"input": {"tier": "h:secret2"}, "choice": "approve", "observations": 30, "confirmed": True},
        {"input": {"tier": "h:secret3"}, "choice": "approve", "observations": 2, "confirmed": False}]}
    page = view({"summary": {"opportunities": [lookup], "next_steps": [{**lookup, "lookup_entries": 2}]}})
    assert page["summary"]["opportunities"][0]["lookup_entries"] == 2
    assert page["summary"]["next_steps"][0]["lookup_entries"] == 2
    assert "secret" not in json.dumps(page)


def test_an_agents_llm_turns_are_one_card_and_another_agents_turn_of_the_same_name_its_own():
    report = _report()
    turns = [{"title": "llm_call ← user_prompt", "saving": 2.6, "observations": 1214, "evidence": ""},
             {"title": "llm_call ← send_letter", "saving": 2.5, "observations": 1214, "evidence": ""}]
    sup = {**_step("CONDITIONAL_LLM_BYPASS", ["llm_call ← user_prompt"], 5.1, "review"), "agent": "sup", "turns": turns}
    kyc = {**_step("CONDITIONAL_LLM_BYPASS", ["llm_call ← user_prompt"], 0.4, "review"), "agent": "kyc", "turns": turns[:1]}
    report["summary"]["next_steps"] = [sup, kyc]
    first = _render(report)["first"]
    assert first.count('<li class="card">') == 2
    assert "Replace an LLM decision with a rule: 2 LLM turns of" in first
    assert first.count("$5.10") == 1 and "$2.60" in first and "$2.50" in first
    assert "1 LLM turn of" in first


LABELS = {"low": "Low observational risk — not replay-verified", "medium": "Needs review", "high": "Investigate first"}
RISKS = {"low": {"count": 2, "counted": 2, "saving": 3.5}, "medium": {"count": 5, "counted": 0, "saving": 0},
         "high": {"count": 1, "counted": 0, "saving": 0}}


def test_three_risk_tiles_under_the_headline_with_each_risk_named_in_text():
    report = _report()
    report["summary"].update(replaceable={"cost": 3.5, "findings": 2}, risk_totals=RISKS, risk_labels=LABELS)
    tiles = _render(report)["risks"]
    for text in ("Low risk", LABELS["low"], "$3.50", "2 findings<", "Replay it against past calls",
                 "Needs review", "No saving counted", "5 findings, none in the headline",
                 "Investigate first", "1 finding, none in the headline"):
        assert text in tiles, text
    # Investigate first is counted, not priced
    assert tiles.count("No saving counted") == 1 and tiles.index("Investigate first") > tiles.index("No saving counted")


def test_the_overview_says_the_datasets_risks():
    report = _report()
    data = {"overview": {"workflows": [{"name": "wf", "runs": 3, "spend": 10.0, "replaceable": 3.5, "findings": 2,
                                        "highest_risk": "high"}],
                         "totals": {"spend": 10.0, "replaceable": 3.5, "share": 0.35, "findings": 2},
                         "risk_totals": RISKS, "risk_labels": LABELS},
            "reports": {"wf": report}}
    slots = _render(data)
    assert "Ready to start $3.50" in slots["svLegend"] and "1 finding to investigate" in slots["svInvestigate"]


def test_a_report_without_risk_totals_has_no_tiles():
    # reports made before the server sent risk_totals, and diagnose mode
    assert _render(_report()).get("risks", "") == ""


def test_a_tile_says_how_many_of_its_findings_the_headline_counts():
    report = _report()
    risks = {**RISKS, "medium": {"count": 91, "counted": 13, "saving": 6.97}}
    report["summary"].update(risk_totals=risks, risk_labels=LABELS)
    assert "91 findings, 13 in the headline" in _render(report)["risks"]
    # a result from before the counted figure: the count alone
    report["summary"]["risk_totals"] = {r: {"count": t["count"], "saving": t["saving"]} for r, t in risks.items()}
    assert "91 findings<" in _render(report)["risks"]


def _finding(title, saving, risk="low", counted=True, held_out=None, observations=12, covered_by=None):
    return {"type": "CACHE_RESULT", "title": title, "nodes": [title], "saving": saving, "observations": observations,
            "risk": risk, "risk_reasons": [], "counted": counted, "held_out": held_out, "covered_by": covered_by}


def test_findings_are_listed_counted_first_and_says_why_others_are_held_out():
    report = _report()
    report["summary"].update(risk_labels=LABELS, findings=[
        _finding("fetch_rates", 2.0, held_out="declaration", counted=False),
        _finding("kyc_lookup", 1.5),
        _finding("lookup_again", 0.5, "medium", counted=False, held_out="overlap"),
    ])
    table = _render(report)["steps"]
    assert table.index("kyc_lookup") < table.index("fetch_rates") < table.index("lookup_again")
    assert table.count('class="finding held"') == 2 and "$1.50" in table and "$2.00" in table
    assert "Does this step only read?</b> Not in the headline until you say so: declare it read-only" in table
    assert "a larger finding already counts" in table and "Needs review" in table
    # a host that takes declarations gets a button instead
    hosted = _render(report, "declare")["steps"]
    assert 'data-declare="0"' in hosted and "until you say so" not in hosted


def test_a_workflow_opened_from_the_overview_hands_its_declarations_to_the_host():
    report = _report()
    report["observe"] = {"selected_workflow": "wf"}
    report["summary"].update(risk_labels=LABELS, findings=[_finding("fetch_rates", 2.0, held_out="declaration", counted=False)])
    overview = {"overview": {"workflows": [{"name": "wf", "runs": 3, "spend": 10.0, "replaceable": 0, "findings": 0}],
                             "totals": {"spend": 10.0, "replaceable": 0, "findings": 0}},
                "reports": {"wf": report}}
    out = _render(overview, "declare", "wf")
    assert 'data-declare="0"' in out["steps"] and "until you say so" not in out["steps"]
    assert out["declared"] == [[["fetch_rates"], "wf"]]  # the steps, and which workflow they belong to


def _screen_and_print(table: str) -> tuple[str, list[str]]:
    """The steps table as the screen shows it, and the rows it adds for print only."""
    extra = r'<tr class="[^"]*print-row">.*?</tr>'
    return re.sub(extra, "", table), re.findall(extra, table)


def _with_step(report: dict, *nodes: str) -> dict:
    """The report with these steps in its table."""
    report["mine"] = {"by_agent": {"sup": {"actions": [{"node": n, "occurrences": 4, "total_cost": 1.0} for n in nodes]}}}
    return report


def test_a_closed_steps_findings_are_drawn_for_print_only_and_none_from_older_results():
    report = _with_step(_report(), "step")
    report["summary"].update(risk_labels=LABELS, findings=[_finding("step", 1.0 + i) for i in range(12)])
    table, extra = _screen_and_print(_render(report)["steps"])
    assert len(extra) == 12 and ">12 findings</button>" in table and "$78.00" in table and "In a rule" not in table
    assert not any("data-row" in r for r in extra)  # a link to a finding never goes to a row the screen hides
    table, extra = _screen_and_print(_render(report, click={"finds": "0"})["steps"])
    rows = re.findall(r'<tr data-row="(\d+)"', table)
    assert rows == [str(i) for i in reversed(range(12))] and not extra  # largest first; none is drawn twice
    del report["summary"]["findings"]
    assert "finding" not in _render(report)["steps"]


def _covered() -> dict:
    report = _report()
    report["summary"].update(risk_labels=LABELS, findings=[
        _finding("route_bypass", 0.9),
        _finding("cache_a", 0.2, counted=False, held_out="declaration", covered_by=0),
        _finding("cache_b", 0.1, counted=False, held_out="overlap", covered_by=0),
        _finding("fetch_rates", 0.3, counted=False, held_out="declaration"),
        _finding("no_gain", None, counted=False, held_out="no_saving"),
    ])
    return report


def test_a_finding_whose_step_the_table_does_not_have_is_still_listed():
    table, extra = _screen_and_print(_render(_covered(), "declare")["steps"])
    assert not extra and len(re.findall(r"<tr data-row", table)) == 5  # no step at all: every finding, open
    table, extra = _screen_and_print(_render(_with_step(_covered(), "route_bypass"), "declare")["steps"])
    assert len(extra) == 1 and "route_bypass" in extra[0]
    assert table.index("route_bypass") < table.index("More findings") < table.index("fetch_rates") < table.index("cache_a")


def test_a_finding_a_counted_one_covers_says_so_and_is_not_asked_about():
    table = _render(_covered(), "declare")["steps"]
    rows = {i: r for i, r in re.findall(r'<tr data-row="(\d)"(.*?)</tr>', table, re.DOTALL)}
    assert "held" not in rows["0"] and all('class="finding held"' in rows[i] for i in "1234")
    # declaring a covered one would change nothing, the other already counts its calls
    assert all(rows[i].count("a larger finding already counts these calls") == 1 and "data-declare" not in rows[i] for i in "12")
    assert 'data-declare="3"' in rows["3"] and "No saving counted." in rows["4"]


def test_the_rows_for_print_are_hidden_on_screen():
    css = (JS.parent / "report.css").read_text(encoding="utf-8")
    assert "@media screen { .sheet .allfind tr.print-row { display: none; } }" in css


BY_AGENT = {"mode": "multi_agent", "agents": [{"agent": "kyc", "demand": 3.0, "x": 3.0}, {"agent": "sup", "demand": 5.0, "x": 5.0}]}


def _capacity(report: dict, by_agent=None) -> dict:
    report["profile"] = {"x": {"x": 4.0}, "y": {"y": 4.0}, "by_agent": by_agent, "sensitivity": [
        {"ratio": 1.0, "x": {"x": -0.0}}, {"ratio": 1.5, "x": {"x": 4.0}}, {"ratio": 2.0, "x": {"x": 4.0}}]}
    report["formula"] = {"used": {"demand_model": "p95", "unit_cost": 0.01, "unit_value": 0.02, "capacity_headroom": 2.0},
                         "defaults": {"usage_stats": {"count": 30, "p50": 3.0, "max": 6.0}, "provenance": {
                             "unit_cost": {"label": "DERIVED", "note": "x"}, "unit_value": {"label": "ASSUMED", "note": "x"},
                             "capacity_headroom": {"label": "ASSUMED", "note": "x"}, "max_demand": {"label": "DERIVED", "note": "x"}}}}
    return report


def test_each_workflow_has_a_capacity_view_from_its_own_pipeline_result():
    body = _render(_capacity(_report()))["capBody"]
    assert "<b>4 calls</b> per run" in body and "p95 of 30 runs (median 3 calls, most 6 calls)" in body
    assert "doesn’t change any finding" in body


def test_the_capacity_inputs_say_in_plain_words_which_come_from_the_traces():
    body = _render(_capacity(_report()))["capBody"]
    assert '<td>Cost of a call</td><td data-label="Source">From your traces</td>' in body
    assert '<td>Value of a used call</td><td data-label="Source">Assumed</td><td data-label="How">Traces can’t show it, so it is set to 2× the cost of a call.' in body
    assert "At most 2× the peak" in body and "p95 of calls per run across 30 runs" in body
    assert "unit_cost" not in body and "--" not in body  # the server's notes for developers stay out


def test_a_capacity_size_that_never_moves_is_one_sentence_not_a_table():
    body = _render(_capacity(_report()))["capBody"]
    assert "<b>4 calls holds whether a call is worth 1.5× or 2× what it costs you.</b> Only if a call is worth no more than its cost" in body
    assert "If a used call is worth" not in body and "its cost</td>" not in body
    report = _capacity(_report())
    del report["profile"]["sensitivity"][0]  # nothing tested at a call's own cost: nothing said about it
    body = _render(report)["capBody"]
    assert "4 calls holds" in body and "Only if a call" not in body


def test_capacity_sizes_that_repeat_are_merged_into_one_row():
    report = _capacity(_report())
    report["profile"]["sensitivity"].append({"ratio": 3.0, "x": {"x": 5.0}})  # the size moves: the table shows it
    body = _render(report)["capBody"]
    assert "holds whether" not in body and "3× its cost</td><td class=\"num\" data-label=\"Size for\">5 calls" in body
    assert "1× its cost</td><td class=\"num\" data-label=\"Size for\">None, not worth providing" in body  # the solve's -0
    assert "1.5× to 2× its cost</td><td class=\"num\" data-label=\"Size for\">4 calls" in body and body.count("its cost</td>") == 3
    report["profile"]["sensitivity"] = report["profile"]["sensitivity"][:2]  # one value above the cost proves nothing
    assert "holds whether" not in _render(report)["capBody"]


def test_the_capacity_answer_claims_a_share_of_runs_only_when_the_size_is_that_peak():
    def answer(**used):
        report = _capacity(_report())
        report["formula"]["used"].update(used)
        return re.search(r'<p class="cap-say">(.*?)</p>', _render(report)["capTop"])[1]
    allow = "<b>Allow 4 LLM calls per run.</b>"
    assert answer() == f"{allow} That covers about 95% of your runs."
    assert answer(demand_model="p50") == f"{allow} That covers about 50% of your runs."
    assert answer(demand_model="max") == f"{allow} That covers every run in this dataset."
    for used in ({"unit_value": 0.01}, {"capacity_headroom": 0.5}, {"demand_model": None}):  # the size can be under the peak
        assert answer(**used) == allow


def _range(top: str) -> list[list[str]]:
    """Each line of the calls-per-run graph: its name, then the figures printed beside it."""
    body = re.search(r'<table class="cap-range">.*?<tbody>(.*?)</tbody>', top, re.DOTALL)[1]
    return [[re.search(r'<th scope="row">(.*?)</th>', r)[1], *re.findall(r'<td class="num[^>]*>(.*?)</td>', r)] for r in body.split("<tr")[1:]]


def test_the_capacity_answer_comes_before_the_method_and_in_plain_words():
    page = _render(_capacity(_report(), BY_AGENT))
    for term in ("p95", "headroom", "used call", "median", "Assumed"):
        assert term not in page["capTop"], term
    assert "p95" in page["capBody"]
    said = re.findall(r"<p[ >].*?</p>", page["capTop"], re.DOTALL)
    assert len(said) == 1 and re.sub("<[^>]+>", "", said[0]).count(".") == 2  # one line, two sentences
    src = JS.read_text(encoding="utf-8")
    assert '<details class="cap-how"><summary>How this was worked out</summary><div data-r="capBody">' in src  # closed
    assert src.count("` + S_CAPACITY + `") == 2  # the single report and the Workflows tab


def test_the_capacity_graph_shows_typical_limit_and_largest_with_their_numbers():
    top = _render(_capacity(_report()))["capTop"]
    assert _range(top) == [["This workflow", "3", "4", "6"]]
    for mark, at in (("mid", "50.0%"), ("cut", "66.7%"), ("big", "100.0%")):
        assert f'<i class="{mark}" style="left:{at}"></i>' in top  # on one scale, the largest run at its end
    assert [label in top for label in ("Typical run", "Suggested limit", "Largest run")] == [True] * 3
    assert 'class="cap-line" aria-hidden="true"' in top  # a screen reader gets the numbers, not the drawing


def test_a_capacity_limit_is_a_whole_call_rounded_up():
    for solved, limit in ((110.4, "111"), (4.0000000001, "4"), (0.2, "1")):
        report = _capacity(_report())
        report["profile"]["x"] = {"x": solved}
        page = _render(report)
        assert f"Allow {limit} LLM call{'' if limit == '1' else 's'} per run." in page["capTop"]
        assert _range(page["capTop"])[0][2] == limit
        assert f"<b>{limit} call{'' if limit == '1' else 's'}</b> per run" in page["capBody"]


def test_each_agents_calls_are_bars_most_first_and_none_is_given_a_limit():
    by_agent = {"agents": [{"agent": "kyc", "demand": 3.0, "x": 0.0}, {"agent": "sup", "demand": 6.0, "x": 4.0},
                           {"agent": "idle", "demand": 0.0, "x": 0.0}]}
    page = _render(_capacity(_report(), by_agent))
    bars = re.findall(r'<li><span><span class="step">(.*?)</span>.*?width:([\d.]+)%.*?<b>(.*?)</b></li>', page["capTop"])
    assert bars == [("sup", "100.0", "6 calls"), ("kyc", "50.0", "3 calls")]  # kyc's share of the solve is 0: not shown
    assert "in a busy run" in page["capTop"] and "0 calls" not in page["capTop"] + page["capBody"]
    typical = _capacity(_report(), by_agent)
    typical["formula"]["used"]["demand_model"] = "p50"
    assert "in a busy run" not in _render(typical)["capTop"]
    one = {"agents": by_agent["agents"][:1]}
    assert "cap-agents" not in _render(_capacity(_report(), one))["capTop"]  # one agent: nothing to split


def test_the_capacity_calculator_turns_runs_a_minute_into_calls_a_minute():
    def rates(typed=None):
        out = _render(_capacity(_report()), typed=typed)["capTop"]
        out = out if typed is None else out[out.index("</dl></div>") + len("</dl></div>"):]  # what typing drew again
        return re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", out)
    assert rates() == [("If every run is typical", "<b>30</b> calls a minute"), ("If every run reaches the limit", "<b>40</b> calls a minute")]
    assert [v for _, v in rates("2.5")] == ["<b>8</b> calls a minute", "<b>10</b> calls a minute"]  # whole calls, rounded up
    assert [v for _, v in rates("500")] == ["<b>1,500</b> calls a minute", "<b>2,000</b> calls a minute"]
    for typed in ("", "-1", "abc"):
        assert [v for _, v in rates(typed)] == ["—", "—"]


def test_capacity_with_no_limit_or_no_run_figures_still_reads_correctly():
    report = _capacity(_report())
    report["profile"]["x"] = {"x": -0.0}
    top = _render(report)["capTop"]
    assert "There is no limit to suggest." in top and "Allow" not in top and "cap-calc" not in top
    assert _range(top) == [["This workflow", "3", "—", "6"]] and 'class="cut" style' not in top
    report = _capacity(_report())
    del report["formula"]["defaults"]["usage_stats"]
    top = _render(report)["capTop"]
    assert "Allow 4 LLM calls per run." in top and "cap-range" not in top and "If every run is typical" not in top
    assert "undefined" not in top and "NaN" not in top


def test_the_capacity_graphs_follow_the_theme_the_phone_and_paper():
    css = (JS.parent / "report.css").read_text(encoding="utf-8")
    rules = css[css.index(".sheet .cap-say {"):css.index("\n}", css.index(".sheet .capacity p.peer"))]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgb", rules)  # colours come from the theme, so dark mode has its own
    assert "@media (max-width: 700px)" in rules and "content: attr(data-label)" in rules
    assert "print-color-adjust: exact" in rules
    # the three marks differ in shape, not only in colour
    assert "i.mid { width: 14px; height: 14px; border-radius: 50%" in rules and "i.cut { width: 6px; height: 24px" in rules
    assert re.search(r"i\.big \{[^}]*rotate\(45deg\)", rules)


def test_a_result_without_a_capacity_solve_has_no_capacity_view():
    page = _render(_report())
    assert page["capBody"] == page["capTop"] == ""


def _linked_report(parent_by):
    def llm(run, eid, trigger):
        return TraceEvent(trace_id="t", run_id=run, workflow="wf", agent="a", event_type="decision", model="m",
                          node=f"llm_call ← {trigger}", event_id=eid, trigger=trigger, cost=1.0)
    events = []
    for run in ("r1", "r2"):
        tool = _ev(run, f"{run}t", "search", f"{run}l1").model_copy(update={"parent_by": parent_by})
        events += [llm(run, f"{run}l1", "user_prompt"), tool, llm(run, f"{run}l2", "search")]
    return {"availability": {"graph": {"available": True}}, "graph": build_graph(events, "wf", "invokes")["graph"],
            "summary": {"totals": {"cost": 4.0, "runs": 2}, "opportunities": [], "next_steps": []}, "mine": {"by_agent": {}}}


def test_a_link_from_step_order_is_dashed_ran_next_with_the_step_order_line_and_never_chose():
    page = _render(_linked_report("order"))
    assert 'class="edge k-follows' in page["map"] and "(ran next)" in page["map"]
    assert "ran next: taken from the order steps ran in" in page["map"] and "read the result of: " in page["map"]
    assert "Built from step order within each run. Steps that ran in parallel may appear in sequence." in page["map"]
    assert "chose" not in page["map"]


def test_a_recorded_link_is_chose_and_the_map_has_no_step_order_line():
    page = _render(_linked_report(None))["map"]
    assert "(chose)" in page and "chose: the trace records" in page
    assert "ran next" not in page and "Built from step order" not in page


def _needs_review(**extra):
    return {**_finding("route_checks", None, "medium", counted=False, held_out="needs_review", observations=1223),
            "type": "PARTIAL_LLM_BYPASS", "consistency": 0.8545, "covered_cost": 0.397, **extra}


def test_a_rule_for_most_calls_needs_review_with_its_consistency_and_the_cost_it_covers():
    report = _report()
    report["summary"].update(risk_labels=LABELS, findings=[_finding("kyc_lookup", 1.5), _needs_review()])
    report["summary"]["next_steps"] = [{**_step("PARTIAL_LLM_BYPASS", ["route_checks"], None, "review"),
                                        "observations": 1223, "consistency": 0.8545, "covered_cost": 0.397}]
    report["summary"]["opportunities"] = [{"type": "PARTIAL_LLM_BYPASS", "nodes": ["route_checks"], "title": "route_checks",
                                           "saving": None, "observations": 1223}]
    page = _render(report)
    evidence = "A rule handles 85% of 1,223 calls, the rest falls back to the model. The calls the rule handles cost $0.397."
    for slot in ("steps", "first"):
        assert "Needs review: a rule for most calls" in page[slot] and evidence in page[slot]
    assert "Not in the headline: needs review" in page["steps"] and len(re.findall(r'class="finding held', page["steps"])) == 1
    assert "No saving counted" in page["first"]


def test_the_step_map_marks_a_needs_review_decision_in_words():
    events = []
    for run in ("r1", "r2", "r3"):
        events += [_ev(run, f"{run}a", "lookup"),
                   TraceEvent(trace_id="t", run_id=run, workflow="wf", agent="a", event_type="decision", node="route",
                              event_id=f"{run}d", parent=f"{run}a", model="m", cost=0.01),
                   _ev(run, f"{run}b", "send", f"{run}d")]
    report = {"availability": {"graph": {"available": True}}, "graph": build_graph(events, "wf", "invokes")["graph"],
              "summary": {"totals": {"cost": 0.03, "runs": 3}, "next_steps": [],
                          "opportunities": [{"type": "PARTIAL_LLM_BYPASS", "nodes": ["route"], "title": "route",
                                             "saving": None, "observations": 3}]}}
    page = _render(report)["map"]
    assert 'data-marks="needs review"' in page and "LLM call a rule could handle most of the time" in page


def test_the_page_keeps_a_needs_review_findings_consistency_and_covered_cost():
    from profiler_client.report import view
    o = {"type": "PARTIAL_LLM_BYPASS", "title": "route", "nodes": ["route"], "saving": None, "observations": 20,
         "consistency": 0.85, "covered_cost": 0.17}
    page = view({"summary": {"opportunities": [o], "next_steps": [{**o, "step": "review"}]}})
    for kept in (page["summary"]["opportunities"][0], page["summary"]["next_steps"][0]):
        assert kept["consistency"] == 0.85 and kept["covered_cost"] == 0.17


_ESTIMATED = {"gaps": [{"key": "cost", "label": "Cost", "status": "estimated", "coverage": 0, "effect": "estimated"}]}


def test_an_estimated_cost_is_marked_under_the_headline():
    report = _report()
    report["summary"] = {**report.get("summary", {}), "replaceable": {"cost": 3.5, "findings": 2},
                         "totals": {"cost": 10.0}}
    assert "estimated" not in _render(report)["sub"]
    sub = _render({**report, "data_quality": _ESTIMATED})["sub"]
    assert _words(sub).startswith("$3.50 candidate of $10.00 estimated in this dataset")
    assert '<span class="estimated">Cost estimated from tokens at your prices' in sub


def _words(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


LABEL = re.compile(r'(\$[\d.,]+)(?:</b>)? <span class="mkind" data-kind="(\w+)">\2</span>')


def _labels(html: str) -> list[tuple[str, str]]:
    return LABEL.findall(html)


def test_each_header_money_figure_says_measured_or_candidate():
    """The spend is "measured" (recorded in the traces), the share a rule could replace is "candidate",
    in the headline, the line under it, the totals and the risk tiles; a key line says what each word means."""
    report = _report()
    report["summary"].update(replaceable={"cost": 3.5, "findings": 2}, risk_totals=RISKS, risk_labels=LABELS)
    page = _render(report)
    assert _labels(page["sub"]) == [("$3.50", "candidate"), ("$10.00", "measured")]  # a small sum: share in the head
    assert _labels(page["totals"])[0] == ("$10.00", "measured")
    tiles = _labels(page["risks"])
    assert tiles and {k for _, k in tiles} == {"candidate"}
    assert "measured the cost recorded in your traces" in _words(page["moneyKey"])
    assert "candidate a cost a rule could replace" in _words(page["moneyKey"])
    # $50 and up leads with the sum; the numbers are the ones shown before the labels
    report["summary"].update(replaceable={"cost": 60.0, "findings": 2}, totals={"cost": 200.0, "runs": 3})
    head = _render(report)["head"]
    assert _labels(head) == [("$60.00", "candidate"), ("$200.00", "measured")]
    assert _words(LABEL.sub(r"\1", head)).startswith("$60.00 of the $200.00 this workflow cost")


def test_an_estimated_spend_is_labelled_estimated_not_measured():
    report = _report()
    report["summary"].update(replaceable={"cost": 3.5, "findings": 2})
    page = _render({**report, "data_quality": _ESTIMATED})
    kinds = {k for _, k in _labels(page["sub"] + page["totals"])}
    assert kinds == {"candidate", "estimated"}
    assert "worked out from tokens" in _words(page["moneyKey"])


def test_the_overview_is_marked_when_any_workflows_cost_is_estimated():
    overview = {"overview": {"workflows": [{"name": "wf", "runs": 3, "spend": 10.0, "replaceable": 3.5, "findings": 2}],
                             "totals": {"spend": 10.0, "replaceable": 3.5, "findings": 2}},
                "reports": {"wf": {**_report(), "data_quality": _ESTIMATED}}}
    assert "Cost estimated from tokens" in _render(overview)["svEstimate"]  # under the savings figure
    overview["reports"]["wf"]["data_quality"] = {"gaps": []}
    assert not _render(overview).get("svEstimate")


def test_the_overview_names_the_calls_no_price_covers():
    def overview(*unpriced):
        reports = {f"wf{i}": {**_report(), "data_quality": {"gaps": [{**_ESTIMATED["gaps"][0], **({"unpriced": n} if n else {})}]}}
                   for i, n in enumerate(unpriced)}
        return {"overview": {"workflows": [{"name": w, "runs": 3, "spend": 10.0, "replaceable": 3.5, "findings": 2} for w in reports],
                             "totals": {"spend": 20.0, "replaceable": 7.0, "findings": 4}}, "reports": reports}
    assert "no price" not in _render(overview(0))["svEstimate"]  # only when there are unpriced calls
    assert "1,003 calls have no price, so the spend leaves them out." in _render(overview(1000, 3))["svEstimate"]
    assert "1 call has no price, so the spend leaves it out." in _render(overview(1, 0))["svEstimate"]


def _with_agents(agents, router):
    # the agent line reads only graph.agent_graph; the map is left out so these made-up agents need no layout
    report = _report()
    report["availability"] = {"graph": {"available": False}}
    report["graph"]["agent_graph"] = {"router": router, "agents": [{"id": a, "rank": i} for i, a in enumerate(agents)]}
    return report


def test_the_workflow_report_says_how_many_agents_the_input_has_and_names_the_router():
    names = [f"secret-agent-{i}" for i in range(8)]
    page = _render(_with_agents(names, names[0]))
    assert "The input has 8 agents: 1 router and 7 others." in page["agentcount"]
    assert "secret-agent" not in page["agentcount"]  # a count only, so share-safe labels have nothing to hide
    assert "The input has 7 agents." in _render(_with_agents(names[:7], None))["agentcount"]


def test_the_overview_count_uses_the_same_wording_as_the_workflow_report():
    names = [f"a{i}" for i in range(8)]
    report = _with_agents(names, names[0])
    overview = {"overview": {"workflows": [{"name": "wf", "runs": 3, "spend": 10.0, "replaceable": 0, "findings": 0}],
                             "totals": {"spend": 10.0, "replaceable": 0, "findings": 0}}, "reports": {"wf": report}}
    # the workflow table is gone: the count sits beside the Workflows tab's picker
    assert _render(overview)["wfNote"] == "3 runs · 8 agents: 1 router and 7 others"


def test_one_agent_or_no_agent_graph_has_no_agent_line():
    assert _render(_with_agents(["solo"], "solo"))["agentcount"] == ""
    report = _report()
    del report["graph"]["agent_graph"]
    report["availability"] = {"graph": {"available": False}}
    assert _render(report)["agentcount"] == ""


def test_two_agents_with_a_router_reads_as_one_other():
    assert "The input has 2 agents: 1 router and 1 other." in _render(_with_agents(["r", "b"], "r"))["agentcount"]


def test_the_overview_without_a_router_says_only_the_count():
    names = [f"a{i}" for i in range(7)]
    overview = {"overview": {"workflows": [{"name": "wf", "runs": 3, "spend": 10.0, "replaceable": 0, "findings": 0}],
                             "totals": {"spend": 10.0, "replaceable": 0, "findings": 0}},
                "reports": {"wf": _with_agents(names, None)}}
    assert _render(overview)["wfNote"] == "3 runs · 7 agents"


def test_the_overview_count_follows_the_agent_graph_whenever_there_is_one():
    # one agent in the graph: no agent line on the workflow's report, so none in the overview either
    report = _with_agents(["solo"], None)
    report["mine"]["by_agent"] = {"a": {"actions": []}, "b": {"actions": []}, "c": {"actions": []}}
    overview = {"overview": {"workflows": [{"name": "wf", "runs": 3, "spend": 10.0, "replaceable": 0, "findings": 0}],
                             "totals": {"spend": 10.0, "replaceable": 0, "findings": 0}}, "reports": {"wf": report}}
    assert _render(overview)["wfNote"] == "3 runs"
    assert _render(report)["agentcount"] == ""


def _step_map(nodes: list[tuple], edges: list[tuple]) -> str:
    graph = {"version": 3, "relation": "invokes", "run_count": 3017,
             "nodes": [{"id": i, "kind": kind, "occurrences": n, "cost": 0.0} for i, kind, n in nodes],
             "edges": [{"from": a, "to": b, "kind": kind, "transition_count": n, "distinct_run_count": n} for a, b, kind, n in edges]}
    return _render({"availability": {"graph": {"available": True}}, "graph": graph,
                    "summary": {"totals": {"cost": 0.0, "runs": 3017}, "opportunities": [], "next_steps": []}})["map"]


def _covered_labels(svg: str) -> list[str]:
    """The link labels a step's box covers, or the map's edge cuts (12px mono: 7.2px a character)."""
    width = float(re.search(r'viewBox="0 0 ([\d.]+)', svg)[1])
    boxes = [tuple(map(float, b)) for b in re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)" rx="(?:6|22)"', svg)]
    labels = re.findall(r'<text class="edge-n" x="([-\d.]+)" y="([-\d.]+)" text-anchor="(\w+)">([^<]+)</text>', svg.replace("&lt;", "‹"))
    assert boxes and labels
    bad = []
    for x, y, anchor, text in labels:
        w = 7.2 * len(text)
        left, y = float(x) - {"start": 0, "middle": w / 2, "end": w}[anchor], float(y)
        if left < 0 or left + w > width or any(left < bx + bw and left + w > bx and y - 9 < by + bh and y + 2 > by for bx, by, bw, bh in boxes):
            bad.append(text)
    return bad


def test_no_box_covers_a_link_label_on_the_step_map():
    for many in (1, 1000):  # from "1,464 · 49%" to "1,464,000 · 49%"
        n, some = 3017 * many, 1464 * many
        after = "llm_call ← {}".format
        svg = _step_map(
            [("@prompt", "start", n), (after("user_prompt"), "llm_call", n), ("search", "step", n), (after("search"), "llm_call", n),
             ("account", "step", some), (after("account"), "llm_call", some), ("@reply", "end", n)],
            [("@prompt", after("user_prompt"), "invokes", n), (after("user_prompt"), "search", "invokes", n),
             ("search", after("search"), "reads_result", n), (after("search"), "@reply", "invokes", n - some),
             (after("search"), "account", "invokes", some), ("account", after("account"), "reads_result", some),
             (after("account"), "@reply", "invokes", some)])
        assert f"{some:,} · 49%" in svg
        assert _covered_labels(svg) == []


def test_a_link_past_a_box_keeps_its_label_in_view():
    # a → the reply runs along the first row behind b, the tool it calls in the other runs
    along = _step_map([("@prompt", "start", 9), ("a", "llm_call", 9), ("b", "step", 5), ("c", "llm_call", 5), ("d", "step", 5), ("@reply", "end", 9)],
                      [("@prompt", "a", "invokes", 9), ("a", "b", "invokes", 5), ("a", "@reply", "invokes", 4),
                       ("b", "c", "reads_result", 5), ("c", "d", "invokes", 5), ("d", "@reply", "invokes", 5)])
    assert "4 · 44%" in along
    # p → z runs down the column behind y
    down = _step_map([("p", "step", 9), ("x", "step", 9), ("y", "step", 9), ("z", "step", 9), ("s", "step", 9)],
                     [("p", "x", "invokes", 9), ("s", "y", "invokes", 8), ("s", "z", "invokes", 7), ("x", "z", "follows", 6)])
    assert _covered_labels(along) == []
    assert _covered_labels(down) == []


def _clashing_labels(svg: str) -> list[tuple[str, str]]:
    """The pairs of link labels on the step map that print over each other (12px mono: 7.2px a character)."""
    labels = re.findall(r'<text class="edge-n" x="([-\d.]+)" y="([-\d.]+)" text-anchor="(\w+)">([^<]+)</text>', svg.replace("&lt;", "‹"))
    spans = []
    for x, y, anchor, text in labels:
        w = 7.2 * len(text)
        left = float(x) - {"start": 0, "middle": w / 2, "end": w}[anchor]
        spans.append((left, left + w, float(y), text))
    return [(a[3], b[3]) for i, a in enumerate(spans) for b in spans[i + 1:]
            if a[0] < b[1] and b[0] < a[1] and abs(a[2] - b[2]) < 13]


def test_upright_links_into_one_step_keep_their_labels_apart():
    for many in (1, 1000):
        near, far, back = 2102 * many, 1406 * many, 777 * many
        # the reply sits atop its column; one link climbs to it from the next row, the other from two rows down
        up = [("@prompt", "@reply", "invokes", 1), ("s", "u", "invokes", near), ("t", "v", "invokes", far),
              ("u", "@reply", "invokes", near), ("v", "@reply", "invokes", far)]
        nodes = [("@prompt", "start", near + far), ("s", "step", near), ("t", "step", far),
                 ("u", "llm_call", near), ("v", "llm_call", far), ("@reply", "end", near + far)]
        # and with a link from the bottom row to the middle one, every gap the long link passes is labelled already
        full = up + [("v", "u", "invokes", back)]
        # down the column: a step under the first is reached from the one above it and from the first, past it
        down = [("a", "x", "reads_result", near), ("a", "y", "reads_result", far), ("x", "y", "invokes", back)]
        maps = [(_step_map(nodes, up), up), (_step_map(nodes, full), full),
                (_step_map([("a", "step", near), ("x", "llm_call", near), ("y", "llm_call", near)], down), down)]
        for svg, links in maps:
            assert len(re.findall(r'<text class="edge-n"', svg)) == len(links)  # every link is labelled
            assert _clashing_labels(svg) == []
            assert _covered_labels(svg) == []
        lines = re.findall(r'<path class="edge[^"]*" d="M([\d.]+),[\d.]+ L\1,', maps[2][0])
        assert len(lines) == 3 and len(set(lines)) == 1  # all three run down one line


def _agent_map_hits(svg: str) -> tuple[list[str], list[str]]:
    """The agent map's link labels, and those that print over a box, over each other or off the map (7.2px a character)."""
    width, height = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
    boxes = [tuple(map(float, b)) for b in re.findall(r'<g class="am [^>]*>(?:<title>[^<]*</title>)?<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"', svg)]
    spans, bad = [], []
    for x, y, end, body in re.findall(r'<text class="edge-n" x="([-\d.]+)" y="([-\d.]+)"( text-anchor="end")?>(.*?)</text>', svg):
        lines = re.findall(r"<tspan[^>]*>([^<]+)</tspan>", body) or [body]
        w = 7.2 * max(map(len, lines))
        left = float(x) - (w if end else 0)
        spans.append((left, float(y) - 9, left + w, float(y) + 2 + 14 * (len(lines) - 1), " / ".join(lines)))
    assert boxes and spans
    for i, (x1, y1, x2, y2, text) in enumerate(spans):
        over = [(x, y, x + w, y + h) for x, y, w, h in boxes] + [s[:4] for s in spans[i + 1:]]
        if x1 < 0 or y1 < 0 or x2 > width or y2 > height or any(x1 < c and a < x2 and y1 < d and b < y2 for a, b, c, d in over):
            bad.append(text)
    return [s[4] for s in spans], bad


def test_the_agent_maps_link_labels_cover_no_box_and_no_other_label():
    # code and tests hand work back and forth, so two short level links back run between two boxes side by side;
    # then review hands back to code, from under it
    events = []
    for run in ("r1", "r2"):
        chain = [("code", "edit"), ("tests", "run_tests"), ("code", "edit"), ("tests", "run_tests"),
                 ("review", "check"), ("code", "edit"), ("tests", "run_tests")]
        events.append(_decision(run, f"{run}d", "route_task", "edit", 1.0))
        before = f"{run}d"
        for i, (agent, step) in enumerate(chain):
            events.append(_agent_ev(run, f"{run}e{i}", agent, step, before))
            before = f"{run}e{i}"
        events.append(_decision(run, f"{run}n", "next_round", "done", 1.0))
    report = _report() | {"graph": build_graph(events, "wf", "invokes")["graph"]}
    back = [x for x in report["graph"]["agent_graph"]["links"] if x.get("mode") == "return"]
    assert {(x["from_agent"], x["to_agent"]) for x in back} >= {("code", "tests"), ("tests", "code")}
    labels, bad = _agent_map_hits(_render(report)["map"])
    assert bad == []
    # a label with no room beside its own line says where the link goes
    assert any(text.startswith("back to tests / 100% of runs, ") for text in labels)


def test_a_forward_links_label_that_has_to_move_says_where_its_link_goes():
    report = _report()
    ag = report["graph"]["agent_graph"]
    layout, links = ag["layout"], ag["links"]
    route = next(r for r in layout["routes"] if links[r["links"][0]]["kind"] == "handoff" and links[r["links"][0]]["mode"] != "return")
    box = next(b for b in layout["boxes"] if b["kind"] == "agent")
    assert not any(text.startswith("to ") for text in _agent_map_hits(_render(report)["map"])[0])  # it fits: no need to say
    route["points"] = [[box["x"] + 5, box["y"] + 20], [box["x"] + 5, box["y"] + 40]]  # its label is asked for on a box
    labels, bad = _agent_map_hits(_render(report)["map"])
    assert bad == []
    assert len([text for text in labels if re.match(r"to \S.* / \d+%", text)]) == 1


def test_a_link_label_with_no_clear_room_is_left_out_not_printed_over_a_box():
    report = _report()
    layout = report["graph"]["agent_graph"]["layout"]
    layout["boxes"][0].update(x=0, y=0, w=layout["width"], h=layout["height"])
    page = _render(report)["map"]
    assert 'class="edge' in page and 'class="edge-n"' not in page


def test_a_link_label_that_crosses_a_run_together_frame_stays_unless_it_covers_the_title():
    report = _report()
    layout = report["graph"]["agent_graph"]["layout"]
    frame = {"id": "together:0", "x": 0, "y": 0, "w": layout["width"], "h": layout["height"], "agents": []}

    def drawn(frames):
        layout["frames"] = frames
        return re.findall(r'<text class="edge-n".*?</text>', _render(report)["map"])
    alone = drawn([])
    assert alone and drawn([frame]) == alone  # every label is inside this frame, and none has to move for it
    x, y = map(float, re.search(r'x="([\d.]+)" y="([\d.]+)"', alone[0]).groups())
    assert drawn([{**frame, "x": x - 8, "y": y - 40, "w": 160, "h": 46}])[0] != alone[0]  # its title is right there
