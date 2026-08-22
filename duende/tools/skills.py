"""Skills: progressive-disclosure expert playbooks (Phase 3).

A skill is one markdown file in `.duende/skills/<name>.md`:

    ---
    name: verify-web-app
    description: Verify a web page actually works, headlessly
    ---
    <the playbook body>

One-line descriptions are injected into the system prompt (prompts.py);
`use_skill(name)` loads the body on demand — knowledge stays on disk until it
earns its context tokens. The agent authors NEW skills with plain write_file:
that self-extension loop is the core research question of the whole project.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from . import ToolDef, ToolError, register

SKILLS_SUBDIR = Path(".duende") / "skills"


@dataclass
class SkillEntry:
    name: str
    description: str
    path: Path


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Minimal '---' frontmatter parser: 'key: value' lines only."""
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta: dict[str, str] = {}
    for line in parts[1].splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip():
            meta[key.strip().lower()] = value.strip()
    return meta, parts[2].strip()


def seed_dir() -> Path:
    """The repo's `skills/` folder, derived from this package's own location."""
    return Path(__file__).resolve().parent.parent.parent / "skills"


def stale_skills(cfg: Config) -> list[str]:
    """Activated skills whose bytes differ from the repo seed of the same name.

    The trap this exists for, which has now cost two sessions:

      * S3 — the ACTIVATED copy of `prisma-7.md` was v1, without the §4b that
        had been added to the repo seed. The agent improvised exactly where the
        skill was silent and the session died one line from a green build. We
        read that as evidence for the skills thesis, and it was, but the direct
        cause was a stale file.
      * S13 — the `verify-interactive-app` improvements written from run 11's
        failure went into the seed; the next run loaded the workspace copy and
        never saw them.

    A skill is a FILE THAT IS COPIED, so it silently forks the moment the seed
    is edited, and nothing about a stale copy looks wrong from the inside.

    Divergence is not automatically an error — self-authored and per-project
    skills are a feature — so this reports rather than enforces, and only for
    names that exist in both places.
    """
    ws_dir = cfg.workspace / SKILLS_SUBDIR
    seeds = seed_dir()
    if not ws_dir.is_dir() or not seeds.is_dir():
        return []
    stale = []
    for path in sorted(ws_dir.glob("*.md")):
        seed = seeds / path.name
        if not seed.is_file():
            continue          # workspace-only skill: nothing to compare against
        try:
            # Normalise line endings before comparing. A CRLF/LF difference is
            # noise on Windows — the same file copied by a different tool — and
            # a warning that fires on it would be ignored within a day, which is
            # exactly how the goalpost rail went wrong in S10.
            if _normalised(seed) != _normalised(path):
                stale.append(path.name)
        except OSError:
            continue
    return stale


def _normalised(p: Path) -> str:
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def discover_skills(cfg: Config) -> list[SkillEntry]:
    skills_dir = cfg.workspace / SKILLS_SUBDIR
    if not skills_dir.is_dir():
        return []
    entries = []
    for path in sorted(skills_dir.glob("*.md")):
        try:
            meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue
        entries.append(SkillEntry(
            name=meta.get("name", path.stem),
            description=meta.get("description", "(no description)"),
            path=path,
        ))
    return entries


_STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "to", "in", "for", "with", "that",
    "this", "it", "its", "is", "are", "be", "on", "at", "by", "from", "as",
    "not", "no", "any", "all", "your", "you", "when", "what", "which", "was",
    "then", "than", "just", "only", "into", "them", "they", "have", "has",
    "use", "using", "make", "does", "did", "can", "will", "should", "must",
}


def _keywords(text: str) -> set[str]:
    words = re.split(r"[^a-z0-9]+", text.lower())
    return {w for w in words if len(w) >= 4 and w not in _STOPWORDS}


def match_skills(cfg: Config, text: str, limit: int = 3) -> list[SkillEntry]:
    """Skills whose name/description overlap the request, best first.

    Live, 2026-07-21: five relevant skills sat activated on disk and the agent
    called `use_skill` ZERO times across 41 tool calls — the system prompt's
    "load the matching skill first" line is necessary but not sufficient. So
    the harness does the matching itself and names the skill outright, rather
    than hoping a 35B remembers to look. Deliberately conservative: two
    content-word hits, or the skill name said outright, or nothing at all.
    """
    want = _keywords(text)
    if not want:
        return []
    entries = discover_skills(cfg)

    # A name token is a strong signal only if it belongs to ONE skill.
    # "prisma" identifies prisma-7; "verify" is shared by three skills and
    # identifies nothing, so it must not drag them all in.
    seen: dict[str, int] = {}
    for entry in entries:
        for tok in _keywords(entry.name):
            seen[tok] = seen.get(tok, 0) + 1

    lowered = text.lower()
    scored: list[tuple[int, SkillEntry]] = []
    for entry in entries:
        score = len(want & _keywords(f"{entry.name} {entry.description}"))
        if entry.name.lower() in lowered:
            score += 5  # named outright
        elif any(seen.get(tok) == 1 and tok in want for tok in _keywords(entry.name)):
            score += 4  # distinctive subject word, e.g. "prisma", "tailwind"
        if score >= 2:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1].name))
    return [entry for _, entry in scored[:limit]]


def skill_body(entry: SkillEntry) -> str:
    """The playbook body (frontmatter stripped). Used to INLINE a matched skill
    for a brain that won't call use_skill on its own — measured on the 8B, which
    ignored the hint and never fetched the skill (see Agent._skill_hint)."""
    _, body = _parse_frontmatter(
        entry.path.read_text(encoding="utf-8-sig", errors="replace")
    )
    return body


def _use_skill(cfg: Config, name: str) -> str:
    entries = discover_skills(cfg)
    for entry in entries:
        if entry.name.lower() == name.strip().lower():
            _, body = _parse_frontmatter(
                entry.path.read_text(encoding="utf-8-sig", errors="replace")
            )
            return f"SKILL '{entry.name}' loaded — follow these instructions:\n\n{body}"
    available = ", ".join(e.name for e in entries) or "(none yet)"
    raise ToolError(
        f"No skill named '{name}'. Available skills: {available}. "
        "You can create one with write_file (.duende/skills/<name>.md)."
    )


register(ToolDef(
    name="use_skill",
    description=(
        "Load a skill: an expert playbook for a specific kind of task. The "
        "available skills are listed in your system prompt. Load the matching "
        "skill BEFORE starting such a task and follow its instructions."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Skill name from the system-prompt list"},
        },
        "required": ["name"],
    },
    func=_use_skill,
))
