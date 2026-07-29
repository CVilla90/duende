"""Detect reading in circles — the drought that is not a drought.

Observed live, twice in a row (T19 runs 11 and 12, 2026-07-26). Run 12's entire
life was nine tool calls, every one of them a read:

    use_skill, read PLAN.md, read PROMPT.md, read game.js, read game.js,
    read player.js, read game.js, read PLAN.md, read world.js

Fifteen minutes, zero edits, zero commands, and its analysis was CORRECT the
whole time — it had found the real bug by the third read and kept re-reading
instead of testing it.

No existing rail can see this:
  * `_no_action_nudge` counts consecutive replies with NO tool call, and resets
    the moment any tool runs. A read is a tool, so reading resets it forever.
  * the loop detector only watches `run_command`, and no command ran.
  * `_verification_nudge` fires on unverified EDITS, and nothing was edited.
  * `_unfinished_plan_nudge` fires at turn end — it did fire, twice, and each
    time the agent answered it with more reading.

Every rail is looking for something wrong in a REPLY. Nothing was wrong with any
single reply; the shape only exists across a dozen of them.

The discriminating signal is not the read COUNT — opening eight files at the
start of a task is ordinary onboarding. It is **re-reading a file you already
read this turn**: the second look means the first did not settle the question,
and a third means reading is not the instrument that will settle it. So the rail
requires both volume and a repeat, which keeps it silent during honest
orientation and loud during a loop.

Resets on any mutation or command, because either one means the agent has
started testing something instead of staring at it.
"""

from __future__ import annotations

#: Tools that change the world or interrogate it. Any of these = not paralysis.
ACTING_TOOLS = frozenset({"write_file", "edit_file", "run_command"})

#: Read-only calls tolerated before the rail can fire at all.
THRESHOLD = 8


class ParalysisTracker:
    """Counts read-only tool calls since the last acting tool."""

    def __init__(self, threshold: int = THRESHOLD, max_fires: int = 3) -> None:
        self.threshold = threshold
        self.fires_left = max_fires
        self._reads: list[str] = []

    def record(self, tool: str, target: str) -> list[str] | None:
        """Register a tool call. Returns the read history if this trips the rail.

        `target` is whatever identifies what was read (a path, a query); it only
        has to be stable enough that reading the same thing twice looks the same.
        """
        if tool in ACTING_TOOLS:
            self._reads.clear()          # something was actually tried
            return None

        self._reads.append(target or tool)
        if len(self._reads) < self.threshold or self.fires_left <= 0:
            return None
        if len(set(self._reads)) == len(self._reads):
            return None                  # all distinct: orientation, not a loop
        self.fires_left -= 1
        history = list(self._reads)
        self._reads.clear()              # start a fresh window after firing
        return history


def nudge_text(history: list[str]) -> str:
    repeats = sorted({t for t in history if history.count(t) > 1})
    return (
        f"[harness] That is {len(history)} tool calls in a row without changing "
        "a single file or running a single command"
        + (f", and you have now read {', '.join(repeats)} more than once" if repeats else "")
        + ". Re-reading a file cannot tell you anything the first read did not — "
        "if the answer were in there, you would already have it. Whatever you "
        "currently believe, the next call must TEST it: make the smallest edit, "
        "or run the smallest command, that would show you are WRONG. If you are "
        "confident, make the change and measure the result. Reading more is the "
        "one action guaranteed to teach you nothing new."
    )
