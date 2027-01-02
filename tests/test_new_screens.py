"""The screens under Agent flow that a report turns on with ``new_screens``: Flow with numbers on its paths and one agent
at a time, Conversations and Expensive runs. Off, the report is exactly as it was."""
import copy
import json

import pytest
from test_agent_flow import FLOW, _load, _plain, _render
from test_graph import _agent_ev

from profiler_client.graph import build_graph
from profiler_client.report import render_html, view

WF = "loan-application"


def _work(*top, agents=2, more=0) -> dict:
    return {"agents": agents, "main": {"agent": top[0][0], "step": top[0][1]},
            "top": [{"agent": a, "step": s, "calls": n, "cost": c} for a, s, n, c in top],
            "more": {"actions": more, "cost": 0.5 if more else 0}, "tools": [{"name": "get_application", "calls": 3}], "tools_more": 0}


WORK = _work(("credit-assessment", "score_credit", 3, 2.0), ("pricing", "set_price", 1, 1.0), more=2)


def _cell(cost, carried):
    return {"calls": 4, "cost": cost, "input": 1000, "carried": carried, "workflow": WF, "work": WORK, "prompt": "SECRET"}


def _talks(rows=12) -> dict:
    listed = [{"code": f"c{i:06d}", "cost": 20.0 - i, "requests": 3, "trace_id": "h:SECRET",
               "cells": [_cell(9.0 - i / 3, 0), _cell(6.0 - i / 3, 400), _cell(5.0 - i / 3, 900)]} for i in range(rows)]
    return {"count": 40, "multi": 12, "cost": 400.0, "unpriced": 2, "top": {"count": 4, "share": 0.185},
            "requests": [{"n": n, "plus": False, "conversations": 40 // n, "count": 40 // n, "calls": 4.0, "cost": 3.0 * n, "input": 1000 * n,
                          "carried": c, "ratio": r, "work": WORK} for n, c, r in ((1, 0, 1.0), (2, 800, 1.4), (3, 2400, 2.2))], "rows": listed}


def _step(agent, step, extra, cost, calls):
    return {"agent": agent, "step": step, "extra": extra, "cost": cost, "calls": calls, "input": [1200, 2400]}


def _costly(times=2.0) -> dict:
    hi = 10 * times
    part = {"cost": [6.0, 14.0], "extra": 8.0, "more": 0.9, "tenths": [3, 4, 5, 5, 6, 6, 7, 8, 9, 14], "rest": {"steps": 0, "cost": 0},
            "steps": [_step("credit-assessment", "score_credit", 8.0, [6.0, 14.0], [2, 5])]}
    little = {**part, "cost": [4.0, 4.1], "extra": 0.1, "steps": [_step("pricing", "set_price", 0.1, [4.0, 4.1], [1, 1])]}
    return {"runs": 200, "count": 20, "share": 0.25, "agents": 3, "unpriced": 0, "cost": [10.0, hi], "extra": hi - 10, "more": 0.8,
            "tenths": [5, 6, 7, 8, 9, 10, 11, 12, 13, hi], "rest": {"steps": 4, "cost": 1.9},
            "steps": [_step("credit-assessment", "score_credit", 8.0, [6.0, 14.0], [2, 5]), _step("pricing", "set_price", 0.1, [4.0, 4.1], [1, 1])],
            "by_agent": {"credit-assessment": part, "pricing": little}, "run_id": "h:SECRET"}


@pytest.fixture(scope="module")
def loan():
    return _load(FLOW)


@pytest.fixture(scope="module")
def new(loan):
    report = copy.deepcopy(loan)
    report.update(new_screens=True, conversations=_talks())
    report["reports"][WF]["expensive_runs"] = _costly()
    agents = report["reports"][WF]["graph"]["agent_graph"]
    for link in agents["links"]:
        if link["kind"] != "reads":
            link["work"] = {"calls": 48, "cost": 1234.5} if link["to_agent"] == "credit-assessment" else {"calls": 7, "cost": None}
    return report


def test_a_report_without_the_screens_is_drawn_as_it_was(new, loan):
    off = {k: v for k, v in new.items() if k != "new_screens"}
    assert "conversations" not in view(off) and "new_screens" not in view(off)
    page = _render(off, [{"tab": "flow"}])
    before = _render(loan, [{"tab": "flow"}])
    for slot in ("flowBase", "flowRemarks", "flowSum"):
        assert page[slot]["text"] == before[slot]["text"]
    assert not page.get("flowLegend", {}).get("text")  # the legend in the page itself stays
    assert "data-who" not in page["flowBase"]["text"] and not page.get("flowPills", {}).get("text")
    assert not page.get("scConversations", {}).get("text") and not page.get("scExpensive", {}).get("text")
    assert page["classes"] == [] and "expensive_runs" not in view(off)["reports"][WF]


def test_a_report_from_before_the_numbers_gets_the_colours_and_offers_no_numbers(loan):
    page = _render({**loan, "new_screens": True}, [{"tab": "flow"}])
    assert page["classes"] == ["new-look"] and page["flowNumbers"]["hidden"] and "Numbers on a path" not in page["flowHow"]["text"]
    assert not page["flowPills"]["text"] and "fl-agent" in page["flowBase"]["text"]
    assert not page["scConversations"]["text"] and not page["scExpensive"]["text"]


def test_one_workflows_report_follows_the_switch_too(new):
    one = new["reports"][WF]
    on = view({**one, "new_screens": True})
    assert on["new_screens"] is True and on["expensive_runs"]["runs"] == 200
    off = view(one)
    assert "new_screens" not in off and "expensive_runs" not in off


def test_an_agent_with_no_cost_is_not_given_the_whole_workflows_numbers(new):
    free = copy.deepcopy(new)
    del free["reports"][WF]["expensive_runs"]["by_agent"]["pricing"]
    text = _plain(_render(free, [{"tab": "flow"}, {"screen": "expensive"}, {"pick": "agent", "value": "pricing"}])["scExpensive"]["text"])
    assert "pricing has no cost in these runs" in text and "25%" not in text


def test_each_path_says_the_calls_it_started_and_their_cost(new):
    page = _render(new, [{"tab": "flow"}])
    assert "48 calls · $1.2K" in page["flowPills"]["text"]
    assert ">7 calls<" in page["flowPills"]["text"]  # a call with no cost: the calls alone, no amount that is too low
    assert page["classes"] == ["new-look"] and not page["flowNumbers"]["hidden"] and "Numbers on a path" in page["flowHow"]["text"]
    assert "document-collection to kyc-verification" in _plain(page["flowBack"]["text"])  # the way back, under the map
    only = _render(new, [{"tab": "flow"}, {"check": "flowCalls", "on": False}])["flowPills"]["text"]
    assert "$1.2K" in only and "calls" not in only


def test_choosing_an_agent_fades_the_rest_and_holds_on_expensive_runs_but_not_on_conversations(new):
    who = {"who": "credit-assessment"}
    page = _render(new, [{"tab": "flow"}, who])
    base = page["flowBase"]["text"]
    assert 'class="fl-agent fl-dim"' in base and 'class="fl-agent"' in base  # its neighbours and itself stay
    assert "48 calls" in page["flowPills"]["text"] and ">7 calls<" not in page["flowPills"]["text"]
    assert "credit-assessment" in page["flowFact"]["text"] and not page["flowFact"]["hidden"]
    costly = _render(new, [{"tab": "flow"}, who, {"screen": "expensive"}])
    assert "credit-assessment is 80% of the extra cost of an expensive run" in _plain(costly["scExpensive"]["text"])
    talks = _render(new, [{"tab": "flow"}, who, {"screen": "conversations"}])
    assert 'data-pick="agent"' not in talks["scBar"]["text"] and "All agents together" in talks["scBar"]["text"]
    assert talks["scConversations"]["text"] == _render(new, [{"tab": "flow"}, {"screen": "conversations"}])["scConversations"]["text"]
    again = _render(new, [{"tab": "flow"}, who, who])  # a second click: everyone
    assert "fl-dim" not in again["flowBase"]["text"] and again["flowFact"]["hidden"]


def test_expensive_runs_says_what_makes_them_cost_more_and_that_it_is_no_saving(new):
    text = _plain(_render(new, [{"tab": "flow"}, {"screen": "expensive"}])["scExpensive"]["text"])
    assert "The most expensive 10% of runs hold 25% of the cost" in text and "2.0× a typical run ($10.00)" in text
    assert "Mostly more calls" in text and "80% of the extra $10.00 is more calls, 20% is bigger calls" in text
    assert "4 other steps" in text and "It isn’t a saving" in text
    assert "set_price" not in text  # a step that adds next to nothing isn't listed


def test_runs_that_cost_about_the_same_are_said_to_and_not_compared(new):
    even = copy.deepcopy(new)
    even["reports"][WF]["expensive_runs"] = _costly(1.1)
    text = _plain(_render(even, [{"tab": "flow"}, {"screen": "expensive"}])["scExpensive"]["text"])
    assert "All runs cost about the same" in text and "What makes them cost more" not in text


def test_an_agent_that_adds_nothing_points_to_the_one_that_does(new):
    text = _plain(_render(new, [{"tab": "flow"}, {"screen": "expensive"}, {"pick": "agent", "value": "pricing"}])["scExpensive"]["text"])
    assert "pricing isn’t why some runs cost more" in text and "Most of it comes from credit-assessment: 80%" in text


def test_conversations_shows_its_requests_and_what_each_did(new):
    page = _render(new, [{"tab": "flow"}, {"screen": "conversations"}, {"press": {"row": "1", "i": "2"}}])
    text = _plain(page["scConversations"]["text"])
    assert "4 of 40 conversations hold 19% of the cost" in text and "30 smaller conversations" in text and "Show 2 more" in text
    assert "Request 3 of 3" in text and "90% history" in text and "score_credit" in text and "Conversation c000001" in text
    assert "2 model calls have no cost" in text and "It is an estimate" in text
    assert page["scConversations"]["text"].count("<li>") == 10


@pytest.mark.parametrize("change", [{"multi": 0}, {"count": 1}])
def test_conversations_is_left_out_when_none_has_a_second_request(new, change):
    alone = {**new, "conversations": {**new["conversations"], **change}}
    page = _render(alone, [{"tab": "flow"}])
    assert "Conversations" not in page["scTabs"]["text"] and "Expensive runs" in page["scTabs"]["text"]
    assert not page["scConversations"]["text"]


def test_one_agent_has_no_map_and_opens_on_the_first_screen_it_has(new):
    alone = copy.deepcopy(new)
    del alone["reports"][WF]["graph"]
    page = _render(alone, [{"tab": "flow"}])
    assert page["flowBody"]["hidden"] and page["flowNone"]["hidden"] and not page["scConversations"]["hidden"]
    assert ">Flow<" not in page["scTabs"]["text"] and 'data-pick="agent"' not in page["scBar"]["text"]


def test_share_safe_holds_on_every_screen(new):
    page = _render(new, [{"tab": "flow"}, {"check": "flowSafe"}, {"press": {"row": "0", "i": "0"}}])
    for slot in ("scConversations", "scExpensive", "scBar", "flowPills", "flowBack", "flowBase"):
        for name in ("credit", "pricing", "score_credit", "set_price", "get_application", "kyc"):
            assert name not in page[slot]["text"], (slot, name)
    assert WF not in page["scConversations"]["text"] and "Request 1 of 3" in page["scConversations"]["text"]
    assert "c000000" not in page["scConversations"]["text"]  # nor a code that someone with the dataset could match


def test_only_what_the_screens_read_is_written_to_the_page(new):
    page = view(new)
    assert "SECRET" not in json.dumps(page) and "SECRET" not in render_html(new, "t")
    assert page["conversations"]["rows"][0]["cells"][1] == {k: v for k, v in _cell(6.0, 400).items() if k != "prompt"}
    assert page["reports"][WF]["expensive_runs"]["by_agent"]["pricing"]["extra"] == 0.1


def test_a_path_counts_the_work_from_its_handoff_to_the_next_one():
    def ev(event, agent, node, parent=None, cost=1.0, model="m"):
        return _agent_ev("r", event, agent, node, parent).model_copy(update={"cost": cost, "model": model})

    events = [ev("a", "boss", "route"), ev("b", "code", "write", "a"), ev("c", "code", "write", "b"), ev("t", "code", "save", "c", 0.5, None),
              ev("d", "test", "check", "c"), ev("e", "code", "write", "d", 4.0)]
    links = {(x.get("decision") or x["from_agent"], x["to_agent"]): x["work"]
             for x in build_graph(events, "wf", "invokes")["graph"]["agent_graph"]["links"] if x["kind"] != "reads"}
    assert links[("route", "code")] == {"calls": 2, "cost": 2.5} and links[("check", "code")] == {"calls": 1, "cost": 4.0}
    free = [e if e.event_id != "e" else e.model_copy(update={"cost": 0.0}) for e in events]
    links = {x.get("decision"): x["work"] for x in build_graph(free, "wf", "invokes")["graph"]["agent_graph"]["links"] if x["kind"] != "reads"}
    assert links["check"] == {"calls": 1, "cost": None} and links["route"]["cost"] == 2.5


def test_a_small_map_keeps_its_size_and_its_routers_bar_says_what_fits():
    def ev(run, event, agent, node, parent=None):
        return _agent_ev(run, event, agent, node, parent).model_copy(update={"cost": 1.0, "model": "m"})

    events = [e for i in range(20) for e in (ev(f"r{i}", f"a{i}", "a-supervisor-with-a-long-name", "route"), ev(f"r{i}", f"b{i}", "code", "write", f"a{i}"))]
    graph = build_graph(events, "wf", "invokes")["graph"]
    report = {"overview": {"workflows": [{"name": WF, "runs": 20, "spend": 40.0, "replaceable": 0, "share": 0, "findings": 0}],
                           "totals": {"spend": 40.0, "replaceable": 0, "share": 0, "findings": 0}},
              "reports": {WF: {"summary": {}, "graph": graph, "expensive_runs": _costly()}}, "new_screens": True}
    page = _render(report, [{"tab": "flow"}])
    assert "a-supervisor-with-a-long-name" in page["flowBase"]["text"] and "of spend" not in page["flowBase"]["text"]
    old = _render({k: v for k, v in report.items() if k != "new_screens"}, [{"tab": "flow"}])
    assert "a-supervisor-with-a-long-name · router · $20.00 · " in old["flowBase"]["text"]
