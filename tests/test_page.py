"""What the app's page and an opened report share: the Openly7 site's look, the side menu and About."""
import re

import pytest
from test_agent_flow import FLOW, _load

from profiler_client import __version__
from profiler_client.page import STATIC, analyze_page, app_page
from profiler_client.report import render_html


@pytest.fixture(scope="module")
def pages():
    report = _load(FLOW)
    return {"app": app_page(), "in the app": render_html(report, "t", app=True), "saved": render_html(report, "t")}


def _menu(page: str) -> str:
    return page[page.index('<nav class="menu"'):page.index("</nav>")]


def test_about_in_the_menu_says_the_version_on_every_page(pages):
    for page in pages.values():
        about = _menu(page)[_menu(page).index('id="aboutRow"'):]
        assert "<h2>About</h2>" in about and f"profiler-client {__version__}" in about and f"v{__version__}</span>" in about


def test_the_menu_offers_only_what_its_page_can_do(pages):
    app, shown, saved = (_menu(pages[k]) for k in ("app", "in the app", "saved"))
    assert 'id="newReport"' in app and 'id="lastReport"' in app and "Print" not in app
    assert 'href="/"' in shown and 'href="/report.json"' in shown and 'id="parts"' in shown and 'id="print"' in shown
    assert 'href="/analyze">' in app and 'href="/analyze">' in shown
    assert all('href="/analyze#agent">' in menu for menu in (app, shown))  # connecting is a part of Analyze
    assert 'id="agent"' in analyze_page() and 'href="/analyze#agent">' in _menu(analyze_page())
    # a saved copy has no app behind it to make a report or send its JSON
    assert 'id="parts"' in saved and 'id="print"' in saved and 'href="/' not in saved


def test_the_pages_have_the_sites_colours_and_font_and_load_nothing(pages):
    css = (STATIC / "theme.css").read_text(encoding="utf-8")
    for page in pages.values():
        assert css in page and 'font-family: "Schibsted Grotesk"; src: url("data:font/woff2;base64,' in page
        assert page.index("OpenlyTheme.init();") < page.index("<body>")  # themed before anything is drawn
        assert not re.findall(r"""<link|<script[^>]+src=|@import|url\((?!["']?(?:data:|#))""", page)
        assert "<!-- page" not in page and "/* page.js */" not in page


def test_the_menu_keeps_no_name_and_stores_only_that_it_was_closed():
    js = (STATIC / "page.js").read_text(encoding="utf-8")
    assert re.findall(r"localStorage[^;]*", js) == ["localStorage.getItem(MENU_KEY) === 'closed'", "localStorage.setItem(MENU_KEY, 'closed')",
                                                  "localStorage.removeItem(MENU_KEY)"]
    for banned in ("sessionStorage", "document.cookie", "fetch(", "XMLHttpRequest", "sendBeacon"):
        assert banned not in js
    # an entry of the browser's history says where in the report, by position, and leaves the address as it is
    assert "history[how]({ place: now }, '')" in js
