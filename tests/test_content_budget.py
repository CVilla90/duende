"""The deliberation budget: rumination that streams as CONTENT, not thinking.

Observed live 2026-07-25 (T19): a step streamed a long option-weighing monologue
— "use InstancedMesh... wait, that has quirks... let me use a simpler
approach... actually, the simplest approach that will work..." — without calling
a tool. The thinking budget could not see it: that guard stands down the moment
content starts streaming, on the theory that content means something useful is
arriving.

The load-bearing property, exactly as for the thinking budget: it must NOT cut a
reply that has already produced a tool call, because then the long text was
narration around real work.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from duende.agent import Agent
from duende.llm import OllamaBackend


def _stream(chunks: list[dict[str, Any]]):
    body = "".join(json.dumps(c) + "\n" for c in chunks)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body.encode())

    return httpx.MockTransport(handler)


def _backend(chunks: list[dict[str, Any]], cap: int) -> OllamaBackend:
    b = OllamaBackend("http://x", "m", 4096, 0.6, 0.95)
    b.max_content_chars = cap
    b._client = httpx.Client(transport=_stream(chunks))
    return b


def test_runaway_content_is_cut():
    chunks = [{"message": {"content": "waffle " * 40}} for _ in range(20)]
    chunks.append({"message": {"content": "end"}, "done": True})

    reply = _backend(chunks, cap=500).chat([{"role": "user", "content": "hi"}])

    assert reply.content_truncated
    assert len(reply.content) < 2000        # stopped early, not at the end


def test_a_reply_with_a_tool_call_is_never_cut():
    """The safety property. Long narration around real work has earned it."""
    chunks = [{"message": {"tool_calls": [
        {"function": {"name": "run_command", "arguments": {"command": "ls"}}}]}}]
    chunks += [{"message": {"content": "waffle " * 40}} for _ in range(20)]
    chunks.append({"message": {"content": "done"}, "done": True})

    reply = _backend(chunks, cap=500).chat([{"role": "user", "content": "hi"}])

    assert not reply.content_truncated
    assert reply.tool_calls


def test_short_replies_pass_through():
    chunks = [{"message": {"content": "All set."}, "done": True}]

    reply = _backend(chunks, cap=500).chat([{"role": "user", "content": "hi"}])

    assert not reply.content_truncated
    assert reply.content == "All set."


def test_zero_disables_the_guard():
    chunks = [{"message": {"content": "waffle " * 40}} for _ in range(20)]
    chunks.append({"message": {"content": "x"}, "done": True})

    reply = _backend(chunks, cap=0).chat([{"role": "user", "content": "hi"}])

    assert not reply.content_truncated


# ------------------------------------------------------------------ the nudge
def _agent() -> Agent:
    agent = Agent.__new__(Agent)
    agent._empty_replies = 0
    agent.cfg = type("C", (), {"workspace": __import__("pathlib").Path(".")})()
    return agent


def test_truncated_content_produces_a_build_it_nudge():
    msg = _agent()._stall_nudge("lots of waffle", content_truncated=True)

    assert msg is not None
    assert "Deliberating is not progress" in msg


def test_ordinary_final_text_is_left_alone():
    assert _agent()._stall_nudge("Here is my final report.") is None


def test_content_nudge_is_bounded():
    """Same bound as the other stall paths — never spin the loop forever."""
    agent = _agent()
    fired = [agent._stall_nudge("waffle", content_truncated=True) for _ in range(5)]

    assert sum(1 for m in fired if m) == 3
