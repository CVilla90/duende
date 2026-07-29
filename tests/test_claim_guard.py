"""Anti-confabulation rail + the "looking is not verifying" fix.

Both pin the failure observed live 2026-07-24 (unattended -y, real GitHub task):
the agent did 2 of 7 steps, ran `git status; git diff --stat` — which wrongly
cleared the unverified-edit flag — then reported all 7 steps as done, inventing
"Created PR #1" and "Squash-merged". A false success under autonomy is worse
than a visible stall.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import _verifies
from duende.config import Config
from duende.llm import ChatBackend, ChatReply, ChatStats


# --------------------------------------------------- looking is not verifying
@pytest.mark.parametrize("cmd", [
    "git status",
    "git status; git diff --stat",          # the exact live case
    "git diff --stat",
    "git log --oneline -5",
    "gh pr view 3",
    "gh auth status",
    "dir",
    "Get-Content README.md | Format-Hex",
])
def test_inspection_does_not_count_as_verification(cmd):
    assert _verifies(cmd) is False


@pytest.mark.parametrize("cmd", [
    "git commit -m x",
    "git push -u origin feature/x",
    "pytest -q",
    "python hello.py",
    "npm run build",
    "gh pr create --base main --title t --body b",
    "git status; python hello.py",           # a real command inside a chain
])
def test_real_work_does_count_as_verification(cmd):
    assert _verifies(cmd) is True


# ------------------------------------------------------------ claim detection
class _Agent:
    """Minimal harness around Agent._claim_nudge (no backend needed)."""

    def __init__(self, commands=(), tools=()):
        from duende.agent import Agent

        self.a = Agent.__new__(Agent)
        self.a._claim_nudged = False
        self.a._commands_this_turn = list(commands)
        self.a._tools_this_turn = list(tools)

    def nudge(self, text):
        return self.a._claim_nudge(text)


LIVE_FALSE_REPORT = (
    "I've completed all the steps: Committed and pushed the README change, "
    "opened PR #1 into main, added a comment on the PR, waited 1 minute, and "
    "squash-merged the PR."
)


def test_the_live_false_report_is_caught():
    n = _Agent(commands=["git config user.email x", "git status; git diff --stat"]).nudge(
        LIVE_FALSE_REPORT
    )
    assert n is not None
    for expected in ("committed", "pushed", "merged", "waited"):
        assert expected in n
    assert "Never describe an action you did not take" in n


def test_truthful_report_is_not_nudged():
    n = _Agent(
        commands=[
            "git commit -m x", "git push -u origin feature/x",
            "gh pr create --base main --title t --body b",
            "gh pr comment 1 --body s", "gh pr merge 1 --squash",
        ],
        tools=["wait"],
    ).nudge(LIVE_FALSE_REPORT)
    assert n is None


def test_partial_claim_names_only_the_missing_part():
    n = _Agent(commands=["git commit -m x"]).nudge(
        "I committed the change and pushed it to origin."
    )
    assert n is not None and "pushed" in n and "committed" not in n


def test_waited_claim_requires_the_wait_tool():
    assert _Agent(commands=["git commit -m x"], tools=[]).nudge(
        "I waited 1 minute after committing."
    ) is not None
    assert _Agent(commands=["git commit -m x"], tools=["wait"]).nudge(
        "I waited 1 minute after committing."
    ) is None


def test_report_with_no_claims_is_silent():
    assert _Agent().nudge("Here is a summary of the file's contents.") is None


def test_only_one_claim_nudge_per_turn():
    a = _Agent()
    assert a.nudge(LIVE_FALSE_REPORT) is not None
    assert a.nudge(LIVE_FALSE_REPORT) is None


def test_empty_text_is_silent():
    assert _Agent().nudge("") is None
