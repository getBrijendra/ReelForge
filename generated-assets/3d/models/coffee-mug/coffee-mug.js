/**
 * Coffee mug: lathe-turned glazed body, torus handle, glossy coffee surface.
 * First built for project-rk5uyuar frame 01. `anchors.steam` is where a steam
 * or smoke effect should spawn (top centre of the coffee).
 */

import * as THREE from 'three';
import { material, materials, partRegistry } from '../../_lib/kit.js';

export const meta = {
  "id": "coffee-mug",
  "name": "Coffee mug",
  "kind": "model",
  "version": 1,
  "description": "Glazed ceramic mug (lathe profile) with a torus handle and a glossy coffee surface; steam anchor at the rim.",
  "tags": ["mug", "cup", "coffee", "tea", "chai", "morning", "breakfast", "desk", "drink", "kitchen"],
  "size": [4.3, 3.04, 2.8],
  "parts": ["mug", "mugBody", "mugHandle", "coffee"],
  "anchors": ["steam", "rim"],
  "params": {
    "color": {"default": "#7a3f2a", "doc": "glaze colour (keep albedo <= 0.55 on light colours)"},
    "filled": {"default": true, "doc": "show the coffee surface"},
    "fill": {"default": 0.86, "doc": "coffee level, 0..1 of the inner height"},
    "materials": {"default": {}, "doc": "overrides by name: glaze, coffee"}
  },
  "api": ["setFill(level)"],
  "uses": []
};

const PROFILE = [
  [0, 0], [1.22, 0], [1.34, 0.1], [1.38, 0.4], [1.4, 2.9], [1.36, 3.02],
  [1.26, 3.04], [1.2, 2.94], [1.17, 0.36], [0, 0.3],
];
const INNER_BOTTOM = 0.36;
const INNER_TOP = 2.94;

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const mat = materials({
    glaze: (o) => material({ color: opts.color || 0x7a3f2a, metalness: 0, roughness: 0.42, clearcoat: 0.55, clearcoatRoughness: 0.25, ...o }, { physical: true }),
    coffee: (o) => material({ color: 0x1a0e07, metalness: 0, roughness: 0.12, clearcoat: 1, clearcoatRoughness: 0.05, ...o }, { physical: true }),
  }, opts.materials);

  const mug = new THREE.Group();
  mug.name = 'mug';
  parts.mug = mug;

  add(mug, new THREE.Mesh(new THREE.LatheGeometry(PROFILE.map(([x, y]) => new THREE.Vector2(x, y)), 48), mat.glaze), 'mugBody', { framed: true });

  const handle = new THREE.Mesh(new THREE.TorusGeometry(0.66, 0.16, 12, 32), mat.glaze);
  handle.position.set(-1.62, 1.6, 0);
  handle.scale.set(0.9, 1.05, 1);
  add(mug, handle, 'mugHandle', { framed: true });

  const coffee = new THREE.Mesh(new THREE.CircleGeometry(1.18, 40), mat.coffee);
  coffee.rotation.x = -Math.PI / 2;
  add(mug, coffee, 'coffee', { shadow: false });

  const steam = new THREE.Vector3();
  const setFill = (level) => {
    const l = Math.min(1, Math.max(0, level));
    coffee.visible = l > 0.01;
    coffee.position.y = INNER_BOTTOM + (INNER_TOP - INNER_BOTTOM) * l;
    steam.set(0, coffee.position.y + 0.1, 0);
  };
  setFill(opts.filled === false ? 0 : (opts.fill ?? 0.86));

  return {
    object: mug,
    parts,
    framed,
    materials: mat,
    anchors: { steam, rim: new THREE.Vector3(0, 3.04, 0) },
    setFill,
  };
}
