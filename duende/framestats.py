"""What is actually IN a frame — measured, not eyeballed.

Why this exists (2026-07-25, T19): the agent screenshotted a game, looked at a
sky-blue rectangle with a HUD on it, and spent an hour theorising about camera
matrices and WebGL drivers. The scene contained exactly one mesh — a skybox.
Nothing it was reasoning about could ever have been the cause, and one count
would have said so.

Session 10 had already learned this ("count things before theorising") and
written it into a skill. The agent had that skill loaded. Advice at line 40 of a
200-line document does not fire at the moment it is needed; a number attached to
the thing you are looking at does.

So every `see_image` now comes back with a short, factual line: how big the
frame is, how much of it is one colour, how many colours there are. The model no
longer has to form an impression of "mostly blue" — it is told 79%.

Deliberately stdlib-only, like the rest of the vision path (see tools/vision.py):
no Pillow, no numpy. That means a small PNG decoder — 8-bit truecolour with or
without alpha, non-interlaced, which is what every headless-browser screenshot
in this project is. Anything else returns None and the caller simply says
nothing, because a wrong number is worse than no number.
"""

from __future__ import annotations

import struct
import zlib
from collections import Counter
from dataclasses import dataclass

_SIG = b"\x89PNG\r\n\x1a\n"
# Sample rather than count every pixel: a 1 MP frame is a million tuples, and
# the ratios we care about are stable to well under a percent at 1-in-16.
_STRIDE = 4  # every 4th pixel on every 4th row


# Below this many distinct sampled colours, a frame is holding almost nothing.
#
# Calibrated on this project's real screenshots rather than guessed, and the
# calibration overturned the obvious design: "share of the most common colour"
# does NOT separate them, because a sky gradient spreads hundreds of nearly
# identical blues and keeps that share low on a frame that is completely empty.
# Measured at _STRIDE sampling:
#     terrain visible   449 distinct   (dominant 10-12%)
#     sky + HUD only     25-31 distinct (dominant 20-32%)
# A 14x gap, so the threshold sits far from both sides.
_SPARSE_DISTINCT = 40
# ...and the separate case the count alone would miss: one flat colour edge to
# edge, where even the gradient is gone.
_SPARSE_DOMINANT = 0.85


@dataclass(frozen=True)
class FrameStats:
    width: int
    height: int
    dominant_share: float   # 0..1, the most common colour's share of samples
    distinct: int           # distinct colours among sampled pixels
    dominant: tuple[int, int, int]

    @property
    def sparse(self) -> bool:
        """True when this frame is carrying almost no visual content."""
        return (
            self.distinct < _SPARSE_DISTINCT
            or self.dominant_share > _SPARSE_DOMINANT
        )

    def summary(self) -> str:
        r, g, b = self.dominant
        return (
            f"{self.width}x{self.height}; {self.distinct} distinct colours; "
            f"the most common (#{r:02X}{g:02X}{b:02X}) covers "
            f"{self.dominant_share:.0%} of the frame"
        )


def _unfilter(raw: bytes, width: int, height: int, bpp: int) -> bytearray | None:
    """Undo the per-scanline PNG filters. Returns raw samples, or None."""
    stride = width * bpp
    out = bytearray(height * stride)
    pos = 0
    for y in range(height):
        if pos >= len(raw):
            return None
        ft = raw[pos]
        pos += 1
        line = raw[pos:pos + stride]
        if len(line) < stride:
            return None
        pos += stride
        off = y * stride
        prev = off - stride
        if ft == 0:
            out[off:off + stride] = line
        elif ft == 1:  # Sub
            for i in range(stride):
                a = out[off + i - bpp] if i >= bpp else 0
                out[off + i] = (line[i] + a) & 0xFF
        elif ft == 2:  # Up
            for i in range(stride):
                b = out[prev + i] if y else 0
                out[off + i] = (line[i] + b) & 0xFF
        elif ft == 3:  # Average
            for i in range(stride):
                a = out[off + i - bpp] if i >= bpp else 0
                b = out[prev + i] if y else 0
                out[off + i] = (line[i] + ((a + b) >> 1)) & 0xFF
        elif ft == 4:  # Paeth
            for i in range(stride):
                a = out[off + i - bpp] if i >= bpp else 0
                b = out[prev + i] if y else 0
                c = out[prev + i - bpp] if (y and i >= bpp) else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                out[off + i] = (line[i] + pr) & 0xFF
        else:
            return None
    return out


def stats(data: bytes) -> FrameStats | None:
    """Measure a PNG. None when it is not a shape we can read exactly."""
    try:
        if not data.startswith(_SIG):
            return None
        width = height = depth = colour = None
        idat = bytearray()
        pos = len(_SIG)
        while pos + 8 <= len(data):
            length, kind = struct.unpack(">I4s", data[pos:pos + 8])
            body = data[pos + 8:pos + 8 + length]
            pos += 12 + length  # length + type + data + crc
            if kind == b"IHDR":
                width, height, depth, colour, _, _, interlace = struct.unpack(
                    ">IIBBBBB", body[:13]
                )
                if depth != 8 or colour not in (2, 6) or interlace:
                    return None  # not our shape — say nothing rather than guess
            elif kind == b"IDAT":
                idat += body
            elif kind == b"IEND":
                break
        if not (width and height and idat):
            return None

        bpp = 3 if colour == 2 else 4
        raw = _unfilter(zlib.decompress(bytes(idat)), width, height, bpp)
        if raw is None:
            return None

        stride = width * bpp
        counts: Counter[tuple[int, int, int]] = Counter()
        for y in range(0, height, _STRIDE):
            base = y * stride
            for x in range(0, width, _STRIDE):
                i = base + x * bpp
                counts[(raw[i], raw[i + 1], raw[i + 2])] += 1
        total = sum(counts.values())
        if not total:
            return None
        dominant, top = counts.most_common(1)[0]
        return FrameStats(
            width=width, height=height,
            dominant_share=top / total, distinct=len(counts), dominant=dominant,
        )
    except Exception:
        return None  # a measurement that crashes the run is worse than none
