"""A command can exit 0 and still be reporting failure.

Live 2026-07-25 (T19): the agent wrote its own `verify_game.py`, which printed
per-check lines like "Block break/place: FAIL" and exited 0 whatever happened.
The loop detector counted only `not ok` or a nonzero exit code, so each re-run
of an unchanged, still-failing verification registered as a SUCCESS — and the
"you have hit the same failure 3 times, stop and rethink" rail could never fire
while the agent rewrote the same file against the same symptom.

Home-grown check scripts that report rather than exit are extremely common, so
this is not a Minecraft-specific fix.
"""

from __future__ import annotations

from duende.agent import Agent
from duende.config import Config


def _agent() -> Agent:
    agent = Agent.__new__(Agent)
    agent.cfg = Config()
    agent._cmd_fails = {}
    return agent


def _strike(agent: Agent, output: str, times: int) -> list[str | None]:
    return [agent._loop_nudge("python verify.py", True, output) for _ in range(times)]


def test_uppercase_fail_on_exit_zero_still_strikes():
    out = "Movement: PASS\nBlock break: FAIL\n[exit code: 0]"

    msgs = _strike(_agent(), out, 3)

    assert msgs[0] is None and msgs[1] is None
    assert msgs[2] is not None and "3 " in msgs[2]


def test_traceback_counts_even_when_swallowed():
    out = "Traceback (most recent call last)\n  ...\nValueError: x\n[exit code: 0]"

    assert _strike(_agent(), out, 3)[2] is not None


def test_all_passing_output_never_strikes():
    """The safety property: a green run must never look like a loop."""
    out = "Movement: PASS\nBreak: PASS\nPlace: PASS\nVERDICT: PASS\n[exit code: 0]"

    assert _strike(_agent(), out, 5) == [None] * 5


def test_zero_failed_summary_is_not_a_failure():
    out = "Ran 12 checks, 0 FAILED\nVERDICT: PASS\n[exit code: 0]"

    assert _strike(_agent(), out, 5) == [None] * 5


def test_a_changed_failure_reads_as_progress():
    """Fixing one thing and hitting the next is work, not a loop."""
    agent = _agent()

    first = [agent._loop_nudge("python verify.py", True, "Break: FAIL\n[exit code: 0]")
             for _ in range(2)]
    then = agent._loop_nudge("python verify.py", True, "Place: FAIL\n[exit code: 0]")

    assert first == [None, None]
    assert then is None       # different symptom -> fresh streak


def test_recovery_clears_the_streak():
    agent = _agent()
    agent._loop_nudge("python verify.py", True, "Break: FAIL\n[exit code: 0]")
    agent._loop_nudge("python verify.py", True, "Break: FAIL\n[exit code: 0]")

    agent._loop_nudge("python verify.py", True, "VERDICT: PASS\n[exit code: 0]")
    after = agent._loop_nudge("python verify.py", True, "Break: FAIL\n[exit code: 0]")

    assert after is None      # streak reset by the green run
