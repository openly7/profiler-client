"""The questions the Analyze page offers: they fit the report, and hold codes instead of its names."""
import gzip
import json
from pathlib import Path

import pytest
from test_analyze import KEPT, SEALED, _connected, _names, _sent, no_keys, stand_in  # noqa: F401 -- fixtures

from profiler_client import questions
from profiler_client.analyze import Analyze, Chat
from profiler_client.page import STATIC
from profiler_client.pseudonym import TOKEN
from profiler_client.report import keep_last_report

DATA = Path(__file__).parent / "data"


def _report(agents=("planner", "checker"), loops=(), findings=(), saving=5.0, workflow="nightly-claims", spend=10.0) -> dict:
    """One workflow. ``loops`` are (the agent work comes back to, what it cost, in how many runs)."""
    links = [{"kind": "direct", "from_agent": agents[0], "to_agent": agents[-1], "mode": "both", "runs": 9, "share": 1.0}] if len(agents) > 1 else []
    links += [{"kind": "direct", "from_agent": agents[0], "to_agent": to, "mode": "return", "runs": runs, "share": 0.5,
               "loop": {"runs": runs, "share_of_runs": 0.5, "passes": 2.0, "cost": cost}} for to, cost, runs in loops]
    return {"mode": "full", "observe": {"selected_workflow": workflow},
            "summary": {"totals": {"cost": spend, "runs": 9}, "replaceable": {"cost": saving}, "findings": list(findings)},
            "graph": {"nodes": [], "edges": [], "agent_graph": {
                "agents": [{"id": a, "runs": 9, "steps": 1, "cost": 1.0} for a in agents], "decisions": [], "links": links}}}


def _finding(kind, step, saving=0.0, seen=9) -> dict:
    return {"type": kind, "title": step, "nodes": [step], "action": "x", "saving": saving, "observations": seen, "risk": "high", "risk_reasons": []}


def _several(*reports: dict) -> dict:
    return {"overview": {"workflows": []}, "reports": {r["observe"]["selected_workflow"]: r for r in reports}}


def _offered(data: dict) -> list[str]:
    """What the page shows, with the names in place."""
    chat = Chat(json.dumps(data).encode(), "today")
    return [_shown(q) for q in chat.questions()]


def _shown(question: dict) -> str:
    text = question["text"]
    for code, name in question["names"].items():
        text = text.replace(code, name)
    return text


def test_a_report_without_loops_or_unstable_steps():
    assert _offered(_report()) == [questions.MONEY, questions.REPEATS, questions.FIX, questions.RISK, questions.TRUST]


def test_the_loop_that_costs_the_most_is_asked_about():
    offered = _offered(_report(loops=[("planner", 1.0, 8), ("checker", 4.0, 2)]))
    assert offered[1] == "What does it cost when work comes back to checker?"
    assert questions.REPEATS not in offered


def test_a_loop_without_a_cost_is_asked_about_without_one():
    assert _offered(_report(loops=[("planner", None, 3), ("checker", None, 7)]))[1] == "How often does work come back to checker?"


def test_a_report_that_counts_no_saving_is_not_asked_which_are_low_risk():
    offered = _offered(_report(saving=0))
    assert offered[3] == questions.NO_SAVING
    assert questions.RISK not in offered


def test_an_unstable_step_takes_the_last_place():
    offered = _offered(_report(findings=[_finding("REVIEW_HIDDEN_STATE", "rare_step", seen=2), _finding("REVIEW_HIDDEN_STATE", "route_claim", seen=50)]))
    assert offered[4] == "Why does route_claim give different results for the same input?"
    assert len(offered) == questions.FIRST


def test_with_several_workflows_the_question_names_its_own():
    quiet = _report(workflow="weekly-audit", spend=99.0)
    loops = _report(loops=[("checker", 4.0, 2)], findings=[_finding("REVIEW_HIDDEN_STATE", "route_claim")])
    offered = _offered(_several(quiet, loops))
    assert offered[1] == "What does it cost when work comes back to checker in nightly-claims?"
    assert offered[4] == "Why does route_claim give different results for the same input in nightly-claims?"


def test_a_name_that_was_cut_is_left_out():
    offered = _offered(_report(agents=("planner", " ".join(f"part{i}" for i in range(80))), loops=[(" ".join(f"part{i}" for i in range(80)), 4.0, 2)]))
    assert offered[1] == "Where do agents loop, and what does it cost?"


def test_without_the_name_list_no_question_is_about_a_code():
    data = _report(loops=[("h:" + "a" * 64, 4.0, 2)], findings=[_finding("REVIEW_HIDDEN_STATE", "h:" + "b" * 64)])
    chat = Chat(json.dumps(data).encode(), "today")
    assert chat.names.lost
    assert [q["text"] for q in chat.questions()] == [questions.MONEY, "Where do agents loop, and what does it cost?", questions.FIX,
                                                     questions.RISK, questions.TRUST]


@pytest.mark.parametrize("raw", [KEPT, SEALED, *(gzip.decompress((DATA / "holdout-check" / f"{name}.json.gz").read_bytes()) for name in ("passed", "failed-counted"))])
def test_a_question_holds_codes_and_is_sent_as_it_is_offered(raw):
    chat = Chat(raw, "today")
    offered = chat.questions()
    assert len(offered) == questions.FIRST
    for q in offered:
        assert not TOKEN.search(q["text"])
        for name in _names(raw):
            assert name not in q["text"].split()
        assert all(code in q["text"] for code in q["names"])
        assert chat.names.seal(q["text"]) == q["text"]


def test_names_that_a_question_would_send_as_typed_are_codes_too():
    """``Names.seal`` leaves a one-character name as it is typed, but here the client writes the question."""
    data = _report(agents=("planner", "Q"), loops=[("Q", 4.0, 2)])
    first = Chat(json.dumps(data).encode(), "today").questions()[1]
    assert list(first["names"].values()) == ["Q"]
    assert "Q" not in first["text"]


def test_after_an_answer_what_was_asked_is_not_offered_again(stand_in):  # noqa: F811
    chat = _connected(stand_in, json.dumps(_report(loops=[("checker", 4.0, 2)])).encode())
    first = chat.state()["questions"]
    out = chat.ask(first[1]["text"])
    assert "checker" not in _sent(stand_in)
    assert [q["text"] for q in out["questions"]] == [questions.MONEY, questions.FIX, questions.RISK]
    assert chat.state()["questions"] == out["questions"]
    for q in (questions.MONEY, questions.FIX, questions.RISK):
        out = chat.ask(q)
    assert [q["text"] for q in out["questions"]] == [questions.TRUST, questions.REPEATS, questions.FLOW]
    assert chat.clear()["questions"] == first


def test_offering_questions_asks_no_llm(stand_in):  # noqa: F811
    chat = _connected(stand_in)
    assert len(chat.state()["questions"]) == questions.FIRST
    assert stand_in.seen == []


def test_no_report_no_questions():
    assert Analyze().state()["questions"] == []


def test_a_step_named_like_html_is_shown_as_text():
    bad = "<img/src=x/onerror=alert(1)>"
    data = _report(findings=[_finding("REVIEW_HIDDEN_STATE", bad)])
    keep_last_report(json.dumps(data).encode())
    question = Analyze().state()["questions"][4]
    assert "<" not in question["text"]
    assert _shown(question) == f"Why does {bad} give different results for the same input?"
    page = (STATIC / "analyze.html").read_text(encoding="utf-8")
    assert "innerHTML" not in page
    assert "...leaf(q.text, q.names)" in page
