/* The AI Agent Profiler report: one renderer for the web view and for `profiler-client open`.
 *
 * ProfilerReport.render(root, data, { name, meta, declareReadOnly }) draws a report JSON into `root` (an element with
 * class "sheet"); `meta` is a list of short lines for under the title. It reads nothing but `data`,
 * makes no request, and writes only inside `root`. The host page adds its own buttons to `.tools`.
 *
 * A dataset overview (`data.overview` with `data.reports`, one report per workflow) draws a list of the
 * workflows first; a row opens that workflow's report from `data.reports` and a back button returns.
 * The host's buttons in `.tools`, and anything it appended to `root`, move along. render returns { show(workflow), overview() } to switch by code.
 *
 * A host with a menu of its own passes `onNav`: an overview then draws no tabs, only the open part's name, and calls
 * onNav(parts) at every change with [{ id, label, selected, parts? }] in order (the Workflows part has `parts` of its
 * own). render's go(id, part) opens one. A report with no overview has no parts: onNav gets [].
 *
 * The screens `data.new_screens` turns on (see "The screens under Agent flow"): Flow with numbers on its paths and one agent
 * at a time, Conversations and Expensive runs, and the colours that go with them. Without it the report is as it was.
 *
 * Themes: static/theme.css holds one set of variables per theme, picked by data-theme on <html>; static/theme.js sets it
 * and makes the toggle. This file stores nothing.
 */
(function () {
'use strict';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// dollars with a fixed number of decimals and a comma between thousands: $61,815.27
const dollars = (v, places = 2) => `$${v.toFixed(places).replace(/\B(?=(\d{3})+\.)/g, ',')}`;
const money = v => v == null ? '—' : v === 0 ? '$0' : dollars(v, v < 1 ? 3 : 2);
// a step's or an agent's cost: a trace gives tool calls no cost, so none recorded is a dash, not $0
const spend = v => v ? money(v) : '—';
const count = n => Number(n || 0).toLocaleString();
const plural = (n, word) => `${count(n)} ${word}${n === 1 ? '' : 's'}`;
// a token count, short: 950, 12K, 1.2M, 3.4B
// a token count in short form: 1.2M, 80K; a count that rounds up to 1000 of a unit takes the next one (999,999 is 1M)
const tokens = n => {
  n = Number(n || 0);
  const units = [[1e9, 'B'], [1e6, 'M'], [1e3, 'K']];
  for (const [i, [d, u]] of units.entries()) {
    if (n < d) continue;
    const v = +(n / d).toFixed(n < 10 * d ? 1 : 0);
    if (v >= 1000 && i > 0) return `${+(n / units[i - 1][0]).toFixed(1)}${units[i - 1][1]}`;
    return `${v}${u}`;
  }
  return String(n);
};
// what the report's units mean, near the top of every page
const LEGEND_ITEMS = [
  ['Run', 'one end-to-end pass of a workflow, from its first call to its last.'],
  ['Call', 'one request inside a run, to a model (LLM call) or to a tool (tool call). Models are billed by tokens.'],
  ['Cost', 'as recorded in the trace, or tokens × your price where the trace records none.'],
];
const LEGEND_LIST = `<ul>${LEGEND_ITEMS.map(([k, v]) => `<li><b>${k}</b>: ${v}</li>`).join('')}</ul>`;
const LEGEND = `<b>How to read the numbers</b>${LEGEND_LIST}`;
// every percent on the page: part of whole, rounded, with anything above 0 and under 1% as "<1%"
const share = (part, whole) => { if (!whole) return ''; const p = 100 * part / whole; return p > 0 && p < 1 ? '<1%' : `${Math.round(p)}%`; };

const KIND = {
  CACHE_RESULT: 'Same call, same input, same result',
  EXTRACT_DETERMINISTIC_SUBSTEP: 'Same steps in the same order',
  CONDITIONAL_LLM_BYPASS: 'An LLM choice that never changes',
  PARTIAL_LLM_BYPASS: 'An LLM choice that mostly stays the same',
  REVIEW_HIDDEN_STATE: 'Same request, different results',
  CROSS_AGENT_DUPLICATE: 'Same call by more than one agent in a run',
};
// "Do these first": a finding's plain title, and what the next step is called
const TITLE = {
  CACHE_RESULT: 'Reuse a repeated result',
  CONDITIONAL_LLM_BYPASS: 'Replace an LLM decision with a rule',
  PARTIAL_LLM_BYPASS: 'Needs review: a rule for most calls',
  EXTRACT_DETERMINISTIC_SUBSTEP: 'Script a fixed sequence',
  DETERMINISTIC_REGION: 'Skip the LLM for one slice of inputs',
  REVIEW_HIDDEN_STATE: 'Unstable result: find the cause',
  CROSS_AGENT_DUPLICATE: 'Fetch once, share between agents',
};
const STEP = { replay: 'Replay', review: 'Review', declare: 'Declare', investigate: 'Investigate' };
const EVIDENCE = {
  CACHE_RESULT: n => `${plural(n, 'call')} had the same input and gave the same result.`,
  CONDITIONAL_LLM_BYPASS: n => `The LLM made the same choice in all ${plural(n, 'call')}.`,
  // a choice the model makes most of the time: a rule handles those calls, the model the rest
  PARTIAL_LLM_BYPASS: (n, o) => `A rule handles ${o.consistency == null ? 'most' : share(o.consistency, 1)} of ${plural(n, 'call')}, the rest falls back to the model.` +
    (o.covered_cost ? ` The calls the rule handles cost ${money(o.covered_cost)}.` : ''),
  EXTRACT_DETERMINISTIC_SUBSTEP: n => `These steps ran in this order ${plural(n, 'time')}.`,
  DETERMINISTIC_REGION: n => `${plural(n, 'call')} fall in this slice of inputs.`,
  REVIEW_HIDDEN_STATE: n => `Across ${plural(n, 'call')}, the same request gave different results.`,
  CROSS_AGENT_DUPLICATE: n => `In ${plural(n, 'run')}, more than one agent made this call with the same input and got the same result.`,
};
// a decision that follows from its input: one lookup, from each input it has seen 10+ times to its choice
const lookupInputs = o => o.type === 'CONDITIONAL_LLM_BYPASS' ? (o.by_input ? o.by_input.filter(b => b.confirmed).length : o.lookup_entries || 0) : 0;
const title = o => lookupInputs(o) ? 'Replace an LLM decision with a lookup' : TITLE[o.type] || o.type;
const evidenceOf = o => lookupInputs(o)
  ? `${plural(lookupInputs(o), 'different input')}, each always given the same choice, across ${plural(o.observations, 'call')}.`
  : (EVIDENCE[o.type] || (k => plural(k, 'call') + ' seen.'))(o.observations, o);
// what the map marks on a step a finding is about: each has its own words, never colour alone
const MARK = {
  unstable: { badge: 'unstable result', legend: 'the same request gave different results' },
  replace: { badge: 'rule or script', legend: 'LLM call a rule or script could replace' },
  review: { badge: 'needs review', legend: 'LLM call a rule could handle most of the time' },
  repeats: { badge: 'repeats', legend: 'tool call that repeats with the same input and result' },
  shared: { badge: 'shared', legend: 'tool call more than one agent makes in a run, with the same input and result' },
};
// the agents a finding says repeat a call between them within a run
const sharedBy = o => o.type === 'CROSS_AGENT_DUPLICATE' ? o.agents || [] : o.between_agents?.agents || [];
const LLM_AFTER = 'llm_call ← ';
// the map steps a finding is about; scripting a sequence removes the LLM calls that chose its next steps;
// a next step about an agent's unnamed LLM turns (``turns``) is about all of them
const findingNodes = o => o.turns ? o.turns.map(t => t.title) : o.type === 'EXTRACT_DETERMINISTIC_SUBSTEP'
  ? [...(o.nodes || []), ...(o.nodes || []).slice(0, -1).map(n => LLM_AFTER + n)] : (o.nodes || []);
// a finding's row in the steps table: the step it's listed under
const rowOf = o => (o.nodes || [o.title])[0];
// a map box's step: its id, or for a step more than one agent uses, the `step` its per-agent box names
const stepOf = n => n.step ?? n.id;
function marksOf(data, byId) {
  const marks = new Map();
  const boxes = new Map();  // step -> its boxes, one per agent that uses it
  for (const n of byId.values()) boxes.set(stepOf(n), [...(boxes.get(stepOf(n)) || []), n]);
  const add = (step, kind, o, only) => {
    for (const n of boxes.get(step) || []) {
      if (only && n.kind !== only || o.identity?.agent && n.step && n.agent !== o.identity.agent) continue;
      const m = marks.get(n.id) || { kinds: new Set(), rows: new Set([step]) };
      m.kinds.add(kind);
      m.rows.add(rowOf(o));
      marks.set(n.id, m);
    }
  };
  for (const o of [...(data.summary?.opportunities || []), ...(data.summary?.next_steps || [])]) {
    const nodes = o.nodes || [];
    if (o.type === 'REVIEW_HIDDEN_STATE') nodes.forEach(id => add(id, 'unstable', o));
    else if (o.type === 'CACHE_RESULT') nodes.forEach(id => add(id, 'repeats', o, 'step'));
    else if (o.type === 'CROSS_AGENT_DUPLICATE') { /* marked below, on every agent's copy */ }
    else if (o.type === 'EXTRACT_DETERMINISTIC_SUBSTEP') nodes.slice(0, -1).forEach(id => add(LLM_AFTER + id, 'replace', o));
    else if (o.type === 'PARTIAL_LLM_BYPASS') nodes.forEach(id => add(id, 'review', o, 'llm_call'));
    else nodes.forEach(id => add(id, 'replace', o, 'llm_call'));  // a rule, or a rule for one slice
    const agents = sharedBy(o);
    for (const step of agents.length ? nodes : []) {
      const copies = (boxes.get(step) || []).filter(n => n.kind === 'step' && (!n.step || agents.includes(n.agent)));
      for (const n of copies) {
        const m = marks.get(n.id) || { kinds: new Set(), rows: new Set([step]) };
        m.kinds.add('shared');
        m.peers = new Set([...(m.peers || []), ...copies.map(c => c.id)]);
        marks.set(n.id, m);
      }
    }
  }
  return marks;
}

// why the report can't tell whether a step's calls repeat
const UNSURE = {
  different: { cell: 'None', note: 'every call had a different input' },
  unrecorded: { cell: 'Can’t compare', note: 'what it saw isn’t recorded' },
  few: { cell: 'Can’t tell yet', note: '' },
};
const unsure = s => {
  const ev = s.evidence || {};
  if (s.classification !== 'INSUFFICIENT_EVIDENCE') return null;
  if (ev.repeated_inputs && !ev.determinism_confidence) return 'unrecorded';  // no repeat counted: none was recorded in full
  if (ev.occurrences > 1 && ev.unique_inputs === ev.occurrences) return 'different';
  return 'few';
};
const unsureTry = s => unsure(s) === 'unrecorded'
  ? 'The trace doesn’t record all of what this step saw, so calls that look the same can’t be compared.' +
    (String(s.node).startsWith('llm_call') ? ' Prepare the dataset with <code>profiler-client prepare --llm-fingerprint</code> to include a fingerprint of what each LLM call read (no text is sent).' : '')
  : `Only ${count(s.evidence?.repeated_observations || 0)} of its ${plural(s.occurrences, 'call')} had an input seen on another call. ` +
    'Send more runs of this workflow, so the same inputs come up again and the report can tell whether this step repeats.';

// every pseudonym (h:…) in a name or a sentence shows as its first 7 characters; the whole text is in the tooltip
const HASH = /h:([0-9a-f]{7})[0-9a-f]{8,}/g;  // global: used only with .replace, which ignores lastIndex
const HAS_HASH = /h:[0-9a-f]{15,}/;  // non-global: safe for .test (no lastIndex state to leak between calls)
// a whole pseudonym ("h:" and a sha256): one pattern for the step usage and for restoreNames
const PSEUDONYM_TEXT = 'h:[0-9a-f]{64}';
const IS_PSEUDONYM = new RegExp(`^${PSEUDONYM_TEXT}$`);
// a hosted multi-agent report names its agents and their decisions "Agent 3", "After Agent 1": set per report
let DISPLAY = new Map();
// the report draws the screens and colours `new_screens` turns on: set per report, by render
let NEW_LOOK = false;
const shortHashes = text => esc(text).replace(HASH, (m, s) => DISPLAY.has(m) ? esc(DISPLAY.get(m)) : `<span class="h">${s}</span>`);
const stepName = n => {
  const text = String(n);
  const hashed = HAS_HASH.test(text);
  return `<span class="step"${hashed ? ` title="${esc(text)}"` : ''}>${shortHashes(text)}</span>`;
};

// whose result an LLM call read, a run's prompt and reply -- never from the order steps ran in
const MAP_NONE = {
  NO_EVENT_IDS: 'No map: this dataset was prepared with a profiler-client older than 0.7.0, so its steps have no ids to link. Prepare it again with 0.7.0 or later to see the map.',
  NO_PARENT_LINKS: "No map: no step in this dataset names the step that started it, so there are no links to draw. The map isn't guessed from the order steps ran in.",
};
const MAP_LINKS = 14;
// what each kind of map link means; "ran next" is only step order, so it is never called a choice
const LINK_KIND = {
  invokes: { word: 'chose', legend: 'chose: the trace records which call started this step' },
  reads_result: { word: 'read the result of', legend: 'read the result of: the next LLM call read this step’s result' },
  follows: { word: 'ran next', legend: 'ran next: taken from the order steps ran in; the trace records no link', dashed: true },
  linked: { word: 'linked', legend: 'linked: a parent link your log records' },
};
const ORDER_NOTE = 'Built from step order within each run. Steps that ran in parallel may appear in sequence.';
const MAP_T = 18, MAP_S = 21;  // characters that fit a map box's title line and its smaller lines
const MAP_MIN_SCALE = 0.8;  // a map never shrinks below this to fit its box: a wider one scrolls sideways inside it
const MAP_END = { '@prompt': 'Prompt', '@reply': 'Reply' };
const shortId = n => String(n).replace(HASH, 'h:$1');  // the pseudonym's first 7 characters, never its display name
const plainName = n => String(n).replace(HASH, (m, s) => DISPLAY.get(m) || `h:${s}`);
// workflow names without the start they share ("sdlc-bugfix", "sdlc-feature": "bugfix", "feature"), where several stand
// side by side; pseudonyms, and names that would be left empty, stay whole. Returns a name's short form
function shortNames(names) {
  const at = names.length < 2 || names.some(n => HAS_HASH.test(n)) ? 0
    : names.reduce((k, n) => { let i = 0; while (i < k && n[i] === names[0][i]) i += 1; return i; }, names[0].length);
  const cut = Math.max(...['-', '_', '/', ':', '.', ' '].map(s => names[0]?.slice(0, at).lastIndexOf(s) ?? -1)) + 1;
  return n => names.every(x => x.length > cut) ? n.slice(cut) : n;
}
const runPct = x => share(x, 1);
// a handoff's label: started together with another agent ("both"), one way of several ("either"), or back to an earlier agent
const handoffTag = e => e.loop ? `return · ${runPct(e.loop.share_of_runs)} of runs, ${e.loop.passes} passes`
  : e.fork ? `${e.fork.mode} · ${runPct(e.fork.share_of_runs)} of runs` : '';
function renderMap(q, data, all = false) {
  const avail = data.availability?.graph, graph = data.graph;
  if (!avail?.available || !graph) {
    const why = avail ? MAP_NONE[avail.code] || 'No map for this dataset.' : 'No map: this report was made before maps were added.';
    q('map').innerHTML = `<p class="none">${esc(why)}</p>`;
    q('mapWhy').textContent = '';
    return new Map();
  }
  const byId = new Map(graph.nodes.map(n => [n.id, n]));
  // a workflow that runs through more than one agent is drawn in bands, one per agent, in the order runs reach them
  const agents = [], seen = new Set(['@prompt']), queue = ['@prompt'];
  const meet = id => { const a = byId.get(id)?.agent; if (a && !agents.includes(a)) agents.push(a); };
  while (queue.length) {
    const id = queue.shift();
    meet(id);
    for (const e of graph.edges) if (e.from === id && !seen.has(e.to)) { seen.add(e.to); queue.push(e.to); }
  }
  graph.nodes.forEach(n => meet(n.id));  // agents no run reaches from the prompt come last
  const banded = agents.length > 1;
  // the prompt opens the first band; the reply closes the band of the step that replies most
  const bandOf = id => !banded || id === '@prompt' ? 0
    : id === '@reply' ? bandOf(graph.edges.find(e => e.to === '@reply')?.from)
    : Math.max(0, agents.indexOf(byId.get(id)?.agent));
  const handoff = e => bandOf(e.from) !== bandOf(e.to);
  // agents one call starts together ("both": they run side by side) share a row of bands
  const groups = [];
  for (let b = 0; b < (banded ? agents.length : 1); b++) {
    const fork = graph.edges.find(e => e.fork?.mode === 'both' && bandOf(e.to) === b)?.from;
    const with_ = fork !== undefined && groups.find(g => g.fork === fork);
    if (with_) with_.bands.push(b); else groups.push({ fork, bands: [b] });
  }
  // the most-taken links (the server lists them most-taken first) and the steps they join;
  // in bands, every handoff and the most-taken links inside each band; `all` draws every link
  const inBand = new Map();
  const links = graph.edges.filter(e => {
    if (all || handoff(e)) return true;
    const b = bandOf(e.from), n = inBand.get(b) || 0;
    inBand.set(b, n + 1);
    return n < MAP_LINKS;
  });
  const joined = new Set(links.flatMap(e => [e.from, e.to])), shown = graph.nodes.filter(n => joined.has(n.id));
  const marks = marksOf(data, new Map(shown.map(n => [n.id, n])));

  // names: a pseudonymous step is "Tool A", "Tool B"… (most-called first); an LLM call is "after" what it read
  const letters = new Map();
  for (const n of shown) if (n.kind === 'step' && HAS_HASH.test(stepOf(n)) && !letters.has(stepOf(n))) letters.set(stepOf(n), `Tool ${String.fromCharCode(65 + letters.size % 26)}${letters.size >= 26 ? Math.floor(letters.size / 26) : ''}`);
  const label = id => { const step = byId.has(id) ? stepOf(byId.get(id)) : id; return MAP_END[id] ? MAP_END[id].toLowerCase() : letters.get(step) || plainName(step); };
  const lines = n => {
    if (n.kind === 'llm_call') {
      const after = String(stepOf(n)).replace(/^llm_call ← /, '');
      const what = after === 'user_prompt' ? 'prompt' : label(after), stats = `${count(n.occurrences)} · ${money(n.cost)}`;
      return `after ${what}`.length <= MAP_S ? ['LLM call', `after ${what}`, stats] : ['LLM call after', what, stats];
    }
    if (letters.has(stepOf(n))) return [letters.get(stepOf(n)), plainName(stepOf(n)), plural(n.occurrences, 'call')];
    const [t, ...rest] = wrapName(plainName(stepOf(n)), MAP_T);  // a long name takes the second line, in the same type
    return [t, rest.join(''), plural(n.occurrences, 'call'), rest.length > 0];
  };
  // a line still too long for its box is squeezed to fit, never cut
  const squeeze = (t, max) => t.length > max ? ` textLength="${W - 28}" lengthAdjust="spacingAndGlyphs"` : '';

  // places: walk out from the prompt along the busiest links; a step sits right of what started it,
  // and the LLM call that reads a first-row step's result sits under it. In bands, each band is laid
  // out the same way from where runs enter it, and the bands stack top to bottom
  const place = (ids, inner) => {
    const at = new Map(), taken = new Set(), key = (c, r) => `${c},${r}`;
    const put = (id, c, r) => { while (taken.has(key(c, r))) r++; at.set(id, { c, r }); taken.add(key(c, r)); };
    const mine = shown.filter(n => ids.has(n.id));
    const starts = mine.filter(n => n.kind === 'start' || !inner.some(e => e.to === n.id && e.from !== n.id));
    const queue = [];
    for (const n of starts.filter(n => n.id !== '@reply')) { put(n.id, 0, at.size ? Math.max(...[...at.values()].map(p => p.r)) + 1 : 0); queue.push(n.id); }
    while (queue.length) {
      const id = queue.shift(), p = at.get(id);
      for (const e of inner.filter(e => e.from === id && e.to !== '@reply' && !at.has(e.to))) {
        if (e.kind === 'reads_result' && p.r === 0) put(e.to, p.c, 1); else put(e.to, p.c + 1, p.r);
        queue.push(e.to);
      }
    }
    for (const n of mine) if (!at.has(n.id) && n.id !== '@reply') put(n.id, 0, Math.max(0, ...[...at.values()].map(p => p.r)) + 1);
    if (ids.has('@reply')) put('@reply', Math.max(0, ...[...at.values()].map(p => p.c)), 0);
    return at;
  };
  const at = new Map(), bands = [];
  let row = 0, level = 0;  // level: a row of bands, one band or a side-by-side group
  for (const group of groups) {
    const mine = [];
    let col = 0;
    for (const b of group.bands) {
      const ids = new Set([...joined].filter(id => bandOf(id) === b));
      if (!ids.size) continue;
      const local = place(ids, links.filter(e => !handoff(e) && ids.has(e.from)));
      for (const [id, p] of local) at.set(id, { c: p.c + col, r: p.r + row, b: level });
      const cols = Math.max(...[...local.values()].map(p => p.c)) + 1;
      mine.push({ agent: agents[b], level, r0: row, rows: Math.max(...[...local.values()].map(p => p.r)) + 1, c0: col, c1: col + cols - 1 });
      col += cols;
    }
    if (!mine.length) continue;
    const rows = Math.max(...mine.map(m => m.rows));
    for (const m of mine) bands.push({ ...m, r1: row + rows - 1, alone: mine.length === 1 });
    row += rows;
    level++;
  }

  // where a step goes more than one way, each way's share of everything that left it (all links, not just those drawn)
  const out = new Map();
  for (const e of graph.edges) out.set(e.from, [...(out.get(e.from) || []), e]);
  const share = e => { const all = out.get(e.from), p = 100 * e.transition_count / all.reduce((s, x) => s + x.transition_count, 0); return p < 1 ? '<1%' : `${Math.round(p)}%`; };
  const splits = e => out.get(e.from).length > 1;
  const linkText = e => `${count(e.transition_count)}${splits(e) ? ` · ${share(e)}` : ''}`;

  // room for the links' labels, so no box covers one: the space between two columns fits the longest label written
  // there, and the space at the sides the longest one beside an upright link
  const textW = t => t.length * 7.3;  // 12px mono
  const drawn = links.filter(e => e.from !== e.to && at.has(e.from) && at.has(e.to));
  const widest = on => Math.max(0, ...drawn.filter(e => !handoff(e) && on(at.get(e.from).c, at.get(e.to).c)).map(e => textW(linkText(e))));
  const W = 172, H = 68, PW = 96, PH = 44, RY = 200, TOP = 40, HEAD = banded ? 36 : 0;
  const CX = W + Math.max(64, Math.ceil(widest((a, b) => b > a)) + 10), PAD = Math.max(16, Math.ceil(widest((a, b) => a === b)) + 44 - W / 2);
  const rowY = (r, b) => TOP + r * RY + (b + 1) * HEAD;  // a band's name sits above its first row
  const box = id => {
    const { c, r, b } = at.get(id), end = MAP_END[id], w = end ? PW : W, h = end ? PH : H;
    const x = PAD + c * CX + (W - w) / 2, y = rowY(r, b) + (H - h) / 2;
    return { x, y, w, h, cx: x + w / 2, cy: y + h / 2 };
  };
  const cols = Math.max(...[...at.values()].map(p => p.c)) + 1, rows = Math.max(...[...at.values()].map(p => p.r)) + 1;
  const width = PAD * 2 + (cols - 1) * CX + W, height = rowY(rows - 1, level - 1) + H + 56;
  const bandRects = banded ? bands.map((band, b) => {
    const y = rowY(band.r0, band.level) - 48, h = rowY(band.r1, band.level) + H + 18 - y;
    const x = band.alone ? PAD / 2 : PAD / 2 + band.c0 * CX, w = band.alone ? width - PAD : (band.c1 - band.c0) * CX + W + PAD;
    return `<g class="band"><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="8"/>` +
      // top right: runs enter a band in its first column, so the handoff arrows come in on the left
      `<text x="${x + w - PAD / 2}" y="${y + 22}" text-anchor="end"><tspan class="k">Agent ${b + 1} of ${bands.length}</tspan> ${esc(plainName(band.agent))}` +
      `${HAS_HASH.test(band.agent) ? `<title>${esc(band.agent)}</title>` : ''}</text></g>`;
  }) : [];

  const total = data.summary?.totals?.cost || shown.reduce((s, n) => s + n.cost, 0);
  const hot = shown.filter(n => n.cost > 0).sort((a, b) => b.cost - a.cost)[0];
  const max = Math.max(1, ...links.map(e => e.transition_count));
  const ARROW = 'markerUnits="userSpaceOnUse" markerWidth="12" markerHeight="12" viewBox="0 0 10 10" refX="9" refY="5" orient="auto-start-reverse"';

  // a label over a level link goes in its middle, or, where a box is in the way, between two columns, nearest the arrow first
  const boxes = [...at.keys()].map(box);
  const overLevel = (e, mid, y) => {
    const w = textW(linkText(e)) / 2, ca = at.get(e.from).c, cb = at.get(e.to).c;
    const clear = x => !boxes.some(b => x + w > b.x && x - w < b.x + b.w && y + 4 > b.y - 10 && y - 11 < b.y + b.h);
    const between = Array.from({ length: cb - ca }, (_, i) => PAD + (cb - i) * CX - (CX - W) / 2);
    return [mid, ...between].find(clear) ?? between[0];
  };
  // a label beside an upright link goes in the gap between two rows the link passes that holds the fewest labels on its
  // line, nearest the arrow first, under any already there; a link to the next row has only one gap, so those go first
  const upright = new Map(), labelled = new Map();
  const span = e => Math.abs(at.get(e.to).r - at.get(e.from).r);
  for (const e of drawn.filter(e => !handoff(e) && at.get(e.from).c === at.get(e.to).c).sort((x, y) => span(x) - span(y))) {
    const a = box(e.from), b = box(e.to), { c, r: ra } = at.get(e.from), rb = at.get(e.to).r, down = rb > ra;
    const gap = i => `${c},${down},${down ? rb - 1 - i : rb + i}`;  // the gap under row k is k; i counts back from the arrow
    const ys = i => labelled.get(gap(i)) || [];
    const i = Array.from({ length: span(e) }, (_, i) => i).reduce((best, i) => ys(i).length < ys(best).length ? i : best);
    const y2 = down ? b.y - 2 : b.y + b.h + 2;
    let y = span(e) === 1 ? ((down ? a.y + a.h : a.y) + y2) / 2 : y2 + (down ? -1 : 1) * ((RY - H) / 2 + i * RY);
    while (ys(i).some(t => Math.abs(t - y) < 16)) y += 16;
    labelled.set(gap(i), [...ys(i), y]);
    upright.set(e, y);
  }

  const paths = drawn.map(e => {
    const a = box(e.from), b = box(e.to), w = 1.5 + 8 * e.transition_count / max;
    const { c: ca, r: ra } = at.get(e.from), { c: cb, r: rb } = at.get(e.to);
    const isHot = hot && e.to === hot.id && e.kind === 'reads_result';
    if (handoff(e)) {  // to the next agent's band: out of the bottom, into the top, labelled with the runs that took it
      const down = b.y > a.y, x1 = a.cx, y1 = down ? a.y + a.h : a.y, x2 = b.cx, y2 = down ? b.y - 2 : b.y + b.h + 2, mid = (y1 + y2) / 2;
      const from = agents[bandOf(e.from)], to = agents[bandOf(e.to)], tag = handoffTag(e);
      return `<path class="edge handoff k-${esc(e.kind)}${e.loop ? ' return' : ''}" d="M${x1},${y1} C${x1},${mid} ${x2},${mid} ${x2},${y2}" stroke-width="${w.toFixed(1)}" marker-end="url(#mapArrow)">` +
        `<title>${esc(plainName(from))} ${e.loop ? 'hands back' : 'hands over'} to ${esc(plainName(to))}: ${esc(label(e.from))} → ${esc(label(e.to))} in ${esc(plural(e.distinct_run_count, 'run'))}${tag ? `; ${esc(tag)}` : ''}${LINK_KIND[e.kind] ? ` (${esc(LINK_KIND[e.kind].word)})` : ''}</title></path>` +
        `<text class="edge-n" x="${(x1 + x2) / 2 + 8}" y="${mid + 4}">${esc(tag || plural(e.distinct_run_count, 'run'))}</text>`;
    }
    let d, lx, ly, anchor = 'middle';
    if (ca === cb) {  // same column: down on the left, up on the right
      const down = b.y > a.y, x = a.cx + (down ? -30 : 30);
      const y1 = down ? a.y + a.h : a.y, y2 = down ? b.y - 2 : b.y + b.h + 2;
      d = `M${x},${y1} L${x},${y2}`; lx = x + (down ? -10 : 10); anchor = down ? 'end' : 'start';
      ly = upright.get(e) + 4;
    } else if (ra === rb && cb > ca) {  // same row, rightwards
      const x1 = a.x + a.w, x2 = b.x - 2;
      d = `M${x1},${a.cy} L${x2},${b.cy}`; ly = a.cy - 12; lx = overLevel(e, (x1 + x2) / 2, ly);
    } else if (cb > ca) {  // rightwards to another row: leave by the top or bottom, clear of the row's own links
      const up = rb < ra, x1 = a.x + a.w - 10, y1 = up ? a.y : a.y + a.h, x2 = b.x - 2, y2 = b.cy;
      d = `M${x1},${y1} C${x1},${y2} ${x1},${y2} ${x2},${y2}`;
      ly = y2 - 8; lx = overLevel(e, (x1 + x2) / 2, ly);
    } else {  // back to an earlier column: arc over the top
      const x1 = a.cx, x2 = b.cx, y1 = a.y, y2 = b.y - 2, high = Math.min(y1, y2) - 34;
      d = `M${x1},${y1} C${x1},${high} ${x2},${high} ${x2},${y2}`; lx = (x1 + x2) / 2; ly = high + 8;
    }
    const kind = LINK_KIND[e.kind];
    return `<path class="edge k-${esc(e.kind)}${isHot ? ' hot' : ''}" d="${d}" stroke-width="${w.toFixed(1)}" marker-end="url(#${isHot ? 'mapArrowHot' : 'mapArrow'})">` +
      `<title>${esc(label(e.from))} → ${esc(label(e.to))}${kind ? ` (${esc(kind.word)})` : ''}: ${esc(plural(e.transition_count, 'time'))} in ${esc(plural(e.distinct_run_count, 'run'))}${splits(e) ? `, ${share(e)} of what left ${esc(label(e.from))}` : ''}</title></path>` +
      `<text class="edge-n" x="${lx}" y="${ly}" text-anchor="${anchor}">${esc(linkText(e))}</text>`;
  });
  const loops = new Map(links.filter(e => e.from === e.to).map(e => [e.from, e.transition_count]));
  const nodes = shown.filter(n => at.has(n.id)).map(n => {
    const b = box(n.id);
    if (MAP_END[n.id]) return `<g class="node end"><rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="22"/><text x="${b.cx}" y="${b.cy + 5}" text-anchor="middle">${MAP_END[n.id]}</text></g>`;
    const [t, s1, s2, wrapped] = lines(n), loop = loops.get(n.id);
    const kinds = Object.keys(MARK).filter(k => marks.get(n.id)?.kinds.has(k));
    const cls = `node${n.kind === 'llm_call' ? ' llm' : ''}${hot && n.id === hot.id ? ' hot' : ''}${kinds.map(k => ` ${k}`).join('')}`;
    let bx = b.x + 8;
    const badges = kinds.map(k => {
      const w = 16 + 6.2 * MARK[k].badge.length, x = bx;
      bx += w + 6;
      return `<g class="badge ${k}"><rect x="${x}" y="${b.y - 10}" width="${w}" height="20" rx="10"/><text x="${x + w / 2}" y="${b.y + 4}" text-anchor="middle">${esc(MARK[k].badge)}</text></g>`;
    });
    return `<g class="${cls}" data-node="${esc(n.id)}" data-step="${esc(stepOf(n))}"${kinds.length ? ` data-marks="${kinds.map(k => MARK[k].badge).join(', ')}"` : ''}><title>${esc(n.step ? `${n.step} (${n.agent})` : n.id)}</title><rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="6"/>` +
      `<text class="t" x="${b.x + 14}" y="${b.y + 26}"${squeeze(t, MAP_T)}>${esc(t)}</text>` +
      (s1 ? `<text class="${wrapped ? 't' : 's'}" x="${b.x + 14}" y="${b.y + 44}"${squeeze(s1, wrapped ? MAP_T : MAP_S)}>${esc(s1)}</text>` : '') +
      `<text class="s" x="${b.x + 14}" y="${b.y + (s1 ? 59 : 50)}">${esc(s2)}${loop ? ` · ↻ ${esc(count(loop))}` : ''}</text>${badges.join('')}</g>`;
  });
  const left = graph.edges.length - links.length, unlinked = graph.nodes.filter(n => !joined.has(n.id)).length;
  const more = left ? `<p class="more">${esc(`This map shows the ${count(links.length)} most-taken of ${plural(graph.edges.length, 'link')}. ${plural(left, 'link')}${unlinked ? ` and ${plural(unlinked, 'step')}` : ''} ${left + unlinked === 1 ? 'is' : 'are'} hidden to keep it readable; every step is in the table under “Costs and findings”.`)} ` +
      `<button type="button" class="link" data-map="all">Show all ${count(graph.edges.length)} links</button></p>`
    : all && graph.edges.length > MAP_LINKS ? `<p class="more">Showing all ${count(graph.edges.length)} links. <button type="button" class="link" data-map="less">Show only the most-taken</button></p>` : '';
  const present = Object.keys(MARK).filter(k => [...marks.values()].some(m => m.kinds.has(k)));
  const drawnKinds = Object.keys(LINK_KIND).filter(k => links.some(e => e.kind === k && e.from !== e.to && at.has(e.from) && at.has(e.to)));
  q('map').innerHTML = (present.length ? `<p class="legend marks">${present.map(k => `<span><i class="pill ${k}">${esc(MARK[k].badge)}</i>${esc(MARK[k].legend)}</span>`).join('')}` +
    '<span>Select a marked step to see its rows under “Costs and findings”</span></p>' : '') + `<div class="mapscroll"><svg viewBox="0 0 ${width} ${height}" style="min-width:${Math.round(width * MAP_MIN_SCALE)}px" role="group" aria-label="${esc(`Workflow map: ${plural(shown.length, 'step')}${banded ? ` in ${plural(bands.length, 'agent')}` : ''} and ${plural(paths.length, 'link')} across ${plural(graph.run_count, 'run')}`)}">` +
    `<defs><marker id="mapArrow" ${ARROW}><path class="arrow" d="M0,0 L10,5 L0,10 z"/></marker>` +
    `<marker id="mapArrowHot" ${ARROW}><path class="arrow hot" d="M0,0 L10,5 L0,10 z"/></marker></defs>` +
    bandRects.join('') + paths.join('') + nodes.join('') + '</svg></div>' + more +
    '<p class="legend kinds"><span><i class="sw llm"></i>LLM call (has a cost)</span><span><i class="sw tool"></i>Tool call</span>' +
    (hot && total ? `<span><i class="sw hot"></i>Largest share of spend (${Math.round(100 * hot.cost / total)}%)</span>` : '') + '</p>' +
    (drawnKinds.length ? `<p class="legend links">${drawnKinds.map(k => `<span><svg class="ln${LINK_KIND[k].dashed ? '' : ' solid'}" width="28" height="8" aria-hidden="true"><path d="M0,4 H28"/></svg>${esc(LINK_KIND[k].legend)}</span>`).join('')}</p>` : '') +
    (drawnKinds.includes('follows') ? `<p class="order-note">${esc(ORDER_NOTE)}</p>` : '');

  const name = id => {
    const n = byId.get(id), base = MAP_END[id] || (n?.kind === 'llm_call' ? lines(n).slice(0, 2).join(' ') : label(id));  // whole names, not the box's lines
    return n?.step ? `${base} (${plainName(n.agent)})` : base;  // one box per agent: say whose
  };
  const way = (n, e) => {
    const read = String(stepOf(n)).replace(/^llm_call ← /, '');
    const what = e.to === '@reply' ? 'replies' : e.to === n.id ? 'repeats itself'
      : byId.get(e.to)?.kind === 'llm_call' ? `goes on to the ${name(e.to)}` : `calls ${name(e.to)}${stepOf(byId.get(e.to) || { id: e.to }) === read ? ' again' : ''}`;
    return `${what} ${plural(e.transition_count, 'time')} (${share(e)})`;
  };
  const branches = shown.filter(n => (out.get(n.id) || []).length > 1)
    .map(n => `${name(n.id)} goes ${out.get(n.id).length} ways: it ${out.get(n.id).map(e => way(n, e)).join(', ')}. `).join('');
  const handoffs = banded ? `Each band is one agent, in the order runs reach them; a link from one band to the next is a handoff, labelled with how many runs took it. ` +
    (graph.edges.some(e => e.fork) ? 'Where one step hands over to more than one agent, "both" means it starts them together and they run side by side (their bands sit next to each other); "either" means each run takes one of the ways; the % is the share of runs reaching that step that take the link. ' : '') +
    (graph.edges.some(e => e.loop) ? 'A return link goes back to an agent that already ran in that run: it gives the share of runs that take it and the average number of passes in those runs. ' : '') : '';
  q('mapWhy').textContent = handoffs + branches +
    `Arrow width is how many times a hop happened across ${plural(graph.run_count, 'run')}; where a step goes more than one way, the % is that way's share. Links come from the trace: an LLM call choosing a tool (“chose”), the tool whose result the next LLM call read (“read the result of”), the prompt that started a run, and the LLM call that replied. Where a trace doesn't record which LLM call chose a tool (OpenTelemetry traces often don't), the link is taken from the order the calls ran in within one run and drawn dashed as “ran next”; it is not a choice.`;
  return marks;
}

const gapsOf = data => (data.data_quality?.gaps || []).filter(gap => gap.key !== 'user_input');  // the client drops it on purpose
// cost filled in from tokens at the user's prices, not recorded: every dollar figure is an estimate
const costEstimated = data => (data.data_quality?.gaps || []).some(gap => gap.key === 'cost' && gap.status === 'estimated');
// LLM calls with no cost, recorded or priced: the spend leaves them out, so no saving can be given as a share of it.
// null when every workflow's cost is complete. `all`: no LLM call has a cost, so what spend there is comes from tools;
// `calls`: how many have tokens but no cost, null when an older result doesn't say; `priceable`: prices would help
const costGap = report => gapsOf(report).find(gap => gap.key === 'cost' && (gap.status !== 'estimated' || gap.unpriced));
function uncostedCalls(reports) {
  const open = reports.filter(costGap);
  if (!open.length) return null;
  const counts = open.map(r => costGap(r).unpriced);
  const noTokens = r => costGap(r).unpriced === 0 || gapsOf(r).some(gap => gap.key === 'tokens' && gap.status === 'missing');
  return { all: reports.every(r => costGap(r) ? costGap(r).status === 'missing' : !r.summary?.totals?.llm_calls),
           calls: counts.some(n => n == null) ? null : counts.reduce((a, b) => a + b, 0),
           priceable: !open.every(noTokens), priced: reports.some(costEstimated) };
}
// what is left out, in one or two sentences, for beside the figures
function uncostedText(u) {
  const cant = 'the report can’t say what share you could save', one = u.calls === 1;
  const some = u.calls ? `${plural(u.calls, 'LLM call')} ${one ? 'has' : 'have'}` : `${u.all ? 'Your' : 'Some'} LLM calls have`;
  if (u.all && !u.priceable) return `Your LLM calls have no cost and no tokens, so ${cant}.`;
  if (u.all) return `${some} tokens but no cost, so ${cant}. Give token prices and analyze again.`;
  return `${some} ${u.calls ? 'tokens but ' : ''}no ${u.priced && u.priceable ? 'price' : 'cost'}, so the spend leaves ${one ? 'it' : 'them'} out and ${cant}.` +
    (u.priceable && !u.priced ? ' Give token prices and analyze again.' : '');
}
// where a text sends the reader for the missing data: the same page when a workflow's report is drawn on its own, another
// nested tab in the Workflows tab, another tab from the dataset's savings tab
const SEE_GAPS = { page: 'see “What the report couldn’t see”', tabbed: 'see “What the report couldn’t see” under “Costs and findings”',
  overview: 'see “What the report couldn’t see” in Workflows, under “Costs and findings”' };
const estimatedText = at => `Cost estimated from tokens at your prices; the trace recorded none (${SEE_GAPS[at]}).`;

// say so under the headline, where the dollar figures are read (the sub line is built here, so it is safe HTML)
function markEstimate(q, estimated) {
  if (!estimated) return;
  const sub = q('sub').innerHTML;
  q('sub').innerHTML = `${sub ? `${sub} ` : ''}<span class="estimated">${esc(estimatedText('page'))}</span>`;
}

// Each money figure in the header and the risk tiles says in words which kind it is: spend the traces recorded
// (or, without a recorded cost, worked out from tokens), or a cost a rule could replace. No figure changes.
const MONEY_KINDS = {
  measured: 'the cost recorded in your traces',
  estimated: 'worked out from tokens at your prices, as the traces recorded no cost',
  partial: 'only the cost the report has: LLM calls with no cost, recorded or priced, are left out',
  candidate: 'a cost a rule could replace, not yet replayed against past calls',
};
// with the held-out check, the candidate's words say where it was checked, so the note doesn't contradict the badges
const CANDIDATE_CHECKED = 'a cost a rule could replace, not replayed on your own systems; findings are checked on held-out runs where the badge shows';
const SKIP_LLM = '“Skip the LLM” counts the whole call as saved and assumes the step’s only output is the choice.';
const kind = k => ` <span class="mkind" data-kind="${k}">${k}</span>`;
const spendKind = reports => uncostedCalls(reports) ? 'partial' : reports.some(costEstimated) ? 'estimated' : 'measured';
function renderMoneyKey(q, spent, checked) {
  const words = k => k === 'candidate' && checked ? CANDIDATE_CHECKED : MONEY_KINDS[k];
  q('moneyKey').innerHTML = `<ul>${[spent, 'candidate'].map(k => `<li><span class="mkind" data-kind="${k}">${k}</span> ${esc(words(k))}.</li>`).join('')}` +
    `<li>${esc(SKIP_LLM)}</li></ul>`;
}

// The held-out check: whether a finding also held on runs that weren't used to find it. `holdout_replay.entries`
// is an object; its values are the entries, each joined to its finding by `row`, the finding's index in this
// report's summary.findings. A report without it (or with entries of another shape) shows no check.
const checkEntries = d => {
  const e = d?.holdout_replay?.entries;
  return e && typeof e === 'object' && !Array.isArray(e) ? Object.values(e).filter(x => x && typeof x === 'object') : null;
};
const CHECK_HEAD = { passed: 'Passed on held-out runs', failed: 'Failed on held-out runs', insufficient_evidence: 'Not enough data', not_checkable: 'Not checked' };
// a result the report doesn't know is counted as not checked, in the strip and in the split alike
const checkState = result => (typeof result === 'string' && Object.hasOwn(CHECK_HEAD, result) ? result : 'not_checkable');
const CANT_CHECK = 'This kind of finding can’t be checked yet', FEW_RUNS = 'Too few runs in this workflow';
const CHECK_WHY = {
  rate_below_bar: 'rate below the bar',
  too_few_calls: 'too few calls',
  too_few_held_out_runs: 'too few held-out runs',
  lower_bound_below_bar: 'confidence below the bar',
  template_slot: 'a later step uses a value that changes from run to run, which can’t be checked yet',
  found_on_held_out_run: 'it was found on a run that is now held out',
  side_effects_unknown: 'the step isn’t declared to have no side effects. If it doesn’t change anything, declare it read-only, or mark it has_side_effects: false',
  'not replayable': CANT_CHECK, 'not supported in this module': CANT_CHECK, candidate_not_rebuilt: CANT_CHECK,
  too_few_runs: FEW_RUNS, none_held_out: FEW_RUNS,
};
function checkLine(e) {
  if (e.result === 'passed')
    return `${count(e.matched)} of ${plural((e.matched || 0) + (e.mismatched || 0), 'call')} matched, out of ${plural(e.held_out_runs, 'held-out run')}`;
  if (e.reason === 'mismatch_on_state_changing_step')
    return `${count(e.mismatched)} ${e.mismatched === 1 ? 'mismatch' : 'mismatches'} on a step that may change something. Not recommended to apply`;
  return CHECK_WHY[e.reason] || '';
}
const checkBadge = e => `<b class="ck" data-result="${esc(e.result)}">${esc(CHECK_HEAD[e.result])}</b>${checkLine(e) ? ` <span>${esc(checkLine(e))}</span>` : ''}`;
// in a finding's row: the badge, and on opening it the counts behind it
function checkDetail(e) {
  if (!e || !CHECK_HEAD[e.result]) return '';
  const nums = [['Matched', e.matched], ['Mismatched', e.mismatched], ['Not covered', e.not_covered], ['Held-out runs', e.held_out_runs]]
    .filter(([, v]) => v != null).map(([k, v]) => `${k}: ${count(v)}.`);
  const evidence = e.evidence ? `${String(e.evidence).charAt(0).toUpperCase()}${String(e.evidence).slice(1)}${e.bar ? ` (bar ${e.bar})` : ''}.` : '';
  return `<details class="note check"><summary>${checkBadge(e)}</summary><p>${esc([...nums, evidence].filter(Boolean).join(' '))}</p></details>`;
}
// the parts of a total in whole units of 10^-places, rounded so they add up to the total as money() shows it
function roundedParts(values, total, places) {
  const scale = 10 ** places, units = values.map(v => v * scale), out = units.map(Math.floor);
  let k = Math.round(Number(total.toFixed(places)) * scale) - out.reduce((a, b) => a + b, 0);
  const order = units.map((u, i) => i).sort((a, b) => (units[b] - out[b]) - (units[a] - out[a]));
  for (const i of order) { if (k <= 0) break; out[i] += 1; k -= 1; }
  for (const i of [...order].reverse()) { if (k >= 0) break; if (out[i] > 0) { out[i] -= 1; k += 1; } }
  return out.map(u => u / scale);
}
// under the headline: the counted savings split by the check's result (a finding with no entry is not checked)
const SPLIT = [['passed', 'Savings with held-out evidence'], ['failed', 'Failed on held-out runs'],
  ['insufficient_evidence', 'Not enough data'], ['not_checkable', 'Not checked']];
function renderCheckSplit(q, data) {
  const r = data.summary.replaceable, entries = checkEntries(data), el = q('checkSplit');
  el.hidden = !entries || !r.cost || !data.summary.totals?.cost;
  if (el.hidden) return;
  const result = new Map(entries.map(e => [e.row, e.result])), sums = Object.fromEntries(SPLIT.map(([k]) => [k, 0]));
  (data.summary.findings || []).forEach((f, i) => {
    if (!f.counted) return;
    sums[checkState(result.get(i))] += f.saving || 0;
  });
  const places = r.cost < 1 ? 3 : 2, parts = roundedParts(SPLIT.map(([k]) => sums[k]), r.cost, places);
  el.innerHTML = SPLIT.map(([k, label], i) => `${esc(label)}: ${dollars(parts[i], places)}${k === 'failed' && parts[i] > 0 ? ' (still in the total)' : ''}`)
    .join(' · ') + '.';
}


// the model(s) and tokens behind a priced step's cost, under its call count. A model the client kept as a
// pseudonym (h:…) is said to be unnamed, with its short form; tokens and calls are always shown. A step without
// them (a tool step, or a result from before they were sent) shows nothing here.
const USAGE_SHOWN = 3;
const inOut = (i, o) => `${tokens(i)} in, ${tokens(o)} out`;
function usage(s) {
  if (!(s.total_cost > 0)) return '';
  const models = (Array.isArray(s.models) ? s.models : []).filter(m => m && m.model);
  if (models.length) {
    const line = m => `<span class="note usage">${IS_PSEUDONYM.test(m.model) ? `model not named (${esc(shortId(m.model))})` : esc(m.model)}: ` +
      `${inOut(m.input, m.output)} tokens${models.length > 1 ? `, ${plural(m.calls, 'call')}` : ''}</span>`;
    const more = models.length - USAGE_SHOWN;
    return models.slice(0, USAGE_SHOWN).map(line).join('') +
      (more > 0 ? `<span class="note usage">${plural(more, 'more model')}</span>` : '');
  }
  const t = s.tokens;
  return t && (t.input || t.output) ? `<span class="note usage">${inOut(t.input, t.output)} tokens</span>` : '';
}

// what it cost to choose a step, when the result says: not part of the step's cost, which the step that chose it counts
const chosen = s => s.decision_cost > 0 ? `<span class="note chosen">Choosing it cost ${money(s.decision_cost)} (counted on the step that chose it)</span>` : '';

// each step's answer: did the same input always get the same result?
const ANSWER = { DETERMINISTIC: 'Deterministic', NON_DETERMINISTIC: 'Non-deterministic', INSUFFICIENT_EVIDENCE: 'Not enough evidence' };
// what the reader chose in the table, by its element, so every redraw keeps it: all steps or only those with something
// to say, the steps whose findings are open, `saves` for the steps with findings alone (most saving first), and the host's declareReadOnly, if it has one
const STEPS_VIEW = new WeakMap();
function renderSteps(q, data, change = {}) {
  const view = { all: false, open: new Set(), saves: false, declare: null, at: 'page', ...STEPS_VIEW.get(q('steps')), ...change };
  STEPS_VIEW.set(q('steps'), view);
  const { all: showAllSteps, open, at } = view, saves = view.saves && !!data.summary?.findings?.length;
  const t = data.summary?.totals || {}, opps = data.summary?.opportunities || [], replaceable = data.summary?.replaceable;
  const steps = Object.entries(data.mine?.by_agent || {}).flatMap(([agent, a]) => (a.actions || []).map(x => ({ ...x, agent, finds: [] })));
  for (const o of opps) {
    const node = (o.nodes || [o.title])[0], agent = o.identity?.agent;
    const row = steps.find(s => s.node === node && (!agent || s.agent === agent)) || steps.find(s => s.node === node);
    if (row) row.finds.push(o);
  }
  for (const s of steps) s.repeat = s.finds.filter(o => o.type === 'CACHE_RESULT').reduce((n, o) => n + (o.saving || 0), 0);
  // each finding under its first step. An older result has no list of findings: the rows say it themselves (Try:)
  const list = data.summary?.findings || [], inTable = !Array.isArray(data.summary?.findings);
  const { rows: mineOf, rest, oppOf } = findingsByStep(data, steps);
  const keyOf = s => `${s.agent} ${s.node}`;
  for (const s of steps) s.found = mineOf.get(s) || [];
  steps.sort((a, b) => (b.total_cost || 0) - (a.total_cost || 0) || b.finds.length - a.finds.length);
  const listed = steps.filter(s => s.total_cost > 0 || s.decision_cost > 0 || s.finds.length || s.found.length), counted = s => s.found.reduce((n, i) => n + (list[i].counted ? list[i].saving || 0 : 0), 0);
  const shown = saves ? steps.filter(s => s.found.length).sort((a, b) => counted(b) - counted(a)) : showAllSteps ? steps : listed;
  const max = Math.max(0, ...steps.map(s => s.total_cost || 0)), cost = t.cost || 0;
  const repeated = steps.reduce((n, s) => n + s.repeat, 0), first = listed[0];

  // the Repeats column says what was found and what it cost; the Try row says what to do about it
  const repeats = s => {
    const cache = s.finds.filter(o => o.type === 'CACHE_RESULT'), lines = [];
    if (cache.length) {
      const calls = cache.reduce((n, o) => n + o.observations, 0);
      lines.push(`${count(calls - cache.length)} of ${plural(calls, 'call')}${s.repeat ? `, ${money(s.repeat)}` : ''}` +
        (cache.length > 1 ? `<span class="note">across ${count(cache.length)} different inputs</span>` : ''));
    }
    if (inTable) for (const type of Object.keys(KIND).filter(k => k !== 'CACHE_RESULT')) {
      const found = s.finds.filter(o => o.type === type);
      if (!found.length) continue;
      const saving = found.reduce((n, o) => n + (o.saving || 0), 0);
      lines.push(`${esc(KIND[type])}${found.length > 1 ? ` (${count(found.length)})` : ''}${saving ? `, ${money(saving)}` : ''}`);
    }
    if (lines.length) return lines.map(l => `<div class="find">${l}</div>`).join('');
    const why = UNSURE[unsure(s)];
    return why ? `<span class="muted">${why.cell}</span>${why.note ? `<span class="note">${why.note}</span>` : ''}` : '<span class="muted">None</span>';
  };
  // the step's answer, in words: the report's own classification, never colour alone
  const answer = s => ANSWER[s.classification] ? `<span class="answer" data-answer="${s.classification}">${ANSWER[s.classification]}</span>` : '';
  const answered = steps.filter(s => ANSWER[s.classification]);
  const tally = k => answered.filter(s => s.classification === k).length;
  q('answers').textContent = answered.length
    ? `${plural(answered.length, 'step')}: ${count(tally('DETERMINISTIC'))} deterministic, ${count(tally('NON_DETERMINISTIC'))} non-deterministic, ${count(tally('INSUFFICIENT_EVIDENCE'))} not enough evidence` : '';
  q('answers').hidden = !answered.length;
  // older stored results carry no answer: no Answer column, the table as it was
  const cols = 4 + !!answered.length + !!list.length;
  q('steps').querySelector('thead').innerHTML = `<tr><th>Step</th><th class="barh"><span class="sr">Share of spend</span></th><th class="num">Cost</th>${
    list.length ? '<th class="num">Can save</th>' : ''}${answered.length ? '<th>Answer</th>' : ''}<th>Repeats</th></tr>`;
  const tries = s => {
    const order = Object.keys(KIND), finds = [...s.finds].sort((x, y) => order.indexOf(x.type) - order.indexOf(y.type));
    const acts = [...new Set(finds.map(o => o.type === 'EXTRACT_DETERMINISTIC_SUBSTEP'
      ? `${shortHashes(o.action)}: ${(o.nodes || []).map(stepName).join(' → ')}` : shortHashes(o.action)))];
    if (!acts.length && needsTry(s)) acts.push(unsureTry(s));
    return acts;
  };
  const needsTry = s => ['unrecorded', 'few'].includes(unsure(s)) && cost && s.total_cost / cost >= .05;

  // the takeaways: the same numbers as the table and the sections below, in plain sentences
  const runs = t.runs || 0, gaps = gapsOf(data).length, asked = listed.filter(s => !s.finds.length && needsTry(s));
  const toTry = listed.flatMap(tries).length - asked.length;
  const needRuns = asked.filter(s => unsure(s) === 'few').length, unrecorded = asked.length - needRuns;
  // with LLM calls that have no cost, a run's cost, the biggest cost and any share of the spend aren't known
  const uncosted = uncostedCalls([data]), ofSpend = v => uncosted ? '' : ` (${share(v, cost)})`;
  const says = [
    runs && cost && !uncosted ? `One run costs about <b>${money(cost / runs)}</b>.` : '',
    first && cost && !uncosted && listed.length > 1 ? `The biggest cost is ${stepName(first.node)}: <b>${money(first.total_cost)}</b>, ${share(first.total_cost, cost)} of the spend.` : '',
    // the headline's figure, each call counted once; adding up the rows' repeats would count some calls twice
    replaceable?.cost && cost
      ? `<b>${money(replaceable.cost)}</b>${ofSpend(replaceable.cost)} went to calls a rule, a script or a cache could replace, from ${plural(replaceable.findings, 'finding')}, each call counted once.`
      : replaceable && cost && uncosted ? uncostedText(uncosted)
      : replaceable && cost ? 'The report found no calls that a rule, a script or a cache could replace.'
      : repeated
      ? `<b>${money(repeated)}</b>${ofSpend(repeated)} went on repeated calls: the same input and the same result as an earlier call. Reusing those results instead of calling again would avoid that spend.`
      : 'The report found no repeated calls.',
    data.mode === 'diagnose' ? ''
      : list.length ? 'The changes to try are under “Costs and findings”, each under its step.'
      : toTry && inTable ? `There ${toTry === 1 ? 'is 1 change' : `are ${count(toTry)} changes`} to try, on the rows marked <strong>Try:</strong> in the table below.`
      : 'There are no changes to try yet.',
    needRuns ? `For ${plural(needRuns, 'step')}, the report can’t tell yet whether calls repeat: it needs more runs of this workflow.` : '',
    unrecorded ? `For ${plural(unrecorded, 'step')}, the trace doesn’t record all of what the step saw, so the report can’t compare its calls.` : '',
    gaps ? `Your data is missing ${plural(gaps, 'kind')} of information, so the report may have missed some findings: ${SEE_GAPS[at]}.` : '',
  ];
  q('says').innerHTML = says.filter(Boolean).map(l => `<li>${l}</li>`).join('');

  const finding = findingRows(q, data, cols, view.declare, oppOf);
  q('onlySaves').hidden = !list.length;
  q('onlySaves').querySelector('input').checked = saves;
  view.keys = steps.map(keyOf);  // what a button's number stands for
  view.keyOfFinding = new Map(steps.flatMap(s => s.found.map(i => [i, keyOf(s)])));
  // what its findings save, each call counted once: the column adds up to the headline
  const canSave = s => {
    const n = counted(s);
    return `<td class="num"${s.found.length ? ' data-label="Can save"' : ''}>${n ? `<b>${money(n)}</b>` : s.found.length ? '—' : ''}${s.found.length
      ? `<button type="button" class="link finds-btn" data-finds="${steps.indexOf(s)}" aria-expanded="${open.has(keyOf(s))}">${plural(s.found.length, 'finding')}</button>` : ''}</td>`;
  };
  const row = s => {
    const acts = (s.finds.length || s.found.length) && !inTable ? [] : tries(s);
    return `<tr class="${acts.length ? 'has-try' : ''}" data-node="${esc(s.node)}">
      <td data-label="Step">${stepName(s.node)}${saves && agents.length > 1 ? `<span class="note">${stepName(s.agent)}</span>` : ''}<span class="note">${plural(s.occurrences, 'call')}</span>${usage(s)}</td>
      <td class="barcell"><div class="spendbar"><i style="width:${max ? 100 * (s.total_cost || 0) / max : 0}%"></i><i class="rep" style="width:${max ? 100 * s.repeat / max : 0}%"></i></div></td>
      <td class="num" data-label="Cost">${s.total_cost ? `${money(s.total_cost)}<span class="note">${share(s.total_cost, cost)}</span>` : '—<span class="note">none recorded</span>'}${chosen(s)}</td>
      ${list.length ? canSave(s) : ''}${answered.length ? `<td${answer(s) ? ' data-label="Answer"' : ''}>${answer(s)}</td>` : ''}
      <td data-label="Repeats">${repeats(s)}</td></tr>` +
      (acts.length ? `<tr class="try" data-node="${esc(s.node)}"><td colspan="${cols}">${acts.map(a => `<strong>Try:</strong> ${a}`).join('<br>')}</td></tr>` : '') +
      s.found.map(i => finding(i, open.has(keyOf(s)))).join('');
  };
  // more than one agent: its steps under its name, with its spend; its steps with no cost and no finding fold into one line
  const agents = [...new Set(steps.map(s => s.agent))];
  const ag = new Map((data.graph?.agent_graph?.agents || []).map(a => [a.id, a]));
  const spent = a => ag.get(a)?.cost ?? null;  // the agent map's figure: the rows overlap, so they don't add up to it
  agents.sort((x, y) => (spent(y) || 0) - (spent(x) || 0) || x.localeCompare(y));
  const grouped = agents.length > 1 && !saves ? agents.map(a => {
    const mine = steps.filter(s => s.agent === a), rows = mine.filter(s => shown.includes(s)), folded = mine.length - rows.length;
    return `<tr class="agent"><th colspan="${cols}" scope="rowgroup">${stepName(a)}${spent(a) !== null
      ? ` <span class="k">${spent(a) ? `${money(spent(a))}, ${share(spent(a), cost)} of spend` : 'no cost recorded'}</span>` : ''}</th></tr>` + rows.map(row).join('') +
      (folded ? `<tr class="fold"><td colspan="${cols}">${plural(folded, 'more step')} recorded no cost and no repeats.</td></tr>` : '');
  }).join('') : null;
  // a finding whose step the table doesn't have (an older or a partial result) is never lost: it is listed after the steps
  const other = rest.length ? `${steps.length ? `<tr class="agent"><th colspan="${cols}" scope="rowgroup">More findings</th></tr>` : ''}${rest.map(i => finding(i, true)).join('')}` : '';
  q('steps').querySelector('tbody').innerHTML = (grouped ?? shown.map(row).join('')) + other + (steps.length > listed.length && !saves ? `<tr class="more"><td colspan="${cols}">${showAllSteps
      ? `<button class="link" type="button" data-steps="less">Hide the steps with no cost and no repeats</button>`
      : `${plural(steps.length - listed.length, 'more step')} recorded no cost and no repeats. <button class="link" type="button" data-steps="all">Show them</button>`}</td></tr>` : '');
}

// Openly7's brand bar and footer: shown when the host asks (profiler-client open and app, `brand: true`);
// a host with its own Openly7 header, like the signed-in site, leaves them hidden
const FOOT = `
  <p class="brandfoot" data-r="brandFoot" hidden><b>Openly7</b> · AI Agent Profiler beta · Your traces stay on your machine; Openly7 sees pseudonyms only.</p>`;
const HEAD = `
  <div class="brandbar" data-r="brand" hidden><span class="o7">Openly<b>7</b></span><span class="prod">AI Agent Profiler</span><span class="beta">beta</span></div>
  <button class="back" type="button" data-r="back" hidden>← All workflows</button>
  <div class="sheet-head">
    <div class="title">
      <div class="grade mini" data-r="grade" hidden><b data-r="gradeLetter"></b></div>
      <div><h2 data-r="name" tabindex="-1"></h2><div class="when" data-r="meta"></div>
        <span class="restored" data-r="restored" hidden>Names restored on this machine only</span></div>
    </div>
    <div class="tools"></div>
  </div>`;

// the workflow report's parts: the full sheet draws them in this order; the dataset's Workflows tab puts them
// in nested tabs (WF_SHEET). Both keep every slot, so the same render fills either.
const S_TOP = `
  <div class="lead" data-r="lead" hidden>
    <p class="head" data-r="head"></p>
    <p class="sub" data-r="sub"></p>
    <p class="why check" data-r="checkSplit" hidden></p>
    <p class="why sv-wait" data-r="held" hidden></p>
    <div class="why mkey" data-r="moneyKey"></div>
  </div>
  <div class="why legend" data-r="legend"></div>
  <ul class="risks" data-r="risks" hidden aria-label="Findings by risk"></ul>
  <p class="notes" data-r="notes"></p>
  <p class="totals" data-r="totals"></p>
  <p class="scope" data-r="scope" hidden></p>
  <p class="scope" data-r="agentcount" hidden></p>
  <section class="says">
    <h3>What your report says</h3>
    <ul data-r="says"></ul>
  </section>`;
const S_MAP = `
    <div class="mapbox" data-r="map"></div>
    <p class="why" data-r="mapWhy"></p>
    <div class="stepsof" data-r="stepsOf" hidden>
      <h4 data-r="stepsOfName"></h4>
      <div class="mapbox" data-r="stepMap"></div>
      <p class="why" data-r="stepWhy"></p>
    </div>
    <div class="events" data-r="events" hidden></div>`;
const S_HANDOFFS = `
    <table class="tbl" data-r="handoffs">
      <thead><tr><th>From</th><th>To</th><th>Kind</th><th class="num">Runs</th><th class="num">Share</th><th>What to do</th></tr></thead>
      <tbody></tbody>
    </table>`;
const S_FIRST = `
    <h3>Do these first</h3>
    <div data-r="first"></div>`;
const S_BETWEEN = `
    <h3>Between agents</h3>
    <p class="why">Calls more than one agent makes in the same run, with the same input and the same result. One fetch could serve them all.</p>
    <div data-r="between"></div>`;
const S_MONEY = `
    <h3>Costs and findings</h3>
    <p class="why" data-r="stepsWhy" hidden>What each step cost and what you can save on it. Open a step’s findings to see what to change.</p>
    <p class="why check" data-r="checkStrip" hidden></p>
    <p class="keys" aria-hidden="true"><span class="key"><b></b>Spend</span><span class="key"><b class="rep"></b>Spent on repeats</span></p>
    <p class="why" data-r="answers" hidden></p>
    <label class="only" data-r="onlySaves" hidden><input type="checkbox"> Only steps with findings, most saving first</label>
    <table class="tbl" data-r="steps">
      <thead></thead>
      <tbody></tbody>
    </table>
    <p class="why">Each % is that step's share of the workflow's total spend. <code>llm_call ← X</code> is the model deciding what to do after X. A tool's cost includes the LLM calls that chose it, so those dollars also appear in the <code>llm_call</code> rows: rows overlap, and their % don't add up to 100. A dash: the trace records no cost for that step, as for most tool calls.</p>
    <p class="why">Repeats are calls with the same input and the same result as an earlier call.</p>
    <p class="why" data-r="savesWhy" hidden>“Can save” counts each call once, so it adds up to the headline. A finding on several steps is under its first one. Greyed findings aren’t counted: each says why.</p>`;
const S_GAPS = `
    <h3>What the report couldn't see</h3>
    <dl class="gaps" data-r="gaps"></dl>`;
const SHARE_WHY = 'Share: of the runs that reach where the handoff starts. A route under 10% of runs is not drawn on the map.';

// the answer and its graphs, then the method, closed until the reader opens it
const S_CAPACITY = `<div data-r="capTop"></div>
      <details class="cap-how"><summary>How this was worked out</summary><div data-r="capBody"></div></details>`;
const SHEET = HEAD + S_TOP + `
  <section class="map">
    <h3>How your workflow runs</h3>` + S_MAP + `
    <details class="capacity" data-r="capacity" hidden>
      <summary>Capacity view for this workflow</summary>
      ` + S_CAPACITY + `
    </details>
  </section>
  <section class="handoffs" data-r="handoffSection" hidden>
    <h3>Handoffs</h3>` + S_HANDOFFS + `
    <p class="why">${SHARE_WHY}</p>
  </section>
  <section class="amprint" data-r="amPrint" hidden></section>
  <section class="first" data-r="firstSection" hidden>` + S_FIRST + `
  </section>
  <section class="between" data-r="betweenSection" hidden>` + S_BETWEEN + `
  </section>
  <section class="allfind">` + S_MONEY + `
  </section>
  <section data-r="gapsSection">` + S_GAPS + `
  </section>` + FOOT;

// the Workflows tab's explanations, at the top of their nested tabs
const HANDOFFS_INTRO = `<div class="intro">
  <p><b>Which agent hands work to which, and where you can save.</b> If the LLM always picks the same agent, a rule may do the job. If work goes back to an earlier agent, you pay for those steps again.</p></div>`;
// the nested tabs of the Workflows tab, in order: id, label. The heat map covers every workflow, so it is there only
// when there are several to compare (heatHtml)
const WF_TABS = [['first', 'Do these first'], ['map', 'How your workflow runs'], ['handoffs', 'Handoffs'], ['money', 'Costs and findings'], ['heat', 'Heat map'],
  ['capacity', 'Capacity']];
const NOTHING = label => `<p class="why nothing"><b class="on-paper">${label}: </b>Nothing to show here for this workflow.</p>`;  // on paper no tab names it
// `uid` starts the ids that tie each tab to its panel, so the copies drawn for paper have ids of their own.
// one workflow's report in the Workflows tab: its header and top lines are kept (the render fills them) but never shown
const WF_SHEET = uid => `
  <div hidden>` + HEAD + S_TOP + FOOT + `</div>
  <div class="wf-wrap"><div class="wf-body">
  <div class="wf-tabs" role="tablist" aria-label="Workflow report" data-r="wfTabs">${WF_TABS.map(([id, label], i) =>
    `<button type="button" role="tab" id="${uid}-tab-${id}" data-nest="${id}" aria-controls="${uid}-${id}" aria-selected="${!i}"${i ? ' tabindex="-1"' : ''}>${label}</button>`).join('')}</div>
  <div role="tabpanel" id="${uid}-first" aria-labelledby="${uid}-tab-first" class="nest" data-r="nest-first">
    <section class="first" data-r="firstSection" hidden>` + S_FIRST + `
    </section>` + NOTHING('Do these first') + `
  </div>
  <div role="tabpanel" id="${uid}-map" aria-labelledby="${uid}-tab-map" class="nest" data-r="nest-map" hidden>
    <section class="map">
      <h3>How your workflow runs</h3>` + S_MAP + `
    </section>
    <section class="amprint" data-r="amPrint" hidden></section>
  </div>
  <div role="tabpanel" id="${uid}-handoffs" aria-labelledby="${uid}-tab-handoffs" class="nest" data-r="nest-handoffs" hidden>
    <section class="handoffs" data-r="handoffSection" hidden>
      <h3>Handoffs</h3>` + HANDOFFS_INTRO + S_HANDOFFS + `
      <p class="why">${SHARE_WHY}</p>
    </section>` + NOTHING('Handoffs') + `
  </div>
  <div role="tabpanel" id="${uid}-money" aria-labelledby="${uid}-tab-money" class="nest" data-r="nest-money" hidden>
    <section class="allfind">` + S_MONEY + `
    </section>
    <section class="between" data-r="betweenSection" hidden>` + S_BETWEEN + `
    </section>
    <section data-r="gapsSection">` + S_GAPS + `
    </section>
  </div>
  <div role="tabpanel" id="${uid}-heat" aria-labelledby="${uid}-tab-heat" class="nest none" data-r="nest-heat" hidden></div>
  <div role="tabpanel" id="${uid}-capacity" aria-labelledby="${uid}-tab-capacity" class="nest" data-r="nest-capacity" hidden>
    <section class="capacity" data-r="capacity" hidden>
      <h3>Capacity</h3>
      ` + S_CAPACITY + `
    </section>
  </div>
  </div></div>`;

// With `showEvent` (the report's path on this machine), a map step lists a few of its calls, each with the
// profiler-client command that prints its original record. The page runs nothing itself.
const shellQuote = s => `'${String(s).replace(/'/g, `'\\''`)}'`;

function exampleCalls(data) {
  const examples = new Map();
  for (const e of data.graph?.edges || []) {
    const ids = examples.get(e.to) || new Set();
    for (const x of e.evidence_sample || []) if (ids.size < 5) ids.add(x.event_id);
    examples.set(e.to, ids);
  }
  return examples;
}

function showCalls(q, step, calls, reportPath) {
  const panel = q('events'), ids = [...calls];
  panel.innerHTML = `<p><b>${stepName(step)}</b>: ${plural(ids.length, 'example call')}. On this machine, each command prints the call's original record from your trace file.</p>` +
    `<ul>${ids.map(x => `<li><code>profiler-client show-event ${esc(shellQuote(reportPath))} ${esc(x)}</code> <button type="button" class="link" data-copy>Copy</button></li>`).join('')}</ul>`;
  panel.hidden = false;
}

function wireEvents(q, data, reportPath) {
  const examples = exampleCalls(data);
  const show = g => showCalls(q, g.dataset.step, examples.get(g.dataset.node), reportPath);
  for (const g of q('map').querySelectorAll('g[data-node]')) {
    if (!examples.get(g.dataset.node)?.size) continue;
    g.classList.add('pick');
    g.setAttribute('tabindex', '0');
    g.setAttribute('role', 'button');
    g.setAttribute('aria-label', `Example calls of ${g.dataset.step}`);
    g.addEventListener('click', () => show(g));
    g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); show(g); } });
  }
  if (q('map').querySelector('g.pick')) q('map').querySelector('.legend.kinds')?.insertAdjacentHTML('beforeend', '<span>Click a step to look up example calls</span>');
}

function wireCopy(q) {
  q('events').addEventListener('click', e => {
    const b = e.target.closest('button[data-copy]');
    if (!b) return;
    const code = b.previousElementSibling;
    // the clipboard can be refused on a local file: then select the command for the user to copy
    navigator.clipboard?.writeText(code.textContent).then(() => { b.textContent = 'Copied'; },
      () => getSelection().selectAllChildren(code)) ?? getSelection().selectAllChildren(code);
  });
}


// the headline: how much of this workflow's spend went to calls the findings could remove, each call counted once
function renderLead(q, data) {
  const r = data.summary?.replaceable, cost = data.summary?.totals?.cost || 0, spent = spendKind([data]), uncosted = uncostedCalls([data]);
  q('lead').hidden = !r;
  if (!r) return;
  renderHeld(q('held'), data.summary?.held_unrecorded, uncosted);
  renderMoneyKey(q, spent, !!checkEntries(data));
  q('moneyKey').hidden = !cost;
  const what = 'a rule, a script or a cache could replace';
  const found = `from ${plural(r.findings, 'finding')}, each call counted once`;
  if (!cost) {
    q('head').textContent = `No cost is recorded for this workflow, so the report can’t say how much of it went to calls ${what}.`;
    q('sub').textContent = '';
  } else if (uncosted) {  // what the calls left out cost is unknown: no share, and no "found nothing"
    q('head').innerHTML = r.cost ? `<b>${money(r.cost)}</b>${kind('candidate')} of this workflow’s spend went to calls ${what}.`
      : `The cost of ${uncosted.all ? '' : 'some of '}this workflow’s LLM calls is missing.`;
    q('sub').innerHTML = `${esc(uncostedText(uncosted))} The spend it can see is ${money(cost)}${kind(spent)}.`;
  } else if (!r.cost) {
    q('head').textContent = `The report found no calls in this workflow that ${what}.`;
    q('sub').innerHTML = `It cost ${money(cost)}${kind(spent)} in this dataset.`;
  } else if (r.cost >= 50) {
    q('head').innerHTML = `<b>${money(r.cost)}</b>${kind('candidate')} of the ${money(cost)}${kind(spent)} this workflow cost went to calls ${what}.`;
    q('sub').textContent = `That is ${share(r.cost, cost)} of this workflow’s spend in this dataset, ${found}.`;
  } else {  // a small sum reads as nothing: lead with the share
    q('head').innerHTML = `<b>${share(r.cost, cost)}</b> of this workflow’s spend went to calls ${what}.`;
    q('sub').innerHTML = `${money(r.cost)}${kind('candidate')} of ${money(cost)}${kind(spent)} in this dataset, ${esc(found)}.`;
  }
  renderCheckSplit(q, data);
}

// savings held out of the headline because the trace didn't record what the model chose (the server's
// held_unrecorded): shown beside it, so a run that records no model output never reads as a bare 0%
// With LLM calls that have no cost, the share of the spend in its text isn't known either.
function renderHeld(el, held, uncosted) {
  el.hidden = !held?.text;
  const text = held?.text && uncosted ? held.text.replace(/ \([^()]*% of spend\)/, '') : held?.text;
  el.innerHTML = text ? `<span class="pill review">Held for review</span> ${esc(text)}` : '';
}

// three tiles under the headline, one per risk, each with its label in text (never color alone). The
// savings are the headline's findings only, so they add up to it; a high-risk finding is counted, not priced.
const RISK_TILES = [
  ['low', 'Low risk', 'Replay it against past calls before you change anything.'],
  ['medium', null, 'Check the reasons against the agent’s code first.'],
  ['high', null, 'Find the cause before changing this step.'],
];
// findings that overlap one counted in the headline are listed, not counted again, so a tile can list more
// findings than the headline counts; say how many it counts (older results have no counted figure)
const inHeadline = t => t.counted == null || t.counted === t.count ? '' : `, ${t.counted ? count(t.counted) : 'none'} in the headline`;
// an empty tile says what its emptiness means, not just "0 findings". The server marks a finding high risk only
// when a step's result changes for the same input, so no high-risk finding means no step did
// -- unless the inputs weren't recorded (a trace with metadata only): then "same input" can't be checked at all
const EMPTY_TILE = {
  low: () => 'None yet: every finding needs a check first. More runs, or steps declared read-only, can make one low risk.',
  medium: () => 'None.',
  high: (runs, { unrecorded = 0, workflows = 1 } = {}) => unrecorded >= workflows
    ? 'Can’t be checked: the inputs to these steps weren’t recorded.'
    : unrecorded
      ? `Nothing to investigate where inputs were recorded. In ${count(unrecorded)} of ${plural(workflows, 'workflow')} they weren’t, so it can’t be checked there.`
      : `Nothing to investigate: no step gave different results for the same input${runs ? ` in ${plural(runs, 'run')}` : ''}.`,
};
// a workflow whose tool calls carry no real inputs: whether the same input gives different results can't be checked
const inputsUnrecorded = rep => gapsOf(rep || {}).some(g => g.key === 'tool_input' && g.status === 'missing');
const INVESTIGATE_SHOWN = 5;
// the steps behind the high-risk findings, one line each, so an engineer knows where to look
function investigateList(found, many) {
  const steps = new Map();
  for (const { wf, f } of found) {
    const step = (f.nodes || [])[0] ?? f.title, key = `${wf}\u0000${step}`;
    if (!steps.has(key)) steps.set(key, { wf, step, n: 0, own: false });
    const s = steps.get(key);
    s.n++;
    s.own ||= f.type === 'REVIEW_HIDDEN_STATE';
  }
  // the step whose own result changes first; a repeat that is only unsafe because results change elsewhere after
  const all = [...steps.values()].sort((a, b) => b.own - a.own || b.n - a.n);
  const line = s => `<li>${stepName(s.step)}${many ? ` <span class="k">· ${stepName(s.wf)}</span>` : ''}: ` +
    `${s.own ? 'gives different results for the same input' : 'repeats a result, but results change for the same input elsewhere'}` +
    `${s.n > 1 ? ` <span class="k">(${count(s.n)} findings)</span>` : ''}</li>`;
  const more = all.length - INVESTIGATE_SHOWN;
  return `<ul class="inv">${all.slice(0, INVESTIGATE_SHOWN).map(line).join('')}</ul>` +
    (more > 0 ? `<p class="k">And ${plural(more, 'more step')}, in each workflow’s Costs and findings.</p>` : '');
}
// found: [{ wf, f }] for every finding these totals count, to name the high-risk ones; runs: for the empty tiles;
// recorded: { unrecorded, workflows }, how many of the workflows lack their inputs
function renderRisks(q, totals, labels = {}, { found = [], runs = 0, recorded } = {}) {
  q('risks').hidden = !totals;
  if (!totals) return;
  const high = found.filter(x => x.f.risk === 'high'), many = new Set(found.map(x => x.wf)).size > 1;
  q('risks').innerHTML = RISK_TILES.map(([risk, name, act]) => {
    const t = totals[risk] || { count: 0, saving: 0 };
    const head = `<li class="tile" data-risk="${risk}"><h3>${esc(name || labels[risk] || risk)}</h3>` +
      (name && labels[risk] ? `<p class="k">${esc(labels[risk])}</p>` : '');
    if (!t.count) return `${head}<p class="empty">${esc(EMPTY_TILE[risk](runs, recorded))}</p></li>`;
    const figure = risk === 'high' ? '' : `<p class="fig">${t.saving ? `${money(t.saving)}${kind('candidate')} <span class="k">in this dataset</span>` : 'No saving counted'}</p>`;
    const list = risk === 'high' && high.length ? investigateList(high, many) : '';
    return `${head}${figure}<p>${plural(t.count, 'finding')}${inHeadline(t)}</p>${list}<p class="k">${esc(act)}</p></li>`;
  }).join('');
}

// the risk label, then the reasons the evidence line doesn't already give (those quote the call count)
const riskLine = (n, labels) => {
  const why = (n.risk_reasons || []).filter(r => !new RegExp(`\\b${n.observations}\\b`).test(r));
  return `${labels[n.risk] || n.risk}${why.length ? `: ${why.join('; ')}` : ''}.`;
};

const HELD = {
  overlap: 'Not in the headline: a larger finding already counts these calls.',
  no_saving: 'No saving counted.',
  needs_review: 'Not in the headline: needs review. The model still answers the calls the rule doesn’t cover.',
  unrecorded: 'Not in the headline: what the model chose wasn’t recorded; send traces that include model outputs to confirm.',
};
// the server's reason for holding a finding whose model choice wasn't recorded, by finding type
const HELD_UNRECORDED = {
  CONDITIONAL_LLM_BYPASS: 'What the model chose here wasn\'t recorded; send traces that include its output to confirm.',
  EXTRACT_DETERMINISTIC_SUBSTEP: 'Some steps between these weren\'t recorded in full; send traces that include model inputs and outputs to confirm.',
};
const heldWhy = r => r.held_out === 'unrecorded' && HELD_UNRECORDED[r.type]
  ? `Not in the headline: ${HELD_UNRECORDED[r.type]}` : HELD[r.held_out] || '';
// the findings of each step, as places in data.summary.findings: the ones the headline counts first, then the largest. A
// finding belongs to the first of its steps; its agent, when the list doesn't name it, is the one of the same
// opportunity, each taken once (`oppOf`). `rest`: the findings whose step the table doesn't have
function findingsByStep(data, steps) {
  const list = data.summary?.findings || [], opps = data.summary?.opportunities || [], taken = new Set(), oppOf = new Map(), rows = new Map(), rest = [], placed = new Map();
  const turns = (data.summary?.next_steps || []).flatMap(n => (n.turns || []).map(t => ({ ...t, agent: n.agent })));
  const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  list.forEach((f, i) => {
    const o = opps.find(x => !taken.has(x) && x.type === f.type && x.observations === f.observations && same(x.nodes, f.nodes) && same(x.saving, f.saving) &&
      (f.agent == null || x.identity?.agent == null || x.identity.agent === f.agent));
    if (o) { taken.add(o); oppOf.set(i, o); }
    const node = (f.nodes || [f.title])[0], named = steps.filter(x => x.node === node);
    const agent = f.agent ?? o?.identity?.agent ?? turns.find(t => t.title === node && t.saving === f.saving)?.agent;
    // several agents have a step of this name and nothing says whose it is: the one whose cost, less what is already
    // under it, the saving fits most closely, as a step never saves more than it cost
    const room = x => (x.total_cost || 0) - (placed.get(x) || 0) - (f.saving || 0);
    const s = named.find(x => x.agent === agent) || (named.length > 1 && f.saving
      ? named.filter(x => room(x) >= -1e-9).sort((a, b) => room(a) - room(b))[0] : null) || named[0];
    if (s && f.counted) placed.set(s, (placed.get(s) || 0) + (f.saving || 0));
    if (s) rows.set(s, [...(rows.get(s) || []), i]); else rest.push(i);
  });
  const order = (a, b) => !!list[b].counted - !!list[a].counted || (list[b].saving || 0) - (list[a].saving || 0) || a - b;
  for (const at of [...rows.values(), rest]) at.sort(order);
  return { rows, rest, oppOf };
}

// a finding's line in the steps table: what to change, the evidence, the risk and the saving; a held-out one says why it
// isn't counted. Paper has nothing to click, so a closed step's findings are drawn too, for print only (no data-row:
// a link never goes to one)
function findingRows(q, data, cols, declare, oppOf) {
  const rows = data.summary?.findings || [], labels = data.summary?.risk_labels || {};
  const checks = rows.length ? checkEntries(data) : null, checkOf = new Map((checks || []).map(e => [e.row, e]));
  q('stepsWhy').hidden = q('savesWhy').hidden = !rows.length;
  q('checkStrip').hidden = !checks;
  if (checks) q('checkStrip').textContent = `Held-out check: ${SPLIT.map(([k, label]) =>
    `${count(checks.filter(e => checkState(e.result) === k).length)} ${k === 'passed' ? 'passed' : k === 'failed' ? 'failed' : label.toLowerCase()}`).join(', ')}.`;
  // held out until its step is declared read-only: the question, and the host's button or how to answer it. A finding a
  // counted one covers isn't asked about: declaring it would change nothing
  const why = (r, i) => r.counted ? '' : rows[r.covered_by]?.counted ? esc(HELD.overlap) : r.held_out !== 'declaration' ? esc(heldWhy(r))
    : `<b>Does this step only read?</b> ${declare ? `<button type="button" class="btn-map" data-declare="${i}">Declare it read-only</button>`
      : 'Not in the headline until you say so: declare it read-only (Tell us about the agent), then analyze again.'}`;
  return (i, onScreen) => {
    const r = rows[i], note = why(r, i), o = oppOf.get(i), agents = o ? sharedBy(o) : [];
    return `<tr${onScreen ? ` data-row="${i}"` : ''} class="${['finding', !r.counted && 'held', !onScreen && 'print-row'].filter(Boolean).join(' ')}"><td colspan="${cols}"><div class="fi">` +
      `<div class="fi-what"><b>${esc(title(r))}</b><span class="note">${(r.nodes || [r.title]).map(stepName).join(' → ')}</span>` +
      `<span class="fi-ev">${esc(evidenceOf(r))}</span>${agents.length > 1
        ? `<span class="fi-ev">Agents: ${agents.map(stepName).join(' · ')}${o.action ? `. ${shortHashes(o.action)}.` : ''}</span>` : ''}${checkDetail(checkOf.get(i))}${note ? `<span class="note readq">${note}</span>` : ''}</div>` +
      `<div class="fi-risk">${esc(labels[r.risk] || r.risk)}</div><div class="fi-save">${r.saving ? `<b>${money(r.saving)}</b>` : '—'}</div></div></td></tr>`;
  };
}

// "Do these first": the server's next steps, at most three
function renderFirst(q, data, onMap, at = 'page') {
  const steps = data.summary?.next_steps, labels = data.summary?.risk_labels || {};
  q('firstSection').hidden = !Array.isArray(steps);
  if (!Array.isArray(steps)) return;
  if (!steps.length) {
    const gaps = gapsOf(data);
    q('first').innerHTML = `<p class="nothing">The report found nothing to change yet${gaps.length
      ? `. Your data is missing ${esc(gaps.map(g => g.label).join(', '))}, so it may have missed some: ${SEE_GAPS[at]}.` : '.'}</p>`;
    return;
  }
  // one card per step: findings on the same calls (a cache and a rule) are options for one saving, not two savings
  // a "replay" option with exactly one entry of its type, steps and slice shows that entry's badge instead
  const checks = checkEntries(data), same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  const checkOf = o => {
    if (!checks || o.step !== 'replay') return null;
    const m = checks.filter(e => e.type === o.type && same(e.nodes, o.nodes) && same(e.where, o.where));
    return m.length === 1 && CHECK_HEAD[m[0].result] ? m[0] : null;
  };
  const cards = [];
  steps.forEach((n, i) => {
    const key = `${(n.nodes || [n.title]).join(' ')} ${n.agent || n.identity?.agent || ''}`, card = cards.find(c => c.key === key);
    if (card) card.opts.push(n); else cards.push({ key, i, opts: [n] });
  });
  q('first').innerHTML = `<ol>${cards.map(({ i, opts: [n, ...more] }) => {
    if (n.turns) return turnsCard(n, i, labels, onMap);
    const saving = Math.max(0, ...[n, ...more].map(o => o.saving || 0));
    const opt = o => { const e = checkOf(o); return `<p>${esc(evidenceOf(o))}</p>${e ? `<p class="do check">${checkBadge(e)}</p>` : o.do ? `<p class="do">${esc(o.do)}</p>` : ''}<p class="risk">${esc(riskLine(o, labels))}</p>`; };
    return `<li class="card">
    <p class="top"><span class="stepl${NEW_LOOK && n.step === 'investigate' ? ' invest' : ''}">${esc(checkOf(n) ? 'Held-out check' : STEP[n.step] || n.step)}</span><span class="cost">${saving ? `${money(saving)} <span class="k">in this dataset</span>` : 'No saving counted'}</span></p>
    <h4>${esc([n, ...more].map((o, j) => { const t = title(o); return j ? t.charAt(0).toLowerCase() + t.slice(1) : t; }).join(', or '))}</h4>
    <p class="where">${(n.nodes || [n.title]).map(stepName).join(' → ')}</p>
    ${more.length ? [n, ...more].map(o => `<h5>${esc(title(o))}</h5>${opt(o)}`).join('') + '<p class="k">Either one saves the same calls: the amount is counted once.</p>' : opt(n)}
    ${findingNodes(n).some(id => onMap.has(id)) ? `<button type="button" class="btn-map" data-first="${i}">Show on the map</button>` : ''}
  </li>`;
  }).join('')}</ol>`;
}

// one agent's unnamed LLM turns (named by the step they came after), each always making the same choice:
// one card, as one place in that agent's prompt to change; different calls, so their amounts add up
function turnsCard(n, i, labels, onMap) {
  return `<li class="card">
    <p class="top"><span class="stepl">${esc(STEP[n.step] || n.step)}</span><span class="cost">${n.saving ? `${money(n.saving)} <span class="k">in this dataset</span>` : 'No saving counted'}</span></p>
    <h4>${esc(title(n))}: ${esc(plural(n.turns.length, 'LLM turn'))} of ${stepName(n.agent)}</h4>
    <ul>${n.turns.map(t => `<li><span class="where">${stepName(t.title)}</span> ${esc(evidenceOf({ type: n.type, observations: t.observations }))}${t.saving ? ` ${money(t.saving)}.` : ''}</li>`).join('')}</ul>
    ${n.do ? `<p class="do">${esc(n.do)}</p>` : ''}<p class="risk">${esc(riskLine(n, labels))}</p>
    ${findingNodes(n).some(id => onMap.has(id)) ? `<button type="button" class="btn-map" data-first="${i}">Show on the map</button>` : ''}
  </li>`;
}

// "Between agents": each finding a call more than one agent repeats within a run, naming the agents
function renderBetween(q, data) {
  // those the steps table lists are said there; what is left is one the server's list leaves out, or an older result
  const keyOf = o => `${o.type} ${rowOf(o)}`, said = new Set([...findingsByStep(data, []).oppOf.values()].map(keyOf));
  const found = (data.summary?.opportunities || []).filter(o => sharedBy(o).length > 1 && !said.has(keyOf(o)));
  const seen = new Set(), rows = found.filter(o => {  // one card per step: a cache finding per agent shares its note
    const key = keyOf(o);
    return !seen.has(key) && seen.add(key);
  });
  q('betweenSection').hidden = !rows.length;
  q('between').innerHTML = rows.length ? `<ol>${rows.map(o => {
    const agents = sharedBy(o), runs = o.type === 'CROSS_AGENT_DUPLICATE' ? o.observations : o.between_agents.runs;
    const time = o.repeated_latency_ms ? `, ${(o.repeated_latency_ms / 1000).toLocaleString(undefined, { maximumFractionDigits: 1 })} s` : '';
    return `<li class="card">
    <p class="top"><span class="stepl">${esc(title(o))}</span><span class="cost">${o.saving ? `${money(o.saving)} <span class="k">in this dataset</span>` : 'No dollar cost recorded'}</span></p>
    <h4>${stepName(rowOf(o))}</h4>
    <p class="where">${agents.map(stepName).join(' · ')}</p>
    <p>${esc(`The same call by ${plural(agents.length, 'agent')} in ${plural(runs, 'run')}`)}${o.type === 'CROSS_AGENT_DUPLICATE'
      ? esc(`: ${plural(o.repeated_calls, 'repeated call')}${time}.`) : esc('. Its result also repeats across runs, so reusing it covers these calls too.')}</p>
    <p class="do">${shortHashes(o.action || '')}.</p>
  </li>`;
  }).join('')}</ol>` : '';
}

// select steps on the map as it is drawn now
const pickOnMap = (q, ids) => q('map').querySelectorAll('g[data-node]').forEach(g => g.classList.toggle('sel', ids.has(g.dataset.node) || ids.has(g.dataset.step)));

// highlight these steps' rows in the steps table and go to them, listing the steps it leaves out if one is among them.
// In the Workflows tab the table is in another nested tab: `nest` opens it first, as a hidden row can't be scrolled to
function showStepRows(q, data, ids, nest) {
  const rows = () => [...q('steps').querySelectorAll('tr[data-node]')].filter(tr => ids.has(tr.dataset.node));
  let found = rows();
  const missing = () => new Set(found.map(tr => tr.dataset.node)).size < ids.size;
  if (missing() && STEPS_VIEW.get(q('steps')).saves) {  // only the steps with findings are listed: list the others too
    renderSteps(q, data, { saves: false });
    found = rows();
  }
  if (missing() && q('steps').querySelector('button[data-steps="all"]')) {
    renderSteps(q, data, { all: true });
    found = rows();
  }
  q('steps').querySelectorAll('tr.hl').forEach(tr => tr.classList.remove('hl'));
  found.forEach(tr => tr.classList.add('hl'));
  if (nest) nest('money');
  found[0]?.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

// a marked map step shows its rows in the table
function wireMarks(q, data, marks, nest) {
  const groups = [...q('map').querySelectorAll('g[data-node]')];
  const showRows = (id, to) => {
    pickOnMap(q, new Set([id, ...(marks.get(id).peers || [])]));
    showStepRows(q, data, marks.get(id).rows, to);
  };
  for (const g of groups.filter(g => marks.has(g.dataset.node))) {
    const id = g.dataset.node, events = g.classList.contains('pick');
    g.classList.add('pick');
    g.setAttribute('tabindex', '0');
    g.setAttribute('role', 'button');
    g.setAttribute('aria-label', `${g.dataset.step}, ${g.dataset.marks}: show its rows in the table${events ? ' and example calls' : ''}`);
    // a step that also lists its example calls under the map stays on the map: opening the table's tab would hide them
    const to = events ? null : nest;
    g.addEventListener('click', () => showRows(id, to));
    g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); showRows(id, to); } });
  }
}

// ---- the agent map: a workflow that runs through more than one agent opens with one box per agent and
// one per LLM decision between them, at the positions graph.agent_graph.layout worked out. Selecting a box
// fills the details panel; the busiest boxes are numbered hot spots, with a button each under the map.
const AM_FILL = [0.05, 0.15, 0.3];  // four fill steps by share of spend: under 5%, 5-15%, 15-30%, 30% and over
const AM_HOT = 5, AM_HOT_MIN = 0.05;
const fillOf = s => AM_FILL.filter(t => (s || 0) >= t).length;
// a name on lines of at most `max` characters, broken after a hyphen or an underscore; never cut
const wrapName = (name, max) => {
  const lines = [];
  let cur = '';
  for (const part of String(name).split(/(?<=[-_ ])/)) {
    if (cur && (cur + part).length > max) { lines.push(cur); cur = part; } else cur += part;
  }
  return [...lines, cur];
};
const amPct = s => share(s || 0, 1);

function agentMapModel(data) {
  const ag = data.graph.agent_graph, nodes = data.graph.nodes || [], total = data.summary?.totals?.cost;
  const shareOf = (cost, stored) => total ? (cost || 0) / total : stored;  // the same sum as the table's
  const byId = new Map(nodes.map(n => [n.id, n]));
  const marks = marksOf(data, byId);
  const hosted = ag.agents.some(a => HAS_HASH.test(a.id));
  const agentNo = new Map(ag.agents.map((a, i) => [a.id, i + 1]));
  const agentName = id => hosted ? `Agent ${agentNo.get(id)}` : id;
  const stepTitle = id => String(id).startsWith(LLM_AFTER) ? `LLM call after ${shortId(String(id).slice(LLM_AFTER.length))}` : shortId(id);
  const items = new Map();
  for (const a of ag.agents) {
    const kinds = new Set(a.step_ids.flatMap(s => [...(marks.get(s)?.kinds || [])]));
    items.set(a.id, { id: a.id, type: 'agent', name: agentName(a.id), sub: hosted ? shortId(a.id) : '', share: shareOf(a.cost, a.share), cost: a.cost, kinds, a });
  }
  for (const d of ag.decisions) {
    // a pseudonymous decision is named after the agents whose results it reads
    const reads = ag.links.filter(x => x.kind === 'reads' && x.decision === d.id).map(x => agentNo.get(x.from_agent)).sort((x, y) => x - y);
    const name = hosted && HAS_HASH.test(d.id) && reads.length ? `After Agent${reads.length > 1 ? 's' : ''} ${reads.join(' + ')}` : stepTitle(d.id);
    items.set(d.id, { id: d.id, type: 'decision', name, sub: name === stepTitle(d.id) ? '' : shortId(d.id), share: shareOf(d.cost, d.share), cost: d.cost, kinds: new Set(marks.get(d.id)?.kinds || []), d });
  }
  // findings, each with the server's next step for it (risk and what to do) where there is one
  const steps = data.summary?.next_steps || [];
  const findings = (data.summary?.opportunities || []).map(o => ({ ...o, next: steps.find(n => n.type === o.type && rowOf(n) === rowOf(o)) }));
  for (const n of steps) if (!findings.some(o => o.next === n)) findings.push({ ...n, next: n });
  const agentOfStep = step => [...new Set(nodes.filter(n => stepOf(n) === step && n.agent).map(n => n.agent))];
  for (const it of items.values()) {
    const once = new Map();
    it.findings = findings.filter(o => {
      const on = findingNodes(o);
      if (it.type === 'decision') {  // its step, made by its agent ("handoff @ card-activation" is card-activation's handoff)
        const node = byId.get(it.id);
        return on.includes(it.id) || (!!node?.agent && o.type !== 'EXTRACT_DETERMINISTIC_SUBSTEP' && on.includes(stepOf(node)) && (!o.identity?.agent || o.identity.agent === node.agent));
      }
      const mine = new Set(it.a.step_ids.map(s => stepOf(byId.get(s) || { id: s })));
      // a finding that names no agent is its only if all its steps are its own: every agent here has a "handoff"
      return o.identity?.agent ? on.some(s => mine.has(s)) && (o.identity.agent === it.id || sharedBy(o).includes(it.id))
        : sharedBy(o).length ? sharedBy(o).includes(it.id) : !!o.nodes?.length && o.nodes.every(s => mine.has(s));
    }).filter(o => {
      const key = `${o.type} ${(o.nodes || [o.title]).join(' ')}`, was = once.get(key);
      if (was) { was.observations = (was.observations || 0) + (o.observations || 0); return false; }
      once.set(key, o = { ...o });
      return true;
    }).map(o => once.get(`${o.type} ${(o.nodes || [o.title]).join(' ')}`));
    it.investigate = it.findings.some(o => o.next?.step === 'investigate') || it.kinds.has('unstable');
  }
  // hot spots: the five largest shares of spend at 5% or more, and anything to investigate; the router's
  // own box holds its decisions' spend too, so it is never one
  const ranked = [...items.values()].filter(it => it.id !== ag.router).sort((x, y) => (y.share || 0) - (x.share || 0) || x.id.localeCompare(y.id));
  const top = new Set(ranked.filter(it => (it.share || 0) >= AM_HOT_MIN).slice(0, AM_HOT));
  const hot = ranked.filter(it => top.has(it) || it.investigate);
  hot.forEach((it, i) => { it.hot = i + 1; });
  // where a finding's step is on the agent map: its decision box, else its agent's box
  const where = step => items.has(step) ? step : agentOfStep(step).find(a => items.has(a));
  // the names the rest of the report uses for the same pseudonyms
  const display = new Map(hosted ? [...items.values()].filter(it => it.sub && /^h:[0-9a-f]+$/.test(it.id)).map(it => [it.id, it.name]) : []);
  // the finding about a decision's own choice (a rule for it, or for part of it), a counted one first: its row in
  // summary.findings, or -1. Those rows name no agent, so where agents share the step, the opportunity it came from tells
  const rows = data.summary?.findings || [], opps = data.summary?.opportunities || [];
  const choiceFinding = id => {
    const node = byId.get(id), step = node ? stepOf(node) : id;
    const mine = f => !node?.step || opps.some(o => o.type === f.type && rowOf(o) === step && o.identity?.agent === node.agent &&
      o.observations === f.observations && (o.action || '') === (f.action || ''));
    const on = rows.filter(f => CHOICE_TYPES.has(f.type) && rowOf(f) === step && mine(f));
    return rows.indexOf(on.find(f => f.counted) || on[0]);
  };
  return { ag, byId, marks, items, hot, hosted, rows, choiceFinding, agentName, decisionName: id => items.get(id)?.name || stepTitle(id), where, display,
           uncosted: uncostedCalls([data]) };
}

// a route's upright stretches, the longest first: [length, x, from y, to y]
const uprights = pts => pts.slice(1).map((p, i) => [Math.abs(p[1] - pts[i][1]), p[0], pts[i][1], p[1]])
  .filter(([len, x], i) => len && x === pts[i][0]).sort((a, b) => b[0] - a[0]);

// puts each link's label where it covers no box and no other label: where it was asked for; else, for a link back,
// further along an upright stretch of its own line; else in the nearest clear room, in the words of `away`, which say
// whose it is. `lines`: every route's points; a moved label keeps off them, so it isn't read as another link's.
// With no clear room anywhere a label is left out: the link's tooltip and the details panel still tell of it
const AM_LINE = 14, AM_CHAR = 7.3;  // the labels' line height and character width (12px mono)
function placeLabels(labels, L, lines) {
  const area = b => [b.x, b.y, b.x + b.w, b.y + b.h];
  // a label on its own line may cross a "run together" frame, but not its title; one moved away stays out of frames
  const frames = L.frames.map(area), taken = [...L.boxes.map(area), ...L.frames.map(f => [f.x + 8, f.y + f.h - 17, f.x + 8 + AM_CHAR * 12, f.y + f.h - 2])];
  const rect = l => {
    const w = AM_CHAR * Math.max(...l.words.map(s => s.length)), x = l.end ? l.x - w : l.x;
    return [x, l.y - 11, x + w, l.y + 4 + AM_LINE * (l.words.length - 1)];
  };
  const hit = (a, b, by = 0) => a[0] < b[2] + by && b[0] < a[2] + by && a[1] < b[3] + by && b[1] < a[3] + by;
  const stretches = pts => pts.slice(1).map(([x, y], i) => [Math.min(x, pts[i][0]), Math.min(y, pts[i][1]), Math.max(x, pts[i][0]), Math.max(y, pts[i][1])]);
  const clear = (l, by) => {
    const r = rect(l);
    return r[0] >= 0 && r[1] >= 0 && r[2] <= L.width && r[3] <= L.height && !taken.some(b => hit(r, b, by));
  };
  const far = (a, b) => Math.hypot(Math.max(0, a[0] - b[2], b[0] - a[2]), Math.max(0, a[1] - b[3], b[1] - a[3]));
  const least = (spots, cost) => spots.reduce((best, l) => { const c = cost(l); return !best || c < best[0] ? [c, l] : best; }, null)?.[1];
  const move = l => {
    const along = l.back ? uprights(l.pts).flatMap(([len, x, y1, y2]) => Array.from({ length: Math.floor(len / 4) + 1 }, (_, i) =>
      ({ ...l, x: x + 6, y: Math.min(y1, y2) + 4 * i }))).filter(s => clear(s, 2)) : [];
    if (along.length) return least(along, s => Math.abs(s.y - l.y));
    const words = l.away || l.words, own = stretches(l.pts), others = lines.filter(p => p !== l.pts).flatMap(stretches);
    // outwards from the link, so that the search ends once everything left is further away than the best spot
    const reach = [0, 1, 2, 3].map(i => (i < 2 ? Math.min : Math.max)(...own.map(o => o[i])));
    const [ox, oy, ow, oh] = rect({ ...l, words, x: 0, y: 0, end: false });
    const away = (from, size, lo, hi, end, start) => Array.from({ length: Math.ceil((end - start) / 4) }, (_, i) => start + 4 * i)
      .map(v => [Math.max(0, v + from - hi, lo - v - size), v]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const ys = away(oy, oh, reach[1], reach[3], L.height, 12), xs = away(ox, ow, reach[0], reach[2], L.width, 4);
    let best = Infinity, spot = null;
    for (const [dy, y] of ys) {
      if (dy > best) break;
      if (y + oy < 0 || y + oh > L.height) continue;
      const row = [0, y + oy, L.width, y + oh], level = [...taken, ...frames].filter(b => hit(row, b, 4));  // only what this row can meet
      const mine = own.filter(o => hit(row, o, 2)), theirs = others.filter(o => hit(row, o, 10));
      for (const [dx, x] of xs) {
        if (Math.hypot(dx, dy) > best) break;
        const r = [x + ox, y + oy, x + ow, y + oh];
        if (r[2] > L.width || level.some(b => hit(r, b, 4))) continue;
        let cost = 0;
        for (const o of mine) if (hit(r, o, 2)) cost += 60;
        for (const o of theirs) if (hit(r, o, 10)) cost += 60;
        if (cost + Math.hypot(dx, dy) > best) continue;
        cost += Math.min(...own.map(o => far(r, o)));
        if (cost < best || (cost === best && (y < spot.y || (y === spot.y && x < spot.x)))) [best, spot] = [cost, { ...l, words, x, y, end: false }];  // a tie: the topmost, then leftmost
      }
    }
    return spot;
  };
  const put = l => { if (l) taken.push(rect(l)); return l; };
  // those that fit where they were asked for keep their place; the others then go round them
  const placed = labels.map(l => clear(l, 0) ? put(l) : null);
  return labels.map((l, i) => placed[i] || put(move(l))).filter(Boolean);
}

function renderAgentMap(q, data, m) {
  const { ag, items, hot } = m, L = ag.layout, runs = data.graph.run_count || 0;
  const rank = new Map(ag.agents.map(a => [a.id, a.rank]));
  // a route past agents that run in between says which it skips: "79% skip compliance-review"
  const skipped = x => {
    const from = x.kind === 'handoff' ? Math.max(-1, ...ag.links.filter(l => l.kind === 'reads' && l.decision === x.decision).map(l => rank.get(l.from_agent) ?? -1)) : rank.get(x.from_agent);
    const past = ag.agents.filter(a => a.id !== ag.router && a.rank > from && a.rank < rank.get(x.to_agent));
    return past.length === 1 ? `skip ${m.agentName(past[0].id)}` : past.length > 1 ? `skip ${past.length} agents` : '';
  };
  const routes = L.routes.map(r => {
    const links = r.links.map(i => ag.links[i]);
    const main = links.find(x => x.kind !== 'reads') || links[0], back = main.mode === 'return';
    const pts = r.points, d = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x},${y}`).join(' ');
    const skip = main.kind === 'reads' || back ? '' : skipped(main);
    const to = r.to.startsWith('together:') ? links.map(x => m.agentName(x.to_agent)).join(' and ') : m.agentName(main.to_agent);
    let label = null;  // its lines, where they start (or, anchored at the end, stop) and the first one's baseline
    if (back) {  // right of its longest upright stretch, on two lines; placeLabels moves it when it has none
      const [, ax, ay, by] = uprights(pts)[0] || [0, pts[0][0], pts[0][1], pts[0][1]];
      const words = main.loop ? [`back: ${runPct(main.loop.share_of_runs)} of runs`, `${main.loop.passes} passes`] : [`back: ${amPct(main.share)}`];
      const away = [`back to ${to}`, main.loop ? `${runPct(main.loop.share_of_runs)} of runs, ${main.loop.passes} passes` : amPct(main.share)];
      label = { words, away, x: ax + 6, y: (ay + by) / 2 + 4 - 7 * (words.length - 1), end: false, back };
    } else if (main.kind !== 'reads') {  // at the route's start: above its first sideways stretch, else beside the line
      const words = [`${amPct(main.share)}${skip ? ` ${skip}` : ''}`], away = [`to ${to}`, ...words];
      const k = pts.findIndex((p, i) => i && pts[i - 1][1] === p[1] && Math.abs(p[0] - pts[i - 1][0]) >= 40);
      if (k > 0) {
        const [[x1, y1], [x2]] = [pts[k - 1], pts[k]], right = x2 > x1;
        label = { words, away, x: x1 + (right ? 4 : -4), y: y1 - 5, end: !right };
      } else {
        const [[x1, y1], [, y2]] = pts;
        label = { words, away, x: x1 + 5, y: y1 + (y2 > y1 ? 14 : -6), end: false };
      }
    }
    const title = main.kind === 'reads' ? `${m.decisionName(main.decision)} reads the result of ${links.map(x => m.agentName(x.from_agent)).join(' and ')}`
      : `${main.kind === 'handoff' ? m.decisionName(main.decision) : m.agentName(main.from_agent)} ${back ? 'hands back' : 'hands over'} to ${to}${main.mode === 'both' && links.length > 1 ? ', together,' : ''} in ${plural(main.runs, 'run')}${skip ? `, past ${skip.slice(5)}` : ''}`;
    return [`<path class="edge${back ? ' return' : ''}" d="${d}" marker-end="url(#amArrow)"><title>${esc(title)}</title></path>`, label && { ...label, pts }];
  });
  const labels = placeLabels(routes.map(r => r[1]).filter(Boolean), L, L.routes.map(r => r.points)).map(l =>
    `<text class="edge-n" x="${l.x}" y="${l.y}"${l.end ? ' text-anchor="end"' : ''}>${l.words.length === 1 ? esc(l.words[0])
      : l.words.map((w, i) => `<tspan x="${l.x}" dy="${i ? AM_LINE : 0}">${esc(w)}</tspan>`).join('')}</text>`);
  const frames = L.frames.map(f => `<g class="together"><rect x="${f.x}" y="${f.y}" width="${f.w}" height="${f.h}" rx="8"/>` +
    `<text x="${f.x + 8}" y="${f.y + f.h - 6}">run together</text></g>`);
  const markWords = it => Object.keys(MARK).filter(k => it.kinds.has(k)).map(k => MARK[k].badge);
  const boxes = L.boxes.map(b => {
    const it = items.get(b.id);
    if (b.kind === 'router') {
      return `<g class="am router" data-an="${esc(b.id)}" tabindex="0" role="button" aria-label="${esc(`${it.name}, routes the run: ${amPct(it.share)} of spend`)}">` +
        `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="6"/><text class="t" x="${b.x + 12}" y="${b.y + b.h / 2 + 5}">${esc(it.name)}` +
        `${it.sub ? ` <tspan class="s">${esc(it.sub)}</tspan>` : ''} <tspan class="s">routes the run · its decisions below</tspan></text></g>`;
    }
    const f = fillOf(it.share), cls = `am ${b.kind} f${f}${it.kinds.has('unstable') ? ' unstable' : ''}${it.hot ? ' hotspot' : ''}`;
    const words = markWords(it);
    const label = `${it.hot ? `Hot spot ${it.hot}: ` : ''}${it.name}${it.sub ? ` (${it.sub})` : ''}, ${amPct(it.share)} of spend${words.length ? `, ${words.join(', ')}` : ''}`;
    const open = `<g class="${cls}" data-an="${esc(b.id)}" tabindex="0" role="button" aria-label="${esc(label)}"><title>${esc(label)}</title>` +
      `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${b.kind === 'chip' ? 4 : 6}"/>`;
    if (b.kind === 'chip') {
      const chip = `${it.hot ? `${it.hot} · ` : ''}${it.name.replace(` @ ${m.agentName(b.agent)}`, '')} · ${amPct(it.share)}`;
      return open + `<text class="c" x="${b.x + 6}" y="${b.y + b.h - 6}"${chip.length * 7.2 > b.w - 12 ? ` textLength="${b.w - 12}" lengthAdjust="spacingAndGlyphs"` : ''}>${esc(chip)}</text></g>`;
    }
    // the name on up to two lines; an agent's pseudonym under "Agent N"; a hosted decision's only in its tooltip and panel
    const left = b.x + 10, inner = b.w - 20, max = Math.floor(inner / 7);
    const named = it.type === 'agent' && it.sub ? [it.name, it.sub] : wrapName(it.name, max);
    const lines = named.length > 2 ? [named[0], named.slice(1).join('')] : named;
    const lineY = i => b.y + 18 + 15 * i, figY = lineY(lines.length - 1) + 17;
    const text = lines.map((t, i) => `<text class="${it.sub && it.type === 'agent' && i ? 's' : 't'}" x="${left}" y="${lineY(i)}"${t.length > max ? ` textLength="${inner}" lengthAdjust="spacingAndGlyphs"` : ''}>${esc(t)}</text>`).join('');
    const figures = b.kind === 'decision' ? `${amPct(it.share)} · ${money(it.cost)}` : `${amPct(it.share)} · ${plural(it.a.steps, 'step')}`;
    // finding words in ink under the figures, on as many lines as fit above any chips; only "unstable result" in red
    const below = Math.min(b.y + b.h, ...L.boxes.filter(c => c.kind === 'chip' && c.agent === b.id).map(c => c.y));
    const room = Math.max(1, Math.floor((below - 3 - figY - 15) / 14) + 1), rows = [];
    words.forEach((w, i) => {
      const t = w + (i < words.length - 1 ? ',' : ''), row = rows.at(-1), len = row ? row.reduce((n, x) => n + x.length + 1, 0) : 0;
      if (row && (len + t.length <= max + 1 || rows.length === room)) row.push(t); else rows.push([t]);
    });
    const marks = rows.map((row, j) => `<text class="w" x="${left}" y="${figY + 15 + 14 * j}"${row.join(' ').length > max + 1 ? ` textLength="${inner}" lengthAdjust="spacingAndGlyphs"` : ''}>` +
      row.map((t, i) => `<tspan${t.replace(/,$/, '') === MARK.unstable?.badge ? ' class="bad"' : ''}>${esc(t)}${i < row.length - 1 ? ' ' : ''}</tspan>`).join('') + '</text>').join('');
    return open + text + `<text class="f" x="${left}" y="${figY}">${esc(figures)}</text>` + marks +
      (it.hot ? `<circle class="no" cx="${b.x}" cy="${b.y}" r="10"/><text class="no" x="${b.x}" y="${b.y + 4}" text-anchor="middle">${it.hot}</text>` : '') + '</g>';
  });
  const ARROW = 'markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" viewBox="0 0 10 10" refX="9" refY="5" orient="auto-start-reverse"';
  const hidden = ag.links.filter(x => x.kind !== 'reads' && (x.share || 0) < 0.1).length;
  const legend = '<p class="legend"><span><i class="sw f0"></i><i class="sw f1"></i><i class="sw f2"></i><i class="sw f3"></i>Share of spend: under 5%, 5–15%, 15–30%, 30% and over (also printed in each box)</span>' +
    (NEW_LOOK ? '<span><i class="sw rout"></i>Router</span><span><i class="sw dec"></i>Decision</span>' : '') +
    '<span><i class="sw no">1</i>Hot spot, by share of spend</span><span><i class="sw dash"></i>Unstable result</span>' +
    '<span><svg class="ln" width="28" height="8" aria-hidden="true"><path d="M0,4 H28"/></svg>Hands back to an earlier agent; a % on a link is the share of runs that take it</span>' +
    (hidden ? `<span>${esc(`${plural(hidden, 'route')} taken by under 10% of runs ${hidden === 1 ? 'is' : 'are'} not drawn; ${hidden === 1 ? 'it is' : 'they are'} in the details`)}</span>` : '') + '</p>';
  const buttons = hot.length ? `<div class="hotspots"><h4>Hot spots</h4><ol>${hot.map(it => {
    const what = it.findings.length ? it.findings.map(o => title(o)).filter((t, i, a) => a.indexOf(t) === i).join('; ') : 'no finding';
    return `<li><button type="button" data-an="${esc(it.id)}"><b>${it.hot}</b> <span>${esc(it.name)}${it.sub ? ` <span class="h">${esc(it.sub)}</span>` : ''}</span><span class="k">${esc(`${amPct(it.share)} of spend · ${what}`)}</span></button></li>`;
  }).join('')}</ol></div>` : '';
  q('map').innerHTML = `<div class="agentmap"><div class="ammap mapscroll"><svg viewBox="0 0 ${L.width} ${L.height}" style="max-width:${L.width}px;min-width:${Math.round(L.width * MAP_MIN_SCALE)}px" ` +
    `role="group" aria-label="${esc(`Agent map: ${plural(ag.agents.length, 'agent')} and ${plural(ag.decisions.length, 'decision')} between them, across ${plural(runs, 'run')}`)}">` +
    `<defs><marker id="amArrow" ${ARROW}><path class="arrow" d="M0,0 L10,5 L0,10 z"/></marker></defs>` +
    frames.join('') + routes.map(r => r[0]).join('') + boxes.join('') + labels.join('') + `</svg></div>${legend}${buttons}<div class="ampanel" data-r="amPanel" aria-live="polite"></div></div>`;
  q('mapWhy').textContent = 'Each box is one agent, or one LLM call that decides which agent runs next. ' +
    'Links come from the trace: which result a decision read, and which agent it started. A % on a link is the share of runs reaching where it starts that take it.';
}

// what a return link's repeated passes cost ({ zero, total, perRun, share }: a free loop says nothing), or null when the graph gives no amount (an
// older graph, or a model call in them has no cost) or the report's costs are partial: never a figure that is too low
function loopCost(l, uncosted) {
  const c = l.loop;
  if (!c || c.cost == null || uncosted) return null;
  return { zero: c.cost <= 0, total: money(c.cost), perRun: money(c.cost_per_run), share: runPct(c.share_of_cost) };
}

// every handoff on the agent map, the routes too rare to draw among them: from, to, kind, runs, share
const passes = n => `${count(n)} pass${n === 1 ? '' : 'es'}`;
const HANDOFF_KIND = { both: 'together with another', either: 'one of several', return: 'back to an earlier agent' };
const CHOICE_TYPES = new Set(['CONDITIONAL_LLM_BYPASS', 'PARTIAL_LLM_BYPASS', 'DETERMINISTIC_REGION']);
// what a handoff's row says to do: { text, finding }, the finding's row where one backs it. It never suggests a
// rule on the shares alone: a finding must back it, and one the headline leaves out says it needs a look first
function handoffAct(m, x) {
  if (x.mode === 'return') { const c = loopCost(x, m.uncosted);
    return { text: `Loop${x.loop ? ` in ${runPct(x.loop.share_of_runs)} of runs` : ''}${c && !c.zero ? `, repeats cost ${c.total}` : ''}: check why it goes back` }; }
  if (x.kind !== 'handoff') return { text: 'Nothing to do: no LLM decision here' };
  const always = m.ag.links.filter(l => l.kind === 'handoff' && l.decision === x.decision).every(l => l.share === 1);
  const finding = m.choiceFinding(x.decision), f = m.rows[finding];
  if (!f) return { text: always ? 'Same choice in every run, but no finding backs a rule yet' : 'Nothing to do: the choice varies' };
  if (f.counted && f.risk !== 'high') return { finding, text: always ? 'Always the same choice: try a rule' : 'Same choice for some inputs: try a rule for those' };
  if (f.held_out === 'overlap') return { finding, text: 'Covered by a larger finding: see which' };
  return { finding, text: f.type === 'PARTIAL_LLM_BYPASS' ? 'Mostly the same choice: review before trying a rule' : 'A rule may fit: review the finding first' };
}
function renderHandoffs(q, m) {
  // in run order: a decision ranks with the latest agent whose result it reads
  const rank = new Map(m.ag.agents.map(a => [a.id, a.rank ?? -1]));
  const at = x => x.kind === 'handoff' ? Math.max(-1, ...m.ag.links.filter(l => l.kind === 'reads' && l.decision === x.decision).map(l => rank.get(l.from_agent) ?? -1)) : rank.get(x.from_agent) ?? -1;
  const rows = m.ag.links.filter(x => x.kind !== 'reads').sort((x, y) => at(x) - at(y) || (y.share || 0) - (x.share || 0));
  q('handoffSection').hidden = !rows.length;
  q('handoffs').querySelector('tbody').innerHTML = rows.map(x => {
    const from = x.kind === 'handoff' ? m.decisionName(x.decision) : m.agentName(x.from_agent);
    const kind = (x.kind === 'direct' && x.mode !== 'return' ? 'direct, no LLM decision' : HANDOFF_KIND[x.mode] || x.mode) +
      (x.loop ? `, ${passes(x.loop.passes)} each` : '') +
      ((x.share || 0) < 0.1 ? ' · not drawn' : ''), act = handoffAct(m, x);
    return `<tr><td data-label="From">${esc(from)}</td><td data-label="To">${esc(m.agentName(x.to_agent))}</td><td data-label="Kind">${esc(kind)}</td>` +
      `<td class="num" data-label="Runs">${count(x.runs)}</td><td class="num" data-label="Share">${amPct(x.share)}</td><td data-label="What to do">${act.finding == null ? esc(act.text)
        : `<button type="button" class="link" data-finding="${act.finding}">${esc(act.text)}</button>`}</td></tr>`;
  }).join('');
}

// a map item's findings, each with its evidence sentence and the risk reason
function findsHtml(m, it, labels) {
  return it.findings.length ? `<ul class="finds">${it.findings.map(o => {
    const ev = evidenceOf(o);
    const peers = sharedBy(o).filter(a => a !== it.id);
    return `<li><b>${esc(title(o))}</b> <span class="where">${(o.nodes || [o.title]).map(stepName).join(' → ')}</span>` +
      `<span>${esc(ev)}${peers.length ? esc(` Also made by ${peers.map(m.agentName).join(', ')}.`) : ''}</span>` +
      (o.next ? `<span class="k">${esc(riskLine(o.next, labels))}</span>` : '') + '</li>';
  }).join('')}</ul>` : '<p class="k">No finding on this one.</p>';
}

// one agent's steps: its step map, or, where the trace links none of them to another, a table of them
function agentStepsInto(q, data, m, it, slot, why, all = false) {
  const mine = new Set(it.a.step_ids);
  const graph = { ...data.graph, nodes: data.graph.nodes.filter(n => mine.has(n.id)), edges: data.graph.edges.filter(e => mine.has(e.from) && mine.has(e.to)) };
  const sub = k => q({ map: slot, mapWhy: why }[k] || k);
  if (!graph.edges.length) {
    const rows = graph.nodes.slice().sort((x, y) => (y.occurrences || 0) - (x.occurrences || 0)).map(n => {
      const words = Object.keys(MARK).filter(k => m.marks.get(n.id)?.kinds?.has(k)).map(k => MARK[k].badge).join(', ');
      return `<tr><td>${stepName(stepOf(n))}</td><td class="num">${count(n.occurrences)}</td><td class="num">${spend(n.cost)}</td><td>${esc(words)}</td></tr>`;
    }).join('');
    q(slot).innerHTML = `<table class="tbl agsteps"><thead><tr><th>Step</th><th class="num">Calls</th><th class="num">Cost</th><th>Marks</th></tr></thead><tbody>${rows}</tbody></table>`;
    q(why).textContent = 'The trace links none of these steps to another, so they are listed, not mapped.';
    return { graph, sub, marks: null };
  }
  const marks = renderMap(sub, { ...data, graph }, all);
  const svg = q(slot).querySelector('svg');  // a few steps: drawn at their natural size, never stretched
  if (svg?.viewBox) svg.style.maxWidth = `${svg.viewBox.baseVal.width}px`;
  return { graph, sub, marks };
}

// on paper, in place of the panel and the hot spot buttons: a hot spots table, then one section per agent
// with spend or findings, each with its step map and findings
function renderAgentPrint(q, data, m) {
  const labels = data.summary?.risk_labels || {}, what = it => it.findings.length
    ? it.findings.map(o => title(o)).filter((t, i, a) => a.indexOf(t) === i).join('; ') : 'no finding';
  const name = it => `${esc(it.name)}${it.sub ? ` <span class="h">${esc(it.sub)}</span>` : ''}`;
  const table = m.hot.length ? `<h3>Hot spots</h3><table class="tbl hot"><thead><tr><th class="num">#</th><th>Where</th><th class="num">Share</th><th class="num">Cost</th><th>Finding</th></tr></thead><tbody>` +
    m.hot.map(it => `<tr><td class="num">${it.hot}</td><td>${name(it)}</td><td class="num">${amPct(it.share)}</td><td class="num">${spend(it.cost)}</td><td>${esc(what(it))}</td></tr>`).join('') +
    '</tbody></table>' : '';
  const agents = m.ag.agents.map(a => m.items.get(a.id)).filter(it => (it.cost || 0) > 0 || it.findings.length);
  q('amPrint').innerHTML = table + agents.map((it, i) => `<div class="agent"><h3>${name(it)}</h3>` +
    `<p class="k">${esc(`${it.cost ? `${amPct(it.share)} of spend, ${money(it.cost)}` : 'No cost recorded'}, ${plural(it.a.steps, 'step')}.`)}</p>` +
    `<div class="mapbox" data-r="pm${i}"></div><p class="why" data-r="pw${i}"></p><h4>Findings on its steps</h4>${findsHtml(m, it, labels)}</div>`).join('');
  agents.forEach((it, i) => agentStepsInto(q, data, m, it, `pm${i}`, `pw${i}`));
  q('amPrint').hidden = !(table || agents.length);
}

function agentPanel(q, data, m, id, showEvent) {
  const it = m.items.get(id), ag = m.ag, runs = data.graph.run_count || 0, labels = data.summary?.risk_labels || {};
  if (!it) return;
  const routes = links => {
    // agents started together are one line: "to credit-assessment and fraud-screening, together: 1,242 runs (68%)"
    const both = links.filter(x => x.mode === 'both'), lines = links.filter(x => x.mode !== 'both').map(x => [[x], x]);
    if (both.length) lines.unshift([both, both[0]]);
    return lines.length ? `<ul class="routes">${lines.map(([xs, x]) => {
      const to = xs.map(y => m.agentName(y.to_agent)).join(' and '), how = x.mode === 'return' ? 'back to' : 'to';
      return `<li>${esc(`${how} ${to}${xs.length > 1 ? ', together' : ''}: ${plural(x.runs, 'run')} (${amPct(x.share)})${x.loop ? `, ${passes(x.loop.passes)} each` : ''}${(x.share || 0) < 0.1 ? ' · not drawn: under 10% of runs' : ''}`)}</li>`;
    }).join('')}</ul>` : '<p class="k">It hands over to no other agent.</p>';
  };
  const finds = findsHtml(m, it, labels);
  let html;
  if (it.type === 'decision') {
    html = `<p class="kind">LLM decision</p><h4>${esc(it.name)}</h4>` +
      `<p>${esc(`Made by ${m.agentName(it.d.agent)}: ${plural(it.d.calls, 'call')}, ${money(it.cost)}, ${amPct(it.share)} of spend.`)}</p>` +
      `<h5>Findings</h5>${finds}<h5>Where it sends the run</h5>${routes(ag.links.filter(x => x.kind === 'handoff' && x.decision === id))}` +
      `<p class="acts"><button type="button" class="btn" data-act="evidence">See the evidence</button>${showEvent ? '<button type="button" class="btn" data-act="calls">Show the calls</button>' : ''}</p>`;
  } else {
    const a = it.a, when = a.runs >= runs ? 'in every run' : `in ${plural(a.runs, 'run')} of ${count(runs)} (${amPct(a.runs / (runs || 1))})`;
    const along = a.alongside.length ? `, alongside ${a.alongside.map(m.agentName).join(' and ')}` : '';
    const stepsOf = a.step_ids.map(s => m.byId.get(s)).filter(Boolean).sort((x, y) => (y.occurrences || 0) - (x.occurrences || 0));
    const direct = ag.links.filter(x => x.kind === 'direct' && x.from_agent === id);
    html = `<p class="kind">${id === ag.router ? 'Agent that routes the run' : 'Agent'}</p><h4>${esc(it.name)}${it.sub ? ` <span class="h">${esc(it.sub)}</span>` : ''}</h4>` +
      `<p>${esc(`Runs ${when}${along}. ${plural(a.steps, 'step')}, ${it.cost ? `${money(it.cost)}, ${amPct(it.share)} of spend` : 'no cost recorded'}.`)}</p>` +
      `<h5>Findings on its steps</h5>${finds}` +
      (direct.length ? `<h5>Hands over without an LLM decision</h5>${routes(direct)}` : '') +
      `<h5>Its steps</h5><ul class="steplist">${stepsOf.map(n => `<li>${stepName(stepOf(n))} <span class="k">${esc(plural(n.occurrences, 'call'))}</span></li>`).join('')}</ul>` +
      `<p class="acts"><button type="button" class="btn" data-act="steps">Open this agent's steps</button></p>`;
  }
  q('amPanel').innerHTML = html;
  q('amPanel').dataset.an = id;
}

// the per-agent step map, under the agent map: today's map, limited to one agent's steps
function renderAgentSteps(q, data, m, id, showEvent, nest, all = false) {
  // only the links between its own steps: how runs reach it and leave it is on the agent map above
  q('stepsOf').hidden = false;
  q('stepsOfName').textContent = `${m.items.get(id).name}${m.items.get(id).sub ? ` (${m.items.get(id).sub})` : ''}: its steps`;
  const { graph, sub, marks } = agentStepsInto(q, data, m, m.items.get(id), 'stepMap', 'stepWhy', all);
  if (!marks) return;
  if (showEvent) wireEvents(sub, { ...data, graph }, showEvent);
  wireMarks(sub, data, marks, nest);
  q('stepMap').onclick = e => {  // its own "show all links" control
    const b = e.target.closest('button[data-map]');
    if (b) renderAgentSteps(q, data, m, id, showEvent, nest, b.dataset.map === 'all');
  };
}

function wireAgentMap(q, data, m, showEvent, nest) {
  const select = id => {
    q('map').querySelectorAll('[data-an]').forEach(g => {
      const on = g.dataset.an === id;
      g.classList.toggle('sel', on);
      if (g.tagName.toLowerCase() === 'g' || g.tagName === 'BUTTON') g.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    agentPanel(q, data, m, id, showEvent);
  };
  q('map').addEventListener('click', e => {
    const t = e.target.closest('[data-an]');
    if (t && !t.closest('.ampanel')) select(t.dataset.an);
    const act = e.target.closest('button[data-act]');
    if (!act) return;
    const id = q('amPanel').dataset.an, it = m.items.get(id);
    if (act.dataset.act === 'steps') { renderAgentSteps(q, data, m, id, showEvent, nest); q('stepsOf').scrollIntoView({ block: 'start', behavior: 'smooth' }); }
    if (act.dataset.act === 'evidence') showStepRows(q, data, new Set([stepOf(m.byId.get(id) || { id })]), nest);  // its rows in the steps table
    if (act.dataset.act === 'calls') {
      const calls = exampleCalls(data).get(id);  // from the whole graph: its agent's own steps leave out the links from other agents
      if (it.d?.agent) renderAgentSteps(q, data, m, it.d.agent, showEvent, nest);
      if (calls?.size) { showCalls(q, stepOf(m.byId.get(id) || { id }), calls, showEvent); q('events').scrollIntoView({ block: 'center', behavior: 'smooth' }); }
    }
  });
  q('map').addEventListener('keydown', e => {
    const g = e.target.closest('g[data-an]');
    if (g && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); select(g.dataset.an); }
  });
  const first = m.hot[0]?.id || m.ag.decisions[0]?.id || m.ag.agents[0].id;
  select(first);
  return select;
}

// `restored`: the host put the reader's own names back on this machine (profiler-client `open`); the server never does
function renderHead(q, g, name, meta, restored = false) {
  q('restored').hidden = !restored;
  q('name').textContent = plainName(name);  // a pseudonym shows as its first 7 characters
  q('meta').textContent = [...meta, g && `dataset grade ${g.grade} (${String(g.word || '').toLowerCase()})`].filter(Boolean).join(' · ');
  q('grade').hidden = !g;
  if (g) { q('grade').dataset.g = g.grade; q('gradeLetter').textContent = g.grade; q('grade').setAttribute('aria-label', `Dataset grade ${g.grade}`); }
}

// With `declareReadOnly` ((steps, workflow) => void), a finding held out until its step is declared read-only
// gets a button that hands the host its steps and the report's workflow; without it the row says how to declare them.
// the capacity sizing for this workflow: how many LLM calls a run
// needs at peak, what each input rests on, and how the answer moves with the one it assumes
const wholeCalls = n => Math.max(0, Math.ceil(n - 1e-6));  // rounded up, so that a limit still covers what it says; not by a float's error
const capCalls = n => n == null ? '—' : plural(wholeCalls(n), 'call');
const times = v => `${+(+v).toFixed(2)}×`;
// each input the sizing rests on, in plain words: from the traces, or set because traces can't show it
function capInputs(f, st) {
  const used = f?.used || {}, pv = f?.defaults?.provenance || {}, src = k => pv[k]?.label === 'DERIVED' ? 'From your traces' : 'Assumed';
  const rows = [];
  if (pv.unit_cost) rows.push(['Cost of a call', src('unit_cost'), 'What this workflow’s LLM calls cost, divided by how many there were.']);
  if (pv.unit_value) rows.push(['Value of a used call', src('unit_value'), pv.unit_value.label === 'DERIVED' ? 'Given with the analysis.'
    : `Traces can’t show it, so it is set to ${used.unit_cost ? times(used.unit_value / used.unit_cost) : 'a multiple of'} the cost of a call.`]);
  if (pv.capacity_headroom) rows.push(['Headroom', src('capacity_headroom'), `At most ${times(used.capacity_headroom)} the peak; nothing in the traces measures it.`]);
  if (pv.max_demand) rows.push(['Peak calls per run', src('max_demand'), `The ${esc(used.demand_model || '')} of calls per run across ${plural(st.count, 'run')}, not the single largest run.`]);
  return rows.map(r => `<tr><td>${r[0]}</td><td data-label="Source">${r[1]}</td><td data-label="How">${r[2]}</td></tr>`).join('');
}
// the sizing at each assumed value, runs of the same size merged: "1.5× to 5× its cost"
function capSensitivity(sens) {
  const runs = [];
  for (const s of sens || []) {
    const x = Math.max(0, s.x?.x || 0), last = runs[runs.length - 1];
    if (last && last.x === x) last.to = s.ratio; else runs.push({ from: s.ratio, to: s.ratio, x });
  }
  return runs.map(r => `<tr><td>${times(r.from)}${r.to !== r.from ? ` to ${times(r.to)}` : ''} its cost</td><td class="num" data-label="Size for">${r.x ? capCalls(r.x) : 'None, not worth providing'}</td></tr>`).join('');
}
// the size holds at every value tested above the cost of a call: one sentence says so. '' when it moves, or when
// fewer than two values above the cost were tested: the table then shows it
function capSteady(sens, size) {
  const at = s => Math.max(0, s.x?.x || 0), above = (sens || []).filter(s => s.ratio > 1), rest = (sens || []).filter(s => s.ratio <= 1);
  if (above.length < 2 || !size || above.some(s => at(s) !== size) || rest.some(at)) return '';
  const r = above.map(s => s.ratio);
  return `<b>${capCalls(size)} holds whether a call is worth ${times(Math.min(...r))} or ${times(Math.max(...r))} what it costs you.</b>` +
    (rest.length ? ' Only if a call is worth no more than its cost is there no reason to pay for capacity.' : '');
}
// how many runs the size covers. It is the peak (a percentile of the calls per run) whenever a used call is worth
// more than it costs and the headroom lets the size reach the peak; otherwise it can be lower, so no share is claimed
function capCover(f) {
  const u = f?.used || {}, pct = +(/^p(\d+)$/.exec(u.demand_model || '') || [])[1];
  if (!(u.unit_value > u.unit_cost && u.capacity_headroom >= 1)) return '';
  if (u.demand_model === 'max') return 'That covers every run in this dataset.';
  return pct ? `That covers about ${pct}% of your runs.` : '';
}
// a workflow's three figures: what a typical run makes, the limit to allow and what the largest made; null without a size
const capFigures = data => {
  if (!data?.profile?.x) return null;
  const st = data.formula?.defaults?.usage_stats || {}, seen = st.count > 0 && st.p50 != null && st.max != null;
  return { limit: wholeCalls(data.profile.x.x), typical: seen ? wholeCalls(st.p50) : null, largest: seen ? wholeCalls(st.max) : null };
};
// one line per workflow, all on one scale: this report's first, then the others with the highest limits. The marks
// differ in shape, not only in colour, and every figure is also a cell of the table. `peers`: [name, figures]
const CAP_PEERS = 8;
function capRange(own, peers) {
  if (own.typical == null) return '';
  const list = peers.filter(([, x]) => x?.typical != null).sort((a, b) => b[1].limit - a[1].limit), shown = list.slice(0, CAP_PEERS);
  const rows = [['This workflow', own], ...shown], top = Math.max(1, ...rows.flatMap(([, x]) => [x.limit, x.largest]));
  const at = v => `${(100 * v / top).toFixed(1)}%`;
  // a workflow's name keeps its own short form: DISPLAY's "Agent 3" is a name this report gives
  const display = DISPLAY;
  DISPLAY = new Map();
  const line = ([name, x], i) => `<tr${i ? ' class="peer"' : ''}><th scope="row">${i ? stepName(name) : name}</th>` +
    `<td class="cap-line" aria-hidden="true"><div>${x.limit ? `<i class="fill" style="width:${at(x.limit)}"></i>` : ''}<i class="big" style="left:${at(x.largest)}"></i>` +
    `${x.limit ? `<i class="cut" style="left:${at(x.limit)}"></i>` : ''}<i class="mid" style="left:${at(x.typical)}"></i></div></td>` +
    `<td class="num" data-label="Typical run">${count(x.typical)}</td><td class="num cap-limit" data-label="Suggested limit">${x.limit ? count(x.limit) : '—'}</td>` +
    `<td class="num" data-label="Largest run">${count(x.largest)}</td></tr>`;
  const html = `<table class="cap-range"><caption>LLM calls per run</caption><thead><tr><td></td><td class="cap-line"></td><th scope="col" class="num"><i class="mid"></i> Typical run</th>` +
    `<th scope="col" class="num"><i class="cut"></i> Suggested limit</th><th scope="col" class="num"><i class="big"></i> Largest run</th></tr></thead><tbody>${rows.map(line).join('')}</tbody></table>` +
    (list.length > shown.length ? `<p class="why peer">${plural(list.length - shown.length, 'more workflow')} with lower limits ${list.length - shown.length === 1 ? 'isn’t' : 'aren’t'} shown.</p>` : '');
  DISPLAY = display;
  return html;
}
// each agent's own calls in such a run, most first. No limit per agent: the solve shares one total among them, so an
// agent's part of it can be 0 although it makes calls
function capAgents(data) {
  const list = (data.profile.by_agent?.agents || []).filter(a => a.demand > 0).sort((a, b) => b.demand - a.demand);
  if (list.length < 2) return '';
  const model = data.formula?.used?.demand_model || '', busy = model === 'max' || +model.slice(1) >= 75;
  return `<h4>Which agents make the calls${busy ? ' in a busy run' : ''}</h4>
    <ul class="cap-agents">${list.map(a => `<li><span>${stepName(a.agent)}</span><span class="cap-bar" aria-hidden="true"><i style="width:${(100 * a.demand / list[0].demand).toFixed(1)}%"></i></span>` +
      `<b>${capCalls(a.demand)}</b></li>`).join('')}</ul>`;
}
// calls a minute at the reader's own traffic: worked out here, nothing is sent
function capRates(x, runs) {
  const n = Number(runs), ok = String(runs).trim() !== '' && Number.isFinite(n) && n >= 0;
  const row = (label, calls) => `<div><dt>${label}</dt><dd>${ok ? `<b>${count(wholeCalls(calls * n))}</b> calls a minute` : '—'}</dd></div>`;
  return (x.typical == null ? '' : row('If every run is typical', x.typical)) + row('If every run reaches the limit', x.limit);
}
const CAP_RUNS = 10;  // the runs a minute the calculator opens with
function renderCapacity(q, data, peers = []) {
  const p = data.profile, f = data.formula, own = capFigures(data);
  q('capacity').hidden = !own;
  if (!own) { q('capTop').innerHTML = q('capBody').innerHTML = ''; return; }
  const cover = own.limit ? capCover(f) : '';
  q('capTop').innerHTML = `
    <p class="cap-say">${own.limit ? `<b>Allow ${plural(own.limit, 'LLM call')} per run.</b>${cover ? ` ${cover}` : ''}`
      : '<b>There is no limit to suggest.</b> At these settings a call isn’t worth more than it costs.'}</p>
    ${capRange(own, peers)}
    ${capAgents(data)}
    ${own.limit ? `<h4>Your calls per minute</h4>
    <div class="cap-calc"><label>Runs you expect per minute <input type="number" min="0" step="any" inputmode="decimal" value="${CAP_RUNS}"></label>
      <dl class="cap-rate" aria-live="polite">${capRates(own, CAP_RUNS)}</dl></div>` : ''}`;
  if (own.limit) q('capTop').querySelector('.cap-calc input').addEventListener('input', e => { q('capTop').querySelector('.cap-rate').innerHTML = capRates(own, e.target.value); });
  const st = f?.defaults?.usage_stats || {}, model = f?.used?.demand_model || f?.defaults?.demand_model || '';
  const inputs = capInputs(f, st), steady = capSteady(p.sensitivity, p.x.x), sens = steady ? '' : capSensitivity(p.sensitivity);
  q('capBody').innerHTML = `
    <p>Size this workflow for <b>${capCalls(p.x.x)}</b> per run; runs used ${capCalls(p.y?.y)} at that size.
      The peak is the ${esc(model)} of ${plural(st.count, 'run')}${st.count ? ` (median ${capCalls(st.p50)}, most ${capCalls(st.max)})` : ''}.</p>
    <p class="why">This sizes capacity only. It doesn’t change any finding or saving in this report.</p>
    ${inputs ? `<table class="tbl"><thead><tr><th>Input</th><th>Source</th><th>How</th></tr></thead><tbody>${inputs}</tbody></table>` : ''}
    ${steady ? `<p>${steady}</p>` : ''}
    ${sens ? `<p class="why">The value of a used call can’t be seen in traces, so here is how the size moves with it.</p>
      <table class="tbl"><thead><tr><th>If a used call is worth</th><th class="num">Size for</th></tr></thead><tbody>${sens}</tbody></table>` : ''}`;
}

const showBrand = (q, on) => { q('brand').hidden = !on; q('brandFoot').hidden = !on; };

// how many agents the input has, from graph.agent_graph: a count only, never a name, so share-safe needs no care.
// The router is one of them (the map draws it as a bar), so a workflow with one says so: "8 agents: 1 router and 7 others".
function agentCountText(ag) {
  const n = (ag?.agents || []).length;
  if (n < 2) return '';
  return ag.router && ag.agents.some(a => a.id === ag.router) ? `${plural(n, 'agent')}: 1 router and ${plural(n - 1, 'other')}` : plural(n, 'agent');
}

// the Workflows tab's nested tabs: returns show(id). A tab whose panel has nothing to show (Capacity without a
// profile) is left out, on screen and on paper
function wireNested(q, onShow = () => {}) {
  const ids = WF_TABS.map(([id]) => id), tab = id => q('wfTabs').querySelector(`[data-nest="${id}"]`);
  const on = () => ids.filter(id => !tab(id).hidden);
  const show = id => {
    for (const k of ids) { const sel = k === id; tab(k).setAttribute('aria-selected', String(sel)); tab(k).tabIndex = sel ? 0 : -1; q(`nest-${k}`).hidden = !sel; }
    onShow(id);
  };
  q('wfTabs').addEventListener('click', e => { const b = e.target.closest('[data-nest]'); if (b) show(b.dataset.nest); });
  q('wfTabs').addEventListener('keydown', e => {
    const list = on(), at = list.findIndex(k => tab(k) === e.target); if (at < 0) return;
    // a row on a phone, a list down the side on a wider page: both arrow pairs move
    const to = { ArrowRight: at + 1, ArrowDown: at + 1, ArrowLeft: at - 1, ArrowUp: at - 1, Home: 0, End: list.length - 1 }[e.key];
    if (to == null) return;
    e.preventDefault(); const k = list[(to + list.length) % list.length]; tab(k).focus(); show(k);
  });
  show('first');
  return show;
}

// With `tabbed` (the start of its ids), the report is drawn for the dataset's Workflows tab: its parts in nested tabs (WF_SHEET)
function renderReport(root, data, { name = '', meta = [], showEvent = null, declareReadOnly = null, restored = false, brand = false, tabbed = '', heat = '', peers = [], onPart } = {}) {
  root.innerHTML = tabbed ? WF_SHEET(tabbed) : SHEET;
  const q = k => root.querySelector(`[data-r="${k}"]`);
  const nest = tabbed ? wireNested(q, onPart) : null;
  const sm = data.summary || {}, t = sm.totals || {}, g = data.grade;
  renderHead(q, g, name, meta, restored);
  showBrand(q, brand);
  // the map, its wiring and the cards that point at it, drawn again when the reader shows all links or fewer
  DISPLAY = new Map();
  const am = data.availability?.graph?.available && data.graph?.agent_graph?.layout ? agentMapModel(data) : null;
  if (am) DISPLAY = am.display;
  let selectAgent = null;
  const drawMap = all => {
    if (am) {
      renderAgentMap(q, data, am);
      renderAgentPrint(q, data, am);
      renderHandoffs(q, am);
      selectAgent = wireAgentMap(q, data, am, showEvent, nest);
      const onMap = new Set(data.graph.nodes.flatMap(n => [n.id, stepOf(n)]).filter(s => am.where(s)));
      renderFirst(q, data, onMap, tabbed ? 'tabbed' : 'page');
      return;
    }
    const marks = renderMap(q, data, all);
    if (showEvent) wireEvents(q, data, showEvent);
    wireMarks(q, data, marks, nest);
    renderFirst(q, data, new Set([...q('map').querySelectorAll('g[data-node]')].map(g => g.dataset.node)), tabbed ? 'tabbed' : 'page');
  };
  renderLead(q, data);
  q('legend').innerHTML = LEGEND;
  markEstimate(q, costEstimated(data));
  renderRisks(q, data.summary?.risk_totals, data.summary?.risk_labels,
    { found: (data.summary?.findings || []).map(f => ({ wf: '', f })), runs: data.summary?.totals?.runs,
      recorded: { unrecorded: inputsUnrecorded(data) ? 1 : 0, workflows: 1 } });
  renderBetween(q, data);
  q('map').addEventListener('click', e => {
    const b = e.target.closest('button[data-map]');
    if (!b) return;
    drawMap(b.dataset.map === 'all');
    q('map').querySelector('button[data-map]')?.focus({ preventScroll: true });
  });
  if (showEvent) wireCopy(q);
  q('first').addEventListener('click', e => {
    const b = e.target.closest('button[data-first]');
    if (!b) return;
    const on = findingNodes(data.summary.next_steps[b.dataset.first]);
    if (nest) nest('map');
    if (am) selectAgent(on.map(am.where).find(Boolean));
    else pickOnMap(q, new Set(on));
    q('map').scrollIntoView({ block: 'center', behavior: 'smooth' });
  });
  q('totals').innerHTML = `${money(t.cost)}${t.cost ? kind(spendKind([data])) : ''} <span class="k">across</span> ${plural(t.runs, 'run')}<span class="k">,</span> ` +
    `${plural(t.llm_calls, 'LLM call')} <span class="k">and</span> ${plural(t.tool_calls, 'tool call')}<span class="k">,</span> ${count(t.tokens)} tokens.`;

  const workflows = data.observe?.workflows || [], wf = workflows.find(w => w.name === data.observe?.selected_workflow);
  const allRuns = workflows.reduce((n, w) => n + (w.num_runs || 0), 0);
  q('scope').innerHTML = wf && workflows.length > 1
    ? `This report covers one workflow, ${stepName(wf.name)}: ${plural(wf.num_runs, 'run')} of the ${count(allRuns)} in your dataset.` : '';
  q('scope').hidden = !(wf && workflows.length > 1);
  const acText = agentCountText(data.graph?.agent_graph);
  q('agentcount').innerHTML = acText ? `The input has ${acText}.` : '';
  q('agentcount').hidden = !acText;
  renderSteps(q, data, { all: false, open: new Set(), saves: false, declare: declareReadOnly });
  q('onlySaves').addEventListener('change', e => renderSteps(q, data, { saves: e.target.checked }));
  drawMap(false);
  q('steps').addEventListener('click', e => {
    const b = e.target.closest('button[data-steps], button[data-finds], button[data-declare]');
    if (!b) return;
    if (b.dataset.declare) return declareReadOnly(data.summary.findings[b.dataset.declare].nodes, data.observe?.selected_workflow ?? null);
    if (b.dataset.steps) return renderSteps(q, data, { all: b.dataset.steps === 'all' });
    const { open, keys } = STEPS_VIEW.get(q('steps')), key = keys[b.dataset.finds];
    if (!open.delete(key)) open.add(key);
    renderSteps(q, data);
    q('steps').querySelector(`button[data-finds="${b.dataset.finds}"]`)?.focus();
  });

  // a handoff's "What to do" goes to its finding, opening its step's findings
  const toFinding = e => {
    const b = e.target.closest('button[data-finding]');
    if (!b) return;
    const row = () => q('steps').querySelector(`tr[data-row="${Number(b.dataset.finding)}"]`);
    if (!row()) {
      const { open, keyOfFinding } = STEPS_VIEW.get(q('steps'));
      open.add(keyOfFinding.get(Number(b.dataset.finding)));
      renderSteps(q, data);
    }
    if (nest) nest('money');
    row()?.classList.add('hl');
    row()?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  };
  if (am) q('handoffs').addEventListener('click', toFinding);

  renderCapacity(q, data, peers);
  if (nest) {
    const cap = q('wfTabs').querySelector('[data-nest="capacity"]');
    cap.hidden = q('capacity').hidden;
    q('nest-capacity').classList.toggle('none', cap.hidden);
    q('wfTabs').querySelector('[data-nest="heat"]').hidden = !heat;
    q('nest-heat').innerHTML = heat;  // never printed with a workflow: on paper it has a place of its own (drawPaper)
  }
  const gaps = gapsOf(data);
  q('gaps').innerHTML = gaps.map(gap => `<dt>${esc(gap.label.charAt(0).toUpperCase() + gap.label.slice(1))}</dt><dd>${esc(gap.effect || '')}</dd>`).join('');
  q('gapsSection').hidden = gaps.length === 0;
  q('notes').textContent = sm.notes || '';
  return nest;
}

// ---- Agent flow (issue #59): one workflow's agents, its router's decisions and handoffs as the graph builder laid
// them out, with Openly7's remarks pinned to them. Remarks come from the findings: the priced ones are exactly the
// counted findings, so they add up to the workflow's headline; the rest say what they are (also found, not priced,
// for information). Animations: traffic along each handoff by its share of runs, a typical run (the most common
// path, with average costs: the report holds no single run). No "what if": the map shows spend as measured, never
// as if the remarks were applied. They stop for readers who ask for reduced motion, and never use animation frames (they stall in background tabs).

const FLOW_TABS = `
  <div class="sv-tabs" role="tablist" aria-label="Report views" data-r="tabs">
    <button type="button" role="tab" id="tab-savings" data-view="savings" aria-selected="true" aria-controls="view-savings">Savings report</button>
    <button type="button" role="tab" id="tab-flow" data-view="flow" aria-selected="false" aria-controls="view-flow" tabindex="-1">Agent flow</button>
    <button type="button" role="tab" id="tab-live" data-view="live" aria-selected="false" aria-controls="view-live" tabindex="-1">Live demo</button>
    <button type="button" role="tab" id="tab-workflows" data-view="workflows" aria-selected="false" aria-controls="view-workflows" tabindex="-1">Workflows</button>
    <button type="button" role="tab" id="tab-calc" data-view="calc" aria-selected="false" aria-controls="view-calc" tabindex="-1">Monthly calculator</button>
  </div>
  <h3 class="view-title" data-r="viewTitle" hidden></h3>`;
// the same five, for a host that lists them in its own menu (onNav)
const VIEWS = [['savings', 'Savings report'], ['flow', 'Agent flow'], ['live', 'Live demo'], ['workflows', 'Workflows'], ['calc', 'Monthly calculator']];
const FLOW_VIEW = `
  <div class="ag-tabs" data-r="scTabs" hidden></div>
  <div class="ag-bar" data-r="scBar" hidden></div>
  <div class="fl-none" data-r="flowNone" hidden></div>
  <div data-r="flowBody">
    <div class="fl-bar">
      <p class="fl-sum" data-r="flowSum"></p>
      <label class="fl-pick" data-r="flowPickWrap" hidden>Workflow <select data-r="flowPick"></select></label>
    </div>
    <div class="fl-ctl">
      <button type="button" class="fl-btn" data-r="flowPlay">▶ Play a typical run</button>
      <label><input type="checkbox" data-r="flowTraffic"> Traffic</label>
      <label><input type="checkbox" data-r="flowSafe"> Share-safe: neutral labels instead of names</label>
      <span class="mp-pick" data-r="flowNumbers" hidden><b>On the paths:</b><label><input type="checkbox" data-r="flowCalls"> Calls</label><label><input type="checkbox" data-r="flowCosts"> Cost</label></span>
    </div>
    <p class="ag-fact" data-r="flowFact" hidden></p>
    <p class="fl-run" data-r="flowRun" hidden></p>
    <div class="fl-grid">
      <div class="fl-card">
        <p class="fl-hint" aria-hidden="true">Scroll sideways to see the whole flow →</p>
        <div class="fl-scroll" tabindex="0" aria-label="Agent flow diagram, scrolls sideways"><svg class="fl-svg" data-r="flowSvg" role="img" aria-labelledby="fl-title" viewBox="0 0 920 440">
          <title id="fl-title">Agent flow: the router’s decisions, the agents they hand work to, and Openly7’s numbered remarks</title>
          <g data-r="flowBase"></g><g data-r="flowTrafficLayer"></g><g data-r="flowToken"></g><g data-r="flowPills"></g><g data-r="flowPins"></g>
        </svg></div>
        <p class="mp-back" data-r="flowBack" hidden></p>
        <p class="sv-legend fl-legend" data-r="flowLegend"><span><i class="fl-k hand"></i>hands work to (width = share of runs)</span><span><i class="fl-k reads"></i>a decision reads its result</span><span><i class="fl-k loop"></i>back to an earlier agent</span><span><i class="fl-k tint"></i>agent tint = its share of spend</span></p>
        <div class="mp-how" data-r="flowHow" hidden></div>
      </div>
      <div class="fl-card fl-side"><div class="fl-sidein">
        <h3>Openly7 remarks</h3>
        <ol class="fl-remarks" data-r="flowRemarks"></ol>
        <p class="why">The diagram holds structure, counts and costs only: no prompts, inputs or outputs. With share-safe on, it shows neutral labels (Agent A, Decision 1, Step 1) instead of names, so you can send it outside your company.</p>
      </div></div>
    </div>
  </div>
  <section class="cs" data-r="scConversations" hidden></section>
  <section class="cs" data-r="scExpensive" hidden></section>`;

const reduceMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

// the workflows with an agent flow to draw: more than one agent, and a layout
const flowWorkflows = data => Object.entries(data.reports || {})
  .filter(([, r]) => (r?.graph?.agent_graph?.agents || []).length > 1 && r.graph.agent_graph.layout)
  .sort((a, b) => (b[1].summary?.totals?.cost || 0) - (a[1].summary?.totals?.cost || 0)).map(([n]) => n);

function flowModel(rep) {
  const g = rep.graph, ag = g.agent_graph, layout = ag.layout, runs = g.run_count || 0;
  const box = new Map((layout.boxes || []).map(b => [b.id, b]));
  const agents = new Map(ag.agents.map(a => [a.id, { ...a, save: 0 }]));
  const decisions = new Map((ag.decisions || []).map(d => [d.id, d]));
  // which agent a counted finding's saving belongs to: the analysis names it on the matching opportunity;
  // else the one agent whose steps hold the finding's step
  const oppAgent = new Map((rep.summary?.opportunities || []).map(o => [[o.type, o.title, (o.saving || 0).toFixed(6)].join('\u0000'), o.identity?.agent]));
  const stepAgents = step => ag.agents.filter(a => (a.step_ids || []).some(s => s === step || s.startsWith(step + ' @ '))).map(a => a.id);
  const counted = (rep.summary?.findings || []).filter(f => f.counted && f.saving);
  let unattributed = 0;
  for (const f of counted) {
    // the finding's own agent when the server names it; else its opportunity's; else the one agent with the step
    const named = f.agent || oppAgent.get([f.type, f.title, (f.saving || 0).toFixed(6)].join('\u0000'));
    const owners = named && agents.has(named) ? [named] : stepAgents((f.nodes || [f.title])[0]);
    if (owners.length === 1) agents.get(owners[0]).save += f.saving; else unattributed += f.saving;
  }
  const total = rep.summary?.totals?.cost || 0, saved = rep.summary?.replaceable?.cost || 0;
  return { ag, layout, box, runs, agents, decisions, router: ag.router && agents.get(ag.router), total, saved, unattributed, uncosted: uncostedCalls([rep]),
           links: ag.links || [], frames: layout.frames || [], findings: rep.summary?.findings || [],
           opps: rep.summary?.opportunities || [], ports: flowPorts(ag.links || [], box) };
}

// where each handoff leaves its decision and reaches its agent: a box's handoffs are spread along its edge in the
// order of their other ends, so no two arrows share an end and each share label sits beside its own arrow
function flowPorts(links, box) {
  const hand = links.filter(l => l.kind === 'handoff' && box.has(l.decision) && box.has(l.to_agent));
  const mid = id => box.get(id).x + box.get(id).w / 2, ports = new Map(hand.map(l => [l, {}]));
  const spread = (key, other, end) => {
    const groups = new Map();
    for (const l of hand) groups.set(l[key], [...(groups.get(l[key]) || []), l]);
    for (const [id, ls] of groups) {
      const b = box.get(id);
      ls.sort((p, q) => mid(p[other]) - mid(q[other]));
      ls.forEach((l, i) => { ports.get(l)[end] = ls.length === 1 ? mid(id) : b.x + b.w * (i + 1) / (ls.length + 1); });
    }
  };
  spread('decision', 'to_agent', 'x1'); spread('to_agent', 'decision', 'x2');
  return ports;
}

// the remarks: priced ones (the counted findings, by where they sit) first, then the rest
function flowRemarks(m, who = null) {
  if (who) {
    // only the chosen agent's: the others' savings left out, so a remark about several counts its part alone. No pins:
    // they would all sit on the same box
    const mine = new Map([...m.agents].map(([id, a]) => [id, id === who ? a : { ...a, save: 0 }]));
    return flowRemarks({ ...m, agents: mine, router: m.router?.id === who ? m.router : null }).filter(r => r.on.includes(who))
      .map(r => ({ ...r, title: r.title.startsWith('Another agent has') ? 'Calls to replace' : r.title, at: [-99, -99] }));
  }
  const out = [], top = id => { const b = m.box.get(id); return b ? [b.x + b.w - 8, b.y + 8] : [16, 16]; };
  const r = m.router;
  // only the counted part of an agent's spend can go, so a remark says how much of it that is
  const part = a => a.cost && !m.uncosted ? ` (${share(a.save, a.cost)})` : '';
  if (r) {
    if (r.save > 1e-9) out.push({ at: [m.box.get(r.id)?.x + m.box.get(r.id)?.w - 14 || 890, 28], on: [r.id], save: r.save,
      title: `The router takes ${share(r.cost, m.total) || '<1%'} of the spend`,
      text: n => `${money(r.save)} of what ${n(r.id)} spent${part(r)} went to calls a rule, a script or a cache could replace.` });
  }
  const others = [...m.agents.values()].filter(a => a.id !== m.ag.router && a.save > 1e-9).sort((a, b) => b.save - a.save);
  if (others.length) {
    const sum = others.reduce((s, a) => s + a.save, 0);
    out.push({ at: top(others[0].id), on: others.map(a => a.id), save: sum,
      // no name in the title: share-safe only relabels names in the text
      title: others.length > 1 ? 'Other agents have calls to replace too' : 'Another agent has calls to replace too',
      text: n => `${andList(others.map(a => `${money(a.save)} of what ${n(a.id)} spent${part(a)}`))} went to calls a rule, a script or a cache could replace.` });
  }
  if (m.unattributed > 1e-9) out.push({ at: [16, 16], on: [], save: m.unattributed, title: 'Counted on steps several agents share',
    text: () => 'Repeated choices on steps more than one agent runs; this report doesn’t say which agent’s calls they are.' });
  // not priced: the same data fetched by several agents, findings that add nothing, rare but costly agents, loops back
  for (const o of m.opps.filter(o => o.type === 'CROSS_AGENT_DUPLICATE' && (o.agents || []).length > 1).slice(0, 2))
    out.push({ at: top(o.agents[0]), on: o.agents.filter(a => m.box.has(a)), save: null, note: 'Not priced yet',
      title: 'Agents fetch the same data', text: n => `${andList(o.agents.map(n))} ${o.agents.length === 2 ? 'both' : 'all'} call ${n(o.title)} in the same run. Fetch it once and pass it in the handoff.` });
  const also = m.findings.filter(f => !f.counted && f.saving && (f.covered_by != null || f.held_out === 'overlap')).sort((a, b) => b.saving - a.saving)[0];
  if (also) {
    const at = (also.nodes || []).map(s => [...m.decisions.keys()].find(d => d === s)).find(Boolean);
    out.push({ at: at ? top(at) : [16, 16], on: at ? [at] : [], save: null, note: 'Adds nothing to the total',
      title: TITLE[also.type] || 'Also found', text: n => `${n(also.title)} saves ${money(also.saving)} on its own, but its calls are already counted above.` });
  }
  const perRun = a => a.runs ? a.cost / a.runs : 0;
  const typical = [...m.agents.values()].map(perRun).filter(Boolean).sort((a, b) => a - b);
  const median = typical[Math.floor(typical.length / 2)] || 0;
  for (const a of m.agents.values()) {
    if (a.id !== m.ag.router && m.runs && a.runs <= m.runs / 4 && median && perRun(a) >= 3 * median)
      out.push({ at: top(a.id), on: [a.id], save: null, note: 'No saving: shown for context', title: 'Rare but costly',
        text: n => `${n(a.id)} ran in ${a.runs} of ${m.runs} runs, at about ${money(perRun(a))} a run: ${Math.round(perRun(a) / median)}× the typical agent’s.` });
  }
  for (const l of m.links.filter(l => l.mode === 'return' && (l.kind === 'direct' || l.kind === 'handoff'))) {
    const from = l.kind === 'direct' ? l.from_agent : l.decision, cost = loopCost(l, m.uncosted);
    out.push({ at: top(from), on: [l.kind === 'direct' ? l.from_agent : m.decisions.get(l.decision)?.agent, l.to_agent].filter(a => a && m.box.has(a)),
      save: null, note: 'No saving: shown for context', title: 'A loop back',
      text: n => `${n(from)} handed work back to ${n(l.to_agent)} in ${plural(l.loop?.runs ?? l.runs, 'run')}.` +
        (cost?.zero ? '' : cost ? ` The repeated passes of ${n(l.to_agent)} cost ${cost.total}, ${cost.perRun} a run that repeats, ${cost.share} of the spend.`
          : l.loop && 'cost' in l.loop ? ' No amount: some of its model calls have no cost.' : '') });
  }
  return out;
}

// a curve from the bottom of one box to the top of another, or between their facing sides when the second isn't below
// the first (a chip handing work to an agent in its own row); and a loop for a hand back
const flowBeside = (a, b) => b.y < a.y + a.h;
const flowCurve = (a, b, p = {}) => {
  if (flowBeside(a, b)) {
    const right = b.x >= a.x, x1 = right ? a.x + a.w : a.x, x2 = right ? b.x - 2 : b.x + b.w + 2;
    const y1 = a.y + a.h / 2, y2 = b.y + b.h / 2, mid = (x1 + x2) / 2;
    return `M${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`;
  }
  const x1 = p.x1 ?? a.x + a.w / 2, y1 = a.y + a.h, x2 = p.x2 ?? b.x + b.w / 2, y2 = b.y;
  return `M${x1} ${y1} C ${x1} ${y1 + 45}, ${x2} ${y2 - 45}, ${x2} ${y2 - 2}`; };
const flowLoop = (a, b) => `M${a.x + 8} ${a.y + 10} C ${a.x - 26} ${a.y - 20}, ${b.x - 26} ${b.y + b.h + 20}, ${b.x + 8} ${b.y + b.h - 4}`;

// the most common path: from the router's first decision, each decision's busiest handoff (and the agents it
// starts together), skipping decisions that read only agents the path didn't reach. Costs are averages.
function flowTypicalRun(m) {
  const decs = [...m.decisions.values()].sort((a, b) => (m.box.get(a.id)?.x ?? 0) - (m.box.get(b.id)?.x ?? 0));
  const seen = new Set(m.router ? [m.router.id] : []), steps = [];  // the run starts at the router
  const routerOwn = m.router ? Math.max(0, m.router.cost - decs.reduce((s, d) => s + (d.cost || 0), 0)) / (m.runs || 1) : 0;
  if (m.router) steps.push([[m.router.id], routerOwn / 2]);
  for (const d of decs) {
    const reads = m.links.filter(l => l.kind === 'reads' && l.decision === d.id).map(l => l.from_agent);
    if (reads.length && !reads.some(a => seen.has(a))) continue;
    const hands = m.links.filter(l => l.kind === 'handoff' && l.decision === d.id && m.agents.has(l.to_agent));
    if (!hands.length) continue;
    const best = Math.max(...hands.map(l => l.share || 0));
    const to = hands.filter(l => (l.share || 0) === best || (l.mode === 'both' && (l.share || 0) >= best - 1e-9)).map(l => l.to_agent);
    steps.push([[d.id], (d.cost || 0) / (d.calls || 1)]);
    steps.push([to, to.reduce((s, a) => s + (m.agents.get(a).cost / (m.agents.get(a).runs || 1)), 0)]);
    to.forEach(a => seen.add(a));
  }
  if (m.router) steps.push([[m.router.id], routerOwn / 2]);
  return steps;
}

// a box's name, never cut: on one line, or on two split at a separator nearest the middle; a line still too long is
// drawn narrower to fit (textLength). The full name is also the box's tooltip.
// characters a line holds (12px bold, about 6.6px a character), less the room of a remark pin in the box's corner
const flowFit = (b, pinned) => Math.max(6, Math.floor((b.w - (pinned ? 36 : 20)) / 6.6));
function flowSplit(t, n) {
  if (t.length <= n) return [t];
  let best = -1;
  for (let i = 1; i < t.length - 1; i++) {
    if (!/[_\-\s.\/]/.test(t[i - 1]) || /\s/.test(t[i])) continue;  // break after a separator
    if (best < 0 || Math.abs(i - t.length / 2) < Math.abs(best - t.length / 2)) best = i;
  }
  const at = best > 0 ? best : Math.min(n, Math.ceil(t.length / 2));
  return [t.slice(0, at).trimEnd(), t.slice(at).trimStart()];
}
const flowLines = (t, b, pinned) => flowSplit(t, flowFit(b, pinned)).length;
function flowName(t, b, pad, pinned) {
  const n = flowFit(b, pinned), lines = flowSplit(t, n), y = lines.length > 1 ? [17, 31] : [22];
  return `<title>${esc(t)}</title>` + lines.map((l, i) => `<text class="t1" x="${b.x + pad}" y="${b.y + y[i]}"` +
    (l.length > n ? ` textLength="${b.w - pad - (pinned ? 26 : 10)}" lengthAdjust="spacingAndGlyphs"` : '') + `>${esc(l)}</text>`).join('');
}

// one agent at a time: what stays in full colour on the map when `who` is chosen. Its own box, the links into and out
// of it, and the boxes at their other ends; with nobody chosen, everything
function flowFocus(m, who) {
  if (!who) return { link: () => true, box: () => true, any: false };
  const from = l => l.from_agent || m.decisions.get(l.decision)?.agent;
  const link = l => l.to_agent === who || from(l) === who, near = new Set([who]);
  for (const d of m.decisions.values()) if (d.agent === who) near.add(d.id);
  for (const l of m.links) if (l.kind !== 'reads' && link(l)) [l.to_agent, from(l), l.decision].forEach(id => near.add(id));
  return { link, box: id => near.has(id), any: true };
}

// the numbers on the paths (`work` of a handoff: the calls the agent it started made, and their cost), just above the box a
// path leads to. A path back to an earlier agent runs in a narrow gap, so its numbers are listed under the map
const thousands = n => n >= 1e4 ? `${Math.round(n / 1000)}K` : n >= 1000 ? `${(n / 1000).toFixed(1).replace('.0', '')}K` : String(Math.round(n));
const pathText = (w, show) => [show.calls ? `${thousands(w.calls)} call${w.calls === 1 ? '' : 's'}` : '', show.cost && w.cost != null ? w.cost >= 100 ? `$${thousands(w.cost)}` : money(w.cost) : ''].filter(Boolean).join(' · ');
const pathPill = (x, y, text) => { const w = text.length * 6 + 10; return `<g class="mp-pill"><rect x="${x}" y="${y}" width="${w}" height="15" rx="7"></rect><text x="${x + w / 2}" y="${y + 11}" text-anchor="middle">${text}</text></g>`; };
function flowNumbers(m, s) {
  const f = flowFocus(m, s.who), above = new Map(), back = [];
  let pills = '';
  for (const l of m.links) {
    const b = m.box.get(l.to_agent), text = l.work && b && f.link(l) ? pathText(l.work, s.numbers) : '';
    if (!text) continue;
    if (l.kind === 'direct' && l.mode === 'return') { back.push(`<span>${esc(s.label(l.from_agent))} to ${esc(s.label(l.to_agent))} <b>${text}</b></span>`); continue; }
    const n = above.get(l.to_agent) || 0, port = m.ports.get(l)?.x2 ?? b.x + b.w / 2;
    above.set(l.to_agent, n + 1);
    pills += pathPill(Math.max(b.x - 4, port - 62), b.y - 25 - n * 17, text);
  }
  return { pills, back: back.join('') };
}

function flowBase(m, s) {
  const f = flowFocus(m, s.who), dim = on => on ? '' : ' fl-dim';
  const lab = id => esc(s.label(id));
  // a box with a remark's pin in its top right corner: its name keeps clear of the pin
  const pinned = b => s.remarks.some(r => r.at[0] >= b.x + b.w - 30 && r.at[0] <= b.x + b.w + 6 && r.at[1] >= b.y - 6 && r.at[1] <= b.y + 20);
  const on = new Set(s.active >= 0 ? s.remarks[s.active].on : []), cls = (base, id) => base + (on.has(id) ? ' hl' : '') + (s.live.has(id) ? ' is-live' : '') + dim(f.box(id));
  // the router's name, cost and share; on a bar too short for all of it, as much as fits
  const routerText = w => {
    const part = [lab(m.router.id), ' · router', ` · ${money(m.router.cost)}`, ` · ${share(m.router.cost, m.total)} of spend`];
    const all = [part, [part[0], part[2], part[3]], [part[0], part[2]], [part[0]]].map(x => x.join(''));
    return NEW_LOOK ? all.find(t => t.length * 6.8 < w - 30) ?? all[3] : all[0];
  };
  const parts = [`<defs><marker id="fl-arr" viewBox="0 0 10 10" refX="9" refY="5" ${NEW_LOOK ? 'markerWidth="11" markerHeight="11" markerUnits="userSpaceOnUse"' : 'markerWidth="7" markerHeight="7"'} orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" class="fl-arrow"></path></marker></defs>`];
  for (const f of m.frames) parts.push(`<rect class="fl-frame${dim(!f.any)}" x="${f.x}" y="${f.y}" width="${f.w}" height="${f.h}" rx="10"></rect><text class="fl-flabel${dim(!f.any)}" x="${f.x + 6}" y="${f.y + f.h - 6}">start together</text>`);
  for (const l of m.links) {
    if (l.kind === 'reads' && m.box.has(l.from_agent) && m.box.has(l.decision)) {
      const a = m.box.get(l.from_agent), d = m.box.get(l.decision);
      if (d.kind === 'chip' && d.agent === l.from_agent) continue;  // drawn inside that agent's box
      parts.push(`<path class="fl-reads${dim(f.link(l))}" d="M${a.x + a.w / 2 + 18} ${a.y} C ${a.x + a.w / 2 + 18} ${a.y - 50}, ${d.x + d.w / 2 + 18} ${d.y + d.h + 50}, ${d.x + d.w / 2 + 18} ${d.y + d.h}"></path>`);
    } else if (l.kind === 'handoff' && m.box.has(l.decision) && m.box.has(l.to_agent)) {
      const d = m.box.get(l.decision), a = m.box.get(l.to_agent), sh = l.share || 0, p = m.ports.get(l) || {};
      parts.push(`<path class="fl-hand${dim(f.link(l))}" stroke-width="${(1 + sh * 3.5).toFixed(2)}" marker-end="url(#fl-arr)" d="${flowCurve(d, a, p)}"></path>`);
      // the share sits just under the decision, on the side its arrow does not bend towards
      const x1 = p.x1 ?? d.x + d.w / 2, x2 = p.x2 ?? a.x + a.w / 2, right = x2 < x1;
      if (sh < 1 && flowBeside(d, a)) parts.push(`<text class="fl-share${dim(f.link(l))}" x="${a.x >= d.x ? d.x + d.w + 12 : d.x - 12}" y="${d.y + d.h + 8}" text-anchor="${a.x >= d.x ? 'start' : 'end'}">${Math.round(sh * 100)}%</text>`);
      else if (sh < 1) parts.push(`<text class="fl-share${dim(f.link(l))}" x="${x1 + (right ? 5 : -5)}" y="${d.y + d.h + 13}" text-anchor="${right ? 'start' : 'end'}">${Math.round(sh * 100)}%</text>`);
    } else if (l.kind === 'direct' && m.box.has(l.from_agent) && m.box.has(l.to_agent)) {
      parts.push(`<path class="fl-back${dim(f.link(l))}" marker-end="url(#fl-arr)" d="${flowLoop(m.box.get(l.from_agent), m.box.get(l.to_agent))}"></path>`);
    }
  }
  const rb = m.router && m.box.get(m.router.id);
  if (rb) {
    parts.push(`<g class="${cls('fl-router', m.router.id)}"><rect x="${rb.x}" y="${rb.y}" width="${rb.w}" height="${rb.h}" rx="6"></rect>` +
      `<text x="${rb.x + 10}" y="${rb.y + 16}">${routerText(rb.w)}</text></g>`);
  }
  for (const d of m.decisions.values()) {
    const b = m.box.get(d.id); if (!b || b.kind === 'chip') continue;
    parts.push(`<g class="${cls('fl-dec', d.id)}"><rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="8"></rect>` +
      flowName(s.label(d.id), b, 8, pinned(b)) + `<text class="t2" x="${b.x + 8}" y="${b.y + (flowLines(s.label(d.id), b, pinned(b)) > 1 ? 48 : 42)}">${plural(d.calls, 'call')}</text>` +
      `<text class="t2" x="${b.x + 8}" y="${b.y + (flowLines(s.label(d.id), b, pinned(b)) > 1 ? 63 : 58)}">${money(d.cost)}</text></g>`);
  }
  for (const a of m.agents.values()) {
    const b = m.box.get(a.id); if (!b || a.id === m.ag.router) continue;
    parts.push(`<g class="${cls('fl-agent', a.id)}"><rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="10" class="fl-bg"></rect>` +
      `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="10" class="fl-tint" fill-opacity="${(0.04 + (a.share || 0) * 1.4).toFixed(3)}"></rect>` +
      `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="10" class="fl-edge"></rect>` +
      flowName(s.label(a.id), b, 10, pinned(b)) + `<text class="t2" x="${b.x + 10}" y="${b.y + (flowLines(s.label(a.id), b, pinned(b)) > 1 ? 48 : 42)}">${a.runs} of ${m.runs} runs</text>` +
      `<text class="t2" x="${b.x + 10}" y="${b.y + (flowLines(s.label(a.id), b, pinned(b)) > 1 ? 63 : 58)}">${money(a.cost)} · ${share(a.cost, m.total)}</text></g>`);
  }
  // a decision an agent makes itself is a chip inside that agent's box, drawn over it: one line, its calls in the tooltip
  for (const d of m.decisions.values()) {
    const b = m.box.get(d.id); if (b?.kind !== 'chip') continue;
    const name = s.label(d.id), fit = Math.floor((b.w - 12) / 6);
    parts.push(`<g class="${cls('fl-dec fl-chip', d.id)}"><title>${esc(`${name}: ${plural(d.calls, 'call')}, ${money(d.cost)}`)}</title>` +
      `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="4"></rect>` +
      `<text class="t1" x="${b.x + 6}" y="${b.y + b.h - 6}"${name.length > fit ? ` textLength="${b.w - 12}" lengthAdjust="spacingAndGlyphs"` : ''}>${esc(name)}</text></g>`);
  }
  // with the new screens an agent's box is a button: it shows that agent alone, or everyone again
  if (NEW_LOOK) for (const a of m.agents.values()) {
    const b = m.box.get(a.id), on = s.who === a.id, what = `${s.label(a.id)}: ${on ? 'show all agents' : 'show only this agent'}`;
    if (b) parts.push(`<rect class="fl-hit${on ? ' on' : ''}" data-who="${esc(s.label(a.id))}" x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="10" tabindex="0" role="button" aria-pressed="${on}" aria-label="${esc(what)}"><title>${esc(what)}</title></rect>`);
  }
  return parts.join('');
}

function flowTraffic(m) {
  const dots = [];
  const along = (d, n, dur, cls) => { for (let i = 0; i < n; i++)
    dots.push(`<circle r="3.2" class="${cls}"><animateMotion dur="${dur}s" repeatCount="indefinite" begin="${(-i * dur / n).toFixed(2)}s" path="${d}"></animateMotion></circle>`); };
  for (const l of m.links) {
    if (l.kind === 'handoff' && m.box.has(l.decision) && m.box.has(l.to_agent))
      along(flowCurve(m.box.get(l.decision), m.box.get(l.to_agent), m.ports.get(l)), Math.max(1, Math.round((l.share || 0) * 4)), 3.2, 'fl-dot');
    if (l.kind === 'direct' && l.mode === 'return' && m.box.has(l.from_agent) && m.box.has(l.to_agent))
      along(flowLoop(m.box.get(l.from_agent), m.box.get(l.to_agent)), 1, 4, 'fl-dot loop');
  }
  return dots.join('');
}

function renderFlow(q, data) {
  const names = flowWorkflows(data);
  q('flowNone').hidden = names.length > 0;
  q('flowBody').hidden = !names.length;
  if (!names.length) {
    q('flowNone').innerHTML = '<p>No agent flow to draw: each workflow in this dataset has one agent, so nothing hands work to anything else. Open a workflow from the savings report to see its steps.</p>';
    return null;
  }
  const s = { active: -1, live: new Set(), traffic: !reduceMotion(), remarks: [], label: x => x, run: null, who: null, numbers: { calls: true, cost: true } };
  let m = null;
  // share-safe: neutral labels instead of names (the router, Agent A.., Decision 1.., Step 1..), so a shared diagram
  // holds no name and no pseudonym anyone could match; labels follow the layout, left to right
  let safeLabels = new Map();
  const safeFor = (id, word = 'Step') => {
    if (!safeLabels.has(id)) safeLabels.set(id, `${word} ${[...safeLabels.values()].filter(v => v.startsWith(word)).length + 1}`);
    return safeLabels.get(id);
  };
  const shortName = (id, word) => q('flowSafe').checked ? safeFor(id, word) : plainName(id);
  const traffic = () => { const f = flowFocus(m, s.who); q('flowTrafficLayer').innerHTML = s.traffic ? flowTraffic({ ...m, links: m.links.filter(f.link) }) : ''; };
  const draw = () => {
    s.label = id => shortName(id);
    q('flowBase').innerHTML = flowBase(m, s);
    const n = id => `<code>${esc(s.label(id))}</code>`;
    q('flowRemarks').innerHTML = s.remarks.map((r, i) => `<li data-i="${i}" class="${i === s.active ? 'on' : ''}">` +
      `<button type="button" class="fl-n${r.save == null ? ' plain' : ''}" data-i="${i}" aria-pressed="${i === s.active}">${i + 1}</button>` +
      `<span><b>${esc(r.title)}</b> ${r.text(n)}<br>${r.save != null ? `<span class="fl-sv">${money(r.save)}</span> <span class="pill ${TIER.medium[0]}">counted</span>` : `<span class="fl-note">${esc(r.note || '')}</span>`}</span></li>`).join('');
    q('flowPins').innerHTML = s.remarks.map((r, i) => `<g class="fl-pin${r.save == null ? ' plain' : ''}${i === s.active ? ' on' : ''}"><circle cx="${r.at[0]}" cy="${r.at[1]}" r="11"></circle>` +
      `<text x="${r.at[0]}" y="${r.at[1] + 4}" text-anchor="middle">${i + 1}</text></g>`).join('');
    if (NEW_LOOK) extras();
    q('flowSum').innerHTML = `<b>${money(m.total)}</b> spent${m.uncosted ? ' (partial)' : ''} · ${m.uncosted ? m.saved ? `${money(m.saved)} could be saved` : `the cost of ${m.uncosted.all ? 'its' : 'some'} LLM calls is missing` : `${money(m.saved)} (${share(m.saved, m.total)}) could be saved`}` +
        (m.saved ? ` <span class="pill ${(m.findings.some(f => f.counted && f.risk === 'low') ? TIER.low : TIER.medium)[0]}">${m.findings.every(f => !f.counted || f.risk !== 'low') ? 'All review first' : 'Partly ready'}</span>` : '');
  };
  // what the new screens add to this one: the paths' numbers and, for a chosen agent, its figures
  const extras = () => {
    const { pills, back } = flowNumbers(m, s), a = s.who && m.agents.get(s.who);
    q('flowPills').innerHTML = pills;
    q('flowBack').hidden = !back;
    q('flowBack').innerHTML = `<b><i class="mp-k loop"></i>Goes back:</b>${back}`;
    q('flowFact').hidden = !a;
    q('flowFact').innerHTML = a ? `<b>${esc(s.label(a.id))}</b>${m.uncosted ? '' : `<span>${money(a.cost)}, ${share(a.cost, m.total)} of the spend</span>`}<span>in ${count(a.runs)} of ${plural(m.runs, 'run')}</span><span>${a.save > 1e-9 ? `${money(a.save)} could be saved` : 'nothing counted to save'}</span>` : '';
    if (a && !s.remarks.length) q('flowRemarks').innerHTML = '<li class="ag-none"><span>No remarks on this agent.</span></li>';
  };
  const load = (wf, who = null) => {
    stopRun();
    m = flowModel(data.reports[wf]);
    s.who = who;
    const byX = ids => ids.sort((a, b) => (m.box.get(a)?.x ?? 0) - (m.box.get(b)?.x ?? 0) || (m.box.get(a)?.y ?? 0) - (m.box.get(b)?.y ?? 0));
    safeLabels = new Map([
      ...(m.router ? [[m.router.id, 'Router']] : []),
      ...byX([...m.agents.keys()].filter(id => id !== m.ag.router)).map((id, i) => [id, `Agent ${String.fromCharCode(65 + i % 26)}${i >= 26 ? Math.floor(i / 26) : ''}`]),
      ...byX([...m.decisions.keys()]).map((id, i) => [id, `Decision ${i + 1}`]),
    ]);
    s.remarks = flowRemarks(m, who); s.active = -1;
    const L = m.layout; const W = L.width || 920, wide = NEW_LOOK ? Math.max(W, 720) : W;  // a small map keeps its size, in the middle
    q('flowSvg').setAttribute('viewBox', `${(W - wide) / 2} 0 ${wide} ${L.height || 440}`);
    if (NEW_LOOK) {  // a report made before the paths had numbers doesn't offer them
      const numbers = m.links.some(l => l.work);
      q('flowNumbers').hidden = !numbers;
      q('flowHow').innerHTML = flowHow(numbers);
    }
    traffic();
    draw();
  };
  const stopRun = () => { clearTimeout(s.run); s.run = null; s.live = new Set(); q('flowToken').innerHTML = ''; q('flowRun').hidden = true;
    q('flowPlay').textContent = '▶ Play a typical run'; if (m) draw(); };
  const playRun = () => {
    stopRun();
    const steps = flowTypicalRun(m); let i = 0, cost = 0;
    q('flowRun').hidden = false; q('flowPlay').textContent = '■ Stop';
    const next = () => {
      if (i >= steps.length) { q('flowRun').textContent = `A typical run: ${steps.length} steps, about ${money(cost)}. The most common path, with average costs; not a recorded run.`;
        s.live = new Set(); draw(); s.run = setTimeout(stopRun, 2600); return; }
      const [ids, c] = steps[i]; cost += c;
      const cs = ids.map(id => m.box.get(id)).filter(Boolean).map(b => [b.x + b.w / 2, b.y + b.h / 2]);
      const [x, y] = [cs.reduce((a, p) => a + p[0], 0) / cs.length, cs.reduce((a, p) => a + p[1], 0) / cs.length];
      q('flowToken').innerHTML = `<circle class="fl-token" r="7" cx="${x}" cy="${y}"></circle>`;
      s.live = new Set(ids); draw();
      q('flowRun').textContent = `A typical run, step ${i + 1} of ${steps.length}: ${ids.map(id => s.label(id)).join(' + ')} · about ${money(cost)} so far`;
      i++; s.run = setTimeout(next, reduceMotion() ? 1400 : 1100);
    };
    next();
  };
  const select = i => { s.active = i === s.active ? -1 : i; draw(); };
  q('flowRemarks').addEventListener('click', e => { const b = e.target.closest('[data-i]'); if (b) select(+b.dataset.i); });
  q('flowPlay').addEventListener('click', () => s.run ? stopRun() : playRun());
  q('flowTraffic').checked = s.traffic;
  q('flowTraffic').addEventListener('change', e => { s.traffic = e.target.checked; traffic(); });
  q('flowSafe').addEventListener('change', draw);
  q('flowPickWrap').hidden = names.length < 2;
  q('flowPick').innerHTML = names.map(n => `<option value="${esc(n)}">${esc(plainName(n))}</option>`).join('');
  q('flowPick').addEventListener('change', e => load(e.target.value));
  if (NEW_LOOK) {
    q('flowSvg').setAttribute('role', 'group');  // its boxes are buttons
    q('flowHow').hidden = false;
    for (const [slot, k] of [['flowCalls', 'calls'], ['flowCosts', 'cost']]) {
      q(slot).checked = true;
      q(slot).addEventListener('change', e => { s.numbers[k] = e.target.checked; draw(); });
    }
    q('flowLegend').innerHTML = FLOW_LEGEND;
  }
  load(names[0]);
  return { names, label: shortName, load, model: () => m, remarks: () => s.remarks, typicalRun: () => flowTypicalRun(m), stop: stopRun };
}

// the overview's two views, as tabs: click, arrow keys, Home and End; one tab in the tab order
function wireTabs(q, onShow) {
  const order = ['savings', 'flow', 'live', 'workflows', 'calc'];
  const views = { savings: q('viewSavings'), flow: q('viewFlow'), live: q('viewLive'), workflows: q('viewWorkflows'), calc: q('viewCalc') };
  const tabs = Object.fromEntries(order.map(v => [v, q('tabs').querySelector(`[data-view="${v}"]`)]));
  const show = v => { for (const k of order) { const on = k === v; tabs[k].setAttribute('aria-selected', String(on)); tabs[k].tabIndex = on ? 0 : -1; views[k].hidden = !on; } onShow(v); };
  q('tabs').addEventListener('click', e => { const b = e.target.closest('[data-view]'); if (b) show(b.dataset.view); });
  q('tabs').addEventListener('keydown', e => {
    const at = order.findIndex(k => tabs[k] === e.target); if (at < 0) return;
    const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: order.length - 1 }[e.key]; if (to == null) return;
    e.preventDefault(); const v = order[(to + order.length) % order.length]; tabs[v].focus(); show(v);
  });
  show('savings');
  return show;
}

// ---- The screens under Agent flow, drawn when the report says `new_screens`: Flow, and two that need numbers of their own.
// Conversations (`data.conversations`): a conversation is the runs of one trace, in order; a request is one of them. What
// each request sends again is the history it starts with. All agents together: an agent a request starts clean has none.
// Expensive runs (`reports[workflow].expensive_runs`): the tenth of the runs that cost the most against a typical run (the
// middle half), and which steps make the difference: more calls, or bigger calls. It explains a cost and is no saving.
// An agent chosen on the map or in the list holds on Flow and Expensive runs. Names follow share-safe on all three.

const key = (c, text) => `<span><i class="mp-k ${c}"></i>${text}</span>`;
const FLOW_LEGEND = '<b>Legend</b>' + key('router', 'router: decides who works next') + key('dec', 'decision') + key('agent', 'agent, stronger = more of the spend') +
  key('hand', 'hands work to, thicker = more runs') + key('reads', 'result it reads') + key('loop', 'goes back to an earlier agent');
const flowHow = numbers => `<h4>How to read this map</h4><ul>
  <li><b>Agents:</b> follow the arrows from top to bottom. The bar on top decides, the dashed boxes are its decisions, and the other boxes are the agents that do the work.</li>${numbers ? '\n  <li><b>Numbers on a path:</b> the model calls that agent made after this handoff, and what that work cost.</li>' : ''}
  <li><b>One agent:</b> click its box, or choose it above the map, to see only its work.</li></ul>`;

const nth = (n, plus) => `${n}${['th', 'st', 'nd', 'rd'][n] || 'th'}${plus ? ' and later' : ''} request`;
const pct = (part, whole) => `${Math.round(100 * part / (whole || 1))}%`;
const actionName = (id, name) => name(id).replace(/^llm_call ← user_prompt$/, 'LLM call after the prompt').replace(/^llm_call ← /, 'LLM call after ');
const cut = (t, n) => t.length > n ? `${t.slice(0, n - 1)}…` : t;
const unpricedNote = n => n ? `<p class="cs-note">${plural(n, 'model call')} ${n === 1 ? 'has' : 'have'} no cost, so ${n === 1 ? 'it is' : 'they are'} left out of the amounts here.</p>` : '';
// how much of a request is history, as one of five tones
const historyTone = v => v < .01 ? 0 : v < .25 ? 1 : v < .5 ? 2 : v < .75 ? 3 : 4;
const ROWS = 10;  // conversations shown at first, and added by each "Show more"

// what a request did: its costliest agents' actions, the rest in one row, and the tools, which have no cost of their own
function workTable(w, name) {
  const many = w.agents > 1;
  return `<table class="cs-work"><tbody>${(w.top || []).map(t => `<tr>${many ? `<td><b>${esc(name(t.agent, 'Agent'))}</b></td>` : ''}<td>${esc(actionName(t.step, name))}</td><td class="num">${plural(t.calls, 'call')}</td><td class="num">${money(t.cost)}</td></tr>`).join('')}` +
    (w.more?.actions ? `<tr class="rest">${many ? '<td></td>' : ''}<td>${plural(w.more.actions, 'more action')}</td><td></td><td class="num">${money(w.more.cost)}</td></tr>` : '') + '</tbody></table>' +
    (w.tools?.length ? `<p class="why">Tools it ran: ${w.tools.map(t => esc(name(t.name)) + (t.calls > 1 ? ` ×${count(t.calls)}` : '')).join(', ')}${w.tools_more ? ` and ${w.tools_more} more` : ''}</p>` : '');
}

// the average request of a conversation: the 1st, the 2nd and so on, each a box with its new input and its history
function requestLane(c, open, name) {
  const R = c.requests, W = 760, gap = 22, w = Math.min(126, (W - 20 - gap * (R.length - 1)) / R.length), max = Math.max(...R.map(r => r.input), 1);
  const X = i => 10 + i * (w + gap), fit = Math.floor((w - 14) / 5.9);
  const box = (r, i) => {
    const x = X(i), h = r.input / max * 104, old = r.carried / max * 104, from = i ? X(i - 1) + w * .6 : x + w * .4, to = x + w * .4, on = open === i;
    const text = pathText({ calls: Math.round(r.calls * r.count), cost: r.cost * r.count }, { calls: true, cost: true });
    const act = actionName(r.work.main.step, name), lines = r.work.agents > 1 ? [name(r.work.main.agent, 'Agent'), act] : act.startsWith('LLM call ') ? ['LLM call', act.slice(9)] : ['', act];
    return `<path class="fl-hand" stroke-width="2" marker-end="url(#cv-arr)" d="${i ? `M${from} 8 C ${from} -16, ${to} -16, ${to} 6` : `M${to} -11 L${to} 6`}"></path>` + pathPill(x + w / 2 - text.length * 3 - 5, -29, text) +
      `<g class="cv-box${on ? ' on' : ''}" data-request="${i}" role="button" tabindex="0" aria-pressed="${on}" aria-label="${nth(r.n, r.plus)}: ${tokens(r.input)} input tokens a call, ${pct(r.carried, r.input)} history">` +
      `<rect class="cv-bg" x="${x}" y="8" width="${w}" height="244" rx="10"></rect>` +
      `<text class="t1" x="${x + 10}" y="27">${r.plus ? nth(r.n).replace(' request', '+ request') : nth(r.n)}</text><text class="t2" x="${x + 10}" y="43">${count(r.conversations)} ${i ? 'reach it' : 'start'}</text>` +
      `<rect class="cv-new" x="${x + 10}" y="${196 - h}" width="${w * .22}" height="${h - old}"></rect><rect class="cv-old" x="${x + 10}" y="${196 - old}" width="${w * .22}" height="${old}"></rect>` +
      `<text class="cv-pc" x="${x + w * .22 + 18}" y="158">${r.carried ? pct(r.carried, r.input) : 'new'}</text>` + (r.carried ? `<text class="t2" x="${x + w * .22 + 18}" y="172">history</text>` : '') +
      (i && r.ratio && r.ratio.toFixed(1) !== '1.0' ? `<text class="t2" x="${x + w * .22 + 18}" y="192">${r.ratio.toFixed(1)}× cost</text>` : '') +
      `<line class="cv-line" x1="${x}" x2="${x + w}" y1="206" y2="206"></line><text class="cv-who" x="${x + 9}" y="223">${esc(cut(lines[0], fit))}</text><text class="cv-act" x="${x + 9}" y="239">${esc(cut(lines[1], fit))}</text></g>`;
  };
  return `<svg class="fl-svg cv-svg" viewBox="0 -34 ${W} 294" role="group" aria-label="Conversations, request by request"><defs><marker id="cv-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 z" class="fl-arrow"></path></marker></defs>${R.map(box).join('')}</svg>`;
}

function renderConversations(host, c, name, shareSafe) {
  const wide = new Set();  // rows opened to their whole length
  let shown = ROWS, lane = null, cell = null;  // the open box of the lane, and the open square: [row, request]
  const narrow = () => typeof matchMedia === 'function' && matchMedia('(max-width: 640px)').matches;
  const laneFacts = r => `<div class="cs-open" role="status"><p><b>${nth(r.n, r.plus)}</b><span>${r.calls.toFixed(1)} model calls</span><span>${money(r.cost)} each</span><span>${tokens(r.input)} input tokens a call</span><span>${pct(r.carried, r.input)} history</span></p><p class="cs-tot">In all ${count(r.count)} of them:</p>${workTable(r.work, name)}</div>`;
  const cellFacts = (r, i) => {
    const x = r.cells[i];
    return `<div class="cs-open" role="status"><p><b>Request ${i + 1} of ${r.requests}</b><span>${plural(x.calls, 'model call')}</span><span>${money(x.cost)}</span><span>${pct(x.carried, x.input)} history</span></p>${workTable(x.work, name)}` +
      `<p class="why">${x.workflow && !shareSafe() ? `Workflow: ${esc(plainName(x.workflow))}. ` : ''}${r.code && !shareSafe() ? `Conversation <code>${esc(r.code)}</code>. ` : ''}${x.carried ? 'History is worth its cost when the request builds on it. When it doesn’t, start a new conversation.' : 'Nothing before it is sent again.'}</p></div>`;
  };
  const square = (r, ri, x, i) => {
    const on = cell && cell[0] === ri && cell[1] === i, w = x.work;
    const t = `Request ${i + 1}: ${pct(x.carried, x.input)} history, ${money(x.cost)}. Most of it: ${w.agents > 1 ? `${name(w.main.agent, 'Agent')}, ` : ''}${actionName(w.main.step, name)}`;
    return `<button type="button" class="cs-c t${historyTone(x.carried / (x.input || 1))}${on ? ' on' : ''}" data-row="${ri}" data-i="${i}" aria-expanded="${!!on}" title="${esc(t)}" aria-label="${esc(t)}"></button>`;
  };
  const row = (r, ri) => {
    const cols = narrow() ? 9 : 24, long = r.cells.length > cols && !wide.has(ri), cells = long ? r.cells.slice(0, cols - 1) : r.cells, left = r.cells.length - cells.length;
    return `<li><b class="cs-cost">${money(r.cost)}</b><div class="cs-line">${cells.map((x, i) => square(r, ri, x, i)).join('')}` +
      (left ? `<button type="button" class="cs-more" data-wide="${ri}" aria-label="Show ${left} more requests">+${left}</button>` : r.requests > r.cells.length ? `<span class="cs-more">+${count(r.requests - r.cells.length)} not listed</span>` : '') +
      `</div>${cell && cell[0] === ri ? cellFacts(r, cell[1]) : ''}</li>`;
  };
  const draw = () => {
    const many = c.requests[0].work.agents > 1, listed = c.rows.slice(0, shown), rest = c.count - listed.length;
    const restCost = c.cost - listed.reduce((s, r) => s + r.cost, 0), next = Math.min(ROWS, c.rows.length - listed.length);
    host.innerHTML = `<h3 class="cs-paper">Conversations</h3>
      <p class="cs-lead"><b>${count(c.top.count)} of ${plural(c.count, 'conversation')}</b> ${c.top.count === 1 ? 'holds' : 'hold'} <b>${Math.round(c.top.share * 100)}% of the cost</b></p>
      <p class="cs-key"><span><i class="cs-c t0"></i>New input</span><span><i class="cs-c t1"></i><i class="cs-c t2"></i><i class="cs-c t3"></i><i class="cs-c t4"></i>History sent again, stronger = more</span></p>
      <h3 class="cs-h">What each request carries</h3>
      <p class="cs-sub">Each box is the average request, and the numbers above it are totals. At its foot: ${many ? 'the agent and action' : 'the action'} that cost the most. Click one for the full list.</p>
      <div class="cs-map"><div class="fl-scroll" tabindex="0" aria-label="Requests of a conversation, scrolls sideways">${requestLane(c, lane, name)}</div>${lane == null ? '' : laneFacts(c.requests[lane])}</div>
      <h3 class="cs-h">The most expensive conversations</h3>
      <p class="cs-sub">Each row is a conversation, each square a request. Click a square to see what it did.</p>
      <ol class="cs-rows">${listed.map(row).join('')}</ol>` +
      (rest ? `<p class="cs-rest">${next ? `<button type="button" class="fl-btn" data-more>Show ${next} more</button>` : ''}<span>${plural(rest, 'smaller conversation')}, ${pct(restCost, c.cost)} of the cost</span></p>` : '') +
      `<p class="cs-note">History is what a request starts with beyond the conversation’s first call, by its token count. It is an estimate.</p>${unpricedNote(c.unpriced)}`;
  };
  const focus = sel => host.querySelector(sel)?.focus({ preventScroll: true });
  const openBox = e => {
    const g = e.target.closest?.('[data-request]'); if (!g) return false;
    const i = +g.dataset.request, left = host.querySelector('.fl-scroll')?.scrollLeft;
    lane = lane === i ? null : i; draw();
    if (host.querySelector('.fl-scroll')) host.querySelector('.fl-scroll').scrollLeft = left;
    focus(`[data-request="${i}"]`);
    return true;
  };
  host.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && openBox(e)) e.preventDefault(); });
  host.addEventListener('click', e => {
    if (openBox(e)) return;
    const d = e.target.closest?.('button')?.dataset; if (!d) return;
    if (d.i != null) { const ri = +d.row, i = +d.i; cell = cell && cell[0] === ri && cell[1] === i ? null : [ri, i]; draw(); focus(`[data-row="${ri}"][data-i="${i}"]`); }
    else if (d.wide != null) { wide.add(+d.wide); draw(); focus(`[data-row="${d.wide}"]`); }
    else if (d.more != null) { const from = shown; shown += ROWS; draw(); focus(`[data-row="${from}"]`); }
  });
  return draw;
}

const EVEN = 1.25;  // the expensive tenth costs less than this many typical runs: nothing stands out
function expensiveHtml(x, who, name) {
  const me = who ? x.by_agent?.[who] : null, part = me || x, n = me ? esc(name(who, 'Agent')) : '', many = x.agents > 1 && !me;
  const [mid, hi] = x.cost, times = hi / mid, even = !(times >= EVEN), whole = hi - mid, extra = me ? me.extra : whole;
  const flat = me && extra < whole * .03, calls = Math.round(100 * Math.max(0, Math.min(1, part.more)));
  const lead = (a, b) => `<p class="cs-lead">${a}</p><p class="cs-sub">${b}</p>`;
  if (who && !me && !x.steps.every(s => s.agent === who))  // it called no model, or none with a cost
    return `<h3 class="cs-paper">Expensive runs</h3>${lead(`<b>${esc(name(who, 'Agent'))}</b> has no cost in these runs`, 'So it isn’t why some runs cost more. Choose another agent, or all of them.')}`;
  const num = v => v < 10 ? v.toFixed(1).replace(/\.0$/, '') : count(Math.round(v));
  const top = Math.max(...part.tenths, 1e-12), steps = part.steps.filter(s => s.extra > extra * .01), most = Math.max(...steps.flatMap(s => s.cost), 1e-12);
  const first = flat ? Object.entries(x.by_agent).sort((a, b) => b[1].extra - a[1].extra)[0] : null;
  return '<h3 class="cs-paper">Expensive runs</h3>' +
    (even ? lead('<b>All runs cost about the same</b>', `The most expensive tenth costs ${times.toFixed(1)}× a typical run, so there is no group of runs to chase here.`)
      : flat ? lead(`<b>${n}</b> isn’t why some runs cost more`, `An expensive run costs ${money(whole)} more than a typical one. ${n} adds ${extra > whole * .005 ? `only ${money(extra)}` : 'nothing'} of it. Most of it comes from <b>${esc(name(first[0], 'Agent'))}</b>: ${pct(first[1].extra, whole)}.`)
        : me ? lead(`<b>${n}</b> is <b>${pct(extra, whole)} of the extra cost</b> of an expensive run`, `An expensive run costs ${money(whole)} more than a typical one. ${n} adds ${money(extra)} of it: ${money(me.cost[0])} in a typical run, <b>${money(me.cost[1])}</b> in an expensive one.`)
          : lead(`The most expensive <b>10% of runs</b> hold <b>${Math.round(x.share * 100)}% of the cost</b>`, `Such a run costs <b>${money(hi)}</b>, ${times.toFixed(1)}× a typical run (${money(mid)}).`)) +
    (even ? '' : '<p class="cs-key"><span><i class="cs-c t0"></i>Typical run</span><span><i class="cs-c t3"></i>Expensive run</span></p>') +
    `<h3 class="cs-h">All ${count(x.runs)} runs, from the cheapest to the most expensive</h3>
    <div class="xr-bars" role="img" aria-label="Average cost of a run in each tenth of the runs: ${part.tenths.map(money).join(', ')}">${part.tenths.map((v, i) => `<div><b>${i === 0 || i === 4 || i === 9 ? money(v) : ''}</b><i class="${i === 9 && !even ? 't3' : 't0'}" style="height:${Math.max(2, Math.round(v / top * 120))}px"></i></div>`).join('')}</div>
    <p class="cs-note">Each bar is a tenth of the runs. Its height is ${me ? `what ${n} costs in such a run, on average` : 'the average cost of a run'}.</p>` +
    (even || flat ? '' : `<h3 class="cs-h">What makes ${me ? n : 'them'} cost more</h3>
    <p class="cs-sub">${calls >= 60 ? '<b>Mostly more calls:</b> the same steps run more times.' : calls <= 40 ? '<b>Mostly bigger calls:</b> the steps run about as often, but each call costs more.' : '<b>Both:</b> steps run more times, and each call costs more.'} ${calls}% of the extra ${money(extra)} is more calls, ${100 - calls}% is bigger calls.</p>
    <table class="xr-t"><thead><tr><th>${many ? 'Agent and step' : 'Step'}</th><th><span class="sr">Cost in a typical and in an expensive run</span></th><th class="num">Calls in a run</th><th class="num">Input in a call</th><th class="num">Adds</th></tr></thead><tbody>${steps.map(s =>
      `<tr><td>${many ? `<b>${esc(name(s.agent, 'Agent'))}</b><br>` : ''}<span>${esc(actionName(s.step, name))}</span></td>` +
      `<td class="xr-two"><i class="t0" style="width:${(s.cost[0] / most * 100).toFixed(1)}%"></i><i class="t3" style="width:${(s.cost[1] / most * 100).toFixed(1)}%"></i></td>` +
      `<td class="num">${num(s.calls[0])} → <b>${num(s.calls[1])}</b></td><td class="num">${s.input[1] ? `${tokens(Math.round(s.input[0]))} → <b>${tokens(Math.round(s.input[1]))}</b>` : ''}</td><td class="num"><b>+${money(s.extra)}</b></td></tr>`).join('')}` +
      (part.rest?.steps && part.rest.cost > extra * .005 ? `<tr class="rest"><td>${plural(part.rest.steps, 'other step')}</td><td></td><td></td><td></td><td class="num">+${money(part.rest.cost)}</td></tr>` : '') +
    '</tbody></table><p class="why">This shows where the extra cost comes from. It isn’t a saving: some runs cost more because they do more.</p>') + unpricedNote(x.unpriced);
}

// Flow, Conversations and Expensive runs as the parts of Agent flow, with one bar that chooses the workflow and the agent.
// `flow` is renderFlow's (null with no map to draw). Conversations shows only when some conversation has a second request.
// A host with a menu of its own lists the parts there; without one (`tabs`) they are buttons above the screen.
function renderScreens(q, data, flow, { tabs, onOpen }) {
  const c = data.conversations, reports = data.reports || {}, costly = Object.keys(reports).filter(n => reports[n]?.expensive_runs)
    .sort((a, b) => (reports[b].summary?.totals?.cost || 0) - (reports[a].summary?.totals?.cost || 0));
  const LIST = [['map', 'Flow', flow], ['conversations', 'Conversations', c?.count > 1 && c.multi && c.requests?.length], ['expensive', 'Expensive runs', costly.length]].filter(([, , on]) => on);
  if (!LIST.length || (LIST.length === 1 && flow)) LIST.length = 0;  // the map alone has no parts to choose from
  const name = flow ? flow.label : id => plainName(id), safe = () => !!flow && q('flowSafe').checked;
  const workflows = { map: flow?.names || [], expensive: costly, conversations: [] };
  const agentsOf = wf => { const l = [...(reports[wf]?.graph?.agent_graph?.agents || [])]; return l.length > 1 ? l.sort((a, b) => b.cost - a.cost) : []; };
  let at = LIST[0]?.[0] ?? 'map', wf = workflows[at][0], who = null;
  const conversations = LIST.some(([id]) => id === 'conversations') ? renderConversations(q('scConversations'), c, name, safe) : null;
  const expensive = () => { if (reports[wf]?.expensive_runs) q('scExpensive').innerHTML = expensiveHtml(reports[wf].expensive_runs, who, name); };
  q('flowPickWrap').hidden = true;  // the workflow is chosen in the bar
  if (flow) q('flowBody').dataset.screen = 'map';  // on paper it prints also when another screen is open
  // a box and an option carry the agent's label, never its name while share-safe is on
  const idOf = label => agentsOf(wf).find(a => name(a.id, 'Agent') === label)?.id ?? null;
  const has = (w, a) => agentsOf(w).some(x => x.id === a);
  const bar = () => {
    const conv = at === 'conversations', list = workflows[at], agents = conv ? [] : agentsOf(wf), all = agents.reduce((s, a) => s + a.cost, 0);
    const option = (v, text, on) => `<option value="${esc(v)}"${on ? ' selected' : ''}>${esc(text)}</option>`;
    q('scBar').innerHTML = (list.length > 1 ? `<label>Workflow <select data-pick="workflow">${list.map(n => option(n, plainName(n), n === wf)).join('')}</select></label>` : '') +
      (agents.length ? `<label>Agent <select data-pick="agent">${option('', 'All agents', !who)}${agents.map(a => option(name(a.id, 'Agent'), name(a.id, 'Agent') + (all ? ` · ${share(a.cost, all) || '0%'}` : ''), a.id === who)).join('')}</select></label>` : '') +
      (who && agents.length ? '<button type="button" class="fl-btn" data-all>Show all agents</button>' : '') +
      (conv && who ? `<span class="ag-all">All agents together. ${esc(name(who, 'Agent'))} stays chosen on the other screens.</span>` : '');
    q('scBar').hidden = !q('scBar').innerHTML;
  };
  // the workflow and the agent on screen; a screen without the chosen workflow, or the agent, opens the first that has it
  const paint = () => {
    const list = workflows[at];
    if (at !== 'conversations') {
      if (!list.includes(wf)) wf = list[0];
      if (who && !has(wf, who)) wf = list.find(w => has(w, who)) ?? wf;
      if (who && !has(wf, who)) who = null;
    }
    if (at === 'map' && flow) flow.load(wf, who);
    if (at === 'expensive') expensive();
    if (at === 'conversations') conversations();
    bar();
  };
  const show = () => {
    const none = { map: !flow && LIST.length > 0, conversations: !conversations, expensive: !costly.length };
    q('flowNone').hidden = !!flow || LIST.length > 0;
    q('flowBody').hidden = at !== 'map' || !flow;
    q('scConversations').hidden = at !== 'conversations' || none.conversations;
    q('scExpensive').hidden = at !== 'expensive' || none.expensive;
    if (at !== 'map') flow?.stop();
    q('scTabs').hidden = !tabs || LIST.length < 2;
    q('scTabs').innerHTML = LIST.map(([id, label]) => `<button type="button" data-screen="${id}" aria-pressed="${id === at}">${label}</button>`).join('');
    paint();
  };
  const choose = a => { who = a || null; paint(); };
  q('scTabs').addEventListener('click', e => { const id = e.target.closest?.('[data-screen]')?.dataset.screen; if (id) { at = id; show(); q('scTabs').querySelector(`[data-screen="${id}"]`)?.focus(); onOpen(); } });
  q('scBar').addEventListener('change', e => {
    const k = e.target.dataset.pick;
    if (k === 'workflow') { wf = e.target.value; if (!has(wf, who)) who = null; paint(); } else choose(idOf(e.target.value));
    q('scBar').querySelector(`[data-pick="${k}"]`)?.focus();
  });
  q('scBar').addEventListener('click', e => { if (e.target.closest?.('[data-all]')) { choose(null); q('scBar').querySelector('[data-pick="agent"]')?.focus(); } });
  const box = e => {
    const label = e.target.closest?.('[data-who]')?.dataset.who, id = label && idOf(label); if (!id) return;
    e.preventDefault?.();
    choose(who === id ? null : id);
    [...q('flowSvg').querySelectorAll('[data-who]')].find(b => b.dataset.who === label)?.focus({ preventScroll: true });
  };
  if (flow) {
    q('flowSvg').addEventListener('click', box);
    q('flowSvg').addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') box(e); });
    q('flowSafe').addEventListener('change', () => { bar(); conversations?.(); expensive(); });
  }
  conversations?.();
  if (costly.length) { const now = wf; wf = costly.includes(wf) ? wf : costly[0]; expensive(); wf = now; }  // for paper, where every screen prints
  show();
  return {
    parts: () => LIST.map(([id, label]) => ({ id, label, selected: id === at })),
    title: () => at === 'map' ? 'Agent flow' : LIST.find(([id]) => id === at)[1],
    open: id => { if (LIST.some(([k]) => k === id) && id !== at) { at = id; show(); } onOpen(); },
  };
}

// ---- Live demo (issue #59): a trading-terminal view that simulates calls with this report's own numbers. Nothing
// streams: each workflow's calls are its counted findings (their calls and saving per call) plus one group for the
// rest of its calls and spend, drawn in proportion to the calls, so the simulated spend mix and saveable share are
// the report's. A seeded generator makes it repeatable. It pauses while its tab or the page is hidden, updates its
// tiles in place so keyboard focus stays, and runs on timers.

const LIVE_VIEW = `
  <p class="lv-note">A demo: it <b>simulates</b> calls with this report’s own numbers. Nothing streams anywhere. A real live view needs a client that sends events as they happen.</p>
  <div class="lv-term" data-r="liveTerm">
    <div class="lv-top">
      <span class="lv-name">Openly<b>7</b> · Agent Spend Exchange</span>
      <span class="lv-live"><i aria-hidden="true"></i>LIVE DEMO</span>
      <span class="lv-dim" data-r="liveClock">09:00:00</span>
      <span class="lv-ctl"><button type="button" data-r="livePlay">❚❚ Pause</button><button type="button" data-r="liveSpeed">Speed 20×</button><button type="button" data-r="liveReset">Restart</button></span>
    </div>
    <div class="lv-kpis">
      <div class="lv-kpi"><div class="lv-krow"><span class="lv-l">Spend rate</span><span class="lv-badge" data-r="liveRateChg">–</span></div>
        <div class="lv-v"><span data-r="liveRate">0.000</span><span class="lv-u"> $/min</span></div>
        <svg class="lv-spark" data-r="liveSparkRate" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true"></svg><div class="lv-c lv-dim">spend per minute, last 30 minutes</div></div>
      <div class="lv-kpi"><div class="lv-krow"><span class="lv-l">Spent</span><span class="lv-badge dim" data-r="liveCalls">0 calls</span></div>
        <div class="lv-v" data-r="liveSpend">$0.00</div>
        <svg class="lv-spark" data-r="liveSparkSpend" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true"></svg><div class="lv-c lv-dim" data-r="liveAvg">$0.0000 per call</div></div>
      <div class="lv-kpi"><div class="lv-krow"><span class="lv-l">Saveable</span><span class="lv-badge save" data-r="liveShare">0% of spend</span></div>
        <div class="lv-v lv-save" data-r="liveSave">$0.00</div>
        <div class="lv-meter" data-r="liveMeter" role="img" aria-label="Saveable share of spend"><span data-r="liveMeterFill"></span><i data-r="liveMeterMark"></i></div>
        <div class="lv-c lv-dim" data-r="liveMeterNote"></div></div>
      <div class="lv-kpi"><div class="lv-krow"><span class="lv-l">Repeats caught</span><span class="lv-badge amber" data-r="liveRepRate">0 / min</span></div>
        <div class="lv-v lv-amber" data-r="liveReps">0</div>
        <svg class="lv-spark amber" data-r="liveSparkReps" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true"></svg><div class="lv-c lv-dim">calls a rule, lookup or cache could take</div></div>
    </div>
    <div class="lv-hhead"><span data-r="liveHint">Workflows · tint = share of spend that’s saveable · ▲▼ = its last call’s cost against the one before</span><span>select a tile to chart it</span></div>
    <div class="lv-heat" data-r="liveHeat"></div>
    <div class="lv-grid">
      <div class="lv-panel"><h3><span data-r="liveChartTitle">All workflows · spend per minute</span><span>1 candle = 1 simulated minute</span></h3>
        <canvas class="lv-canvas" data-r="liveChart" aria-label="Candles of spend per simulated minute, red when a minute cost more than the one before and green when it cost less, with the saveable part of each minute as a blue line"></canvas></div>
      <div class="lv-panel"><h3><span>Call tape</span><span>saveable in blue</span></h3><ul class="lv-tape" data-r="liveTape"></ul></div>
    </div>
    <div class="lv-foot"><span><span class="lv-up">▲ Red candle</span>: this minute cost more than the one before</span><span><span class="lv-down">▼ Green candle</span>: it cost less</span><span><span class="lv-save">■ Blue line</span>: the part of each minute’s spend that could be saved</span></div>
  </div>`;

// a seeded generator (xorshift32), so a run of the demo, and its tests, can be repeated exactly
const seeded = seed => { let x = (seed | 0) || 1; return () => { x ^= x << 13; x ^= x >>> 17; x ^= x << 5; return (x >>> 0) / 4294967296; }; };
// what a counted finding's calls would become, as the savings report names it
const liveTag = f => f.type === 'CONDITIONAL_LLM_BYPASS' || f.type === 'PARTIAL_LLM_BYPASS' ? (/lookup/i.test(f.action || '') ? 'lookup could decide' : 'rule could decide')
  : f.type === 'CACHE_RESULT' ? 'repeat: reuse' : f.type === 'CROSS_AGENT_DUPLICATE' ? 'fetch once' : 'saveable';
// a workflow's ticker: its words' initials, then the rest of its last word (pull-request-review: PRREV)
const tickerOf = (name, used) => {
  const words = plainName(name).replace(/^h:/, '').toUpperCase().split(/[^A-Z0-9]+/).filter(Boolean);
  let t = (words.length > 1 ? words.map(w => w[0]).join('') + words[words.length - 1].slice(1) : words.join('')).slice(0, 5) || 'WF';
  for (let i = 2; used.has(t); i++) t = t.slice(0, 4) + i;
  used.add(t); return t;
};

// each workflow: its spend, its calls, and the groups calls are drawn from
function liveModel(data) {
  const used = new Set(), out = [];
  for (const row of data.overview?.workflows || []) {
    const rep = data.reports?.[row.name]; if (!rep) continue;
    const t = rep.summary?.totals || {}, spend = row.spend || t.cost || 0;
    const calls = (t.llm_calls || 0) + (t.tool_calls || 0) || row.runs || 0;
    if (!spend || !calls) continue;
    const saveable = (rep.summary?.findings || []).filter(f => f.counted && f.saving > 0 && f.observations > 0)
      .map(f => ({ name: f.title, calls: f.observations, cost: f.saving / f.observations, saveable: true, tag: liveTag(f) }));
    const savedCalls = saveable.reduce((s, x) => s + x.calls, 0), saved = saveable.reduce((s, x) => s + x.calls * x.cost, 0);
    const rest = Math.max(1, calls - savedCalls);
    const names = new Set(saveable.map(x => x.name));
    const shown = Object.values(rep.mine?.by_agent || {}).flatMap(b => b.actions || []).filter(a => !names.has(a.node) && a.occurrences > 0);
    out.push({ name: row.name, sym: tickerOf(row.name, used), spend, saved, calls,
               groups: [...saveable, { name: null, calls: rest, cost: Math.max(0, spend - saved) / rest, saveable: false, tag: '' }],
               shown: shown.length ? shown : [{ node: 'call', occurrences: 1 }] });
  }
  return out;
}

// one simulated call: a workflow by its calls, a group by its calls, a cost around the group's average
function liveCall(model, rand) {
  const pick = (items, w) => { let r = rand() * items.reduce((s, x) => s + w(x), 0); for (const x of items) { r -= w(x); if (r <= 0) return x; } return items[items.length - 1]; };
  const wf = pick(model, w => w.calls), g = pick(wf.groups, x => x.calls);
  const step = g.name || pick(wf.shown, a => a.occurrences).node;
  const cost = g.cost * (0.8 + rand() * 0.4);
  return { wf, step, cost, saving: g.saveable ? cost : 0, tag: g.tag };
}

// n calls with a seed: each workflow's spend and saveable spend, for checking the mix against the report
function liveSimulate(data, n, seed = 1) {
  const model = liveModel(data), rand = seeded(seed), by = Object.fromEntries(model.map(w => [w.name, { spend: 0, save: 0, calls: 0 }]));
  const tags = new Set();
  for (let i = 0; i < n; i++) { const c = liveCall(model, rand); by[c.wf.name].spend += c.cost; by[c.wf.name].save += c.saving; by[c.wf.name].calls++; if (c.tag && c.saving) tags.add(`${c.step} · ${c.tag}`); }
  return { workflows: by, tags: [...tags] };
}

const liveSpark = vals => {
  if (vals.length < 2) return '';
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const pts = vals.map((v, i) => [i / (vals.length - 1) * 100, 26 - (v - lo) / span * 22]);
  const line = pts.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join(' ');
  const [ex, ey] = pts[pts.length - 1];
  return `<path class="f" d="${line} L100 28 L0 28 Z"></path><path class="l" d="${line}"></path><circle cx="${ex}" cy="${ey}" r="1.8"></circle>`;
};
const clockOf = s => [s / 3600 % 24, s / 60 % 60, s % 60].map(x => String(Math.floor(x)).padStart(2, '0')).join(':');

function renderLive(q, data, { visible = () => true } = {}) {
  const model = liveModel(data);
  if (!model.length) { q('liveTerm').innerHTML = '<p class="lv-empty">No live demo: this report records no cost or no calls to simulate.</p>'; return null; }
  const target = data.overview?.totals?.spend ? (data.overview.totals.replaceable || 0) / data.overview.totals.spend : 0;
  const scale = Math.max(0.1, Math.ceil(target * 2 * 10) / 10);  // the meter runs 0 to about twice the report's share
  q('liveMeterMark').style.left = `${Math.min(100, target / scale * 100)}%`;
  // with LLM calls that have no cost the report gives no share, so neither does its demo: money only, no meter
  const uncosted = uncostedCalls(Object.values(data.reports || {}));
  q('liveMeter').hidden = q('liveShare').hidden = !!uncosted;
  if (uncosted) q('liveHint').textContent = 'Workflows · ▲▼ = its last call’s cost against the one before';
  q('liveMeterNote').textContent = uncosted ? uncostedText(uncosted) : `Scale 0–${Math.round(scale * 100)}% · mark: the report’s ${share(target, 1) || '0%'}`;
  let s, rand, speed = 20, playing = true, timer = null, focus = 'all';
  const reset = () => {
    rand = seeded(7);
    s = { sim: 9 * 3600, spend: 0, save: 0, calls: 0, reps: 0, candles: { all: [] }, by: {} };
    for (const w of model) { s.by[w.sym] = { spend: 0, save: 0, calls: 0, last: 0, prev: 0, hist: [] }; s.candles[w.sym] = []; }
    q('liveTape').innerHTML = '';
  };
  const candle = (key, minute) => {
    const c = s.candles[key];
    if (!c.length || c[c.length - 1].m !== minute) { const prev = c.length ? c[c.length - 1].close : 0;
      c.push({ m: minute, open: prev, high: prev, low: prev, close: prev, cost: 0, save: 0, reps: 0 }); if (c.length > 36) c.shift(); }
    return c[c.length - 1];
  };
  const tape = [];
  const emit = () => {
    const c = liveCall(model, rand), b = s.by[c.wf.sym];
    b.prev = b.last || c.cost; b.last = c.cost; b.spend += c.cost; b.save += c.saving; b.calls++;
    s.spend += c.cost; s.save += c.saving; s.calls++; if (c.saving) s.reps++;
    for (const key of ['all', c.wf.sym]) {
      const k = candle(key, Math.floor(s.sim / 60));
      k.cost += c.cost; k.save += c.saving; if (c.saving) k.reps++;
      k.close = k.cost; k.high = Math.max(k.high, k.close); k.low = Math.min(k.low || k.close, k.close);
    }
    tape.unshift(`<li class="${c.saving ? 'is-save' : ''}"><span class="lv-dim">${clockOf(s.sim)}</span><span class="lv-sym">${c.wf.sym}</span>` +
      `<span class="lv-st">${stepName(c.step)}${c.saving ? ` <span class="lv-save">· ${c.tag}</span>` : ''}</span><span class="${c.saving ? 'lv-save' : ''}">$${c.cost.toFixed(4)}</span></li>`);
    tape.length = Math.min(tape.length, 40);
  };
  // tiles are made once and updated in place, so keyboard focus on one survives every update
  q('liveHeat').dataset.n = String(Math.min(3, model.length));  // one or two workflows: their tiles fill the row
  q('liveHeat').innerHTML = model.map(w => `<button type="button" class="lv-tile" data-sym="${w.sym}"><span class="lv-tint" aria-hidden="true"></span>` +
    `<span class="lv-th"><span class="lv-sym">${w.sym}</span><span class="lv-chg"></span></span><span class="lv-nm">${stepName(w.name)}</span>` +
    `<span class="lv-big"><span class="lv-pct">0%</span> <span class="lv-dim">saveable</span></span>` +
    `<svg class="lv-spark" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true"></svg><span class="lv-meta"><span class="lv-sp"></span><span class="lv-save lv-sv"></span></span></button>`).join('');
  const tiles = new Map(model.map(w => [w.sym, q('liveHeat').querySelector(`[data-sym="${w.sym}"]`)]));
  const chg = b => b.prev ? (b.last - b.prev) / b.prev * 100 : 0;
  const arrow = v => v > 0 ? `▲${Math.abs(v).toFixed(1)}%` : v < 0 ? `▼${Math.abs(v).toFixed(1)}%` : '·';
  const paint = () => {
    q('liveClock').textContent = clockOf(s.sim);
    const c = s.candles.all, prev = c[c.length - 2], before = c[c.length - 3];
    q('liveRate').textContent = (prev ? prev.cost : 0).toFixed(3);
    if (prev && before?.cost) { const v = (prev.cost - before.cost) / before.cost * 100;
      q('liveRateChg').textContent = (v >= 0 ? '▲ +' : '▼ ') + v.toFixed(1) + '%'; q('liveRateChg').className = 'lv-badge ' + (v >= 0 ? 'up' : 'down'); }
    const done = c.slice(0, -1).slice(-30); let run = 0;
    q('liveSparkRate').innerHTML = liveSpark(done.map(x => x.cost));
    q('liveSparkSpend').innerHTML = liveSpark(done.map(x => (run += x.cost)));
    q('liveSparkReps').innerHTML = liveSpark(done.map(x => x.reps));
    q('liveRepRate').textContent = `${prev ? prev.reps : 0} / min`;
    q('liveSpend').textContent = dollars(s.spend);
    q('liveCalls').textContent = plural(s.calls, 'call');
    q('liveAvg').textContent = '$' + (s.calls ? s.spend / s.calls : 0).toFixed(4) + ' per call';
    const sh = s.spend ? s.save / s.spend : 0;
    q('liveSave').textContent = dollars(s.save);
    q('liveShare').textContent = `${Math.round(sh * 100)}% of spend`;
    q('liveMeterFill').style.width = `${Math.min(100, sh / scale * 100)}%`;
    q('liveMeter').setAttribute('aria-label', `Saveable share of spend: ${Math.round(sh * 100)}%`);
    q('liveReps').textContent = count(s.reps);
    for (const w of model) {
      const b = s.by[w.sym], t = tiles.get(w.sym), p = b.spend ? b.save / b.spend : 0, v = chg(b);
      if (!t) continue;
      t.querySelector('.lv-tint').style.opacity = uncosted ? 0 : Math.min(0.4, 0.05 + p * 0.45).toFixed(3);
      t.classList.toggle('sel', focus === w.sym);
      const canSave = uncosted ? dollars(b.save) : `${Math.round(p * 100)}%`;
      t.setAttribute('aria-label', `${plainName(w.name)}: ${canSave} saveable`);
      const e = t.querySelector('.lv-chg'); e.className = 'lv-chg ' + (v > 0 ? 'lv-up' : v < 0 ? 'lv-down' : 'lv-dim'); e.textContent = arrow(v);
      t.querySelector('.lv-pct').textContent = canSave;
      t.querySelector('svg').innerHTML = liveSpark((s.candles[w.sym] || []).slice(0, -1).slice(-20).map(x => x.cost));
      t.querySelector('.lv-sp').textContent = `${dollars(b.spend)} spent`;
      t.querySelector('.lv-sv').textContent = uncosted ? '' : dollars(b.save);
    }
    q('liveTape').innerHTML = tape.join('');
    drawChart();
  };
  const drawChart = () => {
    const cv = q('liveChart'), ctx = cv.getContext?.('2d'); if (!ctx) return;
    const box = cv.getBoundingClientRect?.(); const w = box?.width || 0, h = 230; if (!w) return;
    const d = globalThis.devicePixelRatio || 1; cv.width = w * d; cv.height = h * d; ctx.setTransform(d, 0, 0, d, 0, 0);
    const css = getComputedStyle(cv), v = n => css.getPropertyValue(n).trim();
    const data = s.candles[focus] || [], padR = 58, top = 12, base = h - 22;
    const max = Math.max(0.001, ...data.map(c => c.high)) * 1.1, y = val => base - (base - top) * val / max;
    ctx.clearRect(0, 0, w, h); ctx.font = '11px ' + (v('--mono') || 'monospace'); ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) { const val = max * i / 4, yy = y(val); ctx.strokeStyle = v('--lv-line'); ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(w - padR, yy); ctx.stroke();
      ctx.fillStyle = v('--lv-dim'); ctx.fillText('$' + val.toFixed(3), w - padR + 6, yy + 4); }
    const slot = (w - padR) / 36, bw = Math.max(3, slot * 0.6);
    data.forEach((c, i) => { const x = i * slot + slot / 2; ctx.strokeStyle = ctx.fillStyle = c.close >= c.open ? v('--lv-up') : v('--lv-down');
      ctx.beginPath(); ctx.moveTo(x, y(c.high)); ctx.lineTo(x, y(c.low)); ctx.stroke();
      const yo = y(c.open), yc = y(c.close); ctx.fillRect(x - bw / 2, Math.min(yo, yc), bw, Math.max(1, Math.abs(yc - yo))); });
    ctx.strokeStyle = v('--lv-save'); ctx.lineWidth = 2; ctx.beginPath();
    data.forEach((c, i) => { const x = i * slot + slot / 2; i ? ctx.lineTo(x, y(c.save)) : ctx.moveTo(x, y(c.save)); }); ctx.stroke();
  };
  // a tick: simulated seconds pass at the chosen speed; nothing runs while the tab or the page is hidden
  let last = Date.now();
  const tick = () => {
    const now = Date.now(), dt = Math.min(0.25, (now - last) / 1000); last = now;
    const hidden = typeof document !== 'undefined' && document.hidden;
    if (playing && visible() && !hidden) {
      const before = s.sim; s.sim += dt * speed;
      const n = Math.floor(s.sim / 1.4) - Math.floor(before / 1.4);
      for (let i = 0; i < n; i++) emit();
      if (n) paint();
    }
    timer = setTimeout(tick, 100);
  };
  const warm = () => { for (let i = 0; i < 900; i++) { s.sim += 1.4; emit(); } paint(); };
  q('livePlay').addEventListener('click', () => { playing = !playing; q('livePlay').textContent = playing ? '❚❚ Pause' : '▶ Play'; });
  q('liveSpeed').addEventListener('click', () => { speed = speed === 20 ? 120 : speed === 120 ? 5 : 20; q('liveSpeed').textContent = `Speed ${speed}×`; });
  q('liveReset').addEventListener('click', () => { reset(); warm(); });
  q('liveHeat').addEventListener('click', e => { const t = e.target.closest('[data-sym]'); if (!t) return;
    focus = focus === t.dataset.sym ? 'all' : t.dataset.sym;
    q('liveChartTitle').textContent = focus === 'all' ? 'All workflows · spend per minute' : `${focus} · spend per minute`; paint(); });
  reset(); warm();
  // the candles are drawn on a canvas in the theme's colours: draw them again when the theme changes
  if (typeof document !== 'undefined' && document.addEventListener) document.addEventListener(THEME_EVENT, drawChart);
  return { start() { clearTimeout(timer); last = Date.now(); tick(); }, stop() { clearTimeout(timer); timer = null; }, state: () => s, model };
}

// The savings overview: what the dataset could save, what to do first, and where. Every figure is a finding the
// server's analysis counts in its headline (each call counted once).
const OVERVIEW = HEAD + FLOW_TABS + `
  <div id="view-savings" role="tabpanel" aria-labelledby="tab-savings" data-r="viewSavings">
  <div class="sv-sum">
    <h3 class="sv-big" data-r="svBig"></h3>
    <p class="sv-lead" data-r="svLead"></p>
    <p class="why sv-wait" data-r="svHeldTop" hidden></p>
    <div class="sv-stack" data-r="svStack" role="img" hidden></div>
    <dl class="sv-facts" data-r="svFacts"></dl>
  </div>
  <section data-r="svActionsSec" hidden>
    <h3>Recommendations</h3>
    <ol class="sv-recs" data-r="svActions"></ol>
  </section>
  <div class="sv-foot">
    <p class="sv-legend" data-r="svLegend" hidden></p>
    <p class="sv-price" data-r="svPrice" hidden></p>
    <button class="link" type="button" data-go="workflows" data-r="svAll">See all findings</button>
    <button class="link" type="button" data-go="heat" data-r="svHeat" hidden>Heat map</button>
    <button class="link" type="button" data-go="calc" data-r="svCalc">Monthly calculator</button>
    <details class="sv-about"><summary>About these numbers</summary>
      <p class="why" data-r="svCounted" hidden></p>
      <p class="why estimated" data-r="svEstimate" hidden></p>
      <p class="why" data-r="svInvestigate" hidden></p>
      <p class="why sv-wait" data-r="svWaiting" hidden></p>
      <p class="why sv-wait" data-r="svHeld" hidden></p>
      <p class="why" data-r="svMissing" hidden></p>
      <div class="why mkey" data-r="moneyKey"></div>
      <div class="why legend" data-r="legend"></div></details>
  </div>
  </div>
  <div id="view-flow" role="tabpanel" aria-labelledby="tab-flow" data-r="viewFlow" hidden>` + FLOW_VIEW + `
  </div>
  <div id="view-live" role="tabpanel" aria-labelledby="tab-live" data-r="viewLive" hidden>` + LIVE_VIEW + `
  </div>
  <div id="view-workflows" role="tabpanel" aria-labelledby="tab-workflows" data-r="viewWorkflows" hidden>
    <p class="wf-pick" data-r="wfPickRow"><label data-r="wfPickWrap" hidden>Workflow <select data-r="wfPick"></select></label><span data-r="wfOne" hidden></span> <span class="wf-note" data-r="wfNote"></span></p>
    <div class="on-paper" data-r="wfHeat"></div>
    <div class="on-paper" data-r="wfBefore"></div>
    <div class="on-paper" data-r="wfName"></div>
    <div class="wf-report" data-r="wfReport"></div>
    <div class="on-paper" data-r="wfAfter"></div>
  </div>
  <div id="view-calc" role="tabpanel" aria-labelledby="tab-calc" data-r="viewCalc" hidden>
    <div class="sv-card sv-proj" data-r="svProj">
      <label for="sv-runs">Your runs per month</label>
      <input id="sv-runs" data-r="svRuns" type="number" min="0" step="1000" inputmode="numeric" placeholder="for example 100000">
      <p class="sv-out" data-r="svOut"></p>
      <p data-r="svOutReady"></p>
      <p class="why" data-r="svNote"></p>
    </div>
  </div>` + FOOT;

// a risk in words, never color alone
const TIER = { low: ['ready', 'Ready · low risk'], medium: ['review', 'Review first'], high: ['invest', 'Investigate'] };
// how to act on each kind of finding
const HOW = {
  CONDITIONAL_LLM_BYPASS: ['Write the rule or lookup the finding shows: which input gives which choice.',
    'Replay it against past calls, and keep the model as a fallback for inputs it hasn’t seen.'],
  PARTIAL_LLM_BYPASS: ['Write the rule for the inputs whose choice never changes.', 'Send every other input to the model, and replay against past calls first.'],
  CACHE_RESULT: ['Reuse the first result for the same input.', 'Check that the step only reads before switching the cache on.'],
  EXTRACT_DETERMINISTIC_SUBSTEP: ['Say which of these steps change something, so the report can tell whether a script is safe.',
    'Script the steps in order and replay it against past runs.'],
  CROSS_AGENT_DUPLICATE: ['Fetch the result once in the run.', 'Pass it to the other agent in the handoff.'],
};
const LLM_AT = /^llm_call ← (.+)$/;
// Why an action is worth doing. One finding gives its own reasons. Several findings make one action with one
// saving, so a reason that quotes a single finding's count would sit beside the money of them all: give the
// calls behind the whole saving instead, then the reasons that quote no figure
const UNIT = { EXTRACT_DETERMINISTIC_SUBSTEP: 'time', CROSS_AGENT_DUPLICATE: 'run' };
function actionWhy(a) {
  const reasons = a.reasons.filter(r => !/not recorded/.test(r)), seen = plural(a.observations, UNIT[a.type] || 'call');
  if (a.counts.length < 2) return reasons.slice(0, 2).join('; ') || `${seen} behind it`;
  const lo = Math.min(...a.counts), hi = Math.max(...a.counts);
  const all = `${a.type === 'CONDITIONAL_LLM_BYPASS' ? 'same choice every time: ' : ''}${seen} in ${a.counts.length} findings, ` +
    `${lo === hi ? count(lo) : `${count(lo)} to ${count(hi)}`} in each`;
  return [all, ...reasons.filter(r => !/\d/.test(r)).slice(0, 1)].join('; ');
}
// how many calls a finding's step has in its workflow, null when the report doesn't list the step
function stepCalls(rep, f) {
  const step = (f.nodes || [])[0] ?? f.title;
  const on = Object.values(rep?.mine?.by_agent || {}).flatMap(a => a.actions || []).filter(x => x.node === step);
  return on.length ? on.reduce((n, x) => n + (x.occurrences || 0), 0) : null;
}
// The rule itself, for a decision the model never needed to make. A finding is about a group of its step's calls, so
// "always" is said only when the findings cover every call of the step in each of the card's workflows (with the
// held-out runs a check matched, where there is one) and give one answer. Else null: the card names the kind of change
const RULE_NAME = /^[\w.-]{1,60}$/;
function ruleOf(a, short) {
  if (a.type !== 'CONDITIONAL_LLM_BYPASS' || !a.title || HAS_HASH.test(a.title) || !RULE_NAME.test(a.title)) return null;
  const answers = [], sizes = [];
  for (const p of a.parts) {
    const seen = p.finds.reduce((n, f) => n + f.calls + (f.check?.matched || 0), 0);
    if (!p.calls || seen < p.calls || p.finds.some(f => f.check?.mismatched || f.check?.result === 'failed')) return null;
    const size = p.finds.length === 1 && /\((\d+) entr(?:y|ies)\)/.exec(p.finds[0].action)?.[1];
    if (size) { sizes.push(+size); continue; }
    const own = new Set(p.finds.map(f => /returns (.+)\/[^/]*$/.exec(f.action)?.[1]));
    const [answer] = own;
    if (own.size !== 1 || !answer || answer.length > 40 || HAS_HASH.test(answer)) return null;
    answers.push(answer);
  }
  if (sizes.length && answers.length) return null;
  const words = a.title.replace(/^(choose|select|decide|pick)_(?=\w)/, '').replace(/[_.-]+/g, ' ').trim(), name = words.charAt(0).toUpperCase() + words.slice(1);
  const v = words.replace(/ /g, '_'), test = HOW.CONDITIONAL_LLM_BYPASS[1];
  if (sizes.length) {
    const lo = Math.min(...sizes), hi = Math.max(...sizes);
    return { title: `${name} follows from its input`, code: `${v} = lookup[input]`,
             how: [`Build the table from your past calls: each input and the answer it always got (${lo === hi ? lo : `${lo} to ${hi}`} ${hi === 1 ? 'entry' : 'entries'}${a.parts.length > 1 ? ' in each workflow' : ''}).`, test] };
  }
  const how = ['Replace the model call with the rule above.', test];
  if (new Set(answers).size === 1) return { title: `${name} is always “${answers[0]}”`, code: `${v} = ${JSON.stringify(answers[0])}`, how };
  return { title: `${name} never changes within a workflow`, code: a.parts.map((p, i) => `${short(p.wf)}: ${JSON.stringify(answers[i])}`).join('\n'), how };
}
// the held-out check of a step in one workflow: passed only when each finding behind it passed
function stepCheck(finds) {
  const all = finds.map(f => ({ ...f.check, result: checkState(f.check?.result) }));
  if (all.length === 1) return checkBadge(all[0]);
  const n = k => all.filter(e => e.result === k).length, sum = k => all.reduce((s, e) => s + (e[k] || 0), 0);
  if (n('passed') === all.length)  // the findings of one workflow share its held-out runs
    return checkBadge({ result: 'passed', matched: sum('matched'), mismatched: sum('mismatched'),
      held_out_runs: Math.max(...all.map(e => e.held_out_runs || 0)) });
  const result = ['failed', 'insufficient_evidence', 'not_checkable'].find(n), why = new Set(all.map(checkLine));
  const line = result === 'failed' ? `${count(n('failed'))} of ${plural(all.length, 'finding')} failed`
    : n('passed') ? `only ${count(n('passed'))} of ${plural(all.length, 'finding')} passed` : why.size === 1 ? [...why][0] : '';
  return `<b class="ck" data-result="${result}">${esc(CHECK_HEAD[result])}</b>${line ? ` <span>${esc(line)}</span>` : ''}`;
}
const VERSION_WHY = 'The workflow version isn’t recorded, so check that this step hasn’t changed.';
const andList = xs => xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`;
const TOP_ACTIONS = 3, ORDER = ['Start here', 'Next', 'After that'];

// The overview's figures from the result: totals and risk tiers from `overview`, actions from each workflow's
// counted findings. One step's LLM calls, split by what came before them (llm_call ← X), are one action, and so is one
// decision (the same step, kind of change and risk) made in several workflows: its `parts` are what each workflow adds.
function savingsModel(data) {
  const o = data.overview || {}, t = o.totals || {}, rt = o.risk_totals;
  const runs = (o.workflows || []).reduce((n, r) => n + (r.runs || 0), 0);
  const groups = new Map(), waiting = new Map();
  for (const [wf, rep] of Object.entries(data.reports || {})) {
    const fs = rep?.summary?.findings || [], checks = checkEntries(rep);
    const countedSteps = new Set(fs.filter(f => f.counted).flatMap(f => f.nodes || []));
    for (const [row, f] of fs.entries()) {
      if (!f.saving) continue;
      // held out only until its step is declared read-only, on steps no counted finding touches: a counted rule
      // on the same step may already save these calls (covered_by misses one that saves less), so only there is
      // the saving what one answer adds. A high-risk one needs its cause found first, so it isn't offered here
      if (!f.counted && f.held_out === 'declaration' && f.covered_by == null && f.risk !== 'high' &&
          !(f.nodes || []).some(n => countedSteps.has(n))) {
        const step = (f.nodes || [])[0] ?? f.title, key = `${wf}\x00${step}`;
        if (!waiting.has(key)) waiting.set(key, { wf, step, saving: 0 });
        waiting.get(key).saving += f.saving;
        continue;
      }
      if (!f.counted) continue;  // other findings already count its calls: each workflow's Costs and findings lists it
      const at = LLM_AT.exec(f.title || '');
      // every agent has an llm_call, so only a step with a name of its own is the same decision in another workflow
      const key = at ? [wf, f.type, f.risk, '@llm'].join('\u0000') : ['', f.type, f.risk, f.title].join('\u0000');
      if (!groups.has(key)) groups.set(key, { wf, type: f.type, risk: f.risk, action: f.action, title: at ? null : f.title,
                                              places: [], saving: 0, observations: 0, counts: [], reasons: [], parts: [], checked: false });
      const g = groups.get(key);
      if (g.parts[g.parts.length - 1]?.wf !== wf) g.parts.push({ wf, saving: 0, calls: stepCalls(rep, f), finds: [] });
      const part = g.parts[g.parts.length - 1];
      part.saving += f.saving;
      part.finds.push({ action: f.action || '', calls: f.observations || 0, check: checks?.find(e => e.row === row) || null });
      if (checks) g.checked = true;
      g.saving += f.saving;
      g.observations += f.observations || 0;
      g.counts.push(f.observations || 0);
      if (at) g.places.push(at[1]);
      for (const r of f.risk_reasons || []) if (!g.reasons.includes(r)) g.reasons.push(r);
    }
  }
  // ready (low risk) first, then review first, each by saving: "do these first" starts with what's safe to do
  const rank = r => ({ low: 0, medium: 1, high: 2 }[r] ?? 1);
  const actions = [...groups.values()].sort((a, b) => rank(a.risk) - rank(b.risk) || b.saving - a.saving || a.wf.localeCompare(b.wf));
  return { spend: t.spend || 0, saved: t.replaceable || 0, runs, workflows: (o.workflows || []).length,
           short: shortNames(Object.keys(data.reports || {})),
           savingRuns: (o.workflows || []).filter(w => w.replaceable > 0).reduce((n, w) => n + (w.runs || 0), 0), actions,
           waiting: [...waiting.values()].sort((a, b) => b.saving - a.saving),
           checked: Object.values(data.reports || {}).some(r => checkEntries(r)),
           tiers: rt ? { ready: rt.low?.saving || 0, review: rt.medium?.saving || 0,
                          readyFindings: rt.low?.counted || 0, reviewFindings: rt.medium?.counted || 0, investigate: rt.high?.count || 0 } : null };
}

// one rounding for every figure: whole dollars once the total reaches $100, else cents; a total shown with its
// parts is the sum of the rounded parts, so the page always adds up
const projector = (total, n) => {
  const whole = total * n >= 100;
  const rnd = v => whole ? Math.round(v) : Math.round(v * 100) / 100;
  return { rnd, usd: v => whole ? '$' + v.toLocaleString('en-US') : dollars(v) };
};
const perRunMoney = v => v >= 0.01 ? money(v) : `$${v.toFixed(4)}`;

// the answer first: one headline, one sentence, the spend as a bar and the figures behind it. What the figures rest
// on (measured or candidate, what was left out) is one fold down, in "About these numbers"
function renderSavingsHead(q, m, spent, recorded, uncosted) {
  const what = 'a rule, a script or a cache could replace';
  q('svStack').hidden = q('svLegend').hidden = !m.spend || !m.saved || !!uncosted;
  const t = m.tiers, was = perRunMoney(m.spend / (m.runs || 1)), then = perRunMoney((m.spend - m.saved) / (m.runs || 1));
  const facts = [];
  if (m.spend && (m.saved || !uncosted)) facts.push(['Could be saved', money(m.saved)]);
  if (m.spend) facts.push([`Total spend${spent === 'measured' ? '' : ` (${spent})`}`, money(m.spend)]);
  if (m.spend && m.runs && !uncosted) facts.push(['Cost per run', m.saved && was !== then ? `${was} → ${then}` : was]);
  if (m.runs) facts.push([m.workflows > 1 ? `Runs in ${count(m.workflows)} workflows` : 'Runs analyzed', count(m.runs)]);
  q('svFacts').hidden = !facts.length;
  q('svFacts').innerHTML = facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('');
  q('svInvestigate').hidden = !t;
  q('svInvestigate').innerHTML = t?.investigate
    ? `<span class="pill invest">Investigate</span> ${plural(t.investigate, 'finding')} to investigate: results that change for the same input. They aren’t priced until the cause is known.`
    : t ? esc(EMPTY_TILE.high(m.runs, recorded)) : '';
  if (!m.spend) {
    q('svBig').textContent = 'No cost is recorded in this dataset';
    q('svLead').textContent = `So the report can’t say how much of it went to calls ${what}. Give token prices to estimate it.`;
    return;
  }
  renderMoneyKey(q, spent, m.checked);
  q('svCounted').hidden = !m.saved;
  q('svCounted').textContent = `Each call is counted once.${m.runs ? ` ${count(m.savingRuns)} of ${plural(m.runs, 'run')} are in a workflow with a saving.` : ''}`;
  if (uncosted) {  // before "Nothing to cut here", which nobody can say without the cost of these calls
    q('svBig').textContent = uncosted.all ? 'The cost of your LLM calls is missing'
      : m.saved ? `You could save ${money(m.saved)}` : 'The cost of some of your LLM calls is missing';
    q('svLead').textContent = uncostedText(uncosted);
    return;
  }
  if (!m.saved) {
    q('svBig').textContent = 'Nothing to cut here';
    q('svLead').textContent = `The report found no calls that ${what}.`;
    return;
  }
  const pct = share(m.saved, m.spend);
  q('svBig').textContent = pct === '<1%' ? `You could save ${money(m.saved)}` : `You could save ${pct} of your agent costs`;
  q('svLead').textContent = `That’s the part of your spend that went to calls ${what}.`;
  // the bar: the whole spend, with what could be saved filled in. Its colours are explained at the foot of the page
  const parts = t ? [['ready', t.ready, 'Ready to start'], ['review', t.review, 'Review first']] : [['saved', m.saved, 'Could be saved']];
  const on = [...parts.filter(([, v]) => v), ['needed', Math.max(0, m.spend - m.saved), 'Needed work']];
  q('svStack').innerHTML = on.map(([cls, v]) => `<i class="${cls}" style="width:${(100 * v / m.spend).toFixed(2)}%"></i>`).join('');
  q('svStack').setAttribute('aria-label', `Spend: ${on.map(([, v, name]) => `${money(v)} ${name.toLowerCase()}`).join(', ')}`);
  q('svLegend').innerHTML = `The bar: ${on.map(([cls, v, name]) => `<span><i class="${cls}"></i>${name} ${money(v)}</span>`).join('')}`;
}

// the top actions as recommendations, in the order to take them, each with its steps folded inside.
// The saving is per dataset or, with a volume, per month; returns the rounded monthly figures
function renderActions(q, m, n) {
  const top = m.actions.slice(0, TOP_ACTIONS);
  const p = projector(m.runs ? m.saved / m.runs : 0, n);
  const monthly = top.map(a => n && m.runs ? p.rnd(a.saving / m.runs * n) : null);
  q('svActionsSec').hidden = !top.length;
  q('svActions').innerHTML = top.map((a, i) => {
    const [cls, word] = TIER[a.risk] || TIER.medium;
    const places = a.places.map(x => x === 'user_prompt' ? 'the prompt' : `<code>${stepName(x)}</code>`);
    const many = a.parts.length > 1, rule = ruleOf(a, m.short), check = a.checked && !many ? stepCheck(a.parts[0].finds) : '';
    const where = places.length ? `the LLM call after ${andList(places)}${places.length > 1 ? ` (${places.length} places)` : ''}`
      : `step <code>${stepName(a.title)}</code>${many ? ` in ${andList(a.parts.map(p => stepName(m.short(p.wf))))}` : ''}`;
    // tells apart two actions of the same kind without listing every step
    const at = places.length > 1 ? `${places.length} places` : places.length ? `after ${places[0]}` : a.title.includes('→') ? '' : stepName(a.title);
    const line = many ? [at, plural(a.parts.length, 'workflow'), plural(a.observations, UNIT[a.type] || 'call')] : [m.workflows > 1 && stepName(a.wf), at];
    // what each workflow adds, with its own held-out check: the card's figure is their sum
    const by = many ? `<ul class="sv-by">${[...a.parts].sort((x, y) => y.saving - x.saving).map(p => {
      const own = a.checked ? stepCheck(p.finds) : '';
      return `<li><span>${stepName(m.short(p.wf))}</span> <b>${money(p.saving)}</b>${own ? `<p class="sv-check">${own}</p>` : ''}</li>`;
    }).join('')}</ul>` : '';
    return `<li class="sv-act"><p class="k">${ORDER[i]}</p><h4>${esc(rule?.title || TITLE[a.type] || plainName(a.action || ''))}</h4>
      <p class="fig">Saves ${money(a.saving)}${monthly[i] != null ? ` <span>about ${p.usd(monthly[i])} a month</span>` : ''}</p>
      <p class="where">${line.filter(Boolean).join(' · ')}</p>${rule ? `
      <pre class="sv-rule">${esc(rule.code)}</pre>` : ''}
      <span class="pill ${cls}">${word}</span>${check ? `
      <p class="sv-check">${check}</p>` : ''}${a.risk === 'medium' && a.reasons.includes('workflow_version not recorded') ? `
      <p class="sv-why">${VERSION_WHY}</p>` : ''}${by}
      <details><summary>Show me how</summary><ol>${(rule?.how || HOW[a.type] || [a.action]).map(s => `<li>${esc(s)}</li>`).join('')}</ol>
        <p class="where">Where: ${where}.</p><p class="where">Why: ${esc(actionWhy(a))}.</p></details></li>`;
  }).join('');
  const sum = top.reduce((s, a) => s + a.saving, 0);
  const allReady = m.tiers && top.length && top.every(a => a.risk === 'low') && Math.abs(sum - m.tiers.ready) < 1e-6;
  return { monthly, allReady };
}

// the projection: the observed saving per run times the reader's volume; nothing is replayed
function renderProjection(q, m, n, uncosted) {
  const shown = renderActions(q, m, n);
  q('svProj').hidden = !m.runs || !m.saved;
  const perRun = m.runs ? m.saved / m.runs : 0;
  q('svNote').textContent = `A projection: the saving observed per run (${perRunMoney(perRun)}) times your volume. Not a forecast${m.checked
    ? '. Nothing has been replayed on your own systems; findings are checked on held-out runs where the badge shows.' : ', and nothing has been replayed yet.'}${uncosted ? ` Partial: ${uncostedText(uncosted)}` : ''}`;
  const partial = uncosted ? ' (partial)' : '';
  if (!n) {
    q('svOut').textContent = `${perRunMoney(perRun)} per run${partial}`;
    q('svOutReady').textContent = 'Type your runs per month to see a monthly figure.';
    return;
  }
  const p = projector(perRun, n);
  const ready = shown.allReady ? shown.monthly.reduce((s, v) => s + v, 0) : p.rnd(m.tiers ? m.tiers.ready / m.runs * n : 0);
  const rest = p.rnd((m.saved - (m.tiers ? m.tiers.ready : 0)) / m.runs * n);
  q('svOut').textContent = `${p.usd(p.rnd(ready + rest))} / month${partial}`;
  q('svOutReady').textContent = m.tiers ? `could be saved · ${p.usd(p.rnd(ready))} of it ready now` : 'could be saved';
}

// what 1M tokens cost across the dataset: its spend over its tokens, input and output together. Left out where some
// calls have tokens but no cost, recorded or priced (too low), or a cost but no token count (too high)
function renderTokenPrice(q, m, reports, uncosted) {
  const used = reports.reduce((n, r) => n + (r.summary?.totals?.tokens || 0), 0);
  const uncounted = reports.some(r => gapsOf(r).some(gap => gap.key === 'tokens'));
  q('svPrice').hidden = !m.spend || !used || !!uncosted || uncounted;
  q('svPrice').textContent = q('svPrice').hidden ? ''
    : `1M tokens cost ${money(m.spend / used * 1e6)} on average here, input and output together (${tokens(used)} tokens in all).`;
}

// savings one answer would add: steps whose repeats count once someone says they only read. "Up to": the
// analysis picks again once they're declared, so it may keep less than the sum
function renderWaiting(q, m) {
  const total = m.waiting.reduce((n, w) => n + w.saving, 0), many = new Set(m.waiting.map(w => w.wf)).size > 1;
  q('svWaiting').hidden = !m.spend || !total;
  if (q('svWaiting').hidden) { q('svWaiting').innerHTML = ''; return; }
  const steps = m.waiting.map(w => `${stepName(w.step)}${many ? ` (${stepName(w.wf)})` : ''}`);
  const one = m.waiting.length === 1;
  q('svWaiting').innerHTML = `<span class="pill review">One answer away</span> <b>Up to ${money(total)}</b>${kind('candidate')} <b>more</b> if ` +
    `${one ? 'this step only reads' : `these ${count(m.waiting.length)} steps only read`}: ${andList(steps)}. ` +
    `${one ? 'It isn’t' : 'They aren’t'} counted above until you declare ${one ? 'it' : 'them'} read-only (Tell us about the agent), then analyze again.`;
}

function renderSavings(q, data) {
  const m = savingsModel(data);
  const reports = Object.values(data.reports || {}), uncosted = uncostedCalls(reports);
  renderSavingsHead(q, m, spendKind(reports), { unrecorded: reports.filter(inputsUnrecorded).length, workflows: reports.length }, uncosted);
  renderTokenPrice(q, m, reports, uncosted);
  renderWaiting(q, m);
  // with no saving, what was held back is the answer, so it stands under the headline; else it's a note
  renderHeld(q(m.saved ? 'svHeld' : 'svHeldTop'), data.overview?.held_unrecorded, uncosted);
  const gaps = new Set(reports.flatMap(r => gapsOf(r).map(g => g.key))).size;
  q('svMissing').hidden = !gaps;
  q('svMissing').textContent = gaps ? `There may be more to find: your data is missing ${plural(gaps, 'kind')} of information (${SEE_GAPS.overview}).` : '';
  q('svCalc').hidden = !m.runs || !m.saved;
  const runs = q('svRuns');
  const update = () => renderProjection(q, m, Math.max(0, +runs.value || 0), uncosted);
  runs.addEventListener('input', update);
  update();
  return m;
}

// the workflows in the order the dataset lists them (most spend a rule could replace first), each with a report
const workflowNames = data => (data.overview?.workflows || []).map(r => r.name).filter(n => data.reports?.[n]);

// The heat map: what each agent spends in each workflow, darker for more, outlined where some of it can be saved. ''
// unless several workflows have agents and a cost to compare; one alone is what Agent flow shows
const HEAT_STEPS = 3;
function heatHtml(data) {
  const names = workflowNames(data);
  const flows = names.filter(wf => data.reports[wf].graph?.agent_graph?.layout).map(wf => [wf, flowModel(data.reports[wf])]).sort((a, b) => b[1].total - a[1].total);
  const agents = new Map(), steps = [];
  for (const [wf, m] of flows) for (const a of m.agents.values()) {
    if (!agents.has(a.id)) agents.set(a.id, { id: a.id, cost: 0, save: 0, by: new Map() });
    const g = agents.get(a.id);
    g.cost += a.cost || 0; g.save += a.save; g.by.set(wf, a);
  }
  const rows = [...agents.values()].sort((a, b) => b.cost - a.cost), total = rows.reduce((n, a) => n + a.cost, 0);
  if (flows.length < 2 || rows.length < 2 || !total) return '';
  const byStep = new Map();
  for (const [wf] of flows) for (const [agent, a] of Object.entries(data.reports[wf].mine?.by_agent || {})) for (const x of a.actions || []) {
    if (!(x.total_cost > 0)) continue;
    const key = `${agent}\u0000${x.node}`;
    if (!byStep.has(key)) { byStep.set(key, { agent, step: x.node, cost: 0 }); steps.push(byStep.get(key)); }
    byStep.get(key).cost += x.total_cost;
  }
  const reports = flows.map(([wf]) => data.reports[wf]), uncosted = uncostedCalls(reports), loose = flows.reduce((n, [, m]) => n + m.unattributed, 0);
  const max = Math.max(...rows.flatMap(a => [...a.by.values()].map(x => x.cost || 0))), short = shortNames(names);
  const usd = v => total < 100 ? money(v) : v > 0 && v < 1 ? '<$1' : `$${Math.round(v).toLocaleString('en-US')}`;
  const saves = v => v > 1e-9;
  // a pseudonym keeps its own short form here: "Agent 3" is a name one workflow's report gives
  const display = DISPLAY;
  DISPLAY = new Map();
  const cell = (a, wf) => {
    const x = a.by.get(wf);
    if (!x) return '<td class="hm-no">not used</td>';
    if (x.cost == null) return '<td class="hm-no">no cost</td>';
    const tip = `${plainName(a.id)} in ${plainName(wf)}: ${money(x.cost)}, ${share(x.cost, total) || '0%'} of all spend. ${saves(x.save) ? `Could save ${money(x.save)}` : 'No saving found'}`;
    return `<td><button type="button" data-heat="${esc(wf)}" class="hm-c${saves(x.save) ? ' has' : ''}" style="--m:${(4 + 50 * x.cost / max).toFixed(1)}%" title="${esc(tip)}" aria-label="${esc(tip)}">` +
      `<b>${esc(usd(x.cost))}</b>${saves(x.save) ? `<span>save ${esc(usd(x.save))}</span>` : ''}</button></td>`;
  };
  // the line above the map: the agent that costs most, and the one with the largest part to save (of those that hold a
  // real part of the savings). Said only when every call has a cost and every saving an agent
  const top = rows[0], saved = rows.reduce((n, a) => n + a.save, 0), sure = !uncosted && !saves(loose);
  const best = rows.filter(a => a.save > saved / 10).sort((a, b) => b.save / b.cost - a.save / a.cost)[0];
  const name = a => `<b>${stepName(a.id)}</b>`, part = a => a.save / a.cost > 0.95 ? 'nearly all of it' : `${share(a.save, a.cost)} of it`;
  const apart = sure && best && !saves(top.save);
  const lead = !sure ? '' : `${name(top)} is ${share(top.cost, total)} of the spend${saves(top.save) ? `, and ${part(top)} can be saved` : saves(saved) ? ', and the report found nothing to save in it' : ''}.` +
    (best && best !== top ? ` ${name(best)} is ${share(best.cost, total)}, and ${part(best)} can be saved.` : '');
  const left = names.length - flows.length, spent = spendKind(reports);
  const notes = [uncosted && uncostedText(uncosted), spent === 'estimated' && 'The spend is estimated from tokens at your prices.',
    saves(loose) && `${money(loose)} more could be saved in steps that several agents share, so it isn’t on the map.`,
    left && `${plural(left, 'workflow')} ${left === 1 ? 'isn’t' : 'aren’t'} on the map: the report has no agents for ${left === 1 ? 'it' : 'them'}.`].filter(Boolean);
  const html = `<h3>${apart ? 'The most expensive agent isn’t where the savings are' : 'Where the money goes, by agent and workflow'}</h3>
    ${lead ? `<p class="hm-lead">${lead}</p>` : ''}
    <div class="hm-box"><table class="hm"><thead><tr><th scope="col"><span class="sr">Agent</span></th>${flows.map(([wf]) => `<th scope="col">${stepName(short(wf))}</th>`).join('')}<th scope="col">All</th></tr></thead>
      <tbody>${rows.map(a => `<tr><th scope="row">${stepName(a.id)}</th>${flows.map(([wf]) => cell(a, wf)).join('')}<td class="hm-all"><b>${esc(usd(a.cost))}</b><span>${share(a.cost, total)}</span></td></tr>`).join('')}</tbody></table></div>
    <p class="hm-key"><span>Low spend <i class="hm-ramp"></i> High</span><span><i class="hm-out"></i> Has savings</span><span class="hm-hint">Pick a cell to see that workflow’s costs and findings.</span></p>
    ${notes.map(n => `<p class="why">${esc(n)}</p>`).join('')}
    ${steps.length ? `<h3 class="hm-h">Most expensive steps</h3>
    <ol class="hm-steps">${steps.sort((a, b) => b.cost - a.cost).slice(0, HEAT_STEPS).map(s => `<li><span class="hm-step"><code>${stepName(s.step)}</code><span>${stepName(s.agent)}</span></span>` +
      `<span class="hm-bar"><i style="width:${(100 * s.cost / total).toFixed(1)}%"></i></span><b>${esc(usd(s.cost))}</b><span class="hm-of">${share(s.cost, total)} of spend</span></li>`).join('')}</ol>` : ''}`;
  DISPLAY = display;
  return html;
}

// run `before` and `after` around a print of the page, until `root` is drawn again: a host draws one report after
// another into the same element, and an earlier report must not print into a later one
const PRINTS = new WeakMap();
function offPrint(root) {
  for (const [type, f] of PRINTS.get(root) || []) window.removeEventListener(type, f);
  PRINTS.delete(root);
}
function onPrint(root, before, after) {
  if (!window.addEventListener) return;
  PRINTS.set(root, [['beforeprint', before], ['afterprint', after]]);
  for (const [type, f] of PRINTS.get(root)) window.addEventListener(type, f);
}

// said where a workflow's report would be when drawing it throws: "Nothing to show here" would read as no findings.
// The error can quote a name, so it is shown to the reader only and nothing asks to send it on
const notDrawn = err => `<div class="not-drawn" role="alert"><p><b>This workflow’s report couldn’t be shown.</b> Something went wrong while drawing it. It doesn’t mean there are no findings. The rest of this report still works.</p>
  <p class="why">${esc(err?.name ? `${err.name}: ${err.message}` : err)}</p></div>`;
function renderOverview(root, data, { name = '', meta = [], showEvent = null, declareReadOnly = null, workflow = null, restored = false, brand = false, onNav = null } = {}) {
  const o = data.overview, names = workflowNames(data), heat = heatHtml(data);
  let q = null, tab = null, current = null;
  // the open view, the open part of the workflow's report and what opens another; told to a host with its own menu
  let view = 'savings', part = null, nest = null, failed = false, screens = null;
  const partsOf = wf => WF_TABS.filter(([id]) => id === 'heat' ? heat : id !== 'capacity' || data.reports[wf]?.profile?.x);
  const tellNav = () => {
    if (!onNav) return;
    q('viewTitle').hidden = false;
    q('viewTitle').textContent = view === 'flow' && screens ? screens.title() : VIEWS.find(([id]) => id === view)[1];
    onNav(VIEWS.map(([id, label]) => ({ id, label, selected: id === view,
      ...id === 'workflows' && names.length && !failed ? { parts: partsOf(current ?? names[0]).map(([k, l]) => ({ id: k, label: l, selected: id === view && k === part })) }
        : id === 'flow' && screens?.parts().length ? { parts: screens.parts().map(p => ({ ...p, selected: id === view && p.selected })) } : {} })));
  };
  // beside the picker: the workflow's runs and, from its agent graph, how many agents it has (as its own report says it)
  const rows = new Map((o.workflows || []).map(r => [r.name, r]));
  const note = wf => {
    const ag = data.reports[wf]?.graph?.agent_graph, mine = Object.keys(data.reports[wf]?.mine?.by_agent || {}).length;
    const agents = ag ? agentCountText(ag) : mine > 1 ? plural(mine, 'agent') : '';
    return [rows.get(wf)?.runs != null ? plural(rows.get(wf).runs, 'run') : '', agents].filter(Boolean).join(' · ');
  };
  // the Workflows tab: one workflow's report in nested tabs, picked from a list when there are several
  const metaOf = () => [plainName(name), ...meta].filter(Boolean);
  // draws one workflow's report into `el`; one that can't be drawn says so there, and the page goes on. Returns
  // what opens its parts, or null
  const drawInto = (el, draw) => {
    try { return draw(el); } catch (err) {
      console.error('A workflow’s report could not be drawn', err);
      DISPLAY = new Map();
      el.innerHTML = notDrawn(err);
      return null;
    }
  };
  const drawWorkflow = wf => {
    current = wf;
    failed = false;
    q('wfPick').value = wf;
    q('wfNote').textContent = note(wf);
    nest = drawInto(q('wfReport'), el => renderReport(el, data.reports[wf], { name: wf, meta: metaOf(), showEvent, declareReadOnly, restored, tabbed: 'wf', heat,
      peers: names.filter(n => n !== wf).map(n => [n, capFigures(data.reports[n])]),
      // the heat map is about every workflow, so the picker steps aside while it is open
      onPart: id => { part = id; q('wfPickRow').hidden = id === 'heat'; tellNav(); } }));
    if (nest) return;
    failed = true;  // no parts to open, and the picker is the way to another workflow
    part = null;
    q('wfPickRow').hidden = false;
    tellNav();
  };
  // on paper there is no picker and no tab to open: every workflow prints, each under its name, in the picker's order.
  // The picked one prints as it is on screen (the first, when none was opened); the others are drawn around it for
  // the print and removed after it
  const paperName = wf => {
    // DISPLAY names one report's agents ("Agent 3"): a workflow that shares an agent's pseudonym keeps its own here
    const display = DISPLAY;
    DISPLAY = new Map();
    const html = `<h2 class="wf-name">Workflow: ${stepName(wf)}</h2><p class="when">${esc(note(wf))}</p>`;
    DISPLAY = display;
    return html;
  };
  let folds = [];
  const clearPaper = () => { folds.forEach(d => { d.open = false; }); folds = []; q('wfHeat').innerHTML = q('wfBefore').innerHTML = q('wfAfter').innerHTML = ''; };
  const drawPaper = () => {
    if (!names.length) return;
    if (current == null) drawWorkflow(names[0]);
    const display = DISPLAY, at = names.indexOf(current);  // each report drawn sets DISPLAY: put the open one's back
    q('wfName').innerHTML = paperName(current);
    clearPaper();
    q('wfHeat').innerHTML = heat;  // once, before the workflows
    folds = [...q('viewSavings').querySelectorAll('details:not([open])')];  // on paper nothing can be opened: print the folded notes open, and fold them again after
    folds.forEach(d => { d.open = true; });
    for (const [slot, list] of [['wfBefore', names.slice(0, at)], ['wfAfter', names.slice(at + 1)]]) {
      const key = wf => `paper-${names.indexOf(wf)}`;
      q(slot).innerHTML = list.map(wf => `${paperName(wf)}<div class="wf-report" data-r="${key(wf)}"></div>`).join('');
      for (const wf of list) drawInto(q(key(wf)), el => renderReport(el, data.reports[wf], { name: wf, meta: metaOf(), showEvent, declareReadOnly, restored, tabbed: key(wf) }));
    }
    DISPLAY = display;
    const how = [...q('viewWorkflows').querySelectorAll('details.cap-how:not([open])')];  // the capacity method too
    how.forEach(d => { d.open = true; });
    folds.push(...how);
    if (names.length < 2) return;
    // a workflow's report runs over several pages: each of its headings says whose it is
    for (const wf of names) q(wf === current ? 'wfReport' : `paper-${names.indexOf(wf)}`).querySelectorAll('.nest h3').forEach(h => { h.dataset.wf = wf.replace(HASH, '$1'); });
  };
  // redraw `root`, keeping what the host added: its buttons in .tools and anything after the sheet
  let own = new Set();
  const redraw = draw => {
    const tools = [...(root.querySelector('.tools')?.childNodes || [])];
    const after = [...root.childNodes].filter(n => n.nodeType === 1 && !own.has(n));
    draw();
    own = new Set(root.childNodes);
    root.querySelector('.tools').append(...tools);
    root.append(...after);
  };
  const overview = () => redraw(() => {
    root.innerHTML = NEW_LOOK ? OVERVIEW.replace('saveable in blue', 'saveable in amber').replace('■ Blue line', '■ Amber line').replace('as a blue line', 'as an amber line') : OVERVIEW;
    q = k => root.querySelector(`[data-r="${k}"]`);
    renderHead(q, data.grade, name, meta, restored);
    showBrand(q, brand);
    renderSavings(q, data);
    q('legend').innerHTML = LEGEND_LIST;
    const reports = Object.values(data.reports || {});
    if (reports.some(costEstimated)) {  // under the savings figure, where it's read
      // the spend leaves out calls with no price for their model; say how many
      const unpriced = uncostedCalls(reports)?.calls;
      q('svEstimate').hidden = false;
      q('svEstimate').textContent = estimatedText('overview') + (unpriced ? ` ${plural(unpriced, 'call')} ${unpriced === 1 ? 'has' : 'have'} no price, so the spend leaves ${unpriced === 1 ? 'it' : 'them'} out.` : '');
    }
    q('wfPick').innerHTML = names.map(n => `<option value="${esc(n)}">${esc(plainName(n))}</option>`).join('');
    q('wfPickWrap').hidden = names.length < 2;
    q('wfOne').hidden = names.length !== 1;
    q('wfOne').innerHTML = names.length === 1 ? `Workflow: <b>${stepName(names[0])}</b>` : '';
    q('wfPick').addEventListener('change', () => drawWorkflow(q('wfPick').value));
    q('wfNote').textContent = names.length ? note(names[0]) : '';
    const flow = renderFlow(q, data);
    screens = NEW_LOOK ? renderScreens(q, data, flow, { tabs: !onNav, onOpen: tellNav }) : null;
    const live = renderLive(q, data, { visible: () => !q('viewLive').hidden });
    current = null;
    // a workflow's report is drawn the first time the Workflows tab opens, not with the page
    tab = wireTabs(q, v => {
      if (v !== 'flow') flow?.stop();
      if (v === 'live') live?.start(); else live?.stop();
      view = v;
      if (v === 'workflows' && current == null && names.length) drawWorkflow(names[0]);
      tellNav();
    });
    q('svAll').hidden = !names.length;
    q('svHeat').hidden = !heat;
    q('viewWorkflows').addEventListener('click', e => {
      const wf = e.target.closest('[data-heat]')?.dataset.heat;
      if (wf == null) return;
      drawWorkflow(wf);
      go('workflows', 'money');
      q('wfPick').focus();  // the cell is gone: go on from the workflow it opened
    });
    q('viewSavings').addEventListener('click', e => {
      const to = e.target.closest('[data-go]')?.dataset.go;
      if (!to) return;
      if (to === 'heat') return go('workflows', 'heat');
      go(to, 'money');
      if (to === 'workflows' && nest) renderSteps(q, data.reports[current], { saves: true });  // "See all findings"
    });
  });
  const show = wf => {
    if (!data.reports[wf]) return;
    if (!q) overview();
    if (current !== wf) drawWorkflow(wf);
    tab('workflows');
    root.querySelector('#tab-workflows')?.focus?.({ preventScroll: true });
    root.scrollIntoView?.({ block: 'start' });
  };
  const go = (id, part) => {
    const to = part === 'all' ? 'money' : part;  // a host's saved place from before the two tables were one
    if (!VIEWS.some(([v]) => v === id)) return;
    tab(id);
    if (id === 'flow') screens?.open(part);
    if (id === 'workflows' && nest && partsOf(current).some(([k]) => k === to)) nest(to);
  };
  overview();
  onPrint(root, drawPaper, clearPaper);
  if (workflow && data.reports[workflow]) show(workflow);
  return { show, overview: () => tab('savings'), go };
}

// A report with your names put back from a name map (`profiler-client names`), in this browser: the same
// swap `profiler-client open` makes on your machine, so a report looks the same on both. Names come only from
// the map's datasets that this report was made from, so another dataset's names never land in it. Nothing is
// sent anywhere: this only reads the map it is given. Returns { data, restored, unmatched, unlisted } or, for a
// map of other datasets or not a name map, { error }.
const NAME_MAP = 'openly7-name-map';
const PSEUDONYM = new RegExp(PSEUDONYM_TEXT, 'g');
function restoreNames(data, map) {
  if (!map || map.format !== NAME_MAP || map.version !== 1 || typeof map.names !== 'object' || !Array.isArray(map.datasets))
    return { error: 'This file isn’t a name map. Make one with: profiler-client names <report.json>' };
  const hashes = Array.isArray(data?.payload_sha256s) && data.payload_sha256s.length ? data.payload_sha256s
    : typeof data?.payload_sha256 === 'string' ? [data.payload_sha256] : [];
  const listed = hashes.filter(h => map.datasets.includes(h));
  if (!listed.length) return { error: 'This name map is for another dataset, so no names were restored.' };
  const names = new Map(Object.entries(map.names).filter(([k, v]) => IS_PSEUDONYM.test(k) && typeof v === 'string'));
  const found = new Set(), missing = new Set();
  const swap = s => s.replace(PSEUDONYM, t => { if (names.has(t)) { found.add(t); return names.get(t); } missing.add(t); return t; });
  const walk = v => typeof v === 'string' ? swap(v)
    : Array.isArray(v) ? v.map(walk)
      : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [swap(k), walk(x)])) : v;
  return { data: walk(data), restored: found.size, unmatched: missing.size, unlisted: hashes.filter(h => !listed.includes(h)) };
}

function render(root, data, opts = {}) {
  const own = !!(opts.onNav && data?.overview && data.reports);  // the host's menu stands in for the tabs
  offPrint(root);
  root.classList.toggle('host-nav', own);
  NEW_LOOK = data?.new_screens === true;
  root.classList.toggle('new-look', NEW_LOOK);
  if (data && data.overview && data.reports) return renderOverview(root, data, opts);
  renderReport(root, data, opts);
  opts.onNav?.([]);
  return { show() {}, overview() {}, go() {} };
}

// the event static/theme.js sends when the theme changes (the live demo redraws its canvas in the new colours)
const THEME_EVENT = 'openly7-theme';

window.ProfilerReport = { render, restoreNames, liveSimulate };
})();
