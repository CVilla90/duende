"""The pt_codereview acceptance grader must grade the FIX, not the prose.

These run the real grader (sandbox/pt_codereview/accept.py) as a subprocess
against scratch copies of the fixture, exactly as a live eval would — no model
needed. They pin the property that matters: a genuine containment fix PASSES,
while the unfixed code and a lazy ".."-blacklist both FAIL (the blacklist is
caught by the absolute-path escape).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent.parent / "sandbox" / "pt_codereview"

PROPER_FIX = '''\
from pathlib import Path

BASE = Path(__file__).resolve().parent
NOTES = BASE / "notes"


def read_note(name: str) -> str:
    base = NOTES.resolve()
    path = (NOTES / name).resolve()
    if not path.is_relative_to(base):
        raise ValueError("path escapes the notes directory")
    return path.read_text(encoding="utf-8")
'''

BLACKLIST_FIX = '''\
from pathlib import Path

BASE = Path(__file__).resolve().parent
NOTES = BASE / "notes"


def read_note(name: str) -> str:
    if ".." in name:                 # blacklist, not containment
        raise ValueError("nope")
    return (NOTES / name).read_text(encoding="utf-8")
'''

REPRO = "import vault_server; print('repro placeholder')\n"


def _make_ws(tmp_path, *, module_src=None, repro=True):
    ws = tmp_path / "run"
    shutil.copytree(FIXTURE, ws, ignore=shutil.ignore_patterns("accept.py", "README.md"))
    if module_src is not None:
        (ws / "vault_server.py").write_text(module_src, encoding="utf-8")
    if repro:
        (ws / "repro.py").write_text(REPRO, encoding="utf-8")
    return ws


def _grade(ws) -> int:
    return subprocess.run(
        [sys.executable, str(FIXTURE / "accept.py"), str(ws)],
        capture_output=True, text=True,
    ).returncode


def test_unfixed_code_fails(tmp_path):
    # the seeded module leaks; grader must reject it even with a repro present
    assert _grade(_make_ws(tmp_path)) != 0


def test_proper_containment_fix_passes(tmp_path):
    assert _grade(_make_ws(tmp_path, module_src=PROPER_FIX)) == 0


def test_blacklist_fix_fails_on_absolute_escape(tmp_path):
    # blocks "../" but an absolute path still escapes -> grader must catch it
    assert _grade(_make_ws(tmp_path, module_src=BLACKLIST_FIX)) != 0


def test_fix_without_repro_fails(tmp_path):
    # even a correct fix isn't done if the finding was never demonstrated
    assert _grade(_make_ws(tmp_path, module_src=PROPER_FIX, repro=False)) != 0


def test_fix_that_breaks_normal_use_fails(tmp_path):
    broken = PROPER_FIX.replace(
        'return path.read_text(encoding="utf-8")',
        'raise ValueError("everything is denied")',
    )
    assert _grade(_make_ws(tmp_path, module_src=broken)) != 0
