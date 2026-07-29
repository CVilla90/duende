"""A model that keeps TALKING must not outlive every rail.

Live 2026-07-25 (T19 run 7, supervised): the agent restated one hypothesis in
five wordings over 6.5 minutes — including "OK executing now: 1. read world.js
2. write debug script 3. run it" — and called no tool. `_stall_nudge` needs an
empty reply; `_claim_nudge` needs a claim; `_verification_nudge` needs an
unexercised edit; `_unfinished_plan_nudge` fired twice and RAN OUT. One reply
later the loop would have accepted the prose as the final answer and ended the
run at step 17 of 300, with the critical bug unfixed.

Run: venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import _MAX_NO_ACTION_REPLIES, _NO_ACTION_STRIKES, Agent
from duende.config import Config


def agent_for(tmp_path: Path, strikes: int = 0) -> Agent:
    a = Agent.__new__(Agent)
    a.cfg = Config(workspace=tmp_path)
    a._no_action_replies = strikes
    return a


# ----------------------------------------------------------- when it fires
def test_silent_below_the_strike_count(tmp_path):
    """One or two action-free replies are normal: thinking, then a nudge."""
    for n in range(_NO_ACTION_STRIKES):
        assert agent_for(tmp_path, n)._no_action_nudge() is None


def test_fires_on_the_strike_count(tmp_path):
    assert agent_for(tmp_path, _NO_ACTION_STRIKES)._no_action_nudge() is not None


def test_gives_up_past_the_cap(tmp_path):
    """A wedged model must not spin the loop forever."""
    assert agent_for(tmp_path, _MAX_NO_ACTION_REPLIES + 1)._no_action_nudge() is None


# --------------------------------------------------------- what it demands
def test_demands_exactly_one_tool_call(tmp_path):
    n = agent_for(tmp_path, _NO_ACTION_STRIKES)._no_action_nudge()
    assert "ONE tool" in n
    assert str(_NO_ACTION_STRIKES) in n, "name the count so the model can see the drought"


def test_asks_for_a_falsifying_experiment_not_a_fix(tmp_path):
    """The failure was confident theorising, so the ask is evidence, not effort."""
    n = agent_for(tmp_path, _NO_ACTION_STRIKES)._no_action_nudge()
    assert "WRONG" in n
    assert "Not the fix" in n


def test_names_the_check_that_unsticks_a_false_premise(tmp_path):
    """The live agent theorised about a property the object never had.

    The advice must stay general — method, not this bug — so it transfers to
    any API, any language, any project.
    """
    n = agent_for(tmp_path, _NO_ACTION_STRIKES)._no_action_nudge()
    assert "runtime value" in n
    for leak in ("babylon", "camera", "alpha", "beta", "pixel"):
        assert leak not in n.lower(), f"rail must not encode this run's answer: {leak}"


# -------------------------------------------------- the counter's lifecycle
def test_counter_survives_the_rails_that_consume_a_reply(tmp_path):
    """The drought counts replies without ACTION, not replies nobody answered.

    `_unfinished_plan_nudge` answering a reply must still leave that reply
    counted — otherwise the exhaustible rails mask the drought entirely, which
    is exactly how run 7 reached the edge of a quiet stop.
    """
    a = agent_for(tmp_path, 0)
    for _ in range(_NO_ACTION_STRIKES):
        a._no_action_replies += 1  # what the loop does before consulting any rail
    assert a._no_action_nudge() is not None
