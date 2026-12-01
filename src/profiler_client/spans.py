"""Shared by the Langfuse and LangSmith readers: their records become
OpenTelemetry spans with GenAI attributes, and ``otel.convert_otel_export``
converts them. Both formats so get the OTel reader's mapping (LLM calls,
tool calls, agents, handoffs, triggers) and its privacy rules unchanged.

Times are read only to order the calls and measure their latency; no time
is written. With ``--llm-fingerprint``, an LLM call's input is one
pseudonym of everything the model read, as for chat trajectories.
"""
from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass, field
from typing import Any

from .claude_code import Conversion, is_llm_node
from .names import Names
from .otel import convert_otel_export

_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9})\d*)?\s*(Z|[+-]\d{2}:?\d{2})?$")
_ERROR = 2  # OTLP STATUS_CODE_ERROR
_NO_INPUT = object()


def nanoseconds(value: Any) -> int:
    """An ISO 8601 time (UTC when it has no offset) or epoch seconds, in ns; 0 when unreadable."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(int(value * 1e9), 0)
    match = _ISO.match(value.strip()) if isinstance(value, str) else None
    if not match:
        return 0
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    try:
        seconds = calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0))
    except (ValueError, OverflowError):
        return 0
    offset = match.group(8)
    if offset and offset != "Z":
        sign = -1 if offset[0] == "-" else 1
        digits = offset[1:].replace(":", "")
        seconds -= sign * (int(digits[:2]) * 3600 + int(digits[2:]) * 60)
    fraction = (match.group(7) or "").ljust(9, "0")
    return max(seconds * 1_000_000_000 + int(fraction), 0)


def number(value: Any) -> float | None:
    """A number, also when written as a string (LangSmith's decimal costs)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _attribute(key: str, value: Any) -> dict:
    if isinstance(value, bool):
        typed = {"boolValue": value}
    elif isinstance(value, int):
        typed = {"intValue": str(value)}
    elif isinstance(value, float):
        typed = {"doubleValue": value}
    elif isinstance(value, str):
        typed = {"stringValue": value}
    else:  # arguments and results: JSON text, which the OTel reader parses back
        typed = {"stringValue": json.dumps(value, sort_keys=True, default=str)}
    return {"key": key, "value": typed}


@dataclass
class Span:
    """One Langfuse observation or LangSmith run, as the OTel reader sees it.
    ``kind``: "llm", "tool", "agent" or None (structure only)."""

    trace_id: str
    span_id: str
    parent_id: str | None
    kind: str | None
    name: str | None
    start: int
    end: int
    where: list  # the record's place in the file, for ``show-event``
    workflow: str | None = None
    conversation: str | None = None
    model: str | None = None
    input_tokens: Any = None
    output_tokens: Any = None
    cost: Any = None
    finish: str | None = None
    arguments: Any = None
    result: Any = None
    error: bool = False
    error_message: Any = None
    llm_input: Any = _NO_INPUT  # what the model read, for --llm-fingerprint
    attributes: dict = field(default_factory=dict)

    def otlp(self, agent_ids: set[str], handed_by: str | None = None) -> dict:
        attrs: dict[str, Any] = {}
        if self.workflow:
            attrs["traceloop.workflow.name"] = self.workflow
        if self.conversation:
            attrs["gen_ai.conversation.id"] = self.conversation
        if self.kind == "llm":
            attrs["gen_ai.operation.name"] = "chat"
            if self.model:
                attrs["gen_ai.request.model"] = self.model
            for key, value in (("gen_ai.usage.input_tokens", self.input_tokens),
                               ("gen_ai.usage.output_tokens", self.output_tokens)):
                tokens = number(value)
                if tokens is not None:
                    attrs[key] = int(tokens)
            cost = number(self.cost)
            if cost is not None:
                attrs["gen_ai.usage.cost"] = cost
            if self.finish:
                attrs["gen_ai.response.finish_reasons"] = self.finish
        elif self.kind == "tool":
            attrs["gen_ai.operation.name"] = "execute_tool"
            attrs["gen_ai.tool.name"] = self.name or "unknown"
            if self.arguments is not None:
                attrs["gen_ai.tool.call.arguments"] = self.arguments
            if self.result is not None:
                attrs["gen_ai.tool.call.result"] = self.result
        elif self.span_id in agent_ids:
            attrs["gen_ai.operation.name"] = "invoke_agent"
            if self.name:
                attrs["gen_ai.agent.name"] = self.name
        span = {
            "traceId": self.trace_id,
            "spanId": self.span_id,
            "name": self.name or "span",
            "startTimeUnixNano": str(self.start),
            "endTimeUnixNano": str(max(self.end, self.start)),
            "attributes": [_attribute(k, v) for k, v in attrs.items()],
        }
        if self.parent_id:
            span["parentSpanId"] = self.parent_id
        if handed_by:
            span["links"] = [{"traceId": self.trace_id, "spanId": handed_by}]
        if self.error:
            span["status"] = {"code": _ERROR, "message": self.error_message}
        return span


def agent_spans(spans: list[Span], graph_node: dict[str, bool], named_agent: dict[str, bool]) -> set[str]:
    """Which structure spans are agents, per trace. A LangGraph node with an
    LLM call beneath it is one, the outermost only: a worker built with a
    prebuilt agent has its own inner ``agent`` node, which would otherwise
    give every worker the same name. A trace with no such node takes the
    spans ``named_agent`` marks (Langfuse's AGENT observations, LangSmith
    chains named like an agent), nested as the OTel reader nests them."""
    by_id = {s.span_id: s for s in spans}

    def ancestors(span: Span):
        seen: set[str] = set()
        parent = span.parent_id
        while parent and parent in by_id and parent not in seen:
            seen.add(parent)
            yield by_id[parent]
            parent = by_id[parent].parent_id

    under_llm = {a.span_id for s in spans if s.kind == "llm" for a in ancestors(s)}
    agents: set[str] = set()
    for trace in {s.trace_id for s in spans}:
        in_trace = [s for s in spans if s.trace_id == trace and s.kind is None]
        nodes = {s.span_id for s in in_trace if graph_node.get(s.span_id) and s.span_id in under_llm}
        if nodes:
            agents |= {n for n in nodes if not any(a.span_id in nodes for a in ancestors(by_id[n]))}
        else:
            agents |= {s.span_id for s in in_trace if named_agent.get(s.span_id)}
    return agents


def _agent_of(span: Span, by_id: dict[str, Span], agent_ids: set[str]) -> str | None:
    """The nearest agent span above ``span`` (not itself)."""
    seen: set[str] = set()
    parent = span.parent_id
    while parent and parent in by_id and parent not in seen:
        if parent in agent_ids:
            return parent
        seen.add(parent)
        parent = by_id[parent].parent_id
    return None


def _handed_by(spans: list[Span], agent_ids: set[str]) -> dict[str, str]:
    """Agents side by side under no other agent (a LangGraph supervisor and
    its workers) record no link between them. Each one's work is taken as
    handed over by the LLM call that ended last before it started, in
    another agent: the call whose output the graph routed on. Taken from the
    order the calls ran in, so its first call is marked ``parent_by="order"``."""
    by_id = {s.span_id: s for s in spans}
    llms = [s for s in spans if s.kind == "llm"]
    handed: dict[str, str] = {}
    for agent in (by_id[a] for a in agent_ids if a in by_id):
        if _agent_of(agent, by_id, agent_ids) is not None:
            continue  # the OTel reader hands over from the enclosing agent
        before = [s for s in llms if s.trace_id == agent.trace_id and s.end <= agent.start
                  and _agent_of(s, by_id, agent_ids) != agent.span_id]
        if before:
            handed[agent.span_id] = max(before, key=lambda s: (s.end, s.start)).span_id
    return handed


def convert_spans(spans: list[Span], names: Names, agent_ids: set[str], workflow: str) -> Conversion:
    """Convert ``spans`` with the OTel reader, one export row per span, then
    point each event back at its own record and add the LLM fingerprints."""
    unique: dict[str, Span] = {}
    for s in spans:  # a run listed flat and inside its parent's child_runs is one run
        if s.trace_id and s.span_id:
            unique.setdefault(s.span_id, s)
    spans = list(unique.values())
    handed = _handed_by(spans, agent_ids)
    rows = [{"resourceSpans": [{"resource": {"attributes": [_attribute("service.name", workflow)]},
                                "scopeSpans": [{"spans": [s.otlp(agent_ids, handed.get(s.span_id))]}]}]}
            for s in spans]
    conversion = convert_otel_export(rows, names)
    # the first call in an agent that ``_handed_by`` linked: its parent is by order, not recorded
    by_id = {s.span_id: s for s in spans}
    firsts = {}
    for s in sorted((s for s in spans if s.kind), key=lambda s: s.start):
        agent = _agent_of(s, by_id, agent_ids)
        if agent in handed:
            firsts.setdefault(agent, (names.token("id", s.span_id), names.token("id", handed[agent])))
    by_order = set(firsts.values())
    for event in conversion.events:
        if (event.get("event_id"), event.get("parent")) in by_order:
            event["parent_by"] = "order"
    fingerprints = {}
    if names.llm_inputs:
        for s in spans:
            if s.kind == "llm" and s.llm_input is not _NO_INPUT:
                read = names.conversation()
                read.add(s.llm_input)
                fingerprints[names.token("id", s.span_id)] = names.llm_input(s.model, read)
    for event in conversion.events:
        llm_input = fingerprints.get(event.get("event_id"))
        if llm_input and event["event_type"] == "decision" and is_llm_node(event["node"]):
            event["input_state"] = {**event["input_state"], **llm_input}
            event["input_complete"] = True
    conversion.sources = [spans[where[0]].where if where else None for where in conversion.sources]
    return conversion
