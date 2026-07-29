"""A reply with no tool call AND no text must not end the run.

Live 2026-07-24 (T8 FastAPI shop, unattended `-y`): the model ruminated for a
whole turn — promising "let me add debug output and run the tests" three times
without doing it, ending "I've been going in circles for too long" — then
returned no tool call and no content. Every other rail waved it through, so the
loop took the empty string as the final answer and stopped at step 60 of 120
with three PLAN.md items unticked and the app still broken.

A quiet stop is the worst failure in a long-horizon one-shot: budget unspent,
work unfinished, nothing obviously wrong.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import _MAX_EMPTY_REPLIES, Agent
from duende.config import Config

PLAN = """# Plan
## Checklist
- [x] Skeleton created
- [x] Phase 2: Cart routes
- [ ] Phase 5: README.md + full test suite green
- [ ] Publish to GitHub via feature branch + PR + squash merge
"""


def agent_for(tmp_path: Path, plan: str | None = None) -> Agent:
    a = Agent.__new__(Agent)
    a.cfg = Config(workspace=tmp_path)
    a._empty_replies = 0
    if plan is not None:
        (tmp_path / ".duende").mkdir(parents=True, exist_ok=True)
        (tmp_path / ".duende" / "PLAN.md").write_text(plan, encoding="utf-8")
    return a


# ------------------------------------------------------------- the live case
def test_empty_reply_is_nudged_not_accepted(tmp_path):
    """The exact end-of-run condition from the live failure."""
    n = agent_for(tmp_path, PLAN)._stall_nudge("")
    assert n is not None
    assert "no tool call and no text" in n
    assert "budget" in n


def test_nudge_names_the_unfinished_plan_items(tmp_path):
    n = agent_for(tmp_path, PLAN)._stall_nudge("")
    assert "Publish to GitHub" in n
    assert "full test suite green" in n
    assert "Skeleton created" not in n, "ticked items must not be listed"


@pytest.mark.parametrize("text", ["", "   ", "\n\n", "\t \n"])
def test_whitespace_only_counts_as_empty(tmp_path, text):
    assert agent_for(tmp_path, PLAN)._stall_nudge(text) is not None


# ------------------------------------------------- a real answer still stands
def test_a_real_final_answer_is_not_nudged(tmp_path):
    a = agent_for(tmp_path, PLAN)
    assert a._stall_nudge("The shop is built and all tests pass.") is None


def test_a_blocker_report_is_not_nudged(tmp_path):
    """Reporting a genuine blocker in words is a legitimate way to finish."""
    a = agent_for(tmp_path, PLAN)
    assert a._stall_nudge("I cannot proceed: the database file is locked.") is None


# ------------------------------------------------------------------- bounded
def test_re_prompting_is_bounded(tmp_path):
    a = agent_for(tmp_path, PLAN)
    fired = [a._stall_nudge("") for _ in range(_MAX_EMPTY_REPLIES + 3)]
    assert all(f is not None for f in fired[:_MAX_EMPTY_REPLIES])
    assert all(f is None for f in fired[_MAX_EMPTY_REPLIES:]), (
        "a wedged model must not spin the loop forever"
    )


# ----------------------------------------------------------------- plan todo
def test_works_with_no_plan_file(tmp_path):
    n = agent_for(tmp_path)._stall_nudge("")
    assert n is not None
    assert "PLAN.md" not in n


def test_fully_ticked_plan_adds_no_unfinished_clause(tmp_path):
    n = agent_for(tmp_path, "- [x] one\n- [x] two\n")._stall_nudge("")
    assert n is not None
    assert "unticked" not in n


def test_plan_todo_parses_and_caps(tmp_path):
    a = agent_for(tmp_path, "\n".join(f"- [ ] item {i}" for i in range(9)))
    todo = a._plan_todo()
    assert todo == [f"item {i}" for i in range(4)], todo


def test_plan_todo_ignores_non_checklist_lines(tmp_path):
    a = agent_for(tmp_path, "# Title\nsome prose\n- [ ] real item\n- bullet\n")
    assert a._plan_todo() == ["real item"]
