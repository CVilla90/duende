"""Tests for the process reaper.

The unit tests cover the reporting surface. The two at the bottom are the ones
that matter, and they are an A/B on the real OS: the SAME detached grandchild
survives its parent without the reaper and dies with it. A test that only
asserted "install() returned active" would be another green proxy over a
broken artifact — which is the exact failure mode this harness exists to catch.

Run: venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from duende import reaper
from duende.reaper import ReaperStatus

WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="job objects are Windows-only")


@pytest.fixture(autouse=True)
def _clean_module_state():
    yield
    reaper._reset_for_tests()


# --- reporting surface -------------------------------------------------------

def test_status_names_the_state_in_words():
    assert str(ReaperStatus(True, "all good")).startswith("process reaper active")
    assert "INACTIVE" in str(ReaperStatus(False, "nope"))


def test_non_windows_is_inactive_and_says_why(monkeypatch):
    monkeypatch.setattr(reaper.os, "name", "posix")
    status = reaper.install()
    assert not status.active
    # The reason has to tell a human what it means for them, not just fail.
    assert "outlive" in status.detail


def test_install_is_idempotent(monkeypatch):
    monkeypatch.setattr(reaper, "_JOB", object())
    status = reaper.install()
    assert status.active and status.detail == "already installed"


def test_survivors_is_empty_when_not_installed():
    assert reaper.survivors() == []


def test_leak_report_is_none_when_nothing_leaked(monkeypatch):
    monkeypatch.setattr(reaper, "survivors", lambda: [])
    assert reaper.leak_report() is None


def test_leak_report_counts_and_names_what_leaked(monkeypatch):
    monkeypatch.setattr(reaper, "survivors", lambda: [
        (101, "python.exe"), (102, "python.exe"), (103, "chrome.exe"),
    ])
    line = reaper.leak_report()
    assert "3 helper process(es)" in line
    assert "python.exe" in line and "chrome.exe" in line
    # …and it must say what to do differently next time.
    assert "same turn" in line


# --- the real proof: A/B on a detached grandchild ----------------------------

SLEEP_SECS = 25  # short enough that a failed cleanup self-heals quickly

DRIVER = """
import subprocess, sys
sys.path.insert(0, {repo!r})
{install}
DETACHED_PROCESS = 0x00000008
p = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep({sleep})"],
    creationflags=DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
print(p.pid)
"""


def _run_driver(tmp_path: Path, *, with_reaper: bool) -> int:
    """Start a process that detaches a grandchild, then exits. Returns its PID.

    DETACHED_PROCESS is how `Start-Process` behaves — the grandchild is not in
    the parent's tree, so `taskkill /T` on the parent never touches it. That is
    precisely the leak seen in Session 10.
    """
    install = (
        "from duende import reaper\n"
        "st = reaper.install()\n"
        "assert st.active, st.detail"
        if with_reaper else "pass"
    )
    script = tmp_path / f"driver_{with_reaper}.py"
    script.write_text(
        textwrap.dedent(DRIVER).format(
            repo=str(REPO), install=install, sleep=SLEEP_SECS
        ),
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return int(done.stdout.strip())


def _alive(pid: int) -> bool:
    """True while the PID is a running process.

    Nothing holds a handle to the grandchild once its parent is gone, so a
    terminated process cannot be opened at all.
    """
    STILL_ACTIVE = 259
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _kill(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)


def _wait_until_gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.25)
    return not _alive(pid)


@WINDOWS_ONLY
def test_detached_helper_SURVIVES_without_the_reaper(tmp_path):
    """The control. Without this, the treatment test proves nothing — a PID
    that was never alive would also read as 'gone'."""
    pid = _run_driver(tmp_path, with_reaper=False)
    try:
        assert _alive(pid), "control grandchild died on its own; test is invalid"
        assert not _wait_until_gone(pid, 2), "it should outlive its parent"
    finally:
        _kill(pid)


@WINDOWS_ONLY
def test_detached_helper_DIES_with_the_reaper(tmp_path):
    pid = _run_driver(tmp_path, with_reaper=True)
    try:
        assert _wait_until_gone(pid, 10), (
            f"pid {pid} outlived the run — the reaper did not hold it"
        )
    finally:
        _kill(pid)  # no-op when it worked
