"""Session trace: an append-only JSONL flight recorder.

Every turn, step, tool call, nudge, and compaction lands in
`.duende/trace/<session>.jsonl` the moment it happens. The REPL never reads
it back — it exists for whoever SUPERVISES the agent: a human tailing the
file, a post-mortem after an abort (which tool looped? what actually
failed?), or a second agent re-harnessing this one from outside. Without it
the only live telemetry is file mtimes and guesswork (learned supervising
the 2026-07-19 website run).

Telemetry must never kill the patient: every write is best-effort,
open-append-close per record so a crash mid-turn loses nothing.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Any


def args_digest(name: str, args: dict[str, Any]) -> str:
    """The one field of a call worth grepping for, capped."""
    if name == "run_command":
        return str(args.get("command") or "")[:300]
    if name == "use_skill":
        return str(args.get("name") or "")[:100]
    if "path" in args:
        return str(args.get("path") or "")[:200]
    return str(args)[:200]


class Tracer:
    def __init__(self, workspace: Path, session_id: str):
        self.path = workspace / ".duende" / "trace" / f"{session_id}.jsonl"

    def emit(self, kind: str, **fields: Any) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "t": _dt.datetime.now().strftime("%H:%M:%S"),
                "kind": kind,
                **fields,
            }
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        except Exception:
            pass
