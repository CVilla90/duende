"""Pre-mutation snapshots: the undo an autonomous agent cannot ask for.

Live failure, 2026-07-21: the agent decided (wrongly) that valid JSX was a
syntax error and started rewriting working components. Two files in, the code
was crashing at runtime and there was no way back — the project had no git and
the harness kept no copies. Only an out-of-band backup saved it.

So: before the FIRST modification of any file in a run, copy the original bytes
to `.duende/snapshots/<session>/`, mirroring the workspace layout, and append a
line to that session's MANIFEST. Later edits to the same file are ignored — the
snapshot holds the state as it was *before the agent touched anything*, which is
the state a human actually wants back.

Cheap (one copy per file per run), silent (never raises — a failed snapshot must
not kill a turn), and skipped for `.duende/` bookkeeping so PLAN.md checkbox
churn doesn't fill the disk.
"""

from __future__ import annotations

import datetime as _dt
import shutil
from pathlib import Path

from .config import Config

#: One snapshot directory per process, so a run's originals stay together.
SESSION = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")

#: Files already snapshotted this process (absolute paths).
_taken: set[Path] = set()

#: Don't copy anything enormous — snapshots are for source, not build output.
MAX_BYTES = 2_000_000


def snapshot_dir(cfg: Config) -> Path:
    return cfg.workspace / ".duende" / "snapshots" / SESSION


def _is_internal(cfg: Config, p: Path) -> bool:
    """`.duende/` is the agent's own scratch space — not user work."""
    try:
        rel = p.relative_to(cfg.workspace)
    except ValueError:
        return True  # outside the workspace: not ours to snapshot
    return rel.parts and rel.parts[0] == ".duende"


def snapshot(cfg: Config, p: Path) -> None:
    """Preserve the original bytes of `p`, once per run. Never raises."""
    try:
        p = p.resolve()
        if p in _taken or _is_internal(cfg, p):
            return
        _taken.add(p)  # mark first: a failed copy must not retry every edit

        if not p.is_file():
            _record(cfg, "CREATED", p)  # new file: restoring means deleting it
            return
        if p.stat().st_size > MAX_BYTES:
            _record(cfg, "SKIPPED-LARGE", p)
            return

        dest = snapshot_dir(cfg) / p.relative_to(cfg.workspace)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
        _record(cfg, "SAVED", p)
    except (OSError, ValueError):
        pass  # an undo we failed to take must never break the run


def _record(cfg: Config, kind: str, p: Path) -> None:
    try:
        d = snapshot_dir(cfg)
        d.mkdir(parents=True, exist_ok=True)
        rel = p.relative_to(cfg.workspace).as_posix()
        stamp = _dt.datetime.now().strftime("%H:%M:%S")
        with (d / "MANIFEST.txt").open("a", encoding="utf-8") as f:
            f.write(f"{stamp}  {kind:<14} {rel}\n")
    except (OSError, ValueError):
        pass


def touched_files() -> set[Path]:
    """Every workspace file the agent has modified this run.

    The snapshot memo doubles as the run's change set — `checkpoints.py` uses it
    to know which files a mid-run restore point needs to carry.
    """
    return set(_taken)


def reset_for_tests() -> None:
    """Clear per-process memo (tests reuse one interpreter)."""
    _taken.clear()
