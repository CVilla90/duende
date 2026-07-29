"""Git-guard unit tests: policy-driven, PII-free, no shelling out.

Every classify() case injects a FakeResolver and an explicit policy Config, so
these never touch a real git repo and carry no personal data. Run:
venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende import git_guard
from duende.config import Config
from duende.permissions import (
    RISK_CAUTION, RISK_DANGER, RISK_SAFE, shell_permission,
)

# Generic example values — NOT anyone's real account.
ALLOWED_EMAIL = "dev@example.com"
OTHER_EMAIL = "someone@corp.example"
PREFIX = "git@github-personal:acme/"
ALLOWED_REMOTE = "git@github-personal:acme/demo.git"
BAD_REMOTE = "git@github-work:corp/secret.git"
HTTPS = "https://github.com/other/repo.git"


def policy_cfg(**kw):
    base = dict(git_allowed_email=ALLOWED_EMAIL, git_allowed_remote_prefixes=[PREFIX])
    base.update(kw)
    return Config(**base)


class FakeResolver:
    def __init__(self, remotes=None, branch="feature/x",
                 email=ALLOWED_EMAIL, staged=None):
        self.remotes = remotes if remotes is not None else {"origin": ALLOWED_REMOTE}
        self.branch = branch
        self.email = email
        self.staged = staged or []

    def remote_url(self, alias):
        return self.remotes.get(alias)

    def current_branch(self):
        return self.branch

    def local_email(self):
        return self.email

    def staged_files(self):
        return list(self.staged)


def cf(command, resolver=None, cfg=None):
    return git_guard.classify(cfg or policy_cfg(), command, resolver or FakeResolver())


# ----------------------------------------------------------------- read/no-op
@pytest.mark.parametrize("command", [
    "git status", "git log --oneline -5", "git diff HEAD~1", "git remote -v",
    "git branch", "git config user.email", "git log --oneline | Select-String fix",
    "python foo.py", "npm install",
])
def test_reads_and_nongit_are_not_blocked(command):
    v = cf(command)
    assert v is None or (v.risk == RISK_CAUTION and not v.hard_block)


def test_disabled_guard_returns_none():
    cfg = policy_cfg(git_guard_enabled=False)
    assert git_guard.classify(cfg, "git push origin main", FakeResolver()) is None


# ---------------------------------------------------------------------- push
def test_push_allowed_feature_branch_is_caution():
    v = cf("git push origin feature/x")
    assert v is not None and v.risk == RISK_CAUTION and not v.hard_block
    assert "allowed ✓" in v.announce

def test_push_to_disallowed_remote_hard_blocks():
    v = cf("git push work HEAD", FakeResolver(remotes={"work": BAD_REMOTE}))
    assert v.hard_block and "not an allowed push target" in v.why

def test_push_to_https_url_hard_blocks():
    v = cf(f"git push {HTTPS} feature/x")
    assert v.hard_block

def test_push_to_main_hard_blocks():
    v = cf("git push origin main", FakeResolver(branch="main"))
    assert v.hard_block and "protected branch" in v.why

def test_push_current_branch_main_hard_blocks():
    v = cf("git push", FakeResolver(branch="master"))
    assert v.hard_block and "protected" in v.why

def test_push_refspec_to_main_hard_blocks():
    v = cf("git push origin feature/x:main")
    assert v.hard_block

def test_force_push_is_danger():
    v = cf("git push --force origin feature/x")
    assert v.risk == RISK_DANGER

def test_force_with_lease_is_danger():
    v = cf("git push --force-with-lease origin feature/x")
    assert v.risk == RISK_DANGER

def test_push_with_wrong_identity_hard_blocks():
    v = cf("git push origin feature/x", FakeResolver(email=OTHER_EMAIL))
    assert v.hard_block and "not the allowed identity" in v.why

def test_push_unresolvable_remote_is_not_hard_block():
    v = cf("git push origin feature/x", FakeResolver(remotes={}))
    assert not v.hard_block


# -------------------------------------------------------------------- commit
def test_commit_allowed_identity_is_caution():
    v = cf('git commit -m "feat: thing"')
    assert v.risk == RISK_CAUTION and not v.hard_block

def test_commit_unset_local_email_hard_blocks():
    v = cf('git commit -m "x"', FakeResolver(email=None))
    assert v.hard_block and "UNSET" in v.why

def test_commit_wrong_email_hard_blocks():
    v = cf('git commit -m "x"', FakeResolver(email=OTHER_EMAIL))
    assert v.hard_block and "not the allowed identity" in v.why

def test_commit_with_staged_secret_hard_blocks():
    v = cf('git commit -m "x"', FakeResolver(staged=["src/app.py", ".env"]))
    assert v.hard_block and ".env" in v.why

def test_commit_staged_nested_env_hard_blocks():
    v = cf('git commit -m "x"', FakeResolver(staged=["config/.env.production"]))
    assert v.hard_block


# ----------------------------------------------------------------------- add
def test_add_explicit_secret_hard_blocks():
    assert cf("git add .env").hard_block

def test_add_pem_key_hard_blocks():
    assert cf("git add certs/server.pem").hard_block

def test_add_bulk_dot_is_caution():
    v = cf("git add .")
    assert v.risk == RISK_CAUTION and not v.hard_block


# -------------------------------------------------------------------- remote
def test_remote_add_allowed_is_caution():
    v = cf(f"git remote add origin {ALLOWED_REMOTE}")
    assert v.risk == RISK_CAUTION and not v.hard_block

def test_remote_add_disallowed_hard_blocks():
    assert cf(f"git remote add origin {BAD_REMOTE}").hard_block

def test_remote_set_url_disallowed_hard_blocks():
    assert cf(f"git remote set-url origin {BAD_REMOTE}").hard_block

def test_remote_listing_is_read():
    assert cf("git remote -v") is None
    assert cf("git remote show origin") is None


# -------------------------------------------------------------------- config
def test_config_global_hard_blocks():
    v = cf(f"git config --global user.email {ALLOWED_EMAIL}")
    assert v.hard_block and "GLOBAL" in v.why

def test_config_local_allowed_email_is_caution():
    v = cf(f"git config user.email {ALLOWED_EMAIL}")
    assert v.risk == RISK_CAUTION and not v.hard_block

def test_config_local_wrong_email_hard_blocks():
    v = cf(f"git config user.email {OTHER_EMAIL}")
    assert v.hard_block and "not the allowed identity" in v.why


# --------------------------------------------------------------------- quoting
# Shell quoting is ORDINARY syntax. Comparing the quoted token blocked a CORRECT
# command live twice (2026-07-22, 2026-07-24), costing the agent wasted steps —
# and worse, let a quoted secret path slip PAST the add rail.
@pytest.mark.parametrize("quoted", [
    f'git config user.email "{ALLOWED_EMAIL}"',
    f"git config user.email '{ALLOWED_EMAIL}'",
])
def test_quoted_allowed_email_is_not_blocked(quoted):
    v = cf(quoted)
    assert not v.hard_block

@pytest.mark.parametrize("quoted", [
    f'git config user.email "{OTHER_EMAIL}"',
    f"git config user.email '{OTHER_EMAIL}'",
])
def test_quoted_wrong_email_still_hard_blocks(quoted):
    assert cf(quoted).hard_block

def test_quoted_secret_path_still_hard_blocks():
    assert cf('git add ".env"').hard_block
    assert cf("git add '.env'").hard_block

def test_quoted_disallowed_remote_still_hard_blocks():
    assert cf(f'git remote add origin "{BAD_REMOTE}"').hard_block

def test_quoted_allowed_remote_is_not_blocked():
    assert not cf(f'git remote add origin "{ALLOWED_REMOTE}"').hard_block

def test_quoted_push_to_main_still_hard_blocks():
    assert cf('git push origin "main"', FakeResolver(branch="main")).hard_block


# ------------------------------------------------------------ chaining & cd
def test_cd_prefix_stripped_then_push_to_main_blocks():
    v = cf("cd sandbox; git push origin main", FakeResolver(branch="main"))
    assert v.hard_block

def test_chained_add_secret_then_commit_hard_blocks():
    assert cf('git add .env; git commit -m "x"').hard_block

def test_worst_of_chain_wins():
    assert cf(f"git add .; git remote add origin {BAD_REMOTE}").hard_block


# --------------------------------------------- NO POLICY configured (generic)
# With no git_allowed_email / no remote prefixes, identity+remote rails are
# INERT, but the generic rails (protected branch, secrets, --global) still fire.
def test_no_policy_commit_any_identity_allowed():
    cfg = Config()  # defaults: no policy
    v = git_guard.classify(cfg, 'git commit -m "x"', FakeResolver(email=OTHER_EMAIL))
    assert not v.hard_block

def test_no_policy_push_any_remote_allowed():
    cfg = Config()
    v = git_guard.classify(cfg, "git push weird HEAD",
                           FakeResolver(remotes={"weird": BAD_REMOTE}))
    assert not v.hard_block

def test_no_policy_push_to_main_still_blocks():
    cfg = Config()
    v = git_guard.classify(cfg, "git push origin main", FakeResolver(branch="main"))
    assert v.hard_block and "protected" in v.why

def test_no_policy_secret_still_blocks():
    cfg = Config()
    v = git_guard.classify(cfg, "git add .env", FakeResolver())
    assert v.hard_block

def test_no_policy_config_global_still_blocks():
    cfg = Config()
    v = git_guard.classify(cfg, "git config --global user.name X", FakeResolver())
    assert v.hard_block


# ------------------------------------------------------------- block_reason
def test_block_reason_returns_string_for_hard_block():
    reason = git_guard.block_reason(
        policy_cfg(), "git push origin main", FakeResolver(branch="main"))
    assert reason and "protected" in reason

def test_block_reason_none_for_allowed():
    reason = git_guard.block_reason(
        policy_cfg(), "git push origin feature/x", FakeResolver())
    assert reason is None

def test_block_reason_none_for_reads():
    assert git_guard.block_reason(policy_cfg(), "git status", FakeResolver()) is None


# --------------------------------------------------- permissions integration
def test_shell_permission_prompts_for_git_write(monkeypatch):
    v = git_guard.GitVerdict(risk=RISK_CAUTION, announce="GIT COMMIT — identity: allowed ✓")
    monkeypatch.setattr(git_guard, "classify", lambda cfg, cmd, resolver=None: v)
    req = shell_permission(Config(permission_mode="auto"), 'git commit -m "x"')
    assert req is not None and req.risk == RISK_CAUTION
    assert "GIT COMMIT" in req.action and "run: git commit" in req.action

def test_shell_permission_silent_for_hard_block(monkeypatch):
    v = git_guard.GitVerdict(risk=RISK_DANGER, hard_block=True, why="bad remote")
    monkeypatch.setattr(git_guard, "classify", lambda cfg, cmd, resolver=None: v)
    assert shell_permission(Config(permission_mode="auto"), "git push work HEAD") is None

def test_shell_permission_danger_still_wins_over_git_rail():
    req = shell_permission(Config(permission_mode="auto"), "git reset --hard HEAD~1")
    assert req is not None and req.risk == RISK_DANGER

def test_shell_permission_git_read_stays_silent_auto():
    assert shell_permission(Config(permission_mode="auto"), "git status") is None
