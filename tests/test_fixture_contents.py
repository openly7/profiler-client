"""The gzipped test fixtures hold only what the web app receives: no internal names in any of them,
and no result (a ``.json.gz``) with a field a report never reads (a trace's own fields are the
trace's). The files are compressed, so a plain text search of the repo can't see inside them; this
test opens each one."""
import gzip
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).parent.parent

# Internal names, built from parts so this file doesn't hold them whole; matched as whole words, any case.
INTERNAL = re.compile(r"\b(?:" + "|".join(["b-?" + "pop", "lean" + "getic", "mi" + "lp", "hi" + "ghs",
                                            "da" + "qp", "gur" + "obi(?:py)?"]) + r")\b", re.IGNORECASE)
# Result fields the report doesn't read and the web app never receives.
NOT_SENT = {"score", "recommend", "capacity_context", "workflow_compile", "repetition", "behavior",
            "optimization_types", "hidden_by_context", "explanation", "tied_regions", "derivation"}


def _gz_fixtures() -> list[str]:
    tracked = subprocess.run(["git", "ls-files", "-z", "tests/data"], cwd=ROOT, capture_output=True,
                             check=True).stdout.decode()
    return [name for name in tracked.split("\0") if name.endswith(".gz")]


def _keys(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield path, k
            yield from _keys(v, f"{path}.{k}")
    elif isinstance(o, list):
        for v in o:
            yield from _keys(v, path)


def _problems(name: str) -> list[str]:
    text = gzip.decompress((ROOT / name).read_bytes()).decode("utf-8")
    found = sorted({m.lower() for m in INTERNAL.findall(text)})
    if name.endswith(".json.gz"):
        found += sorted({f"{path}.{key}" for path, key in _keys(json.loads(text))
                         if key in NOT_SENT and not path.endswith(".grade")})  # a grade's score is the dataset's
    return found


def test_there_are_gzipped_results_and_traces_to_check():
    names = _gz_fixtures()
    assert sum(n.endswith(".json.gz") for n in names) >= 4 and sum(n.endswith(".jsonl.gz") for n in names) >= 3


def test_no_gzipped_fixture_holds_an_internal_name_or_a_field_the_web_app_never_receives():
    hits = {name: problems[:5] for name in _gz_fixtures() if (problems := _problems(name))}
    assert not hits, hits
