"""The report opened on this machine shows the capacity view the web report shows: ``view()`` keeps what
``renderCapacity`` in report.js reads from ``profile`` and ``formula``, and nothing else of either."""
import json

from test_report_js import _capacity, _render, _report

from profiler_client.report import render_html, translate, view

TOKEN = "h:" + "7" * 64
BY_AGENT = {"mode": "multi_agent", "agents": [{"agent": "kyc", "demand": 3.0, "x": 3.0, "regions": ["working"]},
                                              {"agent": TOKEN, "demand": 5.0, "x": 5.0}]}


def _page(report: dict, restored: int = 0) -> dict:
    """What render_html writes into the page for report.js: the report it draws and the header's lines."""
    html = render_html(report, "t", restored=restored)
    start = html.index('id="report-data">') + len('id="report-data">')
    return json.loads(html[start:html.index("</script>", start)])


def _solved(by_agent=None) -> dict:
    report = _capacity(_report(), by_agent)
    # what a stored result also holds and the page never draws
    report["profile"].update(objective=1.25, regions=[{"A": [[1.0]]}], explanation="developer note")
    report["formula"].update(expression="max ...", inputs={"unit_cost": 0.01})
    report["formula"]["defaults"].update(max_demand=6.0, notes="developer note")
    return report


def test_a_report_opened_here_shows_the_capacity_view():
    body = _render(_page(_solved())["report"])["capBody"]
    assert "<b>4 calls</b> per run" in body and "p95 of 30 runs (median 3 calls, most 6 calls)" in body
    assert '<td>Cost of a call</td><td data-label="Source">From your traces</td>' in body
    assert "At most 2× the peak" in body and "4 calls holds whether a call is worth 1.5× or 2× what it costs you." in body


def test_the_local_capacity_view_is_the_web_reports_capacity_view():
    report = _solved(BY_AGENT)
    local, web = _render(_page(report)["report"]), _render(report)
    assert local["capBody"] == web["capBody"] and local["capTop"] == web["capTop"]


def test_each_workflow_of_a_dataset_overview_shows_its_own_capacity_view():
    solved, other, unsolved = _solved(BY_AGENT), _solved(), _report()
    other["profile"]["x"] = {"x": 9.0}
    overview = {"overview": {"workflows": [{"name": n} for n in ("a", "b", "c")], "totals": {}},
                "reports": {"a": solved, "b": other, "c": unsolved}}
    reports = _page(overview)["report"]["reports"]
    assert "<b>4 calls</b> per run" in _render(reports["a"])["capBody"] and "kyc" in _render(reports["a"])["capTop"]
    assert "<b>9 calls</b> per run" in _render(reports["b"])["capBody"]
    assert _render(reports["c"])["capBody"] == "" and "profile" not in reports["c"]


def test_a_report_without_a_capacity_result_still_hides_the_view():
    for report in (_report(), {**_report(), "profile": {"x": {}}}, {**_report(), "profile": None, "formula": {"used": {}}}):
        page = _page(report)["report"]
        assert "profile" not in page and "formula" not in page
        assert _render(page)["capBody"] == ""


def test_only_what_the_capacity_view_reads_is_written_to_the_page():
    page = view(_solved(BY_AGENT))
    assert page["profile"] == {
        "x": {"x": 4.0}, "y": {"y": 4.0},
        "sensitivity": [{"ratio": 1.0, "x": {"x": -0.0}}, {"ratio": 1.5, "x": {"x": 4.0}}, {"ratio": 2.0, "x": {"x": 4.0}}],
        "by_agent": {"agents": [{"agent": "kyc", "demand": 3.0, "x": 3.0}, {"agent": TOKEN, "demand": 5.0, "x": 5.0}]}}
    assert page["formula"] == {
        "used": {"demand_model": "p95", "unit_cost": 0.01, "unit_value": 0.02, "capacity_headroom": 2.0},
        "defaults": {"usage_stats": {"count": 30, "p50": 3.0, "max": 6.0}, "provenance": {
            "unit_cost": {"label": "DERIVED"}, "unit_value": {"label": "ASSUMED"},
            "capacity_headroom": {"label": "ASSUMED"}, "max_demand": {"label": "DERIVED"}}}}
    assert "developer note" not in json.dumps(page)


def test_agent_names_in_the_capacity_view_are_restored_like_every_other_name():
    found, missing = set(), set()
    restored = translate(_solved(BY_AGENT), {TOKEN: "supervisor"}, found, missing)
    page = _page(restored, restored=len(found))
    assert "supervisor" in _render(page["report"])["capTop"] and TOKEN not in json.dumps(page["report"])
    assert page["meta"] == ["Opened on your machine"]


def test_an_agent_name_left_as_a_pseudonym_counts_as_not_matched():
    assert _page(_solved(BY_AGENT), restored=3)["meta"] == ["Opened on your machine", "1 name not matched, shown as pseudonyms"]
    assert _page(_solved(BY_AGENT))["meta"] == ["Opened on your machine", "no names restored, pseudonyms shown"]
