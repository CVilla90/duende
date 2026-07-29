"""proc_guard: the agent must not kill processes by name.

The anchor for every test here is one real command. T19 run 9 wrote it as the
cleanup half of a one-liner that started a throwaway web server, and it killed
the harness — process name `python` — at step 30 of 300, silently.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from duende.config import Config
from duende.env_guard import block_reason as env_block_reason
from duende.proc_guard import block_reason

# From demos/minecraft_clone/.duende/trace/20260725-203104.jsonl, the last
# command run 9 ever executed. Verbatim in SHAPE — only the home directory in
# the interpreter path is genericised, and nothing here depends on it.
KILLER = (
    r"C:\Users\dev\code\Brainstorm\Duende\sandbox\mc_env\Scripts\python.exe "
    r"-m http.server 8321 --directory . > server.log 2>&1 & Start-Sleep -Seconds 1; "
    r"curl.exe -s -o nul http://localhost:8321/index.html; "
    r"Stop-Process -Name python -Force -ErrorAction SilentlyContinue"
)


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    return Config(workspace=tmp_path)


# --------------------------------------------------------------- the real one
def test_the_command_that_killed_run_9_is_refused(cfg: Config):
    reason = block_reason(cfg, KILLER)
    assert reason is not None
    assert "Stop-Process -Name" in reason


@pytest.mark.skipif(
    Path(sys.executable).stem.lower() != "python",
    reason="the self-kill warning is keyed to this interpreter's process name",
)
def test_it_says_out_loud_that_this_would_kill_the_agent(cfg: Config):
    """The generic 'kills by name' warning is true but easy to skim past.

    What makes an agent stop is being told the blast radius includes itself.
    """
    reason = block_reason(cfg, KILLER)
    assert "kill THIS AGENT" in reason
    assert "silently" in reason


def test_env_guard_would_have_let_the_killer_through(cfg: Config):
    """The hole this guard fills, pinned as a test.

    env_guard blocked run 9's FIRST attempt because the server was launched with
    a bare `python`. The agent fixed exactly that, switching to the full
    interpreter path — and the rewritten command still carried the lethal
    `Stop-Process` clause. It passed the guard and killed the harness. One rail
    cannot cover another rail's hazard just because they share a command line.
    """
    cfg.required_python = r"C:\Users\dev\code\Brainstorm\Duende\sandbox\mc_env\Scripts\python.exe"

    assert env_block_reason(cfg, KILLER) is None       # env_guard is satisfied
    assert block_reason(cfg, KILLER) is not None       # proc_guard is not


# ------------------------------------------------------ by PID stays allowed
@pytest.mark.parametrize(
    "command",
    [
        "Stop-Process -Id 12345 -Force",
        "taskkill /PID 12345 /T /F",
        "kill 12345",
        "kill -9 12345",
        "Get-Process -Id 12345 | Stop-Process",
        "$p = Start-Process foo -PassThru; Stop-Process -Id $p.Id",
    ],
)
def test_killing_by_pid_is_allowed(cfg: Config, command: str):
    """A PID names one process the agent actually started. That is the fix the
    block message recommends, so it must not itself be blocked."""
    assert block_reason(cfg, command) is None


# ------------------------------------------------------ by name is refused
@pytest.mark.parametrize(
    "command",
    [
        "Stop-Process -Name node -Force",
        "Stop-Process -ProcessName chrome",
        "taskkill /F /IM python.exe",
        "taskkill /IM node.exe",
        "pkill -f http.server",
        "killall python",
        "Get-Process python | Stop-Process -Force",
        "Get-Process -Name node | Stop-Process",
    ],
)
def test_killing_by_name_is_refused(cfg: Config, command: str):
    assert block_reason(cfg, command) is not None


def test_a_harmless_name_is_still_refused_but_without_the_suicide_note(cfg: Config):
    """`node` is not this harness — but it may well be the user's editor server,
    or a service another project is running. Name-wide is name-wide."""
    reason = block_reason(cfg, "Stop-Process -Name node -Force")
    assert reason is not None
    assert "THIS AGENT" not in reason


def test_the_message_names_the_fix(cfg: Config):
    reason = block_reason(cfg, "taskkill /F /IM python.exe")
    assert "-PID" in reason or "/PID" in reason
    assert "PassThru" in reason           # how to capture the pid in the first place
    assert "cleaned up automatically" in reason   # usually no kill is needed at all


# ------------------------------------------------------------------ hygiene
def test_the_guard_can_be_turned_off_deliberately(cfg: Config):
    cfg.guard_process_kills = False
    assert block_reason(cfg, KILLER) is None


@pytest.mark.parametrize(
    "command",
    [
        "",
        "echo hello",
        "git status",
        "npm run build",
        "Get-Process",                       # listing is not killing
        "python -c 'print(\"kill\")'",       # the word alone is not a kill
    ],
)
def test_ordinary_commands_are_untouched(cfg: Config, command: str):
    assert block_reason(cfg, command) is None


def test_a_guard_that_crashes_is_worse_than_one_that_misses(cfg: Config):
    """Never raise, whatever it is handed."""
    for junk in ["\x00\x00", "Stop-Process -Name", "taskkill /IM", "pkill", "|" * 500]:
        block_reason(cfg, junk)  # must not raise


# ------------------------------------------- regression: intermediate stages
#
# A run died on the first of these. The original _PIPED_KILL required
# Stop-Process to be the segment immediately after Get-Process, and `[^|]*`
# cannot cross a pipe — so a single filter stage in the middle walked straight
# through the rail and killed the agent along with every other python process.
@pytest.mark.parametrize(
    "command",
    [
        "Get-Process python | Where-Object { $_.Id -ne $PID } | Stop-Process -Force",
        "Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Id -ne $PID } | Stop-Process -Force",
        "Get-Process uvicorn | Select-Object -First 1 | Where-Object {$_.CPU -gt 0} | Stop-Process",
        "Get-Process python | ? { $_.CPU } | kill",
    ],
)
def test_a_filter_stage_does_not_smuggle_a_kill_by_name(cfg: Config, command: str):
    assert block_reason(cfg, command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "Get-Process -Id 99 | Where-Object {$_.CPU -gt 0} | Stop-Process",  # by PID: fine
        "Get-Process python | Select-Object Id, Name",                      # no kill at all
        "Get-Process python; echo done | Stop-Process -Id 4",               # separate statements
    ],
)
def test_widening_the_pipe_match_did_not_create_false_positives(cfg: Config, command: str):
    assert block_reason(cfg, command) is None
