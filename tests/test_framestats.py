"""Measuring a frame, so "count things before theorising" fires when it matters.

Live 2026-07-25 (T19): the agent looked at a sky-blue rectangle with a HUD on
it and spent an hour on camera matrices and WebGL drivers. The scene held one
mesh — a skybox — while the world data held 25,133 blocks.

The thresholds here were CALIBRATED on this project's real screenshots, and the
calibration overturned the obvious design: dominant-colour share does not
separate an empty frame from a full one (a sky gradient keeps it low either
way). Distinct colour count separates them 14x. These tests pin that down so a
future change cannot quietly regress it back to the intuitive-but-wrong measure.

Run: venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.framestats import _SPARSE_DISTINCT, stats

# Pinned copies, NOT the live demo workspace. These fixtures used to be read
# straight out of demos/minecraft_clone/, which the agent edits: run 9
# regenerated shot_final_verify.png with a now-WORKING world, so the test named
# "sky and hud only is sparse" was suddenly handed a rendered frame and failed.
# A fixture an agent can overwrite is not a fixture.
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def png(pixels: list[list[tuple[int, int, int]]]) -> bytes:
    """Build a truecolour PNG the same shape a headless screenshot has."""
    h, w = len(pixels), len(pixels[0])
    raw = b"".join(
        b"\x00" + bytes(v for px in row for v in px) for row in pixels
    )

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


# ------------------------------------------------------------- basic decoding
def test_reads_dimensions_and_a_flat_colour():
    s = stats(png([[(10, 20, 30)] * 64] * 64))
    assert (s.width, s.height) == (64, 64)
    assert s.distinct == 1
    assert s.dominant == (10, 20, 30)
    assert s.dominant_share == pytest.approx(1.0)


def test_a_single_flat_colour_is_sparse():
    assert stats(png([[(0, 0, 0)] * 64] * 64)).sparse


def test_a_rich_frame_is_not_sparse():
    rows = [
        [((x * 7) % 256, (y * 11) % 256, (x * y) % 256) for x in range(64)]
        for y in range(64)
    ]
    assert not stats(png(rows)).sparse


def test_returns_none_rather_than_guessing_on_unknown_shapes():
    assert stats(b"not a png") is None
    assert stats(b"\x89PNG\r\n\x1a\n" + b"garbage") is None


# --------------------------------------------- the real screenshots, real gap
def test_a_rendered_world_is_not_sparse():
    s = stats((FIXTURES / "frame_rendered_world.png").read_bytes())
    assert s.distinct > 400, s.summary()
    assert not s.sparse


def test_sky_and_hud_only_is_sparse():
    """The frame the agent stared at for an hour."""
    s = stats((FIXTURES / "frame_empty_sky.png").read_bytes())
    assert s.distinct < _SPARSE_DISTINCT, s.summary()
    assert s.sparse


def test_dominant_share_alone_would_NOT_have_caught_it():
    """Pins the calibration finding, so nobody 'simplifies' it back.

    The empty frame's most common colour covers only about a fifth of it — a
    gradient spreads the rest — so any threshold on dominant share that flags
    this would also flag half the rendered UIs in the world.
    """
    s = stats((FIXTURES / "frame_empty_sky.png").read_bytes())
    assert s.dominant_share < 0.5, s.summary()


def test_the_two_real_frames_straddle_the_threshold():
    """The gap is the whole claim — assert it directly rather than by proxy.

    Both frames are 1024x576 screenshots of THIS game, one before the render
    fix and one after. If a change ever narrows this separation, the sparse
    warning stops being worth firing.
    """
    empty = stats((FIXTURES / "frame_empty_sky.png").read_bytes())
    full = stats((FIXTURES / "frame_rendered_world.png").read_bytes())
    assert empty.distinct < _SPARSE_DISTINCT < full.distinct
    assert full.distinct > empty.distinct * 10


def test_summary_leads_with_the_measure_that_discriminates():
    s = stats(png([[(1, 2, 3)] * 32] * 32))
    assert "distinct colours" in s.summary()
