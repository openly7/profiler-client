"""Where the money went: a priced step names the model(s) and the tokens behind its cost, and every page
says near the top what a run, a call and a cost are."""
import re

from test_report_js import _render, _report
from test_savings import _fixture
from test_savings import _render as _render_overview

from profiler_client.report import view

# what a run, a call and a cost are, as a short list: "claim" was one sample's word, not every workflow's
LEGEND = ("<b>How to read the numbers</b><ul><li><b>Run</b>: one end-to-end pass of a workflow, from its first call to its last.</li>"
          "<li><b>Call</b>: one request inside a run, to a model (LLM call) or to a tool (tool call). Models are billed by tokens.</li>"
          "<li><b>Cost</b>: as recorded in the trace, or tokens × your price where the trace records none.</li></ul>")
HIDDEN = "h:" + "1a2b3c4" + "d" * 57


def _row(steps: str, node: str) -> str:
    return re.search(rf'<tr class="[^"]*" data-node="{node}">.*?</tr>', steps, re.DOTALL).group(0)


def _usage(row: str) -> list[str]:
    return re.findall(r'<span class="note usage">([^<]*)</span>', row)


def _with(**action) -> dict:
    report = _report()
    report["mine"]["by_agent"]["sup"]["actions"][0].update(action)
    return report


def _first() -> str:
    return _report()["mine"]["by_agent"]["sup"]["actions"][0]["node"]


def test_a_step_with_one_model_names_it_and_its_tokens():
    report = _with(models=[{"model": "claude-sonnet-4-5", "calls": 4, "input": 1_234_567, "output": 80_100}],
                   tokens={"input": 1_234_567, "output": 80_100})
    assert _usage(_row(_render(report)["steps"], _first())) == ["claude-sonnet-4-5: 1.2M in, 80K out tokens"]


def test_a_step_with_several_models_lists_each_with_its_calls_largest_first_as_sent():
    models = [{"model": "gpt-4o", "calls": 3, "input": 9_000, "output": 950},
              {"model": "claude-haiku-4-5", "calls": 1, "input": 2_500, "output": 40}]
    usage = _usage(_row(_render(_with(models=models))["steps"], _first()))
    assert usage == ["gpt-4o: 9K in, 950 out tokens, 3 calls", "claude-haiku-4-5: 2.5K in, 40 out tokens, 1 call"]


def test_more_than_three_models_say_how_many_more():
    models = [{"model": f"gpt-{i}", "calls": 1, "input": 10, "output": 1} for i in range(5)]
    usage = _usage(_row(_render(_with(models=models))["steps"], _first()))
    assert len(usage) == 4 and usage[-1] == "2 more models"


def test_a_pseudonymous_model_is_said_to_be_unnamed_with_its_short_form_and_full_tokens():
    report = _with(models=[{"model": HIDDEN, "calls": 4, "input": 52_000_000, "output": 3_100_000}])
    steps = _render(report)["steps"]
    assert _usage(_row(steps, _first())) == ["model not named (h:1a2b3c4): 52M in, 3.1M out tokens"]
    assert HIDDEN not in steps


def test_a_step_without_models_or_tokens_is_drawn_as_before():
    before = _row(_render(_report())["steps"], _first())
    assert _usage(before) == []
    tool = _with(models=[], tokens={"input": 0, "output": 0})
    assert _row(_render(tool)["steps"], _first()) == before


def test_tokens_without_models_are_still_shown():
    report = _with(tokens={"input": 4_200, "output": 300})
    assert _usage(_row(_render(report)["steps"], _first())) == ["4.2K in, 300 out tokens"]


def test_a_count_that_rounds_up_to_a_thousand_takes_the_next_unit():
    report = _with(tokens={"input": 999_999, "output": 999_999_999})
    assert _usage(_row(_render(report)["steps"], _first())) == ["1M in, 1B out tokens"]
    report = _with(tokens={"input": 999, "output": 9_999})
    assert _usage(_row(_render(report)["steps"], _first())) == ["999 in, 10K out tokens"]


def test_a_step_with_no_cost_shows_no_usage():
    report = _report()
    report["mine"]["by_agent"]["kyc"] = {"actions": [{"node": "kyc_lookup", "total_cost": 0, "occurrences": 4,
                                                      "models": [{"model": "gpt-4o", "calls": 4, "input": 10, "output": 1}]}]}
    assert "gpt-4o" not in _render(report)["steps"]


def test_a_model_name_is_escaped():
    report = _with(models=[{"model": "<b>x</b>", "calls": 1, "input": 1, "output": 1}])
    steps = _render(report)["steps"]
    assert "<b>x</b>" not in steps and "&lt;b&gt;x&lt;/b&gt;" in steps


def test_the_legend_is_on_a_workflow_page_once():
    page = _render(_report())
    assert page["legend"] == LEGEND
    assert sum(text.count(LEGEND) for text in page.values() if isinstance(text, str)) == 1


def test_the_legend_is_on_a_dataset_overview_once():
    report, _names = _fixture()
    slots = _render_overview(view(report))["slots"]
    items = LEGEND[LEGEND.index("<ul>"):]  # its heading is the line that opens it
    assert slots["legend"]["text"] == items and not slots["legend"]["hidden"]
    assert sum(s["text"].count(items) for s in slots.values()) == 1


def test_the_local_page_keeps_a_steps_tokens_and_models_and_nothing_else_of_them():
    action = {"node": "llm", "occurrences": 2, "total_cost": 1.0,
              "tokens": {"input": 10, "output": 2, "cache": 5},
              "models": [{"model": "gpt-4o", "calls": 2, "input": 10, "output": 2, "price": 3}], "fingerprints": ["x"]}
    viewed = view({"mine": {"by_agent": {"a": {"actions": [action]}}}})["mine"]["by_agent"]["a"]["actions"][0]
    assert viewed["tokens"] == {"input": 10, "output": 2}
    assert viewed["models"] == [{"model": "gpt-4o", "calls": 2, "input": 10, "output": 2}]
    assert "fingerprints" not in viewed


def test_an_older_result_without_usage_is_viewed_as_before():
    action = {"node": "llm", "occurrences": 2, "total_cost": 1.0}
    viewed = view({"mine": {"by_agent": {"a": {"actions": [action]}}}})["mine"]["by_agent"]["a"]["actions"][0]
    assert "tokens" not in viewed and "models" not in viewed


CHOSE = "Choosing it cost {} (counted on the step that chose it)"


def _chosen(row: str) -> list[str]:
    return re.findall(r'<span class="note chosen">([^<]*)</span>', row)


def _cost_cell(row: str) -> str:
    return re.search(r'data-label="Cost">(.*?)</td>', row, re.DOTALL).group(1)


def test_a_step_with_a_choosing_cost_says_it_on_its_own_line_and_its_cost_and_share_stay_the_same():
    before = _cost_cell(_row(_render(_report())["steps"], _first()))
    row = _row(_render(_with(decision_cost=1.25))["steps"], _first())
    assert _chosen(row) == [CHOSE.format("$1.25")]
    assert _cost_cell(row) == before + f'<span class="note chosen">{CHOSE.format("$1.25")}</span>'
    assert "$5.85" in before and "58%" in before  # the row's own cost and share of spend, without the choosing cost


def test_a_step_without_a_choosing_cost_or_with_zero_is_drawn_as_before():
    before = _row(_render(_report())["steps"], _first())
    assert _chosen(before) == []
    assert _row(_render(_with(decision_cost=0))["steps"], _first()) == before


def test_a_step_priced_only_by_its_choosing_cost_stays_in_the_default_table():
    report = _report()
    actions = report["mine"]["by_agent"]["sup"]["actions"]
    actions += [{"node": "kyc_lookup", "total_cost": 0, "occurrences": 4, "decision_cost": 0.5},
                {"node": "validate", "total_cost": 0, "occurrences": 1}]
    steps = _render(report)["steps"]
    row = _row(steps, "kyc_lookup")
    assert _cost_cell(row).startswith('—<span class="note">none recorded</span>')
    assert _chosen(row) == [CHOSE.format("$0.500")]
    assert 'data-node="validate"' not in steps and "1 more step recorded no cost and no repeats." in steps


def test_the_biggest_cost_sentence_reads_the_steps_own_cost():
    report = _report()
    report["mine"]["by_agent"]["sup"]["actions"][1]["decision_cost"] = 9.0
    assert 'The biggest cost is <span class="step">route_kyc</span>: <b>$5.85</b>, 58% of the spend.' in _render(report)["says"]


def test_the_local_page_keeps_a_steps_choosing_cost_when_the_result_has_one():
    viewed = view({"mine": {"by_agent": {"a": {"actions": [
        {"node": "lookup", "occurrences": 2, "total_cost": 0, "decision_cost": 0.4},
        {"node": "llm", "occurrences": 2, "total_cost": 1.0}]}}}})["mine"]["by_agent"]["a"]["actions"]
    assert viewed[0]["decision_cost"] == 0.4
    assert "decision_cost" not in viewed[1]
