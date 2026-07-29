"""Wait tool: a safe, interruptible pause the agent can schedule around.

Why a dedicated tool instead of `Start-Sleep` through run_command: run_command
has a 60s deadline and tree-kills anything slower (see shell.py), so a naive
"wait 5 minutes then merge" would be KILLED at 60s. A real pause the agent can
plan on — "give CI a few minutes, then squash-merge the PR" — has to live
outside that deadline.

Three properties make it safe:
- It streams a heartbeat (wants_progress) so a long wait never looks like a
  freeze — the same no-dead-air rule the rest of the harness follows.
- It is INTERRUPTIBLE: the pause is a loop of 1s sleeps, so Ctrl+C during a wait
  raises KeyboardInterrupt (a BaseException the agent's `except Exception` does
  NOT swallow) and cleanly aborts the turn. That is the human's stop button.
- It never acts on anything — no permission gate needed. The dangerous step is
  whatever the agent does AFTER the wait (e.g. `gh pr merge`), which keeps its
  own prompt.
"""

from __future__ import annotations

import time

from ..config import Config
from . import ToolDef, ToolError, register

# Ceiling: a local agent that sleeps longer than this is wedged, not waiting.
# (Also note: past Ollama keep_alive — 15m — the model unloads and the next call
# pays a cold reload; that is survivable, just slow.)
_MAX_WAIT = 3600
_HEARTBEAT = 15  # seconds between progress lines


def _fmt(seconds: int) -> str:
    m, s = divmod(int(seconds), 60)
    if m and s:
        return f"{m}m{s:02d}s"
    if m:
        return f"{m}m"
    return f"{s}s"


def _wait(cfg: Config, seconds, reason: str = "", _progress=None) -> str:
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        raise ToolError("`seconds` must be an integer number of seconds (e.g. 300 for 5 minutes).")
    if total <= 0:
        raise ToolError("`seconds` must be a positive number of seconds.")
    if total > _MAX_WAIT:
        raise ToolError(
            f"Refusing to wait {total}s — the ceiling is {_MAX_WAIT}s ({_fmt(_MAX_WAIT)}). "
            "For a longer delay, tell the user and let them decide, rather than "
            "blocking the agent for that long."
        )

    label = f" ({reason})" if reason else ""
    start = time.monotonic()
    deadline = start + total
    next_beat = start  # emit the first heartbeat immediately
    while True:
        now = time.monotonic()
        remaining = deadline - now
        if remaining <= 0:
            break
        if _progress and now >= next_beat:
            elapsed = int(now - start)
            _progress(
                f"waiting{label} — {_fmt(elapsed)} / {_fmt(total)} elapsed, "
                f"{_fmt(int(remaining) + 1)} left"
            )
            next_beat = now + _HEARTBEAT
        time.sleep(min(1.0, remaining))  # 1s granularity keeps Ctrl+C responsive

    return f"Waited {_fmt(total)}{label}. The pause is over — proceed with the next step now."


register(ToolDef(
    name="wait",
    description=(
        "Pause for a fixed number of seconds, then continue — a timer for "
        "deferring a follow-up action. Use it when the user asks you to wait "
        "before doing something (e.g. \"wait 5 minutes, then merge the PR\": call "
        "wait with seconds=300, then run the merge). Blocks until the time is up, "
        "streaming a countdown so it is clearly working, then returns so you take "
        "the next step in the SAME turn. Do NOT use Start-Sleep in run_command for "
        "this — that is killed at the 60s command timeout. Ceiling: 3600s (1 hour)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "seconds": {"type": "integer", "description": "How long to pause, in seconds (300 = 5 minutes). Max 3600."},
            "reason": {"type": "string", "description": "Optional short note on what you are waiting for (shown in the countdown)."},
        },
        "required": ["seconds"],
    },
    func=_wait,
    wants_progress=True,
))
