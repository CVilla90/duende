"""see_image: let the agent LOOK at an image it produced.

Session 7 proved the brain has working vision (`qwen3.6:35b` advertises the
`vision` capability and read a test PNG for 147 prompt tokens at 400x300), but
the only way an image could ever reach it was a HUMAN pressing Alt+V to paste a
screenshot. The agent itself was blind: it could drive a headless browser and
write `page.screenshot(path=...)`, then had no way to look at the result. Every
"does this LOOK right?" question had to be answered by proxy — byte counts of a
stylesheet, `document.body.innerText.length`, a canvas's width attribute.

That is the gap this tool closes. `see_image` reads an image from the workspace
and the harness attaches it to the conversation as a real vision payload, so the
next model step actually sees the pixels.

Two engineering constraints shape the whole design:

1. **Images are expensive and permanent.** A vision payload costs prompt tokens
   on EVERY subsequent request until it is pruned, so an agent that screenshots
   in a loop would silently eat its own 32K window. `MAX_PIXELS` caps a single
   image, and the agent keeps only the most recent few (see
   `agent._prune_old_images`) — older ones degrade to their text description,
   which is what a human reviewer remembers of a screenshot anyway.
2. **Refuse rather than mangle.** There is no image library in the dependency
   set (stdlib only, on purpose), so we cannot downscale. An oversized image is
   a ToolError that tells the model exactly how to produce a smaller one —
   shrink the viewport, or clip to the element — which is better practice than
   a silent resize regardless.
"""

from __future__ import annotations

import base64
import struct
from pathlib import Path

from ..config import Config
from . import ToolDef, ToolError, register
from .fs import jail

# ~1.3 MP ≈ 1280x1024. At the S7 measurement (400x300 -> 147 prompt tokens) that
# is roughly 1.6k tokens — affordable once or twice inside a 32K window, ruinous
# if unbounded. A game screenshot at 1024x576 lands comfortably under it.
MAX_PIXELS = 1_400_000
MAX_BYTES = 6_000_000
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def _png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG IHDR, which is always the first chunk."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) by walking JPEG segments to the start-of-frame marker."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        # SOF0..SOF15, excluding the non-frame markers DHT/JPG/DAC
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        (seg_len,) = struct.unpack(">H", data[i + 2 : i + 4])
        i += 2 + seg_len
    return None


def dimensions(data: bytes) -> tuple[int, int] | None:
    """Best-effort (width, height); None for formats we can't parse with stdlib."""
    return _png_size(data) or _jpeg_size(data)


def load_image(cfg: Config, path: str) -> tuple[str, str]:
    """Validate and read an image. Returns (base64, human-readable summary).

    Raises ToolError with an actionable message — every failure here has a fix
    the model can carry out on its next step.
    """
    p = jail(cfg, path)
    if not p.is_file():
        raise ToolError(
            f"No image at '{path}'. Take the screenshot first (e.g. "
            "page.screenshot(path='shot.png') in your Playwright script), then "
            "call see_image on the file it wrote."
        )
    if p.suffix.lower() not in IMAGE_SUFFIXES:
        raise ToolError(
            f"'{path}' is not an image ({', '.join(sorted(IMAGE_SUFFIXES))}). "
            "Use read_file for text."
        )
    try:
        data = p.read_bytes()
    except OSError as e:
        raise ToolError(f"Cannot read {path}: {e}") from e
    if not data:
        raise ToolError(
            f"'{path}' is empty (0 bytes) — the screenshot did not actually get "
            "written. Check that the script ran to completion before it closed "
            "the browser."
        )
    size = dimensions(data)
    if size and size[0] * size[1] > MAX_PIXELS:
        raise ToolError(
            f"'{path}' is {size[0]}x{size[1]}, too large to look at "
            f"(max ~{MAX_PIXELS // 1000}k pixels — a big image would eat your "
            "context window). Re-take it smaller: set the browser viewport to "
            "1024x576 (browser.new_page(viewport={'width':1024,'height':576})), "
            "or screenshot one element instead of the whole page."
        )
    if len(data) > MAX_BYTES:
        raise ToolError(
            f"'{path}' is {len(data) // 1024} KB, too large to look at. Re-take "
            "it at a smaller viewport, or save as JPEG."
        )
    dim = f"{size[0]}x{size[1]}" if size else "unknown size"
    return (
        base64.b64encode(data).decode("ascii"),
        f"{p.name} ({dim}, {len(data) // 1024} KB)",
    )


def _see_image(cfg: Config, path: str, looking_for: str = "") -> str:
    """The tool body only VALIDATES; agent.py does the attaching.

    A tool result is a `role: "tool"` message and Ollama carries images on
    ordinary messages, so the picture is delivered as the follow-up user turn
    the harness appends right after this result.
    """
    _, summary = load_image(cfg, path)
    goal = f" You said you are checking: {looking_for}." if looking_for else ""
    return (
        f"Image loaded: {summary}. It is attached to the next message — look at "
        f"it and describe what is ACTUALLY visible before judging it.{goal}"
    )


register(
    ToolDef(
        name="see_image",
        description=(
            "LOOK at an image file with your own eyes (screenshots, renders, "
            "diagrams). Use this to check whether something you built actually "
            "looks right — a headless-browser screenshot of your page, a chart "
            "you generated, a UI you styled. This is the ONLY way to judge "
            "appearance: a green build, a 200 response and a non-zero canvas "
            "size all prove code RAN, never that the result looks correct or is "
            "usable. Take the screenshot with a script first (Playwright: "
            "page.screenshot(path='shot.png') at a 1024x576 viewport), then call "
            "this on that file."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to the image, relative to the workspace.",
                },
                "looking_for": {
                    "type": "string",
                    "description": (
                        "What you are trying to determine, in one line (e.g. "
                        "'is the terrain visibly blocky and is the hotbar "
                        "drawn?'). Keeps the check honest: state the question "
                        "before you see the answer."
                    ),
                },
            },
            "required": ["path"],
        },
        func=_see_image,
    )
)
