"""The held-out check (issue #27), run in Node with a stand-in page.

Some reports carry ``holdout_replay``: for each finding, whether it also held on runs that were not used to
find it. ``entries`` is an object; its values are the entries, each joined to its finding by ``row``, the
finding's index in that report's ``summary.findings``. The fixtures are real overview results from the
demo agents, prepared by this client (names are pseudonyms) and passed through what the web app receives:
``passed`` holds passed, failed and not-enough-data findings and a "Skip the LLM" next step that matches one
entry; ``failed-counted`` holds a failed finding the headline counts. A reason the demo agents never produce
is tested by changing one real entry's result and reason, never by building entries by hand.

``today.json.gz`` is each fixture's pages, without the key, as the report drew them before the check: a
report without the key must look the same, except for the one "Skip the LLM" sentence in the money-kind note.
"""
import copy
import gzip
import html
import json
import re
import subprocess
from pathlib import Path

import pytest

from profiler_client.report import view

JS = Path(__file__).parent.parent / "src" / "profiler_client" / "static" / "report.js"
DATA = Path(__file__).parent / "data" / "holdout-check"
SAVINGS = Path(__file__).parent / "data" / "savings-overview" / "report.json.gz"

# a page with no browser: each [data-r] slot keeps what the report writes into it, and whether it's hidden.
# It draws every view it is given: the overview (null) and each workflow's own report, one after the other.
HARNESS = """
const el = () => { const kids = new Map(); return { innerHTML: '', textContent: '', hidden: false, dataset: {}, style: {},
  value: '', classList: { toggle() {}, add() {}, remove() {} }, on: {}, addEventListener(t, f) { this.on[t] = f; },
  setAttribute(k, v) { this['@' + k] = v; }, kids,
  querySelector: sel => { if (/data-r=/.test(sel)) return root.querySelector(sel);  // a workflow's report drawn inside the page (the Workflows tab) fills the page's slots
    if (!kids.has(sel)) kids.set(sel, el()); return kids.get(sel); },
  querySelectorAll: () => [], focus() {}, scrollIntoView() {}, childNodes: [], append() {} }; };
const text = e => [e.innerHTML || e.textContent, ...[...e.kids.values()].map(text)].join('');
let slots = new Map();
const root = el(), tools = el();
root.querySelector = sel => { const k = (sel.match(/data-r="?([^"\\]]+)/) || [])[1];
  if (!k) return sel === '.tools' ? tools : null; if (!slots.has(k)) slots.set(k, el()); return slots.get(k); };
globalThis.window = {};
globalThis.CSS = { escape: x => x };
require(process.argv[1]);
let input = ''; process.stdin.on('data', d => { input += d; }).on('end', () => {
  const { data, views } = JSON.parse(input), out = {};
  for (const v of views) {
    slots = new Map();
    window.ProfilerReport.render(root, data, { name: 'demo', workflow: v });
    out[v ?? ''] = Object.fromEntries([...slots].map(([k, e]) => [k, { text: text(e), hidden: e.hidden }]));
  }
  console.log(JSON.stringify(out));
});
"""

SKIP_NOTE = "“Skip the LLM” counts the whole call as saved and assumes the step’s only output is the choice."
# what a run, a call and a cost are, as a short list: "claim" was one sample's word, not every workflow's
LEGEND = ("<b>How to read the numbers</b><ul><li><b>Run</b>: one end-to-end pass of a workflow, from its first call to its last.</li>"
          "<li><b>Call</b>: one request inside a run, to a model (LLM call) or to a tool (tool call). Models are billed by tokens.</li>"
          "<li><b>Cost</b>: as recorded in the trace, or tokens × your price where the trace records none.</li></ul>")


def _pages(data: dict, views: list | None = None) -> dict:
    """Each view's slots: '' is the overview (or the one report), a workflow's name is its own report."""
    if views is None:
        views = [None, *data.get("reports", {})] if "overview" in data else [None]
    out = subprocess.run(["node", "-e", HARNESS, str(JS)], input=json.dumps({"data": data, "views": views}),
                         capture_output=True, text=True, check=True, encoding="utf-8")
    return json.loads(out.stdout)


def _load(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def _without_key(data: dict) -> dict:
    data = copy.deepcopy(data)
    for r in data.get("reports", {data.get("name"): data}).values():
        r.pop("holdout_replay", None)
    return data


def _entries(report: dict) -> list[dict]:
    return list(report["holdout_replay"]["entries"].values())


def _words(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _cents(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in re.findall(r"\$([0-9][0-9,]*(?:\.[0-9]+)?)", text)]


@pytest.fixture(scope="module")
def passed():
    return _load(DATA / "passed.json.gz")


@pytest.fixture(scope="module")
def failed():
    return _load(DATA / "failed-counted.json.gz")


@pytest.fixture(scope="module")
def pages(passed):
    return _pages(passed)


def _workflow_with(data: dict, result: str) -> str:
    return next(wf for wf, r in data["reports"].items() if any(e["result"] == result for e in _entries(r)))


def _only(data: dict, wf: str) -> dict:
    """One workflow's report on its own, as the web app shows a single-workflow job."""
    return copy.deepcopy(data["reports"][wf])


# --- the fixtures are what the server sends ---------------------------------------------------------

def test_the_fixtures_carry_entries_as_an_object_joined_by_row(passed, failed):
    for data in (passed, failed):
        for r in data["reports"].values():
            entries = r["holdout_replay"]["entries"]
            assert isinstance(entries, dict) and entries
            rows = [e["row"] for e in entries.values()]
            assert sorted(rows) == list(range(len(r["summary"]["findings"])))
            for e in entries.values():
                f = r["summary"]["findings"][e["row"]]
                assert (e["type"], e["nodes"]) == (f["type"], f["nodes"])


# --- the badge, under the step name ------------------------------------------------------------------

def test_each_result_draws_its_badge_under_the_step_name(passed, pages):
    seen = set()
    for wf, r in passed["reports"].items():
        table = pages[wf]["steps"]["text"]
        for e in _entries(r):
            seen.add(e["result"])
        if any(e["result"] == "passed" for e in _entries(r)):
            e = next(e for e in _entries(r) if e["result"] == "passed")
            line = (f"{e['matched']:,} of {e['matched'] + e['mismatched']:,} calls matched, "
                    f"out of {e['held_out_runs']:,} held-out run{'s' if e['held_out_runs'] != 1 else ''}")
            assert "Passed on held-out runs" in table and line in _words(table)
    assert seen == {"passed", "failed", "insufficient_evidence", "not_checkable"}
    badges = " ".join(_words(d) for k, p in pages.items() if k
                      for d in re.findall(r"<details[^>]*>(.*?)</details>", p["steps"]["text"], re.DOTALL))
    for head in ("Passed on held-out runs", "Failed on held-out runs", "Not enough data", "Not checked"):
        assert head in badges
    assert "on a step that may change something. Not recommended to apply" in badges
    for word in ("verified", "ready"):
        assert not re.search(rf"\b{word}\b", badges, re.IGNORECASE)


def test_the_badge_sits_in_the_step_cell_of_its_own_row(passed):
    # the row is the index in summary.findings, not the position on screen (counted rows come first)
    wf = _workflow_with(passed, "passed")
    report = _only(passed, wf)
    target = next(e for e in _entries(report) if e["result"] == "passed")
    page = _pages(report)[""]["steps"]["text"]
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.DOTALL)
    hit = [r for r in rows if "Passed on held-out runs" in r]
    assert len(hit) == sum(1 for e in _entries(report) if e["result"] == "passed")
    first_cell = re.match(r'<td colspan="\d">(.*?)</td>', hit[0], re.DOTALL).group(1)
    steps = " → ".join(target["nodes"])
    assert steps in first_cell and first_cell.index(steps) < first_cell.index("Passed on held-out runs")


def _on_screen(findings: list, row: int) -> bool:
    """A row the table shows without opening anything: counted, or not folded under a counted one."""
    f = findings[row]
    return f["counted"] or f.get("covered_by") is None or not findings[f["covered_by"]]["counted"]


def test_the_join_is_by_row_inside_one_report_of_an_overview(passed):
    # move the passed entry to another row in one report: its badge moves with it, and no other
    # report in the overview changes, as every report joins only its own entries
    data = copy.deepcopy(passed)
    wf = _workflow_with(data, "passed")
    r = data["reports"][wf]
    findings = r["summary"]["findings"]
    e = next(e for e in _entries(r) if e["result"] == "passed")
    other = next(x for x in _entries(r) if x["result"] != "passed" and _on_screen(findings, x["row"])
                 and findings[x["row"]]["nodes"] != findings[e["row"]]["nodes"])
    e["row"], other["row"] = other["row"], e["row"]
    before, after = _pages(passed), _pages(data)
    for k in before:
        if k != wf:
            assert after[k] == before[k]
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", after[wf]["steps"]["text"], re.DOTALL)
    hit = next(x for x in rows if "Passed on held-out runs" in x)
    assert " → ".join(findings[e["row"]]["nodes"]) in hit


REASONS = [
    ("failed", "mismatch_on_state_changing_step", "Failed on held-out runs",
     "{m} on a step that may change something. Not recommended to apply"),
    ("failed", "rate_below_bar", "Failed on held-out runs", "rate below the bar"),
    ("insufficient_evidence", "too_few_calls", "Not enough data", "too few calls"),
    ("insufficient_evidence", "too_few_held_out_runs", "Not enough data", "too few held-out runs"),
    ("insufficient_evidence", "lower_bound_below_bar", "Not enough data", "confidence below the bar"),
    ("insufficient_evidence", "template_slot", "Not enough data",
     "a later step uses a value that changes from run to run, which can’t be checked yet"),
    ("insufficient_evidence", "found_on_held_out_run", "Not enough data", "it was found on a run that is now held out"),
    ("insufficient_evidence", "side_effects_unknown", "Not enough data",
     "the step isn’t declared to have no side effects. If it doesn’t change anything, declare it read-only, or mark it has_side_effects: false"),
    ("not_checkable", "not replayable", "Not checked", "This kind of finding can’t be checked yet"),
    ("not_checkable", "not supported in this module", "Not checked", "This kind of finding can’t be checked yet"),
    ("not_checkable", "candidate_not_rebuilt", "Not checked", "This kind of finding can’t be checked yet"),
    ("not_checkable", "too_few_runs", "Not checked", "Too few runs in this workflow"),
    ("not_checkable", "none_held_out", "Not checked", "Too few runs in this workflow"),
]


@pytest.mark.parametrize("result,reason,head,line", REASONS, ids=[r[1] for r in REASONS])
def test_each_reason_is_said_in_words(passed, result, reason, head, line):
    # one real entry, its result and reason set to the case (the demo agents don't produce every reason)
    report = _only(passed, _workflow_with(passed, "passed"))
    e = next(e for e in _entries(report) if e["result"] == "passed")
    e["result"], e["reason"] = result, reason
    if result == "not_checkable":
        e["matched"] = e["mismatched"] = e["not_covered"] = None
    e["mismatched"] = 1 if reason == "mismatch_on_state_changing_step" else e["mismatched"]
    expect = line.format(m="1 mismatch")
    row = next(x for x in re.findall(r"<tr[^>]*>(.*?)</tr>", _pages(report)[""]["steps"]["text"], re.DOTALL)
               if " → ".join(e["nodes"]) in x and head in x)
    assert expect in _words(row).replace("'", "’")
    if reason == "mismatch_on_state_changing_step":
        e["mismatched"] = 3
        page = _pages(report)[""]["steps"]["text"]
        assert "3 mismatches on a step that may change something" in _words(page)


def test_opening_a_row_shows_the_counts_the_evidence_and_the_bar(passed):
    report = _only(passed, _workflow_with(passed, "passed"))
    e = next(e for e in _entries(report) if e["result"] == "passed")
    page = _pages(report)[""]["steps"]["text"]
    detail = next(d for d in re.findall(r"<details[^>]*>(.*?)</details>", page, re.DOTALL) if "Passed on" in d)
    words = _words(detail)
    for part in (f"Matched: {e['matched']}", f"Mismatched: {e['mismatched']}", f"Not covered: {e['not_covered']}",
                 f"Held-out runs: {e['held_out_runs']}", e["evidence"][1:], f"bar {e['bar']}"):
        assert part in words


# --- the summary strip ---------------------------------------------------------------------------------

def test_the_strip_counts_each_state_whenever_the_key_is_there(passed, pages):
    for wf, r in passed["reports"].items():
        strip = pages[wf]["checkStrip"]
        assert not strip["hidden"]
        n = {s: sum(1 for e in _entries(r) if e["result"] == s)
             for s in ("passed", "failed", "insufficient_evidence", "not_checkable")}
        words = _words(strip["text"])
        assert (f"{n['passed']} passed, {n['failed']} failed, {n['insufficient_evidence']} not enough data, "
                f"{n['not_checkable']} not checked") in words


def test_an_unknown_result_is_not_checked_in_the_strip_and_the_split(passed):
    # a counted finding with a saving, whose entry is one of the four known results other than not checked
    wf, e = next((wf, e) for wf, r in passed["reports"].items() for e in _entries(r)
                 if e["result"] != "not_checkable" and r["summary"]["findings"][e["row"]]["counted"]
                 and r["summary"]["findings"][e["row"]]["saving"] > 0)
    report = _only(passed, wf)
    entry = next(x for x in _entries(report) if x["row"] == e["row"])
    as_known = _pages(report)[""]
    entry["result"] = "not_checkable"
    as_not_checked = _pages(report)[""]
    entry["result"] = "retried"
    page = _pages(report)[""]
    n = {s: sum(1 for x in _entries(report) if x["result"] == s) for s in ("passed", "failed", "insufficient_evidence")}
    assert (f"{n['passed']} passed, {n['failed']} failed, {n['insufficient_evidence']} not enough data, "
            f"{len(_entries(report)) - sum(n.values())} not checked") in _words(page["checkStrip"]["text"])
    assert page["checkStrip"]["text"] == as_not_checked["checkStrip"]["text"]
    assert page["checkSplit"]["text"] == as_not_checked["checkSplit"]["text"]
    # its saving moved into "Not checked"
    saving = report["summary"]["findings"][e["row"]]["saving"]
    assert abs(_split(page)[3] - _split(as_known)[3] - saving) <= 0.02
    # a result that isn't text, even one that reads as a known one, is not checked too
    for odd in (["passed"], {"result": "failed"}, None):
        entry["result"] = odd
        page = _pages(report)[""]
        assert page["checkStrip"]["text"] == as_not_checked["checkStrip"]["text"]
        assert page["checkSplit"]["text"] == as_not_checked["checkSplit"]["text"]


# --- the next-step cards -------------------------------------------------------------------------------

def _replay_card(page: dict) -> str:
    cards = re.findall(r'<li class="card">(.*?)</li>\s*(?=<li class="card">|</ol>)', page["first"]["text"], re.DOTALL)
    return next(c for c in cards if "Skip the LLM" in c)


def test_a_replay_card_with_one_matching_entry_shows_the_badge(passed, pages):
    wf = next(wf for wf, r in passed["reports"].items() if any(n["step"] == "replay" for n in r["summary"]["next_steps"]))
    card = _replay_card(pages[wf])
    assert 'class="stepl">Held-out check<' in card and ">Replay<" not in card
    assert "Not enough data" in card and "too few calls" in card
    assert "Run the change against past calls" not in card


def test_a_replay_card_whose_match_is_not_unique_is_unchanged(passed):
    # two entries with the card's type, steps and slice (a real entry, copied under a second key)
    data = copy.deepcopy(passed)
    wf = next(wf for wf, r in data["reports"].items() if any(n["step"] == "replay" for n in r["summary"]["next_steps"]))
    r = data["reports"][wf]
    card = next(n for n in r["summary"]["next_steps"] if n["step"] == "replay")
    key, e = next((k, e) for k, e in r["holdout_replay"]["entries"].items()
                  if (e["type"], e["nodes"], e["where"]) == (card["type"], card["nodes"], card.get("where")))
    r["holdout_replay"]["entries"][key + "-copy"] = copy.deepcopy(e)
    today = _pages(_without_key(passed), [wf])[wf]
    assert _replay_card(_pages(data, [wf])[wf]) == _replay_card(today)


def _cards(page: dict) -> list[str]:
    return re.findall(r'<li class="card">(.*?)</li>\s*(?=<li class="card">|</ol>)', page["first"]["text"], re.DOTALL)


def _replay_workflow(data: dict) -> str:
    return next(wf for wf, r in data["reports"].items() if any(n["step"] == "replay" for n in r["summary"]["next_steps"]))


def test_on_a_card_with_two_options_only_the_matched_one_changes(passed, pages):
    # the real card holds a "Skip the LLM" replay option and an "Unstable result" option on the same step
    wf = _replay_workflow(passed)
    other = next(n for n in passed["reports"][wf]["summary"]["next_steps"]
                 if n["step"] != "replay" and n["nodes"] == next(
                     x for x in passed["reports"][wf]["summary"]["next_steps"] if x["step"] == "replay")["nodes"])
    card = _replay_card(pages[wf])
    assert html.escape(other["do"]) in card  # its own advice, as the page escapes it
    assert card.count('class="do check"') == 1


def test_the_label_changes_only_when_the_lead_option_matched(passed):
    # the same real card with its options the other way round: the lead is no longer the replay, so the label
    # stays the lead's, while the replay option still shows its badge
    data = copy.deepcopy(passed)
    wf = _replay_workflow(data)
    steps = data["reports"][wf]["summary"]["next_steps"]
    i = next(i for i, n in enumerate(steps) if n["step"] == "replay")
    j = next(j for j, n in enumerate(steps) if j != i and n["nodes"] == steps[i]["nodes"])
    steps[i], steps[j] = steps[j], steps[i]
    card = _replay_card(_pages(data, [wf])[wf])
    assert "Held-out check" not in card and re.search(rf'class="stepl( invest)?">{steps[i]["step"].capitalize()}<', card)
    assert card.count('class="do check"') == 1 and "too few calls" in card


def test_cards_without_a_replay_option_are_unchanged_with_the_key(passed, pages):
    # turns cards, review, declare and investigate cards draw the same with or without the check
    bare = _pages(_without_key(passed))
    seen = 0
    for wf in passed["reports"]:
        now, before = _cards(pages[wf]), _cards(bare[wf])
        assert len(now) == len(before)
        for a, b in zip(now, before, strict=True):
            if "class=\"do check\"" not in a:
                assert a == b
                seen += 1
    assert seen and any("LLM turn" in c for wf in passed["reports"] for c in _cards(pages[wf]))


def test_the_badge_leaves_the_not_covered_count_to_the_detail(pages):
    summaries = [x for k, p in pages.items() if k
                 for x in re.findall(r"<summary>(.*?)</summary>", p["steps"]["text"], re.DOTALL)]
    assert summaries and not any("covered" in _words(x).lower() for x in summaries)


# --- the page notes ------------------------------------------------------------------------------------

def test_with_the_key_the_notes_say_where_the_check_ran(passed, pages):
    for p in pages.values():
        key = _words(p["moneyKey"]["text"])
        assert "not replayed on your own systems; findings are checked on held-out runs where the badge shows" in key
        assert "not yet replayed against past calls" not in key
        assert SKIP_NOTE in key
    note = pages[""]["svNote"]["text"]
    assert "Nothing has been replayed on your own systems; findings are checked on held-out runs where the badge shows." in note
    assert "nothing has been replayed yet" not in note


def test_the_overview_notes_change_when_any_one_report_has_the_key(passed):
    data = _without_key(passed)
    wf = next(iter(data["reports"]))
    data["reports"][wf]["holdout_replay"] = copy.deepcopy(passed["reports"][wf]["holdout_replay"])
    page = _pages(data, [None])[""]
    assert "where the badge shows" in page["moneyKey"]["text"] and "where the badge shows" in page["svNote"]["text"]


def test_the_skip_the_llm_sentence_shows_with_and_without_the_key(passed, pages):
    bare = _pages(_without_key(passed))
    for p in (pages, bare):
        for k in p:
            assert SKIP_NOTE in p[k]["moneyKey"]["text"]
    for k in bare:
        assert "not yet replayed against past calls" in bare[k]["moneyKey"]["text"]
    assert "nothing has been replayed yet" in bare[""]["svNote"]["text"]


# --- the savings split ---------------------------------------------------------------------------------

PARTS = ("Savings with held-out evidence", "Failed on held-out runs", "Not enough data", "Not checked")


def _split(page: dict) -> list[float]:
    words = _words(re.sub(r' <span class="mkind"[^>]*>\w+</span>', "", page["checkSplit"]["text"]))
    return [_cents(re.search(rf"{part}: (\$[0-9.,]+)", words).group(1))[0] for part in PARTS]


def _headline(page: dict) -> float:
    text = _words(re.sub(r' <span class="mkind"[^>]*>\w+</span>', "", page["head"]["text"] + " " + page["sub"]["text"]))
    return _cents(text)[0]


@pytest.mark.parametrize("fixture", ["passed", "failed"])
def test_the_split_sums_to_the_headline(fixture, request):
    data = request.getfixturevalue(fixture)
    page = _pages(data)
    for wf, r in data["reports"].items():
        p = page[wf]
        if not r["summary"]["replaceable"]["cost"]:
            assert p["checkSplit"]["hidden"]
            continue
        parts = _split(p)
        assert round(sum(parts), 3) == _headline(p)
        byresult = dict.fromkeys(("passed", "failed", "insufficient_evidence", "not_checkable"), 0.0)
        rows = {e["row"]: e["result"] for e in _entries(r)}
        for i, f in enumerate(r["summary"]["findings"]):
            if f["counted"]:
                byresult[rows.get(i, "not_checkable")] += f["saving"]
        unit = 0.001 if _headline(p) < 1 else 0.01
        assert all(abs(a - b) <= unit for a, b in zip(parts, byresult.values(), strict=True))


@pytest.mark.parametrize("cost", [1.045, 0.0125, 12.345, 100.005])
def test_the_split_sums_to_the_headline_on_a_half_cent(passed, cost):
    # the headline is printed with toFixed; the parts are rounded to the same figure, half cents included
    report = _only(passed, _workflow_with(passed, "passed"))
    counted = [f for f in report["summary"]["findings"] if f["counted"]]
    for f, share_of in zip(counted, (0.5, 0.3, 0.2), strict=False):
        f["saving"] = cost * share_of
    for f in counted[3:]:
        f["saving"] = 0
    report["summary"]["replaceable"]["cost"] = sum(f["saving"] for f in counted)
    p = _pages(report)[""]
    assert round(sum(_split(p)), 4) == _headline(p)


def test_a_failed_finding_stays_in_the_headline(failed):
    wf = next(wf for wf, r in failed["reports"].items()
              if any(e["result"] == "failed" and r["summary"]["findings"][e["row"]]["counted"] for e in _entries(r)))
    p = _pages(failed, [wf])[wf]
    assert _headline(p) == _headline(_pages(_without_key(failed), [wf])[wf])
    assert _split(p)[1] > 0
    assert "still in the total" in p["checkSplit"]["text"]


def test_the_overview_total_has_no_split(passed, pages):
    assert "checkSplit" not in pages[""] or pages[""]["checkSplit"]["hidden"]
    assert "Savings with held-out evidence" not in json.dumps(pages[""])


# --- a report opened on this machine -------------------------------------------------------------------

def test_a_report_opened_on_this_machine_draws_the_check_without_the_input_slice(passed, pages):
    # profiler-client open writes only what the page draws: each entry, but never its input slice (`where`), as
    # for next steps. The badges, the strip, the split and the notes are the same as in the web app.
    page = view(passed)
    for r in page["reports"].values():
        entries = r["holdout_replay"]["entries"]
        assert isinstance(entries, dict) and entries
        assert all("where" not in e for e in entries.values())
        assert all("where" not in n for n in r["summary"]["next_steps"])
    local, bare = _pages(page), _pages(_without_key(passed))
    for k, p in pages.items():
        for slot in ("checkStrip", "checkSplit", "moneyKey"):
            assert local[k].get(slot) == p.get(slot), (k, slot)
        if k:  # each workflow's own report; the overview has no findings table
            assert re.findall(r"<details.*?</details>", local[k]["steps"]["text"], re.DOTALL) == \
                re.findall(r"<details.*?</details>", p["steps"]["text"], re.DOTALL)
    # with no slice, a "Skip the LLM" card matches both slices of its step: it is left as it is, never given
    # the other slice's badge
    wf = next(wf for wf, r in passed["reports"].items() if any(n["step"] == "replay" for n in r["summary"]["next_steps"]))
    assert _replay_card(local[wf]) == _replay_card(bare[wf]) != _replay_card(pages[wf])
    assert all("holdout_replay" not in r for r in view(_without_key(passed))["reports"].values())


# --- a report without the key is unchanged -------------------------------------------------------------

def _today() -> dict:
    with gzip.open(DATA / "today.json.gz", "rt", encoding="utf-8") as f:
        return json.load(f)


# an action of several findings now gives the calls behind its whole saving, where it quoted one finding's count:
# {(card, the sentence before): the sentence now}; a card of one finding keeps its sentence
GROUPED_WHY = {
    "passed": {(1, "168 calls in the slice; p=2.5e-24."): "337 calls in 2 findings, 168 to 169 in each.",
               (2, "Same choice in all 664 calls."): "Same choice every time: 1,992 calls in 3 findings, 664 in each."},
    "failed-counted": {(1, "76 calls in the slice; p=2.7e-12."): "149 calls in 2 findings, 73 to 76 in each.",
                       (2, "Same choice in all 331 calls."): "Same choice every time: 993 calls in 3 findings, 331 in each."},
    "savings-overview": {(1, "Same choice in all 57 calls."): "Same choice every time: 171 calls in 3 findings, 57 in each."},
}


# the tabbed layout's own slots, which no page had before, and the two it removed
NEW_LAYOUT = {"svSays", "svSaysSec", "wfPick", "wfPickWrap", "wfOne", "wfNote", "wfReport", "wfTabs", "viewWorkflows", "viewCalc", "capTop",
              "svFacts", "svMissing", "svCounted", "svHeldTop", "svAll", "svCalc", "svPrice", "viewSavings", "stepsWhy", "savesWhy", "onlySaves",
              "svHeat", "wfPickRow"}
REMOVED = {"workflows", "back", "all", "allSection"}  # each finding is now in the steps table (checked below)
# the savings tab's rewording: slots it dropped, and slots that say it in other words but with the same money figures
SAVINGS_REMOVED = {"svActionsNote", "svAlso", "totals", "risks"}
SAVINGS_REWORDED = {"svLegend"}
LEAD = "went to calls a rule, a script or a cache could replace"
FIGURES = re.compile(r"\$[\d,]+(?:\.\d+)?")
# the size at each assumed value of a call: a table, now one sentence where the size never moves
CAP_STEADY = re.compile(r"<p><b>(\d+ calls?) holds whether a call is worth 1\.5× or 5× what it costs you\.</b> Only if a call is worth no "
                        r"more than its cost is there no reason to pay for capacity\.</p>\n    ")
CAP_TABLE_WAS = """
    <p class="why">The value of a used call can’t be seen in traces, so here is how the size moves with it.</p>
      <table class="tbl"><thead><tr><th>If a used call is worth</th><th class="num">Size for</th></tr></thead><tbody><tr><td>1× its cost</td><td class="num" data-label="Size for">None, not worth providing</td></tr><tr><td>1.5× to 5× its cost</td><td class="num" data-label="Size for">{}</td></tr></tbody></table>"""
CAP_NOTE = "It doesn’t change any finding or saving in this report."
CAP_NOTE_WAS = "It doesn’t change any finding or the saving above."


TRY_IN_LIST = "The changes to try are under “Costs and findings”, each under its step."
TRY_IN_TABLE = re.compile(r"There (?:is 1 change|are [\d,]+ changes) to try, on the rows marked <strong>Try:</strong> in the table below\.")


def _money_rows(table: str) -> list[tuple]:
    """Each line of the steps table without its findings: every cell but Repeats and Can save as it is, and of Repeats
    only the repeated calls and their cost."""
    rows = []
    table = re.sub(r'<tr (?:data-row="\d+" )?class="(?:try"|finding).*?</tr>', "", table, flags=re.DOTALL)
    table = re.sub(r'<th class="num">Can save</th>|<td class="num"(?: data-label="Can save")?>(?:(?:<b>[^<]*</b>|—)<button.*?</button>)?</td>', "", table)
    for row in re.findall(r"<tr.*?</tr>", re.sub(r'colspan="\d"', "colspan", table), re.DOTALL):
        head, _, cell = row.replace('class="has-try"', 'class=""').partition('<td data-label="Repeats">')
        rows.append((re.sub(r"\s+", " ", head), re.findall(r'<div class="find">([\d,]+ of [\d,]+ calls?.*?)</div>', cell, re.DOTALL)))
    return rows


def _node(row: tuple) -> str:
    return re.search(r'data-node="([^"]+)"', row[0])[1]


def _rows_with_findings(table: str) -> list[tuple]:
    return [(r,) for r in re.findall(r"<tr[^>]*data-node=.*?</tr>", table, re.DOTALL) if "data-finds" in r]


def _less(row: tuple, n: int) -> tuple:
    """The line of the steps with no cost, counting the ``n`` steps that are rows now."""
    return (re.sub(r"(<td colspan>)(\d+)( more step)", lambda m: f"{m[1]}{int(m[2]) + n}{m[3]}", row[0]), row[1])


def _said(table: str) -> list[list[str]]:
    """What each finding's row says, in either table: its change, its steps, its evidence, why it is held, its risk and
    its saving. Rows a line hid ("+3 smaller findings") are not in the older table."""
    rows = re.findall(r"<tr[^>]*>(?:(?!</tr>).)*?<b>(?:(?!</tr>).)*</tr>", table, re.DOTALL)
    return sorted(sorted(x for x in (t.strip() for t in re.split(r"<[^>]+>", r)) if x) for r in rows)


@pytest.mark.parametrize("name", ["passed", "failed-counted", "savings-overview"])
def test_without_the_key_every_page_is_as_today_but_the_skip_the_llm_sentence(name):
    path = SAVINGS if name == "savings-overview" else DATA / f"{name}.json.gz"
    now = _pages(_without_key(_load(path)))
    today = _today()[name]
    assert now.keys() == today.keys()
    for page, slots in now.items():
        # the tabbed layout (issue #39): a workflow is drawn in the overview's Workflows tab, so its page also holds
        # the overview's slots (checked under page "") and the tab's own; the workflow table and the back button are gone
        assert today[page].keys() - REMOVED - (set() if page else SAVINGS_REMOVED) <= slots.keys()
        for slot, got in slots.items():
            if slot in NEW_LAYOUT or slot.startswith("nest-") or (page and slot in now[""] and slot not in today[page]):
                continue
            # an Investigate card's label has a class of its own since, for its colour
            got = {**got, "text": got["text"].replace('class="stepl invest">Investigate<', 'class="stepl">Investigate<')}
            if slot == "capBody":
                got = {**got, "text": got["text"].replace(f"{CAP_NOTE}</p>", f"{CAP_NOTE_WAS}</p>\n    ")}  # and a blank line
                if got["text"]:
                    text, n = CAP_STEADY.subn(lambda m: CAP_TABLE_WAS.format(m[1]).lstrip("\n "), got["text"])
                    assert n == 1, page
                    got = {**got, "text": text}
            if slot == "steps":  # the findings are in this table now, each under its step. The steps, their cost, their
                # answer and what their repeated calls cost are as they were
                assert got["hidden"] == today[page][slot]["hidden"]
                rows, before = _money_rows(got["text"]), _money_rows(today[page][slot]["text"])
                # a step with no cost but with a finding was folded away; now it is a row, and the line says one step less
                added = [r for r in rows if r not in before and "none recorded" in r[0]]
                assert all(_node(r) in {_node(x) for x in _rows_with_findings(got["text"])} for r in added)
                assert [_less(r, len(added)) for r in rows if r not in added] == before, page
                found = _said("".join(re.findall(r'<tr class="finding.*?</tr>', got["text"], re.DOTALL)))
                was = _said(today[page].get("all", {"text": ""})["text"])
                assert all(f in found for f in was), page  # word for word; the older table left some behind a line
                continue
            if slot == "says":  # the changes to try are pointed at where they are now
                was = today[page][slot]
                assert got == {**was, "text": TRY_IN_TABLE.sub(TRY_IN_LIST, was["text"])}, page
                continue
            if slot == "legend":  # new on every page since: what a run, a call and a cost are, exactly this
                # (on the savings tab its heading is the line that opens it)
                assert got == {"text": LEGEND if page else LEGEND[LEGEND.index("<ul>"):], "hidden": False}, page
                continue
            if not page and slot in SAVINGS_REWORDED:
                was = today[page][slot]
                assert got["hidden"] == was["hidden"]
                assert FIGURES.findall(got["text"]) == [f for f in FIGURES.findall(was["text"]) if f != "$0"], slot
                continue
            if not page and slot == "svBig":  # the saving is a share of the spend; both amounts moved under the bar
                was = today[page][slot]
                assert FIGURES.findall(slots["svFacts"]["text"])[:2] == FIGURES.findall(was["text"]) and got["hidden"] == was["hidden"]
                continue
            if not page and slot == "svLead":  # the share moved up to the headline
                was = today[page][slot]
                assert LEAD in got["text"] and LEAD in was["text"] and got["hidden"] == was["hidden"]
                assert re.search(r"<b>(\S+%)</b>", was["text"])[1] in slots["svBig"]["text"]
                continue
            if not page and slot == "svStack":  # the same widths, then the rest of the spend
                was = today[page][slot]
                assert got["text"].startswith(was["text"]) and got["hidden"] == was["hidden"]
                assert got["text"].removeprefix(was["text"]).count("<i ") == 1
                continue
            if not page and slot == "svInvestigate":  # the same count, now said also when there's none
                was = today[page][slot]
                count = re.search(r"\d+ findings?", was["text"])
                assert count[0] in got["text"] if count else got["text"].startswith("Nothing to investigate")
                continue
            if slot == "moneyKey":  # now a list: each kind, then the Skip the LLM sentence, as their own items
                assert got["text"].count(f"<li>{SKIP_NOTE}</li>") == 1
                text = got["text"].replace(f"<li>{SKIP_NOTE}</li>", "").removeprefix("<ul>").removesuffix("</ul>")
                got = {**got, "text": " ".join(i.removesuffix("</li>") for i in text.split("<li>") if i)}
            # a slot the page didn't fill before (the check's strip and split) stays empty and hidden
            want = today[page].get(slot, {"text": "", "hidden": True})
            if (page, slot) == ("", "svActions"):
                cards = want["text"].split("<li class=")
                for (n, was), is_now in GROUPED_WHY[name].items():
                    assert cards[n].count(was) == 1
                    cards[n] = cards[n].replace(was, is_now)
                # laid out as cards of equal size: the same actions in the same order, each with the same title,
                # saving, risk, steps, place and reason
                new = got["text"].split("<li class=")
                assert len(new) == len(cards) and got["hidden"] == want["hidden"]
                for was, is_now in zip(cards[1:], new[1:]):
                    assert f'<p class="fig">Saves {re.search(r"<b>([^<]+)</b><span>", was)[1]}</p>' in is_now
                    for part in (r"<h4>.*?</h4>", r'<span class="pill.*?</span>', r"<ol>.*?</ol>"):
                        assert re.search(part, was)[0] in is_now
                    assert re.search(r'<p class="where">.*? · (.*?)</p>', was)[1] in is_now
                    why = re.search(r'<p class="why">.*?</span> (.*?)</p>', was, re.DOTALL)[1]
                    assert f"Why: {why[0].lower()}{why[1:]}</p>" in is_now
                continue
            assert got == want, (page, slot)
