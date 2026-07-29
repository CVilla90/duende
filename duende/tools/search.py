"""Content search tool: pure-Python regex walk.

No ripgrep dependency in Phase 1 — workspaces this agent targets are small,
and zero external binaries keeps the install trivial. Skips junk dirs and
binary-looking files; caps hits so results stay context-friendly.
"""

from __future__ import annotations

import fnmatch
import re

from ..config import Config
from . import ToolDef, ToolError, register
from .fs import JUNK_DIRS, jail

MAX_HITS = 60
MAX_LINE = 250


def _search(cfg: Config, pattern: str, path: str = ".", glob: str = "") -> str:
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise ToolError(f"Invalid regex '{pattern}': {e}") from e
    root = jail(cfg, path)
    if not root.exists():
        raise ToolError(f"Path not found: {path}")

    hits: list[str] = []
    files_scanned = 0
    targets = [root] if root.is_file() else sorted(root.rglob("*"))
    for f in targets:
        if not f.is_file():
            continue
        if any(part in JUNK_DIRS for part in f.parts):
            continue
        if glob and not fnmatch.fnmatch(f.name, glob):
            continue
        try:
            raw = f.read_bytes()
            if b"\x00" in raw[:1024]:
                continue  # binary
            text = raw.decode("utf-8", errors="replace")
        except OSError:
            continue
        files_scanned += 1
        rel = f.relative_to(cfg.workspace)
        for i, line in enumerate(text.splitlines(), start=1):
            if rx.search(line):
                hits.append(f"{rel}:{i}: {line.strip()[:MAX_LINE]}")
                if len(hits) >= MAX_HITS:
                    hits.append(f"... capped at {MAX_HITS} hits — narrow the pattern or glob")
                    return "\n".join(hits)
    if not hits:
        return f"No matches for /{pattern}/ ({files_scanned} files scanned)."
    return "\n".join(hits)


register(ToolDef(
    name="search",
    description=(
        "Regex-search file contents under a workspace path. Returns "
        "'file:line: text' hits. Optional glob filters by file name, e.g. '*.py'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Python regex to find"},
            "path": {"type": "string", "description": "Directory or file to search (default '.')"},
            "glob": {"type": "string", "description": "Filename filter like '*.py' (optional)"},
        },
        "required": ["pattern"],
    },
    func=_search,
))
