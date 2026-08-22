"""The text-fallback tool-call parser (Stage 2 of the Purple Team branch).

A weak or wrongly-templated brain often prints the tool call it wants as
CONTENT instead of emitting a native tool_call — the runtime then reports
`tool_calls: []` and the step does nothing. Measured live 2026-08-22 on
foundation-sec:agent: it fenced a well-formed ```json {"name":"list_dir",...}```
into the content channel; Ollama's Llama-3.1 parser didn't recognise the fenced
form, so nothing ran and it hallucinated the listing. parse_text_tool_calls
salvages such calls; it is deliberately conservative — it fires ONLY against
real tool names, so a JSON document that isn't a call is never mistaken for one.

Run: venv\\Scripts\\python -m pytest tests/test_fallback_parser.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import duende.tools  # noqa: F401  (import registers the built-in tools)
from duende.llm import (
    OllamaBackend,
    ToolCall,
    _iter_json_spans,
    parse_text_tool_calls,
)
from duende.tools import get_schemas

# The REAL tool names, so a rename is caught here rather than in production.
NAMES = {s["function"]["name"] for s in get_schemas()}


def one(content: str) -> ToolCall:
    calls = parse_text_tool_calls(content, NAMES)
    assert len(calls) == 1, f"expected exactly one salvaged call, got {calls}"
    return calls[0]


# ------------------------------------------------------ the shapes seen live
def test_llama_python_tag():
    """Llama-3.1's own tool-call sentinel, its arguments under `parameters`."""
    c = one('<|python_tag|>{"name": "list_dir", "parameters": {"path": "."}}')
    assert c.name == "list_dir"
    assert c.arguments == {"path": "."}
    assert c.salvaged is True


def test_python_tag_with_eot_marker_stripped():
    c = one('<|python_tag|>{"name": "list_dir", "parameters": {}}<|eom_id|>')
    assert c.name == "list_dir"
    assert c.arguments == {}


def test_fenced_json_the_stage1_live_bug():
    """The exact content shape the 8B emitted in the Stage 1 first run."""
    content = (
        "I'll look at the directory.\n"
        "```json\n"
        '{"name": "list_dir", "parameters": {"path": "."}}\n'
        "```\n"
    )
    c = one(content)
    assert c.name == "list_dir" and c.arguments == {"path": "."}


def test_bare_leading_json_object():
    c = one('{"name": "read_file", "parameters": {"path": "auth.log"}}')
    assert c.name == "read_file" and c.arguments == {"path": "auth.log"}


def test_arguments_spelling_is_accepted():
    """Some templates spell the args key `arguments`, not `parameters`."""
    c = one('{"name": "read_file", "arguments": {"path": "a.txt"}}')
    assert c.arguments == {"path": "a.txt"}


def test_nested_function_wrapper():
    c = one('{"function": {"name": "search", "arguments": {"query": "TODO"}}}')
    assert c.name == "search" and c.arguments == {"query": "TODO"}


def test_arguments_as_json_encoded_string():
    inner = json.dumps({"path": "."})
    c = one(json.dumps({"name": "list_dir", "parameters": inner}))
    assert c.arguments == {"path": "."}


def test_missing_args_defaults_to_empty_dict():
    c = one('{"name": "list_dir"}')
    assert c.arguments == {}


def test_list_of_calls_is_salvaged():
    calls = parse_text_tool_calls(
        '[{"name": "list_dir", "parameters": {"path": "."}},'
        ' {"name": "read_file", "parameters": {"path": "a"}}]',
        NAMES,
    )
    assert [c.name for c in calls] == ["list_dir", "read_file"]
    assert all(c.salvaged for c in calls)


# ---------------------------------------------- what it must NOT salvage
def test_unknown_tool_name_is_not_a_call():
    assert parse_text_tool_calls('{"name": "sudo_rm_rf", "parameters": {}}', NAMES) == []


def test_a_real_json_config_is_left_alone():
    """A security agent printing a fail2ban/hardening config as its ANSWER must
    not have that config mistaken for a tool call — no tool name in it."""
    config = json.dumps({"bantime": 600, "findtime": 600, "maxretry": 5})
    assert parse_text_tool_calls(config, NAMES) == []


def test_prose_mentioning_a_tool_is_not_a_call():
    assert parse_text_tool_calls(
        "I would use read_file to open it, but the path is unclear.", NAMES
    ) == []


def test_empty_and_no_tools_short_circuit():
    assert parse_text_tool_calls("", NAMES) == []
    assert parse_text_tool_calls('{"name": "list_dir"}', set()) == []


# ------------------------------------------------ the brace scanner itself
def test_brace_inside_a_string_does_not_unbalance():
    """A `}` inside a command string must not end the JSON early."""
    c = one('{"name": "run_command", "parameters": {"command": "echo }{ end"}}')
    assert c.arguments == {"command": "echo }{ end"}


def test_iter_spans_finds_the_object_amid_prose():
    spans = list(_iter_json_spans('before {"a": 1} between {"b": 2} after'))
    assert spans == ['{"a": 1}', '{"b": 2}']


def test_first_matching_span_wins():
    """Prose, then a real call, then trailing junk: take the call, once."""
    calls = parse_text_tool_calls(
        'thinking... {"note": "not a call"} then '
        '{"name": "list_dir", "parameters": {"path": "."}}',
        NAMES,
    )
    assert len(calls) == 1 and calls[0].name == "list_dir"


# ------------------------------------------ backend integration (no Ollama)
class _FakeStream:
    """Stand-in for httpx's streaming context manager: 200 + scripted lines."""

    def __init__(self, lines):
        self.status_code = 200
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        yield from self._lines

    def read(self):
        return b""


def _backend_returning(lines, monkeypatch):
    b = OllamaBackend(base_url="http://x", model="m", num_ctx=1000,
                      temperature=0.2, top_p=0.9)
    monkeypatch.setattr(b._client, "stream", lambda *a, **k: _FakeStream(lines))
    return b


def test_backend_salvages_when_runtime_returns_no_native_call(monkeypatch):
    """End to end: content-only stream + a tools payload -> reply.tool_calls."""
    lines = [
        json.dumps({"message": {"content": "```json\n"}}),
        json.dumps({"message": {"content":
                                '{"name": "list_dir", "parameters": {"path": "."}}'}}),
        json.dumps({"message": {"content": "\n```"}}),
        json.dumps({"done": True, "eval_count": 5, "eval_duration": 1,
                    "prompt_eval_count": 10, "prompt_eval_duration": 1}),
    ]
    b = _backend_returning(lines, monkeypatch)
    schemas = get_schemas()
    reply = b.chat([{"role": "user", "content": "list it"}], tools=schemas)
    assert len(reply.tool_calls) == 1
    assert reply.tool_calls[0].name == "list_dir"
    assert reply.tool_calls[0].salvaged is True


def test_backend_does_not_salvage_a_plain_answer(monkeypatch):
    """No tools offered, or an answer that isn't a call -> nothing invented."""
    lines = [
        json.dumps({"message": {"content": "The system looks hardened. Done."}}),
        json.dumps({"done": True, "eval_count": 3, "eval_duration": 1,
                    "prompt_eval_count": 4, "prompt_eval_duration": 1}),
    ]
    b = _backend_returning(lines, monkeypatch)
    reply = b.chat([{"role": "user", "content": "status?"}], tools=get_schemas())
    assert reply.tool_calls == []


def test_backend_leaves_native_calls_untouched(monkeypatch):
    """A real tool_call in the stream is used as-is and NOT marked salvaged."""
    lines = [
        json.dumps({"message": {"tool_calls": [
            {"function": {"name": "list_dir", "arguments": {"path": "."}}}]}}),
        json.dumps({"done": True, "eval_count": 2, "eval_duration": 1,
                    "prompt_eval_count": 4, "prompt_eval_duration": 1}),
    ]
    b = _backend_returning(lines, monkeypatch)
    reply = b.chat([{"role": "user", "content": "list it"}], tools=get_schemas())
    assert len(reply.tool_calls) == 1
    assert reply.tool_calls[0].salvaged is False


# ------------------------------------ the agent counts what it salvaged
class _CountingBackend:
    def __init__(self, replies):
        self.replies = list(replies)
        self.model = "fake"
        self.think = None

    def chat(self, messages, tools=None, on_content=None, on_thinking=None, stop=None):
        return self.replies.pop(0)


class _MinimalUI:
    def on_request_start(self): pass
    def on_thinking(self, piece): pass
    def on_content(self, piece): pass
    def on_tool_start(self, name, args): pass
    def on_tool_progress(self, line): pass
    def on_tool_result(self, name, result, ok): pass
    def ask_permission(self, req):
        from duende.permissions import PermissionDecision
        return PermissionDecision(True)
    def on_iteration(self, i, prompt_tokens, num_ctx): pass
    def on_compact_start(self): pass
    def on_compact(self, note_path, fill_before): pass


def test_agent_counts_a_salvaged_call(tmp_path):
    """A salvaged ToolCall must increment both the turn and session tallies, so
    the salvage RATE is measurable in /stats and /session."""
    from duende.agent import Agent
    from duende.config import Config
    from duende.llm import ChatReply, ChatStats

    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    replies = [
        # a recovered call (salvaged=True), then a plain done answer
        ChatReply(content='{"name":"list_dir","parameters":{"path":"."}}',
                  tool_calls=[ToolCall("list_dir", {"path": "."}, salvaged=True)],
                  stats=ChatStats(prompt_tokens=40)),
        ChatReply(content="Listed. Done.", stats=ChatStats(prompt_tokens=50)),
    ]
    cfg = Config(workspace=tmp_path, num_ctx=100000, yolo=True)
    agent = Agent(cfg, _CountingBackend(replies), _MinimalUI())
    result = agent.run_turn("list the dir")
    assert result.salvaged == 1
    assert agent.session.salvaged == 1
    assert result.tool_calls == 1
