"""`--prompt-file`: a long eval prompt must not have to survive a shell.

Live 2026-07-24: two launches of the same T8 run died before the first token
because PowerShell 5.1 builds a native command line WITHOUT escaping embedded
double quotes, so `-p "…said \"let me add debug output\"…"` was split mid-sentence
and argparse rejected the tail as unrecognized arguments. A file has no quoting
rules to get wrong.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.cli import main, read_prompt_file

# The exact shape that broke the launch: double quotes, apostrophes, newlines,
# backticks and a leading-dash bullet line.
NASTY = '''Continue the build.

The previous session said "let me add debug output" three times.
It raised `TypeError: unhashable type: 'dict'`.
  - Do a real checkout
'''


def test_reads_a_prompt_with_shell_hostile_characters(tmp_path):
    p = tmp_path / "task.txt"
    p.write_text(NASTY, encoding="utf-8")
    got = read_prompt_file(p)
    assert '"let me add debug output"' in got
    assert "'dict'" in got
    assert "`TypeError" in got
    assert "  - Do a real checkout" in got
    assert got.count("\n") >= 4, "newlines must survive"


def test_strips_a_utf8_bom(tmp_path):
    p = tmp_path / "bom.txt"
    p.write_bytes(b"\xef\xbb\xbfbuild the thing")
    assert read_prompt_file(p) == "build the thing"


def test_missing_file_is_a_clear_error(tmp_path):
    with pytest.raises(ValueError, match="cannot read"):
        read_prompt_file(tmp_path / "nope.txt")


@pytest.mark.parametrize("body", ["", "   \n\n\t "])
def test_empty_file_is_rejected(tmp_path, body):
    p = tmp_path / "empty.txt"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match="is empty"):
        read_prompt_file(p)


def test_cli_rejects_both_prompt_and_prompt_file(tmp_path, capsys):
    p = tmp_path / "task.txt"
    p.write_text("hello", encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["-p", "inline", "--prompt-file", str(p)])
    assert "not both" in capsys.readouterr().err


def test_cli_reports_an_unreadable_prompt_file(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["--prompt-file", str(tmp_path / "nope.txt")])
    assert "cannot read" in capsys.readouterr().err
