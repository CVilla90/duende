"""Process rails — stop the agent from killing processes by NAME.

Why this exists (2026-07-25, T19 run 9, watched live by a human supervisor):
the agent needed to shut down a throwaway web server it had started, and wrote
the cleanup the way a person writes it at a shell:

    <python> -m http.server 8321 ... ; curl.exe ... ; Stop-Process -Name python -Force

The harness runs as `Duende\\venv\\Scripts\\python.exe`. Its process name is
`python`. That last clause killed the agent itself, mid-run, at step 30 of 300 —
no traceback, no atexit, no handoff note, 270 steps of budget unspent. The run
had just found and fixed the real bug; it died before it could verify anything.

Three things make this worth a hard rail rather than a line of prose:

  * It is INVISIBLE. `-Force` is TerminateProcess: no exception is raised, no
    stderr is written, nothing is logged. The run simply stops existing. From
    the outside it is indistinguishable from a hang, a crash, or a quiet stall,
    and it will be misdiagnosed as one of those every time.
  * env_guard made it WORSE, not better. The agent's first attempt used a bare
    `python` launcher and was correctly blocked; it then "fixed" the command by
    switching to the full interpreter path. The lethal clause was never the
    launcher — it was the cleanup at the end of the same line. The command
    passed the guard and then killed the harness.
  * The blast radius is not the sandbox. `Stop-Process -Name python` kills every
    Python on the machine: the user's other servers, someone else's long job,
    work unrelated to this run. Same argument as git_guard — a shared machine
    means a mistake is not confined to the agent's own toys.

The rule is simple and generalises past Python and past Windows: kill by PID,
never by name. A PID names one process the agent actually started; a name is a
pattern that matches whatever else happens to be running, including the thing
doing the killing. `Stop-Process -Id`, `taskkill /PID` and `kill <pid>` all stay
allowed — only the name-matching forms are refused.

Most of the time the agent should not be killing anything at all: reaper.py
already binds every helper it starts to the run's lifetime, so servers die on
their own when the run ends. That makes this rail nearly free — it refuses a
command the agent rarely needs, and names the safer form when it does.

Shape follows env_guard/gh_guard: one `block_reason()` consulted by
tools/shell.py, unoverridable, naming the fix.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .config import Config

# PowerShell: Stop-Process/kill -Name <x>. `-Id` is the precise form and is fine.
_STOP_PROCESS = re.compile(r"\bStop-Process\b", re.IGNORECASE)
_BY_NAME = re.compile(r"-Name\b|-ProcessName\b", re.IGNORECASE)
_BY_ID = re.compile(r"-Id\b", re.IGNORECASE)

# Get-Process <name> | Stop-Process — the name lives on the LEFT of the pipe,
# so the Stop-Process clause alone looks innocent.
#
# The intermediate stages matter. This rail's first version required Stop-Process
# to be the very next segment, and a run died on:
#
#     Get-Process python | Where-Object { $_.Id -ne $PID } | Stop-Process -Force
#
# `[^|]*` cannot cross a pipe, so one filter stage between the two halves was
# enough to slip past — the agent killed every python process on the machine,
# including itself, and the log ends mid-command. The `$_.Id -ne $PID` even looks
# like a safety check; it excludes the PowerShell child's own PID, not the
# agent's. Any number of stages is allowed through now, bounded by `;` so the
# match cannot span two separate statements.
_PIPED_KILL = re.compile(
    r"\bGet-Process\b(?P<sel>[^|;]*)\|(?:[^|;]*\|)*?\s*(?:Stop-Process|kill)\b",
    re.IGNORECASE,
)

# Windows: taskkill /IM <image name>. /PID is the precise form.
_TASKKILL_IM = re.compile(r"\btaskkill\b[^;&|]*?/IM\b", re.IGNORECASE)

# POSIX: pkill/killall match by name by construction — there is no safe form.
_POSIX_NAME_KILL = re.compile(r"(?:^|[;&|]\s*)\s*(?P<tool>pkill|killall)\b", re.IGNORECASE)

# The name being killed, for the "this is you" check.
_NAME_ARG = re.compile(
    r"(?:-Name|-ProcessName|/IM)\s+['\"]?(?P<name>[\w.\-*]+)", re.IGNORECASE
)
_POSIX_NAME_ARG = re.compile(
    r"\b(?:pkill|killall)\b(?:\s+-\S+)*\s+['\"]?(?P<name>[\w.\-*]+)", re.IGNORECASE
)


def _self_name() -> str:
    """The harness's own process name, without extension (e.g. 'python')."""
    return Path(sys.executable).stem.lower()


def _suicide_note(killed: str | None) -> str:
    """Extra sentence when the pattern would match the harness itself."""
    if not killed:
        return ""
    me = _self_name()
    target = killed.lower().removesuffix(".exe")
    if target == me or (target.endswith("*") and me.startswith(target[:-1])):
        return (
            f" This one would kill THIS AGENT: the harness is running as "
            f"`{Path(sys.executable).name}`, so `{killed}` matches its own "
            f"process and the run would end instantly and silently, mid-task."
        )
    return ""


def block_reason(cfg: Config, command: str) -> str | None:
    """Refuse name-matched process kills. Returns the reason, or None.

    Never raises: a guard that crashes the harness is worse than one that
    misses. Honours `cfg.guard_process_kills` so a project that genuinely needs
    name-wide kills can turn it off deliberately.
    """
    if not getattr(cfg, "guard_process_kills", True):
        return None

    fix = (
        "Kill by PID instead — `Stop-Process -Id <pid>`, `taskkill /PID <pid>` — "
        "using a PID you captured when you started the process "
        "(`$p = Start-Process ... -PassThru; $p.Id`). Better still, don't kill "
        "anything: helper processes you start are bound to this run and are "
        "cleaned up automatically when it ends."
    )

    def refuse(form: str, killed: str | None) -> str:
        return (
            f"{form} kills processes by NAME, which matches every process with "
            f"that name on this machine — not only the one you started."
            f"{_suicide_note(killed)} {fix}"
        )

    if m := _PIPED_KILL.search(command):
        if not _BY_ID.search(m.group("sel")):
            hit = _NAME_ARG.search(m.group("sel"))
            name = hit.group("name") if hit else _first_bare_arg(m.group("sel"))
            return refuse("`Get-Process <name> | Stop-Process`", name)

    if _STOP_PROCESS.search(command) and _BY_NAME.search(command) and not _BY_ID.search(command):
        hit = _NAME_ARG.search(command)
        return refuse("`Stop-Process -Name`", hit.group("name") if hit else None)

    if _TASKKILL_IM.search(command):
        hit = _NAME_ARG.search(command)
        return refuse("`taskkill /IM`", hit.group("name") if hit else None)

    if m := _POSIX_NAME_KILL.search(command):
        hit = _POSIX_NAME_ARG.search(command)
        return refuse(f"`{m.group('tool')}`", hit.group("name") if hit else None)

    return None


def _first_bare_arg(fragment: str) -> str | None:
    """The positional name in `Get-Process python` (no -Name switch given)."""
    for token in fragment.split():
        if not token.startswith("-"):
            return token.strip("'\"")
    return None
