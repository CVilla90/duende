"""Tests for first-use git account setup: detection parsing, config resolution,
persistence, and the agent trigger. Hermetic — no real gh/git/ssh required
(detect_accounts is monkeypatched where the agent calls it)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende import config, git_policy
from duende.agent import Agent
from duende.config import Config
from duende.git_guard import needs_policy


# ------------------------------------------------------------------ fakes
class FakeBackend:
    def __init__(self, replies=None):
        self.replies = list(replies or [])
        self.model = "fake"
        self.think = None

    def chat(self, *a, **k):
        return self.replies.pop(0)


class FakeUI:
    def __init__(self, choice=None):
        self.choice = choice
        self.calls = 0

    def setup_git_policy(self, candidates):
        self.calls += 1
        return self.choice


@pytest.fixture(autouse=True)
def _clean_git_env(monkeypatch):
    monkeypatch.delenv("DUENDE_GIT_EMAIL", raising=False)
    monkeypatch.delenv("DUENDE_GIT_REMOTE_PREFIXES", raising=False)


# --------------------------------------------------------- prefix parsing
def test_prefix_from_url():
    f = git_policy._prefix_from_url
    assert f("git@github-personal:acme/duende.git") == "git@github-personal:acme/"
    assert f("git@github.com:owner/repo.git") == "git@github.com:owner/"
    assert f("https://github.com/owner/repo.git") == "https://github.com/owner/"
    assert f("ssh://git@host.io/owner/repo.git") == "ssh://git@host.io/owner/"
    assert f("not-a-url") == ""


# --------------------------------------------------------- needs_policy
@pytest.mark.parametrize("cmd,expected", [
    ('git commit -m "x"', True),
    ("git push origin main", True),
    ("git remote add origin git@github.com:x/y.git", True),
    ("git remote set-url origin git@github.com:x/y.git", True),
    ("git config user.email a@b.com", True),
    ("cd sub; git commit -m x", True),
    ("git status", False),
    ("git add .", False),
    ("git init", False),
    ("git config user.name Dev", False),
    ("git log --oneline", False),
    ("python x.py", False),
])
def test_needs_policy(cmd, expected):
    assert needs_policy(cmd) is expected


# --------------------------------------------------- persistence + resolution
def _patch_user_config(monkeypatch, path):
    monkeypatch.setattr(config, "USER_CONFIG_PATH", path)
    monkeypatch.setattr(git_policy, "USER_CONFIG_PATH", path)


def test_save_and_load_user_policy(tmp_path, monkeypatch):
    _patch_user_config(monkeypatch, tmp_path / "config.toml")
    git_policy.save_policy("dev@example.com", ["git@github-personal:acme/"])
    cfg = config.load_config(tmp_path)  # workspace has no duende.toml
    assert cfg.git_allowed_email == "dev@example.com"
    assert cfg.git_allowed_remote_prefixes == ["git@github-personal:acme/"]


def test_workspace_toml_overrides_user_config(tmp_path, monkeypatch):
    _patch_user_config(monkeypatch, tmp_path / "config.toml")
    git_policy.save_policy("user@example.com", ["git@x:user/"])
    (tmp_path / "duende.toml").write_text(
        'git_allowed_email = "ws@example.com"\n', encoding="utf-8")
    cfg = config.load_config(tmp_path)
    assert cfg.git_allowed_email == "ws@example.com"


def test_env_overrides_everything(tmp_path, monkeypatch):
    _patch_user_config(monkeypatch, tmp_path / "config.toml")
    git_policy.save_policy("file@example.com", ["git@x:file/"])
    monkeypatch.setenv("DUENDE_GIT_EMAIL", "env@example.com")
    monkeypatch.setenv("DUENDE_GIT_REMOTE_PREFIXES", "git@x:env/, git@y:env2/")
    cfg = config.load_config(tmp_path)
    assert cfg.git_allowed_email == "env@example.com"
    assert cfg.git_allowed_remote_prefixes == ["git@x:env/", "git@y:env2/"]


def test_save_policy_merges_existing_keys(tmp_path, monkeypatch):
    p = tmp_path / "config.toml"
    p.write_text('num_ctx = 4096\n', encoding="utf-8")
    _patch_user_config(monkeypatch, p)
    git_policy.save_policy("dev@example.com", ["git@x:a/"])
    cfg = config.load_config(tmp_path)
    assert cfg.num_ctx == 4096                       # pre-existing key survives
    assert cfg.git_allowed_email == "dev@example.com"


# -------------------------------------------------------- agent trigger
def test_run_git_setup_applies_and_persists(tmp_path, monkeypatch):
    _patch_user_config(monkeypatch, tmp_path / "config.toml")
    monkeypatch.setattr(git_policy, "detect_accounts", lambda cfg: [])
    cfg = Config(workspace=tmp_path)
    ui = FakeUI(choice=("dev@example.com", ["git@github-personal:acme/"], True))
    agent = Agent(cfg, FakeBackend(), ui)
    assert agent._git_setup_needed()
    agent._run_git_setup()
    assert ui.calls == 1
    assert cfg.git_allowed_email == "dev@example.com"
    assert cfg.git_allowed_remote_prefixes == ["git@github-personal:acme/"]
    assert not agent._git_setup_needed()                    # asked once
    assert (tmp_path / "config.toml").is_file()             # persisted
    # and the policy is now injected into the system prompt
    assert "dev@example.com" in agent.messages[0]["content"]


def test_run_git_setup_session_only_not_persisted(tmp_path, monkeypatch):
    _patch_user_config(monkeypatch, tmp_path / "config.toml")
    monkeypatch.setattr(git_policy, "detect_accounts", lambda cfg: [])
    cfg = Config(workspace=tmp_path)
    ui = FakeUI(choice=("dev@example.com", ["git@x:a/"], False))
    agent = Agent(cfg, FakeBackend(), ui)
    agent._run_git_setup()
    assert cfg.git_allowed_email == "dev@example.com"
    assert not (tmp_path / "config.toml").is_file()         # NOT saved


def test_git_setup_declined_leaves_generic(tmp_path, monkeypatch):
    monkeypatch.setattr(git_policy, "detect_accounts", lambda cfg: [])
    cfg = Config(workspace=tmp_path)
    agent = Agent(cfg, FakeBackend(), FakeUI(choice=None))
    agent._run_git_setup()
    assert cfg.git_allowed_email == ""                      # unset
    assert not agent._git_setup_needed()                    # asked once, no nag


def test_git_setup_not_needed_when_configured(tmp_path):
    cfg = Config(workspace=tmp_path, git_allowed_email="x@y.com")
    assert not Agent(cfg, FakeBackend(), FakeUI())._git_setup_needed()


def test_git_setup_not_needed_yolo(tmp_path):
    cfg = Config(workspace=tmp_path, yolo=True)
    assert not Agent(cfg, FakeBackend(), FakeUI())._git_setup_needed()


def test_git_setup_not_needed_without_ui_hook(tmp_path):
    class NoHookUI:
        pass
    cfg = Config(workspace=tmp_path)
    assert not Agent(cfg, FakeBackend(), NoHookUI())._git_setup_needed()
