"""edit_file near-miss hints: the failure mode observed live 2026-07-24.

An agent burned 2 failed edits + 4 investigative commands because the only
difference between its old_string and the file was a non-ASCII em-dash, and the
error message showed it nothing. These pin the hint behaviour.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.config import Config
from duende.tools import ToolError
from duende.tools.fs import _edit_file, _near_miss

# The real shape: an em-dash the model reproduced as a plain hyphen.
REAL = "A tiny project used to test Duende — the local agent.\nSecond line here.\n"


def cfg_for(tmp_path: Path) -> Config:
    return Config(workspace=tmp_path)


def write(tmp_path: Path, body: str, name: str = "README.md") -> str:
    (tmp_path / name).write_text(body, encoding="utf-8")
    return name


def test_hint_quotes_the_real_line_on_dash_mismatch(tmp_path):
    name = write(tmp_path, REAL)
    with pytest.raises(ToolError) as e:
        _edit_file(cfg_for(tmp_path), name,
                   "A tiny project used to test Duende - the local agent.", "x")
    msg = str(e.value)
    assert "ACTUALLY contains" in msg
    assert "Duende — the local agent." in msg      # the true bytes are shown
    assert "non-ASCII" in msg                       # and the likely cause named


def test_hint_flags_ambiguity_when_many_lines_match(tmp_path):
    name = write(tmp_path, "repeat me here\n" * 6)
    with pytest.raises(ToolError) as e:
        _edit_file(cfg_for(tmp_path), name, "repeat me hereX", "y")
    assert "include more surrounding context" in str(e.value)


def test_hint_tells_you_to_reread_when_nothing_resembles(tmp_path):
    name = write(tmp_path, REAL)
    with pytest.raises(ToolError) as e:
        _edit_file(cfg_for(tmp_path), name, "totally unrelated content xyz", "y")
    assert "Nothing in the file resembles" in str(e.value)


def test_short_anchor_gets_no_noisy_hint():
    assert _near_miss("some text here", "ab") == ""


def test_successful_edit_still_works(tmp_path):
    name = write(tmp_path, REAL)
    out = _edit_file(cfg_for(tmp_path), name, "Second line here.", "Replaced.")
    assert "Replaced 1 occurrence" in out
    assert "Replaced." in (tmp_path / name).read_text(encoding="utf-8")


def test_ambiguous_exact_match_error_is_unchanged(tmp_path):
    """The >1 occurrence path must keep its own message, not the near-miss one."""
    name = write(tmp_path, "dup line\ndup line\n")
    with pytest.raises(ToolError) as e:
        _edit_file(cfg_for(tmp_path), name, "dup line", "x")
    assert "appears 2 times" in str(e.value)
