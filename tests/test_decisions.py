"""What the user decides about findings on the Analyze page, and the task written from it."""
import json
import os
import re

import pytest
from test_analyze import KEPT, SEALED, _connected, _names, _sent, stand_in  # noqa: F401 -- a fixture
from test_app import local, openly7, request  # noqa: F401 -- fixtures

from profiler_client import cli
from profiler_client.analyze import MAX_CARDS, Analyze
from profiler_client.mcp_server import MAX_PLAN, PSEUDONYMS, REAL, Report, Tools
from profiler_client.pseudonym import TOKEN
from profiler_client.report import decisions_dir, keep_last_report, write_name_list


def _open(raw: bytes = KEPT) -> tuple[Analyze, str]:
    keep_last_report(raw)
    chat = Analyze()
    return chat, chat.state()["report"]["id"]


def _ids(raw: bytes = KEPT) -> list[str]:
    report = Report(raw, PSEUDONYMS)
    return [f"{n}-{i + 1}" for n in range(1, len(report.workflows) + 1) for i in range(len(report.findings(n)))]


def test_a_decision_is_kept_on_this_computer_and_can_be_taken_back():
    chat, report = _open()
    first, second = _ids()[:2]
    out = chat.decide(report, first, "good", "  All steps\nonly read ")["decisions"]
    assert [(d["id"], d["choice"], d["note"]) for d in out["made"]] == [(first, "good", "All steps only read")] and out["saving"]
    chat.decide(report, second, "no", None)
    assert [d["choice"] for d in Analyze().state()["decisions"]["made"]] == ["good", "no"]  # after the app is started again
    path = decisions_dir() / f"{report}.json"
    assert os.name == "nt" or path.stat().st_mode & 0o777 == 0o600
    chat.decide(report, first, None, None)
    chat.decide(report, second, None, None)
    assert chat.state()["decisions"] == {"made": [], "saving": None} and not path.exists()


def test_the_llm_never_gets_a_decision(stand_in):  # noqa: F811
    chat = _connected(stand_in)
    report, finding = chat.state()["report"]["id"], _ids()[0]
    chat.decide(report, finding, "no", "Vetoed by Dana")
    chat.ask("What first?")
    assert "Dana" not in _sent(stand_in)
    said = [m for r in stand_in.seen for m in r["body"]["messages"] if m["role"] != "system"]
    assert said and "Not for us" not in json.dumps(said)


def test_an_answer_shows_the_findings_it_is_about_and_no_other_numbers(stand_in):  # noqa: F811
    a, b, c = _ids()[:3]
    chat = _connected(stand_in)
    stand_in.plan = [("get_finding", {"finding": b})]
    stand_in.says = f"Start with [{a}]. Then {b}, in {c} days. Not [9-999], and not 2026-1-1."
    cards = chat.ask(f"Is {a} worth it, or {b}?")["message"]["cards"]
    assert [x["id"] for x in cards] == [a, b]
    assert cards[0]["workflow"] in _names(KEPT) and set(cards[0]["steps"]) <= _names(KEPT)  # the real names, for the page
    assert not set(cards[0]["steps"]) & set(re.findall(r"[\w-]+", _sent(stand_in)))  # and only for the page


def test_a_fix_made_of_several_findings_shows_all_of_them(stand_in):  # noqa: F811
    keep_last_report(KEPT)
    several = [f["all_its_findings"] for f in Tools([]).list_findings()["fix_first"] if "all_its_findings" in f]
    assert several
    ids = several[0]
    chat = _connected(stand_in)
    stand_in.says = f"The report's first recommendation is finding `{ids[0]}`."  # no brackets, and only the largest one
    assert [x["id"] for x in chat.ask("What first?")["message"]["cards"]] == ids[:MAX_CARDS]
    stand_in.says = f"Then [{ids[1]}]."  # nor only another one of them
    assert sorted(x["id"] for x in chat.ask("And then?")["message"]["cards"]) == sorted(ids[:MAX_CARDS])
    stand_in.says = f"It is [{ids[0]}]."
    assert [x["id"] for x in chat.ask(f"Tell me about {ids[0]}")["message"]["cards"]] == ids[:1]


@pytest.mark.parametrize("finding, choice, note, says", [
    ("9-999", "good", "", "no such finding"), ("../x", "good", "", "no such finding"), (["1-1"], "good", "", "no such finding"),
    ("1-1", "great", "", "choose one of"), ("1-1", ["good"], "", "choose one of"), ("1-1", "good", "x" * 501, "longer than 500"),
])
def test_a_wrong_decision_is_refused(finding, choice, note, says):
    chat, report = _open()
    with pytest.raises(ValueError, match=says):
        chat.decide(report, finding, choice, note)
    assert not decisions_dir().exists()


def test_a_decision_is_about_the_report_the_page_shows():
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "")
    keep_last_report(SEALED)
    for call in (lambda: chat.decide(report, "1-1", "good", ""), lambda: chat.task(report)):
        with pytest.raises(ValueError, match="another report was opened"):
            call()
    assert chat.state()["decisions"]["made"] == []


def test_the_task_has_the_good_findings_in_order_with_their_real_names():
    chat, report = _open()
    ids = _ids()
    with pytest.raises(ValueError, match="mark a finding as Good first"):
        chat.task(report)
    good, bad = ids[:4], ids[4]
    for finding in good:
        chat.decide(report, finding, "good", f"note {finding}")
    chat.decide(report, bad, "check", "secret doubt")
    task = chat.task(report)["task"]
    tools, whole = Tools([], REAL), Report(KEPT, REAL)
    tools._report = lambda path: whole
    plan = tools.plan_fixes(good)
    written = [s for s in plan["plan"] if "covered_by" not in s]
    assert re.findall(r"^\d+\. .*\(finding (\S+)\)$", task, re.MULTILINE) == [s["id"] for s in written]
    for step in written:
        assert all(name in task for name in step["steps"]) and all(check in task for check in step["check_first"])
        assert f"My note: note {step['id']}" in task
    assert all(s["id"] in task for s in plan["plan"])  # one that another covers is named, to leave it out
    saving = plan["saving_together_usd"]
    assert f"${saving.get('exactly', saving.get('at_most')):,.2f}" in task  # each call counted once
    assert ("is hidden in the report" in task) == bool(re.search(r"(?:h|name|value):[0-9a-f]{12}", task.replace("such as h:1a2b3c4d5e6f", "")))
    assert "secret doubt" not in task and f"finding {bad})" not in task


def test_the_task_puts_names_back_in_a_sealed_report():
    tokens = sorted(set(TOKEN.findall(SEALED.decode())))
    names = {t: f"real-{n}" for n, t in enumerate(tokens)}
    for digest in json.loads(SEALED).get("payload_sha256s") or [json.loads(SEALED)["payload_sha256"]]:
        write_name_list(digest, names)
    chat, report = _open(SEALED)
    for finding in _ids(SEALED)[:MAX_PLAN]:
        chat.decide(report, finding, "good", "")
    task = chat.task(report)["task"]
    assert "real-" in task and not re.search(r"(?:h|name):[0-9a-f]{12}", task)


def test_the_task_says_what_a_value_without_a_name_is():
    report = json.loads(SEALED)
    chat, shown = _open(json.dumps(report).encode())  # no name list on this computer
    chat.decide(shown, _ids(SEALED)[0], "good", "")
    assert "Ask me what it stands for" in chat.task(shown)["task"]


def test_one_task_holds_a_limited_number_of_findings():
    chat, report = _open(SEALED)
    ids = _ids(SEALED)
    if len(ids) <= MAX_PLAN:
        pytest.skip("this report has too few findings")
    for finding in ids[:MAX_PLAN]:
        chat.decide(report, finding, "good", "")
    with pytest.raises(ValueError, match=f"up to {MAX_PLAN}"):
        chat.decide(report, ids[MAX_PLAN], "good", "")
    assert len(chat.state()["decisions"]["made"]) == MAX_PLAN


def test_forget_deletes_the_decisions_of_its_dataset_only(capsys):
    chat, report = _open()
    chat.decide(report, _ids()[0], "good", "")
    digest = Report(KEPT, PSEUDONYMS).hashes[0]
    assert cli.main(["forget", "c" * 64]) == 0 and (decisions_dir() / f"{report}.json").exists()
    assert cli.main(["forget", digest]) == 0 and not list(decisions_dir().glob("*"))
    assert "the decisions about 1 report(s)" in capsys.readouterr().out


@pytest.mark.parametrize("held", ["", "[]", "{", '{"datasets": [], "decisions": {"1-1": {"choice": "x", "note": ""}, "../a": 1}}'])
def test_a_damaged_file_is_no_decision(held):
    _chat, report = _open()
    decisions_dir().mkdir(parents=True)
    (decisions_dir() / f"{report}.json").write_text(held, encoding="utf-8")
    assert Analyze().state()["decisions"]["made"] == []


def test_the_app_keeps_decisions_only_for_its_own_page(local):  # noqa: F811
    keep_last_report(KEPT)
    report = json.loads(request(local, "GET", "/api/llm")[2])["report"]["id"]
    body = {"report": report, "finding": _ids()[0], "choice": "good", "note": ""}
    assert request(local, "POST", "/api/llm/decide", body, cookie=False)[0] == 403
    assert request(local, "POST", "/api/llm/decide", body, origin=False)[0] == 403 and not decisions_dir().exists()
    assert json.loads(request(local, "POST", "/api/llm/decide", body)[2])["decisions"]["made"][0]["choice"] == "good"
    assert "Make the changes below" in json.loads(request(local, "POST", "/api/llm/task", {"report": report})[2])["task"]
