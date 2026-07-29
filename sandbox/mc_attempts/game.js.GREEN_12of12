// game.js - Main game loop, rendering, block interaction
const canvas = document.getElementById('gameCanvas');
let engine, scene, player;
let blocksMap; // the Map of all blocks
let currentBlockTypeIndex = 0;

const BLOCK_TYPES = ['grass', 'dirt', 'stone', 'wood', 'leaves'];

// Materials cache
const materials = {};

function createMaterial(type, scene) {
    const color = new BABYLON.Color3(...getBlockColor(type));
    const mat = new BABYLON.StandardMaterial(`mat_${type}`, scene);
    mat.diffuseColor = color;
    mat.specularColor = new BABYLON.Color3(0.1, 0.1, 0.1);
    return mat;
}

function isBlockExposed(blocks, x, y, z) {
    const dirs = [[1,0,0],[-1,0,0],[0,1,0],[0,-1,0],[0,0,1],[0,0,-1]];
    for (const [dx, dy, dz] of dirs) {
        if (!getBlock(blocks, x + dx, y + dy, z + dz)) return true;
    }
    return false;
}

// Create a ground mesh for each block type, then instance all blocks of that type
function buildWorldMeshes(scene) {
    // Group blocks by type
    const byType = {};
    BLOCK_TYPES.forEach(t => byType[t] = []);
    
    blocksMap.forEach((type, key) => {
        const [x, y, z] = key.split(',').map(Number);
        if (isBlockExposed(blocksMap, x, y, z)) {
            byType[type].push([x, y, z]);
        }
    });
    
    // Create one ground mesh per type, then instance all blocks
    BLOCK_TYPES.forEach(type => {
        const color = new BABYLON.Color3(...getBlockColor(type));
        const mat = new BABYLON.StandardMaterial(`mat_${type}`, scene);
        mat.diffuseColor = color;
        mat.specularColor = new BABYLON.Color3(0.1, 0.1, 0.1);
        materials[type] = mat;
        
        // Create ground mesh (hidden, used for instancing)
        const ground = BABYLON.MeshBuilder.CreateBox(`ground_${type}`, { size: 1.005 }, scene);
        ground.isVisible = false;
        ground.material = mat;
        
        // Instance all blocks of this type
        byType[type].forEach(([x, y, z]) => {
            const instance = ground.createInstance(`block_${x}_${y}_${z}`);
            instance.position = new BABYLON.Vector3(x + 0.5, y + 0.5, z + 0.5);
        });
        
        // Do NOT dispose the ground mesh - disposing it also destroys all instances!
    });
}

// Raycasting for block interaction (Amanatides-Woo DDA)
function raycast(blocks, origin, direction, maxDist) {
    let cellX = Math.floor(origin.x);
    let cellY = Math.floor(origin.y);
    let cellZ = Math.floor(origin.z);

    // Direction signs and step directions
    let stepX, stepY, stepZ;
    let tMaxX, tMaxY, tMaxZ;
    let deltaX, deltaY, deltaZ;

    if (direction.x !== 0) {
        stepX = direction.x > 0 ? 1 : -1;
        tMaxX = ((stepX > 0 ? cellX + 1 : cellX) - origin.x) / direction.x;
        deltaX = stepX / direction.x;
    } else {
        stepX = 0;
        tMaxX = Infinity;
        deltaX = Infinity;
    }

    if (direction.y !== 0) {
        stepY = direction.y > 0 ? 1 : -1;
        tMaxY = ((stepY > 0 ? cellY + 1 : cellY) - origin.y) / direction.y;
        deltaY = stepY / direction.y;
    } else {
        stepY = 0;
        tMaxY = Infinity;
        deltaY = Infinity;
    }

    if (direction.z !== 0) {
        stepZ = direction.z > 0 ? 1 : -1;
        tMaxZ = ((stepZ > 0 ? cellZ + 1 : cellZ) - origin.z) / direction.z;
        deltaZ = stepZ / direction.z;
    } else {
        stepZ = 0;
        tMaxZ = Infinity;
        deltaZ = Infinity;
    }

    // Assert: all finite tMax values must be >= 0
    if (isFinite(tMaxX) && tMaxX < 0) throw new Error(`tMaxX=${tMaxX} < 0`);
    if (isFinite(tMaxY) && tMaxY < 0) throw new Error(`tMaxY=${tMaxY} < 0`);
    if (isFinite(tMaxZ) && tMaxZ < 0) throw new Error(`tMaxZ=${tMaxZ} < 0`);

    let hitAxis = 0; // 1=X, 2=Y, 3=Z — which axis stepped THIS iteration

    for (let i = 0; i < 1000; i++) {
        // Check current cell BEFORE stepping
        if (getBlock(blocks, cellX, cellY, cellZ)) {
            return {
                hit: true,
                position: new BABYLON.Vector3(cellX + 0.5, cellY + 0.5, cellZ + 0.5),
                blockPos: new BABYLON.Vector3(cellX, cellY, cellZ),
                normal: new BABYLON.Vector3(
                    hitAxis === 1 ? -stepX : 0,
                    hitAxis === 2 ? -stepY : 0,
                    hitAxis === 3 ? -stepZ : 0
                )
            };
        }

        // If all remaining boundaries are beyond maxDist, stop
        if (tMaxX > maxDist && tMaxY > maxDist && tMaxZ > maxDist) break;

        // Advance along the axis with smallest tMax
        if (tMaxX < tMaxY) {
            if (tMaxX < tMaxZ) {
                cellX += stepX;
                tMaxX += deltaX;
                hitAxis = 1;
            } else {
                cellZ += stepZ;
                tMaxZ += deltaZ;
                hitAxis = 3;
            }
        } else {
            if (tMaxY < tMaxZ) {
                cellY += stepY;
                tMaxY += deltaY;
                hitAxis = 2;
            } else {
                cellZ += stepZ;
                tMaxZ += deltaZ;
                hitAxis = 3;
            }
        }
    }

    return { hit: false };
}

// Block highlight mesh
let highlightMesh;

function showHighlight(scene, blockPos) {
    if (highlightMesh) highlightMesh.dispose();
    
    const box = BABYLON.MeshBuilder.CreateBox('highlight', { size: 1.02 }, scene);
    box.position = new BABYLON.Vector3(blockPos.x + 0.5, blockPos.y + 0.5, blockPos.z + 0.5);
    
    const mat = new BABYLON.StandardMaterial('highlightMat', scene);
    mat.emissiveColor = new BABYLON.Color3(1, 1, 1);
    mat.wireframe = true;
    box.material = mat;
    
    highlightMesh = box;
}

function hideHighlight() {
    if (highlightMesh) {
        highlightMesh.dispose();
        highlightMesh = null;
    }
}

// UI setup
function setupUI() {
    const bar = document.getElementById('block-bar');
    BLOCK_TYPES.forEach((type, i) => {
        const slot = document.createElement('div');
        slot.className = 'block-slot' + (i === 0 ? ' active' : '');
        slot.dataset.index = i;
        const color = getBlockColor(type);
        slot.style.backgroundColor = `rgb(${color[0]*255},${color[1]*255},${color[2]*255})`;
        slot.innerHTML = `<span class="key-hint">${i + 1}</span>`;
        bar.appendChild(slot);
    });
}

function updateUI() {
    document.querySelectorAll('.block-slot').forEach((slot, i) => {
        slot.classList.toggle('active', i === currentBlockTypeIndex);
    });
}

// Main game init
function initGame() {
    engine = new BABYLON.Engine(canvas, true);
    
    scene = new BABYLON.Scene(engine);
    scene.clearColor = new BABYLON.Color4(0.35, 0.55, 0.85, 1);
    scene.fogMode = BABYLON.Scene.FOGMODE_EXP;
    scene.fogDensity = 0.012;
    scene.fogColor = new BABYLON.Color3(0.35, 0.55, 0.85);
    
    // Skybox
    const skybox = BABYLON.MeshBuilder.CreateBox('skybox', { size: 500 }, scene);
    const skyMat = new BABYLON.StandardMaterial('skyMat', scene);
    skyMat.backFaceCulling = false;
    skyMat.diffuseColor = new BABYLON.Color3(1, 1, 1);
    skyMat.emissiveColor = new BABYLON.Color3(0.35, 0.55, 0.85);
    skybox.material = skyMat;
    skybox.invertNormalsOnSide = true;
    
    // Hemisphere light
    const hemiLight = new BABYLON.HemisphericLight('hemi', new BABYLON.Vector3(0, 1, 0), scene);
    hemiLight.intensity = 0.7;
    hemiLight.diffuse = new BABYLON.Color3(1, 0.95, 0.8);
    
    // Directional light
    const dirLight = new BABYLON.DirectionalLight('dir', new BABYLON.Vector3(-1, -2, 1), scene);
    dirLight.position = new BABYLON.Vector3(20, 40, 20);
    dirLight.intensity = 0.5;
    
    // Generate terrain
    const worldData = generateTerrain();
    blocksMap = worldData.blocks;
    
    // Find ground height at spawn point
    const spawnX = Math.floor(WORLD_SIZE / 2);
    const spawnZ = Math.floor(WORLD_SIZE / 2);
    let spawnY = 0;
    for (let y = WORLD_HEIGHT - 1; y >= 0; y--) {
        if (getBlock(blocksMap, spawnX, y, spawnZ)) {
            spawnY = y + 3; // stand on top of block
            break;
        }
    }
    
    // Create block meshes
    buildWorldMeshes(scene);
    
    // Create player
    player = new Player(scene, spawnY);
    
    setupUI();
    
    const instructions = document.getElementById('instructions');
    let gameStarted = false;
    
    canvas.addEventListener('click', () => {
        if (!gameStarted) {
            gameStarted = true;
            instructions.style.display = 'none';
        }
        // Also request pointer lock for desktop use
        canvas.requestPointerLock?.();
    });
    
    // Mouse movement - handle both pointer lock and raw mouse move
    let mouseDown = false;
    document.addEventListener('pointerlockchange', () => {
        // pointer lock state changed
    });
    
    document.addEventListener('mousemove', (e) => {
        if (document.pointerLockElement === canvas) {
            player.yaw += e.movementX * 0.003;
            player.pitch -= e.movementY * 0.003;
            player.pitch = Math.max(-Math.PI / 2.1, Math.min(Math.PI / 2.1, player.pitch));
        } else if (mouseDown) {
            // Raw mouse move when mouse is held down but pointer lock not available
            player.yaw += e.movementX * 0.003;
            player.pitch -= e.movementY * 0.003;
            player.pitch = Math.max(-Math.PI / 2.1, Math.min(Math.PI / 2.1, player.pitch));
        }
    });
    
    // Raw mouse events for interaction (works in headless too)
    let lastBreakTime = 0;
    
    canvas.addEventListener('mousedown', (e) => {
        e.preventDefault();
        mouseDown = true;
        console.log(`[DEBUG] mousedown: button=${e.button}, now=${performance.now()}`);
        
        const now = performance.now();
        
        if (e.button === 0 && now - lastBreakTime > 200) { // Left click - break
            lastBreakTime = now;
            let hit = raycast(blocksMap, player.getEyePosition(), player.getLookDirection(), 6);
            
            if (hit.hit) {
                const bp = hit.blockPos;
                setBlock(blocksMap, bp.x, bp.y, bp.z, null);
                
                // Remove the mesh
                const bpKey = `${bp.x}_${bp.y}_${bp.z}`;
                const mesh = scene.getMeshByName(`block_${bpKey}`);
                if (mesh) {
                    mesh.dispose();
                }
            }
        } else if (e.button === 2) { // Right click - place block
            let hit = raycast(blocksMap, player.getEyePosition(), player.getLookDirection(), 6);
            
            if (hit.hit) {
                const placePos = new BABYLON.Vector3(
                    hit.blockPos.x + hit.normal.x,
                    hit.blockPos.y + hit.normal.y,
                    hit.blockPos.z + hit.normal.z
                );
                
                // Don't place inside player - check AABB overlap
                const px = player.position.x;
                const py = player.position.y;
                const pz = player.position.z;
                const pw = 0.3; // player half-width
                
                const blockMinX = placePos.x, blockMaxX = placePos.x + 1;
                const blockMinY = placePos.y, blockMaxY = placePos.y + 1;
                const blockMinZ = placePos.z, blockMaxZ = placePos.z + 1;
                
                let xOverlap = (px + pw > blockMinX && px - pw < blockMaxX);
                const playerBottom = py - player.height;
                const playerTop = py;
                // Use small epsilon to allow touching without overlap
                let yOverlap = (playerBottom < blockMaxY - 0.001 && blockMinY < playerTop + 0.001);
                let zOverlap = (pz + pw > blockMinZ && pz - pw < blockMaxZ);
                if (xOverlap && yOverlap && zOverlap) {
                    return;
                }
                
                setBlock(blocksMap, placePos.x, placePos.y, placePos.z, BLOCK_TYPES[currentBlockTypeIndex]);
                
                // Create mesh for placed block using instancing
                const type = BLOCK_TYPES[currentBlockTypeIndex];
                if (!materials[type]) {
                    materials[type] = createMaterial(type, scene);
                }
                // Create a hidden ground mesh for this type if it doesn't exist
                const groundName = `inst_ground_${type}`;
                let instGround = scene.getMeshByName(groundName);
                if (!instGround) {
                    instGround = BABYLON.MeshBuilder.CreateBox(groundName, { size: 1.005 }, scene);
                    instGround.isVisible = false;
                    instGround.material = materials[type];
                }
                const idxName = `block_${placePos.x}_${placePos.y}_${placePos.z}`;
                const box = instGround.createInstance(idxName);
                box.position = new BABYLON.Vector3(placePos.x + 0.5, placePos.y + 0.5, placePos.z + 0.5);
            }
        }
    });
    
    canvas.addEventListener('mouseup', (e) => {
        mouseDown = false;
    });
    
    canvas.addEventListener('mouseleave', () => {
        mouseDown = false;
    });
    
    // Block highlight on hover
    canvas.addEventListener('mousemove', (e) => {
        const hit = raycast(blocksMap, player.getEyePosition(), player.getLookDirection(), 6);
        if (hit.hit) {
            showHighlight(scene, hit.blockPos);
        } else {
            hideHighlight();
        }
    });
    
    canvas.addEventListener('contextmenu', e => {
        e.preventDefault();
        
        let hit = raycast(blocksMap, player.getEyePosition(), player.getLookDirection(), 6);
        
        if (hit.hit) {
            const placePos = new BABYLON.Vector3(
                hit.blockPos.x + hit.normal.x,
                hit.blockPos.y + hit.normal.y,
                hit.blockPos.z + hit.normal.z
            );
            
            // Don't place inside player
            const px = Math.floor(player.position.x);
            const py1 = Math.floor(player.position.y - player.height);
            const py2 = Math.floor(player.position.y);
            const pz = Math.floor(player.position.z);
            
            if (placePos.x === px && placePos.z === pz && (placePos.y === py1 || placePos.y === py2)) {
                console.log(`[PLACE] BLOCKED: would place inside player`);
                return;
            }
            
            setBlock(blocksMap, placePos.x, placePos.y, placePos.z, BLOCK_TYPES[currentBlockTypeIndex]);
            
            // Create mesh for placed block using instancing
            const type = BLOCK_TYPES[currentBlockTypeIndex];
            if (!materials[type]) {
                materials[type] = createMaterial(type, scene);
            }
            // Create a hidden ground mesh for this type if it doesn't exist
            const groundName = `inst_ground_${type}`;
            let instGround = scene.getMeshByName(groundName);
            if (!instGround) {
                instGround = BABYLON.MeshBuilder.CreateBox(groundName, { size: 1.005 }, scene);
                instGround.isVisible = false;
                instGround.material = materials[type];
            }
            const idxName = `block_${placePos.x}_${placePos.y}_${placePos.z}`;
            const box = instGround.createInstance(idxName);
            box.position = new BABYLON.Vector3(placePos.x + 0.5, placePos.y + 0.5, placePos.z + 0.5);
        }
    });
    
    // Keyboard input
    document.addEventListener('keydown', (e) => {
        const key = e.key.toLowerCase();
        if (key === 'w') player.keys.w = true;
        if (key === 'a') player.keys.a = true;
        if (key === 's') player.keys.s = true;
        if (key === 'd') player.keys.d = true;
        if (key === ' ') { player.keys.space = true; e.preventDefault(); }
        
        const num = parseInt(e.key);
        if (num >= 1 && num <= BLOCK_TYPES.length) {
            currentBlockTypeIndex = num - 1;
            updateUI();
        }
    });
    
    document.addEventListener('keyup', (e) => {
        const key = e.key.toLowerCase();
        if (key === 'w') player.keys.w = false;
        if (key === 'a') player.keys.a = false;
        if (key === 's') player.keys.s = false;
        if (key === 'd') player.keys.d = false;
        if (key === ' ') player.keys.space = false;
    });
    
    canvas.addEventListener('wheel', (e) => {
        e.preventDefault();
        if (e.deltaY > 0) {
            currentBlockTypeIndex = (currentBlockTypeIndex + 1) % BLOCK_TYPES.length;
        } else {
            currentBlockTypeIndex = (currentBlockTypeIndex - 1 + BLOCK_TYPES.length) % BLOCK_TYPES.length;
        }
        updateUI();
    });
    
    // Expose state for verification
    window.__state = {
        get player() { return player.position; },
        get yaw() { return player.yaw; },
        get pitch() { return player.pitch; },
        set pitch(v) { player.pitch = v; },
        get velocity() { return player.velocity; },
        get blocks() { return blocksMap.size; },
        get fps() { return engine.getFps(); },
        get selectedBlock() { return BLOCK_TYPES[currentBlockTypeIndex]; },
        get isGrounded() { return player.isGrounded }
    };
    window.playerInstance = player;
    window.blocksMap = blocksMap;
    
    // Main render loop
    let lastTime = performance.now();
    
    engine.runRenderLoop(() => {
        const now = performance.now();
        const dt = Math.min((now - lastTime) / 1000, 0.05);
        lastTime = now;
        
        player.update(dt, blocksMap);
        scene.render();
    });
    
    window.addEventListener('resize', () => {
        engine.resize();
    });
}

if (typeof BABYLON !== 'undefined') {
    initGame();
} else {
    window.addEventListener('load', () => {
        if (typeof BABYLON !== 'undefined') {
            initGame();
        }
    });
}
