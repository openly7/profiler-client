/* The side menu of the client's own pages (the app and an opened report), as on the Openly7 site's report page.
 * Beside the page (a wide window) the menu stays open until the reader closes it. OpenlyPage.close(), called after a
 * choice, closes it only where it covers the page (a phone); OpenlyPage.report(root, data, options) draws
 * the report with its parts listed in the menu, each part an entry in the browser's history. An entry holds the part's
 * id and the workflow's position in the picker, never a name. No request is made, and one thing is stored: whether the
 * reader closed the menu.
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
function shut() {
  open(false);
  $('menuBtn').focus({ preventScroll: true });
}
// what the reader last chose beside the page: "closed", or nothing. Without storage it lasts as long as the page is open
const MENU_KEY = 'openly7-menu';
let closed = false;
try { closed = localStorage.getItem(MENU_KEY) === 'closed'; } catch { /* no storage */ }
function keep(on) {
  if (!WIDE.matches) return;  // over the page it is always closed again, so that says nothing
  closed = !on;
  try { if (closed) localStorage.setItem(MENU_KEY, 'closed'); else localStorage.removeItem(MENU_KEY); } catch { /* no storage */ }
}
function close() { if (!WIDE.matches) shut(); }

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
$('menuBtn').addEventListener('click', () => {
  const on = !html.classList.contains('menu-open');
  open(on);
  keep(on);
});
$('menuShade').addEventListener('click', shut);
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || !html.classList.contains('menu-open')) return;
  shut();
  keep(false);
});
const start = () => open(WIDE.matches && !closed);  // beside the page it is open unless closed before, over it closed
WIDE.addEventListener('change', start);  // a window made narrow or wide
start();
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
    const on = $('parts').contains(document.activeElement) ? document.activeElement.dataset : null;
    $('parts').innerHTML = parts.map(p => row(p) + (p.parts ? `<div class="sub" role="group" aria-label="${esc(p.label)}">${p.parts.map(s => row(s, p.id)).join('')}</div>` : '')).join('');
    // the rows are new: the one the keyboard was on keeps the focus
    if (on) [...$('parts').querySelectorAll('[data-part]')].find(b => b.dataset.part === on.part && b.dataset.sub === on.sub)?.focus({ preventScroll: true });
    $('partsWrap').hidden = !parts.length;  // a report of one workflow alone is one page
    note();
  };
  const last = history.state?.place;  // a reload opens what was open
  note(true);
  try { ({ go } = ProfilerReport.render(root, data, { ...options, onNav })); } catch (err) {
    // the error can quote a name: it stays on this page, and nothing asks to send it on
    console.error('The report could not be drawn', err);
    onNav([]);
    root.innerHTML = `<div class="not-drawn" role="alert"><p><b>This report couldn’t be shown.</b> Something went wrong while drawing it. It doesn’t mean there are no findings. The analysis finished, and the report’s JSON file is not affected.</p>
      <p class="why">${esc(err?.name ? `${err.name}: ${err.message}` : err)}</p></div>`;
    return;
  }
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
