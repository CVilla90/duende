"""Line endings are the FILE's property, not the platform's.

Live 2026-07-24: every file the agent wrote on Windows was silently converted to
CRLF (write_text defaults to newline=None → "\\n" becomes os.linesep). With
core.autocrlf=false that lands in the commit, so a one-line change produced a
diff touching all 11 lines of a README — unreviewable churn on a real PR.

These tests assert on RAW BYTES. An earlier pass fixed write_file but not
edit_file and still went green, because nothing checked the bytes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.config import Config
from duende.tools.fs import _edit_file, _write_file

LF_BODY = "line one\nline two\nline three\n"
CRLF_BODY = "line one\r\nline two\r\nline three\r\n"


def cfg_for(tmp_path: Path) -> Config:
    return Config(workspace=tmp_path)


def raw(p: Path) -> bytes:
    return p.read_bytes()


# ------------------------------------------------------------------ write_file
def test_write_file_preserves_lf(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes(LF_BODY.encode())
    _write_file(cfg_for(tmp_path), "a.txt", "new one\nnew two\n")
    assert b"\r\n" not in raw(p)
    assert raw(p) == b"new one\nnew two\n"


def test_write_file_preserves_crlf(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes(CRLF_BODY.encode())
    _write_file(cfg_for(tmp_path), "a.txt", "new one\nnew two\n")
    assert raw(p) == b"new one\r\nnew two\r\n"


def test_new_file_defaults_to_lf(tmp_path):
    _write_file(cfg_for(tmp_path), "fresh.txt", "a\nb\n")
    assert raw(tmp_path / "fresh.txt") == b"a\nb\n"


def test_write_file_normalizes_mixed_input_to_one_convention(tmp_path):
    _write_file(cfg_for(tmp_path), "m.txt", "a\r\nb\nc\r\n")
    assert raw(tmp_path / "m.txt") == b"a\nb\nc\n"


# ------------------------------------------------------------------- edit_file
def test_edit_file_preserves_lf(tmp_path):
    p = tmp_path / "b.txt"
    p.write_bytes(LF_BODY.encode())
    _edit_file(cfg_for(tmp_path), "b.txt", "line two", "line TWO")
    assert b"\r\n" not in raw(p)
    assert raw(p) == b"line one\nline TWO\nline three\n"


def test_edit_file_preserves_crlf(tmp_path):
    p = tmp_path / "b.txt"
    p.write_bytes(CRLF_BODY.encode())
    _edit_file(cfg_for(tmp_path), "b.txt", "line two", "line TWO")
    assert raw(p) == b"line one\r\nline TWO\r\nline three\r\n"


def test_edit_file_matches_multiline_anchor_in_a_crlf_file(tmp_path):
    """The model sees \\n from read_file; a CRLF file must still be editable."""
    p = tmp_path / "c.txt"
    p.write_bytes(CRLF_BODY.encode())
    _edit_file(cfg_for(tmp_path), "c.txt", "line one\nline two", "merged")
    assert raw(p) == b"merged\r\nline three\r\n"


def test_edit_file_single_line_change_touches_only_that_line(tmp_path):
    """The actual regression: a one-line edit must not rewrite every line."""
    p = tmp_path / "d.txt"
    original = ("alpha\nbravo\ncharlie\ndelta\n")
    p.write_bytes(original.encode())
    _edit_file(cfg_for(tmp_path), "d.txt", "charlie", "CHARLIE")
    after = raw(p).decode()
    changed = [
        (a, b) for a, b in zip(original.splitlines(), after.splitlines()) if a != b
    ]
    assert changed == [("charlie", "CHARLIE")]
