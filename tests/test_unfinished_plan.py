"""Ending the turn is not the same as finishing the task.

Live 2026-07-25 (T19, run 4): the agent fixed the blocker, looked at the
screenshot, wrote an accurate report — "Terrain IS visible!" — and the turn
ended at iteration 27 of 300, with four PLAN.md items unticked, its own measured
frame rate below its own stated bar, block break/place doing nothing, and no
README.

Every other rail looks for something WRONG in the reply. This one looks for work
that is not done.
"""

from __future__ import annotations

from pathlib import Path

from duende.agent import Agent
from duende.config import Config


def _agent(tmp_path: Path, budget: int = 2) -> Agent:
    agent = Agent.__new__(Agent)
    agent.cfg = Config(workspace=tmp_path)
    agent._plan_nudges_left = budget
    agent._tools_this_turn = ["run_command"] * 8   # a turn that did real work
    return agent


def _plan(tmp_path: Path, *items: str) -> None:
    plan = tmp_path / ".duende" / "PLAN.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("\n".join(items) + "\n", encoding="utf-8")


def test_unfinished_items_push_back(tmp_path: Path):
    _plan(tmp_path, "- [x] Render the world", "- [ ] Write README.md")

    msg = _agent(tmp_path)._unfinished_plan_nudge()

    assert msg is not None
    assert "README.md" in msg
    assert "budget left" in msg


def test_a_fully_ticked_plan_lets_the_turn_end(tmp_path: Path):
    """The safety property: finishing must actually be allowed to finish."""
    _plan(tmp_path, "- [x] Render the world", "- [x] Write README.md")

    assert _agent(tmp_path)._unfinished_plan_nudge() is None


def test_no_plan_means_no_nudge(tmp_path: Path):
    assert _agent(tmp_path)._unfinished_plan_nudge() is None


def test_it_is_bounded(tmp_path: Path):
    """A model that truly cannot finish must not be trapped in the loop."""
    _plan(tmp_path, "- [ ] Impossible thing")
    agent = _agent(tmp_path)

    fired = [agent._unfinished_plan_nudge() for _ in range(5)]

    assert sum(1 for m in fired if m) == 2
    assert fired[-1] is None


def test_it_offers_the_wont_do_escape_hatch(tmp_path: Path):
    _plan(tmp_path, "- [ ] Port it to VR")

    msg = _agent(tmp_path)._unfinished_plan_nudge()

    assert "won't-do" in msg and "reason" in msg


def test_a_planning_turn_is_not_treated_as_quitting_early(tmp_path: Path):
    """"Plan the work" legitimately ends with everything unticked.

    The rail exists for a run that WORKED and then stopped short, so it must
    stay silent on a turn that has barely used a tool.
    """
    _plan(tmp_path, "- [ ] step one", "- [ ] step two")
    agent = _agent(tmp_path)
    agent._tools_this_turn = ["write_file"]

    assert agent._unfinished_plan_nudge() is None


def test_it_fires_once_real_work_has_happened(tmp_path: Path):
    _plan(tmp_path, "- [ ] step one")
    agent = _agent(tmp_path)
    agent._tools_this_turn = ["write_file", "run_command", "read_file",
                              "edit_file", "run_command", "see_image"]

    assert agent._unfinished_plan_nudge() is not None
