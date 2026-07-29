"""/terminal-setup — map Shift+Enter to a usable sequence in Windows Terminal.

Terminals send the same byte for Enter and Shift+Enter, so true Shift+Enter
needs the terminal's help: we add a Windows Terminal action that makes
Shift+Enter send ESC+CR, which the REPL already binds (Alt+Enter) to
"insert newline". Reversible: a .duende-backup copy is written next to
settings.json before any change.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from rich.console import Console

# ESC + CR, built with chr() so no escaping layer can mangle it.
ESC_CR = chr(27) + chr(13)

SHIFT_ENTER_ACTION = {
    "command": {"action": "sendInput", "input": ESC_CR},
    "keys": "shift+enter",
}

MANUAL_SNIPPET = """\
Add this to the "actions" array of your terminal's settings (JSON):
  { "command": { "action": "sendInput", "input": "\\u001b\\r" }, "keys": "shift+enter" }
(Windows Terminal: Ctrl+Shift+, opens settings.json)"""


def _candidates() -> list[Path]:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    return [
        local / "Packages/Microsoft.WindowsTerminal_8wekyb3d8bbwe/LocalState/settings.json",
        local / "Packages/Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe/LocalState/settings.json",
        local / "Microsoft/Windows Terminal/settings.json",
    ]


def terminal_setup(console: Console) -> None:
    targets = [p for p in _candidates() if p.is_file()]
    if not targets:
        console.print("[yellow]No Windows Terminal settings.json found.[/yellow]")
        console.print(MANUAL_SNIPPET)
        return

    for path in targets:
        raw = path.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # WT settings may carry // comments; don't risk mangling them.
            console.print(
                f"[yellow]{path} contains comments/non-strict JSON — "
                "not editing it automatically.[/yellow]"
            )
            console.print(MANUAL_SNIPPET)
            continue

        actions = data.setdefault("actions", [])
        if any(a.get("keys") == "shift+enter" for a in actions if isinstance(a, dict)):
            console.print(f"[green]shift+enter already configured in {path.name}.[/green]")
            continue

        shutil.copy2(path, path.with_suffix(".json.duende-backup"))
        actions.append(SHIFT_ENTER_ACTION)
        path.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
        console.print(
            f"[green]Shift+Enter → newline configured![/green] "
            f"[dim]({path}; backup: settings.json.duende-backup)[/dim]"
        )
        console.print("[dim]Takes effect in new Windows Terminal tabs.[/dim]")
