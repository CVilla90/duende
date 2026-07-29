"""Phase 2: the context lifecycle.

Long tasks die of context starvation, not model stupidity. This module keeps
the loop alive for hours by reading the real fuel gauge (Ollama's
prompt_eval_count) after every step and, at safe boundaries, checkpointing
working state to DISK before pruning it from the window:

    watermark hit -> write note (utility model, crash-safe) -> compact -> continue

Notes are context-expensive but disk-cheap: they leave the window, never the
disk (`.duende/notes/<session>.md` is the research log + crash recovery).
Durable facts belong in `.duende/memory/MEMORY.md`, loaded at startup by
prompts.py. The model never manages any of this itself — it only sees a small
`[ctx: NN%]` breadcrumb so it can wrap up sub-tasks cleanly (awareness in both
layers, responsibility in one — ARCHITECTURE.md §5).
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

from .config import Config
from .llm import ChatBackend

NOTE_PROMPT = """\
You are the note-taker for a coding agent whose conversation is about to be \
compacted. From the transcript below, write a CHECKPOINT NOTE in markdown with \
exactly these sections:

## Task
## Observed (facts, each with the command or tool result that proved it)
## Hypotheses (UNVERIFIED guesses — never write these as facts)
## Files touched
## Next steps

Rules for the two middle sections, they matter more than brevity:
- "Observed" is only for things a tool result actually showed. If you cannot \
name the command or output that proved a line, it is NOT observed.
- Anything the agent inferred, suspected, or concluded without testing goes \
under "Hypotheses", written as a question or marked UNVERIFIED.
- Never promote a hypothesis to a fact because it was repeated often. A wrong \
guess recorded as fact will be trusted after compaction and cannot be undone.
- COPY THE ACTUAL NUMBERS. If a tool result reported a count, size, timing, \
error code, fps, or a pass/fail tally, write the figure itself. "the debug \
script printed the mesh count" is worthless after compaction; "meshes: 8000, \
near player: 0, fps: 61" is the entire diagnosis. Measurements are the state \
of the work — losing them means measuring again.

Terse bullet points, 180 words max. No preamble, no code fences.

TRANSCRIPT:
{transcript}
"""

BRIDGE_TEMPLATE = """\
[harness] CONTEXT CHECKPOINT — older turns were compacted to free context. \
Nothing is lost: the full history is archived on disk.
{task_section}
Your checkpoint note:

{note}
{plan_section}
Trust this note (and .duende/PLAN.md, if present) over your memory of earlier \
turns. Continue working on the request above from "Next steps"."""


def render_transcript(messages: list[dict[str, Any]], cap: int) -> str:
    """Compact text rendering of the conversation for the note drafter.

    Keeps the first user message (the task) in full, then as much of the TAIL
    as fits — recent state matters more than the middle.
    """
    lines: list[str] = []
    for m in messages:
        role = m.get("role", "")
        if role == "system":
            continue
        content = (m.get("content") or "").strip()
        if role == "tool":
            head = content[:300].replace("\n", " ")
            lines.append(f"RESULT[{m.get('tool_name', '?')}]: {head}")
        elif role == "assistant":
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", {})
                args = str(fn.get("arguments", {}))[:200]
                lines.append(f"CALL {fn.get('name', '?')} {args}")
            if content:
                lines.append(f"ASSISTANT: {content[:500]}")
        elif role == "user":
            lines.append(f"USER: {content[:1000]}")
    if not lines:
        return "(empty)"
    head = lines[0]
    tail: list[str] = []
    used = len(head)
    for line in reversed(lines[1:]):
        if used + len(line) > cap:
            break
        tail.append(line)
        used += len(line) + 1
    return "\n".join([head, *reversed(tail)])


def clean_note(text: str) -> str:
    """Defense against reasoning leaks: qwen3:4b with think=false emits its
    whole chain-of-thought as content ending in '</think>' (seen live,
    2026-07-19). Keep only what follows, and cap so a runaway note can't
    flood the bridge message it exists to slim down."""
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.strip()[:2500]


def files_touched(messages: list[dict[str, Any]]) -> list[str]:
    """Files the agent actually MODIFIED, read off the real tool calls.

    Never ask the model which files it changed. Live, 2026-07-21: it listed
    eight files under "Files touched" having only *read* seven of them — a
    later session reading that note would distrust or revert clean code. The
    harness already knows the truth; this is it.
    """
    files: list[str] = []
    for m in messages:
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function", {})
            if fn.get("name") in ("write_file", "edit_file"):
                path = (fn.get("arguments") or {}).get("path")
                if path and path not in files:
                    files.append(path)
    return files


def force_files_section(note: str, files: list[str]) -> str:
    """Replace the drafter's '## Files touched' with the harness-known truth."""
    body = "\n".join(f"- {f}" for f in files) or "- (no files modified)"
    section = f"## Files touched\n{body}"
    lines = note.splitlines()
    out: list[str] = []
    i = 0
    replaced = False
    while i < len(lines):
        if lines[i].strip().lower().startswith("## files touched"):
            out.append(section)
            replaced = True
            i += 1
            while i < len(lines) and not lines[i].lstrip().startswith("## "):
                i += 1  # drop the drafter's version
            continue
        out.append(lines[i])
        i += 1
    if not replaced:
        out.append("")
        out.append(section)
    return "\n".join(out).strip()


def mechanical_note(messages: list[dict[str, Any]]) -> str:
    """Fallback note when the utility model is unavailable: harness-extracted."""
    task = next(
        (m.get("content", "") for m in messages if m.get("role") == "user"), ""
    )[:600]
    files_md = "\n".join(f"- {f}" for f in files_touched(messages)) or "- (none recorded)"
    return (
        f"## Task\n{task}\n\n## Observed (facts)\n"
        "- (note drafter unavailable — state not summarized)\n\n"
        "## Hypotheses (UNVERIFIED)\n- (none recorded)\n\n"
        f"## Files touched\n{files_md}\n\n"
        "## Next steps\n- Re-read the files above and continue the task."
    )


class ContextManager:
    """Owns watermark checks, note-first checkpoints, and message compaction."""

    def __init__(self, cfg: Config, utility: ChatBackend | None = None):
        self.cfg = cfg
        self.utility = utility
        self.session_id = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.last_fill = 0.0  # fraction of num_ctx, from the last real count
        self.compactions = 0

    # -------------------------------------------------------------- gauges
    def observe(self, prompt_tokens: int) -> None:
        if prompt_tokens:
            self.last_fill = prompt_tokens / self.cfg.num_ctx

    def gauge(self) -> str | None:
        """Breadcrumb appended to tool results once fill passes ctx_gauge_at."""
        if self.last_fill >= self.cfg.ctx_gauge_at:
            return f"[ctx: {self.last_fill:.0%} full]"
        return None

    def should_compact(self, dirty: bool) -> bool:
        """Called at loop-top (a tool result just landed = safe boundary).

        Soft watermark defers while there is an unverified edit in flight —
        never checkpoint between an edit and its verification. The hard
        watermark overrides: better a slightly awkward note than a torched
        window.
        """
        if self.last_fill >= self.cfg.compact_hard:
            return True
        return self.last_fill >= self.cfg.compact_watermark and not dirty

    # --------------------------------------------------------------- notes
    @property
    def note_path(self) -> Path:
        return self.cfg.workspace / ".duende" / "notes" / f"{self.session_id}.md"

    def write_note(self, messages: list[dict[str, Any]], reason: str) -> str:
        """Draft + persist the checkpoint note. Crash-safe: never raises."""
        note = ""
        if self.utility is not None:
            try:
                transcript = render_transcript(messages, self.cfg.note_transcript_cap)
                reply = self.utility.chat(
                    [{"role": "user", "content": NOTE_PROMPT.format(transcript=transcript)}]
                )
                note = clean_note(reply.content)
                if note:
                    # The drafter may only guess at this; the harness knows.
                    note = force_files_section(note, files_touched(messages))
            except Exception:
                note = ""
        if not note:
            note = mechanical_note(messages)
        try:
            self.note_path.parent.mkdir(parents=True, exist_ok=True)
            stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with self.note_path.open("a", encoding="utf-8") as f:
                f.write(f"\n---\n### {stamp} — {reason} (ctx {self.last_fill:.0%})\n\n{note}\n")
        except OSError:
            pass  # a note we can't persist must not kill the turn
        return note

    # ----------------------------------------------------------- compaction
    def compact(
        self,
        messages: list[dict[str, Any]],
        reason: str = "watermark",
        task: str | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        """Note-first compaction. Returns (new_messages, note_text).

        Shape: [system, bridge(user, task+note+plan inline), ...last-K tail].
        The tail never starts with an orphaned tool result — we extend it
        backward to include the assistant message that made the call. Fat tool
        results in the tail are slimmed (seen live: keeping two full file
        dumps in the tail made compaction free ~nothing), and `task` — the
        current turn's user request — rides the bridge VERBATIM, because the
        note's paraphrase of it is not a substitute.
        """
        note = self.write_note(messages, reason)

        start = max(1, len(messages) - self.cfg.compact_keep_msgs)
        while start > 1 and messages[start].get("role") == "tool":
            start -= 1
        if start <= 1:  # nothing to prune — don't loop on a hopeless window
            return messages, note

        task_section = f"\nCurrent request (verbatim):\n{task}\n" if task else ""

        plan_section = ""
        plan_path = self.cfg.workspace / ".duende" / "PLAN.md"
        try:
            if plan_path.is_file():
                plan = plan_path.read_text(encoding="utf-8", errors="replace")[:3000]
                plan_section = f"\nCurrent plan (.duende/PLAN.md):\n\n{plan}\n"
        except OSError:
            pass

        bridge = {
            "role": "user",
            "content": BRIDGE_TEMPLATE.format(
                task_section=task_section, note=note, plan_section=plan_section
            ),
        }
        tail = [self._slim(m) for m in messages[start:]]
        self.compactions += 1
        self.last_fill = 0.0  # unknown until the next real prompt_eval_count
        return [messages[0], bridge, *tail], note

    @staticmethod
    def _slim(msg: dict[str, Any]) -> dict[str, Any]:
        """Tail tool results keep only their head — the model can re-read."""
        if msg.get("role") != "tool" or len(msg.get("content") or "") <= 900:
            return msg
        return {
            **msg,
            "content": msg["content"][:800]
            + "\n... [rest elided during compaction — re-read the file if needed]",
        }
