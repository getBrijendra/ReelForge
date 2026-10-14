/**
 * Hard-shell spinner suitcase: a rounded polycarbonate shell with raised ribs
 * front and back, a dark zip seam around it, a telescoping handle, a top carry
 * handle, a blank luggage tag and four spinner wheels. Stands on its wheels,
 * base on y = 0, front (ribbed face) to +z. First built for project-whv83cfv
 * frame 01.
 *
 *   import { build } from '@assets/models/suitcase/suitcase.js';
 *   const bag = build({ color: '#b4522a' });
 *   bag.setHandle(1);                    // pull the telescoping handle out
 */

import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { material, materials, partRegistry } from '@assets/_lib/kit.js';

export const meta = {
  "id": "suitcase",
  "name": "Hard-shell spinner suitcase",
  "kind": "model",
  "version": 1,
  "description": "Rounded hard-shell cabin suitcase with raised ribs, zip seam, telescoping handle, top carry handle, blank luggage tag and four spinner wheels; setHandle() extends the handle.",
  "tags": ["suitcase", "luggage", "bag", "travel", "airport", "trip", "packing", "baggage", "holiday", "journey", "visa", "flight"],
  "size": [17.0, 26.0, 10.6],
  "parts": ["suitcase", "shell", "ribs", "seam", "handle", "carry", "tag", "wheels"],
  "anchors": ["top", "front", "base"],
  "params": {
    "color": {"default": "#b4522a", "doc": "shell colour (keep albedo <= 0.55)"},
    "tagColor": {"default": "#2f6f6a", "doc": "luggage tag colour"},
    "width": {"default": 17, "doc": "shell width (x)"},
    "height": {"default": 26, "doc": "overall height including the wheels"},
    "depth": {"default": 10, "doc": "shell depth (z)"},
    "materials": {"default": {}, "doc": "overrides by name: shell, trim, metal, rubber, tag"}
  },
  "api": ["setHandle(k 0..1)"],
  "uses": []
};

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const W = opts.width ?? 17;
  const HT = opts.height ?? 26;
  const D = opts.depth ?? 10;
  const WHEEL_H = 2.3;
  const H = HT - WHEEL_H;              // shell height
  const R = Math.min(1.6, W * 0.1);

  const mat = materials({
    shell: (o) => material({ color: new THREE.Color(opts.color ?? '#b4522a'), metalness: 0.1, roughness: 0.34, ...o }, { physical: true }),
    trim: (o) => material({ color: 0x24252a, metalness: 0.1, roughness: 0.6, ...o }),
    metal: (o) => material({ color: 0x9aa0a8, metalness: 0.85, roughness: 0.3, ...o }),
    rubber: (o) => material({ color: 0x18181b, metalness: 0.0, roughness: 0.75, ...o }),
    tag: (o) => material({ color: new THREE.Color(opts.tagColor ?? '#2f6f6a'), metalness: 0.0, roughness: 0.55, ...o }),
  }, opts.materials);
  if (mat.shell.isMeshPhysicalMaterial) {
    mat.shell.clearcoat = 0.6;
    mat.shell.clearcoatRoughness = 0.25;
  }

  const bag = new THREE.Group();
  bag.name = 'suitcase';
  parts.suitcase = bag;
  const cy = WHEEL_H + H / 2;

  add(bag, new THREE.Mesh(new RoundedBoxGeometry(W, H, D, 5, R), mat.shell), 'shell', { framed: true }).position.y = cy;

  // Raised ribs, front and back, running top to bottom.
  const ribs = new THREE.Group();
  add(bag, ribs, 'ribs');
  const RIBS = 4;
  for (const face of [1, -1]) {
    for (let i = 0; i < RIBS; i += 1) {
      const x = (i - (RIBS - 1) / 2) * (W * 0.19);
      const rib = new THREE.Mesh(new RoundedBoxGeometry(1.3, H - 3.2, 0.9, 3, 0.4), mat.shell);
      rib.position.set(x, cy, face * (D / 2 - 0.15));
      rib.castShadow = true;
      rib.receiveShadow = true;
      ribs.add(rib);
    }
  }

  // Zip seam: a thin dark band around the sides and top, a little back of centre.
  const seam = new THREE.Mesh(new RoundedBoxGeometry(W + 0.24, H + 0.24, 0.55, 4, 0.12 + R * 0.9), mat.trim);
  seam.position.set(0, cy, -D * 0.12);
  add(bag, seam, 'seam');

  // Telescoping handle at the back of the top: housing + two rods + grip.
  const handle = new THREE.Group();
  add(bag, handle, 'handle', { shadow: null });
  const housing = new THREE.Mesh(new RoundedBoxGeometry(W * 0.62, 0.7, 2.2, 2, 0.3), mat.trim);
  housing.position.set(0, WHEEL_H + H + 0.2, -D / 2 + 1.8);
  add(bag, housing, 'handleHousing');
  const ROD_X = W * 0.26;
  const rodLen = H * 0.72;
  const slide = new THREE.Group();
  slide.position.set(0, WHEEL_H + H, -D / 2 + 1.8);
  handle.add(slide);
  for (const sx of [-ROD_X, ROD_X]) {
    const rod = new THREE.Mesh(new THREE.CylinderGeometry(0.36, 0.36, rodLen, 12), mat.metal);
    rod.position.set(sx, 0.9 - rodLen / 2, 0);
    slide.add(rod);
  }
  const grip = new THREE.Mesh(new RoundedBoxGeometry(ROD_X * 2 + 1.6, 1.2, 1.8, 3, 0.5), mat.trim);
  grip.position.y = 1.2;
  slide.add(grip);
  handle.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });

  // Top carry handle.
  const carry = new THREE.Mesh(new THREE.TorusGeometry(2.4, 0.42, 10, 24, Math.PI), mat.trim);
  carry.position.set(0, WHEEL_H + H + 0.05, D * 0.12);
  carry.scale.set(1, 0.7, 1);
  add(bag, carry, 'carry');

  // Blank luggage tag on a loop from the carry handle, hanging down the front.
  const tag = new THREE.Group();
  tag.position.set(1.6, WHEEL_H + H + 0.9, D * 0.12);
  add(bag, tag, 'tag', { shadow: null });
  const loop = new THREE.Mesh(new THREE.TorusGeometry(0.7, 0.12, 6, 16), mat.trim);
  tag.add(loop);
  const card = new THREE.Mesh(new RoundedBoxGeometry(2.6, 3.6, 0.3, 2, 0.25), mat.tag);
  card.position.set(0.6, -2.0, D / 2 - D * 0.12 + 0.55);
  card.rotation.z = -0.12;
  tag.add(card);
  const strap = new THREE.Mesh(new THREE.BoxGeometry(0.35, 1.2, D / 2 - D * 0.12 + 0.5), mat.trim);
  strap.position.set(0.3, -0.35, (D / 2 - D * 0.12 + 0.5) / 2);
  tag.add(strap);
  tag.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });

  // Four spinner wheels: a housing and a small twin wheel under each corner.
  const wheels = new THREE.Group();
  add(bag, wheels, 'wheels');
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      const x = sx * (W / 2 - 1.7);
      const z = sz * (D / 2 - 1.6);
      const cap = new THREE.Mesh(new RoundedBoxGeometry(2.4, 1.0, 2.4, 2, 0.35), mat.trim);
      cap.position.set(x, WHEEL_H + 0.1, z);
      wheels.add(cap);
      const wheelGeo = new THREE.CylinderGeometry(0.85, 0.85, 1.3, 16);
      wheelGeo.rotateZ(Math.PI / 2);
      const wheel = new THREE.Mesh(wheelGeo, mat.rubber);
      wheel.position.set(x, 0.85, z + sz * 0.2);
      wheels.add(wheel);
    }
  }
  wheels.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });

  function setHandle(k) {
    slide.position.y = WHEEL_H + H + THREE.MathUtils.clamp(k, 0, 1) * rodLen * 0.8;
  }

  return {
    object: bag,
    parts,
    framed,
    anchors: {
      top: new THREE.Vector3(0, HT, 0),
      front: new THREE.Vector3(0, cy, D / 2),
      base: new THREE.Vector3(0, 0, 0),
    },
    materials: mat,
    setHandle,
    dims: { width: W, height: HT, depth: D, shellHeight: H, wheelHeight: WHEEL_H },
  };
}
