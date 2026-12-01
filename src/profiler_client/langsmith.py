"""Convert LangSmith run exports into contract v2 events.

Read as the SDK writes them (``[run.dict() for run in client.list_runs(...)]``
dumped as JSON, or one run per line), runs nested in ``child_runs`` too, or
inside ``{"runs": [...]}``. A run has ``id``, ``run_type``, ``start_time``...

An ``llm`` run is an LLM call: model (``extra.metadata.ls_model_name`` or
the invocation parameters), tokens (``prompt_tokens``/``completion_tokens``,
else the output's usage), cost (``total_cost``) and finish reason. A
``tool`` or ``retriever`` run is a tool call, with its inputs and outputs as
pseudonyms. ``parent_run_id`` is the parent, ``trace_id`` the run, and the
root run's name the workflow. Agents: LangGraph nodes with an LLM call
beneath them (``extra.metadata.langgraph_node``), else chains named like an
agent (see ``spans.agent_spans``). ``error`` marks a failed call.

Prompts and replies (an LLM run's ``inputs`` and ``outputs``) are never
written; with ``--llm-fingerprint`` an LLM run's inputs are one pseudonym.
"""
from __future__ import annotations

from typing import Any

from .claude_code import Conversion
from .names import Names
from .spans import Span, agent_spans, convert_spans, nanoseconds

RUN_TYPES = frozenset({"tool", "chain", "llm", "retriever", "embedding", "prompt", "parser"})
_KINDS = {"llm": "llm", "tool": "tool", "retriever": "tool"}


def _is_run(record: Any) -> bool:
    return (isinstance(record, dict) and record.get("id") is not None and record.get("run_type") in RUN_TYPES
            and "start_time" in record)


def _records(rows: list) -> list[tuple[list, dict]] | None:
    """Every run with its place, nested runs included, or None when a row
    is not a run (nor ``{"runs": [...]}``)."""
    found: list[tuple[list, dict]] = []

    def read(run: dict, where: list) -> None:
        found.append((where, run))
        for i, child in enumerate(run.get("child_runs") or []):
            if _is_run(child):
                read(child, [*where, "child_runs", i])

    for r, row in enumerate(rows):
        if isinstance(row, dict) and isinstance(row.get("runs"), list) and "run_type" not in row:
            runs = [(i, run) for i, run in enumerate(row["runs"])]
            if not all(_is_run(run) for _, run in runs):
                return None
            for i, run in runs:
                read(run, [r, "runs", i])
        elif _is_run(row):
            read(row, [r])
        else:
            return None
    return found


def is_langsmith_export(rows: list) -> bool:
    return bool(_records(rows))


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _first(record: dict, *keys: str) -> Any:
    return next((record[k] for k in keys if record.get(k) is not None), None)


def _generation(outputs: dict) -> dict:
    generations = outputs.get("generations")
    while isinstance(generations, list) and generations:
        generations = generations[0]
    return _dict(generations)


def _usage(outputs: dict) -> tuple[Any, Any]:
    """Tokens from the output when the run doesn't record them: the LLM
    output's ``token_usage``, else the message's ``usage_metadata``."""
    usage = _dict(_dict(outputs.get("llm_output")).get("token_usage"))
    if usage:
        return usage.get("prompt_tokens"), usage.get("completion_tokens")
    message = _dict(_generation(outputs).get("message"))
    usage = _dict(_dict(message.get("kwargs")).get("usage_metadata") or message.get("usage_metadata"))
    return usage.get("input_tokens"), usage.get("output_tokens")


def _finish(outputs: dict) -> Any:
    generation = _generation(outputs)
    message = _dict(generation.get("message"))
    response = _dict(_dict(message.get("kwargs")).get("response_metadata") or message.get("response_metadata"))
    return (_dict(generation.get("generation_info")).get("finish_reason") or response.get("finish_reason")
            or response.get("stop_reason"))


def convert_langsmith_export(rows: list, names: Names) -> Conversion:
    records = _records(rows) or []
    by_id = {str(run["id"]): run for _, run in records}

    def root(run: dict) -> dict:
        seen: set[str] = set()
        while run.get("parent_run_id") is not None and str(run["parent_run_id"]) in by_id:
            if str(run["id"]) in seen:
                break
            seen.add(str(run["id"]))
            run = by_id[str(run["parent_run_id"])]
        return run

    spans, graph_node, named_agent = [], {}, {}
    for where, run in records:
        kind = _KINDS.get(run["run_type"])
        extra = _dict(run.get("extra"))
        metadata = _dict(extra.get("metadata"))
        params = _dict(extra.get("invocation_params"))
        outputs = _dict(run.get("outputs"))
        top = root(run)
        input_tokens, output_tokens = run.get("prompt_tokens"), run.get("completion_tokens")
        if kind == "llm" and input_tokens is None and output_tokens is None:
            input_tokens, output_tokens = _usage(outputs)
        name = run.get("name")
        span = Span(
            trace_id=str(run.get("trace_id") or top["id"]),
            span_id=str(run["id"]),
            parent_id=str(run["parent_run_id"]) if run.get("parent_run_id") is not None else None,
            kind=kind,
            name=name,
            start=nanoseconds(run.get("start_time")),
            end=nanoseconds(run.get("end_time")),
            where=where,
            workflow=top.get("name"),
            conversation=_first(metadata, "thread_id", "session_id", "conversation_id"),
            model=_first(metadata, "ls_model_name") or _first(params, "model", "model_name", "model_id"),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost=run.get("total_cost"),
            finish=_finish(outputs) if kind == "llm" else None,
            arguments=run.get("inputs") if kind == "tool" else None,
            result=run.get("outputs") if kind == "tool" else None,
            error=bool(run.get("error")) or run.get("status") == "error",
            error_message=run.get("error"),
        )
        if kind == "llm" and "inputs" in run:
            span.llm_input = run["inputs"]
        graph_node[span.span_id] = bool(metadata.get("langgraph_node")) and metadata["langgraph_node"] == name
        named_agent[span.span_id] = run["run_type"] == "chain" and "agent" in str(name or "").lower()
        spans.append(span)
    return convert_spans(spans, names, agent_spans(spans, graph_node, named_agent), "langsmith")
