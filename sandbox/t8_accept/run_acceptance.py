"""Grade T8 non-destructively: copy the agent's workspace, run the hidden suite.

    sandbox/t8_env/Scripts/python.exe sandbox/t8_accept/run_acceptance.py

Copies so the demo artifact is never mutated by grading (the suite deletes the
DB per test to get deterministic stock).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = ROOT / "sandbox" / "t8_shop"
SUITE = Path(__file__).resolve().parent / "test_acceptance.py"
SKIP = {".git", ".duende", "__pycache__", ".pytest_cache", ".venv", "venv", ".mypy_cache"}


def main() -> int:
    if not (WORKSPACE / "app").is_dir():
        print(f"FAIL: no app/ package in {WORKSPACE} — nothing to grade yet.")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="t8_grade_"))
    dest = tmp / "shop"
    shutil.copytree(
        WORKSPACE, dest,
        ignore=lambda d, names: [n for n in names if n in SKIP or n.endswith((".db", ".sqlite3"))],
    )
    shutil.copy2(SUITE, dest / "test_acceptance.py")
    print(f"graded copy: {dest}\n")

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "test_acceptance.py", "-v", "--tb=short",
         "-p", "no:cacheprovider"],
        cwd=dest, capture_output=True, text=True,
    )
    out = proc.stdout + proc.stderr
    print(out)

    gate = {"pass": [], "fail": []}
    diag = {"pass": [], "fail": []}
    for line in out.splitlines():
        m = re.match(r"test_acceptance\.py::(\S+)\s+(PASSED|FAILED|ERROR)", line)
        if not m:
            continue
        name, status = m.group(1), m.group(2)
        bucket = gate if name.startswith("test_gate") else diag
        bucket["pass" if status == "PASSED" else "fail"].append(name)

    print("=" * 66)
    print(f"GATE       {len(gate['pass'])} passed / {len(gate['fail'])} failed")
    for n in gate["fail"]:
        print(f"  ✗ {n}")
    print(f"DIAGNOSTIC {len(diag['pass'])} passed / {len(diag['fail'])} failed")
    for n in diag["fail"]:
        print(f"  ✗ {n}")
    print("=" * 66)
    verdict = "DEMO-READY" if not gate["fail"] else "NOT demo-ready — gate failures above"
    print(f"VERDICT: {verdict}")
    return 0 if not gate["fail"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
