"""``scripts/docs_check.py``, the docs-check of a pull request."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from docs_check import AREAS, DOCS, LINE, problem, reason

WHY = "Docs: no update needed, because only a colour changed"


@pytest.mark.parametrize("file", [
    "src/profiler_client/static/report.js", "src/profiler_client/static/app.html", "src/profiler_client/cli.py",
    "src/profiler_client/mcp_server.py", "src/profiler_client/policy.py",
])
def test_a_change_users_notice_needs_the_docs_or_a_reason(file):
    said = problem([file, "tests/test_x.py"], "What and why")
    assert file in said and LINE in said and "tests/test_x.py" not in said
    assert problem([file, "README.md"], "") is None
    assert problem([file, "docs/mcp.md"], "") is None
    assert problem([file], f"What and why\r\n{WHY}\r\n") is None


def test_other_changes_need_nothing():
    assert problem(["tests/test_x.py", "src/profiler_client/otel.py", "src/profiler_client/__init__.py", "pyproject.toml"], "") is None


@pytest.mark.parametrize("line", [WHY, f"**{WHY}**", f"- {WHY}.", "docs: No update needed because the text is the same"])
def test_a_reason_counts(line):
    assert reason(f"Text\n{line}\nmore")


@pytest.mark.parametrize("body", [
    "", LINE, f"`{LINE}`", f"{LINE} (fill in)", "Docs: no update needed", "Docs: no update needed, because", "Docs: no update needed, because ...",
    "Docs: no update needed, because\n\nThe next paragraph", f"<!-- {WHY} -->", f"<!--\n{WHY}", "The docs need no update",
])
def test_no_reason_does_not_count(body):
    assert reason(body) is None


def test_every_watched_path_exists():
    for pattern in [*DOCS, *(p for _, files, _ in AREAS for p in files), *(look_at for _, _, look_at in AREAS)]:
        assert list(ROOT.glob(pattern)), pattern


def test_the_command_on_a_branch(tmp_path):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(file):
        path = tmp_path / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "x")

    def run(body=""):
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "docs_check.py"), base], check=False, cwd=tmp_path,
                              capture_output=True, text=True, env={**os.environ, "PR_BODY": body})

    git("init", "-q")
    commit("a.txt")
    base = git("rev-parse", "HEAD")
    commit("src/profiler_client/otel.py")
    assert run().returncode == 0
    commit("src/profiler_client/cli.py")
    failed = run()
    assert failed.returncode == 1 and "src/profiler_client/cli.py" in failed.stdout and "::error::" in failed.stdout
    assert run(WHY).returncode == 0
    commit("README.md")
    assert run().returncode == 0


def test_the_workflow_runs_on_an_edited_description_and_passes_it_as_data():
    text = (ROOT / ".github" / "workflows" / "docs-check.yml").read_text(encoding="utf-8")
    assert re.search(r"types: \[.*\bsynchronize\b.*\bedited\b.*\]", text)
    assert "PR_BODY: ${{ github.event.pull_request.body }}" in text
    assert not re.search(r"run:.*\$\{\{", text)
    assert "docs_check.py HEAD^1\n" in text
    assert "fetch-depth: 2 " in text
