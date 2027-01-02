"""The overview's Agent flow tab (issue #59), run in Node with a stand-in page.

The fixture is a real overview result over a synthetic loan application
day (eight agents, a router, sixteen runs), prepared by this client with --keep-names. The diagram is
the graph builder's own layout; its priced remarks are exactly the counted findings, so they add up to
the workflow's headline and nothing is counted twice; there is no "what if" view; the typical
run follows the busiest handoffs; and the share-safe view shows no name at all.
"""
import copy
import gzip
import json
import re
import subprocess
from pathlib import Path

import pytest

from profiler_client.report import view

JS = Path(__file__).parent.parent / "src" / "profiler_client" / "static" / "report.js"
FLOW = Path(__file__).parent / "data" / "agent-flow" / "report.json.gz"
SAVINGS = Path(__file__).parent / "data" / "savings-overview" / "report.json.gz"

# a page with no browser; ACTIONS (a list) clicks tabs, ticks boxes, plays the run and waits, then the slots are printed
HARNESS = """
const el = () => { const kids = new Map(); return { innerHTML: '', textContent: '', hidden: false, checked: false, dataset: {},
  style: {}, value: '', tabIndex: 0, classList: { toggle() {}, add() {}, remove() {} }, on: {}, attrs: {},
  addEventListener(t, f) { const was = this.on[t]; this.on[t] = was ? e => { was(e); f(e); } : f; }, setAttribute(k, v) { this.attrs[k] = String(v); }, kids,
  querySelector(sel) { if (!kids.has(sel)) kids.set(sel, el()); return kids.get(sel); },
  querySelectorAll: () => [], focus() { globalThis.focused = this; }, scrollIntoView() {}, childNodes: [], append() {} }; };
const text = e => [e.innerHTML || e.textContent, ...[...e.kids.values()].map(text)].join('');
const slots = new Map(), root = el(), tools = el(), classes = new Set();
root.classList.toggle = (c, on) => { on ? classes.add(c) : classes.delete(c); };
root.classList.add = c => { classes.add(c); };
root.querySelector = sel => { const k = (sel.match(/data-r="?([^"\\]]+)/) || [])[1];
  if (!k) return sel === '.tools' ? tools : null; if (!slots.has(k)) slots.set(k, el()); return slots.get(k); };
globalThis.window = {};
globalThis.CSS = { escape: x => x };
if (process.env.PAGE_HIDDEN) globalThis.document = { hidden: true };  // another browser tab is in front
require(process.argv[1]);
const sleep = ms => new Promise(r => setTimeout(r, ms));
let input = ''; process.stdin.on('data', d => { input += d; }).on('end', async () => {
  window.ProfilerReport.render(root, JSON.parse(input), {});
  const tab = v => slots.get('tabs').querySelector(`[data-view="${v}"]`);
  for (const a of JSON.parse(process.env.ACTIONS || '[]')) {
    if (a.tab) slots.get('tabs').on.click({ target: { closest: () => ({ dataset: { view: a.tab } }) } });
    if (a.key) slots.get('tabs').on.keydown({ key: a.key, target: tab(a.from), preventDefault() {} });
    if (a.check) { const s = slots.get(a.check); s.checked = a.on !== false; s.on.change({ target: s }); }
    const hit = d => ({ target: { dataset: d, value: a.value, closest: s => s.startsWith('[data-') && !(s.slice(6, -1) in d) ? null : ({ dataset: d }) }, preventDefault() {} });
    if (a.screen) slots.get('scTabs').on.click(hit({ screen: a.screen }));
    if (a.who) slots.get('flowSvg').on.click(hit({ who: a.who }));
    if (a.pick) slots.get('scBar').on.change(hit({ pick: a.pick }));
    if (a.press) slots.get('scConversations').on.click(hit(a.press));
    if (a.play) slots.get('flowPlay').on.click();
    if (a.wait) await sleep(a.wait);
  }
  const out = Object.fromEntries([...slots].map(([k, e]) => [k, { text: text(e), hidden: e.hidden, attrs: e.attrs, dataset: e.dataset }]));
  out.tabState = Object.fromEntries(['savings', 'flow'].map(v => [v, { selected: tab(v).attrs['aria-selected'], tabIndex: tab(v).tabIndex }]));
  out.classes = [...classes];
  console.log(JSON.stringify(out));
  process.exit(0);  // a typical run may still have a timer queued
});
"""


def _render(data: dict, actions: list | None = None, page_hidden: bool = False) -> dict:
    env = {**__import__("os").environ, "ACTIONS": json.dumps(actions or [])}
    if page_hidden:
        env["PAGE_HIDDEN"] = "1"
    out = subprocess.run(["node", "-e", HARNESS, str(JS)], input=json.dumps(data), capture_output=True, text=True,
                         check=True, encoding="utf-8", env=env)
    return json.loads(out.stdout)


def _load(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return view(json.load(f))


@pytest.fixture(scope="module")
def loan():
    return _load(FLOW)


@pytest.fixture(scope="module")
def flow(loan):
    return _render(loan, [{"tab": "flow"}])


def _plain(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s)


def _report(loan):
    return loan["reports"]["loan-application"]


# --- the diagram is the graph builder's ---------------------------------------------------------

def test_the_flow_draws_the_graph_builders_agents_decisions_and_handoffs(loan, flow):
    ag = _report(loan)["graph"]["agent_graph"]
    base, paths = flow["flowBase"]["text"], flow["flowLinks"]["text"]
    assert base.count('class="fl-agent') == len(ag["agents"]) - 1  # the router is the bar across the top
    assert base.count('class="fl-dec') == len(ag["decisions"]) == 5
    assert paths.count('class="fl-hand"') == sum(1 for link in ag["links"] if link["kind"] == "handoff") == 9
    assert paths.count('class="fl-back"') == 1 and 'class="fl-frame"' in paths and "start together" in paths
    assert "intake-supervisor · router" in _plain(base) and "43% of spend" in _plain(base)
    assert 'viewBox' in str(flow["flowSvg"]["attrs"]) and flow["flowSvg"]["attrs"]["viewBox"] == "0 0 920 440"


def test_a_dataset_whose_workflows_each_have_one_agent_says_there_is_no_flow():
    out = _render(_load(SAVINGS), [{"tab": "flow"}])
    assert not out["flowNone"]["hidden"] and "each workflow in this dataset has one agent" in out["flowNone"]["text"]
    assert out["flowBody"]["hidden"]


# --- remarks: priced ones are the counted findings, once each -------------------------------------

def _priced(flow):
    return [float(x) for x in re.findall(r'<span class="fl-sv">\$([0-9.]+)</span>', flow["flowRemarks"]["text"])]


def test_the_priced_remarks_add_up_to_the_workflows_headline(loan, flow):
    saved = _report(loan)["summary"]["replaceable"]["cost"]
    counted = sum(f["saving"] for f in _report(loan)["summary"]["findings"] if f.get("counted"))
    assert counted == pytest.approx(saved)
    assert sum(_priced(flow)) == pytest.approx(saved, abs=0.002)  # each shown to the tenth of a cent
    assert "$0.164 (30%) could be saved" in _plain(flow["flowSum"]["text"]) and "All review first" in flow["flowSum"]["text"]


def test_remarks_that_are_not_counted_say_so_and_carry_no_price(flow):
    items = flow["flowRemarks"]["text"].split("<li ")[1:]
    plain = [i for i in items if "fl-sv" not in i]
    assert plain and all(any(n in i for n in ("Not priced yet", "Adds nothing to the total", "No saving: shown for context")) for i in plain)
    assert all('<span class="fl-note">' in i for i in plain)
    text = _plain(flow["flowRemarks"]["text"])
    assert "Script a fixed sequence" in text and "already counted above" in text  # the chain, in no sum
    assert "both call" in text and "get_transaction_history" in text  # the duplicate fetch, not priced
    assert "Rare but costly" in text and "compliance-review" in text
    assert "A loop back" in text and "document-collection" in text


def test_closing_labels_read_as_labels_and_for_information_is_gone(flow):
    html = flow["flowRemarks"]["text"]
    assert "For information" not in html and "For information" not in JS.read_text(encoding="utf-8")
    items = {re.search(r"<b>(.*?)</b>", i).group(1): i for i in html.split("<li ")[1:]}
    for title in ("Rare but costly", "A loop back"):
        assert '<span class="fl-note">No saving: shown for context</span>' in items[title]
    loop = _plain(items["A loop back"])
    assert "Nothing to save" not in loop and "shown so the path" not in loop and loop.count("No saving") == 1
    assert '<span class="fl-note">Not priced yet</span>' in items["Agents fetch the same data"]
    assert '<span class="fl-note">Adds nothing to the total</span>' in html
    # a label, not a sentence or a link: smaller than the remark's 13.5px, the theme's muted ink, no underline
    rule = re.search(r"\.sheet \.fl-remarks \.fl-note \{([^}]*)\}", (JS.parent / "report.css").read_text(encoding="utf-8")).group(1)
    assert "font-size: 12px" in rule and "color: var(--ink-2)" in rule and "text-decoration: none" in rule


def test_priced_remarks_keep_their_saving_line(flow):
    html = flow["flowRemarks"]["text"]
    assert re.search(r'<span class="fl-sv">\$[0-9.]+</span> <span class="pill [^"]*">counted</span>', html)
    priced = [i for i in html.split("<li ")[1:] if "fl-sv" in i]
    assert "fl-note" not in "".join(priced)
    # the same saving lines as before this change
    assert [re.search(r"<br>(.*)</span></li>", i).group(1) for i in priced] == [
        f'<span class="fl-sv">${v}</span> <span class="pill review">counted</span>' for v in ("0.115", "0.020", "0.028")]


def test_the_router_remark_says_how_much_of_its_spend_could_be_replaced(loan, flow):
    html = flow["flowRemarks"]["text"]
    remark = next(_plain(i) for i in html.split("<li ")[1:] if "The router takes" in i)
    router = next(a for a in _report(loan)["graph"]["agent_graph"]["agents"] if a["id"] == "intake-supervisor")
    share = round(100 * _priced(flow)[0] / router["cost"])
    assert 0 < share < 100  # only a part of it: the remark must not read as if every call could go
    assert f"$0.115 of what intake-supervisor spent ({share}%) went to calls a rule, a script or a cache could replace." in remark
    assert "every time" not in remark


def _saving_on(loan, *agents):
    """The loan report with its counted savings placed on these agents, in turn."""
    data = copy.deepcopy(loan)
    counted = [f for f in _report(data)["summary"]["findings"] if f.get("counted")]
    assert len(counted) >= len(agents)
    for i, f in enumerate(counted):
        f["agent"] = agents[i % len(agents)]
    return data


def test_the_other_agents_remark_says_how_much_of_each_ones_spend_could_be_replaced(loan):
    data = _saving_on(loan, "pricing", "fraud-screening")
    remark = next(i for i in _render(data, [{"tab": "flow"}])["flowRemarks"]["text"].split("<li ")[1:] if "Other agents have calls to replace too" in i)
    costs = {a["id"]: a["cost"] for a in _report(data)["graph"]["agent_graph"]["agents"]}
    for agent in ("pricing", "fraud-screening"):
        saving = sum(f["saving"] for f in _report(data)["summary"]["findings"] if f.get("counted") and f["agent"] == agent)
        assert f"${saving:.3f} of what {agent} spent ({100 * saving / costs[agent]:.0f}%)" in _plain(remark)
    assert "went to calls a rule, a script or a cache could replace." in remark and "same next step" not in remark


def test_share_safe_hides_the_name_when_one_other_agent_has_a_saving(loan):
    data = _saving_on(loan, "pricing")
    shown = _render(data, [{"tab": "flow"}])["flowRemarks"]["text"]
    assert "Another agent has calls to replace too" in shown and "pricing" in shown
    safe = _render(data, [{"tab": "flow"}, {"check": "flowSafe"}])["flowRemarks"]["text"]
    assert "Another agent has calls to replace too" in safe and "pricing" not in safe


def test_the_router_remark_leaves_out_the_share_when_its_cost_is_not_known(loan):
    data = copy.deepcopy(loan)
    next(a for a in _report(data)["graph"]["agent_graph"]["agents"] if a["id"] == "intake-supervisor")["cost"] = 0
    text = _plain(_render(data, [{"tab": "flow"}])["flowRemarks"]["text"])
    assert "of what intake-supervisor spent went to calls a rule, a script or a cache could replace." in text


def test_a_findings_own_agent_places_its_saving(loan):
    # until the server names each finding's agent, savings on steps several agents run are listed together;
    # with the agent named, every dollar lands on its agent and the shared remark goes
    data = copy.deepcopy(loan)
    findings = _report(data)["summary"]["findings"]
    before = _render(data, [{"tab": "flow"}])
    assert "Counted on steps several agents share" in before["flowRemarks"]["text"]
    for f in findings:
        if f.get("counted") and f["title"] in ("llm_call ← route_after_kyc", "llm_call ← get_account_balance"):
            f["agent"] = "credit-assessment"
        elif f.get("counted") and f["title"] in ("llm_call ← place_hold",):
            f["agent"] = "fraud-screening"
        elif f.get("counted") and f["title"] in ("llm_call ← route_after_checks", "llm_call ← get_rate_table"):
            f["agent"] = "pricing"
    after = _render(data, [{"tab": "flow"}])
    assert "Counted on steps several agents share" not in after["flowRemarks"]["text"]
    assert sum(_priced(after)) == pytest.approx(sum(_priced(before)), abs=0.002)  # moved, never added


# --- no what if, the typical run, traffic -------------------------------------------------------

def test_the_flow_has_no_what_if_and_shows_spend_as_measured(loan):
    # the map shows what was spent and what could be saved; it never draws costs as if the remarks were applied
    assert "flowWhatIf" not in JS.read_text(encoding="utf-8") and "after the counted remarks" not in JS.read_text(encoding="utf-8")
    out = _render(loan, [{"tab": "flow"}, {"wait": 50}])
    assert "flowWhatIf" not in out
    s = _report(loan)["summary"]
    total = s["totals"]["cost"]
    assert _plain(out["flowSum"]["text"]).startswith(f"${total:.3f} spent") and "$0.164 (30%) could be saved" in _plain(out["flowSum"]["text"])
    assert 'class="fl-saved"' not in out["flowBase"]["text"] and "rules save" not in out["flowBase"]["text"]


def test_the_typical_run_follows_the_busiest_handoffs_and_says_it_is_not_recorded(loan):
    out = _render(loan, [{"tab": "flow"}, {"play": True}, {"wait": 12500}])
    run = out["flowRun"]["text"]
    assert run.startswith("A typical run: 10 steps") and "not a recorded run" in run


def test_traffic_dots_follow_each_handoff_by_its_share_and_can_be_turned_off(loan, flow):
    links = _report(loan)["graph"]["agent_graph"]["links"]
    expected = sum(max(1, round(link["share"] * 4)) for link in links if link["kind"] == "handoff") + \
        sum(1 for link in links if link["kind"] == "direct" and link.get("mode") == "return")
    assert flow["flowTrafficLayer"]["text"].count("<animateMotion") == expected
    off = _render(loan, [{"tab": "flow"}, {"check": "flowTraffic", "on": False}])
    assert off["flowTrafficLayer"]["text"] == ""


# --- share-safe: nothing anyone could match ----------------------------------------------------

def test_share_safe_shows_neutral_labels_and_no_name(loan):
    out = _render(loan, [{"tab": "flow"}, {"check": "flowSafe"}])
    shown = _plain(out["flowBase"]["text"] + out["flowRemarks"]["text"])
    ag = _report(loan)["graph"]["agent_graph"]
    for name in [a["id"] for a in ag["agents"]] + [d["id"] for d in ag["decisions"]] + ["get_customer_profile", "get_transaction_history"]:
        assert name not in shown, name
    assert "Router" in shown and "Agent A" in shown and "Decision 1" in shown and "Step 1" in shown
    assert not re.search(r"h:[0-9a-f]{7}", shown)  # no pseudonym either


# --- the tabs ------------------------------------------------------------------------------------

def test_tabs_switch_views_by_click_and_by_arrow_keys(loan):
    first = _render(loan)
    assert not first["viewSavings"]["hidden"] and first["viewFlow"]["hidden"]
    out = _render(loan, [{"key": "ArrowRight", "from": "savings"}])
    assert out["viewSavings"]["hidden"] and not out["viewFlow"]["hidden"]
    assert out["tabState"] == {"savings": {"selected": "false", "tabIndex": -1}, "flow": {"selected": "true", "tabIndex": 0}}
    home = _render(loan, [{"tab": "flow"}, {"key": "Home", "from": "flow"}])
    assert not home["viewSavings"]["hidden"] and home["tabState"]["savings"]["selected"] == "true"


# --- a loop's cost (the repeated passes): shown in its remark and its handoff row, never as a saving ----

def _with_loop_cost(loan, **cost):
    data = copy.deepcopy(loan)
    link = next(x for x in _report(data)["graph"]["agent_graph"]["links"] if x.get("mode") == "return")
    link["loop"].update(cost)
    return data


def _loop_remark(out):
    items = {re.search(r"<b>(.*?)</b>", i).group(1): i for i in out["flowRemarks"]["text"].split("<li ")[1:]}
    return _plain(items["A loop back"])


def test_a_loop_remark_says_what_the_repeated_passes_cost(loan, flow):
    out = _render(_with_loop_cost(loan, cost=0.0425, cost_per_run=0.0425, share_of_cost=0.077), [{"tab": "flow"}])
    remark = _loop_remark(out)
    assert "The repeated passes of kyc-verification cost $0.043, $0.043 a run that repeats, 8% of the spend." in remark
    assert "No saving: shown for context" in remark
    # a cost, not a saving: the priced remarks and the headline are the same as without it
    assert _priced(out) == _priced(flow) and out["flowSum"]["text"] == flow["flowSum"]["text"]


def test_a_loop_with_no_amount_says_so_and_shows_no_figure(loan):
    out = _render(_with_loop_cost(loan, cost=None, cost_per_run=None, share_of_cost=None), [{"tab": "flow"}])
    remark = _loop_remark(out)
    assert "No amount: some of its model calls have no cost." in remark and "$" not in remark


def test_a_graph_from_before_loop_costs_keeps_the_old_remark(flow):
    remark = _loop_remark(flow)
    assert "repeated passes" not in remark and "No amount" not in remark


# --- a decision an agent makes itself, which the layout puts inside that agent's box ----------------

def _with_chip(loan):
    """The loan report with its first decision handed to an agent: a chip in the box of one agent, handing
    work to another agent in the same row."""
    data = copy.deepcopy(loan)
    ag = _report(data)["graph"]["agent_graph"]
    boxes = {b["id"]: b for b in ag["layout"]["boxes"]}
    host, target = sorted((b for b in boxes.values() if b["kind"] == "agent"), key=lambda b: (b["y"], b["x"]))[:2]
    assert host["y"] == target["y"]
    d = ag["decisions"][0]
    d["agent"], host["h"] = host["id"], host["h"] + 32
    boxes[d["id"]].update(kind="chip", agent=host["id"], x=host["x"] + 8, y=host["y"] + host["h"] - 32, w=host["w"] - 16, h=20)
    ag["links"] = [link for link in ag["links"] if link.get("decision") != d["id"]] + [
        {"kind": "reads", "from_agent": host["id"], "decision": d["id"]},
        {"kind": "handoff", "decision": d["id"], "to_agent": target["id"], "share": 1, "mode": "either"}]
    return data, d, boxes[d["id"]], host, target


def test_an_agents_own_decision_is_drawn_over_its_box_not_under_it(loan):
    data, d, *_ = _with_chip(loan)
    base = _render(data, [{"tab": "flow"}])["flowBase"]["text"]
    assert base.count("fl-chip") == 1
    assert base.index("fl-chip") > base.rindex('class="fl-agent')  # later in an SVG is on top
    drawn = base[base.index("fl-chip"):].split("</g>")[0]
    assert f'<title>{d["id"]}: ' in drawn and "call" in drawn and "$" in drawn  # its calls and cost, in the tooltip
    assert drawn.count("<text") == 1  # one line: the chip has no room for more


def test_a_chips_handoff_to_an_agent_beside_it_runs_between_their_sides(loan):
    data, _, chip, _, target = _with_chip(loan)
    base = _render(data, [{"tab": "flow"}])["flowLinks"]["text"]
    start = f'M{chip["x"] + chip["w"]} {chip["y"] + chip["h"] / 2:g} C'
    end = f'{target["x"] - 2} {target["y"] + target["h"] / 2:g}"'
    path = next(p for p in re.findall(r'class="fl-hand"[^>]*', base) if start in p)
    assert end in path
    # and no line for the agent reading its own result
    assert base.count('class="fl-reads"') == sum(
        1 for link in _report(data)["graph"]["agent_graph"]["links"] if link["kind"] == "reads") - 1


# --- amounts ----------------------------------------------------------------------------------------

def test_thousands_are_separated_in_every_dollar_amount(loan):
    data = copy.deepcopy(loan)
    agents = _report(data)["graph"]["agent_graph"]["agents"]
    agents[0]["cost"], agents[1]["cost"], agents[2]["cost"] = 1234567.891, 999.99, 0.1234
    text = _plain(_render(data, [{"tab": "flow"}])["flowBase"]["text"])
    assert "$1,234,567.89" in text and "$999.99" in text and "$0.123" in text
    assert not re.search(r"\$\d{4}", text)
