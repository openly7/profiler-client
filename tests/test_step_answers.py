"""The steps table says, for every step, the report's answer: deterministic, non-deterministic, or not enough evidence."""
import re
from pathlib import Path

from test_report_js import _render

LABELS = ("Deterministic", "Non-deterministic", "Not enough evidence")


def _report(actions: list[dict], opportunities: list[dict] | None = None) -> dict:
    return {"summary": {"totals": {"cost": 10.0, "runs": 3}, "opportunities": opportunities or [], "next_steps": []},
            "mine": {"by_agent": {"sup": {"actions": actions}}}}


def _step(node, classification=None, cost=1.0, **evidence):
    a = {"node": node, "occurrences": 4, "total_cost": cost, "evidence": evidence}
    if classification:
        a["classification"] = classification
    return a


def _rows(page: dict) -> dict:
    rows = re.findall(r'<tr class="(?!try)[^"]*" data-node="([^"]+)">(.*?)</tr>', page["steps"], re.DOTALL)
    return {node: body for node, body in rows}


def _cell(body: str, label: str) -> str:
    return re.search(rf'data-label="{label}">(.*?)</td>', body, re.DOTALL).group(1)


ACTIONS = [
    _step("det", "DETERMINISTIC", 3.0, occurrences=4, unique_inputs=2, repeated_inputs=2, determinism_confidence=0.9),
    _step("non", "NON_DETERMINISTIC", 2.0, occurrences=4, unique_inputs=2, repeated_inputs=2),
    _step("few", "INSUFFICIENT_EVIDENCE", 1.0, occurrences=2, unique_inputs=1),
]


def test_each_label_is_on_its_own_row_and_the_counts_match():
    page = _render(_report(ACTIONS))
    rows = _rows(page)
    got = {n: re.search(r'class="answer"[^>]*>([^<]+)<', _cell(b, "Answer")).group(1) for n, b in rows.items()}
    assert got == {"det": "Deterministic", "non": "Non-deterministic", "few": "Not enough evidence"}
    assert page["answers"] == "3 steps: 1 deterministic, 1 non-deterministic, 1 not enough evidence"
    for b in rows.values():
        assert sum(label in b for label in LABELS) == 1


def test_each_reason_for_not_enough_evidence_stays_on_the_row():
    page = _render(_report([
        _step("diff", "INSUFFICIENT_EVIDENCE", occurrences=3, unique_inputs=3),
        _step("unrec", "INSUFFICIENT_EVIDENCE", occurrences=3, unique_inputs=2, repeated_inputs=1),
        _step("few", "INSUFFICIENT_EVIDENCE", occurrences=1, unique_inputs=1),
    ]))
    rows = _rows(page)
    assert "every call had a different input" in _cell(rows["diff"], "Repeats")
    assert "what it saw isn’t recorded" in _cell(rows["unrec"], "Repeats")
    assert "Can’t tell yet" in _cell(rows["few"], "Repeats")
    assert all("Not enough evidence" in _cell(b, "Answer") for b in rows.values())


def test_a_step_without_a_classification_has_no_label():
    page = _render(_report([_step("old"), _step("det", "DETERMINISTIC")]))
    rows = _rows(page)
    assert re.search(r"<td></td>\s*<td data-label=\"Repeats\">", rows["old"])  # an empty cell, no label
    assert "<span class=\"muted\">None</span>" in _cell(rows["old"], "Repeats")
    assert page["answers"] == "1 step: 1 deterministic, 0 non-deterministic, 0 not enough evidence"
    assert _render(_report([_step("old")]))["answers"] == ""


def test_older_results_with_no_answers_keep_the_table_as_it_was():
    page = _render(_report([_step("old"), _step("older", cost=0.0)]))
    assert page["answers"] == ""
    assert "Answer" not in page["steps"]
    assert "<th>Step</th>" in page["steps"] and "<th>Repeats</th>" in page["steps"]
    assert re.search(r'<tr class="more"><td colspan="4">', page["steps"])
    assert len(re.findall(r"<td", _rows(page)["old"])) == 4


def test_headline_and_repeats_cells_are_what_they_were():
    opp = [{"type": "CACHE_RESULT", "nodes": ["det"], "title": "det", "saving": 1.5, "observations": 4, "action": "Cache it"}]
    report = _report(ACTIONS, opp)
    report["summary"]["replaceable"] = {"cost": 1.5, "findings": 1}
    page = _render(report)
    # the figures as the renderer showed them before the Answer column (checked against the previous report.js)
    assert page["head"] == "<b>15%</b> of this workflow’s spend went to calls a rule, a script or a cache could replace."
    assert page["says"] == (
        "<li>One run costs about <b>$3.33</b>.</li><li>The biggest cost is <span class=\"step\">det</span>: <b>$3.00</b>, "
        "30% of the spend.</li><li><b>$1.50</b> (15%) went to calls a rule, a script or a cache could replace, from 1 finding, "
        "each call counted once.</li><li>There is 1 change to try, on the rows marked <strong>Try:</strong> in the table below.</li>"
        "<li>For 1 step, the report can’t tell yet whether calls repeat: it needs more runs of this workflow.</li>")
    assert {n: _cell(x, "Cost") for n, x in _rows(page).items()} == {
        "det": '$3.00<span class="note">30%</span>', "non": '$2.00<span class="note">20%</span>',
        "few": '$1.00<span class="note">10%</span>'}
    assert {n: _cell(x, "Repeats") for n, x in _rows(page).items()} == {
        "det": '<div class="find">3 of 4 calls, $1.50</div>',
        "non": '<span class="muted">None</span>',
        "few": '<span class="muted">Can’t tell yet</span>'}


def _finding(o: dict, **kw) -> dict:
    return {k: o.get(k) for k in ("type", "nodes", "title", "saving", "observations", "action")} | {"counted": True, "risk": "low"} | kw


def test_a_steps_findings_are_under_it_with_what_it_can_save_and_no_advice_twice():
    cache = {"type": "CACHE_RESULT", "nodes": ["det"], "title": "det", "saving": 1.5, "observations": 4, "action": "Cache it"}
    rule = {"type": "CONDITIONAL_LLM_BYPASS", "nodes": ["det"], "title": "det", "saving": 2.0, "observations": 4, "action": "Use a rule"}
    shared = {"type": "CROSS_AGENT_DUPLICATE", "nodes": ["non"], "title": "non", "saving": 0.7, "observations": 3, "action": "Fetch once"}
    report = _report(ACTIONS, [cache, rule, shared])
    report["summary"]["findings"] = [_finding(rule, counted=False), _finding(cache), _finding(shared)]
    page = _render(report)
    rows = _rows(page)
    # only what the headline counts, though another saves more; the repeats' own cost stays in its column
    assert re.sub("<[^>]+>", " ", _cell(rows["det"], "Can save")).split() == ["$1.50", "2", "findings"]
    assert re.sub("<[^>]+>", " ", _cell(rows["non"], "Can save")).split() == ["$0.700", "1", "finding"]
    assert _cell(rows["det"], "Repeats") == '<div class="find">3 of 4 calls, $1.50</div>'
    assert "Can save" not in rows["few"]
    # the only advice left is about data the report needs, which no finding says
    assert re.findall(r"<strong>Try:</strong> (\w+ \w+)", page["steps"]) == ["Only 0"]
    assert "<li>The changes to try are under “Costs and findings”, each under its step.</li>" in page["says"]


def test_repeats_the_list_dropped_keep_their_cost_with_no_advice():
    cache = {"type": "CACHE_RESULT", "nodes": ["det"], "title": "det", "saving": 1.5, "observations": 4, "action": "Cache it"}
    report = _report(ACTIONS, [cache])
    report["summary"]["findings"] = []
    page = _render(report)
    assert _cell(_rows(page)["det"], "Repeats") == '<div class="find">3 of 4 calls, $1.50</div>'
    assert "Cache it" not in page["steps"] and "Can save" not in page["steps"]
    assert "There are no changes to try yet." in page["says"]


def test_the_same_step_in_two_agents_gets_each_its_own_finding():
    opp = {"type": "CACHE_RESULT", "nodes": ["look"], "title": "look", "saving": 1.0, "observations": 4, "action": "Cache it"}
    report = _report([], [{**opp, "identity": {"agent": a}} for a in ("one", "two")])
    report["mine"]["by_agent"] = {a: {"actions": [_step("look", cost=3.0)]} for a in ("one", "two")}
    report["summary"]["findings"] = [_finding(opp), _finding(opp)]  # an exact pair: the list names no agent
    assert _render(report)["steps"].count(">1 finding</button>") == 2


def test_a_finding_that_names_no_agent_goes_to_the_step_its_saving_fits():
    # two agents have a step of one name; the list doesn't say whose finding each is, and no step saves more than it cost
    finds = [{"type": "CONDITIONAL_LLM_BYPASS", "nodes": ["turn"], "title": "turn", "saving": x, "observations": 9, "action": "a"}
             for x in (34.2, 31.4)]
    report = _report([])
    report["mine"]["by_agent"] = {"big": {"actions": [_step("turn", cost=34.5)]}, "small": {"actions": [_step("turn", cost=31.6)]}}
    for order in (finds, finds[::-1]):
        report["summary"]["findings"] = [_finding(f) for f in order]
        cells = re.findall(r'data-label="Cost">\$([\d.]+)<.*?data-label="Can save"><b>\$([\d.]+)<', _render(report)["steps"], re.DOTALL)
        assert cells == [("34.50", "34.20"), ("31.60", "31.40")]
    # the next steps name the agent of an LLM turn: that wins
    report["summary"]["next_steps"] = [{"type": finds[0]["type"], "title": "turn", "nodes": ["turn"], "step": "replay", "agent": "big",
                                        "saving": 31.4, "observations": 9, "risk": "low", "turns": [{"title": "turn", "saving": 31.4, "observations": 9}]}]
    report["summary"]["findings"] = [_finding(finds[1])]
    assert re.search(r'\$34\.50.*?data-label="Can save"><b>\$31\.40<', _render(report)["steps"], re.DOTALL)


def test_the_label_is_words_in_theme_colours():
    # the answer is its words, never a colour alone; its colours are the theme's own ink, so it reads in light and dark
    css = (Path(__file__).parent.parent / "src" / "profiler_client" / "static" / "report.css").read_text(encoding="utf-8")
    rules = re.findall(r"\.sheet \.tbl \.answer[^{]*\{([^}]*)\}", css)
    assert rules and all(re.findall(r"color:\s*([^;]+)", r) == [c] for r, c in zip(rules, ("var(--ink)", "var(--ink-2)")))
