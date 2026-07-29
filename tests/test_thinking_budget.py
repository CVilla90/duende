"""Runaway reasoning gets cut off — but only when it has produced nothing.

Live 2026-07-24 (T8): one turn spent SEVEN MINUTES thinking in circles, promising
three times to add debug output without doing it, then returned no tool call and
no text. The stall guard catches the dead turn, but only after the whole seven
minutes is spent. This cuts it at the budget instead.

The load-bearing safety property: a long think that IS producing output must
never be aborted. Thinking hard and then calling a tool is exactly what we want.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import Agent, _MAX_EMPTY_REPLIES
from duende.config import Config
from duende.llm import ChatReply, OllamaBackend


# ------------------------------------------------------- the abort itself
class _FakeStream:
    """Minimal stand-in for httpx's streaming response."""

    def __init__(self, chunks):
        self.status_code = 200
        self._chunks = chunks
        self.consumed = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_lines(self):
        for c in self._chunks:
            self.consumed += 1
            yield json.dumps(c)


class _FakeClient:
    def __init__(self, stream):
        self._stream = stream

    def stream(self, *_a, **_kw):
        return self._stream


def backend_with(chunks, budget=100):
    b = OllamaBackend.__new__(OllamaBackend)
    b.base_url = "http://x"
    b.model = "m"
    b.num_ctx = 1024
    b.temperature = 0.6
    b.top_p = 0.95
    b.think = None
    b.keep_alive = "5m"
    b.max_thinking_chars = budget
    b.max_content_chars = 0        # this suite exercises the THINKING guard only
    stream = _FakeStream(chunks)
    b._client = _FakeClient(stream)
    return b, stream


def think(n):
    return {"message": {"thinking": "x" * n}}


def test_runaway_thinking_is_cut_off():
    chunks = [think(60)] * 10 + [{"message": {"content": "never reached"}, "done": True}]
    b, stream = backend_with(chunks, budget=100)
    reply = b.chat([{"role": "user", "content": "go"}])
    assert reply.thinking_truncated is True
    assert reply.content == "", "aborted before any content"
    assert stream.consumed < len(chunks), "must stop consuming the stream early"


def test_thinking_under_budget_is_untouched():
    chunks = [think(20), {"message": {"content": "done"}, "done": True}]
    b, _ = backend_with(chunks, budget=100)
    reply = b.chat([{"role": "user", "content": "go"}])
    assert reply.thinking_truncated is False
    assert reply.content == "done"


def test_a_long_think_that_produced_a_tool_call_is_NOT_aborted():
    """The safety property: earned thinking is never destroyed."""
    chunks = [
        think(60),
        {"message": {"tool_calls": [{"function": {"name": "read_file",
                                                 "arguments": {"path": "a.py"}}}]}},
        think(600),  # keeps thinking after the call — must survive
        {"message": {"content": "ok"}, "done": True},
    ]
    b, _ = backend_with(chunks, budget=100)
    reply = b.chat([{"role": "user", "content": "go"}])
    assert reply.thinking_truncated is False
    assert [tc.name for tc in reply.tool_calls] == ["read_file"]
    assert reply.content == "ok"


def test_a_long_think_that_produced_content_is_NOT_aborted():
    chunks = [
        think(60),
        {"message": {"content": "partial answer"}},
        think(600),
        {"message": {"content": " continued"}, "done": True},
    ]
    b, _ = backend_with(chunks, budget=100)
    reply = b.chat([{"role": "user", "content": "go"}])
    assert reply.thinking_truncated is False
    assert reply.content == "partial answer continued"


def test_budget_of_zero_disables_the_guard():
    chunks = [think(9000), {"message": {"content": "fine"}, "done": True}]
    b, _ = backend_with(chunks, budget=0)
    reply = b.chat([{"role": "user", "content": "go"}])
    assert reply.thinking_truncated is False
    assert reply.content == "fine"


# ------------------------------------------------- the nudge the agent sends
def agent_for(tmp_path):
    a = Agent.__new__(Agent)
    a.cfg = Config(workspace=tmp_path)
    a._empty_replies = 0
    return a


def test_truncated_thinking_produces_a_rumination_nudge(tmp_path):
    n = agent_for(tmp_path)._stall_nudge("", thinking_truncated=True)
    assert n is not None
    assert "reasoning was cut off" in n
    assert "without producing a single tool call" in n


def test_truncated_thinking_nudges_even_if_some_text_arrived(tmp_path):
    """Truncation means the turn was pathological regardless of a stray word."""
    n = agent_for(tmp_path)._stall_nudge("hmm", thinking_truncated=True)
    assert n is not None and "reasoning was cut off" in n


def test_a_normal_answer_is_still_never_nudged(tmp_path):
    a = agent_for(tmp_path)
    assert a._stall_nudge("All tests pass.", thinking_truncated=False) is None


def test_rumination_nudges_are_bounded(tmp_path):
    a = agent_for(tmp_path)
    fired = [a._stall_nudge("", True) for _ in range(_MAX_EMPTY_REPLIES + 2)]
    assert all(f is not None for f in fired[:_MAX_EMPTY_REPLIES])
    assert all(f is None for f in fired[_MAX_EMPTY_REPLIES:])
