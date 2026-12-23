"""The savings overview, the Openly7 brand and the name map (issue #59), run in Node with a stand-in page.

The fixture is a real overview result over six synthetic agents, prepared by this client without --keep-names, with the
name map ``profiler-client names`` exported for it. Every figure the page shows must add up: the
headline is the workflow rows' sum and the risk tiers' sum, the top actions never exceed the headline
(here they are exactly the ready saving), and the monthly projection's
parts add up to what it shows. And the page must look the same restored on this machine (``open``)
and restored in a browser from the name map (the Openly7 page).
"""
import copy
import gzip
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from profiler_client import cli
from profiler_client.pseudonym import TOKEN
from profiler_client.report import NAME_MAP_FORMAT, render_html, translate, view

STATIC = Path(__file__).parent.parent / "src" / "profiler_client" / "static"
JS = STATIC / "report.js"
DATA = Path(__file__).parent / "data" / "savings-overview"

# a page with no browser: each [data-r] slot keeps what the report writes into it, and whether it's hidden
HARNESS = """
const el = () => { const kids = new Map(); return { innerHTML: '', textContent: '', hidden: false, dataset: {}, style: {},
  value: '', classList: { toggle() {}, add() {}, remove() {} }, on: {}, addEventListener(t, f) { this.on[t] = f; },
  setAttribute(k, v) { this['@' + k] = v; }, kids,
  querySelector: sel => { if (/data-r=/.test(sel)) return root.querySelector(sel);  // a workflow's report drawn inside the page (the Workflows tab) fills the page's slots
    if (!kids.has(sel)) kids.set(sel, el()); return kids.get(sel); },
  querySelectorAll: () => [], focus() {}, scrollIntoView() {}, childNodes: [], append() {} }; };
const text = e => [e.innerHTML || e.textContent, ...[...e.kids.values()].map(text)].join('');
const slots = new Map(), root = el(), tools = el();
root.querySelector = sel => { const k = (sel.match(/data-r="?([^"\\]]+)/) || [])[1];
  if (!k) return sel === '.tools' ? tools : null; if (!slots.has(k)) slots.set(k, el()); return slots.get(k); };
globalThis.window = {};
globalThis.CSS = { escape: x => x };
require(process.argv[1]);
let input = ''; process.stdin.on('data', d => { input += d; }).on('end', () => {
  let data = JSON.parse(input), restore = null;
  if (process.env.NAMES) {  // what the Openly7 page does with a name map the reader loads
    const r = window.ProfilerReport.restoreNames(data, JSON.parse(require('fs').readFileSync(process.env.NAMES, 'utf8')));
    restore = { restored: r.restored, unmatched: r.unmatched, unlisted: r.unlisted, error: r.error };
    if (r.data) data = r.data;
  }
  window.ProfilerReport.render(root, data, JSON.parse(process.env.OPTS || '{}'));
  if (process.env.RUNS) { const s = slots.get('svRuns'); s.value = process.env.RUNS; s.on.input(); }
  const out = Object.fromEntries([...slots].map(([k, e]) => [k, { text: text(e), hidden: e.hidden }]));
  console.log(JSON.stringify({ slots: out, restore }));
});
"""


def _render(data: dict, *, opts: dict | None = None, runs: int | None = None, names: Path | None = None) -> dict:
    env = {**os.environ, "OPTS": json.dumps(opts or {})}
    if runs is not None:
        env["RUNS"] = str(runs)
    if names is not None:
        env["NAMES"] = str(names)
    out = subprocess.run(["node", "-e", HARNESS, str(JS)], input=json.dumps(data), capture_output=True,
                         text=True, check=True, env=env, encoding="utf-8")
    return json.loads(out.stdout)


def _fixture() -> tuple[dict, dict]:
    with gzip.open(DATA / "report.json.gz", "rt", encoding="utf-8") as f:
        report = json.load(f)
    with gzip.open(DATA / "names.json.gz", "rt", encoding="utf-8") as f:
        names = json.load(f)
    return report, names


@pytest.fixture(scope="module")
def fixture():
    return _fixture()


@pytest.fixture(scope="module")
def page(fixture):
    """The page as `profiler-client open` draws it: names restored on this machine, then view()."""
    report, names = fixture
    restored = view(translate(report, names["names"], set(), set()))
    return _render(restored, opts={"brand": True})["slots"]


def _text(slot: dict) -> str:
    # the figures' words, without the measured/candidate label that follows each money figure
    return re.sub(r"<[^>]+>", "", re.sub(r' <span class="mkind"[^>]*>\w+</span>', "", slot["text"]))


def _money(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in re.findall(r"\$([0-9][0-9,]*(?:\.[0-9]+)?)", text)]


def _saves(cards: str) -> list[float]:
    return [float(m) for m in re.findall(r'<p class="fig">Saves \$([0-9.]+)', cards)]


def _counted(report: dict) -> list[dict]:
    return [f for r in report["reports"].values() for f in r["summary"]["findings"] if f.get("counted")]


# --- the figures add up ---------------------------------------------------------------------------

def test_the_headline_is_the_sum_of_the_workflow_rows(fixture, page):
    o = fixture[0]["overview"]
    assert sum(r["replaceable"] for r in o["workflows"]) == pytest.approx(o["totals"]["replaceable"])
    assert sum(r["spend"] for r in o["workflows"]) == pytest.approx(o["totals"]["spend"])
    assert _text(page["svBig"]) == "You could save 22% of your agent costs"
    # under the bar: the saving, the spend, a run now and after, and the runs
    runs, spend, saved = sum(r["runs"] for r in o["workflows"]), o["totals"]["spend"], o["totals"]["replaceable"]
    facts = dict(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", page["svFacts"]["text"]))
    assert facts == {"Could be saved": "$1.78", "Total spend": "$8.23", "Runs in 6 workflows": "343",
                     "Cost per run": f"${spend / runs:.3f} → ${(spend - saved) / runs:.3f}"}
    # the runs in a workflow with a saving, of all the runs: the result doesn't say which runs a finding touched
    saving = sum(r["runs"] for r in o["workflows"] if r["replaceable"] > 0)
    assert (saving, runs) == (229, 343) and "229 of 343 runs are in a workflow with a saving" in _text(page["svCounted"])


def test_the_overview_money_figures_say_measured_or_candidate(fixture, page):
    # the figures read as "could be saved" and "spend"; what each rests on is in the notes at the foot, and an
    # estimated spend says so beside its figure
    key = page["moneyKey"]["text"]
    assert 'data-kind="measured">measured</span> the cost recorded' in key and "candidate</span> a cost a rule could replace" in key
    assert "Total spend</dt>" in page["svFacts"]["text"]
    report = copy.deepcopy(fixture[0])
    for r in report["reports"].values():
        r["data_quality"] = {"gaps": [{"key": "cost", "label": "cost ($)", "coverage": 0, "status": "estimated", "effect": ""}]}
    slots = _render(view(report))["slots"]
    assert "Total spend (estimated)</dt>" in slots["svFacts"]["text"]
    assert 'data-kind="estimated">estimated</span>' in slots["moneyKey"]["text"] and "measured" not in slots["moneyKey"]["text"]


def test_the_headline_is_the_sum_of_the_counted_findings_and_of_the_risk_tiers(fixture, page):
    report = fixture[0]
    rt, total = report["overview"]["risk_totals"], report["overview"]["totals"]["replaceable"]
    assert sum(f["saving"] for f in _counted(report)) == pytest.approx(total)
    assert rt["low"]["saving"] + rt["medium"]["saving"] + rt["high"]["saving"] == pytest.approx(total)
    assert _text(page["svLegend"]) == "The bar: Ready to start $1.32Review first $0.463Needed work $6.45"
    widths = [float(w) for w in re.findall(r"width:([0-9.]+)%", page["svStack"]["text"])]
    spend = report["overview"]["totals"]["spend"]
    assert widths == pytest.approx([100 * v / spend for v in (rt["low"]["saving"], rt["medium"]["saving"], spend - total)], abs=0.01)
    assert rt["low"]["counted"] + rt["medium"]["counted"] == len(_counted(report)) == 10


def test_the_top_actions_are_exactly_the_ready_saving(fixture, page):
    rt = fixture[0]["overview"]["risk_totals"]
    cards = page["svActions"]["text"]
    assert cards.count('class="sv-act"') == 3
    assert cards.count("Ready · low risk") == 3 and "Review first" not in cards
    amounts = _saves(cards)
    assert sum(amounts) == pytest.approx(rt["low"]["saving"], abs=0.002)  # each shown to the tenth of a cent


def _bypass(title: str, calls: int, saving: float) -> dict:
    return {"type": "CONDITIONAL_LLM_BYPASS", "title": title, "nodes": [title], "action": "Replace the LLM call with a rule",
            "observations": calls, "saving": saving, "counted": True, "risk": "medium",
            "risk_reasons": [f"same choice in all {calls} calls, but few calls", "replaces an LLM decision"]}


def _why(findings: list[dict]) -> str:
    total = sum(f["saving"] for f in findings)
    data = {"overview": {"workflows": [{"name": "claims", "runs": 100, "spend": 9.0, "replaceable": total, "share": total / 9,
                                        "findings": len(findings), "highest_risk": "medium"}],
                         "totals": {"spend": 9.0, "replaceable": total, "share": total / 9, "findings": len(findings)}},
            "reports": {"claims": {"summary": {"findings": findings, "totals": {"cost": 9.0}}}}}
    return re.search(r'<p class="where">Why: (.*?)</p>', _render(data)["slots"]["svActions"]["text"]).group(1)


def test_an_action_of_several_findings_counts_the_calls_behind_its_whole_saving():
    why = _why([_bypass("pick_queue", 19, 1.0), _bypass("pick_queue", 17, 0.9), _bypass("pick_queue", 15, 0.8)])
    assert "same choice every time: 51 calls in 3 findings, 15 to 19 in each; replaces an LLM decision." in why
    assert "all 19 calls" not in why


def test_an_action_of_one_finding_keeps_the_findings_own_reasons():
    assert "same choice in all 19 calls, but few calls; replaces an LLM decision." in _why([_bypass("pick_queue", 19, 1.0)])


def test_one_steps_llm_calls_split_by_what_came_before_are_one_action(page):
    first = page["svActions"]["text"].split('class="sv-act"')[1]
    assert "(3 places)" in first and "$0.832" in first
    assert "the prompt" in first and "fetch_diff" in first and "run_linter" in first


def test_actions_never_exceed_the_headline_and_ready_comes_first(fixture):
    # with nothing ready, review-first actions lead, and the empty ready tier isn't listed
    report = copy.deepcopy(fixture[0])
    for f in (f for r in report["reports"].values() for f in r["summary"]["findings"]):
        if f.get("risk") == "low":
            f["risk"] = "medium"
    rt = report["overview"]["risk_totals"]
    rt["medium"] = {k: rt["medium"][k] + rt["low"][k] for k in ("count", "counted", "saving")}
    rt["low"] = {"count": 0, "counted": 0, "saving": 0}
    slots = _render(report)["slots"]
    cards = slots["svActions"]["text"]
    assert "Ready · low risk" not in cards and cards.count("Review first") == 3
    amounts = _saves(cards)
    assert sum(amounts) <= report["overview"]["totals"]["replaceable"] + 1e-9
    assert _text(slots["svLegend"]) == "The bar: Review first $1.78Needed work $6.45"


def test_a_finding_whose_calls_are_already_counted_is_not_on_the_savings_tab(fixture, page):
    report = fixture[0]
    chain = next(f for r in report["reports"].values() for f in r["summary"]["findings"]
                 if f["type"] == "EXTRACT_DETERMINISTIC_SUBSTEP" and f["saving"] > 0.5)
    assert not chain["counted"] and chain["held_out"] == "overlap"
    assert sum(f["saving"] for f in _counted(report)) == pytest.approx(report["overview"]["totals"]["replaceable"])
    shown = "".join(_text(page[k]) for k in ("svBig", "svLead", "svFacts", "svActions", "svLegend", "svInvestigate"))
    assert "$0.570" not in shown and "Script a fixed sequence" not in shown


# --- the headline and the recommendations -----------------------------------------------------------

def test_the_recommendations_are_in_the_order_to_take_them(page):
    cards = page["svActions"]["text"].split('<li class="sv-act">')[1:]
    assert [re.search(r'<p class="k">(.*?)</p>', c)[1] for c in cards] == ["Start here", "Next", "After that"]
    assert "pull-request-review · 3 places" in _text({"text": cards[0]}) and _saves(cards[0]) == [0.832]
    # the steps, the place and the reason are folded inside each card
    for c in cards:
        fold = c[c.index("<details>"):]
        assert "<summary>Show me how</summary>" in fold and "<ol><li>" in fold and "Where: " in fold and "Why: " in fold


def _overview(spend: float, saved: float, runs: int = 4) -> dict:
    return {"overview": {"workflows": [{"name": "wf", "runs": runs, "spend": spend, "replaceable": saved, "findings": 1}],
                         "totals": {"spend": spend, "replaceable": saved, "findings": 1}}, "reports": {"wf": {"summary": {}}}}


def test_a_figure_the_result_cant_back_is_left_out():
    slots = lambda *a: _render(_overview(*a))["slots"]
    none = slots(10.0, 0)
    assert _text(none["svBig"]) == "Nothing to cut here" and none["svStack"]["hidden"] and none["svLegend"]["hidden"]
    assert "→" not in none["svFacts"]["text"] and none["svActionsSec"]["hidden"] and none["svCalc"]["hidden"]
    # under 1%, the headline says the amount; too small to show in the cost of a run, no before and after
    assert _text(slots(10.0, 0.05)["svBig"]) == "You could save $0.050"
    tiny = slots(10.0, 0.0001)
    assert "→" not in tiny["svFacts"]["text"] and tiny["svActionsSec"]["hidden"]


def test_the_foot_says_what_a_million_tokens_cost_on_average():
    data = _overview(10.0, 1.0)
    assert _render(data)["slots"]["svPrice"]["hidden"]  # no token count in the result
    data["reports"] = {"a": {"summary": {"totals": {"tokens": 1_500_000}}}, "b": {"summary": {"totals": {"tokens": 500_000}}}}
    price = _render(data)["slots"]["svPrice"]
    assert not price["hidden"]
    assert _text(price) == "1M tokens cost $5.00 on average here, input and output together (2M tokens in all)."
    # some calls have no cost: the average would come out too low. A cost worked out from the tokens is on every call
    quality = data["reports"]["a"]["data_quality"] = {"gaps": [{"key": "cost", "status": "partial"}]}
    assert _render(data)["slots"]["svPrice"]["hidden"]
    quality["gaps"][0]["status"] = "estimated"
    assert not _render(data)["slots"]["svPrice"]["hidden"]
    # prices per model, and one model used has none: its calls count at no cost, the average would come out too low
    quality["gaps"][0]["unpriced"] = 3
    assert _render(data)["slots"]["svPrice"]["hidden"]
    quality["gaps"][0]["unpriced"] = 0
    assert not _render(data)["slots"]["svPrice"]["hidden"]
    # some calls have a cost but no token count: the average would come out too high
    quality["gaps"].append({"key": "tokens", "status": "partial"})
    assert _render(data)["slots"]["svPrice"]["hidden"]


def test_what_was_held_back_stands_under_the_headline_when_nothing_was_saved():
    data = _overview(10.0, 0)
    data["overview"]["held_unrecorded"] = {"text": "Some savings are held."}
    slots = _render(data)["slots"]
    assert "Some savings are held." in _text(slots["svHeldTop"]) and not slots["svHeldTop"]["hidden"]
    data["overview"]["totals"]["replaceable"] = 2.0
    assert "Some savings are held." in _text(_render(data)["slots"]["svHeld"])


def test_the_foot_links_go_to_the_findings_and_the_calculator():
    source = JS.read_text(encoding="utf-8")
    assert 'data-go="workflows" data-r="svAll">See all findings</button>' in source
    assert 'data-go="calc" data-r="svCalc">Monthly calculator</button>' in source and "if (to) go(to, 'all');" in source


@pytest.mark.parametrize("runs", [100_000, 37_000, 19_000, 2_500, 1_234_567])
def test_the_monthly_projection_adds_up_at_every_volume(fixture, runs):
    report, names = fixture
    slots = _render(view(translate(report, names["names"], set(), set())), runs=runs)["slots"]
    rows = [m for m in re.findall(r"about \$([0-9,]+(?:\.[0-9]+)?) a month", slots["svActions"]["text"])]
    ready = _money(_text(slots["svOutReady"]))[0]
    assert sum(float(r.replace(",", "")) for r in rows) == pytest.approx(ready, abs=0.006)
    # one unit for every figure: all whole dollars, or all cents
    whole = [("." not in r) for r in rows] + ["." not in _text(slots["svOut"]).split()[0]]
    assert len(set(whole)) == 1
    assert _money(_text(slots["svOut"]))[0] >= ready


def test_without_a_volume_the_projection_shows_the_saving_per_run(page):
    assert _text(page["svOut"]) == "$0.0052 per run"
    assert "Type your runs per month" in _text(page["svOutReady"])
    assert "Not a forecast, and nothing has been replayed yet." in _text(page["svNote"])


# --- words, not color alone -------------------------------------------------------------------------

def test_every_risk_is_named_in_words(page):
    pills = re.findall(r'<span class="pill (\w+)">([^<]+)</span>', page["svActions"]["text"] + page["svInvestigate"]["text"])
    assert pills and all(word in {"Ready · low risk", "Review first", "Investigate"} for _, word in pills)
    assert ("invest", "Investigate") in pills
    assert "14 findings to investigate" in _text(page["svInvestigate"])


def test_a_dataset_with_no_cost_says_so_and_shows_no_figures():
    data = {"overview": {"workflows": [{"name": "wf", "runs": 3, "spend": 0, "replaceable": 0, "findings": 0}],
                         "totals": {"spend": 0, "replaceable": 0, "findings": 0}}, "reports": {"wf": {"summary": {}}}}
    slots = _render(data)["slots"]
    assert "No cost is recorded" in _text(slots["svBig"]) and slots["svStack"]["hidden"] and slots["svProj"]["hidden"]
    assert slots["svActionsSec"]["hidden"]


def test_a_result_from_before_risk_tiers_shows_one_bar():
    data = {"overview": {"workflows": [{"name": "wf", "runs": 4, "spend": 10.0, "replaceable": 2.0, "findings": 1}],
                         "totals": {"spend": 10.0, "replaceable": 2.0, "findings": 1}}, "reports": {"wf": {"summary": {}}}}
    slots = _render(data)["slots"]
    assert _text(slots["svLegend"]) == "The bar: Could be saved $2.00Needed work $8.00"
    assert slots["svInvestigate"]["hidden"]


# --- the brand ----------------------------------------------------------------------------------

def test_the_brand_shows_only_when_the_host_asks(fixture):
    data = view(fixture[0])
    shown, plain = _render(data, opts={"brand": True})["slots"], _render(data)["slots"]
    assert not shown["brand"]["hidden"] and not shown["brandFoot"]["hidden"]
    assert plain["brand"]["hidden"] and plain["brandFoot"]["hidden"]  # the Openly7 site has its own header
    assert "Openly7 sees pseudonyms only" in JS.read_text(encoding="utf-8")


def test_open_and_the_app_ask_for_the_brand(fixture):
    page_html = render_html(fixture[0], "report")
    assert "brand: true" in page_html


# --- the same display on both sides: restored here, or in a browser from the name map ---------------

def test_the_report_looks_the_same_restored_here_and_in_a_browser(fixture, tmp_path):
    report, names = fixture
    here = _render(view(translate(report, names["names"], set(), set())))["slots"]
    (tmp_path / "names.json").write_text(json.dumps(names), encoding="utf-8")
    browser = _render(report, names=tmp_path / "names.json")
    assert browser["restore"]["restored"] > 0 and browser["restore"]["unlisted"] == []
    assert browser["slots"] == here


def test_a_name_map_restores_every_name_it_holds(fixture, tmp_path):
    report, names = fixture
    (tmp_path / "names.json").write_text(json.dumps(names), encoding="utf-8")
    shown = json.dumps(_render(report, names=tmp_path / "names.json")["slots"])
    assert not set(TOKEN.findall(shown)) & set(names["names"])  # what stays a pseudonym was never a name


def test_a_name_map_for_another_dataset_restores_nothing(fixture, tmp_path):
    report, names = fixture
    (tmp_path / "other.json").write_text(json.dumps({**names, "datasets": ["f" * 64]}), encoding="utf-8")
    out = _render(report, names=tmp_path / "other.json")
    assert "another dataset" in out["restore"]["error"]
    shown = json.dumps(out["slots"])
    assert not any(name in shown for name in ("pull-request-review", "plan_next_step", "decide_verdict"))
    (tmp_path / "junk.json").write_text(json.dumps({"names": {}}), encoding="utf-8")
    assert "isn’t a name map" in _render(report, names=tmp_path / "junk.json")["restore"]["error"]


def test_the_page_never_hashes_or_sends_anything():
    # names are swapped in the browser from the map, never hashed there and never sent
    source = JS.read_text(encoding="utf-8")
    # (navigator.clipboard, for the Copy buttons, writes to the reader's own clipboard and sends nothing)
    for forbidden in ("crypto", "subtle", "Math.imul", "fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket",
                      "EventSource", "localStorage", "document.cookie", "new Image", "importScripts"):
        assert forbidden not in source, forbidden


def test_the_names_command_exports_this_datasets_map(tmp_path, monkeypatch, transcript_file, capsys):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert cli.main(["prepare", str(transcript_file), "-o", str(tmp_path / "ready")]) == 0
    seal = json.loads((tmp_path / "ready" / "events.jsonl").read_text(encoding="utf-8").splitlines()[0])
    digest = seal["profiler_client_seal"]["payload_sha256"]
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"payload_sha256": digest}), encoding="utf-8")
    assert cli.main(["names", str(report)]) == 0
    exported = json.loads((tmp_path / "report.names.json").read_text(encoding="utf-8"))
    assert exported["format"] == NAME_MAP_FORMAT and exported["datasets"] == [digest] and exported["names"]
    assert "never uploaded" in capsys.readouterr().out
    # a report of another dataset gets nothing, and says so
    report.write_text(json.dumps({"payload_sha256": "e" * 64}), encoding="utf-8")
    assert cli.main(["names", str(report), "-o", str(tmp_path / "x.json")]) == 1
    assert "no name list on this machine" in capsys.readouterr().err and not (tmp_path / "x.json").exists()


# --- view(): what the page is given -------------------------------------------------------------------

def test_view_keeps_what_the_savings_page_and_all_findings_draw(fixture):
    # before #59, view() dropped findings and risk totals, so open never showed All findings or the risk tiles
    viewed = view(fixture[0])
    assert set(viewed["overview"]["risk_totals"]) == {"low", "medium", "high"}
    for report in viewed["reports"].values():
        summary = report["summary"]
        assert "risk_totals" in summary and summary["findings"]
        for f in summary["findings"]:
            assert set(f) <= {"type", "title", "nodes", "action", "saving", "observations", "risk", "risk_reasons",
                              "counted", "covered_by", "held_out", "agent"}


def test_view_keeps_what_marks_an_estimated_cost(fixture):
    # the estimate mark reads the cost gap's status, and the overview its unpriced count: view() dropped
    # the status before, so a page from open was never marked
    report = copy.deepcopy(fixture[0])
    wf = next(iter(report["reports"]))
    report["reports"][wf]["data_quality"] = {"gaps": [{"key": "cost", "label": "cost ($)", "coverage": 0, "status": "estimated",
                                                       "effect": "Cost is estimated.", "unpriced": 7}]}
    (gap,) = view(report)["reports"][wf]["data_quality"]["gaps"]
    assert gap == {"key": "cost", "label": "cost ($)", "status": "estimated", "effect": "Cost is estimated.", "unpriced": 7}
    slots = _render(view(report))["slots"]
    assert not slots["svEstimate"]["hidden"]
    assert "7 calls have no price" in _text(slots["svEstimate"])


# --- findings to investigate: what none means, and where to look -------------------------------

def test_nothing_to_investigate_says_what_that_means():
    # the loan day has no high-risk finding: say so, not "0 findings"
    from test_agent_flow import FLOW, _load
    slots = _render(_load(FLOW))["slots"]
    assert _text(slots["svInvestigate"]) == "Nothing to investigate: no step gave different results for the same input in 16 runs."
    assert "ready" not in slots["svStack"]["text"] and "0 findings" not in _text(slots["svInvestigate"])


def test_each_workflows_report_names_the_steps_to_investigate(fixture, page):
    report, names = fixture
    data = view(translate(report, names["names"], set(), set()))
    found = 0
    for r in data["reports"].values():
        steps = {}
        for f in r["summary"]["findings"]:
            if f["risk"] == "high":
                found += 1
                s = steps.setdefault(f["nodes"][0], {"n": 0, "own": False})
                s["n"] += 1
                s["own"] |= f["type"] == "REVIEW_HIDDEN_STATE"
        if not steps:
            continue
        ranked = sorted(steps.items(), key=lambda kv: (-kv[1]["own"], -kv[1]["n"]))
        tiles = _render(r)["slots"]["risks"]["text"]
        lines = re.findall(r"<li>(.*?)</li>", tiles[tiles.index('<ul class="inv">'):])
        assert len(lines) == min(5, len(ranked)) and all(_text({"text": line}).startswith(step) for line, (step, _) in zip(lines, ranked))
    assert found and f"{found} findings to investigate" in _text(page["svInvestigate"])  # the savings tab counts them all


# --- savings one answer away ---------------------------------------------------------------------

def _held(step, saving, **kw):
    return {"type": "CACHE_RESULT", "title": step, "nodes": [step], "action": "Reuse the first result", "saving": saving,
            "observations": 12, "risk": "medium", "risk_reasons": [], "counted": False, "held_out": "declaration",
            "covered_by": None, **kw}


def test_savings_one_answer_away_are_offered_only_where_they_add(fixture):
    report, names = fixture
    data = view(translate(report, names["names"], set(), set()))
    # every waiting saving in this dataset sits on a step a counted rule already saves: nothing to offer
    assert _render(data)["slots"]["svWaiting"]["hidden"]
    findings = next(r["summary"]["findings"] for r in data["reports"].values() if any(f["counted"] for f in r["summary"]["findings"]))
    counted_step = next(f for f in findings if f["counted"])["nodes"][0]
    findings += [_held("get_price", 0.5), _held("get_price", 0.25),
                 _held("covered", 9.0, covered_by=0), _held("unstable", 9.0, risk="high"),
                 _held(counted_step, 9.0), _held("needs_review", 9.0, held_out="needs_review")]
    line = _text(_render(data)["slots"]["svWaiting"])
    assert "Up to $0.750 more if this step only reads: get_price." in line
    assert "declare it read-only" in line and "$9" not in line


def test_the_live_chart_says_what_its_colors_mean():
    source = JS.read_text(encoding="utf-8")
    assert "this minute cost more than the one before" in source and "the part of each minute’s spend that could be saved" in source
    assert "1 candle = 1 simulated minute" in source and "its last call’s cost against the one before" in source
    assert "cost per call rising" not in source


def test_investigate_lists_steps_whose_own_results_change_before_unsafe_repeats(fixture):
    # a repeat that's only unsafe because results change elsewhere comes after every step that changes its own,
    # however many findings it has
    report, names = fixture
    data = view(translate(report, names["names"], set(), set()))
    one = next(r for r in data["reports"].values() if any(f["type"] == "REVIEW_HIDDEN_STATE" for f in r["summary"]["findings"]))
    own = {f["nodes"][0] for f in one["summary"]["findings"] if f["type"] == "REVIEW_HIDDEN_STATE"}
    one["summary"]["findings"] += [_held("lookup_rates", 0.1, risk="high") for _ in range(9)]
    high = _text(_render(one)["slots"]["risks"])
    assert own and all(high.index(step) < high.index("lookup_rates") for step in own)


# --- a trace with metadata only: "same input" can't be checked ------------------------------------

def _stripped_gaps(recorded: int = 0) -> list[dict]:
    # what the client's own quality check says of tool calls whose inputs weren't recorded (all but `recorded` of 4)
    from profiler_client.contract import Tool, TraceEvent
    from profiler_client.readiness import check_data_quality
    events = [TraceEvent(trace_id=f"t{i}", run_id=f"r{i}", workflow="wf", event_type="tool_call", node="get_rate",
                         tool=Tool(name="get_rate"), latency_ms=12.0, input_state={"rate": "h:" + "0" * 64} if i < recorded else {})
              for i in range(4)]
    gaps = check_data_quality(events)["gaps"]
    status = "partial" if recorded else "missing"
    assert {"key": "tool_input", "status": status}.items() <= next(g for g in gaps if g["key"] == "tool_input").items()
    return gaps


def _loan_with(stripped: set[str], extra: str | None = None, recorded: int = 0) -> dict:
    from test_agent_flow import FLOW
    with gzip.open(FLOW, "rt", encoding="utf-8") as f:
        raw = json.load(f)
    if extra:  # a second workflow, the same day again under another name
        raw["reports"][extra] = copy.deepcopy(raw["reports"]["loan-application"])
        raw["overview"]["workflows"].append({**raw["overview"]["workflows"][0], "name": extra})
    for wf in stripped:
        raw["reports"][wf].setdefault("data_quality", {})["gaps"] = _stripped_gaps(recorded)
    return view(raw)


def test_an_empty_investigate_note_says_it_cant_be_checked_when_inputs_werent_recorded():
    line = _text(_render(_loan_with({"loan-application"}))["slots"]["svInvestigate"])
    assert "Can’t be checked: the inputs to these steps weren’t recorded." in line
    assert "Nothing to investigate" not in line
    # the workflow's own page says the same
    one = _text(_render(_loan_with({"loan-application"})["reports"]["loan-application"])["slots"]["risks"])
    assert "Can’t be checked: the inputs to these steps weren’t recorded." in one and "Nothing to investigate" not in one


def test_with_some_workflows_unrecorded_the_note_says_where_it_couldnt_check():
    line = _text(_render(_loan_with({"second-day"}, extra="second-day"))["slots"]["svInvestigate"])
    assert "Nothing to investigate where inputs were recorded. In 1 of 2 workflows they weren’t, so it can’t be checked there." in line
    # recorded everywhere: the plain sentence
    assert "Nothing to investigate: no step gave different results" in _text(_render(_loan_with(set(), extra="second-day"))["slots"]["svInvestigate"])


def test_inputs_recorded_on_some_calls_are_checked_on_those():
    # part of the inputs recorded: the check ran where they were, so the note keeps its plain sentence
    line = _text(_render(_loan_with({"loan-application"}, recorded=2))["slots"]["svInvestigate"])
    assert "Nothing to investigate: no step gave different results" in line and "Can’t be checked" not in line
