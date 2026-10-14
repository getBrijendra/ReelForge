/**
 * Road tiles: a small winding route of separate asphalt slabs laid along a
 * curve, some cracked with potholes, the rest carrying a dashed lane line.
 * Each tile is its own part (tile0 .. tileN-1), so a frame can make them jolt,
 * fall or drop in one by one. First built for project-txv6wnh8 frame 01.
 *
 *   import { build } from '@assets/models/road-tiles/road-tiles.js';
 *   const road = build({ count: 11, potholes: [1, 4, 5, 8] });
 *   scene.add(road.object);
 *   road.tiles[3].mesh.position.y += 0.5;   // rest pose in road.tiles[i].rest
 */

import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { canvasTexture, hash01, makeCanvas, material, materials, partRegistry } from '@assets/_lib/kit.js';

export const meta = {
  "id": "road-tiles",
  "name": "Road tiles (pothole route)",
  "kind": "model",
  "version": 1,
  "description": "A small winding route of separate uneven asphalt tiles along a curve, some broken by potholes, the rest with a dashed lane line; every tile is its own part so it can jolt, fall or pop in on its own.",
  "tags": ["road", "pothole", "commute", "traffic", "route", "street", "asphalt", "city", "travel", "infrastructure", "map", "journey"],
  "size": [14.0, 0.62, 16.0],
  "parts": ["road", "tile0", "tileN (one per tile)", "pothole<i>", "lane<i>"],
  "anchors": ["start", "end"],
  "params": {
    "count": {"default": 11, "doc": "number of tiles along the route"},
    "path": {"default": null, "doc": "array of [x, z] control points (library units) for the CatmullRom route; null = an S-bend about 14 x 16"},
    "tile": {"default": 1.9, "doc": "tile width and length"},
    "gap": {"default": 0.16, "doc": "gap between tiles along the route"},
    "thickness": {"default": [0.34, 0.5], "doc": "min / max slab thickness: the unevenness"},
    "potholes": {"default": [1, 4, 5, 8], "doc": "indices of tiles that carry a pothole instead of a lane dash"},
    "seed": {"default": 7, "doc": "seed for thickness, yaw jitter and pothole shapes"},
    "renderer": {"default": null, "doc": "WebGLRenderer, only for texture anisotropy"},
    "materials": {"default": {}, "doc": "overrides by name: asphalt, lane, edge, pothole, rubble"}
  },
  "api": ["tiles[i] = { mesh, rest: { position, quaternion }, size: [w, h, d], pothole }", "pathCurve"],
  "uses": []
};

const DEFAULT_PATH = [[-2.0, -8.0], [3.4, -4.4], [4.6, 0.2], [0.8, 3.8], [-3.6, 5.6], [-5.6, 8.0]];

/** Asphalt grain: speckled aggregate on a dark base. No words. */
function asphaltCanvas(seed) {
  const c = makeCanvas(256, 256);
  const g = c.getContext('2d');
  g.fillStyle = '#5a5c61';
  g.fillRect(0, 0, 256, 256);
  for (let i = 0; i < 2600; i += 1) {
    const v = 60 + Math.floor(hash01(i, seed) * 80);
    g.fillStyle = `rgb(${v},${v},${v + 3})`;
    const s = 1 + hash01(i, seed + 1) * 2.4;
    g.fillRect(hash01(i, seed + 2) * 256, hash01(i, seed + 3) * 256, s, s);
  }
  // A few hairline cracks.
  g.strokeStyle = 'rgba(12,12,14,0.8)';
  g.lineWidth = 1.5;
  for (let k = 0; k < 5; k += 1) {
    let x = hash01(k, seed + 4) * 256;
    let y = hash01(k, seed + 5) * 256;
    g.beginPath();
    g.moveTo(x, y);
    for (let s = 0; s < 6; s += 1) {
      x += (hash01(k * 7 + s, seed + 6) - 0.5) * 50;
      y += (hash01(k * 7 + s, seed + 7) - 0.5) * 50;
      g.lineTo(x, y);
    }
    g.stroke();
  }
  return c;
}

/** Irregular pothole outline: a noisy ellipse. */
function potholeShape(rx, rz, seed) {
  const shape = new THREE.Shape();
  const N = 22;
  for (let i = 0; i < N; i += 1) {
    const a = (i / N) * Math.PI * 2;
    const r = 0.78 + 0.34 * hash01(i, seed) + 0.1 * Math.sin(a * 3 + seed);
    const x = Math.cos(a) * rx * r;
    const y = Math.sin(a) * rz * r;
    if (i === 0) shape.moveTo(x, y); else shape.lineTo(x, y);
  }
  shape.closePath();
  return shape;
}

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const seed = opts.seed ?? 7;
  const count = opts.count ?? 11;
  const size = opts.tile ?? 1.9;
  const gap = opts.gap ?? 0.16;
  const [tMin, tMax] = opts.thickness ?? [0.34, 0.5];
  const potholes = new Set(opts.potholes ?? [1, 4, 5, 8]);

  const grain = canvasTexture(asphaltCanvas(seed), opts.renderer);
  grain.wrapS = grain.wrapT = THREE.RepeatWrapping;

  const mat = materials({
    asphalt: (o) => material({ color: 0xc4c6cc, map: grain, metalness: 0.0, roughness: 0.94, ...o }),
    edge: (o) => material({ color: 0x5c5d61, metalness: 0.0, roughness: 0.95, ...o }),
    lane: (o) => material({ color: 0xc9a23a, metalness: 0.0, roughness: 0.6, ...o }),
    pothole: (o) => material({ color: 0x0b0b0d, metalness: 0.0, roughness: 0.85, ...o }),
    rubble: (o) => material({ color: 0x4a4b4f, metalness: 0.0, roughness: 0.95, ...o }),
  }, opts.materials);

  const road = new THREE.Group();
  road.name = 'road';
  parts.road = road;

  const curve = new THREE.CatmullRomCurve3(
    (opts.path ?? DEFAULT_PATH).map(([x, z]) => new THREE.Vector3(x, 0, z)),
    false, 'centripetal',
  );
  const length = curve.getLength();
  const pitch = size + gap;
  const span = pitch * (count - 1);
  const startU = Math.max(0, (length - span) / 2);

  const tileGeo = new Map();   // one geometry per distinct thickness
  const tiles = [];
  for (let i = 0; i < count; i += 1) {
    const u = (startU + i * pitch) / length;
    const p = curve.getPointAt(Math.min(1, u));
    const tan = curve.getTangentAt(Math.min(1, u));
    const yaw = Math.atan2(tan.x, tan.z) + (hash01(i, seed + 20) - 0.5) * 0.16;
    const h = +(tMin + (tMax - tMin) * hash01(i, seed + 21)).toFixed(3);

    if (!tileGeo.has(h)) tileGeo.set(h, new RoundedBoxGeometry(size, h, size, 3, 0.07));
    const tile = new THREE.Group();
    const slab = new THREE.Mesh(tileGeo.get(h), mat.asphalt);
    slab.name = `slab${i}`;
    slab.castShadow = true;
    slab.receiveShadow = true;
    tile.add(slab);

    const top = h / 2 + 0.004;
    // White edge lines on both kerbs.
    for (const side of [-1, 1]) {
      const edge = new THREE.Mesh(new THREE.BoxGeometry(0.07, 0.012, size * 0.94), mat.edge);
      edge.position.set(side * (size / 2 - 0.16), top, 0);
      tile.add(edge);
    }

    let pothole = false;
    if (potholes.has(i)) {
      pothole = true;
      const hole = new THREE.Group();
      hole.name = `pothole${i}`;
      const rx = size * (0.26 + 0.08 * hash01(i, seed + 22));
      const rz = size * (0.2 + 0.08 * hash01(i, seed + 23));
      const crater = new THREE.Mesh(new THREE.ShapeGeometry(potholeShape(rx, rz, seed + i)), mat.pothole);
      crater.rotation.x = -Math.PI / 2;
      crater.position.y = top + 0.002;
      hole.add(crater);
      // Broken asphalt chunks around the rim.
      for (let k = 0; k < 7; k += 1) {
        const a = hash01(k, seed + i * 13) * Math.PI * 2;
        const r = 1.05 + 0.2 * hash01(k, seed + i * 17);
        const s = 0.07 + 0.08 * hash01(k, seed + i * 19);
        const chunk = new THREE.Mesh(new THREE.DodecahedronGeometry(s, 0), mat.rubble);
        chunk.position.set(Math.cos(a) * rx * r, top + s * 0.4, Math.sin(a) * rz * r);
        chunk.rotation.set(a, a * 1.7, 0);
        chunk.castShadow = true;
        hole.add(chunk);
      }
      hole.position.set((hash01(i, seed + 24) - 0.5) * size * 0.2, 0, (hash01(i, seed + 25) - 0.5) * size * 0.2);
      tile.add(hole);
      parts[`pothole${i}`] = hole;
    } else {
      const lane = new THREE.Mesh(new THREE.BoxGeometry(0.12, 0.014, size * 0.46), mat.lane);
      lane.name = `lane${i}`;
      lane.position.set(0, top, 0);
      tile.add(lane);
      parts[`lane${i}`] = lane;
    }

    tile.position.set(p.x, h / 2, p.z);
    tile.rotation.y = yaw;
    add(road, tile, `tile${i}`, { framed: false, shadow: null });
    framed.push(slab);
    tiles.push({
      mesh: tile,
      slab,
      size: [size, h, size],
      pothole,
      rest: { position: tile.position.clone(), quaternion: tile.quaternion.clone() },
    });
  }

  return {
    object: road,
    parts,
    framed,
    materials: mat,
    anchors: {
      start: tiles[0].rest.position.clone(),
      end: tiles[tiles.length - 1].rest.position.clone(),
    },
    tiles,
    pathCurve: curve,
  };
}
