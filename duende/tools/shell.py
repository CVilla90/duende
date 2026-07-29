"""Shell tool: run_command via PowerShell.

The only permission-gated tool. Output is merged stdout+stderr with the exit
code appended, because models reason far better over "exit code 1" than over
a missing result.

Anti-freeze invariants (learned live 2026-07-19, the create-next-app hang):
- stdin is DEVNULL: an interactive prompt ("Ok to proceed? (y)") gets EOF and
  dies instantly with a readable error, instead of waiting forever on input
  nobody can give.
- We never block on the output pipe — a pump thread drains it while the main
  thread waits on the PROCESS with a deadline. (Grandchildren inherit the pipe;
  draining it synchronously deadlocks when they outlive a killed parent.)
- Timeout kills the whole TREE (taskkill /T /F). Killing only the direct child
  orphans npm/node grandchildren that keep the pipe open.
- Output lines stream to an optional progress callback so the UI can show a
  live "still working" line during long commands.
"""

from __future__ import annotations

import subprocess
import threading

from ..config import Config
from ..env_guard import block_reason as env_block_reason
from ..gh_guard import block_reason as gh_block_reason
from ..git_guard import block_reason
from ..permissions import shell_permission
from ..proc_guard import block_reason as proc_block_reason
from . import ToolDef, ToolError, register


def _permission(cfg: Config, args: dict):
    return shell_permission(cfg, str(args.get("command", "")))


def _kill_tree(pid: int) -> None:
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        timeout=15,
    )


def _run_command(cfg: Config, command: str, timeout: int = 0, _progress=None) -> str:
    # Hard git/gh rails. Fire before the process starts and CANNOT be overridden
    # by an approval or by -y — see duende/git_guard.py and duende/gh_guard.py.
    # The reason always names the fix.
    for guard, label in (
        (block_reason, "git"), (gh_block_reason, "gh"), (env_block_reason, "env"),
        (proc_block_reason, "process"),
    ):
        if reason := guard(cfg, command):
            raise ToolError(
                f"{label} guard BLOCKED this command — this safety rail cannot be "
                f"overridden: {reason}. Address exactly that cause (the reason above "
                "states the fix — e.g. switch to the allowed account, set the "
                "repo-local identity, target an allowed remote/repo, use a feature "
                "branch + PR, or unstage the secret), then retry."
            )
    timeout = timeout or cfg.shell_timeout
    proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=cfg.workspace,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    lines: list[str] = []

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            if _progress:
                try:
                    _progress(line.rstrip())
                except Exception:
                    pass  # a UI hiccup must never kill the command

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass  # tree-kill failed; the daemon reader won't block shutdown
        reader.join(timeout=2)
        tail = "".join(lines)[-500:]
        raise ToolError(
            f"Command timed out after {timeout}s and its process tree was killed. "
            "Decide WHICH case this is before acting: (a) a slow but legitimate "
            "command (builds, installs, test suites) — re-run it ONCE with a "
            f"bigger timeout arg, e.g. timeout={min(timeout * 5, 600)}; (b) a "
            "command that waits for input (stdin is closed — pass auto-confirm "
            "flags like --yes); (c) a command that NEVER exits, like a dev "
            "server — do not re-run it; verify differently (build it, or start "
            "the server with Start-Process, probe it, then Stop-Process)."
            + (f" Partial output:\n{tail}" if tail.strip() else "")
        ) from None

    reader.join(timeout=2)  # bounded: grandchildren may still hold the pipe
    out = "".join(lines)
    return f"{out.strip() or '(no output)'}\n[exit code: {proc.returncode}]"


register(ToolDef(
    name="run_command",
    description=(
        "Run a PowerShell command in the workspace and return its output and "
        "exit code. Use for executing code, tests, git, and package managers. "
        "Commands MUST be non-interactive: stdin is closed, so anything that "
        "prompts for input fails — pass auto-confirm flags (--yes, --force, "
        "-y) instead. This is Windows PowerShell 5.1, not bash: use "
        "'Select-Object -First N' (not '| head') and Get-Content (not cat/tail). "
        "For an inline python/node one-liner, do NOT nest quotes of the same "
        "kind — write a small temp script and run that, or use a here-string. "
        "NEVER open a window that outlives the command: no 'Start-Process "
        "powershell -NoExit' and no new consoles — they survive the run and "
        "nobody is there to close them. To exercise a server: start it "
        "backgrounded with output redirected to a log, on the port the project "
        "already uses (check package.json scripts first), probe it, then "
        "Stop-Process it in the SAME turn — never leave one listening."
    ),
    parameters={
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "The PowerShell command line"},
            "timeout": {"type": "integer", "description": "Seconds before abort (default 60; raise for installs/builds)"},
        },
        "required": ["command"],
    },
    func=_run_command,
    permission=_permission,
    wants_progress=True,
))
