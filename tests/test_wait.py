"""Tests for the wait tool: validation, real pause, heartbeat, interruptibility.

The heartbeat/cadence tests swap the module's `time` for a fake clock so they
run instantly and deterministically; one test does a real ~1s pause to prove the
tool actually blocks. Run: venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.config import Config
from duende.tools import ToolError
from duende.tools import wait as wait_mod
from duende.tools.wait import _fmt, _wait

CFG = Config()


class FakeClock:
    """monotonic advances only when sleep is called — no real time passes."""

    def __init__(self, start: float = 1000.0):
        self.t = start

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def test_fmt_is_human_readable():
    assert _fmt(45) == "45s"
    assert _fmt(60) == "1m"
    assert _fmt(90) == "1m30s"
    assert _fmt(300) == "5m"


@pytest.mark.parametrize("bad", [0, -5])
def test_rejects_nonpositive(bad):
    with pytest.raises(ToolError):
        _wait(CFG, bad)


def test_rejects_over_ceiling():
    with pytest.raises(ToolError):
        _wait(CFG, wait_mod._MAX_WAIT + 1)


def test_rejects_non_integer():
    with pytest.raises(ToolError):
        _wait(CFG, "not-a-number")


def test_short_wait_actually_blocks_and_beats():
    beats: list[str] = []
    t0 = time.monotonic()
    out = _wait(CFG, 1, _progress=beats.append)
    assert time.monotonic() - t0 >= 0.9          # it really paused
    assert "Waited 1s" in out
    assert len(beats) >= 1                        # first heartbeat is immediate


def test_countdown_cadence_with_fake_clock(monkeypatch):
    monkeypatch.setattr(wait_mod, "time", FakeClock())
    beats: list[str] = []
    out = _wait(CFG, 300, reason="CI", _progress=beats.append)
    assert "Waited 5m (CI)" in out
    # one heartbeat every _HEARTBEAT seconds, starting immediately
    assert len(beats) == math.ceil(300 / wait_mod._HEARTBEAT)
    assert "left" in beats[0]


def test_ctrl_c_during_wait_propagates(monkeypatch):
    """Ctrl+C must abort the turn — the tool must not swallow KeyboardInterrupt."""

    class Boom(FakeClock):
        def sleep(self, s: float) -> None:
            raise KeyboardInterrupt

    monkeypatch.setattr(wait_mod, "time", Boom())
    with pytest.raises(KeyboardInterrupt):
        _wait(CFG, 60)


def test_registered_in_toolbox():
    from duende import tools as toolbox

    assert "wait" in {t.name for t in toolbox.get_tools()}
