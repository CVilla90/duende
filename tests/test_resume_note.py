"""Cross-session resume must not launder a stopped run's guesses into fact.

Session 12 stopped run 10 for building on a false root cause ("DDA skips
cells"). Its checkpoint note survived on disk, and `_load_resume` injected the
note's "## Next steps" — *implement DDA raycast to fix gaps*, *fix camera
target* — into the NEXT run's system prompt, under the heading "PREVIOUS SESSION
STATE". The next run's brief forbade both by name. The workspace had been
reverted; the agent's inherited memory had not.

Inside one run a note is that run's own recent memory and "Next steps" is
exactly right (context.py). Across runs it is the intent of a process that was
usually stopped BECAUSE its intent was wrong. Observations survive the crossing;
intent gets relabelled.
"""

from __future__ import annotations

from pathlib import Path

from duende.config import Config
from duende.prompts import _RESUME_CACHE, _load_resume, build_system_prompt, demote_next_steps

RUN10_NOTE = """\
## Task
Continue Minecraft-clone without breaking existing functionality.

## Observed
- Blocks before break: 25133 (verify_minecraft_full.py)
- Blocks after break: 25132 (verify_minecraft_full.py)

## Hypotheses
- Raycast step size (0.05) causes gaps.

## Files touched
- src/game.js

## Next steps
1. Implement DDA raycast to fix gaps
2. Fix camera target (Babylon.js v9)
"""


def _workspace(tmp_path: Path, note: str = RUN10_NOTE, plan: str = "") -> Config:
    notes = tmp_path / ".duende" / "notes"
    notes.mkdir(parents=True)
    (notes / "20260725-212101.md").write_text(note, encoding="utf-8")
    if plan:
        (tmp_path / ".duende" / "PLAN.md").write_text(plan, encoding="utf-8")
    _RESUME_CACHE.clear()
    return Config(workspace=tmp_path)


def test_next_steps_heading_is_relabelled_as_intent():
    out = demote_next_steps(RUN10_NOTE)
    assert "## Next steps\n" not in out
    assert "PREVIOUS run INTENDED" in out
    assert "stopped BECAUSE this was wrong" in out


def test_the_steps_themselves_survive():
    # Relabel, do not delete: a stale plan is still evidence of what was tried.
    out = demote_next_steps(RUN10_NOTE)
    assert "Implement DDA raycast to fix gaps" in out
    assert "Fix camera target (Babylon.js v9)" in out


def test_observations_are_untouched():
    out = demote_next_steps(RUN10_NOTE)
    assert "- Blocks after break: 25132 (verify_minecraft_full.py)" in out
    assert "## Observed" in out
    assert "## Hypotheses" in out


def test_heading_variants_all_match():
    for heading in ("## Next steps", "### Next Steps", "# NEXT STEPS", "## Next steps:"):
        out = demote_next_steps(f"{heading}\n- do a thing\n")
        assert "PREVIOUS run INTENDED" in out, heading
        assert "- do a thing" in out, heading


def test_note_without_next_steps_is_unchanged():
    note = "## Observed\n- nothing to report\n"
    assert demote_next_steps(note) == note


def test_resume_section_carries_the_relabel(tmp_path):
    section = _load_resume(_workspace(tmp_path))
    assert "PREVIOUS run INTENDED" in section
    assert "## Next steps\n" not in section


def test_resume_section_states_brief_precedence(tmp_path):
    section = _load_resume(_workspace(tmp_path))
    assert "PRECEDENCE" in section
    assert "brief WINS" in section


def test_system_prompt_ships_the_precedence_rule(tmp_path):
    # The resume block lives in the SYSTEM prompt, which compaction never prunes
    # — the one place where prose does outlive a long run.
    cfg = _workspace(tmp_path, plan="- [ ] finish the thing\n")
    prompt = build_system_prompt(cfg)
    assert "PRECEDENCE" in prompt
    assert "finish the thing" in prompt
    assert "PREVIOUS run INTENDED" in prompt


def test_no_notes_means_no_resume_section(tmp_path):
    (tmp_path / ".duende").mkdir(parents=True)
    _RESUME_CACHE.clear()
    assert _load_resume(Config(workspace=tmp_path)) == ""
