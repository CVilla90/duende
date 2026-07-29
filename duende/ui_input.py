"""Interactive input editor for the REPL, built on prompt_toolkit.

Behavior (see README "Terminal controls"):
- Enter submits. Ctrl+J or Alt+Enter inserts a newline. Shift+Enter works too
  once /terminal-setup maps it (terminals can't distinguish Shift+Enter from
  Enter natively; Windows Terminal's Kitty-protocol support isn't stable yet).
- Multiline paste (tracebacks, logs) lands in the buffer as one block —
  embedded newlines do NOT submit.
- Arrows move the cursor inside the buffer; Up recalls history only from the
  first line. History persists in .duende/history.
"""

from __future__ import annotations

from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings

from .clipboard import grab_to_file
from .config import Config


def build_session(workspace: Path, cfg: Config) -> PromptSession:
    kb = KeyBindings()

    @kb.add("enter")
    def _submit(event):
        event.current_buffer.validate_and_handle()

    @kb.add("escape", "v")   # Alt+V — grab a screenshot from the clipboard
    def _paste_image(event):
        # Terminals can't paste an image; we read it from the clipboard and drop
        # the PATH in, which the agent expands back to the picture on send.
        path = grab_to_file(workspace)
        if path is None:
            event.app.output.bell()  # nothing on the clipboard (or it failed)
            return
        try:
            rel = path.relative_to(workspace)
        except ValueError:
            rel = path
        event.current_buffer.insert_text(f"[img {rel}] ")

    @kb.add("c-j")            # Ctrl+J — a real LF, distinct from Enter's CR
    @kb.add("escape", "enter")  # Alt+Enter; also what /terminal-setup maps Shift+Enter to
    def _newline(event):
        event.current_buffer.insert_text("\n")

    @kb.add("s-tab")           # Shift+Tab — flip auto/manual permission mode
    def _toggle_mode(event):
        cfg.permission_mode = "manual" if cfg.permission_mode == "auto" else "auto"
        event.app.invalidate()

    def message():
        mode_color = "ansigreen" if cfg.permission_mode == "auto" else "ansimagenta"
        return HTML(
            f"<b><ansiyellow>duende</ansiyellow> "
            f"<{mode_color}>[{cfg.permission_mode}]</{mode_color}>"
            f"<ansiyellow> ❯ </ansiyellow></b>"
        )

    history_dir = workspace / ".duende"
    history_dir.mkdir(exist_ok=True)

    return PromptSession(
        message=message,
        multiline=True,
        key_bindings=kb,
        history=FileHistory(str(history_dir / "history")),
        prompt_continuation=lambda width, line_number, is_soft_wrap: "      ┆ ",
        mouse_support=False,
        enable_open_in_editor=False,
    )
