"""The agent-side trigger: ticking a plan item takes a restore point.

Separate from test_checkpoints.py, which covers the storage mechanism. This
file covers WHEN it fires — and, just as importantly, when it must not.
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
    # Mirrors __init__: the baseline is the plan as it exists at run start.
    agent._ckpt_items = agent._read_plan_items() or None
    agent._plan_nudges_left = _PLAN_NUDGE_BUDGET
    agent._nudge_refills_left = 4
    return agent


def _plan(tmp_path: Path, *items: str) -> None:
    plan = tmp_path / ".duende" / "PLAN.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("\n".join(items) + "\n", encoding="utf-8")


def _work(agent: Agent, rel: str = "src/game.js", text: str = "code") -> Path:
    p = agent.cfg.workspace / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    snapshots.snapshot(agent.cfg, p)
    p.write_text(text, encoding="utf-8")
    return p


def test_ticking_an_item_takes_a_checkpoint(tmp_path: Path):
    agent = _agent(tmp_path)
    _work(agent)
    _plan(tmp_path, "- [ ] Verify left-click breaks a block")
    agent._checkpoint_ticks(".duende/PLAN.md")          # baseline read
    assert checkpoints.list_checkpoints(agent.cfg) == []

    _plan(tmp_path, "- [x] Verify left-click breaks a block")
    agent._checkpoint_ticks(".duende/PLAN.md")

    taken = checkpoints.list_checkpoints(agent.cfg)
    assert len(taken) == 1
    assert taken[0][1] == "Verify left-click breaks a block"


def test_the_checkpoint_holds_the_working_code(tmp_path: Path):
    agent = _agent(tmp_path)
    src = _work(agent, text="v0")
    _plan(tmp_path, "- [ ] Make the world render")
    agent._checkpoint_ticks(".duende/PLAN.md")

    src.write_text("WORKING RENDERER", encoding="utf-8")
    _plan(tmp_path, "- [x] Make the world render")
    agent._checkpoint_ticks(".duende/PLAN.md")

    # ...and now the agent wrecks it, as run 9 did.
    src.write_text("MERGEMESHES, NEVER RUN", encoding="utf-8")
    name, _ = checkpoints.list_checkpoints(agent.cfg)[0]
    checkpoints.restore(agent.cfg, name)
    assert src.read_text(encoding="utf-8") == "WORKING RENDERER"


def test_no_checkpoint_when_nothing_is_newly_ticked(tmp_path: Path):
    agent = _agent(tmp_path)
    _work(agent)
    _plan(tmp_path, "- [x] already done", "- [ ] not yet")
    agent._checkpoint_ticks(".duende/PLAN.md")
    _plan(tmp_path, "- [x] already done", "- [ ] not yet", "- [ ] a new todo")
    agent._checkpoint_ticks(".duende/PLAN.md")
    assert checkpoints.list_checkpoints(agent.cfg) == []


def test_untick_does_not_checkpoint(tmp_path: Path):
    agent = _agent(tmp_path)
    _work(agent)
    _plan(tmp_path, "- [x] done")
    agent._checkpoint_ticks(".duende/PLAN.md")
    _plan(tmp_path, "- [ ] done")
    agent._checkpoint_ticks(".duende/PLAN.md")
    assert checkpoints.list_checkpoints(agent.cfg) == []


def test_edits_to_other_files_do_not_trigger_or_disturb_baseline(tmp_path: Path):
    agent = _agent(tmp_path)
    _work(agent)
    _plan(tmp_path, "- [ ] a thing")
    agent._checkpoint_ticks("src/game.js")
    assert agent._ckpt_items is None
    assert checkpoints.list_checkpoints(agent.cfg) == []


def test_several_items_ticked_at_once_is_one_checkpoint(tmp_path: Path):
    agent = _agent(tmp_path)
    _work(agent)
    _plan(tmp_path, "- [ ] one", "- [ ] two")
    agent._checkpoint_ticks(".duende/PLAN.md")
    _plan(tmp_path, "- [x] one", "- [x] two")
    agent._checkpoint_ticks(".duende/PLAN.md")

    taken = checkpoints.list_checkpoints(agent.cfg)
    assert len(taken) == 1
    assert "+1 more" in taken[0][1]


def test_the_first_tick_of_a_resumed_run_is_not_swallowed(tmp_path: Path):
    """Live miss, 2026-07-26: run 14 ticked two genuinely-finished items on its
    first PLAN.md write and NO checkpoint was taken, because the rail was still
    treating that write as its baseline. A resumed run inherits a plan that
    already exists on disk — that file is the baseline."""
    _plan(tmp_path, "- [ ] fix the landing snap", "- [ ] remove the fallback")
    agent = _agent(tmp_path)
    assert agent._ckpt_items is not None          # seeded from disk at startup
    _work(agent)

    _plan(tmp_path, "- [x] fix the landing snap", "- [x] remove the fallback")
    agent._checkpoint_ticks(".duende/PLAN.md")

    taken = checkpoints.list_checkpoints(agent.cfg)
    assert len(taken) == 1
    assert "+1 more" in taken[0][1]


def test_a_workspace_with_no_plan_still_starts_clean(tmp_path: Path):
    agent = _agent(tmp_path)
    assert agent._ckpt_items is None
    _work(agent)
    _plan(tmp_path, "- [x] invented just now")
    agent._checkpoint_ticks(".duende/PLAN.md")
    # Nothing to compare against: a brand-new plan is not evidence of progress.
    assert checkpoints.list_checkpoints(agent.cfg) == []


def test_ticking_while_REWORDING_the_line_still_checkpoints(tmp_path: Path):
    """Live miss, 2026-07-26 (run 15), verbatim.

    The agent does not merely flip `[ ]` to `[x]` — it rewrites the line as it
    ticks it. Exact-text matching saw a brand-new item instead of a completed
    one, so no restore point was ever taken. This is the NORMAL case.
    """
    _plan(tmp_path, "- [ ] Fix `const minY = Math.floor(feetY);` in player.js. "
                    "Measured: feetY is 6.999999999999999")
    agent = _agent(tmp_path)
    _work(agent)

    _plan(tmp_path, "- [x] Fix `const minY = Math.floor(feetY);` in player.js - "
                    "already done (walking passes).")
    agent._checkpoint_ticks(".duende/PLAN.md")

    taken = checkpoints.list_checkpoints(agent.cfg)
    assert len(taken) == 1
    assert "1 plan item completed" in taken[0][1]


def test_several_reworded_ticks_are_counted(tmp_path: Path):
    _plan(tmp_path, "- [ ] alpha original", "- [ ] beta original", "- [ ] gamma")
    agent = _agent(tmp_path)
    _work(agent)

    _plan(tmp_path, "- [x] alpha REWRITTEN", "- [x] beta REWRITTEN", "- [ ] gamma")
    agent._checkpoint_ticks(".duende/PLAN.md")

    taken = checkpoints.list_checkpoints(agent.cfg)
    assert len(taken) == 1
    assert "2 plan items completed" in taken[0][1]


def test_exact_text_still_yields_the_real_wording(tmp_path: Path):
    """When the text DOES survive, keep it — a count is the fallback, not the goal."""
    _plan(tmp_path, "- [ ] Write README.md")
    agent = _agent(tmp_path)
    _work(agent)
    _plan(tmp_path, "- [x] Write README.md")
    agent._checkpoint_ticks(".duende/PLAN.md")
    assert checkpoints.list_checkpoints(agent.cfg)[0][1] == "Write README.md"


def test_rewording_WITHOUT_completing_anything_does_not_checkpoint(tmp_path: Path):
    _plan(tmp_path, "- [ ] alpha original", "- [x] done already")
    agent = _agent(tmp_path)
    _work(agent)
    _plan(tmp_path, "- [ ] alpha REWRITTEN ENTIRELY", "- [x] done already")
    agent._checkpoint_ticks(".duende/PLAN.md")
    assert checkpoints.list_checkpoints(agent.cfg) == []


def test_trigger_is_independent_of_the_goalpost_rail(tmp_path: Path):
    """`_goalpost_nudge` returns early in several cases and must not be able to
    silently switch restore points off — they keep separate state on purpose."""
    agent = _agent(tmp_path)
    agent._goalpost_nudged = True          # goalpost rail already spent this turn
    agent._plan_items = None
    _work(agent)
    _plan(tmp_path, "- [ ] a thing")
    agent._checkpoint_ticks(".duende/PLAN.md")
    _plan(tmp_path, "- [x] a thing")
    agent._checkpoint_ticks(".duende/PLAN.md")
    assert len(checkpoints.list_checkpoints(agent.cfg)) == 1
