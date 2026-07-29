"""The loop detector must count distinct FAILURES, not invocations.

Live 2026-07-24 (T8): `python -m pytest tests/ -q` struck the detector three
separate times while the agent was correctly working through a list of unrelated
bugs. The output changed every run — from 20 collection errors, to 19 assertion
failures, to 1 — but only the command TEXT was compared, so legitimate progress
read as a loop. Re-running your test suite is the most common legitimate reason
to repeat a command.

The rule now: a NEW error message means progress; the SAME error message again
means a loop.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import Agent, _fingerprint

CMD = "python -m pytest tests/ -q"


def agent() -> Agent:
    a = Agent.__new__(Agent)
    a._cmd_fails = {}
    return a


# ------------------------------------------------------- the live false strike
def test_progressing_through_different_errors_never_strikes():
    a = agent()
    for out in (
        "20 errors in 1.26s\nAttributeError: 'ScalarResult' object has no attribute 'count'",
        "19 failed, 1 passed in 2.99s\nSyntaxError: non-default argument follows default argument",
        "10 failed, 10 passed in 1.82s\nTypeError: unhashable type: 'dict'",
        "1 failed, 19 passed in 1.71s\nAssertionError: OVERSOLD",
    ):
        assert a._loop_nudge(CMD, True, out + " [exit code: 1]") is None


def test_the_same_error_three_times_still_strikes():
    a = agent()
    out = "1 failed in 1.00s\nTypeError: unhashable type: 'dict' [exit code: 1]"
    assert a._loop_nudge(CMD, True, out) is None
    assert a._loop_nudge(CMD, True, out) is None
    nudge = a._loop_nudge(CMD, True, out)
    assert nudge and "SAME error 3 times" in nudge


def test_only_the_duration_changing_is_the_same_failure():
    """The exact reason a naive hash would disable the detector entirely."""
    a = agent()
    for secs in ("1.26", "2.99", "1.71"):
        last = a._loop_nudge(CMD, True, f"1 failed in {secs}s\nboom [exit code: 1]")
    assert last and "SAME error 3 times" in last


def test_a_changed_failure_count_is_a_different_failure():
    """Integers must survive masking: 18 failed -> 2 failed is real progress."""
    a = agent()
    assert _fingerprint("18 failed, 2 passed") != _fingerprint("2 failed, 18 passed")


def test_alternating_between_two_failures_eventually_strikes():
    """A/B/A/B is still a loop — it just takes longer to prove."""
    a = agent()
    fired = None
    for out in ["A boom", "B boom"] * 3:
        fired = fired or a._loop_nudge(CMD, True, out + " [exit code: 1]")
    assert fired is not None, "an A/B cycle must not evade the detector forever"


def test_success_clears_the_whole_command():
    a = agent()
    out = "boom [exit code: 1]"
    a._loop_nudge(CMD, True, out)
    a._loop_nudge(CMD, True, out)
    assert a._loop_nudge(CMD, True, "20 passed in 1.71s") is None   # green run
    assert a._loop_nudge(CMD, True, out) is None                    # back to 1
    assert a._loop_nudge(CMD, True, out) is None                    # 2, quiet


# ------------------------------------------------------------- fingerprinting
@pytest.mark.parametrize("a,b", [
    ("done in 1.26s", "done in 9.87s"),                       # durations
    ("at 0x7f0acc11", "at 0x55ffab02"),                       # addresses
    (r"C:\Temp\t8_grade_abc\shop\app.py", r"C:\Temp\t8_grade_xyz\shop\app.py"),
    ("/tmp/pytest-123/x", "/tmp/pytest-999/x"),               # temp dirs
    ("failed   in  1.0s", "failed in 1.0s"),                  # whitespace
])
def test_run_to_run_noise_is_masked(a, b):
    assert _fingerprint(a) == _fingerprint(b)


def test_a_real_difference_survives_masking():
    assert _fingerprint("TypeError: unhashable") != _fingerprint("AttributeError: no attr")
