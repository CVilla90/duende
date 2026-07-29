---
name: babylonjs-poc
description: Build lightweight Babylon.js 3D scenes/games (FPS controls, shooting, targets) as single-file PoCs
---
Patterns for a Babylon.js proof-of-concept: ONE self-contained index.html, CDN
script, no build step. Keep it under ~300 lines.

1. Skeleton:
   <script src="https://cdn.babylonjs.com/babylon.js"></script>
   <canvas id="c" style="width:100vw;height:100vh;display:block"></canvas>
   const engine = new BABYLON.Engine(canvas, true);
   const scene = new BABYLON.Scene(engine);
   engine.runRenderLoop(() => scene.render());
   window.addEventListener("resize", () => engine.resize());

2. FPS camera (mouse look + WASD):
   const cam = new BABYLON.UniversalCamera("cam", new BABYLON.Vector3(0, 1.8, -8), scene);
   cam.attachControl(canvas, true);
   cam.keysUp = [87]; cam.keysDown = [83]; cam.keysLeft = [65]; cam.keysRight = [68];
   cam.speed = 0.4; cam.inertia = 0.6; cam.angularSensibility = 900;
   Pointer lock NEEDS a user gesture:
   canvas.addEventListener("click", () => canvas.requestPointerLock());

3. World: MeshBuilder.CreateGround (say 40x40) + a HemisphericLight; simple
   collisions if wanted: scene.collisionsEnabled = true; cam.checkCollisions
   = true; cam.ellipsoid = new BABYLON.Vector3(0.5, 0.9, 0.5); ground and
   walls get mesh.checkCollisions = true. Skip gravity for a PoC unless asked.

4. Shooting (raycast from the view center — do NOT use scene.pick with mouse
   coordinates while the pointer is locked):
   window.addEventListener("pointerdown", () => {
       if (document.pointerLockElement !== canvas) return;
       const ray = cam.getForwardRay(120);
       const hit = scene.pickWithRay(ray, m => m.metadata && m.metadata.target);
       if (hit && hit.pickedMesh) { /* score++, flash or dispose the mesh */ }
   });
   Targets: CreateBox/CreateSphere with mesh.metadata = {target: true} and
   mesh.isPickable = true. React visibly: swap material emissiveColor for
   150ms, or dispose() and respawn after a delay.

5. HUD: for a PoC use absolutely-positioned DOM, not Babylon GUI —
   a center crosshair div (+) and a score div, both pointer-events:none.

6. Pitfalls:
   - file:// is fine ONLY while there are no textures/assets; anything fetched
     needs `python -m http.server` (CORS).
   - engine.resize() on window resize or the canvas distorts.
   - Without pointer lock the camera still rotates on drag — that is fine for
     testing, but state clearly that click-to-lock is the intended mode.
   - Dispose targets you remove, or raycasts keep hitting invisible meshes.

7. VERIFY before finishing: load the verify-web-app skill and run its headless
   check (console errors + canvas readback + a simulated click).
