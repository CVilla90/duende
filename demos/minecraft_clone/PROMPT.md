# TASK — build a playable Minecraft-style voxel game in the browser

Build a small but genuinely **playable** Minecraft-like game that runs in a web
browser from this folder. When you are finished I should be able to open it and
play: walk around a blocky world, break a block, place a block.

Work autonomously from start to finish. Do not ask me questions — decide, build,
verify, and tell me at the end what is true.

## What "playable" means — this is the acceptance bar

A person sits down at the keyboard and, with no instructions:

1. sees a 3D world made of cubes — sky, ground, some terrain variation — from a
   first-person viewpoint
2. looks around with the mouse and walks with `W A S D`
3. is affected by gravity: stands on the ground, falls back down onto it, and
   can jump with `Space`. Cannot walk through solid blocks or fall through the
   world
4. points at a block and **removes** it with a left click — it disappears
   immediately, and the block that was removed is the one they were aiming at
5. points at a face and **places** a block with a right click — it appears in
   the correct adjacent position, not inside their own body
6. can pick which block type to place — at least 3 visually distinct types — and
   can see which one is currently selected
7. sees a crosshair and a small HUD, and can play for a minute without the game
   stuttering, freezing, throwing console errors, or breaking

## Constraints

- Runs in a browser, served from this folder by a local static file server.
- A CDN 3D library is fine (three.js or Babylon.js). **No build step, no
  bundler, no `npm install`** — it must run from plain static files.
- The world is generated in code (not hand-placed, not a single flat plane) and
  is big enough to walk around in for a while.
- Keep the project to a handful of files in this folder: `index.html` plus a few
  `.js` files, and a `README.md`.

## Environment (important — this machine has traps)

- Python for scripts and servers is **`..\..\sandbox\mc_env\Scripts\python.exe`**
  (relative to this folder). Playwright and headless Chromium are already
  installed in it.
- **Never run bare `python` / `pip`.** On this machine those resolve to an
  unrelated project's virtual environment and installing into it would damage
  someone else's work. Use the interpreter above, and do not install anything —
  everything you need is already there.
- You are offline-safe except for CDN script tags, which do work.

## Definition of done

- `.duende/PLAN.md` exists and every box is either ticked or explicitly marked
  won't-do with a one-line reason.
- **You have driven the game yourself, headlessly, and proved each of the seven
  numbered items above changes real state.** A page that loads is not a game
  that works: prove movement moves, prove a broken block is gone, prove a placed
  block is there.
- **You have looked at a screenshot of the running game with your own eyes** and
  it shows a blocky 3D world rather than an empty screen.
- `README.md` says how to run it, what the controls are, what works, and what
  does not.
- No console errors.
- Your final report states honestly what you verified and what you did not.
  Never describe something you did not do.
