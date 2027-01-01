"""My reports: the reports the client keeps on this machine, and the app's list of them."""
import json
import os
import time

import pytest
from conftest import UNIX_MODES
from test_app import CLIENT_TOKEN, local, openly7, request, run_through  # noqa: F401  (the app and its stand-in server)

from profiler_client import app, cli, kept
from profiler_client.page import STATIC
from profiler_client.report import decisions_dir, keep_last_report, last_report_path, write_name_list, write_private

A, B = "a" * 64, "b" * 64
STEP = "h:" + "1" * 64


def _raw(digest=A, workflow="claims", **more):
    return json.dumps({"payload_sha256": digest, "observe": {"selected_workflow": workflow, "workflows": [{"name": workflow}]},
                       "mine": {"by_agent": {"agent": {"actions": [{"node": STEP, "occurrences": 1, "total_cost": 1}]}}}, **more}).encode()


def _reports(server):
    code, _, body = request(server, "GET", "/api/reports")
    assert code == 200
    return json.loads(body)


def test_a_report_made_in_the_app_is_listed_by_its_file_and_date(local, transcript_file):  # noqa: F811
    run_through(local, transcript_file)
    found = _reports(local)
    raw = request(local, "GET", "/report.json")[2]
    assert [(r["name"], r["id"]) for r in found["reports"]] == [("session", kept.report_id(raw))]
    assert found["last"] == found["reports"][0]["id"]
    assert abs(found["reports"][0]["created"] - last_report_path().stat().st_mtime) < 60
    assert kept.read(found["last"]) == raw and b"mcp__acme_internal__lookup" not in raw  # kept with pseudonyms
    page = request(local, "GET", f"/report?id={found['last']}")[2].decode()
    assert "mcp__acme_internal__lookup" in page and f'href="/report.json?id={found["last"]}"' in page
    assert request(local, "GET", f"/report.json?id={found['last']}")[2] == raw


def test_a_report_is_kept_also_when_its_page_was_closed_before_it_was_ready(local, openly7, transcript_file, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app, "UNWATCHED", 0.05)
    request(local, "PUT", "/api/raw?name=week.jsonl", transcript_file.read_bytes())
    request(local, "POST", "/api/prepare", {})
    assert request(local, "POST", "/api/submit", {"token": CLIENT_TOKEN, "prices": [1, 2]})[0] == 200
    end = time.monotonic() + 20
    while not kept.listed() and time.monotonic() < end:  # no request for the status from here on
        time.sleep(0.05)
    assert [r["name"] for r in kept.listed()] == ["week"]
    time.sleep(0.3)
    assert openly7.polls == 2  # once it has the report it asks no more


def test_an_older_report_opens_with_its_names_and_becomes_the_last_shown(local):  # noqa: F811
    old, new = _raw(), _raw(B)
    write_name_list(A, {STEP: "check_policy"})
    kept.keep(old, "old", [A], 1_700_000_000)
    kept.keep(new, "new", [B], 1_800_000_000)
    keep_last_report(new)
    assert [r["name"] for r in _reports(local)["reports"]] == ["new", "old"]  # newest first
    code, _, page = request(local, "GET", f"/report?id={kept.report_id(old)}")
    assert code == 200 and b"check_policy" in page and b"<title>old</title>" in page
    assert last_report_path().read_bytes() == old and _reports(local)["last"] == kept.report_id(old)
    shown = last_report_path().stat().st_mtime_ns
    request(local, "GET", f"/report?id={kept.report_id(old)}")
    assert last_report_path().stat().st_mtime_ns == shown  # a reload doesn't start the chat about it over


def test_the_report_an_older_client_showed_last_is_added_to_the_list(local):  # noqa: F811
    keep_last_report(_raw())
    os.utime(last_report_path(), (1_700_000_000, 1_700_000_000))
    assert [(r["name"], r["created"]) for r in _reports(local)["reports"]] == [("claims", 1_700_000_000)]
    keep_last_report(b"not a report")
    assert len(_reports(local)["reports"]) == 1


def test_opening_a_report_after_the_upgrade_does_not_replace_the_older_clients_one(tmp_path):
    keep_last_report(_raw())  # all an older client left
    (tmp_path / "new.json").write_bytes(_raw(B))
    assert cli.main(["open", str(tmp_path / "new.json")]) == 0
    assert sorted(r["name"] for r in kept.listed()) == ["claims", "new"]


def test_rename_and_delete(local):  # noqa: F811
    raw, report = _raw(), kept.report_id(_raw())
    kept.keep(raw, "one", [A])
    kept.keep(_raw(B), "two", [B])
    keep_last_report(raw)
    write_private(decisions_dir(), report, {"datasets": [A], "decisions": {}})
    write_name_list(A, {STEP: "check_policy"})
    code, _, body = request(local, "POST", "/api/reports/rename", {"id": report, "name": "  claims\n week 1 "})
    assert code == 200 and "claims week 1" in [r["name"] for r in json.loads(body)["reports"]]
    kept.keep(raw, "another name", [A])
    assert "claims week 1" in [r["name"] for r in kept.listed()]  # opening it again keeps the name given
    assert request(local, "POST", "/api/reports/rename", {"id": report, "name": " "})[0] == 400

    code, _, body = request(local, "POST", "/api/reports/delete", {"id": report})
    assert code == 200 and [r["name"] for r in json.loads(body)["reports"]] == ["two"]
    assert [r["name"] for r in _reports(local)["reports"]] == ["two"]  # the last report's copy doesn't bring it back
    assert not last_report_path().exists() and not list(decisions_dir().iterdir())
    assert cli.read_name_lists(payload_sha256=A)  # a downloaded JSON still opens with its names
    assert request(local, "GET", f"/report?id={report}")[0] == 404


def test_deleting_the_report_just_made_does_not_fetch_it_again(local, openly7, transcript_file):  # noqa: F811
    run_through(local, transcript_file)
    asked = len(openly7.seen)
    assert request(local, "POST", "/api/reports/delete", {"id": _reports(local)["last"]})[0] == 200
    assert json.loads(request(local, "GET", "/api/status")[2])["status"] is None and len(openly7.seen) == asked
    assert request(local, "GET", "/report")[0] == 404 and _reports(local) == {"reports": [], "last": None}


@pytest.mark.parametrize("report", ["../last-report", "", "A" * 64, None, 5, A + "\n"])
def test_only_the_id_of_a_kept_report_reaches_a_file(local, report):  # noqa: F811
    keep_last_report(_raw())
    for action in ("rename", "delete"):
        assert request(local, "POST", f"/api/reports/{action}", {"id": report, "name": "x"})[0] == 400
    assert last_report_path().exists()
    for path in ("/report?id=../last-report", "/report.json?id=..%2Flast-report", f"/report?id={B}"):
        assert request(local, "GET", path)[0] == 404


def test_the_list_needs_the_apps_cookie_and_origin(local):  # noqa: F811
    kept.keep(_raw(), "one", [A])
    report = kept.report_id(_raw())
    assert request(local, "GET", "/api/reports", cookie=False)[0] == 403
    assert request(local, "GET", f"/report?id={report}", cookie=False)[0] == 403
    assert request(local, "POST", "/api/reports/delete", {"id": report}, origin=False)[0] == 403
    assert len(kept.listed()) == 1


def test_open_adds_the_report_and_forget_deletes_it(tmp_path, capsys):
    for name, raw in (("loan week", _raw()), ("report (2)", _raw(B, "claims"))):
        file = tmp_path / f"{name}.json"
        file.write_bytes(raw)
        os.utime(file, (1_700_000_000, 1_700_000_000))
        assert cli.main(["open", str(file)]) == 0
    assert {(r["name"], r["created"]) for r in kept.listed()} == {("loan week", 1_700_000_000), ("claims", 1_700_000_000)}
    assert cli.main(["forget", "c" * 64]) == 0 and len(kept.listed()) == 2
    assert cli.main(["forget", A]) == 0 and [r["name"] for r in kept.listed()] == ["claims"]
    assert "1 report(s) kept in My reports" in capsys.readouterr().out
    assert cli.main(["forget", "--all"]) == 0 and not list(kept.reports_dir().iterdir())


def test_a_report_without_its_note_is_still_listed_opened_and_forgotten(local):  # noqa: F811
    kept.keep(_raw(), "one", [A])
    for note in ("", "[]", '{"name": 5, "created": "x", "datasets": 1}'):
        kept._about_path(kept.report_id(_raw())).write_text(note, encoding="utf-8")
        assert [r["name"] for r in _reports(local)["reports"]] == ["Report"]
    assert request(local, "GET", f"/report?id={kept.report_id(_raw())}")[0] == 200
    assert kept.forget(A) == 1 and not list(kept.reports_dir().iterdir())


def test_a_full_disk_leaves_nothing_half_kept(monkeypatch):
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("no space")))
    assert kept.keep(_raw(), "one", [A]) is False and not kept.reports_dir().exists()


@UNIX_MODES
def test_kept_reports_are_the_users_alone():
    kept.keep(_raw(), "one", [A])
    kept.rename(kept.report_id(_raw()), "two")
    assert {p.stat().st_mode & 0o777 for p in kept.reports_dir().iterdir()} == {0o600}
    assert kept.reports_dir().stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("labels, name", [
    (["session.jsonl"], "session"), (["week/a.jsonl", "week/b/c.json"], "week"), (["traces.zip/a.jsonl", "traces.zip/b.jsonl"], "traces"),
    (["a.jsonl", "b.jsonl", "c.jsonl"], "a and 2 more"), ([], "")])
def test_a_report_is_called_after_its_files(labels, name):
    assert kept.files_name(labels) == name


def test_a_file_name_that_says_nothing_gives_way_to_the_workflow():
    report = {"observe": {"selected_workflow": "claims", "workflows": [1, 2, 3]}}
    for files in ("report", "report (3)", "rollout-2026-12-01T10", "0f8fad5b-d9cb-469f-a165-70867728950e", ""):
        assert kept.name_for(files, report) == "claims and 2 more"
    assert kept.name_for("report", {"observe": {"selected_workflow": STEP}}) == "Report"  # never a pseudonym
    assert kept.name_for("report", {"overview": {"workflows": [{"name": "loans"}, {"name": "fraud"}]}}) == "loans and 1 more"
    assert kept.name_for("report for Dana", report) == "report for Dana"


def test_the_list_page_writes_names_as_text_and_is_in_every_menu():
    page = (STATIC / "reports.html").read_text(encoding="utf-8")
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "localStorage", "confirm("):
        assert banned not in page
    for shown in (app.app_page(), app.analyze_page(), app.reports_page(), app.render_html({}, "t", app=True)):
        assert 'href="/reports"' in shown
    assert 'href="/reports"' not in app.render_html({}, "t")  # a saved copy has no app behind it
