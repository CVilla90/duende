"""Filesystem tools: read_file, write_file, edit_file, list_dir.

All paths resolve inside the workspace (path jail). read_file returns
numbered lines because exact-match editing works dramatically better when the
model can see real line content; the number prefix is stripped by instruction
in the system prompt.
"""

from __future__ import annotations

from pathlib import Path

from ..config import Config
from ..snapshots import snapshot
from . import ToolDef, ToolError, register

JUNK_DIRS = {
    ".git", "node_modules", "venv", ".venv", "__pycache__", ".next",
    "dist", "build", ".duende", ".idea", ".vscode",
}


def jail(cfg: Config, path: str) -> Path:
    resolved = (cfg.workspace / path).resolve()
    if resolved != cfg.workspace and cfg.workspace not in resolved.parents:
        raise ToolError(
            f"Path '{path}' escapes the workspace ({cfg.workspace}). "
            "Use a relative path inside the workspace."
        )
    return resolved


def _read_file(cfg: Config, path: str, offset: int = 1, limit: int = 400) -> str:
    p = jail(cfg, path)
    if not p.is_file():
        siblings = ", ".join(x.name for x in p.parent.glob("*")) if p.parent.is_dir() else ""
        raise ToolError(
            f"File not found: {path}."
            + (f" Entries in {p.parent.name or '.'}: {siblings[:300]}" if siblings else "")
        )
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        raise ToolError(f"Cannot read {path}: {e}") from e
    if offset < 1:
        offset = 1
    window = lines[offset - 1 : offset - 1 + limit]
    if not window:
        return f"(file has {len(lines)} lines; offset {offset} is past the end)"
    body = "\n".join(f"{i}\t{line}" for i, line in enumerate(window, start=offset))
    if offset - 1 + limit < len(lines):
        body += f"\n... ({len(lines) - (offset - 1 + limit)} more lines; call again with offset={offset + limit})"
    return body


def _read_raw(p: Path) -> str:
    """Read WITHOUT newline translation, so we can see the real line endings."""
    with p.open("r", encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def _dominant_newline(raw: str) -> str:
    crlf = raw.count("\r\n")
    lf = raw.count("\n") - crlf
    return "\r\n" if crlf > lf else "\n"


def _write_keeping_newlines(p: Path, content: str, newline: str) -> None:
    """Write `content` using `newline`, with translation disabled.

    Python's text mode defaults to newline=None, which rewrites every "\\n" as
    os.linesep — on Windows that silently converted every LF file the agent
    touched into CRLF, so a one-line change produced a diff touching EVERY line
    (seen live 2026-07-24 on a real PR). Line endings are the file's property,
    not the platform's: preserve what the file already used.
    """
    body = content.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)
    with p.open("w", encoding="utf-8", newline="") as f:
        f.write(body)


def _write_file(cfg: Config, path: str, content: str) -> str:
    p = jail(cfg, path)
    # Match the file's existing convention; brand-new files get LF.
    newline = _dominant_newline(_read_raw(p)) if p.is_file() else "\n"
    snapshot(cfg, p)
    p.parent.mkdir(parents=True, exist_ok=True)
    _write_keeping_newlines(p, content, newline)
    return f"Wrote {len(content)} chars to {path} ({len(content.splitlines())} lines)."


def _near_miss(text: str, old_string: str) -> str:
    """Show the file's REAL bytes where the edit nearly matched.

    "Copy it exactly" is useless advice on its own: the model already believes it
    did. Live on 2026-07-24 an agent burned two edits and four investigative
    commands (Format-Hex twice) on a README whose only difference was an em-dash
    it could not reproduce. So when the anchor's first line is locatable, quote
    the actual line back verbatim — the model can then see the exact characters
    instead of guessing at them.
    """
    first = next((ln.strip() for ln in old_string.splitlines() if ln.strip()), "")
    if len(first) < 6:
        return ""
    lines = text.splitlines()
    # Longest leading fragment of the anchor line that still occurs in the file.
    for size in range(min(len(first), 40), 5, -1):
        frag = first[:size]
        hits = [i for i, ln in enumerate(lines) if frag in ln]
        if not hits:
            continue
        if len(hits) > 3:
            return (
                f" Your anchor's opening ({frag!r}) matches {len(hits)} lines — "
                "include more surrounding context to make it unique."
            )
        out = []
        for i in hits:
            window = lines[i : i + max(1, len(old_string.splitlines()))]
            out.append("\n".join(window))
        joined = "\n---\n".join(out)[:700]
        return (
            "\n\nThe file ACTUALLY contains this at the closest match — copy it "
            f"character-for-character (watch for non-ASCII dashes/quotes and "
            f"trailing spaces):\n{joined}"
        )
    return (
        " Nothing in the file resembles your anchor's first line — re-read the "
        "file (read_file) before editing, or use write_file to replace it whole."
    )


def _edit_file(
    cfg: Config,
    path: str,
    old_string: str,
    new_string: str,
    replace_all: bool = False,
) -> str:
    p = jail(cfg, path)
    if not p.is_file():
        raise ToolError(f"File not found: {path}. Use write_file to create new files.")
    # Read raw so the file's real line endings survive the round trip, but match
    # against a \n-normalized copy (read_file shows the model \n).
    raw = _read_raw(p)
    newline = _dominant_newline(raw)
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    count = text.count(old_string)
    if count == 0:
        raise ToolError(
            f"old_string not found in {path}. Copy it EXACTLY from read_file "
            "output (without the line-number prefix, tabs/spaces preserved)."
            + _near_miss(text, old_string)
        )
    if count > 1 and not replace_all:
        raise ToolError(
            f"old_string appears {count} times in {path}. Add surrounding lines "
            "to make it unique, or pass replace_all=true."
        )
    snapshot(cfg, p)  # only once the edit is certain to land
    _write_keeping_newlines(p, text.replace(old_string, new_string), newline)
    n = count if replace_all else 1
    return f"Replaced {n} occurrence(s) in {path}."


def _list_dir(cfg: Config, path: str = ".") -> str:
    p = jail(cfg, path)
    if not p.is_dir():
        raise ToolError(f"Not a directory: {path}")
    rows = []
    entries = sorted(p.iterdir(), key=lambda e: (e.is_file(), e.name.lower()))
    for e in entries[:200]:
        if e.name in JUNK_DIRS:
            rows.append(f"{e.name}/  (skipped)")
        elif e.is_dir():
            rows.append(f"{e.name}/")
        else:
            rows.append(f"{e.name}  ({e.stat().st_size:,} bytes)")
    if len(entries) > 200:
        rows.append(f"... and {len(entries) - 200} more entries")
    return "\n".join(rows) if rows else "(empty directory)"


register(ToolDef(
    name="read_file",
    description=(
        "Read a text file from the workspace. Returns numbered lines. "
        "Large files are windowed: pass offset (1-based line) and limit."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Workspace-relative file path"},
            "offset": {"type": "integer", "description": "1-based first line (default 1)"},
            "limit": {"type": "integer", "description": "Max lines to return (default 400)"},
        },
        "required": ["path"],
    },
    func=_read_file,
))

register(ToolDef(
    name="write_file",
    description="Create or fully overwrite a file in the workspace with the given content.",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Workspace-relative file path"},
            "content": {"type": "string", "description": "Complete file content"},
        },
        "required": ["path", "content"],
    },
    func=_write_file,
))

register(ToolDef(
    name="edit_file",
    description=(
        "Replace an exact string in an existing file. old_string must match the "
        "file content exactly (copy from read_file output, strip the line-number "
        "prefix) and must be unique unless replace_all is true."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Workspace-relative file path"},
            "old_string": {"type": "string", "description": "Exact text to replace"},
            "new_string": {"type": "string", "description": "Replacement text"},
            "replace_all": {"type": "boolean", "description": "Replace every occurrence (default false)"},
        },
        "required": ["path", "old_string", "new_string"],
    },
    func=_edit_file,
))

register(ToolDef(
    name="list_dir",
    description="List entries of a workspace directory with sizes.",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Workspace-relative directory (default '.')"},
        },
        "required": [],
    },
    func=_list_dir,
))
