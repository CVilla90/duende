"""Interpreter rails — keep the agent inside the environment it was given.

Why this exists (2026-07-25, T19 run 8, caught by a human supervisor): the task
prompt said, in bold, that Python is `..\\..\\sandbox\\mc_env\\Scripts\\python.exe`
and that bare `python` / `pip` must NEVER be run because on this machine they
resolve to an unrelated project's virtual environment — the user's paid work.
Run 7 obeyed. Run 8, given the identical prompt, ran

    cd <workspace>; python verify_final.py

five times. It worked, which is the dangerous part: that venv happens to have
Playwright, so nothing failed, nothing warned, and the agent had no signal it
had wandered into someone else's environment. One `pip install` away from the
damage the prompt was written to prevent.

The lesson generalises past Python. An environment constraint stated in PROSE
is a suggestion: it competes for attention with every other instruction, it
survives exactly as long as the context window does, and after a compaction it
is simply gone. A constraint worth stating is worth ENFORCING — same argument
that turned "please use the personal GitHub account" into git_guard.

So: when a workspace declares which interpreter to use, invoking a bare one is
refused before the process starts, with the required path in the error. Under
`-y` — the unattended mode where no human is watching — this is the only thing
standing between a confused agent and someone else's site-packages.

Shape follows gh_guard: a single `block_reason()` consulted by tools/shell.py,
unoverridable, naming the fix. Off unless `required_python` is configured, so
projects without an environment constraint are unaffected.
"""

from __future__ import annotations

import re

from .config import Config

# Bare interpreter/package-manager invocations, as a command's first token or
# straight after a shell separator / pipe. `python3.12` and `py -3.11` count;
# `.\venv\Scripts\python.exe` does not, because it names WHICH python it means.
_BARE = re.compile(
    r"(?:^|[;&|]\s*|\bdo\s+|\bthen\s+)"          # start of a statement
    r"(?P<tool>python\d*(?:\.\d+)?|py|pip\d*(?:\.\d+)?|pipx|conda|poetry|uv)"
    r"(?=\s|$)",                                  # a whole word, not a prefix
    re.IGNORECASE,
)

# Package-manager verbs that WRITE to an environment. Running someone else's
# interpreter is a mistake; installing into it is the damage.
_MUTATING = re.compile(
    r"\b(install|uninstall|remove|add|sync|update|upgrade)\b", re.IGNORECASE
)


def _statements(command: str) -> list[str]:
    """Split on shell separators so `cd foo; python x.py` is seen as two."""
    return [s for s in re.split(r"[;&|]+|\|\||&&", command) if s.strip()]


def block_reason(cfg: Config, command: str) -> str | None:
    """Refuse a bare interpreter when the workspace declares a specific one.

    Returns the reason (which always names the required path) or None. Never
    raises: a guard that crashes the harness is worse than one that misses.
    """
    required = (cfg.required_python or "").strip()
    if not required:
        return None  # no declared environment -> nothing to enforce

    for stmt in _statements(command):
        stmt = stmt.strip()
        # An explicit path — .\venv\Scripts\python.exe, C:\...\python.exe,
        # or the required interpreter itself — is exactly what we want.
        if _looks_pathed(stmt):
            continue
        if m := _BARE.search(stmt):
            tool = m.group("tool")
            mutating = bool(_MUTATING.search(stmt))
            damage = (
                "This would WRITE to that environment — the precise damage the "
                "workspace's interpreter rule exists to prevent. "
                if mutating else
                "It runs, which is why this is easy to miss: the wrong "
                "environment can satisfy an import and give you a green result "
                "from the wrong place. "
            )
            return (
                f"bare `{tool}` resolves to whatever is first on PATH, which on "
                f"this machine is NOT the interpreter this workspace requires. "
                f"{damage}"
                f"Use the declared interpreter instead: {required}"
            )
    return None


def _looks_pathed(stmt: str) -> bool:
    """True when the statement invokes an interpreter by an explicit path.

    Deliberately generous: `&`-call syntax, quoted absolute paths, `.\\x`,
    `../x`, and drive letters all count. A false 'pathed' just means we skip a
    command the user could have written more clearly; a false 'bare' would
    block legitimate work, which is the costlier error for a hard rail.
    """
    return bool(
        re.search(r"[A-Za-z]:[\\/]", stmt)          # C:\... drive-qualified
        or re.search(r"(?:^|\s)[&.]?['\"]?\.{0,2}[\\/]", stmt)  # .\ ../ /usr/
        or re.search(r"\bScripts[\\/]python", stmt, re.IGNORECASE)
        or re.search(r"\bbin[\\/]python", stmt)
    )
