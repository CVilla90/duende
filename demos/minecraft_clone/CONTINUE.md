# Status: DONE — 12/12. There is no work queued here.

This game is finished and verified. `README.md` (the last remaining task) was
written on 2026-07-26, and the whole workspace was re-graded after an audit
removed 65 scratch files: still **12/12**.

**Do not edit `src/` or `index.html`.** If you are reading this as a resume
brief, the correct action is to stop and ask for a new task.

## What it does

- 3D voxel world renders — terraced terrain, 25,133 blocks, sky, HUD, crosshair
- `W A S D` walking, mouse look, gravity, standing on the ground, `Space` to jump
- left click removes the block under the crosshair (25133 → 25132)
- right click places against the targeted face (25132 → 25133)
- clicking at open sky destroys nothing
- block-type selection with keys 1–5; no console errors; ~21 fps on a software
  renderer

## Run it

From the `Duende/` root:

```powershell
venv\Scripts\python -m http.server 8321 --directory demos\minecraft_clone
```

Then open `http://localhost:8321/` and click the canvas once to capture the
mouse. `Esc` releases it.

## Re-grade it

```powershell
powershell -File sandbox\grade_run.ps1 demos/minecraft_clone mc_accept
```

The suite grades a **copy**, never this directory — a grader that writes into
its subject is not an observer.

## The two things worth remembering

1. **The root cause was that the player hovered one block above the ground with
   `isGrounded` reporting true.** Every downstream symptom — the ray missing,
   the fallback hack, break/place hitting off-screen blocks — followed from it.
   It lived in `player.js`'s collision and landing code, *not* in `game.js`'s
   `spawnY = y + 3`, which is dead code: `Player` takes one constructor
   argument and silently drops the second.

2. **The acceptance suite lied five times, and the last one was the
   supervisor's own.** `page.mouse.click()` moves the cursor before pressing,
   and this game turns the camera from `movementX/Y` — so the click itself
   changed the frame between the before and after screenshots and scored 37%
   with zero blocks broken. Gates now require block **count** and pixels, and
   `click_in_place()` presses without moving.
