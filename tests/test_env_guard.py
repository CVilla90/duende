"""Bare `python` must not reach someone else's virtual environment.

Live 2026-07-25 (T19 run 8): the prompt said in bold that Python is
`..\\..\\sandbox\\mc_env\\Scripts\\python.exe` and that bare `python`/`pip` would
hit an unrelated project's venv — the user's paid work. Run 7 obeyed; run 8,
same prompt, ran `cd <workspace>; python verify_final.py` five times. It
WORKED, because that venv happened to have Playwright — so nothing failed and
nothing warned.

Run: venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.config import Config
from duende.env_guard import block_reason

REQUIRED = r"..\..\sandbox\mc_env\Scripts\python.exe"


def cfg() -> Config:
    return Config(required_python=REQUIRED)


# ------------------------------------------------------- off unless configured
def test_silent_when_no_interpreter_is_declared():
    """Projects without an environment constraint must be unaffected."""
    assert block_reason(Config(), "python anything.py") is None


# ------------------------------------------------------------- the live command
def test_blocks_the_exact_command_from_run_8():
    r = block_reason(cfg(), r"cd C:\Users\carlo\code\x; python verify_final.py 2>&1")
    assert r is not None
    assert REQUIRED in r, "the reason must name the interpreter to use instead"


def test_blocks_a_bare_python_as_the_first_token():
    assert block_reason(cfg(), "python verify.py") is not None


def test_explains_why_a_working_command_is_still_wrong():
    """The trap is that it SUCCEEDS in the wrong environment."""
    r = block_reason(cfg(), "python verify.py")
    assert "green result from the wrong place" in r


# --------------------------------------------------- installs are the real damage
def test_pip_install_is_called_out_as_a_write():
    r = block_reason(cfg(), "pip install playwright")
    assert r is not None and "WRITE to that environment" in r


def test_python_m_pip_install_is_caught():
    assert block_reason(cfg(), "python -m pip install requests") is not None


def test_other_package_managers_are_covered():
    for cmd in ("poetry add requests", "uv sync", "conda install numpy"):
        assert block_reason(cfg(), cmd) is not None, cmd


# ------------------------------------------------- explicit paths stay allowed
def test_allows_the_required_interpreter():
    assert block_reason(cfg(), rf"{REQUIRED} verify_final.py") is None


def test_allows_any_explicitly_pathed_interpreter():
    for cmd in (
        r"C:\Users\carlo\code\Brainstorm\Duende\sandbox\mc_env\Scripts\python.exe x.py",
        r".\venv\Scripts\python.exe -m pytest",
        r"& 'C:\tools\env\Scripts\python.exe' verify.py",
        "./venv/bin/python -m pytest tests -q",
        "/usr/bin/python3 script.py",
    ):
        assert block_reason(cfg(), cmd) is None, cmd


def test_does_not_fire_on_unrelated_words():
    """`pythonpath`, `pyproject.toml` and friends are not interpreters."""
    for cmd in (
        "Get-Content pyproject.toml",
        "echo $env:PYTHONPATH",
        "Get-ChildItem *.py",
    ):
        assert block_reason(cfg(), cmd) is None, cmd


def test_catches_a_bare_interpreter_hiding_after_a_separator():
    """`cd x && python y` is the shape that slipped past a first-token check."""
    assert block_reason(cfg(), "cd demos/mc && python verify.py") is not None
    assert block_reason(cfg(), "npm run build | python parse.py") is not None
