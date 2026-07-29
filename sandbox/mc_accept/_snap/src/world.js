// world.js - Terrain generation and block management
const WORLD_SIZE = 64;
const WORLD_HEIGHT = 32;
const CHUNK_HEIGHT = 8;

// Simple noise function for terrain
function simpleNoise(x, z) {
    const n = Math.sin(x * 0.1 + z * 0.05) * Math.cos(z * 0.1 + x * 0.03);
    return n;
}

function generateTerrain() {
    const blocks = new Map(); // "x,y,z" -> blockType
    
    for (let x = 0; x < WORLD_SIZE; x++) {
        for (let z = 0; z < WORLD_SIZE; z++) {
            // Generate height using noise
            const height = Math.floor(5 + simpleNoise(x, z) * 3);
            
            // Fill from bottom to surface
            for (let y = 0; y <= height && y < WORLD_HEIGHT; y++) {
                let blockType;
                if (y === height) {
                    blockType = 'grass';
                } else if (y >= height - 3) {
                    blockType = 'dirt';
                } else {
                    blockType = 'stone';
                }
                
                const key = `${x},${y},${z}`;
                blocks.set(key, blockType);
            }
            
            // Add some trees (simple)
            if (x > 2 && x < WORLD_SIZE - 2 && z > 2 && z < WORLD_SIZE - 2) {
                const treeNoise = simpleNoise(x * 0.5, z * 0.5);
                if (Math.abs(treeNoise - 0.8) < 0.1 && height >= 4) {
                    // Trunk
                    for (let ty = height + 1; ty <= height + 4; ty++) {
                        const tKey = `${x},${ty},${z}`;
                        blocks.set(tKey, 'wood');
                    }
                    // Leaves
                    for (let lx = -1; lx <= 1; lx++) {
                        for (let lz = -1; lz <= 1; lz++) {
                            for (let ly = height + 3; ly <= height + 5; ly++) {
                                if (lx === 0 && lz === 0 && ly <= height + 4) continue;
                                const lKey = `${x + lx},${ly},${z + lz}`;
                                blocks.set(lKey, 'leaves');
                            }
                        }
                    }
                }
            }
        }
    }
    
    return { blocks, worldSize: WORLD_SIZE, worldHeight: WORLD_HEIGHT };
}

function getBlock(blocks, x, y, z) {
    const key = `${x},${y},${z}`;
    return blocks.get(key) || null;
}

function setBlock(blocks, x, y, z, type) {
    if (type === null) {
        blocks.delete(`${x},${y},${z}`);
    } else {
        blocks.set(`${x},${y},${z}`, type);
    }
}

// Block colors for Babylon.js materials
const BLOCK_COLORS = {
    'grass': [0.2, 0.6, 0.2],
    'dirt': [0.5, 0.35, 0.15],
    'stone': [0.4, 0.4, 0.4],
    'wood': [0.45, 0.25, 0.1],
    'leaves': [0.15, 0.5, 0.15]
};

function getBlockColor(type) {
    return BLOCK_COLORS[type] || [0.8, 0.8, 0.8];
}
