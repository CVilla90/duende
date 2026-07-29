"""The note drafter must be bounded, visible, and escapable.

Session 14 (2026-07-29). Reported from real use: "when I hit Ctrl+C and it
starts writing the closing handoff, it stays like that for a long time and I
don't know if it will take minutes or if it's actually frozen." Three faults,
all measured on target hardware before any code changed:

  * 39.0s for one draft off a 12k transcript with the brain resident, 10.1s of
    it before the first token — and 9,299 of the 9,643 streamed chars were
    THINKING the note throws away. Nothing bounded that but the backend's 600s
    HTTP timeout.
  * The status line was a static string with a spinner. Every other long wait
    in this harness ticks elapsed seconds; this one could not tell you whether
    it was 5s in or 300s in, which IS the complaint.
  * `_write_exit_handoff` has always had an `except KeyboardInterrupt` branch,
    and on Windows it could not fire: a KeyboardInterrupt raised while the main
    thread sits in a blocking socket read is not delivered until the read
    returns. Controlled measurement, same machine: sent at 2.0s, delivered at
    30.2s. Off the main thread with a polling join: delivered at 2.0s.

These tests pin the structure that makes the fix true. They deliberately do NOT
try to reproduce Windows socket semantics in-process — that was measured
directly. What is testable is the invariant behind it: the drafter never runs
on the main thread, so the main thread is always free to take the signal.
"""

from __future__ import annotations

import _thread
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.config import Config
from duende.context import ContextManager
from duende.llm import ChatReply


MSGS = [
    {"role": "system", "content": "s"},
    {"role": "user", "content": "fix the landing snap in src/player.js"},
    {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "edit_file", "arguments": {"path": "src/player.js"}}}]},
    {"role": "tool", "tool_name": "edit_file", "content": "ok"},
]


class SlowDrafter:
    """A drafter that never finishes on its own — the frozen-looking case."""

    def __init__(self, hang: float = 30.0, stream: str = ""):
        self.hang = hang
        self.stream = stream
        self.observed_stop = False
        self.ran_on_main_thread: bool | None = None
        self.started = threading.Event()

    def chat(self, messages, tools=None, on_content=None, on_thinking=None, stop=None):
        self.ran_on_main_thread = threading.current_thread() is threading.main_thread()
        self.started.set()
        if self.stream and on_thinking:
            on_thinking(self.stream)
        end = time.monotonic() + self.hang
        while time.monotonic() < end:
            if stop is not None and stop():          # cooperative cancel
                self.observed_stop = True
                return ChatReply(content="", cancelled=True)
            time.sleep(0.02)
        return ChatReply(content="## Task\n- finished after all")


def _ctx(tmp_path, utility, timeout=1.0):
    cfg = Config(workspace=tmp_path, num_ctx=1000, note_timeout=timeout)
    return ContextManager(cfg, utility)


# --------------------------------------------------------------- the deadline
def test_slow_draft_is_abandoned_at_the_deadline(tmp_path):
    ctx = _ctx(tmp_path, SlowDrafter(hang=30.0), timeout=1.0)
    t0 = time.monotonic()
    note = ctx.write_note(MSGS, "session end")
    elapsed = time.monotonic() - t0
    # Bounded by the deadline + the documented 5s grace, nowhere near 30s.
    assert elapsed < 8.0, f"write_note took {elapsed:.1f}s — deadline not enforced"
    assert ctx.last_note_status == "timed out"
    assert "## Files touched" in note


def test_timeout_cancels_the_drafter_instead_of_orphaning_it(tmp_path):
    """Cooperative cancel: the stream closes, it is not left running."""
    drafter = SlowDrafter(hang=30.0)
    ctx = _ctx(tmp_path, drafter, timeout=1.0)
    ctx.write_note(MSGS, "session end")
    assert drafter.observed_stop, "stop() was never passed through to the backend"


def test_note_timeout_zero_means_unbounded(tmp_path):
    """0 is documented as 'no ceiling' — a slow drafter must still be waited on."""
    ctx = _ctx(tmp_path, SlowDrafter(hang=0.6), timeout=0.0)
    note = ctx.write_note(MSGS, "session end")
    assert ctx.last_note_status == "drafted"
    assert "finished after all" in note


# ------------------------------------------------- escapable: off main thread
def test_drafter_never_runs_on_the_main_thread(tmp_path):
    """The precondition for Ctrl+C ever being delivered on Windows.

    If this regresses, the exit handoff silently becomes un-interruptible again
    and nothing else in the suite would notice.
    """
    drafter = SlowDrafter(hang=0.1)
    ctx = _ctx(tmp_path, drafter, timeout=5.0)
    ctx.write_note(MSGS, "session end")
    assert drafter.ran_on_main_thread is False


def test_ctrl_c_persists_the_mechanical_note_then_re_raises(tmp_path):
    """Ctrl+C must cost only the prose, never the checkpoint.

    The note's "Files touched" section is harness-known truth, not a model
    guess — throwing it away to save nothing is what used to happen. And the
    exception has to keep travelling: mid-run (compaction) a Ctrl+C means
    "interrupt this turn" and must reach the turn handler.

    `interrupt_main` is the faithful stand-in: on Windows a real Ctrl+C sets the
    same pending-signal flag from the console handler, which is exactly why it
    is only ever delivered to the MAIN thread and only between bytecodes.
    """
    ctx = _ctx(tmp_path, SlowDrafter(hang=20.0), timeout=30.0)  # deadline must not fire
    timer = threading.Timer(0.5, _thread.interrupt_main)
    timer.start()
    t0 = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            ctx.write_note(MSGS, "session end")
    finally:
        timer.cancel()
    assert time.monotonic() - t0 < 5.0, "interrupt was not delivered promptly"
    written = ctx.note_path.read_text(encoding="utf-8")
    assert "src/player.js" in written           # the part the harness knows
    assert "skipped by user" in written         # and it says why it is a stub


# ------------------------------------------------------------------ visible
def test_progress_reports_streamed_chars(tmp_path):
    """A rising count is the whole difference between working and wedged."""
    seen: list[int] = []
    ctx = _ctx(tmp_path, SlowDrafter(hang=30.0, stream="x" * 400), timeout=1.0)
    ctx.write_note(MSGS, "session end", on_progress=seen.append)
    assert seen == [400]


def test_partial_draft_is_kept_and_labelled(tmp_path):
    """Content that arrived before the deadline beats the mechanical stub —
    but the header must not call a truncated note a finished one."""
    class Partial:
        def chat(self, messages, tools=None, on_content=None,
                 on_thinking=None, stop=None):
            return ChatReply(content="## Task\n- half a note", cancelled=True)

    ctx = _ctx(tmp_path, Partial(), timeout=5.0)
    note = ctx.write_note(MSGS, "session end")
    assert "half a note" in note
    assert ctx.last_note_status == "partial"
    assert "partial" in ctx.note_path.read_text(encoding="utf-8")


def test_note_header_records_status_and_seconds(tmp_path):
    """The research log should say how the note was produced, not just that it
    was — a stub that reads like a finished note misleads the next session."""
    ctx = _ctx(tmp_path, SlowDrafter(hang=30.0), timeout=1.0)
    ctx.write_note(MSGS, "session end")
    header = ctx.note_path.read_text(encoding="utf-8").splitlines()[2]
    assert "session end" in header and "timed out in" in header


def test_drafter_failure_still_writes_a_note_saying_so(tmp_path):
    class Broken:
        def chat(self, messages, tools=None, on_content=None,
                 on_thinking=None, stop=None):
            raise RuntimeError("ollama is not running")

    ctx = _ctx(tmp_path, Broken(), timeout=5.0)
    note = ctx.write_note(MSGS, "session end")
    assert ctx.last_note_status == "errored"
    assert "errored" in note and "src/player.js" in note


def test_no_drafter_configured_is_reported_as_such(tmp_path):
    ctx = _ctx(tmp_path, None, timeout=5.0)
    note = ctx.write_note(MSGS, "session end")
    assert ctx.last_note_status == "no drafter"
    assert "src/player.js" in note


# ------------------------------------------------ the backend-level cancel
def _stream_backend(chunks):
    import json

    import httpx

    from duende.llm import OllamaBackend
    body = "".join(json.dumps(c) + "\n" for c in chunks)
    b = OllamaBackend("http://x", "m", 4096, 0.6, 0.95)
    b._client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body.encode()))
    )
    return b


def test_stop_ends_the_stream_and_keeps_what_arrived():
    """Cooperative, not a kill: partial content survives and says it was cut."""
    chunks = [{"message": {"content": f"piece{i} "}} for i in range(20)]
    chunks.append({"message": {"content": "end"}, "done": True})
    seen = []

    def on_content(piece):
        seen.append(piece)

    backend = _stream_backend(chunks)
    reply = backend.chat(
        [{"role": "user", "content": "x"}], on_content=on_content,
        stop=lambda: len(seen) >= 3,
    )
    assert reply.cancelled is True
    assert len(seen) == 3, f"stream ran on past the cancel: {len(seen)} chunks"
    assert reply.content.startswith("piece0")
    assert "end" not in reply.content


def test_no_stop_callback_streams_to_completion():
    """The default path must be untouched — stop is opt-in."""
    chunks = [{"message": {"content": "a"}}, {"message": {"content": "b"}, "done": True}]
    reply = _stream_backend(chunks).chat([{"role": "user", "content": "x"}])
    assert reply.cancelled is False
    assert reply.content == "ab"


# ------------------------------------------------------------- the UI wiring
def test_compaction_status_hooks_survive_a_full_cycle(tmp_path):
    """on_compact_start now owns a ticking line instead of a static string.

    Compaction runs mid-turn during long unattended work, so a crash in this
    chrome would take down a run that was otherwise fine — and none of the UI
    was covered before. Exercised in the real order the agent calls it.
    """
    from duende.cli import ConsoleUI
    ui = ConsoleUI(Config(workspace=tmp_path), interactive=False)
    ui.on_compact_start()
    try:
        for chars in (0, 400, 9000):
            ui.on_note_progress(chars)
        assert "2,250 tok" in ui._tool_last     # 9000 chars // 4
    finally:
        ui.on_compact(str(tmp_path / "note.md"), 0.81)
    assert ui._status is None, "the status line was left running"


def test_agent_routes_progress_to_the_ui_when_it_offers_the_hook(tmp_path):
    """Optional hook, resolved by getattr — a UI without it must still work."""
    from duende.agent import Agent

    class Bare:                       # no on_note_progress at all
        pass

    class Rich:
        def on_note_progress(self, chars): ...

    cfg = Config(workspace=tmp_path)
    assert Agent(cfg, None, Bare())._note_progress is None
    assert Agent(cfg, None, Rich())._note_progress is not None
