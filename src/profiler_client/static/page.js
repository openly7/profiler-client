/* The side menu of the client's own pages (the app and an opened report), as on the Openly7 site's report page.
 * OpenlyPage.close() gives the page the whole window back after a choice; OpenlyPage.report(root, data, options) draws
 * the report with its parts listed in the menu, each part an entry in the browser's history. An entry holds the part's
 * id and the workflow's position in the picker, never a name. Nothing is stored and no request is made.
 */
(function () {
'use strict';
const $ = id => document.getElementById(id), html = document.documentElement;
const WIDE = matchMedia('(min-width: 800px)'), MIN = 220, USUAL = 290;
function open(on) {
  html.classList.toggle('menu-open', on);
  $('menuBtn').setAttribute('aria-expanded', String(on));
  $('menuBtn').setAttribute('aria-label', on ? 'Close menu' : 'Open menu');
}
function close() {
  open(false);
  $('menuBtn').focus({ preventScroll: true });
}

let chosen = USUAL;  // the width, for as long as the page is open
function width(px) {
  const max = Math.max(MIN, Math.min(560, innerWidth - 360)), w = Math.round(Math.min(max, Math.max(MIN, px)));
  html.style.setProperty('--menu-w', `${w}px`);
  for (const [k, v] of [['now', w], ['min', MIN], ['max', max]]) $('menuGrip').setAttribute(`aria-value${k}`, v);
  return w;
}
width(chosen);
addEventListener('resize', () => width(chosen));  // a narrower window leaves the page its room
const grip = $('menuGrip');
grip.addEventListener('pointerdown', e => { e.preventDefault(); grip.setPointerCapture(e.pointerId); html.classList.add('menu-drag'); });
grip.addEventListener('pointermove', e => { if (grip.hasPointerCapture(e.pointerId)) chosen = width(e.clientX); });
grip.addEventListener('lostpointercapture', () => html.classList.remove('menu-drag'));
grip.addEventListener('dblclick', () => { chosen = width(USUAL); });
grip.addEventListener('keydown', e => {
  const by = { ArrowRight: 20, ArrowLeft: -20 }[e.key];
  if (by) { e.preventDefault(); chosen = width($('menu').offsetWidth + by); }
});
$('menuBtn').addEventListener('click', () => open(!html.classList.contains('menu-open')));
$('menuShade').addEventListener('click', close);
document.addEventListener('keydown', e => { if (e.key === 'Escape' && html.classList.contains('menu-open')) close(); });
open(WIDE.matches);  // beside the page it starts open, over it (a phone) closed
for (const slot of document.querySelectorAll('[data-o7-theme-toggle]')) slot.append(OpenlyTheme.toggle({ className: 'o7-toggle' }));

function report(root, data, options) {
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  let shown = [], go = null;
  const picker = () => root.querySelector('[data-r="wfPick"]');  // report.js: the workflow on screen
  const place = () => {
    const part = shown.find(p => p.selected), sub = part?.parts?.find(p => p.selected);
    return { part: part?.id, ...(sub ? { sub: sub.id, workflow: picker().selectedIndex } : {}) };
  };
  const same = (a, b) => ['part', 'sub', 'workflow'].every(k => a?.[k] === b?.[k]);
  // one move can tell of several changes (a workflow drawn, then its part opened): note where it ends.
  // `replace`: the page got here by itself or by Back or Forward, so it adds no entry
  let noting = false, replacing = false;
  const note = (replace = false) => {
    replacing ||= replace;
    if (noting) return;
    noting = true;
    queueMicrotask(() => {
      const now = place(), how = replacing ? 'replaceState' : 'pushState';
      noting = replacing = false;
      if (!same(now, history.state?.place)) history[how]({ place: now }, '');
    });
  };
  const goTo = ({ part, sub, workflow }) => {
    const pick = picker();
    if (sub && pick?.options[workflow] && pick.selectedIndex !== workflow) {
      pick.selectedIndex = workflow;
      pick.dispatchEvent(new Event('change'));
    }
    if (part) go(part, sub);
    note(true);
  };
  const row = (p, of) => `<button type="button" data-part="${esc(of ?? p.id)}"${of ? ` data-sub="${esc(p.id)}"` : ''}${p.selected && !p.parts ? ' aria-current="true"' : ''}>${esc(p.label)}</button>`;
  const onNav = parts => {
    shown = parts;
    $('parts').innerHTML = parts.map(p => row(p) + (p.parts ? `<div class="sub" role="group" aria-label="${esc(p.label)}">${p.parts.map(s => row(s, p.id)).join('')}</div>` : '')).join('');
    $('partsWrap').hidden = !parts.length;  // a report of one workflow alone is one page
    note();
  };
  const last = history.state?.place;  // a reload opens what was open
  note(true);
  ({ go } = ProfilerReport.render(root, data, { ...options, onNav }));
  if (last) goTo(last);
  $('parts').addEventListener('click', e => {
    const b = e.target.closest('[data-part]');
    if (!b) return;
    const { part, sub } = b.dataset;
    close();
    go(part, sub);
    scrollTo(0, 0);
  });
  addEventListener('popstate', e => { if (e.state?.place) goTo(e.state.place); });
}

window.OpenlyPage = { close, report };
})();
