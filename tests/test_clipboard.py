"""attach_images: the [img <path>] -> base64 expansion the agent runs on send.

grab_to_file needs a real Windows clipboard, so it isn't unit-tested here — the
live path is proven by a manual Alt+V paste. This covers the pure text->images
transform, which is where the parsing bugs would be.
"""

from __future__ import annotations

import base64
from pathlib import Path

from duende.clipboard import attach_images

# A 1x1 red PNG — smallest valid file to prove bytes round-trip to base64.
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _write_png(path: Path) -> None:
    path.write_bytes(_PNG)


def test_no_token_is_a_passthrough(tmp_path: Path):
    text, imgs = attach_images("just a normal question", tmp_path)
    assert text == "just a normal question"
    assert imgs == []


def test_single_relative_token_expands(tmp_path: Path):
    (tmp_path / ".duende" / "pastes").mkdir(parents=True)
    rel = ".duende/pastes/shot.png"
    _write_png(tmp_path / rel)

    text, imgs = attach_images(f"what is this? [img {rel}]", tmp_path)

    assert len(imgs) == 1
    assert imgs[0] == base64.b64encode(_PNG).decode("ascii")
    assert "[img " not in text                 # raw token consumed
    assert "[image #1: shot.png]" in text      # readable marker for the model


def test_multiple_tokens_number_in_order(tmp_path: Path):
    for n in ("a", "b"):
        _write_png(tmp_path / f"{n}.png")
    text, imgs = attach_images("[img a.png] vs [img b.png]", tmp_path)
    assert len(imgs) == 2
    assert "[image #1: a.png]" in text and "[image #2: b.png]" in text


def test_missing_file_left_visible(tmp_path: Path):
    text, imgs = attach_images("look at [img nope.png] please", tmp_path)
    assert imgs == []
    assert "[img nope.png]" in text            # user can see what didn't resolve


def test_quoted_path_is_tolerated(tmp_path: Path):
    _write_png(tmp_path / "s.png")
    _, imgs = attach_images('[img "s.png"]', tmp_path)
    assert len(imgs) == 1
