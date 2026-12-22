"""The dataset report's tabs (issue #39): Savings report, Agent flow, Live demo, Workflows and Monthly calculator.

The savings tab says what each workflow's report says (without the line about the steps table's Try rows) and has no
workflow table; the Workflows tab draws one workflow's report in nested tabs, Capacity only when there is a profile;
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
# button, a volume typed, show(workflow)
HARNESS = """
const el = () => { const kids = new Map(); return { innerHTML: '', textContent: '', hidden: false, dataset: {}, style: {},
  value: '', tabIndex: 0, classList: { toggle() {}, add() {}, remove() {} }, on: {}, attrs: {},
  addEventListener(t, f) { this.on[t] = f; }, setAttribute(k, v) { this.attrs[k] = String(v); }, kids,
  querySelector(sel) { if (/data-r=/.test(sel)) return root.querySelector(sel);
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
    if (a.show) page.show(a.show);
    if (a.go) page.go(...a.go);
  }
  const out = Object.fromEntries([...slots].map(([k, e]) => [k, { text: text(e), hidden: e.hidden }]));
  if (slots.has('tabs')) out.tabs = Object.fromEntries(['savings', 'flow', 'live', 'workflows', 'calc'].map(v => [v, tab(v).attrs['aria-selected']]));
  out.navs = navs; out.hostNav = rootClass['host-nav'];
  if (slots.has('wfTabs')) out.nested = Object.fromEntries(['first', 'map', 'handoffs', 'all', 'money', 'capacity']
    .map(v => [v, { selected: nest(v).attrs['aria-selected'], hidden: nest(v).hidden }]));
  process.stdout.write(JSON.stringify(out), () => process.exit(0));  // a live demo timer may still be queued
});
"""


def _render(data: dict, actions: list | None = None, opts: dict | None = None) -> dict:
    env = {**__import__("os").environ, "ACTIONS": json.dumps(actions or []), "OPTS": json.dumps(opts or {})}
    out = subprocess.run(["node", "-e", HARNESS, str(JS)], input=json.dumps(data), capture_output=True, text=True,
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


def test_the_savings_tab_says_what_each_workflows_report_says_without_the_try_line(many):
    out = _render(many)
    says = out["svSays"]["text"]
    assert not out["svSaysSec"]["hidden"]
    assert "to try" not in says and "<strong>Try:</strong>" not in says
    assert says.count("<h4>") == len(many["reports"])  # one list per workflow, under its name
    for name, report in many["reports"].items():
        alone = _render(report)["says"]["text"]  # the workflow's own report keeps every line
        lines = [li for li in re.findall(r"<li>.*?</li>", alone) if "to try" not in li]
        assert all(li in says for li in lines), name


def test_one_workflow_has_no_heading_over_its_lines(one):
    out = _render(one)
    assert "<h4>" not in out["svSays"]["text"] and "One run costs about" in out["svSays"]["text"]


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
    panels = ["first", "map", "handoffs", "all", "money", "capacity"]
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


def test_handoffs_and_capacity_explain_themselves():
    src = JS.read_text(encoding="utf-8")
    handoffs = src[src.index("const HANDOFFS_INTRO"):src.index("const CAPACITY_INTRO")]
    capacity = src[src.index("const CAPACITY_INTRO"):src.index("const WF_TABS")]
    assert "Who passes work to whom" in handoffs and all(k in handoffs for k in ("one of several", "together with another",
                                                                               "back to an earlier agent", "Not drawn"))
    assert "How many LLM calls to plan for" in capacity and "The peak" in capacity
    sheet = src[src.index("const WF_SHEET"):src.index("// the Workflows tab's nested tabs")]
    assert "HANDOFFS_INTRO" in sheet and "CAPACITY_INTRO" in sheet and "SHARE_WHY" not in sheet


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
    assert "/ month" in out["svOut"]["text"] and "/ month" in out["svActions"]["text"]
    assert "/ month" not in before["svActions"]["text"]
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
    assert [x["label"] for x in first[3]["parts"]] == ["Do these first", "How your workflow runs", "Handoffs", "All findings",
                                                       "Where the money went"]  # no profile, so no Capacity
    assert _open(first) == ["savings"]
    assert out["viewTitle"] == {"text": "Savings report", "hidden": False}


@pytest.mark.parametrize(("go", "opened"), [(["calc"], ["calc"]), (["workflows"], ["workflows", "first"]),
                                            (["workflows", "money"], ["workflows", "money"]),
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
