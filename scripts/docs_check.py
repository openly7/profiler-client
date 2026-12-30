"""The ``docs-check`` of a pull request: a change users notice also changes ``README.md`` or a guide in
``docs/``, or the description says why it doesn't.

    python scripts/docs_check.py <base commit>        # the description is read from $PR_BODY

It compares the checked-out commit with where it left the base, and only sees which files changed: whether the
docs are right is for the reviewer (AGENTS.md, Code Review Rules)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from fnmatch import fnmatchcase

LINE = "Docs: no update needed, because <reason>"
DOCS = ("README.md", "docs/*.md")
# what users notice, and the docs that describe it
AREAS = (
    ("the app and the report", ("src/profiler_client/static/*.html", "src/profiler_client/static/*.js"), "README.md"),
    ("the command", ("src/profiler_client/cli.py",), "README.md"),
    ("coding agents (MCP)", ("src/profiler_client/mcp_server.py", "src/profiler_client/connect.py"), "docs/mcp.md"),
    ("what is sent", ("src/profiler_client/policy.py", "src/profiler_client/llm.py"), "docs/what-is-sent.md"),
)
_REASON = re.compile(r"^[\s>*_`-]*docs:[\s*_`]*no update needed,?[ \t]*because\b[ \t:]*(.*)$", re.IGNORECASE | re.MULTILINE)


def reason(body: str) -> str | None:
    """The reason the description gives for no docs update; a comment, an empty one or the placeholder is none."""
    for found in _REASON.findall(re.sub(r"<!--.*?(?:-->|\Z)", "", body, flags=re.DOTALL)):
        text = found.strip(" \t\r*_`.")
        if re.search(r"\w{2}", text) and not text.startswith("<"):
            return text
    return None


def noticed(changed: list[str]) -> list[tuple[str, list[str], str]]:
    """What users notice in the change: the area, its changed files and the docs to look at."""
    found = [(name, [f for f in changed if any(fnmatchcase(f, p) for p in files)], look_at) for name, files, look_at in AREAS]
    return [row for row in found if row[1]]


def problem(changed: list[str], body: str) -> str | None:
    """What to tell the author, or None when the check passes."""
    found = noticed(changed)
    if not found or reason(body) or any(fnmatchcase(f, p) for f in changed for p in DOCS):
        return None
    lines = ["This change touches something users notice, and neither README.md nor docs/ changed."]
    lines += [f"  {name}: {', '.join(files)} (look at {look_at})" for name, files, look_at in found]
    return "\n".join([*lines, "Update the docs in this PR, or add this line to the PR description:", f"  {LINE}"])


def main() -> int:
    body = os.environ.get("PR_BODY", "")
    diff = ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", f"{sys.argv[1]}...HEAD"]
    changed = subprocess.run(diff, check=True, capture_output=True, encoding="utf-8").stdout.splitlines()
    message = problem(changed, body)
    if message:
        print(message)
        print("::error::Users notice this change: update the docs, or say in the PR description why not (see the log)")
        return 1
    print(f"docs-check: fine. No update needed: {reason(body)}" if noticed(changed) and reason(body) else "docs-check: fine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
