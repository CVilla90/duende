"""Permission engine: risk assessment + the request/decision contract.

Two modes (cfg.permission_mode, Shift+Tab toggles in the REPL):
- "auto" (default): SAFE commands run silently; caution/danger prompt.
- "manual": everything outside the allowlist prompts; danger prompts even
  inside the allowlist (git is allowlisted, `git push --force` still asks).

The classifier is pattern-based — no model call, zero latency, auditable.
Philosophy: auto-approve only what we positively recognize as safe; anything
unrecognized is "caution" and asks. Danger patterns override everything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import Config

RISK_SAFE = "safe"
RISK_CAUTION = "caution"
RISK_DANGER = "danger"


@dataclass
class PermissionRequest:
    action: str                 # human-readable: "run shell command: ..."
    risk: str = RISK_CAUTION    # safe | caution | danger
    command_token: str = ""     # first token, for allow-family options


@dataclass
class PermissionDecision:
    allowed: bool
    reason: str = ""            # user's words when denying — fed to the model


# Beyond the user allowlist: command families we positively recognize as part
# of a normal dev loop inside the workspace.
SAFE_FAMILIES = {
    "node", "npx", "tsc", "deno", "cargo", "go", "dotnet", "ruff", "black",
    "eslint", "prettier", "mypy", "uv", "poetry", "make", "cmake",
    "mkdir", "md", "copy", "cp", "move", "mv", "ren", "rename",
    "tree", "findstr", "sort", "get-childitem", "gci", "get-content", "gc",
    "select-string", "sls", "test-path", "measure-object", "get-date",
    "get-location", "pwd", "whoami", "hostname", "ver", "get-process",
}

# Each pattern is (compiled_regex, why). Case-insensitive, matched anywhere.
_DANGER = [
    (r"\brm\b.*(-rf|-fr|\s-r\b.*\s-f\b|\s-f\b.*\s-r\b)", "recursive forced delete"),
    (r"\bremove-item\b.*(-recurse|-force)", "recursive/forced delete"),
    (r"\b(rd|rmdir)\b.*/s", "recursive directory delete"),
    (r"\b(del|erase)\b", "file deletion"),
    (r"\brm\b", "file deletion"),
    (r"\bgit\s+push\b.*(--force|-f\b)", "force push"),
    (r"\bgit\s+reset\b.*--hard", "hard reset discards work"),
    (r"\bgit\s+clean\b", "deletes untracked files"),
    (r"\bgit\s+branch\b.*\s-D\b", "force-deletes a branch"),
    (r"\bgit\s+checkout\b.*(\s--\s|\s\.$|\s\.\s)", "discards local changes"),
    (r"\b(format|mkfs|diskpart|bcdedit)\b", "disk/boot surgery"),
    (r"\b(shutdown|restart-computer|stop-computer|logoff)\b", "power control"),
    (r"\breg\b\s+(add|delete|import)", "registry edit"),
    (r"\bregedit\b", "registry edit"),
    (r"\bsc(\.exe)?\b\s+(config|delete|stop|create)", "service control"),
    (r"\b(new-service|set-service|stop-service|remove-service)\b", "service control"),
    (r"\bschtasks\b", "scheduled tasks"),
    (r"\bset-executionpolicy\b", "execution policy change"),
    (r"\b(iex|invoke-expression)\b", "dynamic code execution"),
    (r"\b(curl|wget|iwr|invoke-webrequest|invoke-restmethod)\b[^|]*\|", "download piped to execution"),
    (r"-encodedcommand", "obfuscated command"),
    (r"\b(taskkill|stop-process)\b", "kills processes"),
    (r"\bkill\b\s", "kills processes"),
    (r"\bnpm\s+publish\b", "publishes a package"),
    (r"\btwine\s+upload\b", "publishes a package"),
    (r"\b(runas\b|-verb\s+runas)", "privilege elevation"),
    (r"\b(icacls|takeown|attrib)\b", "permission/ownership change"),
    (r"\bnetsh\b", "network configuration"),
    (r"\.\.[\\/]", "path escapes the workspace"),
]
DANGER_PATTERNS = [(re.compile(p, re.IGNORECASE), why) for p, why in _DANGER]

_ABS_PATH = re.compile(r"""(?:^|[\s"'`=(,])([A-Za-z]:[\\/][^\s"'`),;|]*|\\\\[^\s"'`),;|]+|~[\\/][^\s"'`),;|]*)""")


def _first_token(command: str) -> str:
    stripped = command.strip()
    return stripped.split()[0].lower() if stripped else ""


def _escapes_workspace(cfg: Config, command: str) -> bool:
    """True if the command references an absolute path outside the workspace."""
    ws = str(cfg.workspace).lower().rstrip("\\/")
    for m in _ABS_PATH.finditer(command):
        path = m.group(1).lower().replace("/", "\\").rstrip("\\/")
        if path.startswith("~") or not path.startswith(ws):
            return True
    return False


def assess_risk(cfg: Config, command: str) -> tuple[str, str]:
    """Returns (risk, why). Danger overrides everything, including allowlists."""
    for pattern, why in DANGER_PATTERNS:
        if pattern.search(command):
            return RISK_DANGER, why
    if _escapes_workspace(cfg, command):
        return RISK_CAUTION, "touches paths outside the workspace"
    token = _first_token(command)
    allowed = {t.lower() for t in cfg.shell_allowlist} | SAFE_FAMILIES
    if token in allowed:
        return RISK_SAFE, ""
    return RISK_CAUTION, "unrecognized command"


def shell_permission(cfg: Config, command: str) -> PermissionRequest | None:
    """None = run silently; a PermissionRequest = the UI must ask."""
    if cfg.yolo:
        return None
    risk, why = assess_risk(cfg, command)
    token = _first_token(command)
    # Danger wins over the git rails below: destructive git ops (reset --hard,
    # clean, branch -D, checkout --, force push) and non-git dangers must keep
    # prompting as danger. Outward-push HARD blocks are enforced independently
    # by git_guard.block_reason in shell._run_command, regardless of this prompt.
    if risk == RISK_DANGER:
        return PermissionRequest(
            action=f"run shell command: {command}  [{risk}: {why}]",
            risk=risk, command_token=token,
        )
    # git write ops get their own dedicated rail: always-ask, with a rich
    # announce (resolved remote/branch/identity) so a human can eval before it
    # runs. Late import — git_guard imports RISK_* from here, so the dependency
    # stays one-directional. Read-only git returns None and falls through.
    from . import gh_guard, git_guard
    # NB: don't rebind `token` here — it carries the command's real first token
    # for the allow-family options below.
    for guard, guard_token in ((git_guard, "git"), (gh_guard, "gh")):
        verdict = guard.classify(cfg, command)
        if verdict is None:
            continue
        if verdict.hard_block:
            # Not a menu decision: block_reason refuses it pre-exec. Don't prompt.
            return None
        action = f"run {guard_token} command: " + command
        if verdict.announce:
            action = verdict.announce + "\n  run: " + command
        return PermissionRequest(
            action=action, risk=verdict.risk, command_token=guard_token
        )
    if risk == RISK_SAFE:
        if cfg.permission_mode == "auto":
            return None
        # manual mode: silent only for the user's explicit allowlist
        if token in (t.lower() for t in cfg.shell_allowlist):
            return None
    action = f"run shell command: {command}"
    if why:
        action += f"  [{risk}: {why}]"
    return PermissionRequest(action=action, risk=risk, command_token=token)
