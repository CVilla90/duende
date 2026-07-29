# Minecraft Clone

A browser-based Minecraft-style voxel game built with Babylon.js and vanilla JavaScript. No frameworks, no build tools — just HTML + JS served from any static file server.

## How to run

Any static file server works. From the repository root, `--directory` points one
at the game folder so you do not need to `cd`:

```powershell
python -m http.server 8321 --directory demos\minecraft_clone
```

Or, if you are already inside this folder:

```powershell
python -m http.server 8321
```

Then open `http://localhost:8321/` and **click once on the canvas** to capture
the mouse — the game will not respond to mouse movement until you do.
Press `Esc` to release the mouse, and `Ctrl+C` in the terminal to stop the server.

## Controls

| Key / Action | Effect |
|---|---|
| **W A S D** | Walk forward, left, backward, right |
| **Mouse** | Look around (first-person camera) |
| **Space** | Jump |
| **Left click** | Break the block under the crosshair |
| **Right click** | Place a block against the targeted face |
| **Keys 1–5** | Select block type: grass, dirt, stone, wood, sand |

## What works

- Terraced voxel terrain generation (fixed world)
- First-person camera with mouse look
- WASD walking and gravity with standing on the ground
- Jumping (Space) — no falling through the world
- Block breaking (left click) and placing (right click) against targeted faces
- Clicking at open sky does nothing (correct)
- Block type selection with keys 1–5
- HUD: crosshair, block selector

## What does not

- **Fixed world** — the terrain is generated once and is not infinite or streamed.
- **No persistence** — the world resets on page reload.
- **No inventory, crafting, mobs, or multiplayer.** This is a terrain & building demo.
- **Performance** — the game runs at roughly 13–24 fps in headless / software rendering. A real GPU will be faster but this is not optimized for high frame rates.
