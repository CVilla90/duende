"""The "write another numbered probe" thrash rail.

Real families left in the T19 workspace by earlier runs — debug_minecraft.py
through 4, debug_place.py through 4, diagnose_render.py through 4,
test_render.py through 4. Nothing failed and no command repeated, so no existing
rail could see it: the loop detector fingerprints repeated FAILURES, and every
one of these scripts ran fine. They just never answered the question.
"""

from __future__ import annotations

from duende.agent import Agent
from duende.config import Config
from duende.paralysis import ParalysisTracker
from duende.variants import VariantTracker, family, nudge_text


def test_family_strips_trailing_digits():
    assert family("debug_place4.py") == (".", "debug_place")
    assert family("debug_place.py") == (".", "debug_place")
    assert family("src/diagnose_render2.py") == ("src", "diagnose_render")


def test_family_ignores_non_scripts():
    # A content project numbering chapters is doing its job, not thrashing.
    assert family("content/chapter1.md") is None
    assert family("lesson2.html") is None
    assert family("shot_fix2.png") is None


def test_family_exempts_test_directories():
    assert family("tests/test_render2.py") is None
    assert family("spec/probe3.js") is None


def test_third_sibling_trips_it():
    t = VariantTracker()
    assert t.record("debug_place.py") is None
    assert t.record("debug_place2.py") is None
    hit = t.record("debug_place3.py")
    assert hit == ["debug_place.py", "debug_place2.py", "debug_place3.py"]


def test_it_does_not_refire_on_every_later_sibling():
    t = VariantTracker()
    for name in ("d.py", "d2.py", "d3.py"):
        last = t.record(name)
    assert last is not None
    assert t.record("d4.py") is None
    assert t.record("d5.py") is None


def test_rewriting_one_file_is_not_a_variant():
    t = VariantTracker()
    for _ in range(5):
        assert t.record("debug.py") is None


def test_separate_families_do_not_pool():
    t = VariantTracker()
    assert t.record("debug_place.py") is None
    assert t.record("debug_raycast.py") is None
    assert t.record("diagnose_render.py") is None
    assert t.record("verify_game.py") is None


def test_firings_are_bounded():
    t = VariantTracker(max_fires=1)
    for n in ("a.py", "a2.py", "a3.py"):
        t.record(n)
    for n in ("b.py", "b2.py", "b3.py"):
        assert t.record(n) is None


def test_nudge_names_the_files_and_asks_for_the_new_measurement():
    msg = nudge_text(["debug_place.py", "debug_place2.py", "debug_place3.py"])
    assert "debug_place3.py" in msg
    assert "not progress" in msg
    assert "could NOT" in msg


def test_the_real_run10_sequence_trips_at_the_third(tmp_path):
    """Replay of what actually happened, from the workspace timestamps."""
    t = VariantTracker()
    fired_at = None
    for i, name in enumerate(
        ["debug_minecraft.py", "debug_minecraft2.py",
         "debug_minecraft3.py", "debug_minecraft4.py"], start=1
    ):
        if t.record(name):
            fired_at = i
            break
    assert fired_at == 3      # one variant earlier than the run actually stopped


def test_agent_wires_the_tracker(tmp_path):
    agent = Agent.__new__(Agent)
    agent.cfg = Config(workspace=tmp_path)
    agent._variants = VariantTracker()
    agent._paralysis = ParalysisTracker()
    agent._ckpt_items = None
    agent._goalpost_nudged = False
    agent._plan_items = None
    agent.tracer = None
    agent._mutations_since_plan = 0
    agent._plan_truth_nudged = False

    for name in ("probe.py", "probe2.py"):
        assert agent._post_tool_nudge("write_file", {"path": name}, True, "") is None
    hit = agent._post_tool_nudge("write_file", {"path": "probe3.py"}, True, "")
    assert hit is not None
    kind, msg = hit
    assert kind == "variant_thrash"
    assert "probe3.py" in msg
