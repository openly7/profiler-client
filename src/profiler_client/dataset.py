"""Read trace files and write / check an ``analysis-ready`` directory:

* ``events.jsonl`` -- a seal line, then contract v2 events, one per line
* ``manifest.json`` -- versions, counts and the SHA-256 of ``events.jsonl``

The seal (``{"profiler_client_seal": {...}}``) records the client, contract
and policy versions, what ``parent`` means (``parent_relation``), the event count, the kept names, the tools that
change something, by their names or the user's answer (``changing_tools``, see ``declare.py``) and the SHA-256 of
the event lines after it, so ``events.jsonl`` can be checked on its own:
the profiler server reads only that file, refuses it without a seal that
matches, and runs ``read_sealed`` -- this same lint -- on every event. The
seal is a checksum, not a signature: anyone can compute one, which is why
the server re-runs the lint instead of trusting it.

The manifest's ``dataset_id`` is random per ``prepare`` and never reused,
so it can't link datasets. Neither file holds the key, file paths or
anything the lint would reject. ``kept_names`` lists every name written in
clear text because of ``--keep-names``; the lint accepts no others.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from . import __version__, policy
from .chat import convert_chat_trajectories, is_chat_trajectory
from .claude_code import Conversion, Subagents, convert_claude_code_transcript, is_claude_code_transcript
from .codex import convert_codex_session, is_codex_session
from .contract import CONTRACT_VERSION, PARENT_RELATIONS, READABLE_CONTRACTS, TraceEvent
from .events import convert_event_log, convert_event_logs, is_event_log
from .langfuse import _records as langfuse_records
from .langfuse import convert_langfuse_export, is_langfuse_export
from .langsmith import _records as langsmith_records
from .langsmith import convert_langsmith_export, is_langsmith_export
from .lint import check_event, is_tool_list
from .names import KEEPABLE, Names
from .otel import convert_otel_export, is_otel_export
from .pseudonym import TOKEN

KEY_ID = re.compile(r"[0-9a-f]{16}")

MAX_LINE_BYTES = 16 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024 * 1024

EVENTS = "events.jsonl"
MANIFEST = "manifest.json"
SEAL = "profiler_client_seal"


# What ``parent`` means in each format: see ``contract.PARENT_RELATIONS``.
# A tool call's parent is the LLM call that chose it (Claude Code, Codex,
# chat) or its enclosing span (OTel, Langfuse, LangSmith). An event log's is
# whatever its author meant.
PARENT_RELATION = {"claude-code": "invokes", "codex": "invokes", "otel": "invokes", "langfuse": "invokes",
                   "langsmith": "invokes", "openai-chat": "invokes", "events": "unspecified"}

# Checked in order: the generic event log last, since it accepts the most.
FORMATS = (
    ("claude-code", is_claude_code_transcript, convert_claude_code_transcript),
    ("codex", is_codex_session, convert_codex_session),
    ("otel", is_otel_export, convert_otel_export),
    ("langfuse", is_langfuse_export, convert_langfuse_export),
    ("langsmith", is_langsmith_export, convert_langsmith_export),
    ("openai-chat", lambda rows: bool(rows) and all(is_chat_trajectory(r) for r in rows), convert_chat_trajectories),
    ("events", is_event_log, convert_event_log),
)


# room for the seal line, which is under 1 KB, when fitting events to a size
SEAL_ROOM = 2048


class PrepareError(Exception):
    """A stable error code plus a message that never quotes file content."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def read_records(path: Path) -> list:
    """Parse one trace file as JSON Lines, line by line with a per-line cap,
    or else as one JSON document (a list is its records). Symlinks and
    directories are refused: the user names every file that is read."""
    if path.is_symlink():
        raise PrepareError("INPUT_SYMLINK", f"{path} is a symlink; pass the file it points to")
    if not path.is_file():
        raise PrepareError("INPUT_NOT_FILE", f"{path} is not a regular file")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise PrepareError("INPUT_TOO_LARGE", f"{path} is larger than {MAX_FILE_BYTES} bytes")
    rows = []
    with path.open("rb") as f:
        for number, line in enumerate(iter(lambda: f.readline(MAX_LINE_BYTES + 1), b""), start=1):
            if len(line) > MAX_LINE_BYTES:
                return _read_document(path, f"line {number} is longer than {MAX_LINE_BYTES} bytes")
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return _read_document(path, f"line {number} is not JSON")
    if len(rows) == 1 and isinstance(rows[0], list):
        return rows[0]  # one JSON document on one line: a list is its records, as in _read_document
    return rows


def describe(path: Path) -> dict:
    """A trace file's absolute path, size and SHA-256, to tell later whether it changed."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return {"path": str(path.resolve()), "size": path.stat().st_size, "sha256": digest.hexdigest()}


def _read_document(path: Path, jsonl_problem: str) -> list:
    try:
        document = json.loads(path.read_bytes())
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise PrepareError("INPUT_NOT_JSON", f"{path} is neither JSON Lines ({jsonl_problem}) nor one JSON document"
                           ) from None
    return document if isinstance(document, list) else [document]


def _check(events: list, kept: frozenset[str]) -> None:
    for number, event in enumerate(events, start=1):
        if not isinstance(event, dict):
            raise PrepareError("CONTRACT_INVALID", f"event {number} is not a JSON object")
        problems = check_event(event, kept)
        if problems:
            raise PrepareError("PRIVACY_LINT", f"event {number} has fields that may carry clear text: "
                                               + ", ".join(sorted(set(problems))))
        try:
            TraceEvent.model_validate(event)
        except ValidationError as exc:
            fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
            raise PrepareError("CONTRACT_INVALID", f"event {number} breaks the event contract in: "
                                                   f"{', '.join(fields)}") from None


def detect(rows: list) -> str | None:
    return next((name for name, matches, _ in FORMATS if matches(rows)), None)


# Files a dataset can do without: they hold nothing to analyze, or what another one holds.
SPARE = frozenset({"INPUT_EMPTY", "NO_EVENTS", "DUPLICATE_FILE"})
# ``app`` also takes a whole folder, where other files lie beside the traces.
NOT_TRACES = frozenset({"INPUT_NOT_JSON", "FORMAT_UNSUPPORTED"})


@dataclass
class Intake:
    """What became of the files given, for the person who chose them. It
    names files, so it is shown on this machine and never written."""

    left_out: list[tuple[Path, str, str]] = field(default_factory=list)  # path, error code, message
    repeated: int = 0  # events whose id is in more than one file


@dataclass
class Part:
    """The events of one file, or of files read as one."""

    source: str
    conversion: Conversion
    files: list[int]  # each event's file, by its place among the paths


def _trace_keys(source: str, rows: list) -> set:
    """What ties a file's spans to those in another file: its trace ids, and
    for LangSmith the run ids too, since a run may name only its parent."""
    if source == "otel":
        return {span.get("traceId") for row in rows for r in row["resourceSpans"] if isinstance(r, dict)
                for scope in r.get("scopeSpans") or [] for span in (scope or {}).get("spans") or []
                if isinstance(span, dict)} - {None}
    if source == "langfuse":
        return {o["traceId"] for _, o, _ in langfuse_records(rows) or []}
    if source == "langsmith":
        return {str(run[k]) for _, run in langsmith_records(rows) or [] for k in ("trace_id", "parent_run_id", "id")
                if run.get(k) is not None}
    return set()


def _groups(sources: dict[int, str], keys: dict[int, set]) -> list[list[int]]:
    """The files to read as one, in the order given: every event log, and the
    exports that share a trace. Any other file is read on its own."""
    leader = {i: i for i in sources}

    def find(i: int) -> int:
        while leader[i] != i:
            leader[i] = leader[leader[i]]
            i = leader[i]
        return i

    seen: dict[tuple, int] = {}
    for i, source in sources.items():
        for key in {None} if source == "events" else keys[i]:
            first, other = sorted((find(i), find(seen.setdefault((source, key), i))))
            leader[other] = first
    groups: dict[int, list[int]] = {}
    for i in sources:
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _convert(source: str, group: list[int], rows_of: Callable[[int], list], names: Names,
             subagents: Subagents) -> Part:
    if source == "events":
        return Part(source, *convert_event_logs(((i, rows_of(i)) for i in group), names))
    convert = {name: convert for name, _, convert in FORMATS}[source]
    rows, starts = [], []
    for i in group:
        starts.append(len(rows))
        rows.extend(rows_of(i))
    conversion = convert(rows, names, subagents) if source == "claude-code" else convert(rows, names)
    files = []
    for n, where in enumerate(conversion.sources):  # a record's place among all the rows -> its place in its file
        at = bisect_right(starts, where[0]) - 1 if where is not None else 0
        files.append(group[at])
        if where is not None:
            conversion.sources[n] = [where[0] - starts[at], *where[1:]]
    return Part(source, conversion, files)


def convert_files(paths: list[Path], names: Names, skip: frozenset[str] = SPARE,
                  intake: Intake | None = None) -> list[Part]:
    """Read trace files and convert them to contract events, in memory. A
    trace cut across files is read as one, and a Claude Code subagent's file
    takes its type and the tool call that started it from its parent's file.

    A file with a problem listed in ``skip`` is left out and noted in
    ``intake``, unless that leaves none; any other problem is raised."""
    intake = intake if intake is not None else Intake()
    dropped: dict[int, PrepareError] = {}

    def drop(i: int, problem: PrepareError) -> None:
        if problem.code not in skip:
            raise problem
        dropped[i] = problem

    sources: dict[int, str] = {}
    keys: dict[int, set] = {}
    subagents, digests = Subagents(), {}
    only: list = []  # a single file is read once; more are read again, so they aren't all in memory
    for i, path in enumerate(paths):
        try:
            rows = read_records(path)
            if not rows:
                raise PrepareError("INPUT_EMPTY", f"{path} is empty")
            if len(paths) > 1:
                first = digests.setdefault(describe(path)["sha256"], path)
                if first is not path:
                    raise PrepareError("DUPLICATE_FILE", f"{path} is the same as {first}")
            source = detect(rows)
            if source is None:
                raise PrepareError("FORMAT_UNSUPPORTED", f"{path} is not a supported trace format: "
                                                         + ", ".join(name for name, _, _ in FORMATS))
        except PrepareError as problem:
            drop(i, problem)
            continue
        sources[i] = source
        if len(paths) == 1:
            only = rows
            continue
        keys[i] = _trace_keys(source, rows)
        if source == "claude-code":
            subagents.update(Subagents.read([r for r in rows if isinstance(r, dict)]))
    parts = []
    for group in _groups(sources, keys if len(paths) > 1 else {i: set() for i in sources}):
        source = sources[group[0]]
        part = _convert(source, group, lambda i: only if len(paths) == 1 else read_records(paths[i]), names, subagents)
        if part.conversion.events:
            parts.append(part)
            continue
        for i in group:
            drop(i, PrepareError("NO_EVENTS", f"{paths[i]} ({source}) has no LLM or tool calls to prepare"))
    intake.left_out = [(paths[i], dropped[i].code, dropped[i].message) for i in sorted(dropped)]
    if dropped and not parts:
        raise dropped[min(dropped)]
    if len(parts) > 1:  # a choice may name a step that only another file has
        names.show_steps([event for part in parts for event in part.conversion.events])
    where: dict[str, int] = {}
    more: set[str] = set()
    for part in parts:
        for event, i in zip(part.conversion.events, part.files):
            if event.get("event_id") and where.setdefault(event["event_id"], i) != i:
                more.add(event["event_id"])
    intake.repeated = len(more)
    return parts


def event_bytes(event: dict) -> int:
    """What one event adds to ``events.jsonl``."""
    return len(json.dumps(event, ensure_ascii=False, sort_keys=True).encode()) + 1


def trim_runs(events: list[dict], ages: list[tuple], budget: int) -> tuple[list[dict], dict]:
    """Keep the newest whole runs whose events fit ``budget`` bytes.

    A run is a session: the events sharing a workflow and ``trace_id``
    (``run_id`` is one prompt, turn or span in some formats, so it would cut a
    session in half); one is never cut. ``ages[i]`` orders event i (larger =
    newer): a run is as new as its newest event. Workflows take turns, each
    giving its next-newest run, so every workflow keeps its newest runs; a
    workflow stops at the first run that doesn't fit, so what it keeps is
    always its newest, with no gap. Kept events stay in their original order.
    Returns them and the counts."""
    runs: dict[tuple, list[int]] = {}
    for i, e in enumerate(events):
        runs.setdefault((e["workflow"], e["trace_id"]), []).append(i)
    sizes = {k: sum(event_bytes(events[i]) for i in idx) for k, idx in runs.items()}
    queues: dict[str, list[tuple]] = {}
    for k in sorted(runs, key=lambda k: max(ages[i] for i in runs[k]), reverse=True):
        queues.setdefault(k[0], []).append(k)
    chosen: set[tuple] = set()
    used = 0
    while any(queues.values()):
        for workflow in list(queues):
            if not queues[workflow]:
                continue
            k = queues[workflow][0]
            if used + sizes[k] > budget:
                queues[workflow] = []  # this workflow is full: older runs aren't taken past a gap
                continue
            queues[workflow].pop(0)
            chosen.add(k)
            used += sizes[k]
    if not chosen:
        raise PrepareError("OVER_MAX_MB", "not even the newest run fits the size given with --max-mb; raise it")
    kept = [e for i, e in enumerate(events) if (e["workflow"], e["trace_id"]) in chosen]
    workflows = {k[0] for k in runs}
    return kept, {"runs_kept": len(chosen), "runs_total": len(runs), "bytes_kept": used,
                  "bytes_total": sum(sizes.values()),
                  "workflows_dropped": len(workflows - {k[0] for k in chosen})}


def _strings(value) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return set().union(*map(_strings, value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*map(_strings, value)) if value else set()
    return set()


def prepare(paths: list[Path], out_dir: Path, names: Names, refs: dict | None = None,
            max_bytes: int | None = None, skip: frozenset[str] = SPARE, intake: Intake | None = None,
            approve: Callable[[list[dict]], dict[str, str]] | None = None) -> dict:
    """Convert ``paths`` into a sealed dataset in ``out_dir``. With ``refs``,
    also fill it with where each event came from (see ``trace_refs``). With
    ``max_bytes``, keep only the newest whole runs that fit it (``trim_runs``;
    a run's age is its file's modification time, then its place in the file),
    and the manifest says what was kept in ``trimmed``. ``skip`` and
    ``intake``: see ``convert_files``. ``approve`` gets the tools (``declare.tools``)
    and answers what the user said of them, by name: write, read or unknown."""
    if out_dir.exists() and any(out_dir.iterdir()):
        raise PrepareError("OUTPUT_NOT_EMPTY", f"{out_dir} already has files; pick an empty or new directory")
    events: list[dict] = []
    sessions = sessions_without_cost = 0
    formats: set[str] = set()
    ages: list[tuple] = []
    mtimes = [path.stat().st_mtime if path.is_file() else 0.0 for path in paths]
    seen = Counter()  # events read so far, per file
    parts = convert_files(paths, names, skip, intake)  # refuses symlinks and non-files first
    used = sorted({i for part in parts for i in part.files})
    if refs is not None:
        refs["files"] = [describe(paths[i]) for i in used]
    place = {i: n for n, i in enumerate(used)}  # a file's place in ``refs``
    for part in parts:
        conversion = part.conversion
        for event, where, i in zip(conversion.events, conversion.sources, part.files):
            index = seen[i]
            seen[i] += 1
            if not event.get("event_id"):
                # the source had no id for it: one from its place in the input
                event["event_id"] = names.token("id", ["event", i, index])
            if refs is not None and where is not None:
                refs.setdefault("events", {}).setdefault(event["event_id"], [place[i], *where])
            ages.append((mtimes[i], i, index))
        formats.add(part.source)
        events.extend(conversion.events)
        sessions += conversion.sessions
        sessions_without_cost += conversion.sessions_without_cost
    relations = {PARENT_RELATION[f] for f in formats}
    relation = relations.pop() if len(relations) == 1 else "mixed"
    kept = frozenset(names.kept)
    trimmed = None
    answers = _approved(events, names, approve) if approve else {}
    changing = _changing(events, names, answers)
    room = SEAL_ROOM + len(json.dumps(changing))
    if max_bytes is not None and sum(map(event_bytes, events)) + room > max_bytes:
        budget = max_bytes - room
        while True:  # the seal grows with the kept names: shrink the budget until the whole file fits
            kept_events, trimmed = trim_runs(events, ages, budget)
            in_kept = _strings(kept_events)
            kept = frozenset(n for n in names.kept if n in in_kept)  # names of dropped runs are not sent
            changing = _changing(kept_events, names, answers)
            payload = sealed_payload(kept_events, kept, names.ps.key_id(), relation, changing)
            if len(payload) <= max_bytes:
                break
            budget -= len(payload) - max_bytes
        events = kept_events
        trimmed["max_bytes"] = max_bytes
        sessions = len({e["trace_id"] for e in events})
        with_cost = {e["trace_id"] for e in events if (e.get("cost") or 0) > 0}
        sessions_without_cost = sessions - len(with_cost)
    _check(events, kept)

    if trimmed is None:
        payload = sealed_payload(events, kept, names.ps.key_id(), relation, changing)
    manifest = {
        "dataset_id": secrets.token_hex(16),
        "client_version": __version__,
        "contract_version": CONTRACT_VERSION,
        "policy_version": policy.POLICY_VERSION,
        "parent_relation": relation,
        "source_format": "+".join(sorted(formats)),
        "files": len(used),
        "sessions": sessions,
        "sessions_without_cost": sessions_without_cost,
        "events": len(events),
        "kept_names": sorted(kept),
        "changing_tools": changing,
        "llm_inputs": names.llm_inputs,
        "key_id": names.ps.key_id(),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
    }
    if trimmed:
        manifest["trimmed"] = trimmed
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / EVENTS).write_bytes(payload)
    (out_dir / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _approved(events: list[dict], names: Names, approve: Callable[[list[dict]], dict[str, str]]) -> dict[str, str]:
    from . import declare  # it imports this module

    answers = approve(declare.tools(events, names.seen))
    declare.apply(events, names.seen, answers)
    return answers


def _changing(events: list[dict], names: Names, answers: dict[str, str]) -> list[str]:
    from .declare import changing_tools  # declare imports this module

    return changing_tools(events, names.seen, answers)


def sealed_payload(events: list[dict], kept: frozenset[str], key_id: str | None = None,
                   parent_relation: str = "unspecified", changing: list[str] | None = None) -> bytes:
    """``events.jsonl``'s bytes: the seal line, then one event per line.
    ``key_id`` (``Pseudonymizer.key_id``) says which datasets share a key;
    ``changing`` lists the tools that change something, by the names the events carry."""
    body = "".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in events).encode()
    seal = {
        "client_version": __version__,
        "contract_version": CONTRACT_VERSION,
        "policy_version": policy.POLICY_VERSION,
        "parent_relation": parent_relation,
        "events": len(events),
        "kept_names": sorted(kept),
        "payload_sha256": hashlib.sha256(body).hexdigest(),
    }
    if key_id is not None:
        seal["key_id"] = key_id
    if changing is not None:
        seal["changing_tools"] = changing
    return json.dumps({SEAL: seal}, sort_keys=True).encode() + b"\n" + body


def read_sealed(payload: bytes) -> tuple[dict, list[dict]]:
    """Check ``events.jsonl``'s bytes on their own: a seal first, the
    events after it match its hash and count, and every event passes the
    lint (with the seal's kept names) and the contract, and the seal's
    ``changing_tools``, if it has them, are names of the events' tools. Contract v1
    datasets (no ``event_id``, no ``parent_relation``) are still accepted."""
    first, _, body = payload.partition(b"\n")
    try:
        record = json.loads(first)
    except (json.JSONDecodeError, UnicodeDecodeError):
        record = None
    seal = record.get(SEAL) if isinstance(record, dict) and set(record) == {SEAL} else None
    if not isinstance(seal, dict):
        raise PrepareError("SEAL_MISSING", f"{EVENTS} doesn't start with a profiler-client seal; "
                                           "prepare it with profiler-client")
    if seal.get("contract_version") not in READABLE_CONTRACTS:
        raise PrepareError("SEAL_UNSUPPORTED", "the dataset's contract version isn't one this client reads ("
                                               + ", ".join(f"v{v}" for v in sorted(READABLE_CONTRACTS))
                                               + "); prepare it with a matching profiler-client")
    if seal["contract_version"] != "1" and seal.get("parent_relation") not in PARENT_RELATIONS:
        raise PrepareError("SEAL_INVALID", "parent_relation must be one of "
                                           + ", ".join(sorted(PARENT_RELATIONS)))
    if hashlib.sha256(body).hexdigest() != seal.get("payload_sha256"):
        raise PrepareError("PAYLOAD_CHANGED", "the events no longer match the seal; run prepare again")
    try:
        events = [json.loads(line) for line in body.decode().splitlines() if line.strip()]
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise PrepareError("PAYLOAD_CHANGED", "an event line is not JSON") from None
    if len(events) != seal.get("events"):
        raise PrepareError("PAYLOAD_CHANGED", "the event count doesn't match the seal")
    kept = seal.get("kept_names")
    if not isinstance(kept, list) or not all(isinstance(k, str) and KEEPABLE.fullmatch(k) for k in kept):
        raise PrepareError("SEAL_INVALID", "kept_names must be a list of single-word names")
    if "key_id" in seal and not (isinstance(seal["key_id"], str) and KEY_ID.fullmatch(seal["key_id"])):
        raise PrepareError("SEAL_INVALID", "key_id must be 16 lowercase hex characters")
    _check(events, frozenset(kept))
    if "changing_tools" in seal and not is_tool_list(seal["changing_tools"], frozenset(kept)):
        raise PrepareError("SEAL_INVALID", "changing_tools must be a list of tool names as the events hold them")
    return seal, events


def validate(out_dir: Path) -> tuple[dict, list[dict]]:
    """Re-check a prepared directory: the payload still matches the
    manifest's hash, the manifest agrees with the seal, and every event
    passes the lint and the contract."""
    try:
        manifest = json.loads((out_dir / MANIFEST).read_text(encoding="utf-8"))
        payload = (out_dir / EVENTS).read_bytes()
    except (OSError, json.JSONDecodeError) as exc:
        raise PrepareError("DATASET_UNREADABLE", f"{out_dir}: {type(exc).__name__}") from None
    if hashlib.sha256(payload).hexdigest() != manifest.get("payload_sha256"):
        raise PrepareError("PAYLOAD_CHANGED", f"{EVENTS} no longer matches the manifest; run prepare again")
    seal, events = read_sealed(payload)
    if manifest.get("events") != seal["events"] or manifest.get("kept_names") != seal["kept_names"]:
        raise PrepareError("MANIFEST_INVALID", "the manifest's events or kept_names don't match the seal")
    return manifest, events


def summary(events: list[dict]) -> dict:
    return {
        "event_types": dict(Counter(e["event_type"] for e in events)),
        "top_nodes": Counter(e["node"] for e in events).most_common(15),
        "cost": round(sum(e.get("cost", 0.0) for e in events), 6),
    }


def what_is_sent(payload: bytes) -> dict:
    """The send screen's tiles, counted from ``events.jsonl``'s bytes as they
    will be sent: fields the lint finds that may carry text (prompts, replies,
    code), the names in clear text (the seal's list), the distinct pseudonyms,
    the events, and the LLM calls that carry a fingerprint."""
    seal, events = read_sealed(payload)
    kept = frozenset(seal["kept_names"])
    pseudonyms: set[str] = set()

    def collect(value) -> None:
        if isinstance(value, str):
            pseudonyms.update(TOKEN.findall(value))
        elif isinstance(value, dict):
            for k, v in value.items():
                collect(k)
                collect(v)
        elif isinstance(value, list):
            for v in value:
                collect(v)

    for event in events:
        collect(event)
    return {
        "text_fields": sum(len(check_event(e, kept)) for e in events),
        "clear_names": seal["kept_names"],
        "pseudonyms": len(pseudonyms),
        "events": seal["events"],
        "fingerprints": sum(1 for e in events if e["event_type"] == "decision"
                            and isinstance(e.get("input_state"), dict) and "input" in e["input_state"]),
    }
