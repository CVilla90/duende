"""CLI: interactive REPL + one-shot (-p) mode.

Rendering rules: thinking is HIDDEN behind an animated status line by default
(`/thinking show` streams it dim), tool chrome = cyan with per-tool icons,
errors = red, answer text = plain. One-shot mode is for scripted evals —
permissions auto-deny unless --yolo, and the final answer is the last thing
on stdout.
"""

from __future__ import annotations

import argparse
import atexit
import json
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from rich.console import Console
from rich.markup import escape

from . import __version__, reaper
from .agent import Agent, TurnResult
from .config import Config, PROFILES, load_config, persist_allowlist_token
from .context import ContextManager
from .llm import OllamaBackend
from .permissions import PermissionDecision, PermissionRequest, RISK_DANGER
from .terminal_setup import terminal_setup
from .trace import Tracer

console = Console(highlight=False, soft_wrap=True)

BANNER = r"""
     .-.
    (o o)   Duende v{version}{subtitle}
    | O \   brain: {model}   ctx: {ctx}   workspace: {ws}
     \   \  Enter=send · Ctrl+J=newline · Shift+Tab=auto/manual · /help
      `~~~'
"""

EDITING_FOOTER = """
Editing: Enter sends · Ctrl+J or Alt+Enter inserts a newline (Shift+Enter after
/terminal-setup) · arrows move around the buffer · Up on the first line recalls
history · multi-line pastes (tracebacks, logs) land as one block without sending."""

TOOL_ICONS = {
    "read_file": "📖", "write_file": "📝", "edit_file": "✏️ ",
    "list_dir": "📂", "search": "🔍", "run_command": "⚡", "wait": "⏳",
}


class ConsoleUI:
    """Streaming renderer, spinner, and permission prompts."""

    def __init__(self, cfg: Config, interactive: bool = True):
        self.cfg = cfg
        self.interactive = interactive
        self._mode: str | None = None      # None | thinking | content
        self._status = None                # rich Status while model works
        self._t0 = 0.0
        self._think_chars = 0
        # live tool status: ticker thread animates elapsed + last output line
        self._tool_label = ""
        self._tool_last = ""
        self._tool_t0 = 0.0
        self._ticker_stop: threading.Event | None = None
        # no-dead-air watchdog: revives a status line whenever the stream is
        # open but nothing visible has moved (e.g. the model silently
        # composing a big tool-call payload — 40s of dead air at 40 tok/s)
        self._last_activity = 0.0
        self._request_active = False
        self._req_seq = 0
        self._composing = False
        self._note_chars = 0                # note drafter progress, for compaction

    # ---------------------------------------------------------------- hooks
    def on_request_start(self) -> None:
        self._end_stream()
        self._t0 = time.monotonic()
        self._think_chars = 0
        self._last_activity = time.monotonic()
        self._request_active = True
        self._req_seq += 1
        if not self.cfg.show_thinking:
            self._status = console.status(
                "[yellow]✨ conjuring…[/yellow]", spinner="dots"
            )
            self._status.start()
        threading.Thread(
            target=self._watchdog, args=(self._req_seq,), daemon=True
        ).start()

    def _watchdog(self, seq: int) -> None:
        """No dead air: if the stream is open but nothing visible has moved
        for >1.5s (model composing a tool call, silent prompt-eval), revive a
        self-erasing status line so the terminal never looks wedged."""
        while self._request_active and seq == self._req_seq:
            time.sleep(0.4)
            if not self._request_active or seq != self._req_seq:
                return
            gap = time.monotonic() - self._last_activity
            elapsed = time.monotonic() - self._t0
            try:
                if gap > 1.5 and self._status is None:
                    self._composing = True
                    self._status = console.status(
                        f"[yellow]✨ composing…[/yellow] [dim]{elapsed:.0f}s[/dim]"
                    )
                    self._status.start()
                elif self._composing and self._status is not None:
                    self._status.update(
                        f"[yellow]✨ composing…[/yellow] [dim]{elapsed:.0f}s[/dim]"
                    )
            except Exception:
                return  # display torn down mid-update — watchdog's job is done

    def on_thinking(self, piece: str) -> None:
        self._last_activity = time.monotonic()
        if self.cfg.show_thinking:
            self._switch("thinking")
            console.print(piece, end="", style="dim", markup=False)
            return
        self._think_chars += len(piece)
        if self._status and not self._composing:
            elapsed = time.monotonic() - self._t0
            self._status.update(
                f"[yellow]✨ thinking… [/yellow][dim]~{self._think_chars // 4} tok "
                f"· {elapsed:.0f}s[/dim]"
            )

    def on_content(self, piece: str) -> None:
        self._last_activity = time.monotonic()
        self._stop_status()
        self._switch("content")
        console.print(piece, end="", markup=False)

    def on_tool_start(self, name: str, args: dict[str, Any]) -> None:
        self._request_active = False  # stream is done; the watchdog stands down
        self._stop_status()
        self._end_stream()
        brief = json.dumps(args, ensure_ascii=False)
        if len(brief) > 140:
            brief = brief[:140] + "…"
        icon = TOOL_ICONS.get(name, "⚒")
        console.print(f"[cyan]{icon} {name}[/cyan] [dim]{brief}[/dim]", markup=True)
        # Terminals must never play dead: an animated one-liner lives for the
        # whole tool call (self-erasing), ticking elapsed + last output line.
        self._tool_label = f"{icon} {name}"
        self._tool_last = ""
        self._tool_t0 = time.monotonic()
        self._start_tool_status()

    def _start_tool_status(self) -> None:
        self._status = console.status(f"[cyan]{self._tool_label}[/cyan] [dim]working…[/dim]")
        self._status.start()
        self._ticker_stop = threading.Event()
        threading.Thread(target=self._ticker, args=(self._ticker_stop,), daemon=True).start()

    def on_tool_progress(self, line: str) -> None:
        if line.strip():
            self._tool_last = line.strip()[-120:]

    def _ticker(self, stop: threading.Event) -> None:
        while not stop.wait(0.5):
            status = self._status
            if status is None:
                return
            elapsed = time.monotonic() - self._tool_t0
            tail = f" · {escape(self._tool_last)}" if self._tool_last else ""
            try:
                status.update(
                    f"[cyan]{self._tool_label}[/cyan] [dim]{elapsed:.0f}s{tail}[/dim]"
                )
            except Exception:
                return  # status torn down mid-update — ticker's job is done

    def on_tool_result(self, name: str, result: str, ok: bool) -> None:
        self._stop_status()
        self._end_stream()
        first = result.strip().splitlines()[0][:160] if result.strip() else ""
        lines = len(result.splitlines())
        style = "dim" if ok else "red"
        tail = f" (+{lines - 1} lines)" if lines > 1 else ""
        console.print(f"  [{style}]{'↳' if ok else '✗'} {first}{tail}[/{style}]")

    def ask_permission(self, req: PermissionRequest) -> PermissionDecision:
        self._stop_status()
        self._end_stream()
        if not self.interactive:
            console.print(f"[yellow]one-shot mode: auto-denied → {req.action}[/yellow]")
            return PermissionDecision(False)

        # BEL: flash the terminal tab — a menu blocks EVERYTHING until a
        # keypress, and an unattended one parked a session 16 min (seen live).
        print("\a", end="", flush=True)

        from .ui_choice import choose  # deferred: prompt_toolkit only in REPL

        token = req.command_token
        options = ["Yes, run it once"]
        idx_session = idx_persist = None
        if token:
            idx_session = len(options)
            options.append(f'Yes — allow "{token}" for this session')
            idx_persist = len(options)
            options.append(f'Yes — always allow "{token}" (saves to duende.toml)')
        idx_no = len(options)
        options.append("No — and tell Duende what to do differently")

        hotkeys = {"y": 0, "n": idx_no}
        if idx_session is not None:
            hotkeys["a"] = idx_session

        def toggle_mode() -> str:
            self.cfg.permission_mode = (
                "manual" if self.cfg.permission_mode == "auto" else "auto"
            )
            return f"permission mode → {self.cfg.permission_mode}"

        choice = choose(
            title=f"Duende wants to {req.action}",
            options=options,
            hotkeys=hotkeys,
            footer=f"↑↓ + Enter, or one keypress: 1-{len(options)} / y / n / a · "
                   f"Esc = no · Shift+Tab: mode ({self.cfg.permission_mode})",
            on_shift_tab=toggle_mode,
            danger=req.risk == RISK_DANGER,
        )

        if choice is None or choice == idx_no:
            reason = ""
            if choice == idx_no:
                reason = console.input(
                    "[yellow]tell Duende what to do instead (Enter to skip): [/yellow]"
                ).strip()
            return PermissionDecision(False, reason)
        if choice == idx_session and token:
            self.cfg.shell_allowlist.append(token)
            console.print(f"[dim]session-allowed: {token}[/dim]")
        elif choice == idx_persist and token:
            path = persist_allowlist_token(self.cfg, token)
            console.print(f"[dim]always-allowed: {token} (saved to {path.name})[/dim]")
        if self._tool_label:  # revive the liveness line post-prompt
            self._tool_t0 = time.monotonic()
            self._start_tool_status()
        return PermissionDecision(True)

    def setup_git_policy(self, candidates):
        """First-use git account picker. Returns (email, [prefixes], persist) or
        None (→ generic rails only). NONE of the detected accounts is
        pre-selected — the human must choose, because the machine default is
        often the wrong (work) account."""
        if not self.interactive:
            return None
        self._stop_status()
        self._end_stream()
        print("\a", end="", flush=True)
        from .ui_choice import choose

        options = [c.label for c in candidates]
        idx_manual = len(options)
        options.append("Enter account manually")
        idx_none = len(options)
        options.append("No git identity rules (generic rails only)")

        console.print(
            "[yellow]Duende needs a GitHub account for git operations here.[/yellow]\n"
            "[dim]Nothing is pre-selected on purpose — your machine's default may be "
            "the wrong (e.g. work) account.[/dim]"
        )
        choice = choose(
            title="Which GitHub account may Duende use?",
            options=options,
            footer="↑↓ + Enter or 1-9 · Esc = no identity rules",
        )
        if choice is None or choice == idx_none:
            console.print("[dim]git identity rules OFF for this session "
                          "(generic rails still apply)[/dim]")
            return None

        if choice == idx_manual:
            prefix = console.input(
                "[yellow]allowed remote prefix "
                "(e.g. git@github-personal:USER/ ): [/yellow]").strip()
            email = console.input("[yellow]commit identity email: [/yellow]").strip()
        else:
            c = candidates[choice]
            hint = f" [{c.email}]" if c.email else ""
            prefix = console.input(
                f"[yellow]allowed remote prefix [{c.remote_prefix}]: [/yellow]"
            ).strip() or c.remote_prefix
            email = console.input(
                f"[yellow]commit identity email{hint}: [/yellow]").strip() or c.email

        if not email or not prefix:
            console.print("[yellow]incomplete — git identity rules OFF for this "
                          "session[/yellow]")
            return None

        persist = choose(
            title=f"Use  {email}  →  {prefix}*",
            options=["Just this session", "Always (save to ~/.duende/config.toml)"],
            footer="Esc = just this session",
        ) == 1
        console.print(f"[green]✓ git policy set[/green] [dim]{email} · {prefix}*"
                      f"{' (saved)' if persist else ''}[/dim]")
        return (email, [prefix], persist)

    def on_iteration(self, i: int, prompt_tokens: int, num_ctx: int) -> None:
        self._request_active = False
        if self.cfg.show_thinking and prompt_tokens:
            pct = 100 * prompt_tokens / num_ctx
            console.print(
                f"[dim]  · step {i} — ctx {prompt_tokens:,}/{num_ctx:,} ({pct:.0f}%)[/dim]"
            )

    def on_compact_start(self) -> None:
        # Same drafter, same wait, same question — so the same ticking line.
        # This one runs mid-turn, where a still screen during a long
        # unattended run is exactly when a supervisor reaches for taskkill.
        self._stop_status()
        self._end_stream()
        self._note_chars = 0
        self._tool_label = "⛁ compacting"
        self._tool_last = "writing checkpoint note to disk"
        self._tool_t0 = time.monotonic()
        self._start_tool_status()

    def on_note_progress(self, chars: int) -> None:
        self._note_chars = chars
        self._tool_last = f"note drafted: {chars // 4:,} tok"

    def on_compact(self, note_path: str, fill_before: float) -> None:
        self._stop_status()
        self._end_stream()
        console.print(
            f"[magenta]⛁ context compacted at {fill_before:.0%} — "
            f"checkpoint saved → {note_path}[/magenta]"
        )

    # ------------------------------------------------------------ internals
    def _switch(self, mode: str) -> None:
        if self._mode != mode:
            if self._mode is not None:
                console.print()
            if mode == "thinking":
                console.print("[dim]· thinking…[/dim]")
            self._mode = mode

    def _stop_status(self) -> None:
        self._composing = False
        if self._ticker_stop:
            self._ticker_stop.set()
            self._ticker_stop = None
        if self._status:
            self._status.stop()
            self._status = None

    def reset(self) -> None:
        """Stop all live output (used on interrupt and turn end)."""
        self._request_active = False
        self._tool_label = ""
        self._stop_status()
        self._end_stream()

    def _end_stream(self) -> None:
        if self._mode is not None:
            console.print()
            self._mode = None


def _print_turn_stats(r: TurnResult, num_ctx: int = 0) -> None:
    fill = f" ({100 * r.context_tokens / num_ctx:.0f}%)" if num_ctx and r.context_tokens else ""
    parts = [
        f"steps {r.iterations}",
        f"tools {r.tool_calls}",
        f"fails {r.failures}",
        f"ctx {r.context_tokens:,}{fill}",
        f"out {r.output_tokens:,} tok",
        f"{r.output_tps:.1f} tok/s",
    ]
    if r.salvaged:
        parts.append(f"salvaged {r.salvaged}")
    if r.nudges:
        parts.append(f"nudges {r.nudges}")
    if r.compactions:
        parts.append(f"compactions {r.compactions}")
    if r.aborted:
        parts.append(f"ABORTED: {r.aborted}")
    console.rule(f"[dim]{' · '.join(parts)}[/dim]", style="dim")


# ------------------------------------------------------------ slash commands
# Every command registers here; /help is GENERATED from this registry, so it
# can never go stale. Handlers get (agent, ui, last_turn, arg-remainder).

@dataclass
class SlashCommand:
    usage: str
    desc: str
    run: Callable[[Agent, ConsoleUI, TurnResult | None, str], None]


COMMANDS: dict[str, SlashCommand] = {}


def _register(names: list[str], usage: str, desc: str):
    def deco(fn):
        cmd = SlashCommand(usage, desc, fn)
        for n in names:
            COMMANDS[n] = cmd
        return fn
    return deco


def _help_text() -> str:
    seen: list[SlashCommand] = []
    for cmd in COMMANDS.values():
        if cmd not in seen:
            seen.append(cmd)
    width = max(len(c.usage) for c in seen) + 3
    return "\n".join(f"{c.usage:<{width}}{c.desc}" for c in seen) + "\n" + EDITING_FOOTER


@_register(["/help", "/?"], "/help", "this list — every available command")
def _cmd_help(agent, ui, last, arg):
    console.print(_help_text(), style="dim", markup=False)


@_register(["/exit", "/quit"], "/exit  /quit", "leave (Ctrl+D works too)")
def _cmd_exit(agent, ui, last, arg):
    raise EOFError


@_register(["/clear"], "/clear", "wipe the conversation context")
def _cmd_clear(agent, ui, last, arg):
    agent.clear()
    console.print("[dim]context cleared[/dim]")


@_register(["/compact"], "/compact", "checkpoint note to disk + prune old turns NOW")
def _cmd_compact(agent, ui, last, arg):
    with drafting_status("⛁ compacting…", agent.cfg.note_timeout) as prog:
        note = agent.compact_now(on_progress=prog)
    if note is None:
        console.print("[yellow]no context manager active[/yellow]")
        return
    console.print(f"[magenta]⛁ compacted — checkpoint → {agent.ctx.note_path}[/magenta]")
    console.print(note, style="dim", markup=False)


@_register(["/note"], "/note", "write a checkpoint note to disk (no pruning)")
def _cmd_note(agent, ui, last, arg):
    with drafting_status("✍ writing checkpoint note…", agent.cfg.note_timeout) as prog:
        note = agent.note_now(on_progress=prog)
    if note is None:
        console.print("[yellow]no context manager active[/yellow]")
        return
    console.print(f"[dim]checkpoint ({agent.ctx.last_note_status}) → "
                  f"{agent.ctx.note_path}[/dim]")
    console.print(note, style="dim", markup=False)


@_register(["/plan"], "/plan", "show the agent's current .duende/PLAN.md")
def _cmd_plan(agent, ui, last, arg):
    plan = agent.cfg.workspace / ".duende" / "PLAN.md"
    if plan.is_file():
        console.print(plan.read_text(encoding="utf-8", errors="replace"), markup=False)
    else:
        console.print("[dim](no plan file — the agent writes one for long tasks)[/dim]")


@_register(["/session"], "/session", "session totals: tokens i/o, LoC ±, tools, wall time")
def _cmd_session(agent, ui, last, arg):
    s = agent.session
    minutes = (time.time() - s.started_at) / 60
    rows = [
        ("wall time", f"{minutes:.0f} min"),
        ("turns / steps", f"{s.turns} / {s.steps}"),
        ("tokens in → out", f"{s.tokens_in:,} → {s.tokens_out:,}"),
        ("tool calls (fails)", f"{s.tool_calls} ({s.failures})"),
        *( [("salvaged calls", str(s.salvaged))] if s.salvaged else [] ),
        ("commands run", str(s.commands_run)),
        ("files touched", str(len(s.files_touched))),
        ("lines of code", f"[green]+{s.loc_added}[/green] / [red]-{s.loc_removed}[/red]"),
        ("nudges / compactions", f"{s.nudges} / {s.compactions}"),
        ("permission mode", agent.cfg.permission_mode),
    ]
    width = max(len(label) for label, _ in rows) + 2
    for label, value in rows:
        console.print(f"[dim]{label:<{width}}[/dim]{value}")
    if s.files_touched:
        console.print(f"[dim]{'':<{width}}{', '.join(sorted(s.files_touched)[:10])}[/dim]")


@_register(["/stats"], "/stats", "last-turn numbers + session info")
def _cmd_stats(agent, ui, last, arg):
    if last:
        _print_turn_stats(last, agent.cfg.num_ctx)
    fill = f"{agent.ctx.last_fill:.0%}" if agent.ctx else "?"
    compactions = agent.ctx.compactions if agent.ctx else 0
    console.print(
        f"[dim]model={agent.backend.model} ctx={agent.cfg.num_ctx} (fill {fill}) "
        f"think={agent.backend.think} show_thinking={agent.cfg.show_thinking} "
        f"msgs={len(agent.messages)} compactions={compactions}[/dim]"
    )


@_register(["/model"], "/model <tag>", "switch brain model")
def _cmd_model(agent, ui, last, arg):
    if not arg:
        console.print(f"[dim]brain = {agent.backend.model}[/dim]")
        return
    agent.backend.model = arg.strip()
    console.print(f"[dim]brain → {agent.backend.model}[/dim]")


@_register(["/profile"], "/profile coding|purple",
           "switch brain PROFILE: model + sampling + persona together")
def _cmd_profile(agent, ui, last, arg):
    target = arg.strip().lower()
    if not target:
        sub = f" ({agent.cfg.subtitle})" if agent.cfg.subtitle else ""
        console.print(
            f"[dim]profile = {agent.cfg.profile}{sub} · brain {agent.backend.model} · "
            f"ctx {agent.cfg.num_ctx} · persona {agent.cfg.persona}[/dim]\n"
            f"[dim]options: {', '.join(sorted(PROFILES))}[/dim]"
        )
        return
    if target not in PROFILES:
        console.print(f"[yellow]unknown profile: {target} — options: "
                      f"{', '.join(sorted(PROFILES))}[/yellow]")
        return
    if target == agent.cfg.profile:
        console.print(f"[dim]already on {target}[/dim]")
        return
    agent.switch_profile(target)
    sub = f" · {agent.cfg.subtitle}" if agent.cfg.subtitle else ""
    console.print(
        f"[magenta]profile → {agent.cfg.profile}{sub} · brain {agent.backend.model} · "
        f"ctx {agent.cfg.num_ctx} · persona {agent.cfg.persona}[/magenta]"
    )


@_register(["/think"], "/think on|off", "model-side reasoning on/off (quality vs latency A/B)")
def _cmd_think(agent, ui, last, arg):
    a = arg.strip().lower()
    agent.backend.think = True if a == "on" else False if a == "off" else None
    console.print(f"[dim]think → {agent.backend.think}[/dim]")


@_register(["/thinking"], "/thinking show|hide", "display the reasoning stream vs the spinner (default: hide)")
def _cmd_thinking(agent, ui, last, arg):
    agent.cfg.show_thinking = arg.strip().lower() == "show"
    console.print(
        f"[dim]thinking display → {'stream' if agent.cfg.show_thinking else 'spinner'}[/dim]"
    )


@_register(["/terminal-setup"], "/terminal-setup", "make Shift+Enter insert a newline in Windows Terminal")
def _cmd_terminal_setup(agent, ui, last, arg):
    terminal_setup(console)


@_register(["/git-setup"], "/git-setup", "choose which GitHub account Duende may use (identity + remote rails)")
def _cmd_git_setup(agent, ui, last, arg):
    from .git_policy import detect_accounts
    try:
        candidates = detect_accounts(agent.cfg)
    except Exception:
        candidates = []
    choice = ui.setup_git_policy(candidates)
    if not choice:
        return
    saved = agent.apply_git_policy(*choice)
    if saved:
        from .config import USER_CONFIG_PATH
        console.print(f"[dim]saved → {USER_CONFIG_PATH}[/dim]")


def _handle_slash(line: str, agent: Agent, ui: ConsoleUI, last: TurnResult | None) -> bool:
    """Returns True if the line was a slash command (already handled)."""
    name, _, arg = line.partition(" ")
    cmd = COMMANDS.get(name)
    if cmd is None:
        return False
    cmd.run(agent, ui, last, arg.strip())
    return True


def _draft_line(label: str, elapsed: float, chars: int, limit: float) -> str:
    """The one line a user reads while a note is being drafted.

    It has to answer "is this working or is it wedged?" without them knowing
    what a note drafter is — so: seconds spent, the ceiling it cannot pass,
    proof that tokens are arriving, and the way out. A bare animated spinner
    (what the exit handoff used to be) proves only that rich is still running.
    """
    cap = f"/{limit:.0f}s max" if limit > 0 else ""
    made = f" · {chars // 4:,} tok" if chars else " · waiting for first token"
    return f"[dim]{label} {elapsed:.0f}s{cap}{made} · Ctrl+C skips[/dim]"


@contextmanager
def drafting_status(label: str, limit: float):
    """Ticking status line around a blocking note draft.

    Yields the `on_progress` callback to hand the drafter. Ticks from a daemon
    thread, exactly like the tool-call and thinking spinners — the note draft
    was the last long wait in the harness with a static line.
    """
    t0 = time.monotonic()
    chars = [0]
    stop = threading.Event()
    # rich allows one live display at a time; if something upstream still owns
    # it we lose the spinner, never the note. The note is the point.
    try:
        status = console.status(_draft_line(label, 0.0, 0, limit))
        status.start()
    except Exception:
        status = None

    def _tick() -> None:
        while not stop.wait(0.4):
            try:
                status.update(
                    _draft_line(label, time.monotonic() - t0, chars[0], limit)
                )
            except Exception:
                return  # display torn down mid-update — ticker's job is done

    if status is not None:
        threading.Thread(target=_tick, daemon=True).start()
    try:
        yield lambda n: chars.__setitem__(0, n)
    finally:
        stop.set()
        if status is not None:
            status.stop()


def _write_exit_handoff(agent: Agent) -> None:
    """Session end = checkpoint: the next session auto-loads plan + latest
    note into its system prompt, so 'continue' just works.

    Bounded by cfg.note_timeout and genuinely interruptible — see
    ContextManager._draft_note for why "interruptible" needed work to be true.
    A Ctrl+C still leaves the mechanical note on disk; only the prose is lost.
    """
    if agent.ctx is None or agent.session.tool_calls == 0:
        return
    t0 = time.monotonic()
    try:
        with drafting_status("✍ writing handoff note…", agent.cfg.note_timeout) as prog:
            agent.note_now(reason="session end", on_progress=prog)
        console.print(f"[dim]handoff ({agent.ctx.last_note_status}, "
                      f"{time.monotonic() - t0:.0f}s) → {agent.ctx.note_path}[/dim]")
    except KeyboardInterrupt:
        # The mechanical note was already persisted before this reached us.
        console.print(f"[dim](drafter skipped — checkpoint still written → "
                      f"{agent.ctx.note_path})[/dim]")
    except Exception:
        pass


def repl(agent: Agent, ui: ConsoleUI) -> None:
    from .ui_input import build_session  # deferred: prompt_toolkit only in REPL

    cfg = agent.cfg
    console.print(BANNER.format(
        version=__version__, model=cfg.brain_model,
        subtitle=f" · {cfg.subtitle}" if cfg.subtitle else "",
        ctx=f"{cfg.num_ctx:,}", ws=cfg.workspace,
    ), style="bold yellow", markup=False)
    session = build_session(cfg.workspace, cfg)
    last: TurnResult | None = None
    while True:
        try:
            line = session.prompt().strip()
        except (EOFError, KeyboardInterrupt):
            _write_exit_handoff(agent)
            console.print("[dim]adiós ✨[/dim]")
            return
        if not line:
            continue
        if line.startswith("/") and "\n" not in line:
            try:
                if _handle_slash(line, agent, ui, last):
                    continue
            except EOFError:
                _write_exit_handoff(agent)
                console.print("[dim]adiós ✨[/dim]")
                return
            console.print(f"[yellow]unknown command: {line} — try /help[/yellow]")
            continue
        try:
            last = agent.run_turn(line)
            ui.reset()
            _print_turn_stats(last, cfg.num_ctx)
        except KeyboardInterrupt:
            ui.reset()
            agent.messages.append(
                {"role": "assistant", "content": "(turn interrupted by user)"}
            )
            console.print("[yellow](interrupted)[/yellow]")
        except Exception as e:
            ui.reset()
            console.print(f"[red]harness error: {e}[/red]")


def read_prompt_file(path: Path) -> str:
    """Read a one-shot prompt from disk.

    Long eval prompts do not survive a shell: on 2026-07-24 two launches of the
    same run died because PowerShell 5.1 builds a native command line without
    escaping embedded double quotes, so `-p` was split mid-sentence and argparse
    rejected the remainder. A file has no quoting rules to get wrong.
    """
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as e:
        raise ValueError(f"cannot read --prompt-file {path}: {e}") from e
    if not text.strip():
        raise ValueError(f"--prompt-file {path} is empty")
    return text.strip()


def install_reaper(cfg: Config) -> None:
    """Bind every helper the agent starts to the lifetime of this run.

    Session 10 ended with six leaked static servers and headless browsers that
    a human had to kill by hand. See duende/reaper.py for why this is a job
    object and not a PID sweep. An INACTIVE reaper is a warning, never a
    failure — the run continues, the human just knows to check afterwards.
    """
    if not cfg.reap_processes:
        return
    status = reaper.install()
    if status.active:
        console.print(f"[dim]🧹 {status}[/dim]")
    else:
        console.print(f"[yellow]🧹 {status}[/yellow]")
        return
    # Names what leaked, then lets the OS clean it up. Runs on a clean exit or
    # an unhandled crash; a `taskkill /F` skips the report but NOT the kill.
    def _report() -> None:
        if line := reaper.leak_report():
            console.print(f"[yellow]🧹 {line}[/yellow]")

    atexit.register(_report)


def warn_stale_skills(cfg: Config) -> None:
    """Say out loud when an activated skill has drifted from its repo seed.

    Addressed to the SUPERVISOR, not the agent: the agent cannot know its copy
    is old, and by the time the run misbehaves the cause is invisible. See
    tools/skills.stale_skills for the two sessions this has already cost.
    """
    try:
        from .tools.skills import stale_skills
        if names := stale_skills(cfg):
            console.print(
                f"[yellow]📎 activated skill(s) differ from the repo seed: "
                f"{', '.join(names)} — intended, or a stale copy?[/yellow]"
            )
    except Exception:
        pass  # a hygiene warning must never stop a run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="duende", description="A little spirit that lives in your machine and writes code.")
    parser.add_argument("-p", "--prompt", help="one-shot: run this prompt and exit")
    parser.add_argument("--prompt-file", type=Path, dest="prompt_file",
                        help="one-shot: read the prompt from this file. Prefer it "
                             "for long eval prompts — a shell mangles quotes and "
                             "newlines on the way to -p")
    parser.add_argument("--profile", choices=sorted(PROFILES), default=None,
                        help="brain profile: coding (default, qwen generalist) or "
                             "purple (Foundation-Sec cybersecurity 8B)")
    parser.add_argument("--model", help="override brain model tag")
    parser.add_argument("--workspace", type=Path, help="workspace root (default: cwd)")
    parser.add_argument("--num-ctx", type=int, dest="num_ctx")
    parser.add_argument("--think", choices=["on", "off"])
    parser.add_argument("--show-thinking", action="store_true",
                        help="stream the reasoning instead of the spinner")
    parser.add_argument("-y", "--yolo", action="store_true", help="skip permission prompts")
    parser.add_argument("--permissions", choices=["auto", "manual"],
                        help="permission mode (default auto; Shift+Tab toggles in the REPL)")
    parser.add_argument("--max-iters", type=int, dest="max_iters",
                        help="tool-step budget per turn (long tasks: raise it; "
                             "compaction keeps the window healthy)")
    args = parser.parse_args(argv)

    if args.prompt_file is not None:
        if args.prompt is not None:
            parser.error("pass either -p or --prompt-file, not both")
        try:
            args.prompt = read_prompt_file(args.prompt_file)
        except ValueError as e:
            parser.error(str(e))

    cfg = load_config(args.workspace, profile=args.profile)
    if args.model:
        cfg.brain_model = args.model
    if args.num_ctx:
        cfg.num_ctx = args.num_ctx
    if args.think:
        cfg.think = args.think == "on"
    if args.show_thinking or args.prompt is not None:
        cfg.show_thinking = True  # evals want the full trace in the transcript
    if args.max_iters:
        cfg.max_tool_iters = args.max_iters
    if args.permissions:
        cfg.permission_mode = args.permissions
    cfg.yolo = args.yolo

    install_reaper(cfg)
    warn_stale_skills(cfg)

    backend = OllamaBackend(
        base_url=cfg.base_url, model=cfg.brain_model, num_ctx=cfg.num_ctx,
        temperature=cfg.temperature, top_p=cfg.top_p, think=cfg.think,
        keep_alive=cfg.keep_alive, max_thinking_chars=cfg.max_thinking_chars,
        max_content_chars=cfg.max_content_chars,
    )
    # The note-taker: small, fully-GPU. Thinking stays at model default —
    # think=False makes qwen3:4b LEAK its reasoning into content (seen live
    # 2026-07-19); the default parses it into the thinking field instead.
    utility = OllamaBackend(
        base_url=cfg.base_url, model=cfg.utility_model, num_ctx=cfg.utility_num_ctx,
        temperature=0.6, top_p=0.95, think=None, keep_alive=cfg.keep_alive,
    )
    ui = ConsoleUI(cfg, interactive=args.prompt is None)
    ctx = ContextManager(cfg, utility)
    agent = Agent(
        cfg, backend, ui, ctx=ctx, tracer=Tracer(cfg.workspace, ctx.session_id)
    )

    if args.prompt is not None:
        result = agent.run_turn(args.prompt)
        ui.reset()
        _print_turn_stats(result, cfg.num_ctx)
        return 1 if result.aborted else 0

    repl(agent, ui)
    return 0


if __name__ == "__main__":
    sys.exit(main())
