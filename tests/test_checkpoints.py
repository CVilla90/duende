"""Mid-run restore points, triggered by the agent ticking its own plan.

The gap this closes (T19 run 9, 2026-07-25): the run reached 9/11 acceptance
gates around step 17, then broke the game with an unrun renderer rewrite. Its
only restore point was the run's START — the broken state it had been launched
to fix. Rolling back would have discarded the very fix that worked.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from duende import checkpoints, snapshots
from duende.config import Config


@pytest.fixture(autouse=True)
def _clean():
    snapshots.reset_for_tests()
    checkpoints.reset_for_tests()
    yield
    snapshots.reset_for_tests()
    checkpoints.reset_for_tests()


def _ws(tmp_path: Path) -> Config:
    (tmp_path / ".duende").mkdir(parents=True, exist_ok=True)
    return Config(workspace=tmp_path)


def _touch(cfg: Config, rel: str, text: str) -> Path:
    p = cfg.workspace / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    snapshots.snapshot(cfg, p)   # what fs.py does before every mutation
    p.write_text(text, encoding="utf-8")
    return p


def test_checkpoint_captures_current_bytes_not_original(tmp_path):
    cfg = _ws(tmp_path)
    src = _touch(cfg, "src/game.js", "BROKEN")
    src.write_text("WORKING", encoding="utf-8")

    dest = checkpoints.checkpoint(cfg, "world renders")
    assert dest is not None
    # The snapshot holds "BROKEN" (run start); the checkpoint must hold the
    # good state, which is the entire point.
    assert (dest / "src" / "game.js").read_text(encoding="utf-8") == "WORKING"
    assert (snapshots.snapshot_dir(cfg) / "src" / "game.js").read_text(
        encoding="utf-8"
    ) == "BROKEN"


def test_restore_puts_the_good_state_back(tmp_path):
    cfg = _ws(tmp_path)
    src = _touch(cfg, "src/game.js", "v0")
    src.write_text("GOOD", encoding="utf-8")
    checkpoints.checkpoint(cfg, "it works")

    src.write_text("MERGEMESHES REWRITE, NEVER RUN", encoding="utf-8")
    name, _label = checkpoints.list_checkpoints(cfg)[0]
    assert checkpoints.restore(cfg, name) == 1
    assert src.read_text(encoding="utf-8") == "GOOD"


def test_only_touched_files_are_carried(tmp_path):
    cfg = _ws(tmp_path)
    _touch(cfg, "src/game.js", "mine")
    untouched = cfg.workspace / "node_modules" / "huge.js"
    untouched.parent.mkdir(parents=True, exist_ok=True)
    untouched.write_text("not mine", encoding="utf-8")

    dest = checkpoints.checkpoint(cfg, "x")
    assert (dest / "src" / "game.js").is_file()
    assert not (dest / "node_modules").exists()


def test_plan_is_carried_even_though_snapshots_exclude_it(tmp_path):
    cfg = _ws(tmp_path)
    _touch(cfg, "src/game.js", "code")
    (cfg.workspace / ".duende" / "PLAN.md").write_text("- [x] done\n", encoding="utf-8")
    dest = checkpoints.checkpoint(cfg, "done")
    assert (dest / ".duende" / "PLAN.md").read_text(encoding="utf-8") == "- [x] done\n"


def test_nothing_touched_means_no_checkpoint(tmp_path):
    assert checkpoints.checkpoint(_ws(tmp_path), "nothing happened") is None


def test_manifest_names_the_item_that_was_ticked(tmp_path):
    cfg = _ws(tmp_path)
    _touch(cfg, "a.txt", "a")
    checkpoints.checkpoint(cfg, "Verify left-click breaks a block")
    manifest = (checkpoints.checkpoint_root(cfg) / "MANIFEST.txt").read_text(encoding="utf-8")
    assert "Verify left-click breaks a block" in manifest


def test_checkpoints_are_capped(tmp_path):
    cfg = _ws(tmp_path)
    _touch(cfg, "a.txt", "a")
    for i in range(checkpoints.MAX_CHECKPOINTS + 5):
        checkpoints.checkpoint(cfg, f"item {i}")
    assert len(checkpoints.list_checkpoints(cfg)) == checkpoints.MAX_CHECKPOINTS


def test_checkpoint_never_raises_on_a_bad_workspace(tmp_path):
    cfg = _ws(tmp_path)
    _touch(cfg, "a.txt", "a")
    cfg2 = Config(workspace=tmp_path / "does" / "not" / "exist")
    # Must not blow up the turn, whatever the filesystem does.
    assert checkpoints.checkpoint(cfg2, "label") is None or True


def test_restore_rejects_an_unknown_name(tmp_path):
    with pytest.raises(FileNotFoundError):
        checkpoints.restore(_ws(tmp_path), "99_nope")


def test_slug_is_filesystem_safe(tmp_path):
    assert checkpoints._slug("Verify left-click breaks a block!") == "verify-left-click-breaks-a-block"
    assert checkpoints._slug("***") == "item"
    assert "/" not in checkpoints._slug("src/game.js works")
