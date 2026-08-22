"""Tests for the brain-profile system (Stage 1 of the Purple Team branch).

Hermetic: USER_CONFIG_PATH is redirected to a tmp file so the developer's real
~/.duende/config.toml (git policy etc.) never leaks in. Run:
  venv\\Scripts\\python -m pytest tests/test_profiles.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende import config
from duende.agent import Agent
from duende.config import Config, PROFILES, _apply_profile, load_config
from duende.prompts import PERSONA_INTROS, PERSONA_RULES, build_system_prompt


@pytest.fixture
def hermetic(monkeypatch, tmp_path):
    """Redirect the user config to an absent tmp path and give an empty
    workspace, so load_config sees only defaults + the chosen profile."""
    monkeypatch.setattr(config, "USER_CONFIG_PATH", tmp_path / "user.toml")
    return tmp_path


# --------------------------------------------------------------- coding = defaults
def test_coding_profile_is_the_dataclass_defaults():
    # The regression pin: `coding` must add nothing, so the profile machinery
    # cannot change qwen's behaviour.
    assert PROFILES["coding"] == {}


def test_default_load_is_coding_and_unchanged(hermetic):
    cfg = load_config(hermetic)
    d = Config()
    assert cfg.profile == "coding"
    assert cfg.persona == "coding"
    assert cfg.subtitle == ""
    for field in ("brain_model", "temperature", "top_p", "think", "num_ctx"):
        assert getattr(cfg, field) == getattr(d, field), field
    assert cfg.brain_model == "qwen3.6:35b"


# --------------------------------------------------------------- purple bundle
def test_purple_profile_applies_the_bundle(hermetic):
    cfg = load_config(hermetic, profile="purple")
    assert cfg.profile == "purple"
    assert cfg.persona == "purple"
    assert cfg.subtitle == "Purple Team"
    assert cfg.brain_model == "foundation-sec:agent"
    assert cfg.temperature == 0.2
    assert cfg.top_p == 0.9
    assert cfg.think is False          # Foundation-Sec has no thinking channel
    assert cfg.num_ctx == 12288        # measured max that stays 100% GPU on 8GB


# --------------------------------------------------------------- persona prompts
def test_persona_intro_switches():
    coding = build_system_prompt(load_config_hermetic("coding"))
    purple = build_system_prompt(load_config_hermetic("purple"))
    assert "autonomous coding agent" in coding
    assert "Purple Team" not in coding
    assert "Purple Team" in purple
    assert "cybersecurity agent" in purple


def load_config_hermetic(profile):
    # tiny helper so the persona test doesn't need the fixture's tmp workspace
    c = Config(profile=profile, persona=profile)
    return c


def test_unknown_persona_falls_back_to_coding():
    c = Config(persona="does-not-exist")
    # falls back rather than raising a KeyError on .format()
    assert "autonomous coding agent" in build_system_prompt(c)


# --------------------------------------------------------------- toml selection
def test_workspace_toml_can_select_profile(hermetic):
    (hermetic / "duende.toml").write_text('profile = "purple"\n', encoding="utf-8")
    cfg = load_config(hermetic)                 # no CLI arg
    assert cfg.profile == "purple"
    assert cfg.brain_model == "foundation-sec:agent"


def test_cli_profile_wins_over_toml(hermetic):
    (hermetic / "duende.toml").write_text('profile = "purple"\n', encoding="utf-8")
    cfg = load_config(hermetic, profile="coding")
    assert cfg.profile == "coding"
    assert cfg.brain_model == "qwen3.6:35b"


def test_toml_field_still_overrides_the_bundle(hermetic):
    # A profile is a starting bundle; an explicit field in toml wins (later wins).
    (hermetic / "duende.toml").write_text(
        'profile = "purple"\nnum_ctx = 8192\n', encoding="utf-8"
    )
    cfg = load_config(hermetic)
    assert cfg.profile == "purple"
    assert cfg.brain_model == "foundation-sec:agent"   # from the bundle
    assert cfg.num_ctx == 8192                         # overridden by toml


def test_unknown_toml_profile_falls_back_to_coding(hermetic):
    (hermetic / "duende.toml").write_text('profile = "nope"\n', encoding="utf-8")
    cfg = load_config(hermetic)
    assert cfg.profile == "coding"
    assert cfg.brain_model == "qwen3.6:35b"


# --------------------------------------------------------------- persona rules (Stage 2)
def test_coding_persona_rules_are_empty():
    # The regression pin, mirrored for the rules block: coding must add nothing,
    # so its system prompt stays byte-for-byte the original.
    assert PERSONA_RULES["coding"] == ""


def test_purple_prompt_carries_the_measured_rules():
    purple = build_system_prompt(load_config_hermetic("purple"))
    assert "Security discipline" in purple
    assert "/var/log/auth.log" in purple          # the path-hallucination rule
    assert "rate the OUTCOME" in purple           # the severity-justification rule
    assert "did not run" in purple or "not a done one" in purple  # run-it rule


def test_purple_is_a_read_only_analysis_persona():
    """Q4 (EVAL Session 18): the 8B can't sequence a multi-step fix, so the profile
    is narrowed to investigate-and-report - it must NOT patch the code under review."""
    purple = build_system_prompt(load_config_hermetic("purple"))
    assert "READ-ONLY" in purple
    assert "RECOMMENDATION" in purple              # a fix is recommended, not applied
    assert "UNDER REVIEW" in purple                # don't edit the reviewed system
    assert "READ before you conclude" in purple    # the read-avoidance rule


def test_coding_prompt_has_no_security_block():
    coding = build_system_prompt(load_config_hermetic("coding"))
    assert "Security discipline" not in coding


# ------------------------------------------------- profile RESET on re-apply (Stage 2)
def test_reapplying_coding_restores_defaults_from_purple():
    """The live-switch bug: coding's bundle is EMPTY, so switching purple->coding
    must reset the fields purple changed - not leave purple's model in place."""
    d = Config()
    cfg = Config()
    _apply_profile(cfg, "purple")
    assert cfg.brain_model == "foundation-sec:agent"
    _apply_profile(cfg, "coding")
    assert cfg.profile == "coding"
    for f in ("brain_model", "temperature", "top_p", "think", "num_ctx",
              "persona", "subtitle"):
        assert getattr(cfg, f) == getattr(d, f), f


def test_apply_profile_is_idempotent_on_a_fresh_config():
    """The reset must not disturb the load path: a fresh Config already holds the
    defaults, so applying a bundle is the same as before the reset was added."""
    a, b = Config(), Config()
    _apply_profile(b, "purple")
    _apply_profile(a, "purple")
    _apply_profile(a, "purple")     # twice
    for f in ("brain_model", "temperature", "top_p", "think", "num_ctx",
              "persona", "subtitle", "profile"):
        assert getattr(a, f) == getattr(b, f), f


# ------------------------------------------------- live /profile switch (Stage 2)
class _Backend:
    def __init__(self):
        self.model = "qwen3.6:35b"
        self.num_ctx = 32768
        self.temperature = 0.6
        self.top_p = 0.95
        self.think = None


def _agent_on(cfg: Config) -> Agent:
    a = Agent.__new__(Agent)
    a.cfg = cfg
    a.backend = _Backend()
    a.tracer = None
    a.messages = [{"role": "system", "content": build_system_prompt(cfg)}]
    return a


def test_switch_to_purple_retargets_backend_and_persona(hermetic):
    agent = _agent_on(load_config(hermetic))          # coding
    agent.switch_profile("purple")
    b = agent.backend
    assert agent.cfg.profile == "purple"
    assert b.model == "foundation-sec:agent"
    assert b.num_ctx == 12288
    assert b.temperature == 0.2 and b.top_p == 0.9 and b.think is False
    sysmsg = agent.messages[0]["content"]
    assert "Purple Team" in sysmsg and "Security discipline" in sysmsg


def test_switch_back_to_coding_restores_the_qwen_brain(hermetic):
    agent = _agent_on(load_config(hermetic))
    agent.switch_profile("purple")
    agent.switch_profile("coding")
    b = agent.backend
    assert agent.cfg.profile == "coding"
    assert b.model == "qwen3.6:35b"
    assert b.num_ctx == 32768
    assert b.temperature == 0.6 and b.top_p == 0.95 and b.think is None
    sysmsg = agent.messages[0]["content"]
    assert "Purple Team" not in sysmsg and "Security discipline" not in sysmsg


# --------------------------------------------------- /profile command wiring
def test_profile_slash_command_is_registered_and_dispatches(hermetic):
    from duende.cli import COMMANDS

    assert "/profile" in COMMANDS
    agent = _agent_on(load_config(hermetic))          # coding
    calls = {}

    def fake_switch(name):
        calls["name"] = name
        agent.cfg.profile = name
        agent.cfg.subtitle = "Purple Team" if name == "purple" else ""
        agent.backend.model = "foundation-sec:agent" if name == "purple" else "qwen3.6:35b"

    agent.switch_profile = fake_switch          # type: ignore[method-assign]
    COMMANDS["/profile"].run(agent, None, None, "purple")
    assert calls["name"] == "purple"


# --------------------------------------------------- inline skills (Stage 3)
def test_purple_enables_inline_skills_coding_does_not(hermetic):
    assert load_config(hermetic, profile="purple").inline_skills is True
    assert load_config(hermetic).inline_skills is False


def test_switch_back_to_coding_clears_inline_skills(hermetic):
    agent = _agent_on(load_config(hermetic))
    agent.switch_profile("purple")
    assert agent.cfg.inline_skills is True
    agent.switch_profile("coding")
    assert agent.cfg.inline_skills is False


def test_skill_body_strips_frontmatter(tmp_path):
    from duende.tools.skills import SkillEntry, skill_body
    p = tmp_path / "s.md"
    p.write_text("---\nname: s\ndescription: d\n---\nPLAYBOOK LINE ONE\n", encoding="utf-8")
    body = skill_body(SkillEntry("s", "d", p))
    assert "PLAYBOOK LINE ONE" in body
    assert "description:" not in body


def _agent_with_skills(tmp_path, inline: bool) -> Agent:
    sk = tmp_path / ".duende" / "skills"
    sk.mkdir(parents=True)
    (sk / "soc-log-triage.md").write_text(
        "---\nname: soc-log-triage\ndescription: triage a security auth log for "
        "compromise\n---\nFIND THE REAL FILE FIRST then count by source IP.\n",
        encoding="utf-8",
    )
    a = Agent.__new__(Agent)
    a.cfg = Config(workspace=tmp_path, inline_skills=inline)
    a.tracer = None
    a._skills_hinted = set()
    return a


def test_inline_hint_force_feeds_the_body(tmp_path):
    a = _agent_with_skills(tmp_path, inline=True)
    hint = a._skill_hint("triage this security auth log for compromise")
    assert hint is not None
    assert "FIND THE REAL FILE FIRST" in hint          # the body itself, inlined
    assert "soc-log-triage" in hint


def test_named_hint_when_inline_off(tmp_path):
    a = _agent_with_skills(tmp_path, inline=False)
    hint = a._skill_hint("triage this security auth log for compromise")
    assert hint is not None
    assert "use_skill" in hint                          # named, not inlined
    assert "FIND THE REAL FILE FIRST" not in hint
