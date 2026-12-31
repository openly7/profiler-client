"""One card per decision across workflows, with its rule and its held-out check, and the heat map of agents by workflow.

A card says "always" only when its findings cover every call of the step; the check of a card is passed only when every
finding behind it passed, and never makes a "Review first" card ready. Run in Node with a stand-in page.
"""
import copy
import json
import re

import pytest
from test_report_tabs import _load, _open, _render, _shown

HASH_A, HASH_B = "h:" + "a1b2c3d" + "0" * 57, "h:" + "b2c3d4e" + "0" * 57
RULE = "Replace the LLM call with a rule that returns {}/success:" + "h:" + "f" * 64
LOOKUP = "Replace the LLM call with a lookup from its input to its choice ({} entries)"


def _finding(step: str, calls: int, saving: float, action: str, **more) -> dict:
    return {"type": "CONDITIONAL_LLM_BYPASS", "title": step, "nodes": [step], "action": action, "observations": calls,
            "saving": saving, "counted": True, "risk": "low", "risk_reasons": [f"same choice in all {calls} calls"], **more}


def _data(workflows: dict[str, list[dict]], calls: dict[str, int] | None = None, checks: dict[str, list[dict]] | None = None) -> dict:
    """A report over ``workflows``; ``calls`` gives a step's calls where they are more than its findings cover."""
    rows, reports = [], {}
    for wf, findings in workflows.items():
        saved = sum(f["saving"] for f in findings if f["counted"])
        rows.append({"name": wf, "runs": 10, "spend": 100.0, "replaceable": saved, "findings": len(findings)})
        steps = {f["nodes"][0]: 0 for f in findings}
        for f in findings:
            steps[f["nodes"][0]] += f["observations"]
        actions = [{"node": s, "occurrences": (calls or {}).get(s, n)} for s, n in steps.items()]
        reports[wf] = {"summary": {"findings": findings, "totals": {"cost": 100.0}}, "mine": {"by_agent": {"router": {"actions": actions}}}}
        if checks:
            reports[wf]["holdout_replay"] = {"entries": {str(i): e for i, e in enumerate(checks[wf])}}
    spend, saved = 100.0 * len(rows), sum(r["replaceable"] for r in rows)
    return {"overview": {"workflows": rows, "totals": {"spend": spend, "replaceable": saved, "findings": len(rows)}}, "reports": reports}


def _cards(data: dict, actions: list | None = None) -> list[str]:
    return _render(data, actions)["svActions"]["text"].split('<li class="sv-act">')[1:]


def _title(card: str) -> str:
    return re.search(r"<h4>(.*?)</h4>", card)[1]


def _rule(card: str) -> str | None:
    found = re.search(r'<pre class="sv-rule">(.*?)</pre>', card, re.DOTALL)
    return found[1].replace("&quot;", '"') if found else None


def _words(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _rows(card: str) -> list[tuple[str, str, tuple[str, str] | None]]:
    """What a card says of each workflow: its name, its amount, and its held-out check."""
    found = re.search(r'<ul class="sv-by">(.*?)</ul>', card, re.DOTALL)
    rows = re.findall(r"<li><span>(.*?)</span> <b>(.*?)</b>(.*?)</li>", found[1], re.DOTALL) if found else []
    return [(_words(name), amount, _badge(check) if check else None) for name, amount, check in rows]


# --- one card per decision -------------------------------------------------------------------------

def test_one_decision_in_several_workflows_is_one_card_with_its_rule_and_each_workflows_part():
    data = _data({"dev-bugfix": [_finding("choose_depth", 30, 3.0, RULE.format("full"))],
                  "dev-feature": [_finding("choose_depth", 20, 5.0, RULE.format("full"))]})
    [card] = _cards(data)
    assert _title(card) == "Depth is always “full”" and _rule(card) == 'depth = "full"'
    assert "Saves $8.00" in card and "choose_depth · 2 workflows · 50 calls" in _words(card)
    assert [(n, v) for n, v, _ in _rows(card)] == [("feature", "$5.00"), ("bugfix", "$3.00")]  # they add up to the card
    assert card.index('class="sv-by"') < card.index("<details>")  # in sight, not under "Show me how"
    assert "Replace the model call with the rule above." in card


def test_answers_that_differ_between_workflows_are_given_for_each():
    [card] = _cards(_data({"dev-bugfix": [_finding("route_after_spec", 30, 3.0, RULE.format("code"))],
                           "dev-feature": [_finding("route_after_spec", 20, 2.0, RULE.format("design"))]}))
    assert _title(card) == "Route after spec never changes within a workflow"
    assert _rule(card) == 'bugfix: "code"\nfeature: "design"'


def test_a_lookup_says_how_large_its_table_is():
    [card] = _cards(_data({"a": [_finding("choose_scope", 30, 3.0, LOOKUP.format(2))], "b": [_finding("choose_scope", 9, 1.0, LOOKUP.format(3))]}))
    assert _title(card) == "Scope follows from its input" and _rule(card) == "scope = lookup[input]"
    assert "2 to 3 entries in each workflow" in card


@pytest.mark.parametrize(("findings", "calls"), [
    ([_finding("choose_depth", 30, 3.0, RULE.format("full"))], {"choose_depth": 31}),  # one call the finding doesn't cover
    ([_finding("choose_depth", 30, 3.0, RULE.format("full")), _finding("choose_depth", 20, 2.0, RULE.format("light"))], None),  # two answers
    ([_finding("choose_depth", 30, 3.0, RULE.format(HASH_A))], None),  # an answer nobody can read
    ([_finding(HASH_A, 30, 3.0, RULE.format("full"))], None),
])
def test_always_is_never_said_of_a_step_whose_answer_the_report_cannot_vouch_for(findings, calls):
    [card] = _cards(_data({"a": findings}, calls))
    assert _title(card) == "Replace an LLM decision with a rule" and _rule(card) is None and "always “" not in card


def test_ready_and_review_savings_stay_on_cards_of_their_own():
    data = _data({"a": [_finding("choose_depth", 30, 3.0, RULE.format("full"))],
                  "b": [_finding("choose_depth", 20, 9.0, RULE.format("full"), risk="medium")]})
    cards = _cards(data)
    assert [re.search(r'class="pill (\w+)"', c)[1] for c in cards] == ["ready", "review"]


def test_the_calls_of_a_model_between_steps_are_not_merged_across_workflows():
    after = lambda wf: [_finding("llm_call ← fetch", 30, 3.0, RULE.format("send"))]
    assert len(_cards(_data({"a": after("a"), "b": after("b")}))) == 2


def test_the_monthly_figures_are_of_the_whole_card():
    data = _data({"a": [_finding("choose_depth", 30, 3.0, RULE.format("full"))], "b": [_finding("choose_depth", 20, 5.0, RULE.format("full"))]})
    [card] = _cards(data, [{"runs": 2000}])  # $8 over 20 runs
    assert "about $800 a month" in card


# --- the held-out check ----------------------------------------------------------------------------

def _entry(result: str, matched: int = 10, **more) -> dict:
    return {"row": 0, "result": result, "matched": matched, "mismatched": 0, "held_out_runs": 5, **more}


def _checked(first: dict | None, second: dict | None, **more) -> str:
    finding = lambda: [_finding("choose_depth", 30, 3.0, RULE.format("full"), **more)]
    [card] = _cards(_data({"a": finding(), "b": finding()}, {"choose_depth": 40}, {"a": [first] if first else [], "b": [second] if second else []}))
    return card


def _badge(card: str) -> tuple[str, str]:
    """The first check shown."""
    found = re.search(r'<p class="sv-check"><b class="ck" data-result="(\w+)">[^<]*</b>(.*?)</p>', card, re.DOTALL)
    return found[1], _words(found[2])


def test_each_workflows_row_shows_its_own_check_and_the_card_shows_no_other():
    # 30 calls found and 10 more matched on held-out runs are all 40 calls of the step, so the rule stands
    card = _checked(_entry("passed"), _entry("passed"))
    passed = ("passed", "10 of 10 calls matched, out of 5 held-out runs")
    assert [c for *_, c in _rows(card)] == [passed, passed] and _rule(card) == 'depth = "full"'
    assert card.count('class="ck"') == 2
    card = _checked(_entry("passed"), _entry("insufficient_evidence", 2, reason="too_few_calls"))
    assert [c for *_, c in _rows(card)] == [passed, ("insufficient_evidence", "too few calls")]
    assert [c for *_, c in _rows(_checked(_entry("passed"), None))] == [passed, ("not_checkable", "")]
    card = _checked(_entry("passed"), _entry("failed", 8, mismatched=2))
    assert _rows(card)[1][2][0] == "failed" and _rule(card) is None


def _one_workflow(first: dict | None, second: dict | None) -> str:
    """The card of a step with two findings in one workflow, each with its check."""
    findings = [_finding("choose_depth", 15, 3.0, RULE.format("full")) for _ in range(2)]
    checks = [{**e, "row": i} for i, e in enumerate((first, second)) if e]
    [card] = _cards(_data({"a": findings}, {"choose_depth": 50}, {"a": checks}))
    return card


def test_a_card_of_one_workflow_passed_only_when_every_finding_behind_it_passed():
    card = _one_workflow(_entry("passed"), _entry("passed"))
    assert _badge(card) == ("passed", "20 of 20 calls matched, out of 5 held-out runs") and _rule(card) == 'depth = "full"'
    assert not _rows(card)
    assert _badge(_one_workflow(_entry("passed"), _entry("insufficient_evidence", 2, reason="too_few_calls"))) == \
        ("insufficient_evidence", "only 1 of 2 findings passed")
    assert _badge(_one_workflow(_entry("passed"), None)) == ("not_checkable", "only 1 of 2 findings passed")
    card = _one_workflow(_entry("passed"), _entry("failed", 8, mismatched=2))
    assert _badge(card) == ("failed", "1 of 2 findings failed") and _rule(card) is None


def test_a_passed_check_leaves_the_risk_as_it_is_and_the_card_says_why():
    card = _checked(_entry("passed"), _entry("passed"), risk="medium", risk_reasons=["same choice in all 30 calls", "workflow_version not recorded"])
    assert "Review first" in card and "Ready" not in card and "The workflow version isn’t recorded" in card


def test_a_report_without_the_check_says_nothing_about_it():
    [card] = _cards(_data({"a": [_finding("choose_depth", 30, 3.0, RULE.format("full"))]}))
    assert "sv-check" not in card and "held-out" not in card


# --- the heat map ----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def two() -> dict:
    """The loan report twice, as two workflows; the second calls its pricing agent "quotes"."""
    data = _load("agent-flow")
    [report] = data["reports"].values()
    other = json.loads(json.dumps(report).replace('"pricing"', '"quotes"'))
    row = data["overview"]["workflows"][0]
    data["reports"] = {"loans-home": report, "loans-car": other}
    data["overview"]["workflows"] = [{**row, "name": n} for n in data["reports"]]
    return data


HEAT = [{"goLink": "heat"}]


def _cells(html: str) -> dict[tuple[str, str], str]:
    heads = [_words(h) for h in re.findall(r'<th scope="col">(.*?)</th>', html)][1:]
    out = {}
    for row in re.findall(r'<tr><th scope="row">.*?</tr>', html, re.DOTALL):
        agent = _words(re.search(r'<th scope="row">(.*?)</th>', row)[1])
        out |= {(agent, h): c for h, c in zip(heads, re.findall(r"<td.*?</td>", row, re.DOTALL), strict=True)}
    return out


def test_the_heat_map_opens_from_the_savings_report_and_hides_the_picker(two):
    out = _render(two)
    assert not out["svHeat"]["hidden"]
    out = _render(two, HEAT)
    assert _shown(out) == ["workflows"] and not out["nest-heat"]["hidden"] and out["wfPickRow"]["hidden"]
    assert not _render(two, [*HEAT, {"nest": "money"}])["wfPickRow"]["hidden"]


def test_each_cell_is_what_that_agent_spent_in_that_workflow(two):
    cells = _cells(_render(two, HEAT)["nest-heat"]["text"])
    agents = two["reports"]["loans-home"]["graph"]["agent_graph"]["agents"]
    for a in agents:
        assert f"<b>${a['cost']:.3f}</b>" in cells[a["id"], "home"], a["id"]
        whole = a["cost"] * (1 if a["id"] == "pricing" else 2)
        assert f"<b>${whole:.3f}</b>" in cells[a["id"], "All"]
    assert "not used" in cells["pricing", "car"] and "not used" in cells["quotes", "home"]
    saves = {k for k, c in cells.items() if 'class="hm-c has"' in c}
    assert saves and all("save $" in cells[k] for k in saves)


def test_the_heat_map_lists_the_steps_that_cost_most(two):
    html = _render(two, HEAT)["nest-heat"]["text"]
    costs = [x["total_cost"] * 2 for a in two["reports"]["loans-home"]["mine"]["by_agent"].values() for x in a["actions"]]
    shown = [float(v) for v in re.findall(r"</span><b>\$([\d.]+)</b><span class=\"hm-of\">", html)]
    assert shown == pytest.approx(sorted(costs, reverse=True)[:3], abs=0.001)


def test_a_host_menu_lists_the_heat_map_only_when_there_is_one(two):
    parts = lambda out: [x["id"] for x in next(p for p in out["navs"][-1] if p["id"] == "workflows")["parts"]]
    assert "heat" in parts(_render(two, opts={"nav": True}))
    assert _open(_render(two, [{"go": ["workflows", "heat"]}], {"nav": True})["navs"][-1]) == ["workflows", "heat"]
    one = _load("agent-flow")  # one workflow has nothing to compare: Agent flow shows it
    out = _render(one, [{"tab": "workflows"}], {"nav": True})
    assert "heat" not in parts(out) and out["svHeat"]["hidden"] and out["nested"]["heat"]["hidden"]
    assert _render(_load("savings-overview"))["svHeat"]["hidden"]  # several workflows, with no agents recorded


def test_a_cost_that_is_missing_is_not_drawn_as_zero_and_nothing_is_concluded(two):
    data = copy.deepcopy(two)
    report = data["reports"]["loans-car"]
    report["graph"]["agent_graph"]["agents"][0]["cost"] = None
    report["data_quality"] = {"gaps": [{"key": "cost", "label": "cost ($)", "status": "partial", "unpriced": 3}]}
    html = _render(data, HEAT)["nest-heat"]["text"]
    agent = report["graph"]["agent_graph"]["agents"][0]["id"]
    assert "no cost" in _cells(html)[agent, "car"] and "hm-lead" not in html and "3 LLM calls have" in _words(html)


def test_a_pseudonymous_agent_keeps_one_name_across_the_workflows(two):
    # "Agent 1" is a name one workflow's report gives; the map covers several
    agent = two["reports"]["loans-home"]["graph"]["agent_graph"]["agents"][1]["id"]
    data = json.loads(json.dumps(two).replace(f'"{agent}"', f'"{HASH_B}"'))
    html = _render(data, HEAT)["nest-heat"]["text"]
    assert "b2c3d4e" in html and "Agent 1" not in html


def test_on_paper_the_heat_map_prints_once(two):
    out = _render(two, [{"print": "beforeprint"}])
    assert out["wfHeat"]["text"].count('<table class="hm">') == 1
    assert all('<table class="hm">' not in str(p) for p in out["papers"].values())
    assert re.search(r'id="wf-heat"[^>]*class="nest none"', out["sheet"])  # the tab's own copy never prints
    assert _render(two, [{"print": "beforeprint"}, {"print": "afterprint"}])["wfHeat"]["text"] == ""
