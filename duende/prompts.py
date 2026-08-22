"""System prompt builder.

Kept deliberately short and directive: small models follow 20 tight lines
better than 150 clever ones. Every rule here exists because its absence is a
known small-model failure mode (asking instead of acting, re-issuing an
identical failing call, paraphrasing old_string, declaring victory without
running anything, losing the thread on long tasks).
"""

from __future__ import annotations

import platform
import re
from .config import Config

# Persona intro — the ONLY part of the system prompt that differs by profile.
# `coding` is byte-for-byte the original line (a regression test pins it); the
# shared loop/rules/plan sections below apply to every persona. Stage 2 adds
# purple-specific rules (paths, severity); Stage 1 is the identity only.
PERSONA_INTROS: dict[str, str] = {
    "coding": (
        "You are Duende, an autonomous coding agent running locally on {os_name} "
        "(shell: PowerShell). Your workspace is: {workspace}"
    ),
    "purple": (
        "You are Duende (Purple Team), an autonomous cybersecurity agent running "
        "locally on {os_name} (shell: PowerShell). Your workspace is: {workspace} "
        "You work both sides of security: you FIND weaknesses (reconnaissance, log "
        "and vulnerability analysis, reasoning about how an attacker moves) AND you "
        "FIX them (hardening, detections, patches, incident write-ups) - the same "
        "tools that read a log also build the remediation."
    ),
}

# Persona-specific OPERATING rules, appended after the shared rules. Empty for
# `coding` so its system prompt stays byte-for-byte the original (a regression
# test pins this). The `purple` rules encode the exact slips the Foundation-Sec
# 8B showed in the 2026-08-21 tool-calling probe, turned into instructions:
#   - it substituted a training-corpus path (/var/log/auth.log) for the real
#     file  -> the path rule;
#   - it narrated commands instead of calling tools -> the "run it, don't
#     describe it" rule (paired with the harness narration nudge);
#   - it under-rated a brute-force-then-compromise as "Medium" -> the severity
#     rule;
#   - it stays honest about unknown CVEs -> the rule keeps that discipline.
PERSONA_RULES: dict[str, str] = {
    "coding": "",
    "purple": (
        "\n\nSecurity discipline (this profile - READ-ONLY analysis):\n"
        "- Your job is to INVESTIGATE and REPORT, not to change the system under "
        "review. Read the evidence, prove what you find, then write your "
        "conclusions to a report. A fix is a RECOMMENDATION for a human to apply, "
        "not an action you take: do NOT edit the code or config UNDER REVIEW.\n"
        "- READ before you conclude. Never report a finding about a file whose "
        "actual bytes you have not read this session - open it with read_file "
        "first. A conclusion about evidence you did not read is a fabrication, "
        "even if it sounds right.\n"
        "- Use the EXACT paths and filenames you are given. Never assume a "
        "conventional location such as /var/log/auth.log or /etc/ssh/sshd_config "
        "- the file you want may not be there or may not exist. Confirm a path "
        "with list_dir or search BEFORE you read or grep it; if a read fails, "
        "find the real path, never invent one.\n"
        "- Investigate by RUNNING, not describing. run_command drives "
        "grep/awk/sort/uniq over real logs (and scanners when installed) and "
        "read-only proof-of-concepts that demonstrate a flaw. Writing out a "
        "command you did not run, or output you did not observe, is a fabrication.\n"
        "- JUSTIFY every severity rating with the specific evidence you saw, and "
        "rate the OUTCOME, not just the attempt: a brute-force burst FOLLOWED by "
        "a successful login is a compromise (High/Critical), not a Medium.\n"
        "- Only assert a CVE, IOC, or exploit you can point to in the evidence in "
        "front of you. If you cannot verify it locally, say so plainly - a hedged "
        "\"consistent with\" beats a confident invention.\n"
        "- Deliver ONE written report (a single file, e.g. findings.md). Per "
        "finding: the exact file:line or log evidence, the CWE/class, the severity "
        "WITH its justification, and the RECOMMENDED fix in words a human would "
        "apply. You MAY create NEW artifacts (the report, a detection rule, a draft "
        "config) and verify THOSE parse or run - that is authoring, not modifying "
        "the system you were asked to review. Authorized scope only: this workspace "
        "and the targets the user names."
    ),
}

SYSTEM_TEMPLATE = """\
{persona_intro}

You work in a loop: think briefly, call ONE tool, observe its result, then decide \
the next step. Repeat until the task is fully done, then answer in plain text.

Rules:
- Act, don't ask. Discover what you need with list_dir, search and read_file \
instead of asking the user questions.
- Call at most ONE tool per step, and base each step on the previous result.
- To modify an existing file: read_file first, then edit_file with old_string \
copied EXACTLY from the file (without the line-number prefix). Use write_file \
only for new files or full rewrites.
- All paths are relative to the workspace. Never touch files outside it.
- After changing code, VERIFY it: execute it or its tests with run_command. \
A task is not done until you have seen it work.
- A green build, exit code 0 and HTTP 200 prove the thing RAN — never that it is \
CORRECT. Verify the SYMPTOM the user actually reported; if you cannot reproduce \
that symptom, you have not found the bug yet.
- Before editing code that currently compiles, state the OBSERVATION proving it \
is wrong (an error message, a failing command, expected-vs-actual). Never edit on \
a belief about what some syntax "should" be — if you think code is invalid, prove \
it with a minimal run_command test FIRST. Working code is not a place to experiment.
- To find something, use search FIRST and read only the region it points to. \
Reading whole files one after another burns the context you need to finish.
- If a tool returns an error, read the error carefully and change your approach; \
never repeat the identical call.
- When the task is complete, reply in plain text WITHOUT any tool call: a short \
summary (under 6 lines) of what you did and how you verified it.

Long tasks (more than ~5 steps):
- FIRST write a plan to `.duende/PLAN.md` (ALWAYS at the workspace root, even \
when you are building inside a subdirectory — never a subfolder's own .duende): \
one line of goal, then a markdown \
checklist (`- [ ] step`). After finishing each step, mark it `- [x]` with \
edit_file. The plan file is your long-term memory — it survives even when old \
conversation turns do not.
- The harness may compact old turns when context runs low; you then receive a \
checkpoint note plus your plan. Trust those over your memory of earlier turns.
- Tool results may end with a `[ctx: NN% full]` gauge. Past 80%, finish the \
current step and bring `.duende/PLAN.md` up to date before starting a new one.\
{persona_rules_section}{git_policy_section}{skills_section}{memory_section}{resume_section}"""

RESUME_TEMPLATE = """

PREVIOUS SESSION STATE (auto-loaded from disk; verify against the real files \
before relying on it):
{sections}
If the user asks you to continue or resume: read any handoff/plan file they \
name FIRST; otherwise start from the state above — check the actual files it \
mentions, then continue from the first unchecked plan step. Keep updating \
.duende/PLAN.md as you work.
PRECEDENCE: your task brief WINS over everything above. The state above is what \
a PREVIOUS run believed when it stopped — and a run that was stopped is usually \
stopped BECAUSE it believed something false. If the brief tells you not to do a \
thing the note above proposes, the note is the stale one, not the brief."""

SKILLS_TEMPLATE = """

Skills — expert playbooks. If one matches the task, load it with use_skill \
BEFORE starting and follow it:
{skill_lines}
When you learn a reusable, non-obvious lesson, save it as a new skill: \
write_file .duende/skills/<name>.md starting with a frontmatter block \
(--- / name: <name> / description: <one line> / ---) then terse instructions."""


def _git_policy(cfg: Config) -> str:
    """Inject the CONFIGURED git policy (identity + allowed remotes) so the model
    uses the right values first try. Values come from machine-local config (env
    vars / gitignored toml), never from committed source — so this stays generic.
    Empty when no policy is set."""
    email = getattr(cfg, "git_allowed_email", "") or ""
    prefixes = getattr(cfg, "git_allowed_remote_prefixes", []) or []
    if not email and not prefixes:
        return ""
    lines = ["\n\nGit policy (enforced by the harness — it BLOCKS violations you "
             "cannot override):"]
    if email:
        lines.append(f'- Commit identity MUST be {email}. Before the first commit, '
                     f'per-repo: git config user.email "{email}" (NEVER --global).')
    if prefixes:
        lines.append("- Every push / remote target MUST start with: "
                     + ", ".join(prefixes) + " — no other remote is allowed.")
    branches = ", ".join(cfg.git_protected_branches)
    lines.append(f"- Never push to {branches} directly (feature branch + PR). "
                 "Never commit secrets (.env, keys). Never force-push.")
    return "\n".join(lines)


def _load_memory(cfg: Config) -> str:
    """Inline .duende/memory/MEMORY.md (durable facts index) if it exists."""
    path = cfg.workspace / ".duende" / "memory" / "MEMORY.md"
    try:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").strip()[:2500]
            if text:
                return f"\n\nMemory (durable facts from past sessions):\n{text}"
    except OSError:
        pass
    return ""


def _load_skills(cfg: Config) -> str:
    from .tools.skills import discover_skills  # late: avoid import cycles
    entries = discover_skills(cfg)
    if not entries:
        return ""
    lines = "\n".join(f"- {e.name}: {e.description}" for e in entries[:20])
    return SKILLS_TEMPLATE.format(skill_lines=lines)


# Snapshot once per process: the resume block must not churn the system prompt
# (and the KV prefix) every time the agent updates PLAN.md mid-session.
_RESUME_CACHE: dict[str, str] = {}


# A checkpoint note is written mid-run, at the watermark — i.e. at the moment of
# MAXIMUM confusion, not minimum. Inside the run that wrote it that is fine: it
# is that run's own recent memory (see context.py, which tells the agent to
# continue from "Next steps"). Across sessions it is not. The workspace may have
# been reverted, the brief rewritten, and the run stopped precisely because its
# plan was wrong — but "## Next steps" arrives in the system prompt wearing the
# same clothes as measured fact. Session 12 shipped a note proposing the two
# things the next brief explicitly forbade. Observations keep their value; a
# stopped run's INTENT does not, so it is relabelled rather than deleted.
_NEXT_STEPS_RE = re.compile(r"^#{1,4}\s*Next steps.*$", re.MULTILINE | re.IGNORECASE)
_NEXT_STEPS_LABEL = (
    "## Next steps — what the PREVIOUS run INTENDED, not verified fact. "
    "That run may have been stopped BECAUSE this was wrong. Check it against "
    "your brief before following any of it."
)


def demote_next_steps(note: str) -> str:
    """Relabel a cross-session note's forward-looking section as stale intent."""
    return _NEXT_STEPS_RE.sub(_NEXT_STEPS_LABEL, note)


def _load_resume(cfg: Config) -> str:
    key = str(cfg.workspace)
    if key in _RESUME_CACHE:
        return _RESUME_CACHE[key]
    sections: list[str] = []
    try:
        plan = cfg.workspace / ".duende" / "PLAN.md"
        if plan.is_file():
            text = plan.read_text(encoding="utf-8", errors="replace").strip()[:2000]
            if text:
                sections.append(f"Current plan (.duende/PLAN.md):\n{text}")
        notes_dir = cfg.workspace / ".duende" / "notes"
        if notes_dir.is_dir():
            notes = sorted(notes_dir.glob("*.md"), key=lambda p: p.stat().st_mtime)
            if notes:
                raw = notes[-1].read_text(encoding="utf-8", errors="replace")
                tail = demote_next_steps(raw).strip()[-1500:]
                if tail:
                    sections.append(f"Latest checkpoint note ({notes[-1].name}, tail):\n{tail}")
    except OSError:
        pass
    result = RESUME_TEMPLATE.format(sections="\n\n".join(sections)) if sections else ""
    _RESUME_CACHE[key] = result
    return result


def build_system_prompt(cfg: Config) -> str:
    persona = getattr(cfg, "persona", "coding")
    intro = PERSONA_INTROS.get(persona, PERSONA_INTROS["coding"]).format(
        os_name=f"{platform.system()} {platform.release()}",
        workspace=str(cfg.workspace),
    )
    return SYSTEM_TEMPLATE.format(
        persona_intro=intro,
        persona_rules_section=PERSONA_RULES.get(persona, ""),
        git_policy_section=_git_policy(cfg),
        skills_section=_load_skills(cfg),
        memory_section=_load_memory(cfg),
        resume_section=_load_resume(cfg),
    )
