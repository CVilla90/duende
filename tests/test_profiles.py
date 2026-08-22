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
from duende.config import Config, PROFILES, load_config
from duende.prompts import PERSONA_INTROS, build_system_prompt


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
