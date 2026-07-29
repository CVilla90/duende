"""Mid-run checkpoints: a way back to a state that WORKED.

`snapshots.py` preserves each file as it was before the agent's first edit — the
state at run START. That is the right undo for "the agent started wrecking
things", and it was built for exactly that failure. It is the wrong undo for the
opposite one:

Live failure, 2026-07-25 (T19 run 9). The agent reached the best state the
project had ever had — 9 of 11 acceptance gates, a game that visibly worked — at
roughly step 17. It kept going, rewrote the renderer to use `MergeMeshes`, never
ran the rewrite, and the run ended with a blank screen. The only restore point
was the run's own start, which was the BROKEN state it had been launched to fix.
Rolling back meant throwing away the fix that had made it work. That 9/11 state
had to be reconstructed by hand, from a snapshot plus a one-line diff, by a
human reading the trace.

So: a long-horizon run needs restore points at its GOOD moments, not only at its
first. The harness cannot judge "good" — it has no idea what the project means.
But the agent already publishes its own judgement, in a file the harness already
parses: when it moves a `.duende/PLAN.md` checkbox from `[ ]` to `[x]`, it is
asserting that a unit of work is complete. That assertion is checked elsewhere
(`_plan_truth_nudge` tests ticked items against the disk, `_goalpost_nudge`
refuses items reworded down to match the result), so it is not a free claim.

That makes it a good enough trigger, and it is completely project-agnostic: any
workspace with a plan gets checkpoints, whatever it is building.

Cheap (copies only files the agent has actually touched this run), silent (never
raises — a failed checkpoint must not kill a turn), and additive: checkpoints
never replace snapshots, they sit beside them.
"""

from __future__ import annotations

import datetime as _dt
import re
import shutil
from pathlib import Path

from .config import Config
from .snapshots import SESSION, MAX_BYTES, touched_files

#: Checkpoints taken this process, in order: (dir_name, label).
_taken: list[tuple[str, str]] = []

#: Don't let a pathological plan (a tick per turn) fill the disk.
MAX_CHECKPOINTS = 25


def checkpoint_root(cfg: Config) -> Path:
    return cfg.workspace / ".duende" / "checkpoints" / SESSION


def _slug(label: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    return (s[:limit].rstrip("-") or "item")


def checkpoint(cfg: Config, label: str) -> Path | None:
    """Copy the CURRENT bytes of every file touched this run. Never raises.

    Returns the checkpoint directory, or None if nothing was taken.
    """
    try:
        if len(_taken) >= MAX_CHECKPOINTS:
            return None
        files = [p for p in touched_files() if p.is_file()]
        # The plan itself lives under .duende/ and so is excluded from
        # snapshots by design; here it is the label's own context and worth
        # keeping, so a restored tree explains what it was restoring TO.
        plan = cfg.workspace / ".duende" / "PLAN.md"
        if plan.is_file():
            files.append(plan)
        if not files:
            return None

        name = f"{len(_taken) + 1:02d}_{_slug(label)}"
        dest_root = checkpoint_root(cfg) / name
        saved = 0
        for p in files:
            try:
                if p.stat().st_size > MAX_BYTES:
                    continue
                rel = p.relative_to(cfg.workspace)
            except (OSError, ValueError):
                continue
            dest = dest_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(p, dest)
                saved += 1
            except OSError:
                continue
        if not saved:
            return None

        _taken.append((name, label))
        _record(cfg, name, label, saved)
        return dest_root
    except (OSError, ValueError):
        return None


def _record(cfg: Config, name: str, label: str, count: int) -> None:
    try:
        root = checkpoint_root(cfg)
        root.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with (root / "MANIFEST.txt").open("a", encoding="utf-8") as f:
            f.write(f"{stamp}  {name}  ({count} files)  ticked: {label}\n")
    except OSError:
        pass


def list_checkpoints(cfg: Config) -> list[tuple[str, str]]:
    """(dir_name, label) for checkpoints taken this process."""
    return list(_taken)


def restore(cfg: Config, name: str) -> int:
    """Copy a checkpoint's files back over the workspace. Returns file count.

    Deliberately NOT exposed to the agent as a tool: an agent that can silently
    rewind is an agent that can hide a bad turn. This is for the human
    supervising the run.
    """
    src_root = checkpoint_root(cfg) / name
    if not src_root.is_dir():
        raise FileNotFoundError(f"no such checkpoint: {src_root}")
    n = 0
    for src in src_root.rglob("*"):
        if not src.is_file() or src.name == "MANIFEST.txt":
            continue
        dest = cfg.workspace / src.relative_to(src_root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        n += 1
    return n


def reset_for_tests() -> None:
    _taken.clear()
