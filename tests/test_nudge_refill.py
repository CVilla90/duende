"""Progress refills the harness's patience.

`_plan_nudges_left` only ever counted down. That is correct for a stuck agent
and wrong for a long run: the budget is global, the failure it guards is
episodic. Recorded near-miss (Session 9, run 7) — the agent ruminated 6.5
minutes, both plan nudges were already spent, and the loop was ONE reply from
quietly ending at step 17 of 300 with the budget unspent. Nothing would have
looked wrong, which is the expensive kind of failure.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from duende import checkpoints, snapshots
from duende.agent import _PLAN_NUDGE_BUDGET, Agent
from duende.config import Config


@pytest.fixture(autouse=True)
def _clean():
    snapshots.reset_for_tests()
    checkpoints.reset_for_tests()
    yield
    snapshots.reset_for_tests()
    checkpoints.reset_for_tests()


def _agent(tmp_path: Path) -> Agent:
    agent = Agent.__new__(Agent)
    agent.cfg = Config(workspace=tmp_path)
    agent.tracer = None
    agent._ckpt_items = None
    agent._plan_nudges_left = _PLAN_NUDGE_BUDGET
    agent._nudge_refills_left = 4
    return agent


def _plan(tmp_path: Path, *items: str) -> None:
    plan = tmp_path / ".duende" / "PLAN.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("\n".join(items) + "\n", encoding="utf-8")


def _tick(agent: Agent, before: tuple[str, ...], after: tuple[str, ...]) -> None:
    _plan(agent.cfg.workspace, *before)
    agent._checkpoint_ticks(".duende/PLAN.md")
    _plan(agent.cfg.workspace, *after)
    agent._checkpoint_ticks(".duende/PLAN.md")


def test_ticking_an_item_restores_the_budget(tmp_path):
    agent = _agent(tmp_path)
    agent._plan_nudges_left = 0            # both pushbacks already spent
    _tick(agent, ("- [ ] build the thing",), ("- [x] build the thing",))
    assert agent._plan_nudges_left == _PLAN_NUDGE_BUDGET
    assert agent._nudge_refills_left == 3


def test_refill_is_not_burned_when_nothing_was_spent(tmp_path):
    agent = _agent(tmp_path)
    _tick(agent, ("- [ ] a",), ("- [x] a",))
    assert agent._plan_nudges_left == _PLAN_NUDGE_BUDGET
    assert agent._nudge_refills_left == 4   # untouched


def test_refills_are_bounded(tmp_path):
    agent = _agent(tmp_path)
    agent._nudge_refills_left = 1
    agent._plan_nudges_left = 0
    _tick(agent, ("- [ ] a",), ("- [x] a",))
    assert agent._plan_nudges_left == _PLAN_NUDGE_BUDGET

    agent._plan_nudges_left = 0
    _tick(agent, ("- [x] a", "- [ ] b"), ("- [x] a", "- [x] b"))
    assert agent._plan_nudges_left == 0     # refills exhausted, guard stays off
    assert agent._nudge_refills_left == 0


def test_no_progress_means_no_refill(tmp_path):
    agent = _agent(tmp_path)
    agent._plan_nudges_left = 0
    _plan(tmp_path, "- [ ] a", "- [ ] b")
    agent._checkpoint_ticks(".duende/PLAN.md")
    _plan(tmp_path, "- [ ] a", "- [ ] b", "- [ ] c")   # more work, none done
    agent._checkpoint_ticks(".duende/PLAN.md")
    assert agent._plan_nudges_left == 0


def test_unticking_does_not_refill(tmp_path):
    agent = _agent(tmp_path)
    agent._plan_nudges_left = 0
    _tick(agent, ("- [x] a",), ("- [ ] a",))
    assert agent._plan_nudges_left == 0


def test_the_s9_near_miss_now_survives(tmp_path):
    """Replay: work, tick, ruminate, get nudged — repeatedly, past the old cap."""
    agent = _agent(tmp_path)
    agent._tools_this_turn = ["read_file"] * 6

    nudges = 0
    items = [f"step {i}" for i in range(6)]
    for i, item in enumerate(items):
        before = tuple(f"- [x] {s}" for s in items[:i]) + \
                 tuple(f"- [ ] {s}" for s in items[i:])
        after = tuple(f"- [x] {s}" for s in items[:i + 1]) + \
                tuple(f"- [ ] {s}" for s in items[i + 1:])
        _tick(agent, before, after)
        # ...then the turn ends early with items still open.
        if agent._unfinished_plan_nudge():
            nudges += 1

    # Under the old depleting-only budget this could fire at most twice.
    assert nudges > _PLAN_NUDGE_BUDGET
