/**
 * Laptop: graphite unibody, instanced keyboard, trackpad, hinged lid with a
 * matte emissive screen. First built for project-rk5uyuar frame 01.
 *
 *   import { build } from '@assets/models/laptop/laptop.js';
 *   const laptop = build({ renderer, screen: myCanvasTexture, lid: 106 });
 *   scene.add(laptop.object);
 *   laptop.setLid(46);            // degrees from the deck
 *   laptop.setScreenGlow(0.9);    // emissive intensity of the panel
 */

import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { bars, canvasTexture, makeCanvas, material, materials, partRegistry } from '../../_lib/kit.js';

export const meta = {
  "id": "laptop",
  "name": "Laptop",
  "kind": "model",
  "version": 1,
  "description": "Graphite 14-unit laptop with instanced keys, trackpad, rubber feet and a hinged lid; the screen takes any texture (default: an abstract text-free desktop).",
  "tags": ["laptop", "computer", "notebook", "work", "office", "desk", "screen", "tech", "study", "remote work"],
  "size": [14.0, 9.9, 9.6],
  "parts": ["laptop", "base", "keys", "trackpad", "hinge", "lidPivot", "lid", "bezel", "screen", "webcam", "lipNotch"],
  "anchors": ["screenCentre", "keyboardCentre", "hinge"],
  "params": {
    "lid": {"default": 106, "doc": "opening angle in degrees from the deck (0 closed, 106 hero)"},
    "screen": {"default": null, "doc": "THREE.Texture, or a function (ctx2d, w, h) that paints a 1536x960 canvas; null = abstract desktop"},
    "screenGlow": {"default": 0.85, "doc": "emissive intensity of the panel"},
    "renderer": {"default": null, "doc": "WebGLRenderer, only for texture anisotropy"},
    "materials": {"default": {}, "doc": "overrides by name: graphite, graphiteDark, key, trackpad, bezel, rubber, lens, screen"}
  },
  "api": ["setLid(deg)", "setScreenGlow(intensity)", "screenTexture"],
  "uses": []
};

const LAP = { w: 14.0, d: 9.6, t: 0.56, feet: 0.12, lidL: 9.2, lidT: 0.32, screenW: 13.0, screenH: 8.125 };
LAP.top = LAP.feet + LAP.t;
const SCREEN_PX = [1536, 960];

const DEFAULT_MATERIALS = {
  graphite: (o) => material({ color: 0x33363d, metalness: 0.8, roughness: 0.38, clearcoat: 0.25, clearcoatRoughness: 0.4, ...o }, { physical: true }),
  graphiteDark: (o) => material({ color: 0x202329, metalness: 0.78, roughness: 0.42, ...o }),
  key: (o) => material({ color: 0x111318, metalness: 0.12, roughness: 0.62, ...o }),
  trackpad: (o) => material({ color: 0x2a2d33, metalness: 0.55, roughness: 0.24, clearcoat: 0.15, clearcoatRoughness: 0.6, ...o }, { physical: true }),
  bezel: (o) => material({ color: 0x06070a, metalness: 0.1, roughness: 0.12, clearcoat: 1, clearcoatRoughness: 0.05, ...o }, { physical: true }),
  rubber: (o) => material({ color: 0x0c0d10, metalness: 0, roughness: 0.95, ...o }),
  lens: (o) => material({ color: 0x05070c, metalness: 0.2, roughness: 0.05, clearcoat: 1, clearcoatRoughness: 0.03, ...o }, { physical: true }),
};

/** Abstract desktop: a dock, three windows of bars. No words, any language. */
function desktop(g, w, h) {
  const sky = g.createLinearGradient(0, 0, w, h);
  sky.addColorStop(0, '#1d2b44');
  sky.addColorStop(1, '#0d1320');
  g.fillStyle = sky;
  g.fillRect(0, 0, w, h);
  const windows = [[90, 90, 760, 520, '#5fb0a9'], [700, 220, 700, 480, '#8fb2ff'], [240, 520, 520, 300, '#d6b25e']];
  for (const [x, y, ww, hh, accent] of windows) {
    g.fillStyle = 'rgba(0,0,0,0.35)';
    g.beginPath(); g.roundRect(x + 10, y + 14, ww, hh, 18); g.fill();
    g.fillStyle = '#151b26';
    g.beginPath(); g.roundRect(x, y, ww, hh, 18); g.fill();
    g.fillStyle = '#1f2837';
    g.beginPath(); g.roundRect(x, y, ww, 52, [18, 18, 0, 0]); g.fill();
    ['#e0645a', '#e0b25a', '#5ac27a'].forEach((c, i) => {
      g.fillStyle = c; g.beginPath(); g.arc(x + 30 + i * 28, y + 26, 9, 0, Math.PI * 2); g.fill();
    });
    g.fillStyle = accent;
    g.beginPath(); g.roundRect(x + 32, y + 84, ww * 0.34, 18, 6); g.fill();
    bars(g, x + 32, y + 130, [ww * 0.8, ww * 0.62, ww * 0.72, ww * 0.5].slice(0, Math.floor((hh - 150) / 48)), 48, '#3b4658');
  }
  g.fillStyle = 'rgba(255,255,255,0.12)';
  g.beginPath(); g.roundRect(w / 2 - 300, h - 90, 600, 64, 22); g.fill();
  ['#5fb0a9', '#8fb2ff', '#d6b25e', '#c58bd8', '#e08a5a', '#98c379'].forEach((c, i) => {
    g.fillStyle = c; g.beginPath(); g.roundRect(w / 2 - 260 + i * 88, h - 80, 44, 44, 11); g.fill();
  });
}

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const mat = materials(DEFAULT_MATERIALS, opts.materials);

  const laptop = new THREE.Group();
  laptop.name = 'laptop';
  parts.laptop = laptop;

  const base = add(laptop, new THREE.Mesh(new RoundedBoxGeometry(LAP.w, LAP.t, LAP.d, 5, 0.26), mat.graphite), 'base', { framed: true });
  base.position.y = LAP.feet + LAP.t / 2;

  for (const [fx, fz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
    const foot = new THREE.Mesh(new THREE.CylinderGeometry(0.34, 0.34, LAP.feet, 20), mat.rubber);
    foot.position.set(fx * (LAP.w / 2 - 1.1), LAP.feet / 2, fz * (LAP.d / 2 - 0.9));
    add(laptop, foot, `foot${fx}${fz}`);
  }

  const notch = new THREE.Mesh(new RoundedBoxGeometry(2.6, 0.08, 0.3, 2, 0.04), mat.graphiteDark);
  notch.position.set(0, LAP.top - 0.02, LAP.d / 2 - 0.1);
  add(laptop, notch, 'lipNotch', { shadow: false });

  // Keyboard: one InstancedMesh, rows in key units.
  const rows = [
    { depth: 0.42, keys: Array(15).fill(1) },
    { depth: 0.66, keys: [...Array(13).fill(1), 2] },
    { depth: 0.66, keys: [1.5, ...Array(12).fill(1), 1.5] },
    { depth: 0.66, keys: [1.75, ...Array(11).fill(1), 2.25] },
    { depth: 0.66, keys: [2.25, ...Array(10).fill(1), 2.75] },
    { depth: 0.66, keys: [1, 1, 1, 1.25, 5.5, 1.25, 1, 1, 1, 1] },
  ];
  const U = 11.6 / 15;
  const GAP = 0.1;
  const keys = new THREE.InstancedMesh(
    new RoundedBoxGeometry(1, 0.12, 1, 2, 0.05), mat.key,
    rows.reduce((n, r) => n + r.keys.length, 0),
  );
  const m4 = new THREE.Matrix4();
  let z = -LAP.d / 2 + 1.05;
  let k = 0;
  for (const row of rows) {
    let x = -(15 * U) / 2;
    for (const units of row.keys) {
      m4.compose(
        new THREE.Vector3(x + (units * U) / 2, LAP.top + 0.05, z + row.depth / 2),
        new THREE.Quaternion(),
        new THREE.Vector3(units * U - GAP, 1, row.depth),
      );
      keys.setMatrixAt(k, m4);
      k += 1;
      x += units * U;
    }
    z += row.depth + GAP;
  }
  keys.instanceMatrix.needsUpdate = true;
  add(laptop, keys, 'keys', { shadow: false });

  const pad = new THREE.Mesh(new RoundedBoxGeometry(5.6, 0.04, 3.1, 3, 0.02), mat.trackpad);
  pad.position.set(0, LAP.top + 0.005, LAP.d / 2 - 2.05);
  add(laptop, pad, 'trackpad', { shadow: false });

  const hinge = new THREE.Mesh(new THREE.CylinderGeometry(0.24, 0.24, LAP.w * 0.72, 24), mat.graphiteDark);
  hinge.rotation.z = Math.PI / 2;
  hinge.position.set(0, LAP.top + 0.02, -LAP.d / 2 + LAP.lidT + 0.1);
  add(laptop, hinge, 'hinge');

  /* The pivot sits on the hinge axis; the lid is modelled standing up, screen
     facing +z, so rotation.x = 90° - θ gives an opening angle θ from the deck. */
  const lidPivot = new THREE.Group();
  lidPivot.name = 'lidPivot';
  lidPivot.position.copy(hinge.position);
  laptop.add(lidPivot);
  parts.lidPivot = lidPivot;

  const lid = add(lidPivot, new THREE.Mesh(new RoundedBoxGeometry(LAP.w, LAP.lidL, LAP.lidT, 5, 0.26), mat.graphite), 'lid', { framed: true });
  lid.position.set(0, LAP.lidL / 2, -LAP.lidT / 2);

  const glass = new THREE.Mesh(new THREE.PlaneGeometry(LAP.w - 0.44, LAP.lidL - 0.44), mat.bezel);
  glass.position.set(0, LAP.lidL / 2, 0.006);
  add(lidPivot, glass, 'bezel', { shadow: false });

  let screenTexture = opts.screen && opts.screen.isTexture ? opts.screen : null;
  if (!screenTexture) {
    const c = makeCanvas(...SCREEN_PX);
    (typeof opts.screen === 'function' ? opts.screen : desktop)(c.getContext('2d'), c.width, c.height);
    screenTexture = canvasTexture(c, opts.renderer);
  }
  const screenOverride = opts.materials && opts.materials.screen;
  const screenMat = screenOverride && screenOverride.isMaterial ? screenOverride : material({
    map: screenTexture, emissiveMap: screenTexture, emissive: 0xffffff,
    emissiveIntensity: opts.screenGlow ?? 0.85, color: 0x0a0c10, metalness: 0, roughness: 0.85,
    ...(screenOverride || {}),
  }, { envMapIntensity: 0.3 });   // matte panel: lights must not hot-spot in it
  mat.screen = screenMat;

  const screenY = LAP.lidL / 2 + 0.16;
  const screen = new THREE.Mesh(new THREE.PlaneGeometry(LAP.screenW, LAP.screenH), screenMat);
  screen.position.set(0, screenY, 0.012);
  add(lidPivot, screen, 'screen', { shadow: false });

  const cam = new THREE.Mesh(new THREE.CircleGeometry(0.09, 20), mat.lens);
  cam.position.set(0, screenY + LAP.screenH / 2 + 0.2, 0.014);
  add(lidPivot, cam, 'webcam', { shadow: false });

  const setLid = (deg) => { lidPivot.rotation.x = THREE.MathUtils.degToRad(90 - deg); };
  setLid(opts.lid ?? 106);

  return {
    object: laptop,
    parts,
    framed,
    materials: mat,
    screenTexture,
    /* Anchors live in the lid's space where they ride the lid; call
       lidPivot.localToWorld(anchor.clone()) for world positions. */
    anchors: {
      screenCentre: new THREE.Vector3(0, screenY, 0.02),
      keyboardCentre: new THREE.Vector3(0, LAP.top + 0.12, -0.6),
      hinge: hinge.position.clone(),
    },
    dims: { ...LAP, screenY, screenPx: SCREEN_PX },
    setLid,
    setScreenGlow: (v) => { screenMat.emissiveIntensity = v; },
  };
}
