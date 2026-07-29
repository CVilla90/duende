"""Reading in circles — the drought that is not a drought.

T19 run 12 (2026-07-26) lived nine tool calls, all reads, fifteen minutes, zero
edits, while its analysis was already correct. Every existing rail was blind:
`_no_action_nudge` resets on any tool call and a read is a tool; the loop
detector only watches `run_command`; `_verification_nudge` needs an edit;
`_unfinished_plan_nudge` fires at turn end and was answered with more reading.
"""

from __future__ import annotations

from pathlib import Path

from duende.agent import Agent
from duende.config import Config
from duende.paralysis import ParalysisTracker, nudge_text
from duende.variants import VariantTracker

# What run 12 actually did, in order.
RUN12 = [
    ("use_skill", "verify-interactive-app"),
    ("read_file", ".duende/PLAN.md"),
    ("read_file", "PROMPT.md"),
    ("read_file", "src/game.js"),
    ("read_file", "src/game.js"),
    ("read_file", "src/player.js"),
    ("read_file", "src/game.js"),
    ("read_file", ".duende/PLAN.md"),
    ("read_file", "src/world.js"),
]


def test_the_real_run12_sequence_trips_it():
    t = ParalysisTracker()
    fired = None
    for i, (tool, target) in enumerate(RUN12, start=1):
        if t.record(tool, target):
            fired = i
            break
    assert fired == 8       # before the run wasted its last call


def test_distinct_reads_are_orientation_not_paralysis():
    """Opening many different files at the start of a task is ordinary."""
    t = ParalysisTracker()
    for i in range(20):
        assert t.record("read_file", f"src/file{i}.js") is None


def test_an_edit_resets_it():
    t = ParalysisTracker()
    for _ in range(7):
        t.record("read_file", "same.js")
    assert t.record("edit_file", "same.js") is None
    for _ in range(7):
        assert t.record("read_file", "same.js") is None


def test_a_command_resets_it():
    t = ParalysisTracker()
    for _ in range(7):
        t.record("read_file", "same.js")
    assert t.record("run_command", "pytest") is None
    for _ in range(7):
        assert t.record("read_file", "same.js") is None


def test_repeats_alone_are_not_enough():
    """Two looks at one file is normal; it takes volume AND a repeat."""
    t = ParalysisTracker()
    assert t.record("read_file", "a.js") is None
    assert t.record("read_file", "a.js") is None
    assert t.record("read_file", "b.js") is None


def test_firings_are_bounded():
    t = ParalysisTracker(max_fires=1)
    for _ in range(9):
        t.record("read_file", "a.js")
    for _ in range(20):
        assert t.record("read_file", "a.js") is None


def test_it_does_not_refire_immediately_after_firing():
    t = ParalysisTracker()
    hits = 0
    for _ in range(9):
        if t.record("read_file", "a.js"):
            hits += 1
    assert hits == 1


def test_nudge_names_the_repeated_file_and_demands_a_test():
    msg = nudge_text([".duende/PLAN.md", "src/game.js", "src/game.js"])
    assert "src/game.js" in msg
    assert "must TEST it" in msg
    assert "smallest edit" in msg


def test_agent_wires_it(tmp_path: Path):
    agent = Agent.__new__(Agent)
    agent.cfg = Config(workspace=tmp_path)
    agent.tracer = None
    agent._variants = VariantTracker()
    agent._paralysis = ParalysisTracker()
    agent._ckpt_items = None
    agent._goalpost_nudged = False
    agent._plan_items = None
    agent._mutations_since_plan = 0
    agent._plan_truth_nudged = False

    hit = None
    for tool, target in RUN12:
        hit = agent._post_tool_nudge(tool, {"path": target, "name": target}, True, "")
        if hit:
            break
    assert hit is not None
    kind, msg = hit
    assert kind == "paralysis"
    assert "without changing a single file" in msg
