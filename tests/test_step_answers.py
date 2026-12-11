"""The steps table says, for every step, the report's answer: deterministic, non-deterministic, or not enough evidence."""
import re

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
    assert _cell(rows["old"], "Answer") == ""
    assert "<span class=\"muted\">None</span>" in _cell(rows["old"], "Repeats")
    assert page["answers"] == "1 step: 1 deterministic, 0 non-deterministic, 0 not enough evidence"
    assert _render(_report([_step("old")]))["answers"] == ""


def test_headline_and_repeats_cells_are_what_they_were():
    opp = [{"type": "CACHE_RESULT", "nodes": ["det"], "title": "det", "saving": 1.5, "observations": 4, "action": "Cache it"}]
    report = _report(ACTIONS, opp)
    report["summary"]["replaceable"] = {"cost": 1.5, "findings": 1}
    page = _render(report)
    assert page["head"] == "<b>15%</b> of this workflow’s spend went to calls a rule, a script or a cache could replace."
    assert {n: _cell(x, "Repeats") for n, x in _rows(page).items()} == {
        "det": '<div class="find">3 of 4 calls, $1.50</div>',
        "non": '<span class="muted">None</span>',
        "few": '<span class="muted">Can’t tell yet</span>'}
