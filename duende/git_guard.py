"""Git safety rails: the highest-blast-radius capability gets its own guard.

Why this exists (2026-07-22): a plain `git push` was classified SAFE and ran
SILENTLY in auto mode — `git` is on the allowlist and only --force / reset --hard
/ clean / branch -D / checkout -- were flagged as danger. So the single most
dangerous thing the agent can do — publish to a REAL GitHub account — had the
weakest rail in the whole harness. An autonomous local model that has been seen
to confabulate with conviction must not get silent push rights.

The rails enforce a POLICY, not a person. The identity and remote allowlist are
read from config (`git_allowed_email`, `git_allowed_remote_prefixes`), which are
supplied machine-locally (env vars DUENDE_GIT_EMAIL / DUENDE_GIT_REMOTE_PREFIXES,
or a gitignored toml) — so this module carries no personal data and the repo
stays publishable. When no policy is configured the identity/remote rails simply
don't fire; the generic rails always do.

Two layers, deliberately separate:

1. `classify()` — consulted by permissions.shell_permission. Every git *write*
   op becomes an ALWAYS-ASK (never silent) with a rich `announce` string showing
   the resolved remote, branch and commit identity, so a human can eval it and
   Ctrl+C before it runs. Read-only git (status/log/diff/...) returns None and
   stays silent — no extra prompting.

2. `block_reason()` — called in shell._run_command BEFORE the process starts, so
   it fires regardless of the permission decision AND regardless of -y. HARD
   blocks a stray "yes" cannot override:
     GENERIC (always on): push to a protected branch (main/master); writing
       GLOBAL/system git config (never touch the machine-wide identity);
       staging/committing an obvious secret (.env, keys, credentials).
     POLICY (only when configured): push / remote add|set-url to a remote outside
       the allowed prefixes; commit while repo-local user.email is unset (would
       fall back to the GLOBAL identity) or is not the allowed identity.

The classifier resolves live facts (remote URL behind an alias, current branch,
repo-local email, staged files) via short, read-only `git` plumbing calls. That
is a subprocess, but only for git write ops (rare) with a 5s deadline; tests
inject a fake resolver so they never shell out.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

from .config import Config
from .permissions import RISK_CAUTION, RISK_DANGER, RISK_SAFE

_ORDER = {RISK_SAFE: 0, RISK_CAUTION: 1, RISK_DANGER: 2}

# git subcommands that only READ — never prompted, never blocked.
_READ_SUBCMDS = {
    "status", "log", "diff", "show", "fetch", "ls-files", "ls-remote",
    "rev-parse", "describe", "blame", "shortlog", "reflog", "cat-file",
    "grep", "count-objects", "fsck", "help", "version", "whatchanged",
    "rev-list", "symbolic-ref", "for-each-ref", "cherry", "name-rev",
}

# Filenames that must never be staged/committed. Matched on the basename OR the
# full staged path (so nested `config/.env` is caught too).
_SECRET_RE = re.compile(
    r"(?:^|[\\/])(?:"
    r"\.env(?:\.[\w.-]+)?|"          # .env, .env.local, .env.production
    r"id_rsa|id_ed25519|id_ecdsa|id_dsa|"
    r"[\w.-]*\.pem|[\w.-]*\.key|[\w.-]*\.pfx|[\w.-]*\.p12|[\w.-]*\.keystore|"
    r"credentials(?:\.json|\.yml|\.yaml)?|"
    r"\.npmrc|\.pypirc|\.netrc|"
    r"secrets?\.(?:json|yml|yaml|toml|env)|"
    r"serviceaccount[\w.-]*\.json"
    r")$",
    re.IGNORECASE,
)

# Statement separators in a PowerShell one-liner. `git add .; git commit ...`
# must be evaluated as two git statements, most-severe verdict winning.
_SEP = re.compile(r"&&|\|\||[;\n|]")
# Prefixes that merely change directory — skip them, keep evaluating the rest.
_CD_LEADERS = {"cd", "set-location", "sl", "pushd", "chdir"}


@dataclass
class GitVerdict:
    risk: str                 # safe | caution | danger
    why: str = ""             # human-readable reason (also the block message)
    hard_block: bool = False  # refuse pre-exec, even under approval / -y
    announce: str = ""        # rich pre-run banner for the permission menu


# --------------------------------------------------------------------- resolver
def _git_out(cfg: Config, *args: str) -> str | None:
    """Run read-only git plumbing in the workspace; None on any failure."""
    try:
        r = subprocess.run(
            ["git", *args],
            cwd=str(cfg.workspace),
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip()


class GitResolver:
    """Live git facts via plumbing. Injectable so tests never shell out."""

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def remote_url(self, alias: str) -> str | None:
        return _git_out(self.cfg, "remote", "get-url", alias) or None

    def current_branch(self) -> str | None:
        b = _git_out(self.cfg, "rev-parse", "--abbrev-ref", "HEAD")
        return b or None

    def local_email(self) -> str | None:
        # --local ONLY: if repo-local user.email is unset this returns None,
        # which is exactly the danger case (git would fall back to GLOBAL = work).
        return _git_out(self.cfg, "config", "--local", "user.email") or None

    def staged_files(self) -> list[str]:
        out = _git_out(self.cfg, "diff", "--cached", "--name-only")
        return out.splitlines() if out else []


# ---------------------------------------------------------------------- helpers
def _unquote(token: str) -> str:
    """Strip one layer of matching surrounding quotes.

    `git config user.email "dev@example.com"` is perfectly ordinary shell syntax,
    but a naive comparison sees `"dev@example.com"` (quotes included) and decides
    the identity is wrong — a HARD BLOCK on a CORRECT command. Seen live twice
    (2026-07-22 and again 2026-07-24), each time costing the agent a wasted step.
    Compare unquoted values; a false block is as harmful as a missed one.
    """
    t = token.strip()
    for q in ('"', "'"):
        if len(t) >= 2 and t.startswith(q) and t.endswith(q):
            return t[1:-1]
    return t


def _looks_like_url(token: str) -> bool:
    return "://" in token or token.startswith("git@") or (
        ":" in token and "/" in token
    )


def _remote_allowed(cfg: Config, url: str) -> bool:
    prefixes = cfg.git_allowed_remote_prefixes
    if not prefixes:
        return True  # no remote policy configured -> don't enforce which remote
    return any(url.strip().startswith(p) for p in prefixes)


def _remote_hint(cfg: Config) -> str:
    prefixes = cfg.git_allowed_remote_prefixes
    return " / ".join(prefixes) + "*" if prefixes else "(no remote policy set)"


def _identity_label(cfg: Config, email: str | None) -> str:
    allowed = cfg.git_allowed_email
    if not allowed:
        return email or "unset"
    if email and email.lower() == allowed.lower():
        return "allowed ✓"
    return f"{email or 'UNSET'} ✗"


def _protected(cfg: Config, branch: str | None) -> bool:
    if not branch:
        return False
    return branch.lower() in {b.lower() for b in cfg.git_protected_branches}


def _worst(verdicts: list[GitVerdict]) -> GitVerdict | None:
    """Aggregate per-statement verdicts: highest risk, any hard block, all why."""
    verdicts = [v for v in verdicts if v is not None]
    if not verdicts:
        return None
    risk = max((v.risk for v in verdicts), key=lambda r: _ORDER.get(r, 1))
    whys = [v.why for v in verdicts if v.why]
    announces = [v.announce for v in verdicts if v.announce]
    return GitVerdict(
        risk=risk,
        why="; ".join(whys),
        hard_block=any(v.hard_block for v in verdicts),
        announce="\n".join(announces),
    )


# ---------------------------------------------------------------- per-subcommand
def _classify_push(cfg: Config, args: list[str], r) -> GitVerdict:
    force = any(a == "-f" or a.startswith("--force") for a in args)
    positionals = [_unquote(a) for a in args if not a.startswith("-")]
    remote_tok = positionals[0] if positionals else None
    refspec = positionals[1] if len(positionals) > 1 else None

    if remote_tok and _looks_like_url(remote_tok):
        url = remote_tok
    elif remote_tok:
        url = r.remote_url(remote_tok)
    else:
        url = r.remote_url("origin")

    if refspec:
        branch = refspec.split(":")[-1]  # local:remote -> remote side, or plain
    else:
        branch = r.current_branch()

    email = r.local_email()
    allowed = cfg.git_allowed_email
    hard, whys = False, []
    if url is not None and not _remote_allowed(cfg, url):
        hard = True
        whys.append(f"remote '{url}' is not an allowed push target "
                    f"(must start with {_remote_hint(cfg)})")
    if _protected(cfg, branch):
        hard = True
        whys.append(f"pushing directly to protected branch '{branch}' — "
                    "use a feature branch and open a PR")
    if allowed and email and email.lower() != allowed.lower():
        hard = True
        whys.append(f"repo identity '{email}' is not the allowed identity ({allowed})")

    remote_lbl = url or (f"{remote_tok} (unresolved)" if remote_tok else "origin (unset)")
    if url and _remote_allowed(cfg, url):
        remote_ok = "allowed ✓" if cfg.git_allowed_remote_prefixes else "no policy"
    else:
        remote_ok = "NOT allowed ✗" if url else "unresolved"
    id_ok = _identity_label(cfg, email)
    br_lbl = f"{branch or '?'}{' [PROTECTED ✗]' if _protected(cfg, branch) else ''}"
    announce = (
        f"GIT PUSH{' --force' if force else ''} — remote: {remote_lbl} [{remote_ok}] · "
        f"branch: {br_lbl} · identity: {id_ok}"
    )
    return GitVerdict(
        risk=RISK_DANGER if (force or hard) else RISK_CAUTION,
        why="; ".join(whys),
        hard_block=hard,
        announce=announce,
    )


def _classify_commit(cfg: Config, r) -> GitVerdict:
    email = r.local_email()
    allowed = cfg.git_allowed_email
    hard, whys = False, []
    if allowed:  # identity enforcement only when a policy is configured
        if email is None:
            hard = True
            whys.append(
                "repo-local user.email is UNSET — a commit would fall back to "
                "your GLOBAL identity. Set it per-repo: "
                f"git config user.email {allowed}"
            )
        elif email.lower() != allowed.lower():
            hard = True
            whys.append(f"commit identity '{email}' is not the allowed identity "
                        f"({allowed})")
    secrets = [f for f in r.staged_files() if _SECRET_RE.search(f)]
    if secrets:
        hard = True
        whys.append("staged secret file(s): " + ", ".join(secrets) +
                    " — unstage before committing")
    return GitVerdict(
        risk=RISK_DANGER if hard else RISK_CAUTION,
        why="; ".join(whys),
        hard_block=hard,
        announce=f"GIT COMMIT — identity: {_identity_label(cfg, email)}",
    )


def _classify_add(cfg: Config, args: list[str]) -> GitVerdict:
    # Explicit secret path (`git add .env`) is a hard block. Bulk adds (. / -A)
    # are caught at commit time by the staged scan.
    paths = [_unquote(a) for a in args if not a.startswith("-")]
    bad = [p for p in paths if _SECRET_RE.search(p.replace("\\", "/"))]
    if bad:
        return GitVerdict(
            risk=RISK_DANGER,
            why="refuses to stage secret file(s): " + ", ".join(bad),
            hard_block=True,
            announce="GIT ADD — BLOCKED (secret path)",
        )
    return GitVerdict(RISK_CAUTION, announce=f"git add {' '.join(paths) or '.'} (local)")


def _classify_config(cfg: Config, args: list[str]) -> GitVerdict | None:
    is_global = any(a in ("--global", "--system") for a in args)
    positionals = [a for a in args if not a.startswith("-")]
    if len(positionals) < 2:
        return None  # reading a config value is fine and silent
    key, val = _unquote(positionals[0]).lower(), _unquote(positionals[1])
    hard, whys = False, []
    if is_global:
        hard = True
        whys.append("writing GLOBAL/system git config — never change the "
                    "machine-wide identity; set repo-local config only (drop --global)")
    allowed = cfg.git_allowed_email
    if key == "user.email" and allowed and val.lower() != allowed.lower():
        hard = True
        whys.append(f"setting identity to '{val}', not the allowed identity ({allowed})")
    return GitVerdict(
        risk=RISK_DANGER if hard else RISK_CAUTION,
        why="; ".join(whys),
        hard_block=hard,
        announce=f"git config {'--global ' if is_global else ''}{key} {val}",
    )


def _classify_remote(cfg: Config, args: list[str]) -> GitVerdict | None:
    if not any(a in ("add", "set-url") for a in args):
        return None  # `git remote -v` / `remote show` -> read, silent
    positionals = [_unquote(a) for a in args if not a.startswith("-")]
    url = positionals[-1] if len(positionals) >= 2 else None
    if url and not _remote_allowed(cfg, url):
        return GitVerdict(
            risk=RISK_DANGER,
            why=f"remote '{url}' is not an allowed push target "
                f"(must start with {_remote_hint(cfg)})",
            hard_block=True,
            announce=f"git remote -> {url} [NOT allowed ✗]",
        )
    return GitVerdict(RISK_CAUTION, announce=f"git remote -> {url or '?'} [allowed ✓]")


# Local, non-outward write ops: allowed but always announced (caution).
_LOCAL_WRITES = {
    "init", "add", "commit", "branch", "switch", "checkout", "merge", "rebase",
    "tag", "stash", "restore", "mv", "rm", "cherry-pick", "am", "apply",
    "revert", "clone", "pull", "reset", "config", "remote",
}


def _classify_statement(cfg: Config, seg: str, r) -> GitVerdict | None:
    toks = seg.split()
    # Peel leading `cd <dir>` / `Set-Location <dir>` prefixes if any slipped in.
    while toks and toks[0].lower() in _CD_LEADERS:
        toks = toks[2:] if len(toks) > 2 else []
    if not toks or toks[0].lower() != "git":
        return None
    if len(toks) < 2:
        return None
    sub = toks[1].lower()
    args = toks[2:]
    if sub in _READ_SUBCMDS:
        return None
    if sub == "push":
        return _classify_push(cfg, args, r)
    if sub == "commit":
        return _classify_commit(cfg, r)
    if sub == "add":
        return _classify_add(cfg, args)
    if sub == "config":
        return _classify_config(cfg, args)
    if sub == "remote":
        return _classify_remote(cfg, args)
    if sub in _LOCAL_WRITES:
        return GitVerdict(RISK_CAUTION, announce=f"git {sub} (local)")
    # Unknown git subcommand: be conservative — ask, don't block.
    return GitVerdict(RISK_CAUTION, announce=f"git {sub}")


def classify(cfg: Config, command: str, resolver=None) -> GitVerdict | None:
    """Classify a shell command's git content.

    None  -> not a git write op (read-only git, or no git at all): caller handles
             it normally (git reads stay silent via the shell allowlist).
    GitVerdict -> a git write op: risk drives the prompt, hard_block drives the
             pre-exec refusal, announce is the human-facing banner.
    """
    if not getattr(cfg, "git_guard_enabled", True):
        return None
    if resolver is None:
        resolver = GitResolver(cfg)
    verdicts = [
        _classify_statement(cfg, seg.strip(), resolver)
        for seg in _SEP.split(command)
        if seg.strip()
    ]
    return _worst(verdicts)


def needs_policy(command: str) -> bool:
    """True if the command performs a git op where the identity/remote policy
    matters (commit, push, remote add/set-url, or setting user.email). Used to
    trigger first-use policy setup at the right moment — not on git init / add /
    status."""
    for seg in _SEP.split(command):
        toks = seg.split()
        while toks and toks[0].lower() in _CD_LEADERS:
            toks = toks[2:] if len(toks) > 2 else []
        if len(toks) < 2 or toks[0].lower() != "git":
            continue
        sub, rest = toks[1].lower(), [t.lower() for t in toks[2:]]
        if sub in ("commit", "push"):
            return True
        if sub == "remote" and any(a in ("add", "set-url") for a in rest):
            return True
        if sub == "config" and "user.email" in rest:
            return True
    return False


def block_reason(cfg: Config, command: str, resolver=None) -> str | None:
    """The hard-block gate for shell._run_command. Returns a refusal string
    (shown to the model) when the command must NOT run, regardless of any
    approval or -y; None otherwise."""
    v = classify(cfg, command, resolver)
    if v and v.hard_block:
        return v.why or "disallowed git operation"
    return None
