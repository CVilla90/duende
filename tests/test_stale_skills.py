"""A skill is a file that gets COPIED, so it forks silently.

Twice now an activated `.duende/skills/<name>.md` was older than the repo seed
of the same name and nothing looked wrong from the inside:

  * S3 — `prisma-7.md` was v1 without §4b; the agent improvised exactly where
    the skill was silent and the session died one line from a green build.
  * S13 — improvements written from run 11's failure went into the seed, and
    the next run loaded the workspace copy without them.

Divergence is legitimate (self-authored and per-project skills are a feature),
so this reports rather than enforces.
"""

from __future__ import annotations

from pathlib import Path

from duende.config import Config
from duende.tools.skills import SKILLS_SUBDIR, seed_dir, stale_skills


def _ws(tmp_path: Path, **files: str) -> Config:
    d = tmp_path / SKILLS_SUBDIR
    d.mkdir(parents=True)
    for name, text in files.items():
        (d / f"{name}.md").write_text(text, encoding="utf-8")
    return Config(workspace=tmp_path)


def test_seed_dir_resolves_to_the_repo_skills_folder():
    seeds = seed_dir()
    assert seeds.name == "skills"
    assert (seeds / "verify-interactive-app.md").is_file()


def test_a_stale_copy_is_reported(tmp_path):
    cfg = _ws(tmp_path, **{"verify-interactive-app": "an old copy"})
    assert stale_skills(cfg) == ["verify-interactive-app.md"]


def test_an_identical_copy_is_not_reported(tmp_path):
    current = (seed_dir() / "verify-interactive-app.md").read_text(encoding="utf-8")
    cfg = _ws(tmp_path, **{"verify-interactive-app": current})
    assert stale_skills(cfg) == []


def test_a_workspace_only_skill_is_ignored(tmp_path):
    """Self-authored skills have no seed to differ from."""
    cfg = _ws(tmp_path, **{"my-own-project-skill": "invented by the agent"})
    assert stale_skills(cfg) == []


def test_no_skills_dir_is_not_an_error(tmp_path):
    assert stale_skills(Config(workspace=tmp_path)) == []


def test_a_real_content_drift_is_caught(tmp_path):
    current = (seed_dir() / "verify-web-app.md").read_text(encoding="utf-8")
    cfg = _ws(tmp_path, **{"verify-web-app": current + "\nan extra rule\n"})
    assert stale_skills(cfg) == ["verify-web-app.md"]


def test_line_endings_alone_are_not_drift(tmp_path):
    """CRLF vs LF is the same file copied by a different tool, not a stale one.

    Caught by this test on Windows: `write_text` translates newlines, so a
    byte-for-byte comparison reported an IDENTICAL skill as stale. A warning
    that fires on noise gets ignored within a day — the S10 goalpost lesson.
    """
    current = (seed_dir() / "verify-web-app.md").read_text(encoding="utf-8")
    d = tmp_path / SKILLS_SUBDIR
    d.mkdir(parents=True)
    (d / "verify-web-app.md").write_bytes(
        current.replace("\n", "\r\n").encode("utf-8")
    )
    assert stale_skills(Config(workspace=tmp_path)) == []
