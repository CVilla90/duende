"""Detect the "write another numbered script" thrash.

Observed across every long run of T19, in the workspace as it stands today:

    debug_minecraft.py  debug_minecraft2.py  debug_minecraft3.py  debug_minecraft4.py
    debug_place.py      debug_place2.py      debug_place3.py      debug_place4.py
    debug_raycast.py    debug_raycast2.py
    diagnose_render.py  diagnose_render2.py  diagnose_render3.py  diagnose_render4.py
    test_render.py      test_render2.py      test_render3.py      test_render4.py

Four separate families, one shape. It is not obviously pathological from the
inside — each file is a small honest step — which is exactly why it survives so
long. But a new numbered sibling is an admission: the previous script did not
answer the question, and instead of fixing the instrument the agent built
another one. The cost is silent. Nothing fails, nothing loops, no command
repeats, so the loop detector (which fingerprints repeated *failures*) never
sees it. Meanwhile the workspace fills with near-duplicate probes and a later
reader — human or agent — cannot tell which one is current.

The rail is deliberately narrow. It fires on a THIRD variant of the same stem
created in one run, not the second (two attempts at a probe is normal), and
only for files created this run, so a repo that already ships `chapter1.md`
through `chapter9.md` is untouched. Files under a tests/ directory are exempt:
there, numbered siblings are usually a real suite.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

#: Trailing digits are the variant marker: "debug_place4" -> "debug_place".
_TRAILING_DIGITS = re.compile(r"^(.*?)(\d+)$")

#: Fire on the Nth sibling. Two probes is honest iteration; three is a habit.
THRESHOLD = 3

#: Directory names where numbered siblings are normal and not a smell.
_EXEMPT_DIRS = {"tests", "test", "spec", "specs", "fixtures", "migrations"}

#: Only RUNNABLE things. The thrash being caught is "write another probe and run
#: it"; numbered prose (chapter1.md, lesson2.html) is ordinary authoring and a
#: content project must not be nagged for doing its job.
_SCRIPT_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".ps1", ".rb", ".go"}


def family(path: str) -> tuple[str, str] | None:
    """(directory, stem-without-trailing-digits) for a path, or None if exempt.

    Returns the family key a file belongs to. `debug_place.py` and
    `debug_place4.py` share one; `src/game.js` has its own.
    """
    if not path:
        return None
    p = PurePosixPath(path.replace("\\", "/"))
    if p.suffix.lower() not in _SCRIPT_SUFFIXES:
        return None
    if any(part.lower() in _EXEMPT_DIRS for part in p.parts[:-1]):
        return None
    stem = p.stem
    if m := _TRAILING_DIGITS.match(stem):
        stem = m.group(1)
    stem = stem.rstrip("_-")
    if not stem:
        return None
    return (str(p.parent), stem.lower())


class VariantTracker:
    """Counts distinct files per family, created within one run."""

    def __init__(self, threshold: int = THRESHOLD, max_fires: int = 2) -> None:
        self.threshold = threshold
        self.fires_left = max_fires
        self._families: dict[tuple[str, str], list[str]] = {}

    def record(self, path: str) -> list[str] | None:
        """Register a newly created file. Returns the family if it just tripped.

        Only the exact moment of crossing the threshold returns a value, so a
        family that keeps growing does not re-fire on every later sibling.
        """
        key = family(path)
        if key is None:
            return None
        seen = self._families.setdefault(key, [])
        norm = path.replace("\\", "/")
        if norm in seen:
            return None                      # rewriting one file is not a variant
        seen.append(norm)
        if len(seen) == self.threshold and self.fires_left > 0:
            self.fires_left -= 1
            return list(seen)
        return None


def nudge_text(siblings: list[str]) -> str:
    names = ", ".join(PurePosixPath(s).name for s in siblings)
    return (
        "[harness] You have now created "
        f"{len(siblings)} variants of the same script: {names}. "
        "A new numbered copy is not progress — it means the previous one did "
        "not answer your question, and you rebuilt the instrument instead of "
        "reading it. Before writing another: say in one sentence what "
        "measurement this file makes that the last one could NOT, and if there "
        "isn't one, fix the existing script in place and run THAT. If the last "
        "run printed something you did not expect, the answer is probably "
        "already in its output."
    )
