"""GitHub CLI rails — the other half of the git guard.

Why this exists (2026-07-24): `git_guard` only inspects commands whose first
token is `git`, so the ENTIRE `gh` CLI was unguarded. That is the wrong shape,
because the outward half of a GitHub workflow runs through `gh`:
`gh pr merge` writes to main, `gh repo delete` is irreversible, and
`gh auth switch` decides WHICH ACCOUNT every later command acts as. Under `-y`
(the unattended long-horizon mode) `block_reason` is the only thing that can
stop a command — so a git-only floor meant `gh` ran completely unchecked.

The decisive fact about `gh`: it acts as its ACTIVE account, which is machine
state, not something visible in the command text. `gh pr create` looks identical
whether it is about to act as your personal or your work account. So the rail
resolves the active account and refuses to act outward as the wrong one — the
trap the use-github skill could only *warn* about in prose is now enforced.

Same two-layer shape as git_guard (see that module's docstring):
  classify()     -> permission prompt + rich announce (who am I acting as?)
  block_reason() -> pre-exec hard refusal, unoverridable, fires even under -y

GENERIC hard blocks (always on, no policy needed):
  gh repo delete            irreversible destruction of a whole repo
  gh api -X DELETE          arbitrary destructive API call
  gh secret/variable set    writes credentials into a remote environment
  gh auth token             prints a live credential into the transcript

POLICY hard blocks (only when an identity policy is configured):
  acting as the wrong account   any gh WRITE while the active account is not the
                                allowed owner (or cannot be determined)
  switching to another account  gh auth switch/login --user <not the allowed one>
  writing to another owner's    gh <write> --repo <other-owner>/<repo>
  repo

The allowed OWNER is derived from the configured remote prefixes
(`git@github-personal:CVilla90/` -> `CVilla90`), so this module carries no
personal data and the repo stays publishable — same contract as git_guard.
"""

from __future__ import annotations

import re

from .config import Config
# The verdict shape and the statement-splitting helpers are generic; reuse them
# rather than maintaining a second copy of the chaining/aggregation logic.
from .git_guard import (
    _CD_LEADERS, _SEP, GitVerdict as Verdict, _git_out, _unquote, _worst,
)
from .permissions import RISK_CAUTION, RISK_DANGER

# `gh` subcommand paths that only READ. Matched on the first two tokens after
# `gh` where a group needs it (e.g. "auth status" reads, "auth switch" writes).
_READ_SUBCMDS = {
    "status", "version", "help", "browse", "search", "completion",
}
_READ_ACTIONS = {
    "view", "list", "checks", "diff", "status", "get", "download",
}
# Subcommand groups whose read/write nature is decided by the ACTION after them.
_GROUPS = {
    "pr", "issue", "repo", "release", "run", "workflow", "label", "gist",
    "secret", "variable", "auth", "config", "alias", "extension", "org",
    "project", "ruleset", "cache", "codespace", "gpg-key", "ssh-key",
}


def allowed_owner(cfg: Config) -> str | None:
    """The GitHub owner the agent may act as, derived from the remote policy.

    `git@github-personal:CVilla90/` -> `CVilla90`
    `https://github.com/CVilla90/`  -> `CVilla90`
    None = no policy configured (owner/identity rails stay inert).
    """
    for prefix in cfg.git_allowed_remote_prefixes:
        p = prefix.strip().rstrip("/")
        if not p:
            continue
        # scp-style `host:owner` wins over the path split; https falls through.
        tail = p.rsplit(":", 1)[-1] if ":" in p and "://" not in p else p
        owner = tail.rsplit("/", 1)[-1]
        if owner:
            return owner
    return None


class GhResolver:
    """Live `gh`/git facts. Injectable so tests never shell out."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._active: str | None | object = _UNSET

    def active_account(self) -> str | None:
        """The account `gh` currently acts as, or None if undeterminable.

        Parsed from `gh auth status`, whose shape is:
            ✓ Logged in to github.com account <name> (keyring)
            - Active account: true
        so the account named most recently before an "Active account: true"
        line is the active one. Memoized: one subprocess per command at most.
        """
        if self._active is not _UNSET:
            return self._active  # type: ignore[return-value]
        self._active = None
        out = _gh_out(self.cfg, "auth", "status")
        if out:
            candidate: str | None = None
            for line in out.splitlines():
                if m := re.search(r"\baccount\s+(\S+)", line):
                    candidate = m.group(1)
                if re.search(r"active account:\s*true", line, re.IGNORECASE):
                    self._active = candidate
                    break
        return self._active  # type: ignore[return-value]

    def origin_owner(self) -> str | None:
        """Owner of the workspace's origin remote, or None."""
        url = _git_out(self.cfg, "remote", "get-url", "origin")
        return _owner_from_url(url) if url else None


_UNSET = object()


def _gh_out(cfg: Config, *args: str) -> str | None:
    """Run a read-only `gh` command; None on any failure. Mirrors _git_out."""
    import subprocess
    try:
        r = subprocess.run(
            ["gh", *args], cwd=str(cfg.workspace),
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    # `gh auth status` writes to stderr on some versions and can exit nonzero
    # while still reporting accounts — read both streams regardless.
    return ((r.stdout or "") + "\n" + (r.stderr or "")).strip() or None


def _owner_from_url(url: str) -> str | None:
    """`git@host:Owner/repo.git` / `https://host/Owner/repo` -> `Owner`."""
    u = url.strip().removesuffix(".git")
    tail = u.rsplit(":", 1)[-1] if ":" in u and "://" not in u else u
    parts = [p for p in tail.replace("\\", "/").split("/") if p]
    if len(parts) >= 2:
        return parts[-2]
    return None


def _target_repo(args: list[str], r) -> tuple[str | None, str | None]:
    """(owner, 'owner/repo') the command acts on: an explicit --repo/-R flag
    wins, else the workspace's origin remote."""
    for i, a in enumerate(args):
        val = None
        if a in ("--repo", "-R") and i + 1 < len(args):
            val = _unquote(args[i + 1])
        elif a.startswith("--repo="):
            val = _unquote(a.split("=", 1)[1])
        if val:
            owner = _owner_from_url(val) or (
                val.split("/")[0] if "/" in val else None
            )
            return owner, val
    owner = r.origin_owner()
    return owner, owner and f"{owner}/…"


def _is_read(sub: str, action: str | None, args: list[str]) -> bool:
    if sub in _READ_SUBCMDS:
        return True
    if sub == "api":
        # Reading unless an explicit mutating method is passed.
        return _api_method(args) == "GET"
    if sub in _GROUPS:
        return action in _READ_ACTIONS
    return False


def _api_method(args: list[str]) -> str:
    for i, a in enumerate(args):
        if a in ("-X", "--method") and i + 1 < len(args):
            return args[i + 1].upper()
        if a.startswith("--method="):
            return a.split("=", 1)[1].upper()
    return "GET"


def _classify_gh(cfg: Config, toks: list[str], r) -> Verdict | None:
    args = toks[1:]
    flags_stripped = [a for a in args if not a.startswith("-")]
    sub = flags_stripped[0].lower() if flags_stripped else ""
    action = flags_stripped[1].lower() if len(flags_stripped) > 1 else None
    if not sub or sub.startswith("-"):
        return None  # bare `gh` / `gh --version`

    owner = allowed_owner(cfg)
    hard, whys = False, []

    # ---- generic hard blocks: dangerous regardless of any identity policy ----
    if sub == "repo" and action == "delete":
        return Verdict(
            risk=RISK_DANGER, hard_block=True,
            why="`gh repo delete` destroys an entire repository and cannot be "
                "undone — a human must do this deliberately, never the agent",
            announce="GH REPO DELETE — BLOCKED",
        )
    if sub == "api" and _api_method(args) == "DELETE":
        return Verdict(
            risk=RISK_DANGER, hard_block=True,
            why="`gh api -X DELETE` is an arbitrary destructive API call — "
                "not available to the agent; ask the human to run it",
            announce="GH API DELETE — BLOCKED",
        )
    if sub in ("secret", "variable") and action in ("set", "delete", "remove"):
        return Verdict(
            risk=RISK_DANGER, hard_block=True,
            why=f"`gh {sub} {action}` writes/removes remote credentials or "
                "environment config — the agent must never manage secrets",
            announce=f"GH {sub.upper()} {str(action).upper()} — BLOCKED",
        )
    if sub == "auth" and action == "token":
        return Verdict(
            risk=RISK_DANGER, hard_block=True,
            why="`gh auth token` would print a live access token into the "
                "transcript — never read credentials out loud",
            announce="GH AUTH TOKEN — BLOCKED",
        )

    if _is_read(sub, action, args):
        return None  # reads stay out of the way

    # ------------------------------ account switching ------------------------
    if sub == "auth" and action in ("switch", "login"):
        target = None
        for i, a in enumerate(args):
            if a in ("-u", "--user") and i + 1 < len(args):
                target = _unquote(args[i + 1])
            elif a.startswith("--user="):
                target = _unquote(a.split("=", 1)[1])
        if owner and target and target.lower() != owner.lower():
            return Verdict(
                risk=RISK_DANGER, hard_block=True,
                why=f"refusing to switch gh to '{target}' — the only account "
                    f"this workspace may act as is '{owner}'",
                announce=f"GH AUTH {str(action).upper()} -> {target} [NOT allowed ✗]",
            )
        return Verdict(
            risk=RISK_CAUTION,
            announce=f"GH AUTH {str(action).upper()} -> {target or '?'}"
                     f"{' [allowed ✓]' if owner and target else ''}",
        )

    # --------------------- every other gh WRITE: who am I? -------------------
    active = r.active_account()
    tgt_owner, tgt_repo = _target_repo(args, r)

    if owner:
        if active is None:
            hard = True
            whys.append(
                "cannot determine which account gh is acting as (`gh auth "
                f"status` unreadable) — refusing to act outward. Run `gh auth "
                f"status`, then `gh auth switch --user {owner}`"
            )
        elif active.lower() != owner.lower():
            hard = True
            whys.append(
                f"gh is acting as '{active}', not the allowed account "
                f"'{owner}' — run `gh auth switch --user {owner}` first"
            )
        if tgt_owner and tgt_owner.lower() != owner.lower():
            hard = True
            whys.append(
                f"target repo owner '{tgt_owner}' is not the allowed owner "
                f"'{owner}'"
            )

    act_lbl = (
        "no policy" if not owner
        else "allowed ✓" if active and active.lower() == owner.lower()
        else f"{active or 'UNKNOWN'} ✗"
    )
    repo_lbl = tgt_repo or "?"
    if owner and tgt_owner:
        repo_lbl += " [allowed ✓]" if tgt_owner.lower() == owner.lower() else " [NOT allowed ✗]"
    label = f"GH {sub.upper()}{' ' + action.upper() if action else ''}"
    return Verdict(
        risk=RISK_DANGER if hard else RISK_CAUTION,
        why="; ".join(whys),
        hard_block=hard,
        announce=f"{label} — acting as: {active or '?'} [{act_lbl}] · repo: {repo_lbl}",
    )


def _classify_statement(cfg: Config, seg: str, r) -> Verdict | None:
    toks = seg.split()
    while toks and toks[0].lower() in _CD_LEADERS:
        toks = toks[2:] if len(toks) > 2 else []
    if not toks or toks[0].lower() not in ("gh", "gh.exe"):
        return None
    return _classify_gh(cfg, toks, r)


def classify(cfg: Config, command: str, resolver=None) -> Verdict | None:
    """None = not a gh write op (read-only gh, or no gh at all)."""
    if not getattr(cfg, "git_guard_enabled", True):
        return None
    if "gh" not in command.lower():
        return None  # fast path: no subprocess for the overwhelming majority
    if resolver is None:
        resolver = GhResolver(cfg)
    return _worst([
        _classify_statement(cfg, seg.strip(), resolver)
        for seg in _SEP.split(command) if seg.strip()
    ])


def block_reason(cfg: Config, command: str, resolver=None) -> str | None:
    """Hard-block gate for shell._run_command — fires even under -y."""
    v = classify(cfg, command, resolver)
    if v and v.hard_block:
        return v.why or "disallowed gh operation"
    return None
