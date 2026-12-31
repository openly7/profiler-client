"""The dataset report's tabs (issue #39): Savings report, Agent flow, Live demo, Workflows and Monthly calculator.

The savings tab says in two lines what the dataset could save and where to start, and has no workflow table; the Workflows tab draws one workflow's report in nested tabs, Capacity only when there is a profile;
the runs-per-month calculator is a tab of its own and still drives the actions' monthly figures.
Run in Node with a stand-in page, as the other report tests are.
"""
import copy
import gzip
import json
import re
import subprocess
from pathlib import Path

import pytest
from test_report_js import _capacity

from profiler_client.report import view

JS = Path(__file__).parent.parent / "src" / "profiler_client" / "static" / "report.js"
DATA = Path(__file__).parent / "data"

# a page with no browser: every [data-r] slot, wherever it is drawn, keeps what the report writes into it.
# ACTIONS run in order: a top tab clicked or a key pressed on it, a nested tab clicked, a "Show on the map"
# button, a volume typed, show(workflow), "See the evidence" or "Show the calls" on a decision, a marked map step.
# The table rows and map steps a slot draws can be found by their data-node; `seen` lists each row or slot scrolled to
# and whether its nested tab was open at that moment (a browser can't scroll to a hidden one)
HARNESS = """
const el = () => { const kids = new Map(); return { innerHTML: '', textContent: '', hidden: false, dataset: {}, style: {},
  value: '', tabIndex: 0, classList: { toggle() {}, add() {}, remove() {}, contains: () => false }, on: {}, attrs: {},
  addEventListener(t, f) { const had = this.on[t]; this.on[t] = had ? e => { had(e); f(e); } : f; },
  setAttribute(k, v) { this.attrs[k] = String(v); }, kids,
  querySelector(sel) { if (/data-r=/.test(sel)) return root.querySelector(sel);
    const row = (sel.match(/^tr\\[data-row="(\\d+)"\\]$/) || [])[1];  // a findings row: only one that is drawn
    if (row != null) { if (!text(this).includes(`<tr data-row="${row}"`)) return null; const r = el(); r.dataset.node = `row ${row}`; return r; }
    if (!kids.has(sel)) kids.set(sel, el()); return kids.get(sel); },
  querySelectorAll(sel) { if (sel.startsWith('details.cap-how')) return how.filter(d => !d.open);
    const kind = (sel.match(/^(g|tr)\\[data-node\\]$/) || [])[1]; if (!kind) return [];
    const html = text(this); if (this.drawn !== html) { this.drawn = html; this.nodes = nodesIn(html); }
    return this.nodes.filter(n => n.kind === kind); },
  focus() {}, scrollIntoView() { seen.push([this.dataset.node || [...slots].find(([, e]) => e === this)?.[0], openTab()]); },
  childNodes: [], append() {}, insertAdjacentHTML() {} }; };
const how = [{ open: false }];  // the closed capacity method
const seen = [], openTab = () => ['first', 'map', 'handoffs', 'money', 'heat', 'capacity'].find(k => slots.has(`nest-${k}`) && !slots.get(`nest-${k}`).hidden);
const nodesIn = html => [...html.matchAll(/<(g|tr)\\b([^>]*\\bdata-node="[^>]*)>/g)].map(([, kind, attrs]) => { const n = el(); n.kind = kind;
  for (const [, k, v] of attrs.matchAll(/data-(\\w+)="([^"]*)"/g)) n.dataset[k] = v; return n; });
const text = e => [e.innerHTML || e.textContent, ...[...e.kids.values()].map(text)].join('');
const slots = new Map(), root = el(), tools = el();
// a workflow's copy for paper keeps slots of its own, apart from the open report's
const paper = k => { const e = el(), own = new Map(); e.own = own;
  const slot = r => { if (!own.has(r)) { const x = el(); x.querySelector = pick(x.kids); own.set(r, x); } return own.get(r); };
  const pick = kids => sel => { const r = (sel.match(/data-r="?([^"\\]]+)/) || [])[1]; if (r) return slot(r);
    if (sel === '.tools') return tools; if (!kids.has(sel)) kids.set(sel, el()); return kids.get(sel); };
  e.querySelector = pick(e.kids); return e; };
root.querySelector = sel => { const k = (sel.match(/data-r="?([^"\\]]+)/) || [])[1];
  if (!k) return sel === '.tools' ? tools : null; if (!slots.has(k)) slots.set(k, k.startsWith('paper-') ? paper(k) : el()); return slots.get(k); };
const heard = [];  // the page's own listeners: a print runs them
globalThis.window = { addEventListener: (type, f) => heard.push([type, f]),
  removeEventListener: (type, f) => { const i = heard.findIndex(h => h[0] === type && h[1] === f); if (i >= 0) heard.splice(i, 1); } };
globalThis.CSS = { escape: x => x };
require(process.argv[1]);
let input = ''; process.stdin.on('data', d => { input += d; }).on('end', () => {
  const opts = JSON.parse(process.env.OPTS || '{}'), navs = [], rootClass = {};
  root.classList.toggle = (c, on) => { rootClass[c] = on; };
  if (opts.nav) opts.onNav = parts => navs.push(parts);
  const page = window.ProfilerReport.render(root, JSON.parse(input), opts);
  const tab = v => slots.get('tabs').querySelector(`[data-view="${v}"]`);
  const nest = v => slots.get('wfTabs').querySelector(`[data-nest="${v}"]`);
  for (const a of JSON.parse(process.env.ACTIONS || '[]')) {
    if (a.tab) slots.get('tabs').on.click({ target: { closest: () => ({ dataset: { view: a.tab } }) } });
    if (a.key) slots.get('tabs').on.keydown({ key: a.key, target: tab(a.from), preventDefault() {} });
    if (a.nestKey) slots.get('wfTabs').on.keydown({ key: a.nestKey, target: nest(a.from), preventDefault() {} });
    if (a.nest) slots.get('wfTabs').on.click({ target: { closest: () => ({ dataset: { nest: a.nest } }) } });
    if (a.first != null) slots.get('first').on.click({ target: { closest: () => ({ dataset: { first: String(a.first) } }) } });
    if (a.runs != null) { const s = slots.get('svRuns'); s.value = String(a.runs); s.on.input(); }
    if (a.act) { slots.get('amPanel').dataset.an = a.on;
      slots.get('map').on.click({ target: { closest: sel => sel === 'button[data-act]' ? { dataset: { act: a.act } } : null } }); }
    if (a.step) slots.get('map').querySelectorAll('g[data-node]').find(g => g.dataset.node === a.step).on.click({});
    // a step's findings opened or closed: its button, found by its step, as the table is drawn now
    if (a.finds) { const row = text(slots.get('steps')).split('<tr ').find(r => r.includes(`data-node="${a.finds}"`));
      slots.get('steps').on.click({ target: { closest: () => ({ dataset: { finds: row.match(/data-finds="(\\d+)"/)[1] } }) } }); }
    if (a.finding != null) slots.get('handoffs').on.click({ target: { closest: () => ({ dataset: { finding: String(a.finding) } }) } });
    if (a.only != null) slots.get('onlySaves').on.change({ target: { checked: a.only } });
    if (a.goLink) slots.get('viewSavings').on.click({ target: { closest: () => ({ dataset: { go: a.goLink } }) } });
    if (a.show) page.show(a.show);
    if (a.go) page.go(...a.go);
    if (a.print) for (const [type, f] of [...heard]) if (type === a.print) f();
    if (a.again) window.ProfilerReport.render(root, a.again, opts);
  }
  const out = Object.fromEntries([...slots].map(([k, e]) => [k, { text: text(e), hidden: e.hidden }]));
  if (slots.has('tabs')) out.tabs = Object.fromEntries(['savings', 'flow', 'live', 'workflows', 'calc'].map(v => [v, tab(v).attrs['aria-selected']]));
  out.papers = Object.fromEntries([...slots].filter(([k]) => k.startsWith('paper-')).map(([k, e]) => [k, { html: e.innerHTML,
    ...Object.fromEntries([...e.own].map(([r, x]) => [r, text(x)])) }]));
  out.sheet = slots.get('wfReport')?.innerHTML; out.heard = heard.map(h => h[0]);
  out.how = how.map(d => d.open); out.seen = seen; out.navs = navs; out.hostNav = rootClass['host-nav'];
  if (slots.has('wfTabs')) out.nested = Object.fromEntries(['first', 'map', 'handoffs', 'money', 'heat', 'capacity']
    .map(v => [v, { selected: nest(v).attrs['aria-selected'], hidden: nest(v).hidden }]));
  process.stdout.write(JSON.stringify(out), () => process.exit(0));  // a live demo timer may still be queued
});
"""


SEE_GAPS = "see “What the report couldn’t see”"


def _render(data: dict, actions: list | None = None, opts: dict | None = None, js: Path = JS) -> dict:
    env = {**__import__("os").environ, "ACTIONS": json.dumps(actions or []), "OPTS": json.dumps(opts or {})}
    out = subprocess.run(["node", "-e", HARNESS, str(js)], input=json.dumps(data), capture_output=True, text=True,
                         check=False, encoding="utf-8", env=env)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _load(name: str) -> dict:
    with gzip.open(DATA / name / "report.json.gz", "rt", encoding="utf-8") as f:
        return view(json.load(f))


@pytest.fixture(scope="module")
def many() -> dict:
    return _load("savings-overview")  # six workflows


@pytest.fixture(scope="module")
def one() -> dict:
    return _load("agent-flow")  # one workflow, several agents


def _shown(out: dict) -> list[str]:
    return [v for v, k in (("savings", "viewSavings"), ("flow", "viewFlow"), ("live", "viewLive"),
                           ("workflows", "viewWorkflows"), ("calc", "viewCalc")) if not out[k]["hidden"]]


def test_the_five_tabs_are_in_order_and_the_keys_move_across_all_of_them(many):
    src = JS.read_text(encoding="utf-8")
    labels = re.findall(r'data-view="(\w+)"', src[src.index("const FLOW_TABS"):src.index("const FLOW_VIEW")])
    assert labels == ["savings", "flow", "live", "workflows", "calc"]
    assert _shown(_render(many)) == ["savings"]
    assert _shown(_render(many, [{"key": "End", "from": "savings"}])) == ["calc"]
    assert _shown(_render(many, [{"key": "ArrowLeft", "from": "savings"}])) == ["calc"]
    assert _shown(_render(many, [{"key": "ArrowRight", "from": "live"}])) == ["workflows"]
    assert _shown(_render(many, [{"key": "Home", "from": "calc"}])) == ["savings"]
    out = _render(many, [{"tab": "workflows"}])
    assert _shown(out) == ["workflows"] and out["tabs"]["workflows"] == "true" and out["tabs"]["savings"] == "false"


def test_the_savings_tab_leaves_each_workflows_own_lines_to_its_report(many):
    out = _render(many)
    assert not any("One run costs about" in s["text"] for k, s in out.items() if k.startswith("sv"))
    assert out["svMissing"]["hidden"] and out["svMissing"]["text"] == ""  # nothing missing in this dataset
    for report in many["reports"].values():
        assert "One run costs about" in _render(report)["says"]["text"]


def test_the_notes_are_folded_on_screen_and_open_on_paper():
    src = JS.read_text(encoding="utf-8")
    assert src.count('<details class="sv-about"><summary>About these numbers</summary>') == 1
    paper = src[src.index("const drawPaper"):src.index("const redraw", src.index("const drawPaper"))]
    assert "q('viewSavings').querySelectorAll('details:not([open])')" in paper and "d.open = true" in paper


def test_the_savings_tab_has_no_workflow_table_and_the_legend_has_no_claim(many):
    out = _render(many)
    assert "workflows" not in out  # the table's slot is never written
    assert "Where the savings are" not in JS.read_text(encoding="utf-8")
    assert "claim" not in out["legend"]["text"] and "<b>Run</b>: one end-to-end pass of a workflow" in out["legend"]["text"]
    key = out["moneyKey"]["text"]
    assert key.startswith("<ul>") and key.count("<li>") == 3 and "Skip the LLM" in key


def test_the_workflows_tab_draws_the_first_workflow_when_it_opens(many):
    assert "steps" not in _render(many)  # not drawn with the page
    out = _render(many, [{"tab": "workflows"}])
    first = next(iter(r["name"] for r in many["overview"]["workflows"]))
    assert not out["wfPickWrap"]["hidden"] and out["wfOne"]["hidden"]
    assert out["wfPick"]["text"].count("<option") == len(many["reports"])
    assert out["wfPick"]["text"].index(f'value="{first}"') < out["wfPick"]["text"].index("<option", 1)
    assert out["steps"]["text"] and out["first"]["text"]


def test_one_workflow_shows_its_name_not_a_picker(one):
    out = _render(one, [{"tab": "workflows"}])
    assert out["wfPickWrap"]["hidden"] and not out["wfOne"]["hidden"] and "loan-application" in out["wfOne"]["text"]
    assert out["wfNote"]["text"].startswith("16 runs · ")


def test_the_nested_tabs_switch_their_panels(one):
    panels = ["first", "map", "handoffs", "money", "heat", "capacity"]
    out = _render(one, [{"tab": "workflows"}])
    assert [p for p in panels if not out[f"nest-{p}"]["hidden"]] == ["first"]
    for p in panels[1:]:
        out = _render(one, [{"tab": "workflows"}, {"nest": p}])
        assert [x for x in panels if not out[f"nest-{x}"]["hidden"]] == [p]
        assert out["nested"][p]["selected"] == "true"
    src = JS.read_text(encoding="utf-8")
    order = re.findall(r"\['(\w+)', '[^']+'\]", src[src.index("const WF_TABS"):src.index("const NOTHING")])
    assert order == panels


@pytest.mark.parametrize(("key", "start", "end"), [("ArrowDown", "first", "map"), ("ArrowRight", "first", "map"),
                                                   ("ArrowUp", "handoffs", "map"), ("ArrowLeft", "handoffs", "map"),
                                                   ("ArrowUp", "first", "money"), ("End", "first", "money")])
def test_both_arrow_pairs_move_across_the_nested_tabs(one, key, start, end):
    # the tabs are a list down the side on a wide page and a row on a phone; Capacity is left out without a profile
    out = _render(one, [{"tab": "workflows"}, {"nest": start}, {"nestKey": key, "from": start}])
    assert [k for k, v in out["nested"].items() if v["selected"] == "true"] == [end]
    assert not out[f"nest-{end}"]["hidden"] and out[f"nest-{start}"]["hidden"]


def test_capacity_is_a_tab_only_with_a_profile(one):
    out = _render(one, [{"tab": "workflows"}])
    assert out["nested"]["capacity"]["hidden"] and out["capacity"]["hidden"]
    data = copy.deepcopy(one)
    name = next(iter(data["reports"]))
    _capacity(data["reports"][name])
    out = _render(data, [{"tab": "workflows"}, {"nest": "capacity"}])
    assert not out["nested"]["capacity"]["hidden"] and not out["capacity"]["hidden"] and not out["nest-capacity"]["hidden"]
    assert "<b>4 calls</b> per run" in out["capBody"]["text"] and "saving above" not in out["capBody"]["text"]


def test_handoffs_and_capacity_explain_themselves(one):
    src = JS.read_text(encoding="utf-8")
    handoffs = src[src.index("const HANDOFFS_INTRO"):src.index("const WF_SHEET")]
    assert "Which agent hands work to which, and where you can save." in handoffs
    sheet = src[src.index("const WF_SHEET"):src.index("// the Workflows tab's nested tabs")]
    assert "HANDOFFS_INTRO" in sheet and "S_CAPACITY" in sheet and "SHARE_WHY" in sheet
    data = copy.deepcopy(one)
    _capacity(next(iter(data["reports"].values())))
    top = _render(data, [{"tab": "workflows"}, {"nest": "capacity"}])["capTop"]["text"]
    assert "<b>Allow 4 LLM calls per run.</b>" in top and "Runs you expect per minute" in top


def _sized(many: dict, limits: list[float]) -> tuple[dict, list[str]]:
    data = copy.deepcopy(many)
    names = [r["name"] for r in data["overview"]["workflows"]]
    for name, limit in zip(names, limits):
        _capacity(data["reports"][name])
        data["reports"][name]["profile"]["x"] = {"x": limit}
    return data, names


def test_several_workflows_limits_are_side_by_side_on_one_scale(many):
    data, names = _sized(many, [4.0, 5.0, 12.0])  # the other three have no capacity result
    top = _render(data, [{"show": names[0]}, {"nest": "capacity"}])["capTop"]["text"]
    rows = re.search(r"<tbody>(.*?)</tbody>", top, re.DOTALL)[1].split("<tr")[1:]
    limits = [re.search(r'data-label="Suggested limit">(.*?)<', r)[1] for r in rows]
    assert limits == ["4", "12", "5"]  # the open workflow, then the highest limits first
    assert "This workflow" in rows[0] and all("This workflow" not in r for r in rows[1:])
    assert [re.search(r'class="cut" style="left:(.*?)"', r)[1] for r in rows] == ["33.3%", "100.0%", "41.7%"]
    alone, names = _sized(many, [4.0])
    assert _render(alone, [{"show": names[0]}])["capTop"]["text"].count('scope="row"') == 1


def test_many_workflows_say_how_many_the_capacity_graph_leaves_out(many):
    data, names = _sized(many, [4.0])
    for i in range(10):
        extra = f"extra-{i}"
        data["overview"]["workflows"].append({**data["overview"]["workflows"][0], "name": extra})
        data["reports"][extra] = copy.deepcopy(data["reports"][names[0]])
    top = _render(data, [{"show": names[0]}])["capTop"]["text"]
    assert top.count('scope="row"') == 9 and "2 more workflows with lower limits aren’t shown." in top


def test_on_paper_each_workflow_prints_its_own_capacity_with_the_method_open(many):
    data, _ = _sized(many, [4.0, 5.0])
    out = _render(data, [{"print": "beforeprint"}])
    assert "Allow 5 LLM calls per run." in out["papers"]["paper-1"]["capTop"] and out["how"] == [True]
    assert out["papers"]["paper-1"]["capTop"].count('scope="row"') == 1  # no comparison repeated under each workflow
    assert _render(data, [{"print": "beforeprint"}, {"print": "afterprint"}])["how"] == [False]  # as the reader left it


def test_show_on_the_map_moves_to_the_map_tab(one):
    out = _render(one, [{"tab": "workflows"}, {"first": 0}])
    assert not out["nest-map"]["hidden"] and out["nest-first"]["hidden"]


def test_show_and_the_workflow_option_open_the_workflows_tab(many):
    names = [r["name"] for r in many["overview"]["workflows"]]
    runs = {r["name"]: r["runs"] for r in many["overview"]["workflows"]}
    out = _render(many, [{"show": names[2]}])
    assert _shown(out) == ["workflows"] and out["wfNote"]["text"].startswith(f"{runs[names[2]]:,} runs")
    out = _render(many, opts={"workflow": names[1]})
    assert _shown(out) == ["workflows"] and out["wfNote"]["text"].startswith(f"{runs[names[1]]:,} runs")


def test_the_calculator_is_its_own_tab_and_still_drives_the_actions(many):
    before = _render(many)
    out = _render(many, [{"runs": 100000}])
    assert "/ month" in out["svOut"]["text"] and "a month" in out["svActions"]["text"]
    assert "a month" not in before["svActions"]["text"]
    src = JS.read_text(encoding="utf-8")
    calc = src[src.index('data-r="viewCalc"'):]
    assert 'data-r="svProj"' in calc and 'data-r="svProj"' not in src[src.index("const OVERVIEW"):src.index('data-r="viewCalc"')]


def test_a_report_without_an_overview_is_drawn_as_before(one):
    report = one["reports"][next(iter(one["reports"]))]
    out = _render(report)
    assert "wfTabs" not in out and "viewWorkflows" not in out and out["says"]["text"] and out["steps"]["text"]


def _open(parts: list[dict]) -> list[str]:
    """What the host's menu marks as open: the view, and the open part of the Workflows view."""
    return [p["id"] for p in parts if p["selected"]] + [x["id"] for p in parts for x in p.get("parts", []) if x["selected"]]


def test_a_host_with_its_own_menu_gets_the_parts_and_the_report_names_the_open_one(one):
    out = _render(one, opts={"nav": True})
    first = out["navs"][-1]
    assert out["hostNav"] is True
    assert [p["label"] for p in first] == ["Savings report", "Agent flow", "Live demo", "Workflows", "Monthly calculator"]
    assert [x["label"] for x in first[3]["parts"]] == ["Do these first", "How your workflow runs", "Handoffs",
                                                       "Costs and findings"]  # no profile, so no Capacity
    assert _open(first) == ["savings"]
    assert out["viewTitle"] == {"text": "Savings report", "hidden": False}


@pytest.mark.parametrize(("go", "opened"), [(["calc"], ["calc"]), (["workflows"], ["workflows", "first"]),
                                            (["workflows", "money"], ["workflows", "money"]),
                                            (["workflows", "all"], ["workflows", "money"]),  # a place saved before the two tables were one
                                            (["workflows", "capacity"], ["workflows", "first"]),  # not there without a profile
                                            (["nope"], ["savings"])])
def test_the_hosts_menu_opens_a_part_and_is_told_what_is_open(one, go, opened):
    out = _render(one, [{"go": go}], {"nav": True})
    assert _open(out["navs"][-1]) == opened
    assert _shown(out) == [opened[0]]
    if len(opened) == 2:
        assert not out[f"nest-{opened[1]}"]["hidden"]


def test_the_hosts_menu_lists_capacity_with_a_profile_before_the_workflow_is_drawn(one):
    data = copy.deepcopy(one)
    _capacity(next(iter(data["reports"].values())))
    out = _render(data, [{"go": ["workflows", "capacity"]}], {"nav": True})
    assert "capacity" in [x["id"] for x in out["navs"][0][3]["parts"]]
    assert _open(out["navs"][-1]) == ["workflows", "capacity"]


def test_a_move_made_inside_the_report_reaches_the_hosts_menu(one, many):
    out = _render(one, [{"go": ["workflows"]}, {"first": 0}], {"nav": True})
    assert _open(out["navs"][-1]) == ["workflows", "map"]
    wf = list(many["reports"])[1]
    assert _open(_render(many, [{"show": wf}], {"nav": True})["navs"][-1]) == ["workflows", "first"]


def test_a_report_without_an_overview_has_no_parts_and_no_host_menu(one):
    out = _render(next(iter(one["reports"].values())), opts={"nav": True})
    assert out["navs"] == [[]] and out["hostNav"] is False


def test_without_a_host_menu_the_tabs_stay(one):
    out = _render(one)
    assert out["navs"] == [] and out["hostNav"] is False and "viewTitle" not in out


def test_see_the_evidence_opens_the_table_before_it_goes_to_the_row(one):
    out = _render(one, [{"tab": "workflows"}, {"nest": "map"}, {"act": "evidence", "on": "route_after_kyc"}], {"nav": True})
    assert out["seen"] == [["route_after_kyc", "money"]]
    assert out["nested"]["money"]["selected"] == "true"
    parts = next(p for p in out["navs"][-1] if p["id"] == "workflows")["parts"]
    assert [p["id"] for p in parts if p["selected"]] == ["money"]  # a host's own menu follows


def test_see_the_evidence_lists_a_step_the_table_folds_away(one):
    data = copy.deepcopy(one)
    report = data["reports"]["loan-application"]
    for agent in report["mine"]["by_agent"].values():
        for step in agent["actions"]:
            if step["node"] == "route_after_kyc":
                step["total_cost"] = step["decision_cost"] = 0
    for key in ("opportunities", "findings"):
        report["summary"][key] = [o for o in report["summary"][key] if "route_after_kyc" not in o["nodes"]]
    folded = _render(data, [{"tab": "workflows"}])
    assert 'data-node="route_after_kyc"' not in folded["steps"]["text"]
    out = _render(data, [{"tab": "workflows"}, {"nest": "map"}, {"act": "evidence", "on": "route_after_kyc"}])
    assert out["seen"] == [["route_after_kyc", "money"]]


def test_see_the_evidence_lists_a_step_with_no_finding_when_only_those_with_one_are_shown(one):
    data = copy.deepcopy(one)
    report = data["reports"]["loan-application"]
    report["summary"]["findings"] = [f for f in report["summary"]["findings"] if "route_after_kyc" not in f["nodes"]]
    out = _render(data, [{"goLink": "workflows"}])
    assert 'data-node="route_after_kyc"' not in out["steps"]["text"]
    out = _render(data, [{"goLink": "workflows"}, {"nest": "map"}, {"act": "evidence", "on": "route_after_kyc"}])
    assert out["seen"] == [["route_after_kyc", "money"]]


def test_a_marked_map_step_opens_the_table_too(one):
    data = copy.deepcopy(one)
    del data["reports"]["loan-application"]["graph"]["agent_graph"]["layout"]  # the step map, as with one agent
    out = _render(data, [{"tab": "workflows"}, {"nest": "map"}, {"step": "route_after_kyc"}])
    assert out["seen"] == [["route_after_kyc", "money"]]


def test_show_the_calls_lists_them_for_every_decision_and_stays_on_the_map(one):
    decisions = one["reports"]["loan-application"]["graph"]["agent_graph"]["decisions"]
    for d in decisions:
        out = _render(one, [{"tab": "workflows"}, {"nest": "map"}, {"act": "calls", "on": d["id"]}], {"showEvent": "/r.json"})
        assert out["seen"] == [["events", "map"]], d["id"]
        assert "profiler-client show-event" in out["events"]["text"] and not out["events"]["hidden"]


def test_print_draws_every_workflow_under_its_name_when_none_was_opened(many):
    names = [r["name"] for r in many["overview"]["workflows"]]
    out = _render(many, [{"print": "beforeprint"}])
    assert _shown(out) == ["savings"]  # the reader stays where they were
    assert out["steps"]["text"] and out["first"]["text"]  # the first workflow, in the tab's own place
    assert out["wfName"]["text"].startswith('<h2 class="wf-name">Workflow: ') and out["wfBefore"]["text"] == ""
    assert re.findall(r'data-r="(paper-\d)"', out["wfAfter"]["text"]) == [f"paper-{i}" for i in range(1, len(names))]
    assert out["wfAfter"]["text"].count("Workflow: ") == len(names) - 1
    for i, name in enumerate(names[1:], 1):  # each copy holds that workflow's own report
        alone, copied = _render(many["reports"][name]), out["papers"][f"paper-{i}"]
        for part in ("steps", "map"):
            assert copied[part] and copied[part] == alone[part]["text"], (name, part)


def test_print_keeps_the_picked_workflow_in_its_place_and_cleans_up_after(many):
    names = [r["name"] for r in many["overview"]["workflows"]]
    out = _render(many, [{"show": names[2]}, {"nest": "money"}, {"print": "beforeprint"}])
    order = [re.findall(r'data-r="(paper-\d)"', out[k]["text"]) for k in ("wfBefore", "wfAfter")]
    assert order == [["paper-0", "paper-1"], ["paper-3", "paper-4", "paper-5"]]
    assert names[2][2:9] in out["wfName"]["text"]
    assert not out["nest-money"]["hidden"]  # printing moves nothing on screen
    after = _render(many, [{"show": names[2]}, {"print": "beforeprint"}, {"print": "afterprint"}])
    assert after["wfBefore"]["text"] == after["wfAfter"]["text"] == ""


def test_one_workflow_prints_with_its_name_too(one):
    out = _render(one, [{"print": "beforeprint"}])
    assert "Workflow: " in out["wfName"]["text"] and "loan-application" in out["wfName"]["text"]
    assert out["steps"]["text"] and out["wfAfter"]["text"] == ""


def test_a_workflow_named_like_an_agent_prints_under_its_own_name(one):
    # the same name gives the same pseudonym, and the report calls a pseudonymous agent "Agent 1"
    agent, wf = one["reports"]["loan-application"]["graph"]["agent_graph"]["agents"][0]["id"], "h:" + "ab12cd3" + "0" * 57
    data = json.loads(json.dumps(one).replace(f'"{agent}"', f'"{wf}"').replace('"loan-application"', f'"{wf}"'))
    out = _render(data, [{"print": "beforeprint"}])
    assert "Agent 1" in out["map"]["text"]
    assert "ab12cd3" in out["wfName"]["text"] and "Agent" not in out["wfName"]["text"]


def test_a_report_drawn_over_another_leaves_none_of_its_print_behind(many, one):
    assert _render(many)["heard"] == ["beforeprint", "afterprint"]
    out = _render(many, [{"again": one}, {"print": "beforeprint"}])
    assert out["heard"] == ["beforeprint", "afterprint"] and "loan-application" in out["wfName"]["text"] and not out["papers"]
    assert _render(many, [{"again": next(iter(one["reports"].values()))}])["heard"] == []


def test_the_nested_tabs_and_their_panels_name_each_other(many):
    out = _render(many, [{"print": "beforeprint"}])
    ids = []
    for html in (out["sheet"], *(p["html"] for p in out["papers"].values())):
        tabs = dict(re.findall(r'role="tab" id="([^"]+)" data-nest="\w+" aria-controls="([^"]+)"', html))
        panels = dict(re.findall(r'role="tabpanel" id="([^"]+)" aria-labelledby="([^"]+)"', html))
        assert len(tabs) == len(panels) == 6 and tabs == {tab: panel for panel, tab in panels.items()}
        ids += [*tabs, *panels]
    assert len(ids) == len(set(ids)) == 12 * len(many["reports"])  # the paper copies have ids of their own


def test_a_pointer_to_the_missing_data_says_which_tab_it_is_in(one):
    data = copy.deepcopy(one)
    report = next(iter(data["reports"].values()))
    report["summary"]["next_steps"] = []
    report["data_quality"] = {"gaps": [{"key": "cost", "status": "estimated", "label": "cost", "effect": "Estimated."}]}
    out, alone = _render(data, [{"tab": "workflows"}]), _render(report)
    where = " under “Costs and findings”"
    assert "your data is missing 1 kind of information (" + SEE_GAPS + " in Workflows," + where in out["svMissing"]["text"]
    assert SEE_GAPS + " in Workflows," + where in out["svEstimate"]["text"]
    assert SEE_GAPS + where in out["first"]["text"]
    assert SEE_GAPS + "." in alone["first"]["text"] and SEE_GAPS + "." in alone["says"]["text"]  # on its own: the same page


def test_the_step_map_points_to_the_table_by_its_name(one):
    data = copy.deepcopy(one)
    graph = data["reports"]["loan-application"]["graph"]
    del graph["agent_graph"]  # one step map; as one agent, its rarer links are left out
    for node in graph["nodes"]:
        node.pop("agent", None)
    out = _render(data, [{"tab": "workflows"}])
    assert "every step is in the table under “Costs and findings”." in out["map"]["text"]
    assert "table below" not in out["map"]["text"]


def _finding_rows(table: str, on_screen: bool = True) -> list[int]:
    """The findings the steps table shows; `on_screen` False: how many more it draws for print only."""
    if on_screen:
        return [int(i) for i in re.findall(r'<tr data-row="(\d+)"', table)]
    return re.findall(r'<tr class="finding[^"]*print-row"', table)


def test_a_handoffs_what_to_do_opens_its_finding_under_its_step(one):
    findings = one["reports"]["loan-application"]["summary"]["findings"]
    out = _render(one, [{"tab": "workflows"}])
    linked = sorted({int(i) for i in re.findall(r'data-finding="(\d+)"', out["handoffs"]["text"])})
    assert [(findings[i]["type"], findings[i]["nodes"]) for i in linked] == [
        ("CONDITIONAL_LLM_BYPASS", ["llm_call ← get_application"]), ("CONDITIONAL_LLM_BYPASS", ["route_after_pricing"]),
        ("PARTIAL_LLM_BYPASS", ["route_after_kyc"])]
    assert _finding_rows(out["steps"]["text"]) == []  # every step starts closed: the click opens the one it needs
    folded = next(i for i, f in enumerate(findings) if not f["counted"] and f["covered_by"] is not None)
    for i in (*linked, folded):
        out = _render(one, [{"tab": "workflows"}, {"nest": "handoffs"}, {"finding": i}])
        assert out["seen"] == [[f"row {i}", "money"]]


def test_every_finding_is_under_its_step_once_and_the_column_adds_up_to_the_headline(one, many):
    for data in (one, many):
        for name, report in data["reports"].items():
            table, findings = _render(report)["steps"]["text"], report["summary"]["findings"]
            assert len(_finding_rows(table, False)) == len(findings) and not _finding_rows(table), name  # closed: for print
            assert sum(int(n) for n in re.findall(r">(\d+) findings?</button>", table)) == len(findings), name
            saves = [float(x.replace(",", "")) for x in re.findall(r'data-label="Can save"><b>\$([\d,.]+)</b>', table)]
            assert sum(saves) == pytest.approx(report["summary"]["replaceable"]["cost"], abs=.006 * (len(saves) + 1)), name


def test_a_steps_findings_open_under_it_and_close_again(one):
    findings = one["reports"]["loan-application"]["summary"]["findings"]
    mine = [i for i, f in enumerate(findings) if f["nodes"][0] == "route_after_pricing"]
    out = _render(one, [{"tab": "workflows"}, {"finds": "route_after_pricing"}])["steps"]["text"]
    assert mine and sorted(_finding_rows(out)) == mine
    row = out.index('data-node="route_after_pricing"')
    assert row < out.index(f'<tr data-row="{mine[0]}"') < out.index("<tr class=\"\" data-node", row)  # before the next step
    assert 'aria-expanded="true"' in out[row:out.index("<tr data-row", row)]
    out = _render(one, [{"tab": "workflows"}, {"finds": "route_after_pricing"}, {"finds": "route_after_pricing"}])["steps"]["text"]
    assert _finding_rows(out) == [] and 'aria-expanded="true"' not in out


@pytest.mark.parametrize("how", [[{"tab": "workflows"}, {"only": True}], [{"goLink": "workflows"}]])
def test_only_the_steps_with_findings_most_saving_first(one, how):
    # the checkbox, and "See all findings" on the Savings report, which opens the table that way
    out = _render(one, how)
    rows = re.findall(r'<tr class="[^"]*" data-node=.*?</tr>', out["steps"]["text"], re.DOTALL)
    everything = re.findall(r'<tr class="[^"]*" data-node=.*?</tr>', _render(one, [{"tab": "workflows"}])["steps"]["text"], re.DOTALL)
    assert len(rows) == sum("data-finds" in r for r in everything) < len(everything)
    saves = [float(m[1].replace(",", "")) if (m := re.search(r"<b>\$([\d,.]+)</b>", r)) else 0 for r in rows]
    assert saves == sorted(saves, reverse=True) and saves[0] > 0
    if len(how) == 1:
        assert not out["nest-money"]["hidden"]
    out = _render(one, [*how, {"only": False}])["steps"]["text"]
    assert len(re.findall(r'<tr class="[^"]*" data-node=', out)) == len(everything)


def test_a_call_several_agents_repeat_is_said_once_with_its_agents(one):
    data = copy.deepcopy(one)
    report = data["reports"]["loan-application"]
    opp = {"type": "CROSS_AGENT_DUPLICATE", "nodes": ["route_after_kyc"], "title": "route_after_kyc", "saving": 0.5, "observations": 7,
           "agents": ["kyc", "pricing"], "repeated_calls": 7, "action": "Fetch it once"}
    report["summary"]["opportunities"].append(opp)
    out = _render(data, [{"tab": "workflows"}])
    assert "Fetch it once" in out["between"]["text"] and not out["betweenSection"]["hidden"]  # not in the list: its own card
    report["summary"]["findings"].append({**{k: opp[k] for k in ("type", "nodes", "title", "saving", "observations")},
                                          "risk": "low", "counted": False, "held_out": "overlap", "covered_by": None})
    out = _render(data, [{"tab": "workflows"}])
    assert "Fetch it once" not in out["between"]["text"]
    assert out["steps"]["text"].count("Fetch it once.") == 1 and re.search(r"Agents: .*kyc.* · .*pricing", out["steps"]["text"])


# --- a workflow's report that can't be drawn ------------------------------------------------------------

NOT_DRAWN = "This workflow’s report couldn’t be shown."


@pytest.fixture()
def failing(many, tmp_path):
    """report.js that throws while drawing a workflow marked broken, and six workflows with the second one marked."""
    head = "function renderSteps(q, data, change = {}) {"
    src = JS.read_text(encoding="utf-8")
    assert src.count(head) == 1
    js = tmp_path / "report.js"
    js.write_text(src.replace(head, head + " if (data.broken) throw new RangeError('<img src=x>');"), encoding="utf-8")
    data = copy.deepcopy(many)
    names = [r["name"] for r in data["overview"]["workflows"]]
    data["reports"][names[1]]["broken"] = True
    return js, data, names


def test_a_workflow_that_cannot_be_drawn_says_so_instead_of_nothing_to_show(failing):
    js, data, names = failing
    out = _render(data, [{"show": names[1]}], {"nav": True}, js)
    assert _shown(out) == ["workflows"]
    assert NOT_DRAWN in out["sheet"] and "It doesn’t mean there are no findings" in out["sheet"]
    assert "Nothing to show here" not in out["sheet"]
    assert "RangeError: &lt;img src=x&gt;" in out["sheet"] and "<img" not in out["sheet"]  # the error is text, never HTML
    workflows = next(p for p in out["navs"][-1] if p["id"] == "workflows")
    assert workflows["selected"] and "parts" not in workflows  # no parts to open in the host's menu
    assert not out["wfPickRow"]["hidden"]  # the way to another workflow


def test_the_rest_of_the_report_goes_on_after_a_workflow_that_cannot_be_drawn(failing):
    js, data, names = failing
    out = _render(data, [{"show": names[0]}, {"go": ["workflows", "heat"]}, {"show": names[1]}], {"nav": True}, js)
    assert not out["wfPickRow"]["hidden"]  # hidden by the heat map, back with the message
    out = _render(data, [{"show": names[1]}, {"goLink": "workflows"}, {"go": ["workflows", "money"]}, {"tab": "calc"}], {"nav": True}, js)
    assert _shown(out) == ["calc"]
    out = _render(data, [{"show": names[1]}, {"show": names[2]}, {"go": ["workflows", "money"]}], {"nav": True}, js)
    assert NOT_DRAWN not in out["sheet"] and not out["nest-money"]["hidden"]
    parts = next(p for p in out["navs"][-1] if p["id"] == "workflows")["parts"]
    assert [p["id"] for p in parts if p["selected"]] == ["money"]


def test_print_goes_on_past_a_workflow_that_cannot_be_drawn(failing):
    js, data, names = failing
    papers = _render(data, [{"print": "beforeprint"}], js=js)["papers"]
    assert [k for k, p in papers.items() if NOT_DRAWN in p["html"]] == ["paper-1"]
    assert len(papers) == len(names) - 1 and all(papers[f"paper-{i}"]["steps"] for i in range(2, len(names)))
