"""Git identity discovery + trust-on-first-use policy (public-friendly setup).

The rails in git_guard.py enforce a POLICY (`git_allowed_email` +
`git_allowed_remote_prefixes`). Rather than make every new user learn env vars,
Duende detects the GitHub accounts already on the machine and — the first time a
task needs git — asks which one to use, persisting the choice LOCALLY
(`~/.duende/config.toml`), never in the repo. So the shipped source stays generic
and a friend who clones it just gets asked, once.

CRITICAL SAFETY RULE: never pre-select the ambient/active/global account. On a
multi-account machine that default is often the WRONG one — e.g. a work account
when the user wants a personal repo (observed: this machine's global git identity
AND gh's active account are both the work account, while the personal one is
merely logged in). Detection therefore only ever OFFERS candidates; a human picks.
Identity guesses are taken only from an explicit repo-LOCAL `user.email`, never
from the global default.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

from .config import Config, USER_CONFIG_PATH


@dataclass
class GitAccount:
    label: str            # what the picker shows
    remote_prefix: str    # allowed push prefix, e.g. git@github.com:your-user/
    email: str = ""       # best-effort identity guess (repo-local only); UI confirms


def _run(*args: str, cwd=None, timeout: int = 5) -> str | None:
    try:
        r = subprocess.run(
            list(args), cwd=str(cwd) if cwd else None,
            capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _prefix_from_url(url: str) -> str:
    """Reduce a remote URL to its account prefix (host + owner + '/')."""
    url = url.strip()
    m = re.match(r"(git@[^:]+:)([^/]+)/", url)              # scp-like: git@host:owner/repo
    if m:
        return m.group(1) + m.group(2) + "/"
    m = re.match(r"((?:ssh|https?)://[^/]+/)([^/]+)/", url)  # ssh:// or https://host/owner/repo
    if m:
        return m.group(1) + m.group(2) + "/"
    return ""


def _dedupe(items):
    seen, out = set(), []
    for i in items:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def detect_accounts(cfg: Config) -> list[GitAccount]:
    """Best-effort candidates from the repo's origin and gh's logins. Never
    raises; returns [] if git/gh are absent. The exact prefix is confirmable in
    the UI (ssh-alias setups won't be guessed perfectly), so this only needs to
    get the user close."""
    accts: list[GitAccount] = []
    seen: set[str] = set()

    def add(label: str, prefix: str, email: str = ""):
        if prefix and prefix not in seen:
            seen.add(prefix)
            accts.append(GitAccount(label, prefix, email))

    origin = _run("git", "remote", "get-url", "origin", cwd=cfg.workspace)
    if origin:
        prefix = _prefix_from_url(origin)
        # identity guess ONLY from an explicit repo-local choice, never global
        local_email = _run("git", "config", "--local", "user.email", cwd=cfg.workspace) or ""
        add(f"this repo's origin   ({prefix}*)", prefix, local_email)

    status = _run("gh", "auth", "status") or ""
    for login in _dedupe(re.findall(r"account (\S+)", status)):
        add(f"{login}   (git@github.com:{login}/*)", f"git@github.com:{login}/")

    return accts


def save_policy(email: str, prefixes: list[str]) -> "object":
    """Persist the chosen policy to ~/.duende/config.toml (line-based merge so
    any other keys survive). Returns the path written."""
    USER_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    updates = {
        "git_allowed_email": '"' + email.replace("\\", "\\\\").replace('"', '\\"') + '"',
        "git_allowed_remote_prefixes": "[" + ", ".join(
            '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"' for p in prefixes
        ) + "]",
    }
    lines: list[str] = []
    if USER_CONFIG_PATH.is_file():
        lines = USER_CONFIG_PATH.read_text(encoding="utf-8-sig").splitlines()
    for key, val in updates.items():
        serialized = f"{key} = {val}"
        for i, line in enumerate(lines):
            if line.split("=")[0].strip() == key:
                lines[i] = serialized
                break
        else:
            lines.append(serialized)
    USER_CONFIG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return USER_CONFIG_PATH
