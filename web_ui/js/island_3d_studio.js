/**
 * DRDO Wi-Fi Fencing - 3D Island Perimeter Studio & RF Simulation Viewer.
 * Built with Three.js WebGL for real-time 3D terrain modeling,
 * perimeter node placement, 3D Fresnel zone ellipsoid rendering, and intruder simulation.
 */

class Island3DStudio {
  constructor(containerId) {
    this.container = document.getElementById(containerId);
    if (!this.container) {
      console.error(`[Island3DStudio] Container #${containerId} not found.`);
      return;
    }

    this.scene = null;
    this.camera = null;
    this.renderer = null;
    this.controls = null;

    // 3D Meshes
    this.islandMesh = null;
    this.waterMesh = null;
    this.fresnelEllipsoid = null;
    this.txTower = null;
    this.rxTower = null;
    this.intruderMesh = null;
    this.intruderTrail = null;
    this.rainParticles = null;
    this.radarDish = null;

    // Parameters
    this.islandRadius = 50.0;
    this.terrainElevation = 8.0;
    this.frequencyGhz = 2.437;
    this.txPos = new THREE.Vector3(-16, 0, 1.8);
    this.rxPos = new THREE.Vector3(16, 0, 1.8);
    this.currentState = "IDLE";
    this.visionMode = "standard"; // "standard", "night", "thermal"

    // Animation & Trail
    this.trailPoints = [];
    this.maxTrailPoints = 80;
    this.clock = new THREE.Clock();

    this.init();
  }

  init() {
    // 1. Scene & Camera
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x060d17);
    this.scene.fog = new THREE.FogExp2(0x060d17, 0.008);

    const width = this.container.clientWidth || 800;
    const height = this.container.clientHeight || 500;
    this.camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 1000);
    this.camera.position.set(0, 45, 65);

    // 2. WebGL Renderer
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setSize(width, height);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.container.appendChild(this.renderer.domElement);

    // 3. Orbit Controls
    if (window.THREE && window.THREE.OrbitControls) {
      this.controls = new THREE.OrbitControls(this.camera, this.renderer.domElement);
      this.controls.enableDamping = true;
      this.controls.dampingFactor = 0.05;
      this.controls.maxPolarAngle = Math.PI / 2 - 0.05; // Do not go under ground
      this.controls.minDistance = 15;
      this.controls.maxDistance = 200;
      this.controls.target.set(0, 0, 0);
    }

    // 4. Lighting
    this.setupLighting();

    // 5. Build Environment
    this.buildOcean();
    this.buildIslandTerrain();
    this.buildBaseStructures();
    this.buildPerimeterNodes();
    this.buildFresnelEllipsoid();
    this.buildIntruderAvatar();
    this.buildWeatherParticles();

    // 6. Window Resize Listener
    window.addEventListener("resize", () => this.onWindowResize());

    // 7. Start Animation Loop
    this.animate();
  }

  setupLighting() {
    const ambientLight = new THREE.HemisphereLight(0x4488bb, 0x08111e, 0.7);
    this.scene.add(ambientLight);

    const sunLight = new THREE.DirectionalLight(0xddeeff, 1.2);
    sunLight.position.set(40, 60, 30);
    sunLight.castShadow = true;
    sunLight.shadow.mapSize.width = 1024;
    sunLight.shadow.mapSize.height = 1024;
    sunLight.shadow.camera.near = 10;
    sunLight.shadow.camera.far = 150;
    const d = 50;
    sunLight.shadow.camera.left = -d;
    sunLight.shadow.camera.right = d;
    sunLight.shadow.camera.top = d;
    sunLight.shadow.camera.bottom = -d;
    this.scene.add(sunLight);
  }

  buildOcean() {
    const waterGeo = new THREE.PlaneGeometry(400, 400, 64, 64);
    const waterMat = new THREE.MeshStandardMaterial({
      color: 0x072844,
      roughness: 0.1,
      metalness: 0.8,
      transparent: true,
      opacity: 0.88,
    });
    this.waterMesh = new THREE.Mesh(waterGeo, waterMat);
    this.waterMesh.rotation.x = -Math.PI / 2;
    this.waterMesh.position.y = -0.2;
    this.waterMesh.receiveShadow = true;
    this.scene.add(this.waterMesh);
  }

  buildIslandTerrain() {
    if (this.islandMesh) {
      this.scene.remove(this.islandMesh);
    }

    const segments = 96;
    const geometry = new THREE.PlaneGeometry(this.islandRadius * 2, this.islandRadius * 2, segments, segments);
    const pos = geometry.attributes.position;

    // Procedural Elevation Heightmap
    for (let i = 0; i < pos.count; i++) {
      const x = pos.getX(i);
      const y = pos.getY(i);
      const r = Math.sqrt(x * x + y * y);
      const maxR = this.islandRadius * 0.85;

      if (r < maxR) {
        // Smooth island elevation curve
        const normR = r / maxR;
        const elevation = (1.0 - Math.pow(normR, 1.8)) * this.terrainElevation;
        // Natural hill ripples
        const ripple = Math.sin(x * 0.15) * Math.cos(y * 0.15) * 1.2;
        pos.setZ(i, Math.max(0, elevation + ripple));
      } else {
        pos.setZ(i, -0.4);
      }
    }
    geometry.computeVertexNormals();

    const material = new THREE.MeshStandardMaterial({
      color: 0x1a4332, // Tactical forest green
      roughness: 0.85,
      metalness: 0.1,
      flatShading: true,
    });

    this.islandMesh = new THREE.Mesh(geometry, material);
    this.islandMesh.rotation.x = -Math.PI / 2;
    this.islandMesh.position.y = 0;
    this.islandMesh.receiveShadow = true;
    this.islandMesh.castShadow = true;
    this.scene.add(this.islandMesh);

    // Sandy Shoreline Ring
    const shoreGeo = new THREE.RingGeometry(this.islandRadius * 0.75, this.islandRadius * 0.9, 48);
    const shoreMat = new THREE.MeshStandardMaterial({
      color: 0x98855e,
      roughness: 0.9,
      side: THREE.DoubleSide,
    });
    const shoreMesh = new THREE.Mesh(shoreGeo, shoreMat);
    shoreMesh.rotation.x = -Math.PI / 2;
    shoreMesh.position.y = 0.05;
    this.scene.add(shoreMesh);
  }

  buildBaseStructures() {
    // 1. DRDO Command HQ
    const hqGeo = new THREE.BoxGeometry(8, 4, 6);
    const hqMat = new THREE.MeshStandardMaterial({ color: 0x3a4856, roughness: 0.5, metalness: 0.4 });
    const hq = new THREE.Mesh(hqGeo, hqMat);
    hq.position.set(0, 2 + this.terrainElevation * 0.7, -10);
    hq.castShadow = true;
    hq.receiveShadow = true;
    this.scene.add(hq);

    // HQ Radar Dome
    const domeGeo = new THREE.SphereGeometry(1.8, 16, 16, 0, Math.PI * 2, 0, Math.PI / 2);
    const domeMat = new THREE.MeshStandardMaterial({ color: 0xd0d8e0, roughness: 0.2 });
    const dome = new THREE.Mesh(domeGeo, domeMat);
    dome.position.set(0, 4 + this.terrainElevation * 0.7, -10);
    this.scene.add(dome);

    // Rotating Radar Dish on HQ
    const dishGeo = new THREE.CylinderGeometry(1.2, 0.2, 0.3, 16);
    const dishMat = new THREE.MeshStandardMaterial({ color: 0x00f0ff, metalness: 0.8 });
    this.radarDish = new THREE.Mesh(dishGeo, dishMat);
    this.radarDish.position.set(0, 5.5 + this.terrainElevation * 0.7, -10);
    this.radarDish.rotation.x = Math.PI / 4;
    this.scene.add(this.radarDish);

    // 2. Helipad
    const padGeo = new THREE.CircleGeometry(4, 32);
    const padMat = new THREE.MeshBasicMaterial({ color: 0x222a35, side: THREE.DoubleSide });
    const pad = new THREE.Mesh(padGeo, padMat);
    pad.rotation.x = -Math.PI / 2;
    pad.position.set(15, 0.1 + this.terrainElevation * 0.3, -8);
    this.scene.add(pad);

    // Helipad Yellow Ring & 'H'
    const ringGeo = new THREE.RingGeometry(3.5, 3.8, 32);
    const ringMat = new THREE.MeshBasicMaterial({ color: 0xffcc00, side: THREE.DoubleSide });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = -Math.PI / 2;
    ring.position.set(15, 0.12 + this.terrainElevation * 0.3, -8);
    this.scene.add(ring);
  }

  buildPerimeterNodes() {
    // Helper to create 3D Antenna Tower
    const createTower = (color, labelText) => {
      const group = new THREE.Group();

      // Base Pole
      const poleGeo = new THREE.CylinderGeometry(0.15, 0.25, 4, 8);
      const poleMat = new THREE.MeshStandardMaterial({ color: 0x4a5568, metalness: 0.8 });
      const pole = new THREE.Mesh(poleGeo, poleMat);
      pole.position.y = 2;
      pole.castShadow = true;
      group.add(pole);

      // Antenna Dish / Horn
      const hornGeo = new THREE.ConeGeometry(0.6, 1.0, 16);
      const hornMat = new THREE.MeshStandardMaterial({ color: color, metalness: 0.6, roughness: 0.2 });
      const horn = new THREE.Mesh(hornGeo, hornMat);
      horn.position.y = 4;
      horn.rotation.z = -Math.PI / 2;
      group.add(horn);

      // Glowing Beacon Tip
      const tipGeo = new THREE.SphereGeometry(0.25, 12, 12);
      const tipMat = new THREE.MeshBasicMaterial({ color: color });
      const tip = new THREE.Mesh(tipGeo, tipMat);
      tip.position.y = 4.6;
      group.add(tip);

      return group;
    };

    // TX Tower (Blue)
    this.txTower = createTower(0x00f0ff, "TX-01");
    this.txTower.position.copy(this.txPos);
    this.scene.add(this.txTower);

    // RX Tower (Cyan/Green)
    this.rxTower = createTower(0x00ff88, "RX-01");
    this.rxTower.position.copy(this.rxPos);
    this.scene.add(this.rxTower);

    // Baseline Line-of-Sight Laser
    const lineMat = new THREE.LineDashedMaterial({
      color: 0x00f0ff,
      dashSize: 0.8,
      gapSize: 0.4,
      transparent: true,
      opacity: 0.6,
    });
    const lineGeo = new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(this.txPos.x, this.txPos.y + 4, this.txPos.z),
      new THREE.Vector3(this.rxPos.x, this.rxPos.y + 4, this.rxPos.z),
    ]);
    const line = new THREE.Line(lineGeo, lineMat);
    line.computeLineDistances();
    this.scene.add(line);
  }

  buildFresnelEllipsoid() {
    if (this.fresnelEllipsoid) {
      this.scene.remove(this.fresnelEllipsoid);
    }

    const dist = this.txPos.distanceTo(this.rxPos);
    const wavelength = 3e8 / (this.frequencyGhz * 1e9);
    const r1 = 0.5 * Math.sqrt(wavelength * dist); // Fresnel zone radius

    // Create 3D Ellipsoid
    const geometry = new THREE.SphereGeometry(1, 32, 24);
    geometry.scale(dist / 2, r1 * 1.5, r1 * 1.5);

    this.fresnelMaterial = new THREE.MeshStandardMaterial({
      color: 0x00ff88,
      transparent: true,
      opacity: 0.28,
      roughness: 0.1,
      metalness: 0.1,
      side: THREE.DoubleSide,
      wireframe: false,
    });

    this.fresnelEllipsoid = new THREE.Mesh(geometry, this.fresnelMaterial);

    // Position at midpoint between TX and RX
    const midPoint = new THREE.Vector3().addVectors(this.txPos, this.rxPos).multiplyScalar(0.5);
    midPoint.y += 4; // Antenna elevation
    this.fresnelEllipsoid.position.copy(midPoint);

    // Orient along TX-RX vector
    const dir = new THREE.Vector3().subVectors(this.rxPos, this.txPos).normalize();
    this.fresnelEllipsoid.quaternion.setFromUnitVectors(new THREE.Vector3(1, 0, 0), dir);

    this.scene.add(this.fresnelEllipsoid);
  }

  buildIntruderAvatar() {
    this.intruderMesh = new THREE.Group();

    // Intruder Human Capsule / Torso
    const bodyGeo = new THREE.CapsuleGeometry(0.35, 1.2, 8, 16);
    const bodyMat = new THREE.MeshStandardMaterial({ color: 0xff2244, roughness: 0.3 });
    const body = new THREE.Mesh(bodyGeo, bodyMat);
    body.position.y = 1.0;
    body.castShadow = true;
    this.intruderMesh.add(body);

    // Red Pulsing Marker Ring
    const markerGeo = new THREE.RingGeometry(0.6, 0.8, 24);
    const markerMat = new THREE.MeshBasicMaterial({ color: 0xff2244, side: THREE.DoubleSide });
    this.intruderMarker = new THREE.Mesh(markerGeo, markerMat);
    this.intruderMarker.rotation.x = -Math.PI / 2;
    this.intruderMarker.position.y = 0.05;
    this.intruderMesh.add(this.intruderMarker);

    this.intruderMesh.position.set(0, 0, -6);
    this.intruderMesh.visible = false;
    this.scene.add(this.intruderMesh);

    // Motion Trail Geometry
    const trailGeo = new THREE.BufferGeometry();
    const trailMat = new THREE.LineBasicMaterial({ color: 0xff4466, transparent: true, opacity: 0.7 });
    this.intruderTrail = new THREE.Line(trailGeo, trailMat);
    this.scene.add(this.intruderTrail);
  }

  buildWeatherParticles() {
    const count = 800;
    const geometry = new THREE.BufferGeometry();
    const positions = new Float32Array(count * 3);

    for (let i = 0; i < count * 3; i += 3) {
      positions[i] = (Math.random() - 0.5) * 120;
      positions[i + 1] = Math.random() * 50;
      positions[i + 2] = (Math.random() - 0.5) * 120;
    }

    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    const material = new THREE.PointsMaterial({
      color: 0x88ccff,
      size: 0.25,
      transparent: true,
      opacity: 0.6,
    });

    this.rainParticles = new THREE.Points(geometry, material);
    this.rainParticles.visible = false;
    this.scene.add(this.rainParticles);
  }

  updateFromTelemetry(telemetry) {
    if (!telemetry) return;

    // Update Fresnel Zone Color & Pulse State
    this.currentState = telemetry.state;
    if (this.fresnelMaterial) {
      if (this.currentState === "BREACH_CONFIRMED") {
        this.fresnelMaterial.color.setHex(0xff2244); // Bright Tactical Red
        this.fresnelMaterial.opacity = 0.55 + Math.sin(Date.now() * 0.015) * 0.25;
      } else if (this.currentState === "PERTURBATION") {
        this.fresnelMaterial.color.setHex(0xffcc00); // Yellow Alert
        this.fresnelMaterial.opacity = 0.40;
      } else {
        this.fresnelMaterial.color.setHex(0x00ff88); // Safe Green
        this.fresnelMaterial.opacity = 0.22;
      }
    }

    // Update 3D Intruder Position
    if (telemetry.island && telemetry.island.intruder) {
      const intData = telemetry.island.intruder;
      if (intData.is_active) {
        this.intruderMesh.visible = true;
        // Smoothly interpolate position
        this.intruderMesh.position.x = intData.x;
        this.intruderMesh.position.z = intData.y; // Map 2D Y to 3D Z
        this.intruderMesh.position.y = intData.z || 0.0;

        // Record Motion Trail
        this.trailPoints.push(new THREE.Vector3(intData.x, 0.1, intData.y));
        if (this.trailPoints.length > this.maxTrailPoints) {
          this.trailPoints.shift();
        }
        this.intruderTrail.geometry.setFromPoints(this.trailPoints);
      } else {
        this.intruderMesh.visible = false;
        this.trailPoints = [];
        this.intruderTrail.geometry.setFromPoints([]);
      }
    }
  }

  setFrequencyGhz(freq) {
    this.frequencyGhz = freq;
    this.buildFresnelEllipsoid();
  }

  setWeather(fogDensity, rainIntensity) {
    if (this.scene.fog) {
      this.scene.fog.density = 0.005 + fogDensity * 0.025;
    }
    if (this.rainParticles) {
      this.rainParticles.visible = rainIntensity > 0.05;
    }
  }

  setVisionMode(mode) {
    this.visionMode = mode;
    if (mode === "night") {
      this.scene.background = new THREE.Color(0x02050b);
      if (this.islandMesh) this.islandMesh.material.color.setHex(0x0b1f17);
    } else if (mode === "thermal") {
      this.scene.background = new THREE.Color(0x040008);
      if (this.islandMesh) this.islandMesh.material.color.setHex(0x440066);
    } else {
      this.scene.background = new THREE.Color(0x060d17);
      if (this.islandMesh) this.islandMesh.material.color.setHex(0x1a4332);
    }
  }

  onWindowResize() {
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height);
  }

  animate() {
    requestAnimationFrame(() => this.animate());

    const delta = this.clock.getDelta();
    const elapsedTime = this.clock.getElapsedTime();

    // 1. Controls Update
    if (this.controls) this.controls.update();

    // 2. Water Waves Animation
    if (this.waterMesh && this.waterMesh.geometry.attributes.position) {
      const pos = this.waterMesh.geometry.attributes.position;
      for (let i = 0; i < pos.count; i++) {
        const u = pos.getX(i);
        const v = pos.getY(i);
        const z = Math.sin(u * 0.1 + elapsedTime * 1.5) * Math.cos(v * 0.1 + elapsedTime * 1.5) * 0.15;
        pos.setZ(i, z);
      }
      this.waterMesh.geometry.attributes.position.needsUpdate = true;
    }

    // 3. Rotate Radar Dish
    if (this.radarDish) {
      this.radarDish.rotation.y += delta * 1.5;
    }

    // 4. Animate Rain Particles
    if (this.rainParticles && this.rainParticles.visible) {
      const p = this.rainParticles.geometry.attributes.position;
      for (let i = 1; i < p.count * 3; i += 3) {
        p.array[i] -= delta * 35.0;
        if (p.array[i] < 0) p.array[i] = 45.0;
      }
      p.needsUpdate = true;
    }

    // 5. Intruder Marker Pulse
    if (this.intruderMarker && this.intruderMesh.visible) {
      const scale = 1.0 + Math.sin(elapsedTime * 6.0) * 0.25;
      this.intruderMarker.scale.set(scale, scale, scale);
    }

    // Render Scene
    this.renderer.render(this.scene, this.camera);
  }
}

// Export instance
window.Island3DStudio = Island3DStudio;
