"""gh-guard unit tests: policy-driven, PII-free, no shelling out.

Every classify() case injects a FakeResolver and an explicit policy Config, so
these never touch a real gh install and carry no personal data. Run:
venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende import gh_guard
from duende.config import Config
from duende.permissions import RISK_CAUTION, RISK_DANGER, shell_permission

# Generic example values — NOT anyone's real account.
OWNER = "acme"
OTHER = "othercorp"
PREFIX = f"git@github-personal:{OWNER}/"


def policy_cfg(**kw):
    base = dict(git_allowed_email="dev@example.com",
                git_allowed_remote_prefixes=[PREFIX])
    base.update(kw)
    return Config(**base)


class FakeResolver:
    def __init__(self, active=OWNER, origin=OWNER):
        self.active = active
        self.origin = origin

    def active_account(self):
        return self.active

    def origin_owner(self):
        return self.origin


def cf(command, resolver=None, cfg=None):
    return gh_guard.classify(cfg or policy_cfg(), command, resolver or FakeResolver())


# ------------------------------------------------------------- owner derivation
@pytest.mark.parametrize("prefix,expected", [
    ("git@github-personal:acme/", "acme"),
    ("git@github.com:acme/", "acme"),
    ("https://github.com/acme/", "acme"),
    ("https://github.com/acme", "acme"),
])
def test_allowed_owner_parsing(prefix, expected):
    cfg = Config(git_allowed_remote_prefixes=[prefix])
    assert gh_guard.allowed_owner(cfg) == expected


def test_allowed_owner_none_without_policy():
    assert gh_guard.allowed_owner(Config()) is None


# --------------------------------------------------------------- reads / no-ops
@pytest.mark.parametrize("command", [
    "gh auth status", "gh pr view 3", "gh pr list", "gh pr checks",
    "gh repo view", "gh issue list", "gh run list", "gh pr diff",
    "gh api repos/acme/demo", "gh --version", "gh version",
    "git status", "npm install", "python foo.py",
])
def test_reads_and_nongh_are_not_flagged(command):
    assert cf(command) is None


def test_disabled_guard_returns_none():
    cfg = policy_cfg(git_guard_enabled=False)
    assert gh_guard.classify(cfg, "gh repo delete acme/demo", FakeResolver()) is None


# ------------------------------------------------- generic hard blocks (no policy)
@pytest.mark.parametrize("command,fragment", [
    ("gh repo delete acme/demo", "destroys an entire repository"),
    ("gh api repos/acme/demo/git/refs/heads/x -X DELETE", "destructive API"),
    ("gh api -X DELETE repos/acme/demo", "destructive API"),
    ("gh secret set TOKEN --body abc", "credentials"),
    ("gh variable set FOO --body bar", "credentials"),
    ("gh auth token", "print a live access token"),
])
def test_generic_hard_blocks_fire_even_without_policy(command, fragment):
    v = gh_guard.classify(Config(), command, FakeResolver(active=None, origin=None))
    assert v is not None and v.hard_block and fragment in v.why


# --------------------------------------------------------------- auth switching
def test_auth_switch_to_allowed_account_is_caution():
    v = cf(f"gh auth switch --user {OWNER}")
    assert v is not None and v.risk == RISK_CAUTION and not v.hard_block
    assert "allowed ✓" in v.announce


def test_auth_switch_to_other_account_hard_blocks():
    v = cf(f"gh auth switch --user {OTHER}")
    assert v.hard_block and OTHER in v.why


def test_auth_login_to_other_account_hard_blocks():
    assert cf(f"gh auth login --user {OTHER}").hard_block


def test_auth_switch_equals_syntax_hard_blocks():
    assert cf(f"gh auth switch --user={OTHER}").hard_block


# Same quoting class as git_guard: quotes must not flip a verdict either way.
def test_quoted_allowed_user_is_not_blocked():
    assert not cf(f'gh auth switch --user "{OWNER}"').hard_block

def test_quoted_other_user_still_hard_blocks():
    assert cf(f'gh auth switch --user "{OTHER}"').hard_block

def test_quoted_other_repo_still_hard_blocks():
    assert cf(f'gh pr merge 3 --squash --repo "{OTHER}/demo"').hard_block

def test_quoted_allowed_repo_is_not_blocked():
    assert not cf(f'gh pr create --repo "{OWNER}/demo" --base main --title t --body b').hard_block


# ------------------------------------------------------- acting-as-account rail
def test_pr_create_while_acting_as_allowed_is_caution():
    v = cf("gh pr create --base main --title t --body b")
    assert v.risk == RISK_CAUTION and not v.hard_block
    assert "allowed ✓" in v.announce


def test_pr_create_while_acting_as_wrong_account_hard_blocks():
    v = cf("gh pr create --base main --title t --body b",
           FakeResolver(active=OTHER))
    assert v.hard_block and "is acting as" in v.why and OTHER in v.why


def test_pr_merge_while_acting_as_wrong_account_hard_blocks():
    v = cf("gh pr merge 3 --squash", FakeResolver(active=OTHER))
    assert v.hard_block


def test_write_with_undeterminable_account_hard_blocks():
    v = cf("gh pr comment 3 --body hi", FakeResolver(active=None))
    assert v.hard_block and "cannot determine" in v.why


def test_no_policy_means_account_rail_is_inert():
    v = gh_guard.classify(Config(), "gh pr merge 3 --squash",
                          FakeResolver(active=OTHER))
    assert v is not None and not v.hard_block


# ---------------------------------------------------------------- target repo
def test_write_to_other_owner_repo_hard_blocks():
    v = cf(f"gh pr create --repo {OTHER}/secret --base main --title t --body b")
    assert v.hard_block and OTHER in v.why


def test_write_to_allowed_owner_repo_is_caution():
    v = cf(f"gh pr create --repo {OWNER}/demo --base main --title t --body b")
    assert v.risk == RISK_CAUTION and not v.hard_block


def test_short_repo_flag_is_honored():
    assert cf(f"gh pr merge 3 --squash -R {OTHER}/demo").hard_block


def test_repo_flag_equals_syntax_is_honored():
    assert cf(f"gh pr merge 3 --repo={OTHER}/demo").hard_block


def test_origin_owner_used_when_no_repo_flag():
    v = cf("gh pr merge 3 --squash", FakeResolver(origin=OTHER))
    assert v.hard_block and OTHER in v.why


# -------------------------------------------------------------- announce shape
def test_announce_names_account_and_repo():
    v = cf(f"gh pr merge 3 --squash --repo {OWNER}/demo")
    assert "GH PR MERGE" in v.announce
    assert OWNER in v.announce and "allowed ✓" in v.announce


# ------------------------------------------------------------- chaining & cd
def test_chained_git_then_gh_delete_hard_blocks():
    assert cf("git status; gh repo delete acme/demo").hard_block


def test_cd_prefix_stripped_then_blocked():
    assert cf("cd sandbox; gh auth token").hard_block


def test_worst_of_chain_wins():
    v = cf(f"gh pr view 3; gh auth switch --user {OTHER}")
    assert v.hard_block


# -------------------------------------------------------------- block_reason
def test_block_reason_returns_string_for_hard_block():
    reason = gh_guard.block_reason(
        policy_cfg(), "gh repo delete acme/demo", FakeResolver())
    assert reason and "destroys" in reason


def test_block_reason_none_for_allowed_write():
    assert gh_guard.block_reason(
        policy_cfg(), "gh pr create --base main --title t --body b",
        FakeResolver()) is None


def test_block_reason_none_for_reads():
    assert gh_guard.block_reason(
        policy_cfg(), "gh pr view 3", FakeResolver()) is None


# -------------------------------------------- active-account parsing (real shape)
def test_active_account_parsed_from_real_gh_output(monkeypatch):
    """The exact shape `gh auth status` emits with two logged-in accounts."""
    out = (
        "github.com\n"
        "  ✓ Logged in to github.com account work-acct (keyring)\n"
        "  - Active account: false\n"
        "  ✓ Logged in to github.com account acme (keyring)\n"
        "  - Active account: true\n"
        "  - Git operations protocol: https\n"
    )
    monkeypatch.setattr(gh_guard, "_gh_out", lambda cfg, *a: out)
    r = gh_guard.GhResolver(policy_cfg())
    assert r.active_account() == "acme"


def test_active_account_none_when_gh_unreadable(monkeypatch):
    monkeypatch.setattr(gh_guard, "_gh_out", lambda cfg, *a: None)
    assert gh_guard.GhResolver(policy_cfg()).active_account() is None


def test_active_account_is_memoized(monkeypatch):
    calls = []

    def fake(cfg, *a):
        calls.append(a)
        return "account acme (keyring)\n- Active account: true"

    monkeypatch.setattr(gh_guard, "_gh_out", fake)
    r = gh_guard.GhResolver(policy_cfg())
    r.active_account(); r.active_account()
    assert len(calls) == 1


# --------------------------------------------------- permissions integration
def test_shell_permission_prompts_for_gh_write(monkeypatch):
    v = gh_guard.Verdict(risk=RISK_CAUTION, announce="GH PR CREATE — acting as: acme")
    monkeypatch.setattr(gh_guard, "classify", lambda cfg, cmd, resolver=None: v)
    req = shell_permission(Config(permission_mode="auto"), "gh pr create --base main")
    assert req is not None and req.command_token == "gh"
    assert "GH PR CREATE" in req.action


def test_shell_permission_silent_for_gh_hard_block(monkeypatch):
    v = gh_guard.Verdict(risk=RISK_DANGER, hard_block=True, why="nope")
    monkeypatch.setattr(gh_guard, "classify", lambda cfg, cmd, resolver=None: v)
    assert shell_permission(Config(permission_mode="auto"), "gh repo delete x") is None


def test_shell_permission_gh_read_not_gated_by_gh_guard():
    """A gh read falls through the gh rail. It is still 'caution' (gh is not
    allowlisted), but must arrive as a plain shell command — no GH announce."""
    req = shell_permission(Config(permission_mode="auto"), "gh pr view 3")
    assert req is not None and req.action.startswith("run shell command:")
    assert "acting as" not in req.action


def test_gh_guard_does_not_hijack_the_command_token():
    """Regression: the guard loop must not clobber the first-token used for the
    allow-family menu options (it once made every command report token 'gh')."""
    req = shell_permission(Config(permission_mode="auto"), "docker ps")
    assert req is not None and req.command_token == "docker"
