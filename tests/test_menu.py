"""The side menu stays open beside the page until the reader closes it, run in Node with a stand-in for the page."""
import json
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parent.parent / "src" / "profiler_client" / "static" / "page.js"

# page.js with a window of a given width, what the browser has stored (null: no storage) and a report of three parts.
# Each step is a click or key; the answer is what the page looks like after the start and after each step
HARNESS = """
const [js, wide, stored, steps, fails] = JSON.parse(process.argv[1]);
const target = () => ({ on: {}, addEventListener(t, f) { (this.on[t] ||= []).push(f); }, fire(t, e = {}) { (this.on[t] || []).forEach(f => f(e)); } });
const classes = new Set(), byId = {};
let rows = [], active = null;
const el = id => byId[id] ||= { ...target(), id, dataset: {}, style: {}, setAttribute() {}, append() {}, offsetWidth: 290,
  focus() { active = this; }, contains: x => rows.includes(x), querySelectorAll: () => rows,
  set innerHTML(html) {  // the parts: new buttons, so a focused one is gone
    if (rows.includes(active)) active = null;
    rows = [...html.matchAll(/data-part="(\\w+)"(?: data-sub="(\\w+)")?( aria-current)?/g)].map(([, part, sub, current]) => {
      const b = { dataset: sub ? { part, sub } : { part }, current: !!current, focus() { active = b; }, closest: () => b };
      return b;
    });
  } };
const doc = { ...target(), getElementById: el, querySelectorAll: () => [], documentElement: { style: { setProperty() {} },
  classList: { toggle: (c, on) => on ? classes.add(c) : classes.delete(c), contains: c => classes.has(c), add() {}, remove() {} } },
  get activeElement() { return active; } };
const media = { ...target(), matches: wide }, store = new Map(Object.entries(stored || {}));
const no = () => { throw new Error('no storage'); };
Object.assign(globalThis, { document: doc, window: {}, innerWidth: 1280, addEventListener() {}, scrollTo() {}, matchMedia: () => media,
  OpenlyTheme: { toggle() {} }, history: { state: null, pushState() {}, replaceState() {} } });
Object.defineProperty(globalThis, 'localStorage', { value: stored === null ? { getItem: no, setItem: no, removeItem: no }
  : { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: k => store.delete(k) } });
globalThis.ProfilerReport = { render(root, data, { onNav }) {
  if (fails) { onNav([{ id: 'savings', label: 'Savings', selected: true }]); throw new RangeError('<img src=x>'); }  // partly drawn
  const go = (part, sub) => onNav([{ id: 'savings', label: 'Savings', selected: part === 'savings' },
    { id: 'workflows', label: 'Workflows', selected: part === 'workflows',
      parts: ['first', 'map'].map(id => ({ id, label: id, selected: part === 'workflows' && id === sub })) }]);
  go('savings');
  return { go };
} };
(0, eval)(require('fs').readFileSync(js, 'utf8'));
const sheet = { innerHTML: '', querySelector: () => ({ selectedIndex: 0, options: [] }) };
window.OpenlyPage.report(sheet, {}, {});
const key = d => d && [d.part, d.sub].filter(Boolean).join('/');
const look = () => ({ open: classes.has('menu-open'), stored: Object.fromEntries(store), focus: active && (active.id || key(active.dataset)),
  current: key(rows.find(r => r.current)?.dataset), rows: rows.length, sheet: sheet.innerHTML });
const DO = {
  button: () => el('menuBtn').fire('click'), shade: () => el('menuShade').fire('click'), escape: () => doc.fire('keydown', { key: 'Escape' }),
  choice: () => window.OpenlyPage.close(), narrow: () => { media.matches = false; media.fire('change'); }, widen: () => { media.matches = true; media.fire('change'); },
};
const out = [look()];
for (const s of steps) {
  if (DO[s]) DO[s](); else { const b = rows.find(r => key(r.dataset) === s); b.focus(); el('parts').fire('click', { target: b }); }
  out.push(look());
}
console.log(JSON.stringify(out));
"""


def _menu(*steps: str, wide: bool = True, stored: dict | None = {},  # noqa: B006 (read only)
          fails: bool = False) -> list[dict]:
    out = subprocess.run(["node", "-e", HARNESS, json.dumps([str(JS), wide, stored, steps, fails])], capture_output=True, text=True,
                         check=True, encoding="utf-8")
    return json.loads(out.stdout)


def _open(looks: list[dict]) -> list[bool]:
    return [look["open"] for look in looks]


def test_choosing_a_part_leaves_the_menu_open_with_that_part_marked_and_focused():
    looks = _menu("workflows/map", "savings", "workflows/first")
    assert _open(looks) == [True] * 4
    assert [look["current"] for look in looks[1:]] == ["workflows/map", "savings", "workflows/first"]
    assert [look["focus"] for look in looks[1:]] == ["workflows/map", "savings", "workflows/first"]
    assert looks[-1]["stored"] == {}


def test_print_and_new_report_leave_it_open_too():
    assert _open(_menu("choice")) == [True, True]


@pytest.mark.parametrize("how", ["button", "escape"])
def test_closed_by_the_reader_it_stays_closed_and_the_next_page_starts_closed(how):
    looks = _menu(how, "workflows/map", "choice")
    assert _open(looks) == [True, False, False, False]
    assert looks[-1]["stored"] == {"openly7-menu": "closed"}
    assert _open(_menu("workflows/map", stored=looks[-1]["stored"])) == [False, False]


def test_opened_again_the_next_page_starts_open():
    looks = _menu("button", stored={"openly7-menu": "closed"})
    assert _open(looks) == [False, True] and looks[-1]["stored"] == {}


def test_without_storage_the_choice_lasts_while_the_page_is_open():
    assert _open(_menu("button", "savings", "narrow", "widen", stored=None)) == [True, False, False, False, False]


def test_over_the_page_a_choice_closes_it_and_nothing_is_remembered():
    for how in ("savings", "choice", "shade", "escape", "button"):
        looks = _menu("button", how, wide=False)
        assert _open(looks) == [False, True, False], how
        assert looks[-1]["stored"] == {}, how


def test_a_window_made_narrow_is_not_covered_and_made_wide_gets_the_menu_back():
    assert _open(_menu("narrow", "widen")) == [True, False, True]


def test_a_report_that_cannot_be_drawn_says_so_and_the_page_goes_on():
    first, after = _menu("choice", fails=True)
    assert "This report couldn’t be shown." in first["sheet"] and "It doesn’t mean there are no findings" in first["sheet"]
    assert "RangeError: &lt;img src=x&gt;" in first["sheet"] and "<img" not in first["sheet"]
    assert first["rows"] == 0  # no parts to open
    assert after["open"]  # the page's own buttons still work
    assert _menu()[0]["sheet"] == ""
