"""Convert OpenTelemetry OTLP JSON trace exports (``{"resourceSpans": ...}``,
one document or one export request per line, as the collector's file
exporter writes) into contract v2 events.

Spans are read with the OpenTelemetry GenAI conventions (``gen_ai.*``)
and OpenInference's (``openinference.span.kind``, ``llm.*``, ``tool.*``),
which LangChain, LlamaIndex, OpenLLMetry, Langfuse, Phoenix and most agent
frameworks emit:

* **LLM call** -- ``gen_ai.operation.name`` ``chat``/``text_completion``/
  ``generate_content``, or span kind ``LLM``: model, tokens, finish reason.
* **Tool call** -- ``execute_tool`` or span kind ``TOOL``: the tool name,
  its arguments and result when the span records them.

* **Named decision** -- an LLM call that records ``traceloop.entity.name``
  (a hand-instrumented step such as a handoff) is its own node, with its
  input (``traceloop.entity.input``, one pseudonym per field) and its
  choice (``traceloop.entity.output``), like a decision in an event log.

Other spans (agents, chains, HTTP) only give structure and are skipped.
Within an agent -- the spans under one agent span (``invoke_agent``, or
span kind ``AGENT``), or the whole trace when there is none -- an LLM
call's trigger is the tools that ran since the agent's previous LLM call,
and its selection the tools that run until the next. Agents running side
by side so don't mix their calls. A tool span's ``parent`` is its own
parent span when that is an LLM or tool call; when it is a skipped span
(an agent or chain), the parent is the LLM call whose output asks for the
tool's call id (``gen_ai.tool.call.id`` on the tool span), a recorded link;
without a matching id it is the LLM call that ran before the tool, marked
``parent_by="order"``: the map draws it as "ran next", not as a choice.
The call ids themselves are never written.

An MCP tool call can be recorded up to three times: the agent's tool step,
the MCP client's ``tools/call`` span under it and the MCP server's span under
that. They are one call: an MCP call under a tool span of the same name is
merged into it (``_merge_mcp_calls``), and gives it the arguments and the
result when only the inner span records them.

Handoffs between agents: the first call in an agent span gets as parent
the call that handed over to it -- the span the agent span links to
(OTLP ``links``), else the enclosing agent's latest LLM call -- and an
agent's first LLM call is triggered by it. A call that names no agent takes
its agent span's ``gen_ai.agent.name``. When agents return, the next
LLM call of the agent they returned to is also triggered by each one's
last tool (not by an agent that handed over to another).

Service, workflow, agent and tool names are pseudonyms unless
``--keep-names``; ids, arguments, results and error messages always are.
A tool span that doesn't record its arguments is ``input_complete=False``,
so the profiler won't treat its calls as repeats of one input.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from . import policy
from .claude_code import Conversion, Namer, is_llm_node, llm_node
from .names import Names

_LLM_OPERATIONS = ("chat", "text_completion", "generate_content")
_ERROR = 2  # OTLP STATUS_CODE_ERROR
_TOOL_NAME = ("gen_ai.tool.name", "tool.name")
_ARGUMENTS = ("gen_ai.tool.call.arguments", "input.value", "traceloop.entity.input")
_RESULT = ("gen_ai.tool.call.result", "output.value", "traceloop.entity.output")
# an LLM span's output tool call ids, flattened (OpenLLMetry, OpenInference)
_CALL_ID_KEY = re.compile(r"(gen_ai\.completion|llm\.output_messages)\.\d+\.(message\.)?tool_calls\.\d+\.(tool_call\.)?id")


def is_otel_export(rows: list) -> bool:
    return bool(rows) and all(isinstance(r, dict) and isinstance(r.get("resourceSpans"), list) for r in rows)


def _value(value: dict) -> Any:
    if "arrayValue" in value:
        return [_value(v) for v in (value["arrayValue"] or {}).get("values") or []]
    for key in ("stringValue", "boolValue", "doubleValue"):
        if key in value:
            return value[key]
    if "intValue" in value:
        try:
            return int(value["intValue"])  # a string in OTLP JSON
        except (TypeError, ValueError):
            return None
    return None


def _attributes(attributes: Any) -> dict:
    return {
        a["key"]: _value(a.get("value") or {})
        for a in attributes or [] if isinstance(a, dict) and isinstance(a.get("key"), str)
    }


def _first(attrs: dict, *keys: str) -> Any:
    return next((attrs[k] for k in keys if attrs.get(k) is not None), None)


def _int(value: Any) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def _parsed(value: Any) -> Any:
    """Arguments and results are often JSON text: parse them so equal
    values compare equal whatever their key order."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _spans(rows: list[dict]) -> list[tuple[dict, dict, dict, list]]:
    """Each span with its resource and attributes, and where it is."""
    spans = []
    for record, row in enumerate(rows):
        for r, resource_span in enumerate(row["resourceSpans"]):
            if not isinstance(resource_span, dict):
                continue
            resource = _attributes((resource_span.get("resource") or {}).get("attributes"))
            for s, scope in enumerate(resource_span.get("scopeSpans") or []):
                for n, span in enumerate((scope or {}).get("spans") or []):
                    if isinstance(span, dict) and span.get("traceId"):
                        where = [record, "resourceSpans", r, "scopeSpans", s, "spans", n]
                        spans.append((resource, _attributes(span.get("attributes")), span, where))
    return spans


def _kind(attrs: dict) -> str | None:
    operation = attrs.get("gen_ai.operation.name")
    span_kind = str(attrs.get("openinference.span.kind") or attrs.get("traceloop.span.kind") or "").upper()
    if operation == "execute_tool" or span_kind == "TOOL":
        return "tool"
    if operation in _LLM_OPERATIONS or span_kind == "LLM":
        return "llm"
    return None


def _name_decision(llm: dict, names: Names, step: str, given: Any, chose: Any) -> None:
    """An LLM call the code named: the node, input and choice it recorded,
    in place of the tools around it."""
    node = names.step(step)
    llm["node"] = node
    if isinstance(given, dict):
        llm["input_state"] = names.input_fields(given)
    elif given is not None:
        llm["input_state"] = {"input": names.token("input", given)}
    llm["input_complete"] = given is not None
    if chose is not None:
        selected = names.choice(chose, "+") if isinstance(chose, str) else names.token("output", chose)
        llm["decision"] = {"type": node, "selected": selected}
        llm["result"] = f"success:{names.token('output', chose)}"


def _chosen_call_ids(attrs: dict) -> set[str]:
    """The tool call ids an LLM span's output asks for: ``gen_ai.output.messages``
    (parts of type ``tool_call``, or OpenAI-style ``tool_calls``) or the
    flattened attributes ``_CALL_ID_KEY`` matches."""
    ids = {str(v) for k, v in attrs.items() if v and _CALL_ID_KEY.fullmatch(k)}
    messages = _parsed(attrs.get("gen_ai.output.messages"))
    for message in messages if isinstance(messages, list) else []:
        if isinstance(message, dict):
            calls = [p for p in message.get("parts") or [] if isinstance(p, dict) and p.get("type") == "tool_call"]
            calls += [c for c in message.get("tool_calls") or [] if isinstance(c, dict)]
            ids |= {str(c["id"]) for c in calls if c.get("id")}
    return ids


def _is_agent(attrs: dict) -> bool:
    span_kind = str(attrs.get("openinference.span.kind") or attrs.get("traceloop.span.kind") or "").upper()
    return attrs.get("gen_ai.operation.name") == "invoke_agent" or span_kind == "AGENT"


def _merge_mcp_calls(spans: list[tuple], others: dict[str, tuple[dict, dict]]) -> dict[str, str]:
    """The MCP calls of one trace that another span already records: span id
    -> the id of the outermost tool span for the same call. ``spans`` are the
    trace's LLM and tool spans by start time, ``others`` the skipped ones.

    Only a span that says it is an MCP ``tools/call`` is merged, and only into
    a tool span of the same name above it with nothing but transport (HTTP)
    spans between: a tool that calls itself, or calls another tool over MCP,
    stays two calls. An argument or result only the inner span records is
    copied to the outer one: the first arguments, and the last result, which
    is the one a retried call returned. So is a failure of the last try, unless
    the outer span sets its own status."""
    tools = {span["spanId"]: (attrs, span) for _, kind, _, attrs, span, _ in spans
             if kind == "tool" and span.get("spanId")}
    above: dict[str, str] = {}
    for span_id, (attrs, span) in tools.items():
        name = _first(attrs, *_TOOL_NAME)
        if name is None or attrs.get("mcp.method.name") != "tools/call":
            continue
        parent, seen = span.get("parentSpanId"), {span_id}
        while parent in others and parent not in seen and not _is_agent(others[parent][1]):
            seen.add(parent)
            parent = others[parent][0].get("parentSpanId")
        if parent in tools and parent != span_id and _first(tools[parent][0], *_TOOL_NAME) == name:
            above[span_id] = parent
    merged: dict[str, str] = {}
    for span_id in above:
        outer, seen = span_id, set()
        while outer in above and outer not in seen:
            seen.add(outer)
            outer = above[outer]
        if outer not in seen:  # else the spans name each other as parent: a broken trace, left as it is
            merged[span_id] = outer
    copied: set[str] = set()  # outer spans whose result came from an inner one
    for span_id, outer in merged.items():
        inner_attrs, outer_attrs = tools[span_id][0], tools[outer][0]
        given, result = _first(inner_attrs, *_ARGUMENTS), _first(inner_attrs, *_RESULT)
        if given is not None and _first(outer_attrs, *_ARGUMENTS) is None:
            outer_attrs[_ARGUMENTS[0]] = given
        if result is not None and (outer in copied or _first(outer_attrs, *_RESULT) is None):
            outer_attrs[_RESULT[0]] = result
            copied.add(outer)
    last_try: dict[str, str] = {}  # span id -> the last merged span directly under it
    for span_id in merged:
        last_try[above[span_id]] = span_id
    for outer in set(merged.values()):
        inner: str | None = outer
        while inner is not None and not _status_set(tools[inner][1]):
            inner = last_try.get(inner)
        if inner is not None and inner != outer:
            tools[outer][1]["status"] = tools[inner][1]["status"]
    return merged


def _status_set(span: dict) -> bool:
    return (span.get("status") or {}).get("code") not in (None, 0, "STATUS_CODE_UNSET")


class _Agent:
    """What one agent span (``None``: the trace outside any) has done so far."""

    def __init__(self, span: dict | None, name: Any, outer: str | None) -> None:
        self.span = span or {}
        self.name = name  # its ``gen_ai.agent.name``, for calls that don't record one
        self.outer = outer  # the enclosing agent span's id
        self.llm: dict | None = None
        self.trigger_parts: set[str] = set()
        self.last_tool: str | None = None
        self.started = False  # has its first call been seen
        self.handed_over = False  # it handed the work to another agent instead of returning
        self.returned: list[str] = []  # agents inside it, in the order they started


class _Trace:
    """One trace's agent spans and the events converted so far."""

    def __init__(self, kept: dict[str, dict], others: dict[str, tuple[dict, dict]]) -> None:
        self.kept = kept  # converted spans by id
        self.others = others  # skipped spans by id, with their attributes
        self.agents: dict[str | None, _Agent] = {}
        self.events_by_span: dict[str, dict] = {}

    def agent_of(self, span_id: str | None) -> str | None:
        """The id of the agent span ``span_id`` sits in (itself, if it is one)."""
        seen: set[str] = set()
        while span_id and span_id not in seen:
            seen.add(span_id)
            if span_id in self.others:
                span, attrs = self.others[span_id]
                if _is_agent(attrs):
                    return span_id
                span_id = span.get("parentSpanId")
            elif span_id in self.kept:
                span_id = self.kept[span_id].get("parentSpanId")
            else:
                return None
        return None

    def state(self, agent_id: str | None) -> _Agent:
        if agent_id not in self.agents:
            span, attrs = self.others[agent_id] if agent_id else (None, {})
            outer = self.agent_of(span.get("parentSpanId")) if span else None
            self.agents[agent_id] = _Agent(span, _first(attrs, "gen_ai.agent.name"), outer)
            if agent_id:
                self.state(outer).returned.append(agent_id)
        return self.agents[agent_id]

    def handoff(self, here: _Agent) -> dict | None:
        """The call that handed over to this agent: its link, else the
        enclosing agent's latest LLM call."""
        for link in here.span.get("links") or []:
            if isinstance(link, dict) and link.get("spanId") in self.events_by_span:
                from_agent = self.agent_of(link["spanId"])
                if from_agent != here.outer and from_agent in self.agents:
                    self.agents[from_agent].handed_over = True
                return self.events_by_span[link["spanId"]]
        return self.state(here.outer).llm if here.span else None


def convert_otel_export(rows: list[dict], names: Names) -> Conversion:
    namer = Namer(names)
    by_trace: dict[str, list] = defaultdict(list)
    skipped: dict[str, dict[str, tuple[dict, dict]]] = defaultdict(dict)  # trace -> span id -> (span, attrs)
    for resource, attrs, span, where in _spans(rows):
        kind = _kind(attrs)
        if kind:
            by_trace[span["traceId"]].append((int(span.get("startTimeUnixNano") or 0), kind, resource, attrs, span,
                                              where))
        elif span.get("spanId"):
            skipped[span["traceId"]][span["spanId"]] = (span, attrs)

    events: list[dict] = []
    traces_with_cost: set[str] = set()
    for trace_id, spans in by_trace.items():
        spans.sort(key=lambda s: s[0])
        kept = {s[4].get("spanId") for s in spans}
        chose: dict[str, dict] = {}  # tool call id -> the LLM event whose output asked for it
        merged = _merge_mcp_calls(spans, skipped.get(trace_id, {}))
        trace = _Trace({s[4]["spanId"]: s[4] for s in spans if s[4].get("spanId")}, skipped.get(trace_id, {}))
        for start, kind, resource, attrs, span, where in spans:
            if span.get("spanId") in merged:
                continue
            here = trace.state(trace.agent_of(span.get("parentSpanId")))
            llm, trigger_parts = here.llm, here.trigger_parts
            first, here.started = not here.started, True
            source = trace.handoff(here) if first else None
            end = int(span.get("endTimeUnixNano") or 0)
            conversation = _first(attrs, "gen_ai.conversation.id", "session.id")
            workflow = _first(attrs, "traceloop.workflow.name") or _first(resource, "service.name") or "otel"
            agent = _first(attrs, "gen_ai.agent.name") or here.name
            parent_id = merged.get(span.get("parentSpanId"), span.get("parentSpanId"))
            error = (span.get("status") or {}).get("code") in (_ERROR, "STATUS_CODE_ERROR")
            event = {
                "trace_id": names.token("id", conversation or trace_id),
                "run_id": names.token("id", trace_id),
                "workflow": names.step(str(workflow)),
                "agent": names.step(str(agent)) if agent else None,
                "event_id": names.token("id", span["spanId"]) if span.get("spanId") else None,
                "parent": names.token("id", parent_id) if parent_id else None,
                "latency_ms": (end - start) / 1e6 if end > start else 0.0,
                "_source": where,
            }
            if source is not None:
                event["parent"] = source["event_id"]
            if kind == "llm":
                for inner_id in here.returned:
                    inner = trace.agents[inner_id]
                    ended = int(inner.span.get("endTimeUnixNano") or 0) <= start
                    if ended and inner.last_tool and not inner.handed_over:
                        trigger_parts.add(inner.last_tool)
                here.returned = [a for a in here.returned
                                 if int(trace.agents[a].span.get("endTimeUnixNano") or 0) > start]
                # started by an unnamed call: nothing named came before it, as the event log sees it
                named = source is not None and not is_llm_node(source["node"])
                trigger = " + ".join(sorted(trigger_parts)) or (source["node"] if named else "user_prompt")
                here.trigger_parts = set()
                finish = _first(attrs, "gen_ai.response.finish_reasons")
                finish = finish[0] if isinstance(finish, list) and finish else finish
                cost = _first(attrs, "gen_ai.usage.cost", "llm.cost.total")
                llm = {
                    **event,
                    "event_type": "decision",
                    "node": llm_node(trigger),
                    "model": names.model(_first(attrs, "gen_ai.response.model", "gen_ai.request.model",
                                                "llm.model_name")),
                    "input_state": {"trigger": trigger},
                    "input_complete": False,
                    "trigger": trigger,
                    "tokens": {
                        "input": _int(_first(attrs, "gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens",
                                             "llm.token_count.prompt")),
                        "output": _int(_first(attrs, "gen_ai.usage.output_tokens",
                                              "gen_ai.usage.completion_tokens", "llm.token_count.completion")),
                    },
                    "decision": {"type": "next_action", "selected": "respond"},
                    "result": finish if finish in policy.STOP_REASONS else None,
                    "_tools": [],
                }
                step = _first(attrs, "traceloop.entity.name")
                if step is not None:
                    _name_decision(llm, names, str(step), _parsed(attrs.get("traceloop.entity.input")),
                                   _parsed(attrs.get("traceloop.entity.output")))
                if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
                    llm["cost"] = float(cost)
                    traces_with_cost.add(event["trace_id"])
                events.append(llm)
                here.llm = llm
                if llm["event_id"]:
                    chose.update(dict.fromkeys(_chosen_call_ids(attrs), llm))
                if span.get("spanId"):
                    trace.events_by_span[span["spanId"]] = llm
                continue
            name = str(_first(attrs, *_TOOL_NAME) or span.get("name") or "unknown")
            # OpenInference's tool.parameters is the tool's schema, the same on every call: the last resort
            args = _parsed(_first(attrs, *_ARGUMENTS, "tool.parameters"))
            output = _parsed(_first(attrs, *_RESULT))
            command = args.get("command") or args.get("cmd") if isinstance(args, dict) else None
            if isinstance(command, str) and command.strip():
                node = f"{names.step(name)}: {namer.bash_operation(command)}"
            else:
                node = namer.tool_operation(name, args if isinstance(args, dict) else {}, frozenset())
            status = "error" if error else "success"
            if output is not None:
                result = f"{status}:{names.token('output', output)}"
            elif error:
                result = f"error:{names.token('output', (span.get('status') or {}).get('message'))}"
            else:
                result = "no_result"
            call_id = _first(attrs, "gen_ai.tool.call.id", "tool_call.id")
            if call_id is not None and str(call_id) in chose:  # the LLM's output names this call: recorded
                event["parent"] = chose[str(call_id)]["event_id"]
            elif llm is not None and span.get("parentSpanId") not in kept and source is None:
                event["parent"], event["parent_by"] = llm["event_id"], "order"
            tool_event = {
                **event,
                "event_type": "tool_call",
                "node": node,
                "trigger": llm["trigger"] if llm else "user_prompt",
                "tool": {"name": names.step(name)},
                "input_state": {"input": names.token("input", args)} if args is not None else {},
                "input_complete": args is not None,
                "result": result,
            }
            events.append(tool_event)
            if span.get("spanId"):
                trace.events_by_span[span["spanId"]] = tool_event
            trigger_parts.add(node + (" (error)" if error else ""))
            here.last_tool = node
            if llm is not None:
                llm["_tools"].append(node)
                if llm["decision"]["type"] == "next_action":
                    llm["decision"]["selected"] = "+".join(sorted(set(llm["_tools"])))

    cleaned = [{k: v for k, v in e.items() if v is not None and k != "_tools"} for e in events]
    names.show_steps(cleaned)
    traces = {e["trace_id"] for e in cleaned}
    return Conversion(events=cleaned, sessions=len(traces), sessions_without_cost=len(traces - traces_with_cost))
