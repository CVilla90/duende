---
name: verify-interactive-app
description: Prove an interactive app or game is actually PLAYABLE — drive the keyboard/mouse headlessly, assert state changed, measure the frame rate, and look at a screenshot
---
A page that renders is not a page that works. On 2026-07-24 an agent shipped a
storefront that passed every gate — HTTP 200, every product name present in the
HTML — and a human opened it and found **no way to add anything to the cart**.
The gate proved the page RENDERED. Nobody proved it was USABLE.

So: for anything a human is supposed to *operate* — a game, an editor, a form, a
cart, a drag-and-drop board — the check must **do what the human would do** and
then assert the world changed. Text appearing on a page is never evidence that a
control works.

Four proofs, in this order. Do not skip 3 or 4 because 1 and 2 passed.

## 1. Make the state observable (do this while BUILDING, not after)

A headless test cannot see your variables. Before you can verify anything,
publish a small read-only handle from your app code:

    window.__state = { player, blocks: world.count, score, fps: lastFps };
    // or for a plain app: window.__state = { cartTotal, itemsInCart };

Update it as the app runs. This is a testability hook, not a hack — it is the
one thing that turns "I clicked something" into a real assertion, and it costs
three lines. Keep it small and derived; never let the app READ from it.

## 2. Drive the real inputs, then assert state changed

Take a BEFORE reading, dispatch a genuine input event, take an AFTER reading,
and compare. A test that only reads AFTER proves nothing.

If the app loads its own `.js` files or assets over HTTP, start the server
**inside this script**, never as a separate run_command — every command is
tree-killed at its deadline, so a server started that way is dead before the
browser connects:

    import subprocess, sys, time
    srv = subprocess.Popen([sys.executable, "-m", "http.server", "8321"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    try:
        ...          # everything below, against http://localhost:8321/
    finally:
        srv.terminate()

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
        page = b.new_page(viewport={"width": 1024, "height": 576})
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(URL); page.wait_for_timeout(3000)

        before = page.evaluate("() => window.__state.player.x")
        page.click("canvas")                       # focus / pointer lock needs a gesture
        page.keyboard.down("w"); page.wait_for_timeout(600); page.keyboard.up("w")
        after = page.evaluate("() => window.__state.player.x")
        print("MOVE:", "PASS" if abs(after - before) > 0.1 else f"FAIL {before}->{after}")

Rules that decide whether this is real:
- **`keyboard.down(...)` + wait + `up(...)`** for held movement keys; a bare
  `press()` is ~0 ms and a frame-rate-driven loop may never sample it.
- **Mouse clicks in a canvas** go to coordinates, not selectors:
  `page.mouse.click(512, 288)`.
- **Pointer lock does not engage in headless Chromium.** Do not gate your test
  on `document.pointerLockElement`. Make the app respond to the raw
  `mousedown` / `mousemove` events too, and assert via `window.__state`.
- **WebGL needs a software renderer** headlessly — the launch args above. If the
  canvas is black and the console says "WebGL unsupported", that is the harness,
  not your app: say so instead of rewriting working graphics code.
- Assert on the CONSEQUENCE a user would care about (the block disappeared, the
  total went up), not on an internal flag you set on the same line.

**Assert on PIXELS as well as state.** A state handle proves the MODEL changed;
it says nothing about what the user sees. Both halves can fail independently,
and the state-only test passes in the worst case:

    before = page.screenshot()
    page.keyboard.down("w"); page.wait_for_timeout(800); page.keyboard.up("w")
    after = page.screenshot()
    moved_state  = page.evaluate("() => window.__state.player.x") != x0
    moved_pixels = before != after          # crude but decisive for "did anything redraw"

- state changed, pixels did NOT → **the view is not following the model**: a
  camera that never updates, a component that never re-renders, a canvas drawn
  once. The app looks perfect in a screenshot and is dead to the user. Live
  2026-07-25: a player walked 4.65 blocks with `player.x` updating correctly and
  **0.0% of pixels changed** — every state-based test passed.
- pixels changed, state did NOT → an animation or overlay moved, but nothing
  real happened.
- Beware in-place mutation of engine objects (`camera.position = this.pos` then
  mutating `this.pos`): many engines cache a transform and never learn it is
  stale. Assign a fresh value, or set the dirty flag the engine expects.

## 3. Measure the frame rate — "it renders" ≠ "it is playable"

An interactive app at 4 fps is broken even though every assertion passes. Count
real frames over a real second:

    fps = page.evaluate("""() => new Promise(r => {
        let n = 0; const t0 = performance.now();
        const tick = () => { n++;
            (performance.now() - t0 < 1000) ? requestAnimationFrame(tick) : r(n); };
        requestAnimationFrame(tick);
    })""")
    print("FPS:", fps, "PASS" if fps >= 30 else "FAIL — too slow to play")

Also time the LOAD (`page.goto` → your ready flag). A page that takes 40 s to
become interactive fails for a user even at 60 fps afterwards. If either number
is bad, treat it as a bug with a cause to find — measure WHICH part is slow
(count objects, time the setup phases with `performance.now()`) before changing
anything. Do not "optimise" by making the app do less than it was asked to do.

## 4. Look at it with your own eyes

Screenshot, then call **`see_image`** on the file and state what you are
checking. Every proxy above can pass on a blank blue screen: no console errors,
state changing, 60 fps, nothing visible.

    page.screenshot(path="shot.png")     # viewport 1024x576 keeps it affordable

Then: `see_image(path="shot.png", looking_for="is the world visible and is the HUD drawn?")`
Describe what is actually there before judging.

### Before judging ANY screenshot: is the app actually started?

If your screenshot still shows a start screen, "click to play" overlay, modal,
cookie banner or loading panel, then **you are looking at the app before it
began**. Nothing behind it has run: no game loop, no gravity, no camera update,
no data fetch. Judging that image tells you nothing about whether the app works.

Every capture must first put the app into its running state, then wait, then
shoot:

    page.goto(URL)
    page.click("canvas")            # or the start button / overlay
    page.wait_for_timeout(2000)     # let the loop actually run
    page.screenshot(path="shot.png")

And assert the overlay is GONE, so a start screen can never be mistaken for a
working app:

    assert page.evaluate("() => !document.querySelector('#instructions')"
                         "|| getComputedStyle(document.querySelector('#instructions')).display === 'none'")

If the same overlay appears in screenshot after screenshot while you change the
code underneath, that is the signal you are testing the wrong state — fix the
capture before you touch the app again.

### In a BEFORE/AFTER pair, the start click must precede BOTH shots

This is the trap that survives knowing the rule above, because each line looks
right on its own. Observed live, twice in one run, in two different scripts:

    page.screenshot(path="before_break.png")   # <-- still showing the overlay
    page.mouse.click(512, 288)                 # <-- this STARTS the app
    page.mouse.click(512, 288, button="left")  # the action under test
    page.screenshot(path="after_break.png")

18% of the pixels changed and the run recorded a pass. **The overlay
disappearing was the entire difference.** The action being tested contributed
nothing measurable, and no amount of staring at the two images reveals that —
they genuinely do differ.

Order every A/B capture this way: **start → settle → BEFORE shot → the one
action → settle → AFTER shot.** The only difference between the two frames must
be the thing you are testing. If a click serves double duty as "dismiss the
overlay" and "perform the action", split it into two clicks.

### A measurement that FAILED is not a measurement that PASSED

When the thing you are measuring cannot be read, the test must ERROR — never
quietly fall back to a weaker check that happens to succeed.

Observed live, in an agent's own verification script:

    Topmost block at (32,?,32): y=-1          <- the lookup FAILED
    No block found under player - checking hover height
    RESULT: PASS                              <- on a fallback: state['y'] > 5

The real assertion was `feet === top + 1`. The lookup for `top` returned -1, so
the script skipped that assertion entirely and substituted `is the player above
y=5`, which is true of every state the bug has ever produced — including a
player hovering three blocks in the air. **The gate could no longer fail.**

This is the same defect as a grader that scores an overlay or a colour count
that a gradient satisfies: a check that survives its own broken input. The
rule is:

    if top < 0:
        raise AssertionError("could not read the ground under the player — "
                             "the test is broken, not the app")

Fail loudly on an unreadable measurement. A PASS printed from a fallback branch
is worse than a crash, because it goes in the report as evidence.

### Read the data structure, not a log your own probe perturbed

A log line is a report about the world at some past moment. If your test has
touched the world since — and a test that clicks, breaks, places or moves
always has — the log describes a world that no longer exists.

Observed live, and it survived into three separate documents before anyone
caught it. A probe clicked to break a block, then read this from the game's own
console output:

    [PLACE] downward hit=true, blockPos=(32,5,32)
    [PLACE] yOverlap=false player=[8.000,9.700] vs block=[6,7]

and concluded the ground's top face was at y=6, so the player was hovering two
blocks up. Both parts were wrong: `block=[6,7]` is the PLACEMENT TARGET cell,
not the ground, and the downward cast had run on a column **the probe itself had
already broken a block out of**. Reading the block map directly gave the actual
answer in one call — top solid block y=6, top face 7.0, hovering ONE block:

    page.evaluate("() => getBlock(blocksMap, 32, 6, 32)")

So: when you want to know the state of the world, ask the world. Query the map,
the store, the DOM, the database. Use logs to learn what the code DID, never to
learn what is currently true — and never trust a measurement taken after your
own instrument changed the thing being measured.

### Aim where a real user would aim

If your input cannot physically reach the thing you are testing, you are testing
your input, not the app. Observed live: a break-block test clicked dead centre
while the camera looked at the horizon, where the crosshair sits on empty sky —
so hitting nothing was CORRECT behaviour. Every run read the tiny pixel delta as
a broken feature, and one of them "fixed" it by making the app act on a block it
was not pointing at.

Before concluding a feature is broken, screenshot the frame **at the exact
moment of the input** and confirm the target is actually under the cursor. Then
calibrate what a real result looks like, so you can tell a no-op from a hit:

    a no-op click ..................... ~0.3% of pixels change
    the real interaction, in view ..... >30% of pixels change

A threshold picked without that spread is a guess, and a guess sitting inside
the noise is how a broken feature passes.

### If the screen is empty, COUNT THINGS BEFORE THEORISING

An empty render has many possible causes and only one cheap way to narrow them.
Do not start guessing about the renderer, the graphics driver, or headless mode
— those are the least likely causes and the most expensive to chase. Ask the
page what actually exists, in this order, and stop at the first answer that is
wrong:

    page.evaluate("() => window.__state.objectCount")     # did anything get created?
    # ... and how many are near the camera, not just in total:
    page.evaluate("""() => {
        const p = window.__state.player;
        return window.__state.objects.filter(o =>
            Math.abs(o.x - p.x) < 20 && Math.abs(o.z - p.z) < 20).length;
    }""")

1. **Zero objects created** → the bug is in generation, not rendering.
2. **Objects exist, but none near the camera** → they were built somewhere
   else, or a cap/limit/loop bound truncated the set. *A count that stops at a
   suspiciously round number (1000, 5000, 10000) is a cap you wrote.*
3. **Objects exist near the camera but nothing renders** → NOW look at camera
   position/orientation, near/far planes, lighting, and material visibility.
4. Only after all three → suspect the environment.

A blank screen with a healthy frame rate is a strong hint: rendering nothing is
fast. Treat a *high* fps on an empty screen as evidence for this class of bug,
not as a passing gate.

## 5. If the app ignores your input, check your input BEFORE changing the app

When a driven action produces no state change, there are two possible faults and
they need opposite fixes:

- **the app is broken** — fix the app;
- **your test did something a real user would never do** — fix the test.

Ask first: *would a human doing this, in this state, expect that result?* A test
that clicks while the camera stares at empty sky and then concludes "clicking is
broken" is testing nothing. Put the app into the state the action requires —
aim at the thing, scroll it into view, open the panel, select the row — and only
then click.

The tell is a "fix" that makes the app do something a user did not ask for:
falling back to a different target when the real one misses, acting on the
nearest object instead of the aimed-at one, auto-selecting when nothing is
selected. That is not a bug fix, it is the app compensating for a bad test, and
it ships as a real defect — now the user can act on things they are not pointing
at. **Weakening a test to get green and bending the app to satisfy a bad test
are the same mistake in opposite directions.**

## 6. Report honestly

Print one line per check and a final verdict. If a check fails, FIX THE APP and
re-run the whole script — never delete the check, loosen the threshold, or move
the assertion to something easier. A verification you weakened to get green is
worth less than no verification at all, because now it lies.
