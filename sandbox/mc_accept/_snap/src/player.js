// player.js - First-person camera, WASD movement, gravity, collision
class Player {
    constructor(scene) {
        this.scene = scene;
        this.position = new BABYLON.Vector3(WORLD_SIZE / 2, WORLD_HEIGHT + 5, WORLD_SIZE / 2);
        this.velocity = new BABYLON.Vector3(0, 0, 0);
        
        // Camera (first-person) - use FreeCamera for reliable target control
        this.camera = new BABYLON.FreeCamera("playerCam", this.position, scene);
        this.camera.setTarget(this.position.clone().add(new BABYLON.Vector3(0, -2, 10)));
        this.camera.attachControl(canvas, true);
        this.camera.speed = 0.15;
        this.camera.inertia = 0.8;
        this.camera.upperBetaLimit = Math.PI * 0.95;
        this.camera.lowerBetaLimit = Math.PI * 0.05;
        
        // Movement state
        this.keys = { w: false, a: false, s: false, d: false, space: false };
        this.isGrounded = false;
        this.height = 1.7; // player eye height
        this.width = 0.3;  // collision radius
        
        // Gravity
        this.gravity = -20;
        this.jumpForce = 8;
        
        // Rotation tracking for __state
        this.yaw = 0;
        this.pitch = 0;
    }
    
    update(dt, blocks) {
        const keyMap = this.keys;
        const speed = 5.0;
        
        // Get camera direction (horizontal only for movement)
        const forward = new BABYLON.Vector3(
            Math.cos(this.yaw), 0, Math.sin(this.yaw)
        ).normalize();
        const right = new BABYLON.Vector3(
            Math.cos(this.yaw - Math.PI / 2), 0, Math.sin(this.yaw - Math.PI / 2)
        ).normalize();
        
        // Calculate movement direction
        let moveDir = new BABYLON.Vector3(0, 0, 0);
        if (keyMap.w) moveDir = moveDir.add(forward.scale(speed * dt));
        if (keyMap.s) moveDir = moveDir.subtract(forward.scale(speed * dt));
        if (keyMap.a) moveDir = moveDir.subtract(right.scale(speed * dt));
        if (keyMap.d) moveDir = moveDir.add(right.scale(speed * dt));
        
        // Apply gravity
        this.velocity.y += this.gravity * dt;
        
        // Jumping
        if (keyMap.space && this.isGrounded) {
            this.velocity.y = this.jumpForce;
            this.isGrounded = false;
        }
        
        // Try X movement with collision
        const newX = this.position.x + moveDir.x;
        if (!this.checkCollision(newX, this.position.y, this.position.z, blocks)) {
            this.position.x = newX;
        }
        
        // Try Z movement with collision
        const newZ = this.position.z + moveDir.z;
        if (!this.checkCollision(this.position.x, this.position.y, newZ, blocks)) {
            this.position.z = newZ;
        }
        
        // Apply Y velocity
        const newY = this.position.y + this.velocity.y * dt;
        if (this.velocity.y < 0) {
            // Falling - check ground
            if (this.checkCollision(this.position.x, newY - this.height, this.position.z, blocks)) {
                this.position.y = Math.ceil(newY - this.height) + this.height;
                this.velocity.y = 0;
                this.isGrounded = true;
            } else {
                this.position.y = newY;
                this.isGrounded = false;
            }
        } else if (this.velocity.y > 0) {
            // Jumping up - check ceiling
            if (this.checkCollision(this.position.x, newY + 0.1, this.position.z, blocks)) {
                this.velocity.y = 0;
            } else {
                this.position.y = newY;
                this.isGrounded = false;
            }
        }
        
        // Keep player in bounds
        this.position.x = Math.max(0.5, Math.min(WORLD_SIZE - 0.5, this.position.x));
        this.position.z = Math.max(0.5, Math.min(WORLD_SIZE - 0.5, this.position.z));
        
        // Update camera
        this.camera.position = this.position;
        
        // Update camera target based on yaw/pitch so we can actually look around
        const lookDist = 10;
        const targetX = this.position.x + Math.cos(this.yaw) * Math.cos(this.pitch) * lookDist;
        const targetY = this.position.y + Math.sin(this.pitch) * lookDist;
        const targetZ = this.position.z + Math.sin(this.yaw) * Math.cos(this.pitch) * lookDist;
        this.camera.setTarget(new BABYLON.Vector3(targetX, targetY, targetZ));
    }
    
    checkCollision(x, y, z, blocks) {
        // Check feet and head area
        for (let dy = -1; dy <= 0; dy++) {
            const bx = Math.floor(x);
            const by = Math.floor(y + dy);
            const bz = Math.floor(z);
            
            // Check player width bounds
            for (let dx = -1; dx <= 1; dx++) {
                for (let dz = -1; dz <= 1; dz++) {
                    const cx = bx + dx;
                    const cz = bz + dz;
                    if (getBlock(blocks, cx, by, cz)) {
                        // AABB check
                        if (x + this.width > cx && x - this.width < cx + 1 &&
                            y + dy + this.height > by && y + dy < by + 1 &&
                            z + this.width > cz && z - this.width < cz + 1) {
                            return true;
                        }
                    }
                }
            }
        }
        return false;
    }
    
    getEyePosition() {
        return this.position.clone();
    }
    
    getLookDirection() {
        const forward = new BABYLON.Vector3(
            Math.cos(this.yaw) * Math.cos(this.pitch),
            Math.sin(this.pitch),
            Math.sin(this.yaw) * Math.cos(this.pitch)
        ).normalize();
        return forward;
    }
}
