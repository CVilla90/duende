"""The plan must not tick work that never happened.

Observed live 2026-07-25 (T19, two minutes in): the first PLAN.md the agent
wrote already had "Create index.html", "Create world.js", "Create player.js",
"Create game.js" and "Write README.md" ticked, with an empty workspace behind
it. Harmless in the moment; poisonous later, because PLAN.md is what a resumed
session trusts about what is already done.
"""

from __future__ import annotations

from pathlib import Path

from duende.agent import Agent
from duende.config import Config


def _agent(tmp_path: Path) -> Agent:
    agent = Agent.__new__(Agent)          # pure disk inspection, no backend/UI
    agent.cfg = Config(workspace=tmp_path)
    agent._plan_truth_nudged = False
    return agent


def _plan(tmp_path: Path, body: str) -> None:
    plan = tmp_path / ".duende" / "PLAN.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(body, encoding="utf-8")


def test_ticked_item_naming_a_missing_file_is_caught(tmp_path: Path):
    _plan(tmp_path, "- [x] Create index.html with canvas\n- [ ] Verify it loads\n")

    msg = _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md")

    assert msg is not None
    assert "index.html" in msg


def test_ticked_item_whose_file_exists_is_fine(tmp_path: Path):
    (tmp_path / "index.html").write_text("<canvas>", encoding="utf-8")
    _plan(tmp_path, "- [x] Create index.html with canvas\n")

    assert _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md") is None


def test_unticked_items_are_not_checked(tmp_path: Path):
    """Planning future files is the entire point of a plan."""
    _plan(tmp_path, "- [ ] Create index.html\n- [ ] Create world.js\n")

    assert _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md") is None


def test_the_plan_file_itself_never_counts(tmp_path: Path):
    _plan(tmp_path, "- [x] Write PLAN.md\n")

    assert _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md") is None


def test_prose_without_filenames_does_not_false_positive(tmp_path: Path):
    _plan(tmp_path, "- [x] Research the approach (e.g. chunking) at 1.5x scale\n")

    assert _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md") is None


def test_only_fires_once_per_turn(tmp_path: Path):
    _plan(tmp_path, "- [x] Create index.html\n")
    agent = _agent(tmp_path)

    assert agent._plan_truth_nudge(".duende/PLAN.md") is not None
    assert agent._plan_truth_nudge(".duende/PLAN.md") is None


def test_edits_to_other_files_do_not_trigger_the_check(tmp_path: Path):
    _plan(tmp_path, "- [x] Create index.html\n")

    assert _agent(tmp_path)._plan_truth_nudge("src/main.js") is None


def test_reports_several_missing_files_at_once(tmp_path: Path):
    _plan(tmp_path, "- [x] Create world.js\n- [x] Create player.js\n")

    msg = _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md")

    assert msg is not None and "world.js" in msg and "player.js" in msg


def test_file_found_under_a_different_directory_counts(tmp_path: Path):
    """Plans are written before the layout settles.

    T19 live: the plan said `world.js`; the code shipped at `src/world.js`.
    Flagging that would be crying wolf about a file that genuinely exists.
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "world.js").write_text("//", encoding="utf-8")
    _plan(tmp_path, "- [x] Create world.js - terrain generation\n")

    assert _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md") is None


def test_junk_directories_do_not_satisfy_the_check(tmp_path: Path):
    """A vendored copy in node_modules is not the work being claimed."""
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "world.js").write_text("//", encoding="utf-8")
    _plan(tmp_path, "- [x] Create world.js\n")

    assert _agent(tmp_path)._plan_truth_nudge(".duende/PLAN.md") is not None
