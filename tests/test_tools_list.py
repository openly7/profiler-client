"""The list of tools the user checks before sending: what each does, and where the answer goes."""
import io
import json
import os
import sys

import pytest
from conftest import CANARIES, UNIX_MODES
from test_app import CLIENT_TOKEN, _with_a_writing_tool, local, openly7, request, run_through_prepare  # noqa: F401

from profiler_client import declare
from profiler_client.cli import main
from profiler_client.dataset import EVENTS, read_sealed


def _event(tool, call, **more):
    return {"trace_id": f"t{call % 3}", "run_id": f"t{call % 3}", "workflow": "loans", "event_type": "tool_call",
            "node": tool, "tool": {"name": tool}, "result": "ok", **more}


@pytest.fixture
def log(tmp_path):
    """An event log with a tool of every kind: named as writing, said by the trace to write or to only read, and not known."""
    rows = [_event("send_letter", 0), _event("send_letter", 1), _event("update_view", 2), _event("claim_handler", 3),
            _event("archive_bot", 4, has_side_effects=True), _event("lookup", 5, has_side_effects=False)]
    path = tmp_path / "log.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


class Terminal(io.StringIO):
    def isatty(self):
        return True


def _prepare(log, out, monkeypatch, typed=None, *options):
    """Run ``prepare``; with ``typed``, in a terminal where a person types that."""
    if typed is not None:
        monkeypatch.setattr(sys, "stdin", Terminal(typed))
        monkeypatch.setattr(sys, "stderr", Terminal())
    assert main(["prepare", str(log), "-o", str(out), "--keep-names", *options]) == 0
    seal, events = read_sealed((out / EVENTS).read_bytes())
    flags = {}
    for e in events:
        flags.setdefault(e["tool"]["name"], set()).add(e.get("has_side_effects"))
    return seal["changing_tools"], {k: v.pop() if len(v) == 1 else v for k, v in flags.items()}, sys.stderr


UNTOUCHED = {"send_letter": None, "update_view": None, "claim_handler": None, "archive_bot": True, "lookup": False}


def test_every_tool_is_listed_with_what_it_does_and_how_we_know(log):
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    rows = {r["name"]: (r["operation"], r["known_from"], r["calls"], r["fixed"], r["approved"]) for r in declare.tools(events, {})}
    assert rows == {"send_letter": ("write", "name", 2, False, False), "update_view": ("write", "name", 1, False, False),
                    "claim_handler": ("unknown", "", 1, False, False), "archive_bot": ("write", "trace", 1, True, False),
                    "lookup": ("read", "trace", 1, False, False)}


def test_in_a_terminal_the_person_corrects_and_approves_the_list(log, tmp_path, monkeypatch):
    # the order shown: archive_bot, send_letter, update_view, claim_handler, lookup
    changing, flags, err = _prepare(log, tmp_path / "out", monkeypatch, "3 5 read\n4 write\n\n")
    assert changing == ["archive_bot", "claim_handler", "send_letter"]
    assert flags == {"send_letter": True, "update_view": False, "claim_handler": True, "archive_bot": True, "lookup": False}
    shown = err.getvalue()
    assert all(word in shown for word in ("Operation", "Approved", "claim_handler", "its name", "the trace", "you said so"))
    assert "you approved what 4 tools do" in shown


def test_what_the_trace_says_writes_stays_so_and_a_wrong_line_is_asked_again(log, tmp_path, monkeypatch):
    changing, flags, err = _prepare(log, tmp_path / "out", monkeypatch, "1 read\n9 write\n2 banana\n0 read\n\n")
    assert "archive_bot" in changing and flags["archive_bot"] is True
    assert "stays so" in err.getvalue() and err.getvalue().count("Type numbers from 1 to 5") == 3


@pytest.mark.parametrize("typed", ["skip\n", "", "3 read\nskip\n"], ids=["skip", "input ended", "skip after a correction"])
def test_without_approval_the_file_is_as_it_was_and_no_answer_is_kept(log, tmp_path, monkeypatch, typed):
    changing, flags, _ = _prepare(log, tmp_path / "out", monkeypatch, typed)
    assert changing == ["archive_bot", "send_letter", "update_view"] and flags == UNTOUCHED
    assert declare.read_answers() == {}


def test_outside_a_terminal_nothing_is_asked_and_no_tool_is_named(log, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("3 read\n\n"))
    changing, flags, _ = _prepare(log, tmp_path / "out", monkeypatch)
    err = capsys.readouterr().err
    assert changing == ["archive_bot", "send_letter", "update_view"] and flags == UNTOUCHED
    assert "nobody approved" in err and "--tools" in err and "send_letter" not in err


def test_answers_count_again_the_next_time(log, tmp_path, monkeypatch):
    with monkeypatch.context() as terminal:
        _prepare(log, tmp_path / "a", terminal, "3 read\n\n")
    assert declare.read_answers()["update_view"] == "read"
    changing, flags, _ = _prepare(log, tmp_path / "b", monkeypatch, None, "--yes")
    assert "update_view" not in changing and flags["update_view"] is False


@UNIX_MODES
def test_answers_are_kept_for_the_owner_only(log, tmp_path, monkeypatch):
    _prepare(log, tmp_path / "a", monkeypatch, "\n")
    assert os.stat(declare.answers_path()).st_mode & 0o777 == 0o600


def test_forget_all_deletes_the_answers(log, tmp_path, monkeypatch, capsys):
    declare.keep_answers([{"name": "update_view"}], {"update_view": "read"})
    assert main(["forget", "--all"]) == 0
    assert "what you said about your tools" in capsys.readouterr().out and declare.read_answers() == {}


def test_no_name_list_keeps_no_answer(log, tmp_path, monkeypatch):
    changing, _, _ = _prepare(log, tmp_path / "a", monkeypatch, "3 read\n\n", "--no-name-list")
    assert "update_view" not in changing and not declare.answers_path().exists()


def test_a_file_lists_what_the_tools_do(log, tmp_path, monkeypatch, capsys):
    listed = tmp_path / "tools.csv"
    listed.write_text("\ufeffname,operation\n# ours\nclaim_handler\n\nupdate_view, Read ,\nnot_here,write\n", encoding="utf-8")
    changing, flags, _ = _prepare(log, tmp_path / "out", monkeypatch, None, "--tools", str(listed))
    assert changing == ["archive_bot", "claim_handler", "send_letter"]
    assert flags == UNTOUCHED | {"claim_handler": True, "update_view": False}
    err = capsys.readouterr().err
    assert "1 name(s) in the list of tools" in err and "not_here" not in err


@pytest.mark.parametrize("text, line", [("a,write\nb,delete", 2), ("a,write,read", 1), (",write", 1), ("a,write\na,read", 2)])
def test_a_wrong_list_names_the_line_and_not_its_text(text, line):
    with pytest.raises(ValueError, match=f"^line {line} of the list of tools"):
        declare.parse_list(text)


def test_an_empty_or_huge_list_is_refused():
    for text in ("", "# nothing\n", "x" * (declare.MAX_LIST_BYTES + 1)):
        with pytest.raises(ValueError, match="list of tools is"):
            declare.parse_list(text)


def test_a_wrong_list_stops_prepare_before_anything_is_written(log, tmp_path, capsys):
    listed = tmp_path / "tools.txt"
    listed.write_text("a,delete", encoding="utf-8")
    assert main(["prepare", str(log), "-o", str(tmp_path / "out"), "--tools", str(listed)]) != 0
    assert not (tmp_path / "out").exists() and "line 1" in capsys.readouterr().err


def test_a_name_from_the_trace_cannot_control_the_terminal():
    from profiler_client.cli import _tool_table
    row = {"name": "a\x1b[2Jb", "operation": "read", "known_from": "", "approved": False, "fixed": False, "calls": 1}
    assert "\x1b" not in _tool_table([row])


# --- the app's page ---

def test_the_page_gets_the_list_and_sends_only_what_was_approved(local, openly7, transcript_rows, tmp_path):  # noqa: F811
    out = run_through_prepare(local, _with_a_writing_tool(transcript_rows, tmp_path))
    at = {r["name"]: str(i) for i, r in enumerate(out["tools"])}
    assert out["tools"][int(at["send_acme_letter"])]["operation"] == "write" and "tool" not in out["tools"][0]
    sent = {"token": CLIENT_TOKEN, "prices": None, "tools": {at["send_acme_letter"]: "read", at["Bash"]: "write"}}
    code, _, body = request(local, "POST", "/api/submit", sent)
    assert code == 200, body
    said = openly7.job["context"]["workflows"]["*"]
    assert said["side_effect_operations"] == ["Bash"]
    assert len(said["read_only_operations"]) == 1 and said["read_only_operations"][0].startswith("h:")
    wire = b"".join(s["body"] or b"" for s in openly7.seen) + json.dumps(openly7.job).encode()
    assert b"send_acme_letter" not in wire and not [c for c in CANARIES if c.encode() in wire]
    # the next dataset with these tools has the answers in place
    again = {r["name"]: r for r in run_through_prepare(local, _with_a_writing_tool(transcript_rows, tmp_path))["tools"]}
    assert again["send_acme_letter"]["operation"] == "read" and again["send_acme_letter"]["approved"]
    assert again["send_acme_letter"]["without_answer"] == "write"
    # not approved this time: it counts as writing again, and the answer is gone
    assert request(local, "POST", "/api/submit", {"token": CLIENT_TOKEN, "prices": None, "tools": {}})[0] == 200
    assert set(openly7.job["context"]["workflows"]["*"]) == {"side_effect_operations"}
    assert declare.read_answers() == {}


@pytest.mark.parametrize("tools", [{"99": "read"}, {"0": "delete"}, {"-1": "read"}, {"x": "read"}, ["read"]])
def test_answers_that_do_not_fit_the_list_send_nothing(local, openly7, transcript_file, tools):  # noqa: F811
    run_through_prepare(local, transcript_file)
    assert request(local, "POST", "/api/submit", {"token": CLIENT_TOKEN, "prices": None, "tools": tools})[0] == 400
    assert openly7.seen == [] and openly7.job is None


def test_the_page_loads_a_list_from_a_file(local, openly7, transcript_rows, tmp_path):  # noqa: F811
    out = run_through_prepare(local, _with_a_writing_tool(transcript_rows, tmp_path))
    at = {r["name"]: str(i) for i, r in enumerate(out["tools"])}
    code, _, body = request(local, "POST", "/api/tools", {"text": "send_acme_letter,read\nBash\nnope,write\n"})
    assert code == 200 and json.loads(body) == {"tools": {at["send_acme_letter"]: "read", at["Bash"]: "write"}, "absent": 1}
    assert request(local, "POST", "/api/tools", {"text": "Bash,maybe"})[0] == 400
    assert openly7.seen == []


def _prepare_log(local, log):  # noqa: F811
    out = run_through_prepare(local, log, {"keep_names": True})
    return {r["name"]: str(i) for i, r in enumerate(out["tools"])}


def test_the_app_cannot_mark_as_reading_what_the_trace_says_writes(local, openly7, log):  # noqa: F811
    at = _prepare_log(local, log)
    code, _, body = request(local, "POST", "/api/tools", {"text": "archive_bot,read\nupdate_view,read"})
    assert code == 200 and json.loads(body)["tools"] == {at["update_view"]: "read"}
    sent = {"token": CLIENT_TOKEN, "prices": None, "tools": {at["archive_bot"]: "read", at["update_view"]: "read"}}
    assert request(local, "POST", "/api/submit", sent)[0] == 200
    assert openly7.job["context"]["workflows"]["*"]["read_only_operations"] == ["update_view"]


def test_yes_does_not_ask_in_a_terminal(log, tmp_path, monkeypatch):
    _, flags, err = _prepare(log, tmp_path / "out", monkeypatch, "3 read\n\n", "--yes")
    assert flags == UNTOUCHED and "Press Enter" not in err.getvalue()


def test_the_file_given_now_wins_over_an_older_answer(log, tmp_path, monkeypatch):
    declare.keep_answers([{"name": "update_view"}], {"update_view": "read"})
    (tmp_path / "tools.txt").write_text("update_view,write", encoding="utf-8")
    _, flags, _ = _prepare(log, tmp_path / "out", monkeypatch, None, "--tools", str(tmp_path / "tools.txt"))
    assert flags["update_view"] is True


def test_answers_count_in_a_file_cut_to_size(tmp_path, monkeypatch):
    rows = [_event(t, i, trace_id=f"t{i}", run_id=f"t{i}") for i in range(200) for t in ("update_view", "claim_handler")]
    log = tmp_path / "big.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (tmp_path / "tools.txt").write_text("update_view,read\nclaim_handler", encoding="utf-8")
    changing, flags, _ = _prepare(log, tmp_path / "out", monkeypatch, None, "--tools", str(tmp_path / "tools.txt"), "--max-mb", "0.05")
    assert changing == ["claim_handler"] and flags == {"update_view": False, "claim_handler": True}
    assert read_sealed((tmp_path / "out" / EVENTS).read_bytes())[0]["events"] < 400


def test_a_trace_given_as_the_list_is_refused_by_its_line():
    with pytest.raises(ValueError, match="^line 1 of the list of tools"):
        declare.parse_list("x" * 200_000)


# --- in a real browser (skipped where Playwright has none) ---

@pytest.fixture
def table(local, log):  # noqa: F811
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"no Chromium for Playwright: {exc}")
        page = browser.new_page()
        page.set_default_timeout(10_000)
        page.goto(local.url)
        page.set_input_files("#files", log)
        page.check("#keepNames")
        page.click("#prepare")
        page.wait_for_selector("#toolRows tr")
        yield page
        browser.close()


def _shown(page):
    return {r.query_selector("span").inner_text(): (r.query_selector("select").input_value(), r.query_selector("input").is_checked(),
                                                    r.query_selector("small").inner_text()) for r in page.query_selector_all("#toolRows tr")}


def _sent(page, openly7):  # noqa: F811
    page.fill("#token", CLIENT_TOKEN)
    page.fill("#priceIn", "1")
    page.fill("#priceOut", "2")
    page.click("#submit")
    page.wait_for_url("**/report")
    return openly7.job["context"]["workflows"]["*"]


def test_the_table_shows_the_tools_and_sends_the_rows_approved(table, openly7, tmp_path):  # noqa: F811
    assert _shown(table) == {
        "archive_bot": ("write", True, "1 call · the trace says so"), "send_letter": ("write", False, "2 calls · a guess from its name"),
        "update_view": ("write", False, "1 call · a guess from its name"), "claim_handler": ("unknown", False, "1 call"),
        "lookup": ("read", False, "1 call · the trace says so")}
    table.select_option("[aria-label='What update_view does']", "read")
    table.check("[aria-label='Approve send_letter']")
    assert "2 of 4 approved" in table.inner_text("#approvedCount") and "2 tools are marked" in table.inner_text("#changing")
    assert _sent(table, openly7) == {"side_effect_operations": ["archive_bot", "send_letter"], "read_only_operations": ["update_view"]}
    assert declare.read_answers() == {"update_view": "read", "send_letter": "write"}


def test_an_approval_can_be_taken_back_and_all_can_be_approved(table, openly7):  # noqa: F811
    table.select_option("[aria-label='What update_view does']", "read")
    table.uncheck("[aria-label='Approve update_view']")
    assert "3 tools are marked" in table.inner_text("#changing")  # back to the guess
    table.click("#approveAll")
    assert all(approved for _, approved, _ in _shown(table).values())
    assert _sent(table, openly7)["read_only_operations"] == ["lookup", "update_view"]


def test_unknown_in_a_loaded_list_takes_an_answer_back(table, tmp_path):
    table.select_option("[aria-label='What send_letter does']", "read")
    (tmp_path / "tools.csv").write_text("send_letter,unknown\nclaim_handler", encoding="utf-8")
    table.set_input_files("#toolsFile", tmp_path / "tools.csv")
    table.wait_for_selector("#toolsLoaded:has-text('2 tools set')")
    shown = _shown(table)
    assert shown["send_letter"] == ("write", True, "2 calls · a guess from its name") and shown["claim_handler"][0] == "write"
