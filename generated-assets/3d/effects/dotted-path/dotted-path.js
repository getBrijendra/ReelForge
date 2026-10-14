/**
 * Dotted path: a trail of glowing dots along the ground that lights up from
 * its start as progress runs, then frays into faint branches that end in
 * hollow rings - a route with no settled destination. Closed-form: the look
 * is a pure function of (progress, time). First built for project-nhbe5dnh
 * frame 01.
 *
 *   import { build } from '@assets/effects/dotted-path/dotted-path.js';
 *   const path = build({ path: [[0, 0], [2, -10], [-6, -24]] });
 *   scene.add(path.object);
 *   path.setProgress(0.4, time);   // 0 = all dark, 1 = main path and branches lit
 */

import * as THREE from 'three';
import { hash01, partRegistry } from '@assets/_lib/kit.js';

export const meta = {
  "id": "dotted-path",
  "name": "Dotted path (unresolved route)",
  "kind": "effect",
  "version": 1,
  "description": "A trail of small glowing dots on the ground that lights up from its start as progress runs, then frays into faint branches ending in hollow rings: a journey or career path with no settled destination.",
  "tags": ["path", "route", "journey", "career", "future", "dots", "trail", "roadmap", "uncertain", "choice", "direction", "steps"],
  "size": [20.0, 0.9, 50.0],
  "parts": ["dottedPath", "dots", "rings"],
  "anchors": ["start", "end"],
  "params": {
    "path": {"default": null, "doc": "[x, z] control points of the main route (library units); null = a gentle S going away along -z"},
    "branches": {"default": null, "doc": "array of [x, z] point lists, each starting at the end of the main route; null = three forks"},
    "spacing": {"default": 1.7, "doc": "distance between dots"},
    "radius": {"default": 0.34, "doc": "dot radius"},
    "color": {"default": "#ffb45c", "doc": "lit dot colour"},
    "branchColor": {"default": "#9fb4dc", "doc": "colour of the faint forks and end rings"},
    "mainShare": {"default": 0.72, "doc": "share of progress spent on the main route before the forks light"}
  },
  "api": ["setProgress(p 0..1, time)", "count", "curve"],
  "uses": []
};

const DEFAULT_PATH = [[0, 0], [1.6, -8], [-1.8, -17], [2.4, -27], [0.4, -34]];

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const spacing = opts.spacing ?? 1.7;
  const radius = opts.radius ?? 0.34;
  const lit = new THREE.Color(opts.color ?? '#ffb45c');
  const faint = new THREE.Color(opts.branchColor ?? '#9fb4dc');
  const mainShare = opts.mainShare ?? 0.72;

  const toCurve = (pts) => new THREE.CatmullRomCurve3(pts.map(([x, z]) => new THREE.Vector3(x, 0, z)), false, 'centripetal');
  const mainPts = opts.path ?? DEFAULT_PATH;
  const curve = toCurve(mainPts);
  const end = mainPts[mainPts.length - 1];
  const branchPts = opts.branches ?? [
    [end, [end[0] - 3, end[1] - 5], [end[0] - 8, end[1] - 8]],
    [end, [end[0] + 0.6, end[1] - 6], [end[0] + 0.2, end[1] - 12]],
    [end, [end[0] + 3.5, end[1] - 4], [end[0] + 8.5, end[1] - 6]],
  ];

  // Dot list: { p, main, k (0..1 order along its own line), branch, fade }.
  const dots = [];
  const sample = (c, main, branch) => {
    const n = Math.max(2, Math.floor(c.getLength() / spacing));
    for (let i = main ? 0 : 1; i <= n; i += 1) {
      const k = i / n;
      dots.push({ p: c.getPointAt(k), main, k, branch, fade: main ? 1 : 1 - 0.75 * k });
    }
  };
  sample(curve, true, -1);
  const branchCurves = branchPts.map((pts) => toCurve(pts));
  branchCurves.forEach((c, b) => sample(c, false, b));

  const group = new THREE.Group();
  group.name = 'dottedPath';
  parts.dottedPath = group;

  const dotGeo = new THREE.SphereGeometry(radius, 14, 10);
  dotGeo.scale(1, 0.55, 1);            // squat, like paint dots on a floor
  dotGeo.translate(0, radius * 0.55, 0);
  const dotMat = new THREE.MeshBasicMaterial({ color: 0xffffff, toneMapped: true });
  const mesh = new THREE.InstancedMesh(dotGeo, dotMat, dots.length);
  mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  mesh.frustumCulled = false;
  add(group, mesh, 'dots', { shadow: false });
  const colour = new THREE.Color();
  for (let i = 0; i < dots.length; i += 1) mesh.setColorAt(i, colour.setRGB(0, 0, 0));

  // Hollow rings where the forks give out.
  const ringMat = new THREE.MeshBasicMaterial({ color: faint, transparent: true, opacity: 0, depthWrite: false });
  const rings = new THREE.Group();
  add(group, rings, 'rings', { shadow: false });
  branchCurves.forEach((c, b) => {
    const r = new THREE.Mesh(new THREE.TorusGeometry(radius * 2.4, radius * 0.22, 8, 40), ringMat);
    r.rotation.x = Math.PI / 2;
    r.position.copy(c.getPointAt(1)).add(c.getTangentAt(1).multiplyScalar(spacing));
    r.position.y = radius * 0.3;
    r.name = `endRing${b}`;
    rings.add(r);
  });

  const m4 = new THREE.Matrix4();
  const q = new THREE.Quaternion();
  const s = new THREE.Vector3();
  const mainCount = dots.filter((d) => d.main).length;

  function setProgress(p, time = 0) {
    const pm = Math.min(1, p / mainShare);
    const pb = Math.max(0, (p - mainShare) / (1 - mainShare));
    dots.forEach((d, i) => {
      // Each dot pops in over a short window once progress passes it.
      const at = d.main ? pm * (1 + 3 / mainCount) : pb * 1.25;
      const u = Math.max(0, Math.min(1, (at - d.k) * (d.main ? mainCount / 3 : 4)));
      const pop = u <= 0 ? 0 : 1 + 0.35 * Math.sin(u * Math.PI) ;
      const idle = 0.16;                                   // unlit dots still read faintly
      const shimmer = 0.85 + 0.15 * Math.sin(time * 2.2 + i * 0.9 + hash01(i, 5) * 6);
      const bright = (idle + (1 - idle) * u) * d.fade * (d.main ? 1 : 0.55) * shimmer;
      const base = d.main ? lit : faint;
      colour.copy(base).multiplyScalar(bright * (d.main ? 1.1 : 0.9));
      mesh.setColorAt(i, colour);
      const sc = (d.main ? 1 : 0.8) * (0.7 + 0.3 * pop);
      m4.compose(d.p, q, s.set(sc, sc, sc));
      mesh.setMatrixAt(i, m4);
    });
    mesh.instanceMatrix.needsUpdate = true;
    mesh.instanceColor.needsUpdate = true;
    ringMat.opacity = 0.5 * Math.max(0, Math.min(1, (pb - 0.75) / 0.25)) * (0.75 + 0.25 * Math.sin(time * 3.1));
  }
  setProgress(0);

  return {
    object: group,
    parts,
    framed,
    anchors: { start: curve.getPointAt(0), end: curve.getPointAt(1) },
    materials: { dots: dotMat, rings: ringMat },
    setProgress,
    count: dots.length,
    curve,
  };
}
