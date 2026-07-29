"""see_image: the agent's own eyes.

Two things are worth testing here, and they are not the base64 (clipboard.py
already proves bytes round-trip). They are the two ways this feature could hurt
a long run:

1. an oversized image silently eating the context window -> must be REFUSED
   with an actionable message, since we have no image library to downscale with;
2. screenshots accumulating forever -> only the most recent few keep their
   pixels, older ones degrade to text.
"""

from __future__ import annotations

import base64
import struct
import zlib
from pathlib import Path

import pytest

from duende.agent import Agent, _MAX_LIVE_IMAGES
from duende.config import Config
from duende.tools import ToolError
from duende.tools.vision import MAX_PIXELS, dimensions, load_image


def _png(width: int, height: int) -> bytes:
    """A real, structurally valid PNG of the requested size (stdlib only).

    Built by hand rather than mocked: the whole point of `dimensions()` is that
    it parses actual file headers, so the test must hand it actual file headers.
    """
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    return Config(workspace=tmp_path)


# ------------------------------------------------------------------ dimensions
def test_reads_png_dimensions_from_the_header():
    assert dimensions(_png(37, 11)) == (37, 11)


def test_unparseable_bytes_do_not_raise():
    assert dimensions(b"not an image at all") is None


# ----------------------------------------------------------------- load_image
def test_loads_a_small_image(cfg: Config, tmp_path: Path):
    (tmp_path / "shot.png").write_bytes(_png(8, 6))

    b64, summary = load_image(cfg, "shot.png")

    assert base64.b64decode(b64) == _png(8, 6)
    assert "8x6" in summary


def test_oversized_image_is_refused_with_the_fix(cfg: Config, tmp_path: Path):
    # Header-only file: the guard must reject on the DECLARED size without
    # decoding pixels, which is exactly how a real 4K screenshot is caught.
    huge = _png(4, 4).replace(
        struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0),
        struct.pack(">IIBBBBB", 3840, 2160, 8, 2, 0, 0, 0),
    )
    (tmp_path / "big.png").write_bytes(huge)
    assert 3840 * 2160 > MAX_PIXELS

    with pytest.raises(ToolError) as e:
        load_image(cfg, "big.png")

    assert "3840x2160" in str(e.value)
    assert "viewport" in str(e.value)  # tells the model how to fix it


def test_empty_file_names_the_real_cause(cfg: Config, tmp_path: Path):
    (tmp_path / "shot.png").write_bytes(b"")
    with pytest.raises(ToolError, match="did not actually get written"):
        load_image(cfg, "shot.png")


def test_missing_file_points_at_taking_the_screenshot(cfg: Config):
    with pytest.raises(ToolError, match="screenshot"):
        load_image(cfg, "nope.png")


def test_text_file_is_redirected_to_read_file(cfg: Config, tmp_path: Path):
    (tmp_path / "notes.txt").write_text("hello")
    with pytest.raises(ToolError, match="read_file"):
        load_image(cfg, "notes.txt")


def test_path_jail_still_applies(cfg: Config):
    with pytest.raises(ToolError, match="escapes the workspace"):
        load_image(cfg, "../../secrets.png")


# --------------------------------------------------------------- context cost
def _agent(cfg: Config) -> Agent:
    return Agent.__new__(Agent)  # no backend/UI needed for pure message surgery


def test_only_the_most_recent_images_keep_their_pixels(cfg: Config):
    agent = _agent(cfg)
    agent.messages = [{"role": "system", "content": "sys"}] + [
        {"role": "user", "content": f"shot {i}", "images": ["b64"]}
        for i in range(_MAX_LIVE_IMAGES + 2)
    ]

    agent._prune_old_images()

    with_pixels = [m for m in agent.messages if "images" in m]
    assert len(with_pixels) == _MAX_LIVE_IMAGES
    # the SURVIVORS are the most recent ones
    assert with_pixels == agent.messages[-_MAX_LIVE_IMAGES:]
    # and a dropped one still says so, so the model knows it can look again
    assert "image dropped from context" in agent.messages[1]["content"]


def test_pruning_is_idempotent(cfg: Config):
    """Runs after every see_image — must not keep appending its own notice."""
    agent = _agent(cfg)
    agent.messages = [
        {"role": "user", "content": f"shot {i}", "images": ["b64"]}
        for i in range(_MAX_LIVE_IMAGES + 1)
    ]

    agent._prune_old_images()
    agent._prune_old_images()

    assert agent.messages[0]["content"].count("image dropped") == 1


# ------------------------------------------------------- looking twice at one image
def test_an_identical_image_is_called_out(cfg: Config, tmp_path: Path):
    """Live T19: five consecutive screenshots were byte-identical (a start-screen
    overlay the capture never dismissed) while the agent rewrote its renderer
    between each. It never noticed. The harness can just hash them."""
    (tmp_path / "shot.png").write_bytes(_png(8, 6))
    agent = _agent(cfg)
    agent.cfg = cfg
    agent.messages = []
    agent._image_digests = []
    agent._trace = lambda *a, **k: None
    agent._prune_old_images = lambda: None

    agent._attach_image({"path": "shot.png"})
    agent._attach_image({"path": "shot.png"})

    # Name the warning: a bare "WARNING" check is ambiguous now that a sparse
    # frame is called out too, and these fixtures are flat colour by design.
    assert "SAME image" not in agent.messages[0]["content"]
    assert "SAME image" in agent.messages[1]["content"]
    assert "before the app starts" in agent.messages[1]["content"]


def test_a_changed_image_is_not_flagged(cfg: Config, tmp_path: Path):
    agent = _agent(cfg)
    agent.cfg = cfg
    agent.messages = []
    agent._image_digests = []
    agent._trace = lambda *a, **k: None
    agent._prune_old_images = lambda: None

    (tmp_path / "a.png").write_bytes(_png(8, 6))
    agent._attach_image({"path": "a.png"})
    (tmp_path / "b.png").write_bytes(_png(9, 6))
    agent._attach_image({"path": "b.png"})

    assert all("SAME image" not in m["content"] for m in agent.messages)
