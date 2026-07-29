"""Paste a screenshot into the REPL.

A terminal paste can only ever deliver TEXT — the clipboard's image never
reaches a terminal app through Ctrl+V. So instead of intercepting paste, we read
the image OUT of the OS clipboard ourselves, save it to `.duende/pastes/`, and
drop the file PATH into the input buffer (a `[img <path>]` token). When the turn
is sent, `attach_images` turns those tokens back into base64 PNGs on the user
message — Ollama's native /api/chat `images` field — which the vision-capable
brain reads (qwen3.6:35b advertises the `vision` capability).

Windows-only for now, and deliberately dependency-free: `Get-Clipboard -Format
Image` under Windows PowerShell 5.1 (STA by default, which the clipboard API
needs) — the same 'shell out to PowerShell' pattern the rest of the harness uses.
"""

from __future__ import annotations

import base64
import datetime as _dt
import re
import subprocess
from pathlib import Path

# The marker the REPL writes into the buffer and the agent parses back out, e.g.
#   what's wrong with this build? [img .duende/pastes/20260723-143050-123.png]
IMG_TOKEN = re.compile(r"\[img\s+([^\]]+?)\s*\]")

# Saves the clipboard image (if any) to __PATH__ as PNG; exit 2 = no image.
# __PATH__ is substituted, not str.format()'d, to sidestep PowerShell's braces.
_PS_SAVE = r"""
Add-Type -AssemblyName System.Drawing
$img = Get-Clipboard -Format Image
if ($null -eq $img) { exit 2 }
$img.Save('__PATH__', [System.Drawing.Imaging.ImageFormat]::Png)
"""


def grab_to_file(workspace: Path) -> Path | None:
    """Save the current clipboard image to `.duende/pastes/<stamp>.png`.

    Returns the path, or None if the clipboard holds no image — or on ANY
    failure (a missing screenshot must never crash the prompt).
    """
    try:
        pastes = workspace / ".duende" / "pastes"
        pastes.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        path = pastes / f"{stamp}.png"
        script = _PS_SAVE.replace("__PATH__", str(path).replace("'", "''"))
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", script],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
        )
        if proc.returncode == 0 and path.is_file() and path.stat().st_size > 0:
            return path
        return None
    except Exception:
        return None


def attach_images(user_input: str, workspace: Path) -> tuple[str, list[str]]:
    """Pull `[img <path>]` tokens out of a user line.

    Returns (text_shown_to_the_model, [base64 PNG, ...]). A token whose file we
    can't read is LEFT as literal text, so the user can see which path failed
    instead of the image silently vanishing. Relative paths resolve against the
    workspace.
    """
    b64: list[str] = []

    def _sub(match: re.Match) -> str:
        raw = match.group(1).strip().strip('"').strip("'")
        p = Path(raw)
        if not p.is_absolute():
            p = workspace / p
        try:
            data = p.read_bytes()
        except OSError:
            return match.group(0)  # unreadable → leave the token visible
        b64.append(base64.b64encode(data).decode("ascii"))
        return f"[image #{len(b64)}: {p.name}]"

    return IMG_TOKEN.sub(_sub, user_input), b64
