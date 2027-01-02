"""What the client's two pages share, so they look like the Openly7 site's report page: the app's page
(``static/app.html``) and a report with names restored (``report.render_html``).

Everything is written into the page itself, the font too: a saved report works offline, and neither page
asks another host for anything. The theme and the report are the files the site also draws with.
"""
from __future__ import annotations

import base64
from pathlib import Path

from . import __version__

STATIC = Path(__file__).resolve().parent / "static"
REPO = "https://github.com/openly7/profiler-client"


def static(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def head(css: str = "") -> str:
    """The pages' style and theme, for the end of <head>, so a page never flashes the other theme. ``css`` is the page's own."""
    font = base64.b64encode((STATIC / "schibsted-grotesk-latin.woff2").read_bytes()).decode()
    return f"""<style>
@font-face {{ font-family: "Schibsted Grotesk"; src: url("data:font/woff2;base64,{font}") format("woff2"); font-weight: 400 800; }}
{static("theme.css")}{static("page.css")}{css}
</style>
<script>
{static("theme.js")}
OpenlyTheme.init();  // the saved choice, else the system's; print is always light
</script>"""


def _icon(path: str) -> str:
    return ('<svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true"><path d="{path}"/></svg>')


NEW, DOWNLOAD, PRINT, AGENT = (_icon(p) for p in (
    "M9 3v12M3 9h12", "M9 2v9M5 7.5 9 11.5l4-4M3 15.5h12", "M5 6V2h8v4M5 13H2V6h14v7h-3M5 10.5h8V16H5z",
    "M2.5 3h13v9H8l-3.5 3v-3h-2z"))
REPORTS = _icon("M4 2h7l3 3v11H4zM7 8h4M7 11.5h4")
ANALYZE = _icon("M8 13.5a5.5 5.5 0 1 0 0-11 5.5 5.5 0 0 0 0 11M12 12l4 4")

ABOUT = f"""<details id="aboutRow">
      <summary><h2>About</h2><span class="chip">v{__version__}</span></summary>
      <p><b>profiler-client {__version__}</b></p>
      <p>Prepares your agent traces for the Openly7 AI Agent Profiler and shows its reports with your names, on this computer.</p>
      <ul>
        <li><a href="{REPO}/blob/v{__version__}/docs/what-is-sent.md" target="_blank" rel="noopener">What is sent</a></li>
        <li><a href="{REPO}#install" target="_blank" rel="noopener">Install or update</a></li>
        <li><a href="{REPO}/blob/v{__version__}/LICENSE" target="_blank" rel="noopener">License (Apache-2.0)</a></li>
      </ul>
    </details>"""


def top(new: str = "", rows: str = "", foot: str = "") -> str:
    """The menu and the header. ``new`` is the New report control, ``rows`` what the page lists in the menu
    above About, ``foot`` the open report's buttons."""
    return f"""<button id="menuBtn" type="button" aria-expanded="false" aria-controls="menu" aria-label="Open menu"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M4 3v14M10 3v14M16 3v14"/></svg></button>
<div id="menuShade"></div>
<nav class="menu" id="menu" aria-label="Menu">
  <div class="menu-head">Menu</div>
  <div class="menu-scroll">
    {new}
    {rows}
    {ABOUT}
  </div>
  {f'<div class="menu-foot">{foot}</div>' if foot else ''}
  <div id="menuGrip" role="separator" aria-orientation="vertical" aria-label="Menu width" tabindex="0"></div>
</nav>
<header class="wrap bar">
  <span class="mark">AI Agent Profiler <span>on this computer</span></span>
  <span data-o7-theme-toggle></span>
</header>"""


def _filled(name: str, rows: str) -> str:
    """One of the app's own pages, with the shared parts put in place of their markers."""
    page = static(name)
    for marker, part in (("<!-- page head -->", head()), ("<!-- page top -->", rows), ("/* page.js */", static("page.js"))):
        if page.count(marker) != 1:
            raise RuntimeError(f"{name} needs one {marker}")
        page = page.replace(marker, part)
    return page


def app_page() -> str:
    """The app's first page: a new report."""
    new = f'<button class="tool" id="newReport" type="button">{NEW}New report</button>'
    row = ('<a class="tool row" id="lastReport" href="/report" hidden>Open your last report</a>'
           f'<a class="tool row" href="/reports">{REPORTS}My reports</a>'
           f'<a class="tool row" href="/analyze">{ANALYZE}Analyze</a>'
           f'<a class="tool row" href="/analyze#agent">{AGENT}Connect your coding agent</a>')
    return _filled("app.html", top(new, row))


def analyze_page() -> str:
    """The app's Analyze page: the chat with the user's own LLM or Codex, and connecting a coding agent."""
    new = f'<a class="tool" href="/">{NEW}New report</a>'
    row = ('<a class="tool row" id="lastReport" href="/report" hidden>Back to the report</a>'
           f'<a class="tool row" href="/reports">{REPORTS}My reports</a>'
           f'<a class="tool row" href="/analyze" aria-current="page">{ANALYZE}Analyze</a>'
           f'<a class="tool row" href="/analyze#agent">{AGENT}Connect your coding agent</a>')
    return _filled("analyze.html", top(new, row))


def compare_page() -> str:
    """Two kept reports next to each other, before and after a change. My reports links to it when it is turned on."""
    new = f'<a class="tool" href="/">{NEW}New report</a>'
    row = (f'<a class="tool row" href="/reports">{REPORTS}My reports</a>'
           f'<a class="tool row" href="/analyze">{ANALYZE}Analyze</a>'
           f'<a class="tool row" href="/analyze#agent">{AGENT}Connect your coding agent</a>')
    return _filled("compare.html", top(new, row))


def reports_page() -> str:
    """The app's list of the reports kept on this machine."""
    new = f'<a class="tool" href="/">{NEW}New report</a>'
    row = (f'<a class="tool row" href="/reports" aria-current="page">{REPORTS}My reports</a>'
           f'<a class="tool row" href="/analyze">{ANALYZE}Analyze</a>'
           f'<a class="tool row" href="/analyze#agent">{AGENT}Connect your coding agent</a>')
    return _filled("reports.html", top(new, row))
