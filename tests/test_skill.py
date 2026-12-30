"""The skill for the user's coding agent (``skills/openly7-report``) names what ``profiler-client mcp`` really has.

It is text that a user saves on their own computer, so nothing else fails when a tool, a field or a finding's title changes."""
import re
from pathlib import Path

from profiler_client import mcp_server
from profiler_client.mcp_server import KINDS, Tools

ROOT = Path(__file__).parent.parent
SKILL = ROOT / "skills" / "openly7-report" / "SKILL.md"
GUIDE = ROOT / "docs" / "mcp.md"
EXAMPLES = {"some_step", "get_claim"}  # step names made up for the text


def test_the_head_is_what_the_agents_read():
    head, body = re.fullmatch(r"---\n(.*?)\n---\n(.*)", SKILL.read_text(encoding="utf-8"), re.DOTALL).groups()
    fields = dict(line.split(": ", 1) for line in head.splitlines())
    assert set(fields) == {"name", "description"} and fields["name"] == SKILL.parent.name
    assert ": " not in fields["description"] and len(fields["description"]) <= 1024
    assert body.strip()


def test_it_names_every_tool_and_no_other():
    text = SKILL.read_text(encoding="utf-8")
    listed = re.search(r"You need the `openly7` tools: (.*?)\.\n", text, re.DOTALL).group(1)
    assert set(re.findall(r"`(\w+)`", listed)) == set(Tools.ORDER)


def test_every_field_it_names_is_in_the_server():
    source = Path(mcp_server.__file__).read_text(encoding="utf-8")
    names = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", SKILL.read_text(encoding="utf-8"))) - EXAMPLES
    assert len(names) > 10
    assert not [n for n in names if not re.search(rf"\b{n}\b", source)]


def test_it_explains_every_kind_of_finding_by_its_title():
    table = SKILL.read_text(encoding="utf-8").split("## Read a finding")[1].split("\n- ")[0]
    rows = {line.split("|")[1].strip() for line in table.splitlines() if line.startswith("| ")}
    assert rows - {"`what_to_do`", "---"} == {title for title, _, _ in KINDS.values()}


def test_the_guide_saves_it_in_the_folder_it_is_named_after():
    guide = GUIDE.read_text(encoding="utf-8")
    path = SKILL.relative_to(ROOT).as_posix()
    assert f"(../{path})" in guide
    assert guide.count(f"https://raw.githubusercontent.com/openly7/profiler-client/main/{path}") == 2
    for folder in ("~/.claude/skills/", "~/.agents/skills/"):
        assert f"`{folder}{SKILL.parent.name}/`" in guide
