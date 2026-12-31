"""Convert Langfuse exports into contract v2 events.

Read as exported from Langfuse's UI or public API, as JSON or JSON Lines:

* observations, one per record (``GET /api/public/v2/observations``, or the
  observations table's export): ``id``, ``traceId``, ``type``, ``startTime``...
* traces with their observations (``GET /api/public/traces/{id}``)
* either inside an API page, ``{"data": [...], "meta": {...}}``

A ``GENERATION`` is an LLM call: model, tokens (``usageDetails``, whose
separate cached and reasoning counts are added in (``_tokens``), or the
older ``usage`` and ``promptTokens``/``completionTokens``) and cost
(``totalCost``, or the older ``calculatedTotalCost``). A ``TOOL`` or
``RETRIEVER`` is a tool call, with its input and output as pseudonyms.
``parentObservationId`` is the parent, the trace is the run, and the trace's
name is the workflow. Agents: LangGraph nodes with an LLM call beneath them
(``metadata.langgraph_node``), else ``AGENT`` observations (see
``spans.agent_spans``). Level ``ERROR`` marks a failed call.

Prompts and replies (a generation's ``input`` and ``output``) are never
written; with ``--llm-fingerprint`` a generation's input is one pseudonym.
"""
from __future__ import annotations

from typing import Any

from .claude_code import Conversion
from .names import Names
from .spans import Span, agent_spans, convert_spans, nanoseconds, number

TYPES = frozenset({"GENERATION", "SPAN", "EVENT", "AGENT", "TOOL", "CHAIN", "RETRIEVER", "EVALUATOR", "EMBEDDING",
                   "GUARDRAIL"})
_KINDS = {"GENERATION": "llm", "TOOL": "tool", "RETRIEVER": "tool"}


def _is_observation(record: Any) -> bool:
    return (isinstance(record, dict) and isinstance(record.get("id"), str) and isinstance(record.get("traceId"), str)
            and str(record.get("type") or "").upper() in TYPES and "startTime" in record)


def _is_trace(record: Any) -> bool:
    return (isinstance(record, dict) and isinstance(record.get("id"), str)
            and isinstance(record.get("observations"), list) and "timestamp" in record)


def _records(rows: list) -> list[tuple[list, dict, dict | None]] | None:
    """Every observation with its place and its trace (when it came inside
    one), or None when a row is none of the shapes above."""
    found: list[tuple[list, dict, dict | None]] = []

    def read(record: Any, where: list) -> bool:
        if _is_observation(record):
            found.append((where, record, None))
        elif _is_trace(record):
            found.extend(([*where, "observations", i], o, record)
                         for i, o in enumerate(record["observations"]) if _is_observation(o))
        else:
            return False
        return True

    for r, row in enumerate(rows):
        if isinstance(row, dict) and isinstance(row.get("data"), list) and isinstance(row.get("meta"), dict):
            if not all(read(item, [r, "data", i]) for i, item in enumerate(row["data"])):
                return None
        elif not read(row, [r]):
            return None
    return found


def is_langfuse_export(rows: list) -> bool:
    return bool(_records(rows))


def _first(record: dict, *keys: str) -> Any:
    return next((record[k] for k in keys if record.get(k) is not None), None)


def _present(*values: Any) -> Any:
    """The first value that is recorded: a recorded 0 counts, unlike with ``or``."""
    return next((v for v in values if v is not None), None)


def _side(usage: dict, side: str, alias: str) -> tuple[float | None, float | None]:
    """One side's own count, and that count with its separate buckets added."""
    if usage.get(side) is None and usage.get(alias) is not None:  # OpenAI's own key is the whole already
        return number(usage[alias]), number(usage[alias])
    own = number(_first(usage, side, f"{side}_tokens"))
    # the service tier's key repeats the count; its own buckets (input_priority_cache_read) are separate
    skip = (f"{side}_priority", f"{side}_flex")
    parts = [v for k, v in usage.items() if k.startswith(f"{side}_") and not k.startswith(f"{side}_tokens") and k not in skip]
    if side == "input":  # Anthropic's own keys
        parts += [usage.get("cache_read_input_tokens"), usage.get("cache_creation_input_tokens")]
    found = [n for n in (own, *map(number, parts)) if n is not None]
    return own, sum(found) if found else None


def _tokens(usage: dict) -> tuple[float | None, float | None]:
    """Input and output tokens from ``usageDetails``. Its keys are meant to
    be separate buckets: ``input`` leaves out ``input_cached_tokens`` and
    ``output`` leaves out ``output_reasoning_tokens``, so they are added up.
    Some senders leave a bucket inside ``input`` or ``output`` too; the
    recorded ``total`` tells, so nothing is counted twice."""
    (own_in, all_in), (own_out, all_out) = _side(usage, "input", "prompt_tokens"), _side(usage, "output", "completion_tokens")
    total = number(usage.get("total"))
    if not total or all_in is None or all_out is None or all_in + all_out <= total:
        return all_in, all_out
    for given, out in ((own_in, own_out), (all_in, own_out), (own_in, all_out)):
        if given is not None and out is not None and given + out == total:
            return given, out
    return max(total - all_out, own_in or 0), all_out


def convert_langfuse_export(rows: list, names: Names) -> Conversion:
    records = _records(rows) or []
    trace_names = {t["id"]: t.get("name") for _, _, t in records if t}
    trace_sessions = {t["id"]: t.get("sessionId") for _, _, t in records if t}
    spans, graph_node, named_agent = [], {}, {}
    for where, o, _ in records:
        kind = _KINDS.get(str(o["type"]).upper())
        usage = o.get("usageDetails") if isinstance(o.get("usageDetails"), dict) else {}
        given_tokens, out_tokens = _tokens(usage)
        old = o.get("usage") if isinstance(o.get("usage"), dict) else {}
        costs = o.get("costDetails") if isinstance(o.get("costDetails"), dict) else {}
        metadata = o.get("metadata") if isinstance(o.get("metadata"), dict) else {}
        start = nanoseconds(o.get("startTime"))
        end = nanoseconds(o.get("endTime"))
        span = Span(
            trace_id=o["traceId"],
            span_id=o["id"],
            parent_id=o.get("parentObservationId"),
            kind=kind,
            name=o.get("name"),
            start=start,
            end=end,
            where=where,
            workflow=o.get("traceName") or trace_names.get(o["traceId"]),
            conversation=o.get("sessionId") or trace_sessions.get(o["traceId"]),
            model=_first(o, "model", "providedModelName"),
            input_tokens=_present(given_tokens, _first(old, "input"),
                                  o.get("promptTokens")),
            output_tokens=_present(out_tokens,
                                   _first(old, "output"), o.get("completionTokens")),
            cost=_present(_first(o, "totalCost", "calculatedTotalCost"), costs.get("total")),
            arguments=o.get("input") if kind == "tool" else None,
            result=o.get("output") if kind == "tool" else None,
            error=str(o.get("level") or "").upper() == "ERROR",
            error_message=o.get("statusMessage"),
        )
        if kind == "llm" and "input" in o:
            span.llm_input = o["input"]
        graph_node[span.span_id] = bool(metadata.get("langgraph_node")) and metadata["langgraph_node"] == span.name
        named_agent[span.span_id] = str(o["type"]).upper() == "AGENT"
        spans.append(span)
    return convert_spans(spans, names, agent_spans(spans, graph_node, named_agent), "langfuse")
