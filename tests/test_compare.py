"""Compare: two kept reports of one workflow, before and after a change."""
import json

import pytest
from test_app import local, openly7, request  # noqa: F401  (the app and its stand-in server)

from profiler_client import compare, kept
from profiler_client.report import write_name_list

A, B, C = "a" * 64, "b" * 64, "c" * 64


def h(digit):
    return "h:" + digit * 64


def report(digest=A, runs=1000, reached=940, failed=50, cost=0.47, sd=0.2, workflow="claims", on=True, steps=None, tool_results=5000, prices=None, **more):
    """A report as it comes from Openly7. ``steps``: (agent, step, runs, calls, cost)."""
    steps = steps or [("intake", "check_policy", runs, runs * 2, runs * cost / 2), ("intake", "decide_payout", reached, reached, runs * cost / 2)]
    counts = {"runs": runs, "calls": sum(s[3] for s in steps), "cost": runs * cost, "cost_sd": sd, "unpriced": 0, "failed_runs": failed, "tool_results": tool_results,
              "steps": [dict(zip(("agent", "step", "runs", "calls", "cost"), s)) for s in steps]}
    finding = {"type": "CACHE_RESULT", "nodes": ["check_policy"], "agent": "intake", "saving": runs * 0.1, "observations": 9, "counted": True, "risk": "low"}
    one = {"summary": {"totals": {"runs": runs, "cost": runs * cost, "llm_calls": runs, "tool_calls": runs * 2}, "findings": [finding], "replaceable": {"cost": runs * 0.1}},
           "mine": {"by_agent": {"intake": {"actions": [{"node": s[1], "occurrences": s[3], "total_cost": s[4]} for s in steps]}}},
           "data_quality": {"gaps": [{"key": "cost", "status": prices}] if prices else []}, **more}
    if on:
        one["run_counts"] = counts
    return json.dumps({"payload_sha256": digest, "overview": {"workflows": [{"name": workflow}]}, "reports": {workflow: one},
                       **({"compare_reports": True} if on else {})}).encode()


def keep(raw, digest, created):
    assert kept.keep(raw, f"week {created}", [digest], 1_700_000_000 + created)
    return kept.report_id(raw)


def pair(before=None, after=None):
    """The ids of two kept reports, each made with these changes."""
    return keep(report(**(before or {})), (before or {}).get("digest", A), 1), keep(report(**{"digest": B, **(after or {})}), (after or {}).get("digest", B), 2)


def goal(result, step="decide_payout"):
    return next(g for g in result["goals"] if g["step"] == step)


# --- the answer -----------------------------------------------------------------------------------

def test_cheaper_and_as_many_runs_do_the_job():
    r = compare.compare(*pair({"runs": 3000, "reached": 2820, "failed": 150}, {"runs": 3000, "reached": 2823, "failed": 148, "cost": 0.35}))
    g = goal(r)
    assert (r["cost"]["says"], r["failed"]["says"], g["job"]["says"]) == ("lower", "same", "same")
    assert g["answer"]["tone"] == "good" and g["answer"]["title"] == "Each run costs 26% less, and as many runs do the job"
    assert r["cost"]["before"] - r["cost"]["after"] == pytest.approx(0.12)  # the known change
    assert r["cost"]["low"] < -0.12 < r["cost"]["high"] < 0


def test_cheaper_because_runs_stop_early_is_not_a_saving():
    r = compare.compare(*pair(after={"reached": 850, "cost": 0.28}))
    answer = goal(r)["answer"]
    assert answer["tone"] == "bad" and answer["title"] == "Each run costs 40% less, but fewer runs do the job"
    assert "85.0% of runs reached decide_payout, against 94.0% before" in answer["text"]


def test_more_failed_calls_are_said_also_before_a_step_is_picked():
    r = compare.compare(*pair(after={"failed": 150, "cost": 0.28}))
    assert r["failed"]["says"] == "worse" and r["answer"]["tone"] == goal(r)["answer"]["tone"] == "bad"
    assert r["answer"]["title"] == "Each run costs 40% less, but more runs have a failed call"


def test_until_a_step_is_picked_only_the_cost_is_answered():
    r = compare.compare(*pair(after={"cost": 0.28}))
    assert r["answer"]["tone"] == "wait" and r["answer"]["title"] == "Each run costs 40% less"


def test_a_cost_that_went_up_is_never_good_news():
    r = compare.compare(*pair({"runs": 3000, "reached": 2820, "failed": 150}, {"runs": 3000, "reached": 2820, "failed": 150, "cost": 0.6}))
    assert r["cost"]["says"] == "higher" and goal(r)["answer"]["tone"] == "wait"


def test_few_runs_give_no_answer():
    r = compare.compare(*pair(after={"runs": 96, "reached": 89, "failed": 6, "cost": 0.3}))
    assert goal(r)["job"]["says"] == "unknown" and "Too early" in goal(r)["answer"]["title"]
    r = compare.compare(*pair({"runs": 3, "reached": 3, "failed": 1}, {"runs": 3, "reached": 3, "failed": 1, "cost": 0.1}))
    assert goal(r)["job"]["says"] == r["cost"]["says"] == "unknown" and goal(r)["answer"]["title"] == "Too few runs to tell"


@pytest.mark.parametrize(("x1", "n1", "x2", "n2", "says"), [
    (3, 3, 3, 3, "unknown"), (24, 24, 24, 24, "unknown"), (100, 100, 100, 100, "unknown"), (200, 200, 200, 200, "same"),
    (1000, 1000, 700, 1000, "worse"), (700, 1000, 1000, 1000, "better"), (0, 1000, 0, 1000, "same"),
    (0, 24, 24, 24, "unknown"), (0, 25, 25, 25, "better"), (900, 10000, 1000, 10000, "same"), (5000, 10000, 5100, 10000, "unknown"), (5000, 100000, 5200, 100000, "same")])
def test_a_share_is_the_same_only_when_its_whole_range_is_within_the_margin(x1, n1, x2, n2, says):
    found = compare.share(x1, n1, x2, n2, more_is_good=True)
    assert found["says"] == says and found["low"] < found["high"]


def test_the_range_is_newcombes():
    found = compare.share(56, 70, 48, 80, more_is_good=True)  # Newcombe 1998, example a: 0.0524 to 0.3339
    assert (-found["high"], -found["low"]) == (pytest.approx(0.0524, abs=1e-4), pytest.approx(0.3339, abs=1e-4))


# --- what a report doesn't say --------------------------------------------------------------------

@pytest.mark.parametrize(("before", "after", "why"), [
    ({"failed": 0}, {"failed": 0}, "No failed calls in either report"), ({}, {"failed": 0}, "No failed calls in the After report"),
    ({"failed": 0}, {}, "none in the Before report"), ({"failed": 0}, {"failed": 3}, "No failed calls in the Before report"), ({"tool_results": 0, "failed": 0}, {}, "Not recorded")])
def test_no_failures_is_never_zero_percent(before, after, why):
    r = compare.compare(*pair(before, after))
    assert r["failed"]["says"] == ("new" if before and not after and "tool_results" not in before else "missing") and "before" not in r["failed"]
    assert why in r["failed"]["why"]


def test_an_older_report_gives_cost_and_calls_only():
    r = compare.compare(*pair({"on": False}, {"cost": 0.3}))
    assert not r["counted"] and r["goals"] == [] and "older report" in r["failed"]["why"] and "older report" in r["cost"]["why"]
    assert r["cost"]["says"] == "missing" and r["answer"]["title"] == "The cost of a run can't be compared" and "Pick" not in r["answer"]["text"]
    assert (r["cost"]["before"], r["cost"]["after"]) == (pytest.approx(0.47), pytest.approx(0.3))
    assert [s["step"] for s in r["steps"]] == ["check_policy", "decide_payout"] and r["calls"] == [3, 3]


def test_a_difference_in_prices_is_not_called_a_saving():
    r = compare.compare(*pair(after={"cost": 0.28, "prices": "estimated"}))
    assert r["cost"]["says"] == "missing" and "only in the prices" in r["cost"]["why"]
    for after in ({"cost": 0.28, "prices": "partial"}, {"cost": 0.28}):
        r = compare.compare(*pair({"prices": "partial"}, {**after, "digest": C, "sd": 0.1}))
        assert r["cost"]["says"] == "missing" and "only be a missing one" in r["cost"]["why"] and goal(r)["answer"]["tone"] == "wait"
    r = compare.compare(*pair({"prices": "estimated"}, {"cost": 0.28, "prices": "estimated", "digest": C}))
    assert r["cost"]["says"] == "lower" and "same prices" in r["cost"]["why"]


def test_failures_that_appear_are_never_under_a_good_headline():
    r = compare.compare(*pair({"runs": 3000, "reached": 2820, "failed": 0}, {"runs": 3000, "reached": 2820, "failed": 900, "cost": 0.3}))
    answer = goal(r)["answer"]
    assert answer["tone"] == "wait" and "there are failed calls now" in answer["title"] and "30.0%" in answer["text"]


def test_runs_that_cost_a_small_part_of_a_cent_keep_their_range():
    for scale in (1, 1000):
        r = compare.compare(*pair({"runs": 30, "reached": 30, "failed": 3, "cost": 0.0002 * scale, "sd": 0.00004 * scale},
                                  {"runs": 30, "reached": 30, "failed": 3, "cost": 0.00019 * scale, "sd": 0.00004 * scale}))
        assert r["cost"]["says"] == "unknown" and r["cost"]["low"] < 0 < r["cost"]["high"]


# --- which reports, and which steps -----------------------------------------------------------------

def test_what_can_not_be_compared_says_why():
    a, b = pair()
    with pytest.raises(ValueError, match="two different reports"):
        compare.compare(a, a)
    with pytest.raises(ValueError, match="same dataset"):
        compare.compare(a, keep(report(cost=0.1), A, 3))
    with pytest.raises(ValueError, match="no workflow in common$"):
        compare.compare(a, keep(report(C, workflow="loans"), C, 4))
    with pytest.raises(ValueError, match="only one of these"):
        compare.compare(a, b, "loans")
    with pytest.raises(ValueError, match="isn't turned on"):
        compare.compare(keep(report(on=False), A, 5), keep(report(C, on=False), C, 6))


def sealed(digest, workflow, step, other):
    return report(digest, workflow=workflow, steps=[("intake", step, 1000, 1000, 200), ("intake", other, 900, 900, 270)])


def test_two_keys_are_matched_by_the_names_on_this_computer():
    a, b = keep(sealed(A, h("1"), h("2"), h("3")), A, 1), keep(sealed(B, h("4"), h("5"), h("6")), B, 2)
    with pytest.raises(ValueError, match="still codes"):
        compare.compare(a, b)
    write_name_list(A, {h("1"): "claims", h("2"): "fetch", h("3"): "approve"})
    write_name_list(B, {h("4"): "claims", h("5"): "approve", h("6"): "fetch"})
    r = compare.compare(a, b)
    assert r["workflow"] == "claims" and not r["hidden"] and all(s["only"] is None for s in r["steps"])
    assert (goal(r, "approve")["job"]["before"], goal(r, "approve")["job"]["after"]) == (0.9, 1.0)


def test_a_step_that_can_not_be_matched_is_not_paired():
    a, b = keep(sealed(A, "claims", h("2"), h("3")), A, 1), keep(sealed(B, "claims", h("5"), h("3")), B, 2)
    r = compare.compare(a, b)
    assert r["hidden"] and {s["step"]: s["only"] for s in r["steps"]} == {h("2"): "before", h("5"): "after", h("3"): None}
    gone = goal(r, h("2"))
    assert gone["job"]["says"] == "missing" and gone["answer"]["tone"] == "wait" and "Only the Before report" in gone["answer"]["text"]


def test_a_model_call_named_after_one_of_several_tools_is_not_paired_by_that_name():
    """The same call after two tools at once, named after one under one key and after the other under another."""
    def week(digest, first):
        return report(digest, steps=[("intake", f"llm_call ← {first}", 1000, 1000, 300.0), ("intake", "llm_call ← user", 1000, 1000, 100.0), ("intake", "fetch", 1000, 1000, 0.0)])

    r = compare.compare(keep(week(A, "check_policy"), A, 1), keep(week(B, "assess_damage"), B, 2))
    assert [(s["step"], s["only"], s["calls"]) for s in r["steps"]] == [("Model calls", None, [2, 2]), ("fetch", None, [1, 1])]
    assert [g["step"] for g in r["goals"]] == ["fetch"]


def test_a_step_no_run_reaches_any_more_is_bad_news():
    a, _ = pair()
    b = keep(report(C, cost=0.2, steps=[("intake", "check_policy", 1000, 1000, 200)]), C, 3)
    answer = goal(compare.compare(a, b))["answer"]
    assert answer["tone"] == "bad" and answer["title"].endswith("but no run reached decide_payout") and "another name" in answer["text"]


# --- the fixes the user made --------------------------------------------------------------------------

def test_the_fixes_made_are_kept_with_the_report_and_give_the_expected_saving():
    a, b = pair(after={"cost": 0.38})
    assert "expected" not in compare.compare(a, b)["fixes"]
    compare.mark(a, "1-1", True)
    kept.rename(a, "the week before")
    fixes = compare.compare(a, b)["fixes"]
    assert fixes["list"][0]["made"] and fixes["list"][0]["where"] == "intake · check_policy"
    assert fixes["expected"] == [pytest.approx(0.1)] * 2 and fixes["measured"] == pytest.approx(0.09)
    compare.mark(a, "1-1", False)
    assert kept.done(a) == [] and kept.name_of(a) == "the week before"
    for finding in ("1-2", "../x", 7):
        with pytest.raises((ValueError, TypeError)):
            compare.mark(a, finding, True)


def test_a_disk_that_can_not_be_written_still_lists_the_reports_and_keeps_their_names(monkeypatch):
    a, _ = pair()
    about = kept._about_path(a)
    about.write_text(json.dumps({k: v for k, v in json.loads(about.read_text()).items() if k != "compare"}))
    monkeypatch.setattr(kept, "write_owner_only", lambda *args: (_ for _ in ()).throw(OSError("no space left")))
    assert [(r["name"], r["compare"]) for r in kept.listed()] == [("week 2", True), ("week 1", True)]
    assert json.loads(about.read_text())["name"] == "week 1"


# --- the app ------------------------------------------------------------------------------------------

def test_the_app_offers_compare_only_for_reports_it_is_turned_on_for(local):  # noqa: F811
    old = keep(report(on=False, compare_note='"compare_reports": true'), A, 1)
    assert [r["compare"] for r in json.loads(request(local, "GET", "/api/reports")[2])["reports"]] == [False]
    new = keep(report(B, cost=0.3), B, 2)
    about = kept._about_path(new)  # as an older client kept it
    about.write_text(json.dumps({k: v for k, v in json.loads(about.read_text()).items() if k != "compare"}))
    assert [(r["id"], r["compare"]) for r in json.loads(request(local, "GET", "/api/reports")[2])["reports"]] == [(new, True), (old, False)]
    assert json.loads(about.read_text())["compare"] is True
    code, _, page = request(local, "GET", "/compare")
    assert code == 200 and b"Compare two reports" in page
    code, _, body = request(local, "POST", "/api/compare", {"before": old, "after": new, "workflow": None})
    assert code == 200 and json.loads(body)["workflow"] == "claims"
    code, _, body = request(local, "POST", "/api/compare/made", {"before": old, "after": new, "finding": "1-1", "made": True})
    assert code == 200 and json.loads(body)["fixes"]["list"][0]["made"] is True
    code, _, body = request(local, "POST", "/api/compare", {"before": "../x", "after": new})
    assert code == 400 and "no such report" in json.loads(body)["error"]


def test_the_page_shows_the_answer_for_the_step_that_is_picked(local):  # noqa: F811
    sync_api = pytest.importorskip("playwright.sync_api")
    a, b = pair({"workflow": "<b>claims"}, {"workflow": "<b>claims", "reached": 850, "cost": 0.28})
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"no browser: {exc}")
        page, errors = browser.new_page(viewport={"width": 390, "height": 900}), []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(local.url)
        page.goto(local.url.split("?")[0] + "reports")
        page.click("text=Compare two reports")
        page.wait_for_selector("#answer p")
        assert (page.input_value("#before"), page.input_value("#after")) == (a, b)
        assert page.inner_text("#answer p:first-child") == "Each run costs 40% less"
        page.select_option("#goal", label="decide_payout (intake)")
        assert page.inner_text("#answer p:first-child") == "Each run costs 40% less, but fewer runs do the job"
        page.check("#fixList input")
        page.wait_for_selector("#expected .line")
        assert "$0.100" in page.inner_text("#expected") and page.inner_text("#goal option:checked") == "decide_payout (intake)"
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        page.select_option("#before", b)
        page.wait_for_selector("#error:text('two different reports')")
        assert page.is_hidden("#result") and errors == []
        browser.close()
