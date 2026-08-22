"""Model backends.

Everything the agent knows about serving lives behind ChatBackend, so the
runtime (Ollama today, llama-server tomorrow) is swappable without touching
the loop. The default backend speaks Ollama's NATIVE /api/chat — not the
OpenAI-compat shim — because native gives us the things a local harness
actually needs: options.num_ctx per request, think toggle, keep_alive, and
real token counts + timings in the final chunk.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Protocol

import httpx


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    # True when the runtime's own parser MISSED this call and the harness had to
    # recover it from the content channel (see parse_text_tool_calls). Traced so
    # the salvage RATE is measurable — a weak brain that needs it every step is a
    # different animal from one that needs it once. Native calls leave it False.
    salvaged: bool = False


@dataclass
class ChatStats:
    prompt_tokens: int = 0
    output_tokens: int = 0
    prompt_tps: float = 0.0
    output_tps: float = 0.0
    total_seconds: float = 0.0


@dataclass
class ChatReply:
    content: str = ""
    thinking: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stats: ChatStats = field(default_factory=ChatStats)
    thinking_truncated: bool = False  # cut off for runaway reasoning
    content_truncated: bool = False   # cut off for runaway deliberation
    cancelled: bool = False           # caller's stop() asked us to bail early

    def to_message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"function": {"name": tc.name, "arguments": tc.arguments}}
                for tc in self.tool_calls
            ]
        return msg


# --------------------------------------------------------------------------
# Text-fallback tool-call parser.
#
# A weak or wrongly-templated brain often KNOWS the call it wants and prints it
# as content instead of emitting a real tool_call — the runtime's own parser
# then sees `tool_calls: []` and the step does nothing. Measured live 2026-08-22
# on foundation-sec:agent (the Purple Team brain): it fenced a perfectly-formed
# ```json {"name":"list_dir",...}``` into the CONTENT channel; Ollama's Llama-3.1
# parser doesn't recognise the fenced form, so nothing ran and it went on to
# hallucinate the listing. This salvages such calls back into ToolCalls.
#
# It is deliberately CONSERVATIVE — a salvage only stands when the parsed object
# names an ACTUAL tool (passed in via `tool_names`). That is what separates a
# missed call from a security agent legitimately printing a JSON config as its
# answer: the config isn't named `read_file`. False positives here would invent
# actions the user never got, so the bar is "it is unmistakably a call", not
# "it might be one". Profile-agnostic: any model that leaks a call benefits.
_PY_TAG = "<|python_tag|>"          # Llama-3.1's own tool-call sentinel
_EOT_MARKERS = ("<|eom_id|>", "<|eot_id|>", "<|end_of_text|>")


def _iter_json_spans(text: str) -> Iterator[str]:
    """Yield the balanced `{...}` / `[...]` substrings of `text`, left to right.

    A hand-rolled brace scanner (not a regex) because JSON nests, and it steps
    OVER string contents so a brace inside a quoted value can't unbalance it."""
    i, n = 0, len(text)
    while i < n:
        if text[i] in "{[":
            depth, j, in_str, esc = 0, i, False, False
            while j < n:
                c = text[j]
                if in_str:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_str = False
                elif c == '"':
                    in_str = True
                elif c in "{[":
                    depth += 1
                elif c in "}]":
                    depth -= 1
                    if depth == 0:
                        yield text[i : j + 1]
                        break
                j += 1
            i = j + 1
        else:
            i += 1


def _calls_from_json(obj: Any, tool_names: set[str]) -> list[ToolCall]:
    """Turn a parsed JSON value into salvaged ToolCalls, keeping only those that
    name a real tool. Accepts a single call, a list of calls, and the common
    key spellings (parameters / arguments / args; a nested `function` wrapper)."""
    calls: list[ToolCall] = []
    for it in obj if isinstance(obj, list) else [obj]:
        if not isinstance(it, dict):
            continue
        name = it.get("name")
        args = it.get("parameters", it.get("arguments", it.get("args")))
        if name is None and isinstance(it.get("function"), dict):
            fn = it["function"]
            name = fn.get("name")
            args = fn.get("arguments", fn.get("parameters"))
        if not isinstance(name, str) or name not in tool_names:
            continue
        if isinstance(args, str):          # arguments as a JSON-encoded string
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {"_raw": args}
        if args is None:
            args = {}
        if not isinstance(args, dict):
            continue
        calls.append(ToolCall(name, args, salvaged=True))
    return calls


def parse_text_tool_calls(content: str, tool_names: set[str]) -> list[ToolCall]:
    """Recover tool calls a runtime left sitting in the content channel.

    Returns the calls from the FIRST content span that unambiguously decodes to
    real tool call(s), or []. Only fires against the given tool_names, so a JSON
    document that isn't a call is never mistaken for one."""
    if not content or not tool_names:
        return []
    text = content.split(_PY_TAG, 1)[1] if _PY_TAG in content else content
    for marker in _EOT_MARKERS:
        text = text.replace(marker, "")
    for span in _iter_json_spans(text):
        try:
            obj = json.loads(span)
        except json.JSONDecodeError:
            continue
        if calls := _calls_from_json(obj, tool_names):
            return calls
    return []


class ChatBackend(Protocol):
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_content: Callable[[str], None] | None = None,
        on_thinking: Callable[[str], None] | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> ChatReply: ...


class OllamaBackend:
    def __init__(
        self,
        base_url: str,
        model: str,
        num_ctx: int,
        temperature: float,
        top_p: float,
        think: bool | None = None,
        keep_alive: str = "15m",
        timeout: float = 600.0,
        max_thinking_chars: int = 0,
        max_content_chars: int = 0,
    ):
        self.max_thinking_chars = max_thinking_chars
        self.max_content_chars = max_content_chars
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.num_ctx = num_ctx
        self.temperature = temperature
        self.top_p = top_p
        self.think = think
        self.keep_alive = keep_alive
        self._client = httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0))

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_content: Callable[[str], None] | None = None,
        on_thinking: Callable[[str], None] | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> ChatReply:
        """`stop` is a cooperative cancel, polled once per streamed chunk.

        It bounds a generation the CALLER has stopped wanting — the note
        drafter under a deadline, today's only user. Cooperative, so the stream
        closes properly and whatever already arrived is kept, instead of
        orphaning a thread holding a pooled connection. It is polled per CHUNK,
        so it cannot interrupt prompt-eval: nothing streams during those
        seconds (measured 10.1s to first token on a cold utility model), and a
        stop() that turns true there is only observed once the first chunk
        lands. Bounding THAT window is the caller's job, not the backend's.
        """
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": {
                "num_ctx": self.num_ctx,
                "temperature": self.temperature,
                "top_p": self.top_p,
            },
        }
        if tools:
            payload["tools"] = tools
        if self.think is not None:
            payload["think"] = self.think

        reply = ChatReply()
        with self._client.stream(
            "POST", f"{self.base_url}/api/chat", json=payload
        ) as resp:
            if resp.status_code != 200:
                resp.read()
                raise RuntimeError(
                    f"Ollama returned {resp.status_code}: {resp.text[:500]}"
                )
            for line in resp.iter_lines():
                if stop is not None and stop():
                    reply.cancelled = True
                    break
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if err := chunk.get("error"):
                    raise RuntimeError(f"Ollama error: {err}")
                msg = chunk.get("message") or {}
                if piece := msg.get("thinking"):
                    reply.thinking += piece
                    if on_thinking:
                        on_thinking(piece)
                    # Runaway reasoning: stop paying for it. Live 2026-07-24 a
                    # turn spent SEVEN MINUTES thinking in circles and then
                    # returned no tool call and no text at all. Only abort while
                    # nothing useful has arrived — once content or a tool call is
                    # streaming, a long think has earned its keep.
                    if (
                        self.max_thinking_chars
                        and len(reply.thinking) > self.max_thinking_chars
                        and not reply.content
                        and not reply.tool_calls
                    ):
                        reply.thinking_truncated = True
                        break
                if piece := msg.get("content"):
                    reply.content += piece
                    if on_content:
                        on_content(piece)
                    # Deliberation that streams as CONTENT instead of thinking.
                    # Observed live 2026-07-25 (T19): a step streamed a long
                    # option-weighing monologue — "Use InstancedMesh... wait,
                    # that has quirks... let me use a simpler approach...
                    # actually, the simplest approach that will work..." —
                    # without calling a tool. The thinking guard above cannot
                    # see this: it deliberately stands down the moment content
                    # streams, on the theory that content means something
                    # useful is arriving. Here the content IS the rumination.
                    # No report needs this many characters, so past the cap
                    # with no tool call yet, stop paying and push it to act.
                    if (
                        self.max_content_chars
                        and len(reply.content) > self.max_content_chars
                        and not reply.tool_calls
                    ):
                        reply.content_truncated = True
                        break
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):  # be liberal in what we accept
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {"_raw": args}
                    reply.tool_calls.append(ToolCall(fn.get("name", ""), args))
                if chunk.get("done"):
                    p_n = chunk.get("prompt_eval_count", 0)
                    p_d = chunk.get("prompt_eval_duration", 0) or 1
                    e_n = chunk.get("eval_count", 0)
                    e_d = chunk.get("eval_duration", 0) or 1
                    reply.stats = ChatStats(
                        prompt_tokens=p_n,
                        output_tokens=e_n,
                        prompt_tps=p_n / (p_d / 1e9),
                        output_tps=e_n / (e_d / 1e9),
                        total_seconds=(chunk.get("total_duration", 0)) / 1e9,
                    )
        # Salvage: the runtime found no native call, but the model may have
        # printed one as content (measured on the 8B). Only attempt it when we
        # actually offered tools and got nothing back — never on a plain answer.
        if tools and not reply.tool_calls and not reply.cancelled:
            names = {
                s["function"]["name"]
                for s in tools
                if isinstance(s.get("function"), dict) and s["function"].get("name")
            }
            reply.tool_calls = parse_text_tool_calls(reply.content, names)
        return reply
