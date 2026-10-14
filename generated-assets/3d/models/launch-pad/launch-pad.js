/**
 * Launch pad: an octagonal concrete platform with a flame trench, a four-post
 * launch mount, a lattice umbilical tower with two service arms that swing
 * away, red aviation beacons, and four floodlight poles whose heads glow. The
 * frame aims its own SpotLights from anchors.flood0..3. First built for
 * project-5zf8kym8 frame 02.
 *
 *   import { build } from '@assets/models/launch-pad/launch-pad.js';
 *   const pad = build();
 *   scene.add(pad.object);
 *   rocket.object.position.copy(pad.anchors.mount);
 *   pad.setArms(1);          // arms swung clear
 *   pad.setLights(1, 0.5);   // floods on, beacon at half
 */

import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { material, materials, partRegistry } from '@assets/_lib/kit.js';

export const meta = {
  "id": "launch-pad",
  "name": "Rocket launch pad with tower",
  "kind": "model",
  "version": 1,
  "description": "An octagonal concrete launch platform with a flame trench and four-post mount, a 52 m lattice umbilical tower with two swing-away service arms and red beacons, and four floodlight poles at night.",
  "tags": ["launch pad", "launchpad", "rocket", "tower", "gantry", "spaceport", "floodlight", "launch site", "platform", "space", "night", "isro"],
  "size": [1840, 2140, 1840],
  "parts": ["pad", "platform", "trench", "mount", "tower", "arm0", "arm1", "beacons", "floods"],
  "anchors": ["mount", "trenchExitA", "trenchExitB", "flood0", "flood1", "flood2", "flood3", "towerTop"],
  "params": {
    "rocketRadius": {"default": 2.3, "doc": "metres; where the arms reach and the mount posts stand"},
    "towerHeight": {"default": 52, "doc": "metres"},
    "materials": {"default": {}, "doc": "overrides by name: concrete, dark, steel, red, arm, lamp, beacon"}
  },
  "api": ["setArms(k 0..1 retracted)", "setLights(floods 0..1, beacon 0..1)"],
  "uses": []
};

const M = 40;

/** Box geometry placed at (x, y, z) metres with size (w, h, d) metres. */
function box(w, h, d, x, y, z, rotY = 0, rotZ = 0, rotX = 0) {
  const g = new THREE.BoxGeometry(w * M, h * M, d * M);
  if (rotX) g.rotateX(rotX);
  if (rotZ) g.rotateZ(rotZ);
  if (rotY) g.rotateY(rotY);
  g.translate(x * M, y * M, z * M);
  return g;
}

/** A thin beam between two points (metres). */
function beam(a, b, t) {
  const from = new THREE.Vector3(...a).multiplyScalar(M);
  const to = new THREE.Vector3(...b).multiplyScalar(M);
  const len = from.distanceTo(to);
  const g = new THREE.BoxGeometry(t * M, len, t * M);
  const dir = to.clone().sub(from).normalize();
  g.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir));
  g.translate((from.x + to.x) / 2, (from.y + to.y) / 2, (from.z + to.z) / 2);
  return g;
}

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const RR = opts.rocketRadius ?? 2.3;
  const TOWER_H = opts.towerHeight ?? 52;
  const PLATFORM = { r: 14, h: 1.6 };
  const MOUNT_H = 1.6;                      // mount ring above the platform
  const TOWER = { x: -(RR + 6.2), side: 3.2 };

  const mat = materials({
    concrete: (o) => material({ color: 0x55575c, metalness: 0, roughness: 0.92, ...o }),
    dark: (o) => material({ color: 0x0c0d10, metalness: 0, roughness: 1, ...o }),
    steel: (o) => material({ color: 0x6d7076, metalness: 0.75, roughness: 0.42, ...o }),
    red: (o) => material({ color: 0x8a2a22, metalness: 0.4, roughness: 0.55, ...o }),
    arm: (o) => material({ color: 0x9a9da3, metalness: 0.6, roughness: 0.45, ...o }),
    lamp: (o) => material({ color: 0x222222, emissive: 0xfff2d0, emissiveIntensity: 0, metalness: 0, roughness: 0.6, ...o }),
    beacon: (o) => material({ color: 0x330000, emissive: 0xff2a1a, emissiveIntensity: 0, metalness: 0, roughness: 0.5, ...o }),
  }, opts.materials);

  const pad = new THREE.Group();
  pad.name = 'pad';
  parts.pad = pad;

  // --- platform with the trench cut across it --------------------------------
  const oct = new THREE.Shape();
  for (let i = 0; i < 8; i += 1) {
    const a = Math.PI / 8 + (i / 8) * Math.PI * 2;
    const p = [Math.cos(a) * PLATFORM.r * M, Math.sin(a) * PLATFORM.r * M];
    if (i === 0) oct.moveTo(...p); else oct.lineTo(...p);
  }
  oct.closePath();
  const trenchW = 4.2;
  const hole = new THREE.Path();
  hole.moveTo(-trenchW / 2 * M, -(PLATFORM.r - 0.6) * M);
  hole.lineTo(trenchW / 2 * M, -(PLATFORM.r - 0.6) * M);
  hole.lineTo(trenchW / 2 * M, (PLATFORM.r - 0.6) * M);
  hole.lineTo(-trenchW / 2 * M, (PLATFORM.r - 0.6) * M);
  hole.closePath();
  oct.holes.push(hole);
  const slab = new THREE.ExtrudeGeometry(oct, { depth: PLATFORM.h * M, bevelEnabled: true, bevelThickness: 0.15 * M, bevelSize: 0.3 * M, bevelSegments: 2 });
  slab.rotateX(-Math.PI / 2);
  slab.translate(0, 0, 0);
  add(pad, new THREE.Mesh(slab, mat.concrete), 'platform', { framed: true });
  // Trench floor and walls, dark.
  const trench = add(pad, new THREE.Mesh(box(trenchW, 0.1, (PLATFORM.r - 0.6) * 2, 0, 0.05, 0), mat.dark), 'trench');
  trench.receiveShadow = true;

  // --- mount: four posts and a ring under the rocket --------------------------
  const mountGeos = [];
  for (let i = 0; i < 4; i += 1) {
    const a = Math.PI / 4 + (i / 4) * Math.PI * 2;
    const r = RR + 0.9;
    mountGeos.push(box(0.7, MOUNT_H, 0.7, Math.cos(a) * r, PLATFORM.h + MOUNT_H / 2, Math.sin(a) * r));
  }
  const ring = new THREE.TorusGeometry((RR + 0.9) * M, 0.25 * M, 8, 48);
  ring.rotateX(Math.PI / 2);
  ring.translate(0, (PLATFORM.h + MOUNT_H - 0.2) * M, 0);
  mountGeos.push(ring);
  add(pad, new THREE.Mesh(mergeGeometries(mountGeos), mat.steel), 'mount');

  // --- lattice tower ------------------------------------------------------------
  const s = TOWER.side / 2;
  const tx = TOWER.x;
  const corners = [[-s, -s], [s, -s], [s, s], [-s, s]];
  const base = PLATFORM.h;
  const towerGeos = [];
  for (const [cx, cz] of corners) towerGeos.push(box(0.36, TOWER_H, 0.36, tx + cx, base + TOWER_H / 2, cz));
  const LEVEL = 4;
  for (let y = 0; y <= TOWER_H; y += LEVEL) {
    for (let k = 0; k < 4; k += 1) {
      const [ax, az] = corners[k];
      const [bx, bz] = corners[(k + 1) % 4];
      towerGeos.push(beam([tx + ax, base + y, az], [tx + bx, base + y, bz], 0.2));
      if (y + LEVEL <= TOWER_H) {
        const flip = (y / LEVEL + k) % 2;
        towerGeos.push(beam([tx + (flip ? ax : bx), base + y, flip ? az : bz], [tx + (flip ? bx : ax), base + y + LEVEL, flip ? bz : az], 0.14));
      }
    }
  }
  // Mast and cap.
  towerGeos.push(box(TOWER.side + 0.6, 0.5, TOWER.side + 0.6, tx, base + TOWER_H + 0.25, 0));
  towerGeos.push(box(0.18, 9, 0.18, tx, base + TOWER_H + 4.8, 0));
  add(pad, new THREE.Mesh(mergeGeometries(towerGeos), mat.red), 'tower', { framed: true });

  // --- service arms: hinged on the tower face, reaching to the rocket --------
  const arms = [];
  for (const [i, y] of [[0, 30], [1, 41]]) {
    const pivot = add(pad, new THREE.Group(), `arm${i}`, { shadow: null });
    pivot.position.set((tx + s) * M, (base + y) * M, 0);
    const reach = -tx - s - RR - 0.15;
    const geo = mergeGeometries([
      box(reach, 0.25, 1.6, reach / 2, 0, 0),
      box(reach, 0.25, 1.6, reach / 2, 1.8, 0),
      ...Array.from({ length: 5 }, (_, j) => box(0.12, 1.8, 0.12, (j + 0.5) * reach / 5, 0.9, 0.75)),
      ...Array.from({ length: 5 }, (_, j) => box(0.12, 1.8, 0.12, (j + 0.5) * reach / 5, 0.9, -0.75)),
    ]);
    const arm = new THREE.Mesh(geo, mat.arm);
    arm.castShadow = true;
    arm.receiveShadow = true;
    pivot.add(arm);
    arms.push(pivot);
  }

  // --- beacons -----------------------------------------------------------------
  const beacons = add(pad, new THREE.Group(), 'beacons', { shadow: false });
  for (const [bx, by, bz] of [[tx, base + TOWER_H + 9.4, 0], [tx - s, base + TOWER_H * 0.6, -s], [tx + s, base + TOWER_H * 0.6, s]]) {
    const b = new THREE.Mesh(new THREE.SphereGeometry(0.32 * M, 12, 8), mat.beacon);
    b.position.set(bx * M, by * M, bz * M);
    beacons.add(b);
  }

  // --- floodlight poles ---------------------------------------------------------
  const floods = add(pad, new THREE.Group(), 'floods', { shadow: null });
  const floodAnchors = {};
  const POLE_R = 24;
  const POLE_H = 20;
  [40, 140, 220, 320].forEach((deg, i) => {
    const a = THREE.MathUtils.degToRad(deg);
    const x = Math.cos(a) * POLE_R;
    const z = Math.sin(a) * POLE_R;
    const pole = new THREE.Mesh(box(0.5, POLE_H, 0.5, x, POLE_H / 2, z), mat.steel);
    pole.castShadow = true;
    floods.add(pole);
    // Head: a frame of lamps tilted toward the pad centre.
    const head = new THREE.Group();
    head.position.set(x * M, (POLE_H + 0.6) * M, z * M);
    head.lookAt(0, (PLATFORM.h + 18) * M, 0);
    const frame = new THREE.Mesh(new THREE.BoxGeometry(3.2 * M, 1.6 * M, 0.3 * M), mat.steel);
    head.add(frame);
    for (let r = 0; r < 2; r += 1) {
      for (let c = 0; c < 4; c += 1) {
        const lamp = new THREE.Mesh(new THREE.BoxGeometry(0.62 * M, 0.58 * M, 0.12 * M), mat.lamp);
        lamp.position.set((c - 1.5) * 0.74 * M, (r - 0.5) * 0.72 * M, 0.2 * M);
        head.add(lamp);
      }
    }
    floods.add(head);
    floodAnchors[`flood${i}`] = new THREE.Vector3(x * M, (POLE_H + 0.6) * M, z * M);
  });

  pad.traverse((o) => {
    if (o.isMesh && o.material !== mat.beacon && o.material !== mat.lamp) {
      o.castShadow = o.castShadow || o.name === 'tower' || o.name === 'mount';
      o.receiveShadow = true;
    }
  });

  function setArms(k) {
    const swing = THREE.MathUtils.degToRad(72) * Math.max(0, Math.min(1, k));
    arms.forEach((arm, i) => { arm.rotation.y = swing * (i ? 1 : 1.08); });
  }

  function setLights(floodK = 1, beaconK = 1) {
    mat.lamp.emissiveIntensity = 1.0 * floodK;
    mat.beacon.emissiveIntensity = 1.0 * beaconK;
  }

  setArms(0);
  setLights(0, 0);

  return {
    object: pad,
    parts,
    framed,
    anchors: {
      mount: new THREE.Vector3(0, (PLATFORM.h + MOUNT_H) * M, 0),
      trenchExitA: new THREE.Vector3(0, 0.6 * M, (PLATFORM.r - 0.6) * M),
      trenchExitB: new THREE.Vector3(0, 0.6 * M, -(PLATFORM.r - 0.6) * M),
      towerTop: new THREE.Vector3(tx * M, (base + TOWER_H + 9.4) * M, 0),
      ...floodAnchors,
    },
    materials: mat,
    setArms,
    setLights,
    dims: { platformRadius: PLATFORM.r * M, platformHeight: PLATFORM.h * M, towerHeight: TOWER_H * M, towerX: tx * M },
  };
}
