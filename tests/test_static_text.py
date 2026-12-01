"""The static files are inlined into web pages that pin each inline script by its CSP hash.

The HTML parser rewrites some characters inside a <script> or <style> (a NUL becomes U+FFFD, a CR becomes LF),
so the browser hashes different text from what the server hashed and blocks the whole script. A raw NUL in
report.js did exactly that: every report in the web app opened blank. Write such characters as escapes
(``\\x00`` in JS) instead.
"""
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).parent.parent / "src" / "profiler_client" / "static"
FILES = sorted(p for p in STATIC.iterdir() if p.suffix in {".js", ".css", ".html"})


def test_there_are_static_files():
    assert any(p.name == "report.js" for p in FILES)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_character_the_html_parser_rewrites(path):
    # a Windows checkout (core.autocrlf) turns LF into CRLF: that is the checkout, not the source, and the
    # server reads the files as text, which turns CRLF back into LF. A lone CR or any other control byte is ours.
    data = path.read_bytes().replace(b"\r\n", b"\n")
    bad = sorted({b for b in data if b < 0x20 and b not in (0x09, 0x0A)})
    assert not bad, f"{path.name} holds control bytes {[hex(b) for b in bad]}: write them as escapes"


def test_no_server_method_name_in_static_files():
    # the report says what the user sees, never the name of the server's method
    name = re.compile("b" + "-?" + "pop", re.IGNORECASE)
    hits = [p.name for p in STATIC.rglob("*") if p.is_file() and name.search(p.read_text(encoding="utf-8", errors="ignore"))]
    assert not hits, f"internal method name in {hits}"


def test_no_internal_project_name_in_src_or_tests():
    name = re.compile("lean" + "getic", re.IGNORECASE)
    root = Path(__file__).parent.parent
    hits = []
    for base in (root / "src", root / "tests"):
        for p in base.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            if name.search(p.as_posix()) or name.search(p.read_bytes().decode("utf-8", errors="ignore")):
                hits.append(str(p.relative_to(root)))
    assert not hits, f"internal project name in {hits}"


# Names of the server's method, its solvers and internal projects. Built from parts so this
# file doesn't hold them whole; matched as whole words, any case, in every file git tracks.
_INTERNAL = re.compile(r"\b(?:" + "|".join(["b-?" + "pop", "lean" + "getic", "mi" + "lp", "hi" + "ghs",
                                             "da" + "qp", "gur" + "obi(?:py)?"]) + r")\b", re.IGNORECASE)


def test_no_internal_name_anywhere_in_the_repo():
    import subprocess

    root = Path(__file__).parent.parent
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    hits = []
    for name in filter(None, tracked.decode().split("\0")):
        path = root / name
        text = path.read_bytes().decode("utf-8", errors="ignore") if path.is_file() else ""
        if _INTERNAL.search(name) or _INTERNAL.search(text):
            hits.append(name)
    assert not hits, f"internal method, solver or project name in {hits}"
