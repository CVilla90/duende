"""Duende configuration.

Defaults live here; a `duende.toml` in the workspace root overrides any field
(flat keys matching the dataclass). Keep this file the single source of truth
for every knob the harness exposes.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

# Machine-local, gitignored-by-nature (lives in the user's home, never the repo).
# Holds the "always" git identity/remote policy chosen via /git-setup, plus any
# other durable per-user overrides. See duende/git_policy.py.
USER_CONFIG_PATH = Path.home() / ".duende" / "config.toml"


@dataclass
class Config:
    # --- serving -----------------------------------------------------------
    base_url: str = "http://localhost:11434"
    brain_model: str = "qwen3.6:35b"
    utility_model: str = "qwen3:4b"
    keep_alive: str = "15m"

    # --- profile / persona -------------------------------------------------
    # A "profile" is a named STARTING BUNDLE of serving + persona settings
    # (see PROFILES below): `coding` is the qwen generalist, `purple` is the
    # Foundation-Sec cybersecurity brain. Selected by --profile or a workspace
    # `profile = "..."`; the bundle is applied FIRST in load_config, then toml
    # and env override individual fields (later wins) — a profile is a start,
    # never a lock. `coding` == these dataclass defaults, so adding profiles
    # cannot change qwen's behaviour (pinned by a regression test).
    profile: str = "coding"
    persona: str = "coding"   # selects the system-prompt persona (prompts.PERSONA_INTROS)
    subtitle: str = ""        # banner subtitle, e.g. "Purple Team" ("" = none)
    # Inline a MATCHED skill's whole body into the hint instead of only naming
    # it. Off for coding (the 35B fetches a skill when told to); on for purple —
    # the 8B ignored the hint and never called use_skill (measured 2026-08-22),
    # so a weak brain gets its playbook force-fed rather than offered.
    inline_skills: bool = False

    # --- context & sampling -------------------------------------------------
    num_ctx: int = 32768
    # Qwen recommends 0.6/0.95 for thinking mode, 0.7/0.8 for non-thinking.
    temperature: float = 0.6
    top_p: float = 0.95
    think: bool | None = None  # None = model default (Qwen3.6 thinks by default)
    show_thinking: bool = False  # False = spinner; True = stream reasoning dim

    # --- loop budgets --------------------------------------------------------
    max_tool_iters: int = 40
    max_consecutive_failures: int = 5
    # Cut a turn off once its reasoning runs away without producing anything.
    # ~24k chars is roughly 6k tokens, ~3 min at 35 tok/s; the live runaway hit
    # SEVEN minutes and returned nothing at all. 0 disables the guard.
    max_thinking_chars: int = 24000
    # Same idea for the CONTENT channel, which the thinking guard above
    # deliberately ignores. ~12k chars is far more than any final report
    # needs, and far less than the 30k-and-counting monologue seen live.
    max_content_chars: int = 12000
    tool_output_cap: int = 8000        # chars per tool result (head+tail elision)
    shell_timeout: int = 60            # seconds
    plan_nudge_every: int = 8          # file edits without a PLAN.md update -> nudge

    # --- context lifecycle (Phase 2) -----------------------------------------
    compact_watermark: float = 0.75    # soft: compact at next safe boundary
    compact_hard: float = 0.88         # hard: compact NOW, even mid-verification
    compact_keep_msgs: int = 10        # tail messages carried over verbatim
    ctx_gauge_at: float = 0.60         # show [ctx: NN%] in tool results past this
    note_transcript_cap: int = 12000   # chars of transcript fed to the note drafter
    utility_num_ctx: int = 8192        # ctx for the utility (note-taker) model
    # Wall-clock ceiling on ONE note draft, after which the harness stops
    # waiting and persists the mechanical note instead. This is a FREEZE GUARD,
    # not a latency target: a human's patience is served by the ticking status
    # line and a Ctrl+C that works, so the ceiling should sit above any healthy
    # draft. Measured 2026-07-29 on target hardware, six drafts off a 12k
    # transcript with the brain resident: 39 / 49 / 71 / 80 / 97 / 107s — a 2.7x
    # spread, because 96% of the output is thinking the note then discards, and
    # its length varies run to run. 180s clears the worst of those; a lower bar
    # would cut healthy drafts, which costs the prose for nothing. Nothing
    # bounded this at all before — the backend's 600s HTTP timeout was the only
    # floor, and 600s of a static spinner reads as a freeze. 0 = unbounded.
    #
    # Measured and REJECTED: think=False on the drafter to skip the reasoning.
    # qwen3:4b does not skip it, it relabels it — 12–23k chars of chain-of-
    # thought in the CONTENT channel (which is why clean_note() splits on
    # </think>), and 60% SLOWER: 146s mean vs 92s. The cheap win, if this ever
    # needs to be fast, is a non-reasoning utility_model, not a think toggle.
    note_timeout: float = 180.0

    # --- permissions ----------------------------------------------------------
    # "auto" (default): safe-classified commands run silently, the rest prompt.
    # "manual": everything outside shell_allowlist prompts. Shift+Tab toggles.
    # Danger-classified commands ALWAYS prompt (see permissions.py), except -y.
    permission_mode: str = "auto"
    shell_allowlist: list[str] = field(default_factory=lambda: [
        "git", "py", "python", "pip", "dir", "ls", "type", "cat",
        "npm", "npx", "node", "pytest", "echo", "where",
    ])
    yolo: bool = False  # -y flag: skip all permission prompts (evals in sandbox)

    # --- git guard: publishable, ZERO personal data in these defaults -------
    # The identity/remote POLICY is supplied machine-locally (env vars
    # DUENDE_GIT_EMAIL / DUENDE_GIT_REMOTE_PREFIXES, or a gitignored duende.toml),
    # never hardcoded here — so this repo can be public. See duende/git_guard.py.
    # Generic rails (protected branches, secret files, no --global writes, no
    # silent push) apply regardless; the identity and remote-allowlist rails
    # activate ONLY when a policy is configured.
    git_guard_enabled: bool = True
    # If set, ONLY this email may author commits/pushes ("" = don't enforce identity).
    git_allowed_email: str = ""
    # If non-empty, every push/remote target must start with one of these
    # prefixes ([] = don't enforce which remote).
    git_allowed_remote_prefixes: list[str] = field(default_factory=list)
    git_protected_branches: list[str] = field(
        default_factory=lambda: ["main", "master"]
    )

    # --- environment ----------------------------------------------------------
    # Path to the interpreter this workspace REQUIRES. When set, bare `python` /
    # `pip` are refused before they run (see duende/env_guard.py) — prose in a
    # prompt does not survive a compaction, a hard rail does. "" = unenforced.
    required_python: str = ""

    # --- process hygiene ------------------------------------------------------
    # Bind every helper the agent starts (static servers, headless browsers) to
    # the lifetime of the run, so none survives it. See duende/reaper.py.
    reap_processes: bool = True

    # Refuse kills that match processes by NAME (`Stop-Process -Name`,
    # `taskkill /IM`, `pkill`). A name matches every process that has it,
    # including the harness itself — that ended one run mid-task. See
    # duende/proc_guard.py. Kill by PID is unaffected.
    guard_process_kills: bool = True

    workspace: Path = field(default_factory=Path.cwd)


# Brain profiles: a named starting bundle applied before toml/env. `coding` is
# EMPTY on purpose — it means "the Config defaults above" (qwen3.6:35b), so the
# profile machinery cannot alter the coding brain. `purple` swaps in the
# Foundation-Sec-1.1-8B cybersecurity model (Llama-3.1 tool template, no
# thinking channel). num_ctx=12288 is the measured largest that stays 100% GPU
# on a 3070 Ti (8 GB); 14336 spills to CPU.
PROFILES: dict[str, dict[str, object]] = {
    "coding": {},
    "purple": {
        "brain_model": "foundation-sec:agent",
        "temperature": 0.2,
        "top_p": 0.9,
        "think": False,
        "num_ctx": 12288,
        "persona": "purple",
        "subtitle": "Purple Team",
        "inline_skills": True,
    },
}


def persist_allowlist_token(cfg: Config, token: str) -> Path:
    """'Always allow' from the permission menu: merge the token into the
    session allowlist AND write the FULL merged list to duende.toml.

    Writing the full list matters: a TOML list REPLACES the built-in defaults
    on load, so persisting only the new token would silently drop git/npm/etc.
    Line-based edit keeps every other key in the file untouched (stdlib has no
    TOML writer).
    """
    token = token.lower()
    if token not in (t.lower() for t in cfg.shell_allowlist):
        cfg.shell_allowlist.append(token)
    serialized = "shell_allowlist = [" + ", ".join(
        '"' + t.replace("\\", "\\\\").replace('"', '\\"') + '"'
        for t in cfg.shell_allowlist
    ) + "]"
    toml_path = cfg.workspace / "duende.toml"
    lines: list[str] = []
    if toml_path.is_file():
        lines = toml_path.read_text(encoding="utf-8-sig").splitlines()
    for i, line in enumerate(lines):
        if line.split("=")[0].strip() == "shell_allowlist":
            lines[i] = serialized
            break
    else:
        lines.append(serialized)
    toml_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return toml_path


def _apply_toml(cfg: Config, path: Path) -> None:
    """Merge a toml file's recognized keys onto cfg (later calls override earlier).
    utf-8-sig: Notepad and PowerShell 5.1 write a BOM; tomllib chokes on it."""
    if not path.is_file():
        return
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError):
        return
    # `profile` is selected via _toml_profile (it picks the bundle); excluding
    # it here keeps cfg.profile == the chosen bundle name after the merge.
    valid = {f.name for f in fields(Config)} - {"profile"}
    for key, value in data.items():
        if key in valid:
            setattr(cfg, key, value)


# Fields any profile bundle may set. Before applying a bundle we reset EXACTLY
# these to the dataclass defaults, so switching FROM a profile whose bundle is
# smaller (coding's is empty) still restores the fields the previous profile
# changed — otherwise a live purple->coding switch would leave purple's model
# and sampling in place. Computed from PROFILES so it can never drift from them.
_PROFILE_OWNED_FIELDS = {k for ov in PROFILES.values() for k in ov} | {
    "persona", "subtitle",
}
_PROFILE_DEFAULTS = Config()  # a defaults snapshot to reset those fields against


def _apply_profile(cfg: Config, profile: str) -> None:
    """Apply a brain profile's bundle onto cfg. Unknown name = leave the coding
    defaults (argparse constrains the CLI; a bad toml value falls back too).

    Resets the profile-owned fields to defaults FIRST so this is idempotent and
    correct as a LIVE switch (/profile), not only on a fresh Config: on a fresh
    Config those fields already hold the defaults, so the reset is a no-op and
    the load path is unchanged."""
    overrides = PROFILES.get(profile)
    if overrides is None:
        return
    for name in _PROFILE_OWNED_FIELDS:
        setattr(cfg, name, getattr(_PROFILE_DEFAULTS, name))
    cfg.profile = profile
    for key, value in overrides.items():
        setattr(cfg, key, value)


def _toml_profile(path: Path) -> str | None:
    """Peek ONLY the `profile` key from a toml file, to pick the bundle before
    the full merge. Returns None if absent/unreadable/unknown."""
    if not path.is_file():
        return None
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    val = data.get("profile")
    return val if isinstance(val, str) and val in PROFILES else None


def load_config(workspace: Path | None = None, profile: str | None = None) -> Config:
    cfg = Config()
    if workspace:
        cfg.workspace = workspace.resolve()
    # Pick the brain profile: explicit arg (CLI --profile) wins; else a
    # `profile = "..."` in the workspace toml, then the user toml; else coding.
    chosen = (
        profile
        or _toml_profile(cfg.workspace / "duende.toml")
        or _toml_profile(USER_CONFIG_PATH)
        or "coding"
    )
    _apply_profile(cfg, chosen)
    # Resolution order, later wins: profile bundle -> user-home policy (the
    # "always" git identity chosen via /git-setup) -> workspace duende.toml ->
    # env vars. (Individual fields still override the bundle.)
    _apply_toml(cfg, USER_CONFIG_PATH)
    _apply_toml(cfg, cfg.workspace / "duende.toml")
    # Machine-local git policy via env — keeps the personal identity/remote OUT
    # of any committed config so the repo stays publishable. Env wins over toml.
    if email := os.environ.get("DUENDE_GIT_EMAIL"):
        cfg.git_allowed_email = email.strip()
    if prefixes := os.environ.get("DUENDE_GIT_REMOTE_PREFIXES"):
        cfg.git_allowed_remote_prefixes = [
            p.strip() for p in prefixes.split(",") if p.strip()
        ]
    return cfg
