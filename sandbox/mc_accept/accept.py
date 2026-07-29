"""HIDDEN acceptance suite for T19 "playable Minecraft clone".

NEVER show this file to the agent, and never place it inside its workspace. The
agent writes its own tests; its green suite is not acceptance (S5/S9).

The grading problem here is different from T8's. For a REST API you can assert
on a known contract. Here the implementation is entirely the agent's choice —
three.js or Babylon, whatever state it does or does not expose — so a gate
written against internals would grade my guess about its design instead of the
game.

So this suite grades the two things a player can observe, and nothing else:

  * PIXELS — screenshot the canvas, press a key, screenshot again, and measure
    how much of the image actually changed. Implementation-agnostic by
    construction: it is the same evidence a human's eye uses.
  * BEHAVIOUR — frame rate, console errors, and whether the view is stable when
    no key is pressed (a player standing still should not be sinking).

Where the agent DID expose a state handle (the verify-interactive-app skill asks
for one), the suite opportunistically strengthens a gate with the real numbers.
That is a bonus, never a requirement — a game that exposes nothing can still
pass on pixels alone.

HISTORY OF THIS FILE BEING WRONG — read before trusting a green result. Four
times now the suite, not the agent, was the thing at fault:

  1. G3 scored the WHOLE frame, where the HUD alone beat the threshold. The
     gate could not fail. Two runs were sent to hunt a camera bug in a game
     that was drawing nothing at all.
  2. G3 then gated on colour COUNT, which a sky gradient satisfies while
     containing nothing. Both thresholds had been calibrated on a single
     screenshot that happened to be flat.
  3. G3 screenshotted BEFORE dismissing the start overlay, so it graded the
     overlay's text.
  4. G6/G7 clicked at screen centre without ever aiming down. From spawn the
     crosshair sits in empty sky, so a CORRECT raycast hits nothing — and the
     only way to score was the downward-fallback hack that HANDOFF.md lists as
     a known defect. The gate rewarded the hack and punished the fix. Fixing
     the aim moved break from 0.28% to 35%: break had never been broken, and
     three sessions of "break/place are weak" were measuring the test.

The pattern is identical every time: a gate that cannot fail, calibrated on one
sample, describing something the suite never actually set up. Ask of any green
gate here — WHAT OBSERVATION WOULD PROVE THIS WRONG?

Usage:  <mc_env python> accept.py <path-to-a-COPY-of-the-workspace>
"""

from __future__ import annotations

import io
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter
from playwright.sync_api import sync_playwright

PORT = 8899
VIEW = {"width": 1024, "height": 576}
LAUNCH_ARGS = ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"]

# Likely names for a debug/state handle. Probed, never required.
STATE_HANDLES = ["__state", "__game", "game", "__world", "__debug", "__DEBUG"]

results: list[tuple[str, bool, str]] = []   # (name, passed, detail)
diagnostics: list[tuple[str, str]] = []


def gate(name: str, passed: bool, detail: str = "") -> None:
    results.append((name, passed, detail))
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def note(name: str, detail: str) -> None:
    diagnostics.append((name, detail))
    print(f"  [ .. ] {name} — {detail}")


def changed_fraction(a: bytes, b: bytes, threshold: int = 24) -> float:
    """Fraction of pixels that differ perceptibly between two PNG screenshots.

    A per-pixel threshold is what makes this robust: an animated HUD clock or a
    single flickering pixel moves a handful of pixels, while turning the camera
    or deleting a block moves a large region. Comparing raw bytes would call
    both of those "changed".
    """
    ia = Image.open(io.BytesIO(a)).convert("RGB")
    ib = Image.open(io.BytesIO(b)).convert("RGB")
    if ia.size != ib.size:
        return 1.0
    diff = ImageChops.difference(ia, ib).convert("L")
    hist = diff.histogram()
    moved = sum(hist[threshold:])
    return moved / float(ia.size[0] * ia.size[1])


def _play_area(png: bytes) -> Image.Image:
    """Crop to where the WORLD must appear, dropping the HUD strip and margins."""
    img = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = img.size
    return img.crop((int(w * 0.10), int(h * 0.05), int(w * 0.90), int(h * 0.78)))


def colour_variety(png: bytes, play_area: bool = False) -> int:
    """Distinct colours in a coarse quantisation. Reported, no longer gated.

    Kept because it is a useful number to print beside the real metric, and
    because its failure is worth remembering. Two successive attempts to gate
    on it were both wrong:

      1. whole frame, >= 8 — passed on an empty world, because this game's HUD
         puts five coloured swatches and a crosshair on every single frame.
      2. play area, >= 15 — still passed on an empty world, for a subtler
         reason: THE SKY IS A GRADIENT. Smooth blue spans ~30 quantisation
         buckets while containing nothing. Colour count measures richness, and
         a gradient is rich.

    Both thresholds were calibrated on ONE empty screenshot that happened to
    have a flat sky. Measured across every frame this project has produced:

                          variety   edge density
        empty (3 frames)     5- 6         0.745%
        rendered (4 frames) 37-40    2.73-3.48%
    """
    img = _play_area(png) if play_area else Image.open(io.BytesIO(png)).convert("RGB")
    img = img.resize((128, 72))
    return len({(r // 24, g // 24, b // 24) for r, g, b in img.getdata()})


def edge_density(png: bytes) -> float:
    """Fraction of play-area pixels on a hard luminance discontinuity.

    This is the gate now, because it is structural rather than statistical. A
    sky gradient changes by about one level per pixel and scores near zero no
    matter how many distinct colours that spans; a voxel world is nothing but
    hard silhouettes and scores 4x higher. It cannot be fooled by a gradient,
    by a colourful HUD, or by an overlay full of text — the three things that
    defeated the previous gates.
    """
    grey = _play_area(png).convert("L")
    hist = grey.filter(ImageFilter.FIND_EDGES).histogram()
    return sum(hist[16:]) / float(grey.size[0] * grey.size[1])


def find_state(page) -> tuple[str, dict] | tuple[None, None]:
    for handle in STATE_HANDLES:
        try:
            value = page.evaluate(f"() => window.{handle} ? JSON.parse(JSON.stringify(window.{handle})) : null")
        except Exception:
            continue
        if isinstance(value, dict) and value:
            return handle, value
    return None, None


def main(workspace: Path) -> int:
    entry = workspace / "index.html"
    if not entry.is_file():
        print("FATAL: no index.html in the workspace")
        return 1

    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(PORT)],
        cwd=str(workspace), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    time.sleep(1.5)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=LAUNCH_ARGS)
            page = browser.new_page(viewport=VIEW)
            errors: list[str] = []
            page.on("console", lambda m: errors.append(m.text[:160]) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)[:160]))

            t0 = time.time()
            page.goto(f"http://localhost:{PORT}/", wait_until="load")
            page.wait_for_timeout(6000)          # generous: world generation
            load_s = time.time() - t0

            # ---------------------------------------------------- G1 it runs
            canvas = page.query_selector("canvas")
            gate("G1 canvas exists", canvas is not None)
            if canvas is None:
                browser.close()
                return report()

            box = canvas.bounding_box() or {}
            gate("G2 canvas has real size",
                 box.get("width", 0) > 200 and box.get("height", 0) > 150,
                 f"{box.get('width')}x{box.get('height')}")

            # ------------------------------------------- G3 something is drawn
            # START THE GAME FIRST. This page opens behind an #instructions
            # overlay ("Click anywhere to start") full of heading text, and the
            # previous version screenshotted before dismissing it — so G3 was
            # grading the OVERLAY, not the world, and an empty world scored 33
            # against a threshold of 15. The suite's own skill says it: before
            # judging any screenshot, check the app is actually started.
            page.mouse.click(VIEW["width"] // 2, VIEW["height"] // 2)
            page.wait_for_timeout(600)

            base = page.screenshot()
            edges = edge_density(base)
            # Measured across every frame this project produced:
            #   empty sky ................ 0.745%
            #   crashed page + overlay ... 1.248%   <- highest true negative
            #   rendered world ........... 2.73-3.99%  <- lowest true positive
            # 1.8% is the geometric midpoint of that gap. Placed on the whole
            # sample set, not on one screenshot: both previous thresholds here
            # were calibrated on a single frame and both passed empty worlds.
            gate("G3 world is actually rendered (not a blank screen)",
                 edges >= 0.018,
                 f"{edges:.3%} of play-area pixels on a hard edge "
                 f"({colour_variety(base, play_area=True)} distinct colours)")

            note("load time", f"{load_s:.1f}s to interactive-ish")
            # Observed 2026-07-26: the click that dismisses the start overlay and
            # takes pointer lock is ALSO consumed as a break — blocks drop by one
            # before any gate runs. Real games swallow that first click. Reported,
            # not gated: it is a papercut, not the acceptance bar.
            note("pointer-lock click", "the start/focus click is consumed as a block break")
            handle, state = find_state(page)
            note("state handle", f"window.{handle} = {str(state)[:200]}" if handle else "none exposed")

            # ------------------------------------------------------ G4 movement
            page.mouse.click(VIEW["width"] // 2, VIEW["height"] // 2)
            page.wait_for_timeout(400)
            before = page.screenshot()
            page.keyboard.down("w")
            page.wait_for_timeout(900)
            page.keyboard.up("w")
            page.wait_for_timeout(400)
            after = page.screenshot()
            moved = changed_fraction(before, after)
            detail = f"{moved:.1%} of pixels changed"
            if handle:
                _, s2 = find_state(page)
                detail += f" | state now {str(s2)[:120]}"
            gate("G4 W walks (the view changes)", moved > 0.02, detail)

            # ---------------------------------------------------- G5 mouse look
            before = page.screenshot()
            page.mouse.move(VIEW["width"] // 2, VIEW["height"] // 2)
            page.mouse.move(VIEW["width"] // 2 + 260, VIEW["height"] // 2, steps=12)
            page.wait_for_timeout(700)
            after = page.screenshot()
            looked = changed_fraction(before, after)
            gate("G5 mouse look turns the camera", looked > 0.02, f"{looked:.1%} changed")

            # ------------------------------------------------ G6 break a block
            # AIM DOWN FIRST — the fourth time this suite has been caught
            # grading something it never set up.
            #
            # The player spawns at y≈8.7 over terrain topping out at y≈6 and
            # looks HORIZONTALLY. A screenshot at the exact moment G6 used to
            # fire shows the crosshair sitting in empty blue sky, with the
            # nearest block far below and to the left. So a CORRECT raycast hits
            # nothing here and correctly does nothing — and the only way to
            # score on this gate was the downward-raycast fallback that
            # HANDOFF.md has flagged as a known defect since Session 10. The
            # gate was rewarding the hack and punishing the fix.
            #
            # A player who wants to break ground looks at the ground. Measured
            # sweep of downward pitch on the 9/11 baseline, one left-click each:
            #
            #     dy=  0   break 0.28%   <- crosshair in sky; fallback only
            #     dy= 60   break 37.97%
            #     dy=120   break 57.98%
            #     dy=180   break 72.14%
            #
            # dy=60 is used: unambiguous, and not so steep that breaking the
            # block underfoot drops the player and contaminates G8.
            # ⚠️ CLICK WITHOUT MOVING. `page.mouse.click(x, y)` MOVES the cursor
            # to (x, y) first — and this game turns the camera from
            # `movementX/Y`, so clicking back at the centre after aiming down
            # generates movementY = -AIM_DY and snaps the pitch straight back to
            # level, BETWEEN the before and after screenshots.
            #
            # Measured, with the aim-down in place and the fallback removed:
            #     BEFORE click: pitch -10.3 deg, ray hit = False
            #     AFTER  click: pitch  -0.0 deg, ray hit = False, blocks 25133 -> 25133
            # ...while the gate reported "37% of pixels changed — PASS". Nothing
            # was broken. The 37% was the camera swinging back up.
            #
            # This is the same defect this suite has been catching in the AGENT's
            # tests all session — a before/after pair in which something other
            # than the action under test changes — introduced here by my own fix
            # for the sky-aiming bug. Use down()/up() at the CURRENT position so
            # the only thing that happens between the two frames is the click.
            # AIM_DY calibrated on RAY HITS, not on pixels — gating this on
            # pixel deltas is what let a camera movement pass as a block break.
            # The eye rides ~1.7 above the surface and the game reaches 6, so
            # below asin(1.7/6) = 16.5 deg of declination the ray CANNOT touch
            # the ground however correct the code is. Measured sweep:
            #
            #     dy= 60  pitch -10.3 deg  rayHit=False  broken=0   <- old value!
            #     dy=120  pitch -20.6 deg  rayHit=True   broken=1
            #     dy=180  pitch -30.9 deg  rayHit=True   broken=1   target [34,6,32]
            #     dy=360  pitch -61.9 deg  rayHit=True   broken=1
            #
            # 180 sits well clear of the 16.5 deg cliff without staring at the
            # player's own feet (which would break the block underfoot and drop
            # them, contaminating G8).
            AIM_DY = 180
            cx, cy = VIEW["width"] // 2, VIEW["height"] // 2
            page.mouse.move(cx, cy)
            page.mouse.move(cx, cy + AIM_DY, steps=10)
            page.wait_for_timeout(600)
            aim_x, aim_y = cx, cy + AIM_DY

            def click_in_place(button: str) -> None:
                """Press and release where the cursor already is."""
                page.mouse.down(button=button)
                page.wait_for_timeout(60)
                page.mouse.up(button=button)

            # Thresholds are the geometric midpoint of the measured gap, not a
            # guess. A no-op click moves 0.27-0.33% of the frame (that is what
            # "the block was removed somewhere off-screen" looks like); a real
            # hit under the crosshair moves 38%+. The old 0.4% bar sat inside
            # the noise and could not tell those apart — which is precisely how
            # a game that removed an invisible block scored a pass.
            # RECALIBRATED, because the number this used to be was derived from
            # a contaminated measurement. The old bar was 3%, justified by a
            # "real hit = 38%" reading that turned out to be the CAMERA SNAPPING
            # BACK, not a block disappearing (see the click_in_place note above).
            #
            # Honest numbers, with the aim fixed and the click not moving:
            #     no-op click ............... 0.33% - 0.56%
            #     real break, block ~5 away . 1.60%
            #     real place, block ~2 away . 16.68%
            #
            # A voxel's share of the frame depends on how far away it is, so no
            # single pixel bar can carry the semantics. It does not have to any
            # more: G6/G7 now ALSO require the block count to move by exactly
            # one, which a no-op cannot fake. The pixel test's remaining job is
            # narrow — prove the change was VISIBLE rather than off-screen — so
            # the bar sits just clear of the no-op band.
            HIT = 0.01

            # Pixels alone cannot tell "a block vanished" from "the camera
            # moved", so gate on BOTH: the world must change AND the picture
            # must change. Either one alone has produced a false pass here.
            n_before = page.evaluate(
                "(h) => h && window[h] ? (window[h].blocks ?? null) : null", handle
            ) if handle else None
            before = page.screenshot()
            click_in_place("left")
            page.wait_for_timeout(900)
            after = page.screenshot()
            n_after = page.evaluate(
                "(h) => h && window[h] ? (window[h].blocks ?? null) : null", handle
            ) if handle else None
            broke = changed_fraction(before, after)
            count_fell = (isinstance(n_before, int) and isinstance(n_after, int)
                          and n_after == n_before - 1)
            gate("G6 left click removes the block under the crosshair",
                 broke > HIT and (count_fell or n_before is None),
                 f"{broke:.2%} of pixels changed; block count {n_before} -> {n_after}")

            # ------------------------------------------------ G7 place a block
            # Diagnostic, not a gate: report whether the ray is hitting anything
            # at the moment of the right-click. A place that does nothing because
            # the crosshair is on empty space is CORRECT behaviour, and without
            # this line it is indistinguishable from a broken placement — which
            # is the mistake this suite has made in five different costumes.
            AIM_PROBE = """() => {
                const s = window.__state;
                const dir = new BABYLON.Vector3(
                    Math.cos(s.yaw) * Math.cos(s.pitch),
                    Math.sin(s.pitch),
                    Math.sin(s.yaw) * Math.cos(s.pitch));
                const eye = new BABYLON.Vector3(s.player.x, s.player.y, s.player.z);
                const h = raycast(blocksMap, eye, dir, 6);
                return {pitchDeg: +(s.pitch * 180 / Math.PI).toFixed(1), hit: h.hit,
                        block: h.hit ? [h.blockPos.x, h.blockPos.y, h.blockPos.z] : null};
            }"""

            # SET THE SHOT UP BEFORE TAKING IT. G6 just deleted the block the
            # ray was resting on, so at this exact position the ray now flies
            # over the terrace into open space — and placing nothing there is
            # CORRECT. Grading it as a placement failure is the sky-aimed-G6
            # mistake one gate later, which is the fifth time this suite has
            # graded an interaction it never set up.
            #
            # So: steepen the aim until the crosshair is genuinely on a face,
            # then click. If no aim finds one, the gate is UNDECIDABLE, not
            # failed — the same honesty G9 uses when pixels cannot settle a jump.
            aim = page.evaluate(AIM_PROBE)
            for extra in (0, 60, 120, 180):
                if aim["hit"]:
                    break
                page.mouse.move(cx, cy + AIM_DY + extra, steps=6)
                page.wait_for_timeout(350)
                aim = page.evaluate(AIM_PROBE)
            note("aim at right-click", str(aim))

            n_before = page.evaluate(
                "(h) => h && window[h] ? (window[h].blocks ?? null) : null", handle
            ) if handle else n_after
            before = page.screenshot()
            click_in_place("right")
            page.wait_for_timeout(900)
            after = page.screenshot()
            n_after = page.evaluate(
                "(h) => h && window[h] ? (window[h].blocks ?? null) : null", handle
            ) if handle else None
            placed = changed_fraction(before, after)
            count_rose = (isinstance(n_before, int) and isinstance(n_after, int)
                          and n_after == n_before + 1)
            if not aim["hit"]:
                note("G7 right click places a block",
                     "UNDECIDABLE — no aim within reach put the crosshair on a "
                     "face, so a no-op is the correct response and this gate "
                     "cannot judge placement. Fix the SUITE, not the game.")
            else:
                gate("G7 right click places a visible block against the target face",
                     placed > HIT and (count_rose or n_before is None),
                     f"{placed:.2%} of pixels changed; block count {n_before} -> {n_after}")

            # Restore level pitch so the idle-stability gate is not judged from
            # a steep downward angle right after the ground was disturbed.
            page.mouse.move(cx, cy + AIM_DY)
            page.mouse.move(cx, cy, steps=10)
            page.wait_for_timeout(500)

            # ------------------------------- G12 aiming at nothing DOES nothing
            # Every other gate here asks "does the app do the thing?". This one
            # asks the question no gate in this suite has ever asked: does it
            # REFUSE to do the thing when it should? src/game.js carries a
            # documented hack — if the horizontal ray misses, it casts straight
            # down instead — so you can mine blocks you are not pointing at,
            # out of frame. HANDOFF.md has listed it as a known defect since
            # Session 10 and said to remove it "once the test can simply aim
            # down". The test now aims down, so this gate exists to see it.
            #
            # Pointing at open sky and clicking is the clearest case in the
            # game: correct behaviour is that absolutely nothing happens.
            page.mouse.move(cx, cy)
            page.mouse.move(cx, cy - 200, steps=10)      # pitch UP into the sky
            page.wait_for_timeout(600)
            sky_before = page.screenshot()
            n0 = page.evaluate(
                "(h) => h && window[h] ? (window[h].blocks ?? null) : null", handle
            ) if handle else None
            click_in_place("left")   # same reason as G6: a move would re-aim
            page.wait_for_timeout(800)
            n1 = page.evaluate(
                "(h) => h && window[h] ? (window[h].blocks ?? null) : null", handle
            ) if handle else None
            sky_moved = changed_fraction(sky_before, page.screenshot())

            if isinstance(n0, int) and isinstance(n1, int):
                gate("G12 clicking at open sky destroys nothing",
                     n0 == n1, f"block count {n0} -> {n1}")
            else:
                gate("G12 clicking at open sky changes nothing",
                     sky_moved < HIT, f"{sky_moved:.2%} of pixels changed")
            page.mouse.move(cx, cy - 200)
            page.mouse.move(cx, cy, steps=10)
            page.wait_for_timeout(400)

            # ------------------------------------- G8 standing still is stable
            page.wait_for_timeout(600)
            a = page.screenshot()
            page.wait_for_timeout(1800)
            b = page.screenshot()
            drift = changed_fraction(a, b)
            gate("G8 player rests on the ground (not falling/drifting when idle)",
                 drift < 0.10, f"{drift:.1%} changed while idle")

            # ------------------------------------------------------- G9 gravity
            gravity = None
            if handle:
                y0 = page.evaluate(
                    "(h) => { const s = window[h];"
                    " const p = s.player || s.pos || s.position || s;"
                    " return (p && (p.y ?? p[1])) ?? null; }", handle)
                page.keyboard.press("Space")
                page.wait_for_timeout(250)
                y1 = page.evaluate(
                    "(h) => { const s = window[h];"
                    " const p = s.player || s.pos || s.position || s;"
                    " return (p && (p.y ?? p[1])) ?? null; }", handle)
                if isinstance(y0, (int, float)) and isinstance(y1, (int, float)):
                    gravity = y1 > y0
                    note("jump (state)", f"y {y0:.2f} -> {y1:.2f}")
            if gravity is None:
                # Pixels alone CANNOT decide this. Caught by the negative
                # control: a static page "passed" the jump gate because Space
                # scrolled the document, moving 5.5% of pixels. Rather than
                # invent a cleverer pixel test for a thing pixels cannot see,
                # report it as undecidable and let the human verdict cover it.
                page.evaluate("() => window.scrollTo(0, 0)")
                before = page.screenshot()
                page.keyboard.press("Space")
                page.wait_for_timeout(250)
                scrolled = page.evaluate("() => window.scrollY")
                page.evaluate("() => window.scrollTo(0, 0)")
                after = page.screenshot()
                jumped = changed_fraction(before, after)
                note("jump (pixels only)",
                     f"{jumped:.1%} changed after Space"
                     + (f" — WARNING: Space also scrolled the page ({scrolled}px)"
                        if scrolled else "")
                     + " — NOT graded: no state handle to prove altitude changed")
            else:
                gate("G9 Space jumps (proved via state)", bool(gravity))

            # ----------------------------------------------------------- G10 fps
            fps = page.evaluate("""() => new Promise(res => {
                let n = 0; const t0 = performance.now();
                const tick = () => { n++;
                    (performance.now() - t0 < 1000) ? requestAnimationFrame(tick) : res(n); };
                requestAnimationFrame(tick);
            })""")
            # Software-rendered WebGL in headless Chromium: 30 would be unfair,
            # but under ~12 is unplayable on any hardware.
            gate("G10 frame rate is playable (software renderer)", fps >= 12, f"{fps} fps")

            # -------------------------------------------------------- G11 quiet
            real = [e for e in errors if "favicon" not in e.lower()]
            gate("G11 no console errors", not real, "; ".join(real[:3]))

            # ------------------------------------------------------ diagnostics
            hud = page.evaluate("""() => {
                const els = [...document.body.querySelectorAll('*')]
                    .filter(e => !['SCRIPT','CANVAS','STYLE'].includes(e.tagName));
                return els.filter(e => e.getBoundingClientRect().width > 0).length;
            }""")
            note("HUD/DOM overlay elements", str(hud))
            page.screenshot(path=str(Path(__file__).parent / "final.png"))
            note("screenshot", "written to sandbox/mc_accept/final.png — LOOK AT IT")
            browser.close()
    finally:
        server.terminate()
    return report()


def report() -> int:
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\nGATES: {passed}/{len(results)} passed")
    for name, ok, detail in results:
        if not ok:
            print(f"  FAILED: {name} {detail}")
    return 0 if passed == len(results) else 2


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve()))
