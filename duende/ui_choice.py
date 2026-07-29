"""Single-keypress vertical option menu (Claude-Code-style), on prompt_toolkit.

choose() renders a pointer-list of options; ↑/↓ move, digits 1-9 and hotkeys
select INSTANTLY (no Enter needed), Enter takes the highlighted row, Esc backs
out (returns None). Shift+Tab fires an optional callback (the REPL uses it to
toggle auto/manual permission mode without leaving the menu).
"""

from __future__ import annotations

from typing import Callable

from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout
from prompt_toolkit.layout.containers import HSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl


def choose(
    title: str,
    options: list[str],
    hotkeys: dict[str, int] | None = None,
    footer: str = "",
    on_shift_tab: Callable[[], str] | None = None,
    danger: bool = False,
) -> int | None:
    """Returns the selected option index, or None if the user backed out."""
    selected = 0
    dynamic_footer = [footer]

    def render():
        color = "ansired" if danger else "ansiyellow"
        rows: list[tuple[str, str]] = [(f"bold {color}", title + "\n")]
        for i, opt in enumerate(options):
            if i == selected:
                rows.append(("bold ansicyan", f" ❯ {i + 1}. {opt}\n"))
            else:
                rows.append(("", f"   {i + 1}. {opt}\n"))
        if dynamic_footer[0]:
            rows.append(("ansibrightblack", dynamic_footer[0] + "\n"))
        return rows

    kb = KeyBindings()

    @kb.add("up")
    def _up(event):
        nonlocal selected
        selected = (selected - 1) % len(options)

    @kb.add("down")
    def _down(event):
        nonlocal selected
        selected = (selected + 1) % len(options)

    @kb.add("enter")
    def _enter(event):
        event.app.exit(result=selected)

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _cancel(event):
        event.app.exit(result=None)

    for digit in range(1, min(len(options), 9) + 1):

        @kb.add(str(digit))
        def _pick(event, index=digit - 1):
            event.app.exit(result=index)

    for key, index in (hotkeys or {}).items():

        @kb.add(key)
        def _hot(event, index=index):
            event.app.exit(result=index)

    if on_shift_tab is not None:

        @kb.add("s-tab")
        def _toggle(event):
            dynamic_footer[0] = on_shift_tab()

    app: Application = Application(
        layout=Layout(HSplit([Window(FormattedTextControl(render), wrap_lines=True)])),
        key_bindings=kb,
        full_screen=False,
        mouse_support=False,
    )
    return app.run()
