/**
 * Display plinth: a low round stone pedestal (stepped base, slightly tapered
 * drum, overhanging cap) with an inset light ring in its top, for floating a
 * hero object above. setGlow() drives the ring. First built for
 * project-nhbe5dnh frame 01.
 *
 *   import { build } from '@assets/models/display-plinth/display-plinth.js';
 *   const plinth = build({ radius: 5.6, height: 5.2 });
 *   scene.add(plinth.object);
 *   hero.position.copy(plinth.anchors.top).add(new THREE.Vector3(0, 2, 0));
 *   plinth.setGlow(0.8);
 */

import * as THREE from 'three';
import { material, materials, partRegistry } from '@assets/_lib/kit.js';

export const meta = {
  "id": "display-plinth",
  "name": "Display plinth with light ring",
  "kind": "model",
  "version": 1,
  "description": "A low round stone pedestal with a stepped base, tapered drum and overhanging cap, and an inset emissive light ring on top; a stage for floating or presenting a hero object.",
  "tags": ["pedestal", "plinth", "stand", "display", "podium", "stage", "showcase", "museum", "base", "platform", "product", "hero"],
  "size": [12.3, 5.2, 12.3],
  "parts": ["plinth", "base", "drum", "cap", "ring", "band"],
  "anchors": ["top"],
  "params": {
    "radius": {"default": 5.6, "doc": "cap radius; the base steps out 10 % wider"},
    "height": {"default": 5.2, "doc": "total height, top surface at this y"},
    "glowColor": {"default": "#ffcf8a", "doc": "light ring colour"},
    "materials": {"default": {}, "doc": "overrides by name: stone, trim, glow"}
  },
  "api": ["setGlow(k 0..1)"],
  "uses": []
};

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const R = opts.radius ?? 5.6;
  const H = opts.height ?? 5.2;
  const glowColor = new THREE.Color(opts.glowColor ?? '#ffcf8a');

  const mat = materials({
    stone: (o) => material({ color: 0x3a3d46, metalness: 0.05, roughness: 0.62, ...o }),
    trim: (o) => material({ color: 0x8a6a43, metalness: 0.7, roughness: 0.38, ...o }),
    glow: (o) => material({ color: 0x2a2520, emissive: glowColor, emissiveIntensity: 0, metalness: 0, roughness: 0.5, ...o }),
  }, opts.materials);

  const plinth = new THREE.Group();
  plinth.name = 'plinth';
  parts.plinth = plinth;

  const baseH = H * 0.12;
  const capH = H * 0.11;
  const bevel = 0.12;
  // Stepped base.
  const baseProfile = [
    [0.001, 0], [R * 1.1 - bevel, 0], [R * 1.1, bevel], [R * 1.1, baseH - bevel], [R * 1.1 - bevel, baseH],
    [R * 0.96, baseH], [0.001, baseH],
  ].map(([x, y]) => new THREE.Vector2(x, y));
  add(plinth, new THREE.Mesh(new THREE.LatheGeometry(baseProfile, 72), mat.stone), 'base', { framed: true });

  // Drum, gently tapered with a soft waist.
  const drumTop = H - capH;
  const drumProfile = [];
  for (let i = 0; i <= 8; i += 1) {
    const t = i / 8;
    const r = R * (0.9 - 0.05 * t) - 0.12 * Math.sin(t * Math.PI);
    drumProfile.push(new THREE.Vector2(r, baseH + (drumTop - baseH) * t));
  }
  drumProfile.unshift(new THREE.Vector2(0.001, baseH));
  drumProfile.push(new THREE.Vector2(0.001, drumTop));
  add(plinth, new THREE.Mesh(new THREE.LatheGeometry(drumProfile, 72), mat.stone), 'drum', { framed: true });

  // Brass band just under the cap.
  const band = add(plinth, new THREE.Mesh(new THREE.TorusGeometry(R * 0.855, 0.07, 10, 96), mat.trim), 'band');
  band.rotation.x = Math.PI / 2;
  band.position.y = drumTop - 0.12;

  // Cap: overhanging disc with a rounded edge and a shallow recess for the ring.
  const ringR = R * 0.78;
  const capProfile = [
    [0.001, drumTop], [R - bevel, drumTop], [R, drumTop + bevel], [R, H - bevel], [R - bevel, H],
    [ringR + 0.32, H], [ringR + 0.26, H - 0.08], [ringR - 0.26, H - 0.08], [ringR - 0.32, H], [0.001, H],
  ].map(([x, y]) => new THREE.Vector2(x, y));
  add(plinth, new THREE.Mesh(new THREE.LatheGeometry(capProfile, 96), mat.stone), 'cap', { framed: true });

  // The light ring sits in the recess.
  const ring = add(plinth, new THREE.Mesh(new THREE.TorusGeometry(ringR, 0.16, 10, 128), mat.glow), 'ring', { shadow: false });
  ring.rotation.x = Math.PI / 2;
  ring.position.y = H - 0.1;
  ring.scale.z = 0.5;                    // flattened into the recess

  function setGlow(k) {
    mat.glow.emissiveIntensity = Math.max(0, k);
  }

  return {
    object: plinth,
    parts,
    framed,
    anchors: { top: new THREE.Vector3(0, H, 0) },
    materials: mat,
    setGlow,
    dims: { radius: R, height: H, ringRadius: ringR },
  };
}
