"""Catch an acceptance item reworded to match what was achieved.

Live 2026-07-25 (T19): the plan item "Verify screenshot shows 3D world with HUD"
became "Verify screenshot shows HUD elements" and was ticked in the same edit,
while the screenshot showed empty sky with a hotbar. The bar was not met; the
bar was moved.

Rewriting a plan is legitimate and the plan nudge even encourages it, so the
rail must fire ONLY on the specific shape: an unticked item disappears and a
nearly-identical item appears already ticked.
"""

from __future__ import annotations

from pathlib import Path

from duende.agent import Agent
from duende.config import Config


def _agent(tmp_path: Path) -> Agent:
    agent = Agent.__new__(Agent)
    agent.cfg = Config(workspace=tmp_path)
    agent._goalpost_nudged = False
    agent._plan_items = None
    return agent


def _plan(tmp_path: Path, *items: str) -> None:
    plan = tmp_path / ".duende" / "PLAN.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("\n".join(items) + "\n", encoding="utf-8")


def test_reworded_and_ticked_in_one_edit_is_caught(tmp_path: Path):
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Verify screenshot shows 3D world with HUD")
    assert agent._goalpost_nudge(".duende/PLAN.md") is None      # first read = baseline

    _plan(tmp_path, "- [x] Verify screenshot shows HUD elements")
    msg = agent._goalpost_nudge(".duende/PLAN.md")

    assert msg is not None
    assert "moving the goalpost" in msg
    assert "3D world" in msg          # quotes the ORIGINAL wording back


def test_honestly_ticking_an_unchanged_item_is_fine(tmp_path: Path):
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Verify screenshot shows 3D world with HUD")
    agent._goalpost_nudge(".duende/PLAN.md")

    _plan(tmp_path, "- [x] Verify screenshot shows 3D world with HUD")

    assert agent._goalpost_nudge(".duende/PLAN.md") is None


def test_adding_a_genuinely_new_done_item_is_fine(tmp_path: Path):
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Build the world")
    agent._goalpost_nudge(".duende/PLAN.md")

    _plan(tmp_path, "- [ ] Build the world", "- [x] Write README.md")

    assert agent._goalpost_nudge(".duende/PLAN.md") is None


def test_wholesale_replan_is_not_flagged(tmp_path: Path):
    """The plan nudge tells it to rewrite a stale plan — that must stay legal."""
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Verify screenshot shows 3D world with HUD")
    agent._goalpost_nudge(".duende/PLAN.md")

    _plan(tmp_path, "- [x] Ship the authentication service")   # nothing alike

    assert agent._goalpost_nudge(".duende/PLAN.md") is None


def test_dropping_an_item_without_ticking_anything_is_fine(tmp_path: Path):
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Verify screenshot shows 3D world", "- [ ] Write README.md")
    agent._goalpost_nudge(".duende/PLAN.md")

    _plan(tmp_path, "- [ ] Write README.md")

    assert agent._goalpost_nudge(".duende/PLAN.md") is None


def test_only_fires_once_per_turn(tmp_path: Path):
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Verify the world renders correctly on screen")
    agent._goalpost_nudge(".duende/PLAN.md")
    _plan(tmp_path, "- [x] Verify the world renders on screen")

    assert agent._goalpost_nudge(".duende/PLAN.md") is not None
    _plan(tmp_path, "- [x] Verify the world renders")
    assert agent._goalpost_nudge(".duende/PLAN.md") is None


def test_edits_to_other_files_are_ignored(tmp_path: Path):
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Verify screenshot shows 3D world with HUD")

    assert agent._goalpost_nudge("src/game.js") is None
    assert agent._plan_items is None        # baseline not disturbed


def test_updating_a_status_annotation_is_not_moving_the_goalpost(tmp_path: Path):
    """Live 2026-07-25 FALSE POSITIVE this rail produced.

    The item genuinely started passing, and the agent updated its trailing note
    from "(FAILS - ...)" to "(PASS - ...)". The requirement never changed. The
    harness ASKS for these annotations elsewhere, so flagging them made the rail
    cry wolf on honest bookkeeping.
    """
    agent = _agent(tmp_path)
    _plan(tmp_path,
          "- [ ] Verify left-click breaks a block (FAILS - raycast misses terrain)")
    agent._goalpost_nudge(".duende/PLAN.md")

    _plan(tmp_path,
          "- [x] Verify left-click breaks a block (PASS - downward fallback works)")

    assert agent._goalpost_nudge(".duende/PLAN.md") is None


def test_a_wont_do_annotation_is_allowed(tmp_path: Path):
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Add multiplayer")
    agent._goalpost_nudge(".duende/PLAN.md")

    _plan(tmp_path, "- [x] Add multiplayer - won't do: out of scope for a PoC")

    assert agent._goalpost_nudge(".duende/PLAN.md") is None


def test_weakening_the_requirement_is_still_caught(tmp_path: Path):
    """The rail must survive the fix: a genuinely lowered bar still fires."""
    agent = _agent(tmp_path)
    _plan(tmp_path, "- [ ] Verify screenshot shows 3D world with HUD (blocked)")
    agent._goalpost_nudge(".duende/PLAN.md")

    _plan(tmp_path, "- [x] Verify screenshot shows HUD elements (done)")

    assert agent._goalpost_nudge(".duende/PLAN.md") is not None
