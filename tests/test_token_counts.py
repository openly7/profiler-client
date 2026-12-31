"""Each reader counts a call's tokens once and whole, as its source counts them.

Cached and reasoning tokens are part of the input and output totals in some
sources (OpenAI, Codex) and separate counts in others (Anthropic, Langfuse).
"""
from __future__ import annotations

import pytest

from profiler_client.chat import convert_chat_trajectories
from profiler_client.claude_code import convert_claude_code_transcript
from profiler_client.codex import convert_codex_session
from profiler_client.events import _tokens
from profiler_client.langfuse import convert_langfuse_export
from profiler_client.names import Names
from profiler_client.pseudonym import Pseudonymizer, new_key


def _llm(conversion) -> list[dict]:
    return [e for e in conversion.events if e["event_type"] == "decision"]


@pytest.fixture
def names():
    return Names(Pseudonymizer(new_key()))


@pytest.mark.parametrize("usage, tokens", [
    ({"input": 200, "input_cached_tokens": 800, "output": 30, "output_reasoning_tokens": 70, "total": 1100}, (1000, 100)),
    # more cached than uncached, and LangChain's names
    ({"input": 1, "input_cache_read": 900, "input_cache_creation": 99, "output": 10, "output_reasoning": 5}, (1000, 15)),
    ({"input": 5, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 5, "output": 7}, (100, 7)),
    ({"input_tokens": 5, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 5, "output_tokens": 7}, (100, 7)),
    ({"input_cached_tokens": 40, "output": 7}, (40, 7)),  # every input token was cached
    # OpenAI's own keys are whole already
    ({"prompt_tokens": 100, "completion_tokens": 7, "input_cached_tokens": 40, "output_reasoning_tokens": 3}, (100, 7)),
    ({"input": 0, "output": 0}, (0, 0)),
    # senders that leave a bucket inside input or output: the total tells
    ({"input": 1000, "cache_read_input_tokens": 900, "output": 100, "total": 1100}, (1000, 100)),
    ({"input": 200, "input_cached_tokens": 800, "output": 100, "output_reasoning_tokens": 70, "total": 1100}, (1000, 100)),
    ({"input": 1000, "input_cached_tokens": 800, "output": 30, "output_reasoning_tokens": 70, "total": 1100}, (1000, 100)),
    ({"input": 100, "cache_creation_input_tokens": 90, "cache_read_input_tokens": 900, "output": 20, "total": 1020}, (1000, 20)),
    ({"input": 100, "input_priority": 1000, "input_priority_cache_read": 900, "output": 20, "output_priority": 20,
      "total": 1020}, (1000, 20)),
])
def test_langfuse_buckets_are_added_up(names, usage, tokens):
    row = {"id": "o1", "traceId": "t1", "type": "GENERATION", "name": "call", "model": "gpt-5",
           "startTime": "2026-10-01T10:00:00.000Z", "endTime": "2026-10-01T10:00:01.000Z", "usageDetails": usage}
    [call] = _llm(convert_langfuse_export([row], names))
    assert (call["tokens"]["input"], call["tokens"]["output"]) == tokens


@pytest.mark.parametrize("usage, tokens", [
    ({"input_tokens": 5, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 5, "output_tokens": 7}, (100, 7)),
    ({"input_tokens": 5, "cache_read_input_tokens": None, "output_tokens": 7}, (5, 7)),
    ({"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 90}, "cache_read_input_tokens": 90,
      "completion_tokens": 7, "completion_tokens_details": {"reasoning_tokens": 6}}, (100, 7)),
    ({}, (0, 0)),
])
def test_chat_usage_counts_cached_input_once(names, usage, tokens):
    record = {"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "ok", "usage": usage}]}
    [call] = _llm(convert_chat_trajectories([record], names))
    assert (call["tokens"]["input"], call["tokens"]["output"]) == tokens


def _codex(*infos) -> list[dict]:
    rows = [{"type": "session_meta", "payload": {"id": "s1", "cwd": "/w/p"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": []}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": []}}]
    return rows + [{"type": "event_msg", "payload": {"type": "token_count", "info": i}} for i in infos]


def _usage(given: int, out: int) -> dict:
    return {"input_tokens": given, "cached_input_tokens": given - 1, "output_tokens": out,
            "reasoning_output_tokens": out - 1, "total_tokens": given + out}


def test_a_codex_token_count_written_again_is_counted_once(names):
    first = {"last_token_usage": _usage(100, 10), "total_token_usage": _usage(100, 10)}
    # a real second response with the same counts: the session's total moved
    second = {"last_token_usage": _usage(100, 10), "total_token_usage": _usage(200, 20)}
    [call] = _llm(convert_codex_session(_codex(first, first, None, first), names))
    assert call["tokens"] == {"input": 100, "output": 10}
    [call] = _llm(convert_codex_session(_codex(first, second, second), names))
    assert call["tokens"] == {"input": 200, "output": 20}


def test_a_codex_total_that_moves_past_a_stale_last_usage_is_believed(names):
    first = {"last_token_usage": _usage(100, 10), "total_token_usage": _usage(100, 10)}
    stale = {"last_token_usage": _usage(100, 10), "total_token_usage": _usage(180, 15)}
    restarted = {"last_token_usage": _usage(50, 5), "total_token_usage": _usage(50, 5)}
    [call] = _llm(convert_codex_session(_codex(first, stale, restarted), names))
    assert call["tokens"] == {"input": 230, "output": 20}


@pytest.mark.parametrize("fields, given", [
    ({"input_tokens": 5, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 5}, 100),
    ({"prompt_tokens": 100, "cache_read_input_tokens": 90}, 100),
    ({"tokens": {"input": 100}, "cache_read_input_tokens": 90}, 100),
    ({"input_tokens": None, "cache_read_input_tokens": 90}, 90),
])
def test_an_event_logs_anthropic_cache_fields_are_counted(fields, given):
    assert _tokens(fields)["input"] == given


def _claude_code(model: str, *usages: dict) -> list[dict]:
    rows = [{"type": "user", "sessionId": "s1", "message": {"role": "user", "content": "go"}}]
    rows += [{"type": "assistant", "sessionId": "s1", "cwd": "/w/p",
              "message": {"id": f"m{i}", "model": model, "content": [], "usage": u}} for i, u in enumerate(usages)]
    return [*rows, {"type": "cost-state", "sessionId": "s1", "modelUsage": {model: {"costUSD": 1.0}}}]


@pytest.mark.parametrize("model, cache_read", [
    ("claude-opus-4-8", 0.1), ("claude-fable-5-20260301", 0.1), ("claude-haiku-5-5", 0.1),
    ("claude-mythos-5-1", 0.025), ("claude-opus-5.5", 0.05),
    ("claude-opus-5-5", 0.05), ("us.anthropic.claude-sonnet-5-6-20261101-v1:0", 0.05), ("claude-fable-5-2", 0.025),
])
def test_claude_code_cost_is_split_at_the_models_cache_price(names, model, cache_read):
    calls = _llm(convert_claude_code_transcript(_claude_code(
        model, {"input_tokens": 0, "cache_read_input_tokens": 10_000, "output_tokens": 0},
        {"input_tokens": 0, "cache_creation_input_tokens": 1000, "output_tokens": 0},
        {"input_tokens": 0, "cache_creation": {"ephemeral_1h_input_tokens": 1000}, "output_tokens": 0},
        {"input_tokens": 1000, "output_tokens": 0}), names))
    read, write_5m, write_1h, plain = (c["cost"] for c in calls)
    assert read + write_5m + write_1h + plain == pytest.approx(1.0)
    assert read / plain == pytest.approx(10 * cache_read)
    assert (write_5m / plain, write_1h / plain) == pytest.approx((1.25, 2.0))


def test_claude_code_token_fields_can_be_missing_or_null(names):
    calls = _llm(convert_claude_code_transcript(_claude_code(
        "claude-opus-5-5", {"input_tokens": 10, "cache_read_input_tokens": None, "cache_creation_input_tokens": None,
                            "output_tokens": 2}, {}), names))
    assert [c["tokens"] for c in calls] == [{"input": 10, "output": 2}, {"input": 0, "output": 0}]
    assert [c["cost"] for c in calls] == [1.0, 0.0]
