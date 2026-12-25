"""No savings percentage without the cost of the LLM calls (issue #74).

A saving is a share of the spend. When LLM calls have no cost, recorded or priced, the spend leaves them out,
so the share comes out wrong. Each case asserts what the headline shows; the gaps are what the client's own
quality check says of real events, and the two controls keep their percentage.
"""
import copy
import gzip
import json
import re

import pytest
from test_agent_flow import FLOW
from test_agent_flow import _render as _render_flow
from test_held_unrecorded import DATA
from test_savings import _render, _text

from profiler_client.contract import TokenUsage, Tool, TraceEvent
from profiler_client.readiness import check_data_quality
from profiler_client.report import view

HELD = DATA / "stripped.json.gz"
WF = "loan-application"
PRICED = {"events": 10, "input_per_mtok": 1.25, "output_per_mtok": 10}


def _gaps(costed: int = 0, uncosted: int = 0, tokens: int = 100, tool_cost: float = 0.01, estimated: dict | None = None) -> list[dict]:
    """The gaps of a workflow with one paid tool call and LLM calls, `costed` with a cost and `uncosted` without."""
    common = {"trace_id": "t", "run_id": "r", "workflow": WF, "latency_ms": 5.0}
    llm = [TraceEvent(**common, event_type="decision", node="llm_call", model="m", cost=0.02 if i < costed else 0,
                      tokens=TokenUsage(input=tokens, output=tokens)) for i in range(costed + uncosted)]
    tool = TraceEvent(**common, event_type="tool_call", node="fetch", tool=Tool(name="fetch"), cost=tool_cost,
                      input_state={"k": "v"}, result="h:1")
    return check_data_quality([*llm, tool], estimated)["gaps"]


def _data(*gaps: list[dict], saved: bool = True, spend: bool = True) -> dict:
    """The loan workflow's real result, once per list of gaps, with that workflow's gaps."""
    with gzip.open(FLOW, "rt", encoding="utf-8") as f:
        raw = json.load(f)
    report, row, totals = raw["reports"][WF], raw["overview"]["workflows"][0], raw["overview"]["totals"]
    raw["reports"], raw["overview"]["workflows"] = {}, []
    for i, g in enumerate(gaps):
        rep, name = copy.deepcopy(report), f"{WF}-{i}" if i else WF
        rep["data_quality"] = {"gaps": g}
        if not saved or not spend:
            rep["summary"]["replaceable"].update(cost=0, findings=0)
            rep["summary"]["findings"] = []
        if not spend:
            rep["summary"]["totals"]["cost"] = 0
        raw["reports"][name] = rep
        raw["overview"]["workflows"].append({**row, "name": name, **({} if saved and spend else {"replaceable": 0}),
                                             **({} if spend else {"spend": 0})})
    for k in ("spend", "replaceable"):
        totals[k] = sum(w[k] for w in raw["overview"]["workflows"])
    return view(raw)


def _slots(data: dict, **kw) -> dict:
    return _render(data, **kw)["slots"]


def _facts(slots: dict) -> dict:
    return dict(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", slots["svFacts"]["text"]))


def _no_share(slots: dict) -> None:
    """Nothing in the headline block reads as a share of the spend, or calls the spend measured."""
    assert "%" not in _text(slots["svBig"]) + _text(slots["svLead"]) + _text(slots["svFacts"])
    assert slots["svStack"]["hidden"] and slots["svLegend"]["hidden"]
    assert not any("per run" in k for k in _facts(slots))
    assert "Total spend (partial)" in _facts(slots)
    assert 'data-kind="partial"' in slots["moneyKey"]["text"] and 'data-kind="measured"' not in slots["moneyKey"]["text"]


def test_llm_calls_with_tokens_and_no_cost_give_no_percentage_and_ask_for_prices():
    slots = _slots(_data(_gaps(uncosted=1200)))
    assert _text(slots["svBig"]) == "The cost of your LLM calls is missing"
    assert _text(slots["svLead"]) == ("1,200 LLM calls have tokens but no cost, so the report can’t say what share you "
                                      "could save. Give token prices and analyze again.")
    _no_share(slots)


def test_no_cost_anywhere_still_says_no_cost_is_recorded():
    slots = _slots(_data(_gaps(uncosted=5, tool_cost=0), spend=False))
    assert _text(slots["svBig"]) == "No cost is recorded in this dataset"
    assert "Give token prices to estimate it." in _text(slots["svLead"])


def test_prices_for_some_models_mark_the_spend_partial_and_count_the_calls_left_out():
    data = _data(_gaps(costed=10, estimated={**PRICED, "unpriced": 7}))
    slots = _slots(data)
    saved = _facts(slots)["Could be saved"]
    assert _text(slots["svBig"]) == f"You could save {saved}" and saved.startswith("$")
    assert _text(slots["svLead"]) == ("7 LLM calls have tokens but no price, so the spend leaves them out and the "
                                      "report can’t say what share you could save.")
    _no_share(slots)


def test_control_prices_for_every_model_keep_the_percentage_marked_estimated():
    slots = _slots(_data(_gaps(costed=10, estimated=PRICED)))
    assert re.fullmatch(r"You could save \d+% of your agent costs", _text(slots["svBig"]))
    assert "Total spend (estimated)" in _facts(slots) and not slots["svStack"]["hidden"]
    assert not slots["svEstimate"]["hidden"] and "no price" not in _text(slots["svEstimate"])


def test_control_a_cost_on_every_call_keeps_the_percentage_with_no_mark():
    gaps = _gaps(costed=10)
    assert not [g for g in gaps if g["key"] == "cost"]
    slots = _slots(_data(gaps))
    assert re.fullmatch(r"You could save \d+% of your agent costs", _text(slots["svBig"]))
    assert "Total spend" in _facts(slots) and "Cost per run" in _facts(slots) and not slots["svStack"]["hidden"]
    assert 'data-kind="measured"' in slots["moneyKey"]["text"] and "svEstimate" not in slots  # never written, so it stays hidden


def test_a_workflow_only_on_an_unpriced_model_is_counted_with_the_rest():
    # 7 calls without a price in one workflow, and all 30 of the other's: it has no estimate, its cost is missing
    data = _data(_gaps(costed=10, estimated={**PRICED, "unpriced": 7}), _gaps(uncosted=30))
    slots = _slots(data)
    assert _text(slots["svBig"]).startswith("You could save $")
    assert _text(slots["svLead"]).startswith("37 LLM calls have tokens but no price, so the spend leaves them out")
    assert "37 calls have no price" in _text(slots["svEstimate"])
    _no_share(slots)
    # the first workflow alone is priced in full: the other still makes the whole dataset's spend partial
    other = _slots(_data(_gaps(costed=10, estimated=PRICED), _gaps(uncosted=30)))
    assert _text(other["svLead"]).startswith("30 LLM calls have tokens but no price")
    _no_share(other)


def test_a_cost_on_half_the_llm_calls_gives_no_percentage():
    slots = _slots(_data(_gaps(costed=20, uncosted=20)))
    assert _text(slots["svBig"]).startswith("You could save $")
    assert _text(slots["svLead"]) == ("20 LLM calls have tokens but no cost, so the spend leaves them out and the "
                                      "report can’t say what share you could save. Give token prices and analyze again.")
    _no_share(slots)


@pytest.mark.parametrize("gaps, head", [
    (_gaps(uncosted=30), "The cost of your LLM calls is missing"),
    (_gaps(costed=20, uncosted=20), "The cost of some of your LLM calls is missing"),
])
def test_nothing_found_isnt_nothing_to_cut_while_llm_cost_is_missing(gaps, head):
    data = _data(gaps, saved=False)
    slots = _slots(data)
    assert _text(slots["svBig"]) == head
    assert "Could be saved" not in _facts(slots)  # $0.00 would say the same as "nothing to cut"
    _no_share(slots)
    one = _slots(data["reports"][WF])
    assert "LLM calls is missing" in _text(one["head"]) and "found no calls" not in _text(one["head"]) + _text(one["says"])
    # with every cost known, that is still the answer
    assert _text(_slots(_data(_gaps(costed=10), saved=False))["svBig"]) == "Nothing to cut here"


def test_llm_calls_with_no_tokens_either_are_not_asked_for_prices():
    for gaps in (_gaps(uncosted=30, tokens=0), [{k: v for k, v in g.items() if k != "unpriced"} for g in _gaps(uncosted=30, tokens=0)]):
        slots = _slots(_data(gaps))
        assert _text(slots["svBig"]) == "The cost of your LLM calls is missing"
        assert _text(slots["svLead"]) == "Your LLM calls have no cost and no tokens, so the report can’t say what share you could save."
        _no_share(slots)


def test_the_workflow_page_and_the_agent_flow_give_no_percentage_either():
    data = _data(_gaps(uncosted=1200))
    one = _slots(data["reports"][WF])
    head = _text(one["head"]) + _text(one["sub"])
    assert "%" not in head and "1,200 LLM calls have tokens but no cost" in head and "$" in _text(one["head"])
    assert 'data-kind="measured"' not in one["sub"]["text"] + one["totals"]["text"]
    assert "%" not in _text(one["says"]) and "One run costs" not in _text(one["says"])
    flow = _render_flow(data)["flowSum"]["text"]
    assert "%" not in flow and "spent (partial)" in flow and "could be saved" in flow
    remarks = _render_flow(data)["flowRemarks"]["text"]
    assert "went to calls" in remarks and not re.search(r"\(\d+%\) went to calls", remarks)
    # nothing found: the flow says why, and no "$0.00 could be saved"
    for gaps, whose in ((_gaps(uncosted=30), "its"), (_gaps(costed=20, uncosted=20), "some")):
        none = _render_flow(_data(gaps, saved=False))["flowSum"]["text"]
        assert f"the cost of {whose} LLM calls is missing" in none and "could be saved" not in none
    # controls: with every cost known, they all keep it
    whole = _data(_gaps(costed=10))
    one = _slots(whole["reports"][WF])
    assert "%" in _text(one["head"]) + _text(one["sub"]) and "%" in _text(one["says"])
    whole = _render_flow(whole)
    assert "%" in whole["flowSum"]["text"] and re.search(r"\(\d+%\) went to calls", whole["flowRemarks"]["text"])


def test_the_live_demo_gives_money_and_no_share():
    page = _render_flow(_data(_gaps(uncosted=1200)), [{"tab": "live"}, {"wait": 200}])
    assert page["liveShare"]["hidden"] and page["liveMeter"]["hidden"]
    assert "%" not in page["liveMeterNote"]["text"] and "tokens but no cost" in page["liveMeterNote"]["text"]
    assert "tint" not in page["liveHint"]["text"]
    # a tile's saveable figure is written just before its chart
    assert re.search(r"\$\d+\.\d\d<path", page["liveHeat"]["text"]) and not re.search(r"\d%<path", page["liveHeat"]["text"])
    whole = _render_flow(_data(_gaps(costed=10)), [{"tab": "live"}, {"wait": 200}])
    assert not whole["liveShare"]["hidden"] and "%" in whole["liveMeterNote"]["text"]
    assert re.search(r"\d%<path", whole["liveHeat"]["text"])


def _held_data(gaps: list[dict]) -> dict:
    """A real result with savings held for review, its text giving their share of the spend."""
    with gzip.open(HELD, "rt", encoding="utf-8") as f:
        raw = json.load(f)
    for report in raw["reports"].values():
        report["data_quality"]["gaps"] = gaps
    return view(raw)


def test_the_held_for_review_line_gives_money_and_no_share():
    def lines(data):
        overview = _slots(data)
        one = next(r for r in data["reports"].values() if r["summary"].get("held_unrecorded"))
        shown = [overview[k]["text"] for k in ("svHeld", "svHeldTop") if k in overview and overview[k]["text"]]
        return [_text({"text": t}) for t in (*shown, _slots(one)["held"]["text"])]
    for text in lines(_held_data(_gaps(uncosted=1200))):
        assert "Up to $0.45 more is held for review because" in text and "%" not in text
    whole = lines(_held_data(_gaps(costed=10)))
    assert len(whole) == 2 and all("(30.2% of spend)" in text for text in whole)


def test_calls_with_no_tokens_are_never_counted_as_the_whole_gap():
    # one workflow priced in full, the other's LLM calls without tokens: prices aren't what is missing there
    slots = _slots(_data(_gaps(costed=10, estimated=PRICED), _gaps(uncosted=30, tokens=0)))
    assert _text(slots["svLead"]).startswith("Some LLM calls have no cost, so the spend leaves them out")
    assert "Give token prices" not in _text(slots["svLead"])


def test_a_workflow_with_no_llm_calls_beside_one_without_cost_leaves_the_message():
    data = _data(_gaps(uncosted=30), [])
    data["reports"][f"{WF}-1"]["summary"]["totals"]["llm_calls"] = 0
    assert _text(_slots(data)["svBig"]) == "The cost of your LLM calls is missing"
    data["reports"][f"{WF}-1"]["summary"]["totals"]["llm_calls"] = 5  # it has some, with their cost
    assert _text(_slots(data)["svBig"]).startswith("You could save $")


def test_the_monthly_calculator_marks_its_figure_partial():
    data = _data(_gaps(uncosted=1200))
    assert _text(_slots(data)["svOut"]).endswith("per run (partial)")
    month = _slots(data, runs=1000)
    assert _text(month["svOut"]).endswith("/ month (partial)") and "1,200 LLM calls" in _text(month["svNote"])
    assert "partial" not in _text(_slots(_data(_gaps(costed=10)), runs=1000)["svOut"])


def test_a_result_from_before_the_count_shows_the_message_without_a_number():
    old = [{k: v for k, v in g.items() if k != "unpriced"} for g in _gaps(uncosted=30)]
    assert _text(_slots(_data(old))["svLead"]).startswith("Your LLM calls have tokens but no cost")
    # one workflow with a count and one without: the sum would be too low, so none is given
    mixed = _slots(_data(_gaps(costed=10, estimated={**PRICED, "unpriced": 7}), old))
    assert _text(mixed["svLead"]).startswith("Some LLM calls have no price")
    assert "7 calls" not in _text(mixed["svEstimate"])


def test_the_cost_gap_counts_the_calls_prices_would_cover_and_says_what_is_left_out():
    def cost(**kw):
        return next(g for g in _gaps(**kw) if g["key"] == "cost")
    assert (cost(uncosted=30)["status"], cost(uncosted=30)["unpriced"]) == ("missing", 30)
    assert (cost(costed=5, uncosted=20)["status"], cost(costed=5, uncosted=20)["unpriced"]) == ("partial", 20)
    assert cost(uncosted=30, tokens=0)["unpriced"] == 0
    assert "left out of the spend" in cost(uncosted=30)["effect"]
    # only with no cost at all do savings show $0
    assert cost(uncosted=30, tool_cost=0)["effect"].startswith("Savings show $0")
