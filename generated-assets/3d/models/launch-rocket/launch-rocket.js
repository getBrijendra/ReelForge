/**
 * Launch rocket: a slender white two-stage orbital launcher with a black
 * interstage, four strap-on boosters, a two-piece payload fairing and four
 * small satellites inside it, plus flame plumes for the core, the boosters
 * and the upper stage. Every stage is its own named part so a frame can
 * separate it (boosters, coreStage, fairingL/R, payload0..3). setThrust()
 * drives the plumes. First built for project-5zf8kym8 frame 02.
 *
 *   import { build } from '@assets/models/launch-rocket/launch-rocket.js';
 *   const rocket = build({ renderer });
 *   scene.add(rocket.object);
 *   rocket.setThrust({ core: 1, boosters: 1, upper: 0 }, time);
 */

import * as THREE from 'three';
import { material, materials, partRegistry, canvasTexture, makeCanvas } from '@assets/_lib/kit.js';

export const meta = {
  "id": "launch-rocket",
  "name": "Orbital launch rocket with boosters",
  "kind": "model",
  "version": 1,
  "description": "A slender white two-stage orbital launch rocket, 47 m tall: black interstage, four strap-on boosters, a two-piece fairing over four small satellites, engine bells and layered flame plumes; every stage is a separate part for separation shots.",
  "tags": ["rocket", "launch", "launcher", "space", "orbit", "satellite", "booster", "liftoff", "isro", "spacecraft", "fairing", "payload"],
  "size": [222, 1960, 222],
  "parts": ["rocket", "coreStage", "interstage", "upperStage", "fairingL", "fairingR", "payload0", "payload1", "payload2", "payload3", "booster0", "booster1", "booster2", "booster3", "corePlume", "boosterPlume0", "upperPlume"],
  "anchors": ["base", "coreNozzle", "upperNozzle", "stageJoint", "payloadCentre", "tip"],
  "params": {
    "boosters": {"default": 4, "doc": "strap-on boosters, 0-6"},
    "renderer": {"default": null, "doc": "WebGLRenderer, for texture anisotropy"},
    "materials": {"default": {}, "doc": "overrides by name: white, fairing, skin, black, metal, nozzle, gold, panel, flameCore, flameOuter, flameGlow, upperFlame"}
  },
  "api": ["setThrust({core, boosters, upper} 0..1, time)", "dims"],
  "uses": []
};

const M = 40;                              // library units per metre

/** First-stage skin: white with a black roll pattern and two bands, no words. */
function skinTexture(renderer) {
  const c = makeCanvas(1024, 512);
  const g = c.getContext('2d');
  g.fillStyle = '#ffffff';
  g.fillRect(0, 0, c.width, c.height);
  g.fillStyle = '#141518';
  // v runs bottom (0) to top (1) of the stage; canvas y is flipped.
  g.fillRect(0, 512 * (1 - 0.93), 1024, 512 * 0.035);       // band under the interstage
  g.fillRect(0, 512 * (1 - 0.08), 1024, 512 * 0.03);        // band over the engine skirt
  // Roll pattern: alternating quarters, twice round the stage.
  for (let q = 0; q < 8; q += 1) {
    if (q % 2) g.fillRect(q * 128, 512 * (1 - 0.86), 128, 512 * 0.05);
    else g.fillRect(q * 128, 512 * (1 - 0.81), 128, 512 * 0.05);
  }
  // Panel seams.
  g.fillStyle = 'rgba(20,21,24,0.18)';
  for (let k = 1; k < 7; k += 1) g.fillRect(0, 512 * (1 - 0.1 - k * 0.11), 1024, 2);
  for (let k = 0; k < 4; k += 1) g.fillRect(k * 256 + 64, 0, 2, 512);
  return canvasTexture(c, renderer);
}

function lathe(points, segments = 64, phiStart = 0, phiLength = Math.PI * 2) {
  return new THREE.LatheGeometry(points.map(([r, y]) => new THREE.Vector2(r * M, y * M)), segments, phiStart, phiLength);
}

/** Engine bell, throat at y0, exit at y0 - length. */
function bell(throat, exit, length, y0) {
  const pts = [];
  for (let i = 0; i <= 10; i += 1) {
    const t = i / 10;
    pts.push([throat + (exit - throat) * Math.pow(t, 0.65), y0 - length * t]);
  }
  return lathe([[0.001, y0 + 0.15], [throat * 1.15, y0 + 0.15], ...pts, [exit * 0.96, y0 - length]], 40);
}

/** Layered plume: a hot core cone and two wider translucent shells. */
function plume(radius, length, mat) {
  const group = new THREE.Group();
  const layers = [
    { r: radius * 0.62, l: length * 0.42, m: mat.flameCore },
    { r: radius * 0.95, l: length * 0.75, m: mat.flameOuter },
    { r: radius * 1.35, l: length, m: mat.flameGlow },
  ];
  for (const layer of layers) {
    const geo = new THREE.ConeGeometry(layer.r * M, layer.l * M, 28, 1, true);
    geo.translate(0, -layer.l * M / 2, 0);   // base at the nozzle, tip downward
    geo.rotateX(Math.PI);                    // cone apex points down
    geo.translate(0, -layer.l * M, 0);
    // Own material per plume: each stage's thrust sets its own opacity.
    const m = layer.m.clone();
    m.userData.base = layer.m.opacity;
    const mesh = new THREE.Mesh(geo, m);
    mesh.renderOrder = 3;
    group.add(mesh);
  }
  group.userData.layers = group.children;
  return group;
}

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const BOOSTERS = Math.max(0, Math.min(6, Math.round(opts.boosters ?? 4)));

  // Stations along the stack, metres from the base of the core's skirt.
  const R = 1.55;
  const S = { skirt: 1.2, core: 28, inter: 31, upper: 37, adapter: 37.6, fairBody: 41.2, tip: 47 };
  const FR = 1.78;                          // fairing radius

  const flame = (colour, opacity) => new THREE.MeshBasicMaterial({
    color: colour, transparent: true, opacity, blending: THREE.AdditiveBlending,
    depthWrite: false, side: THREE.DoubleSide, fog: false,
  });
  const mat = materials({
    white: (o) => material({ color: 0xc4c2bd, map: null, metalness: 0.05, roughness: 0.42, ...o }),
    fairing: (o) => material({ color: 0xc4c2bd, metalness: 0.05, roughness: 0.42, side: THREE.DoubleSide, ...o }),
    skin: (o) => material({ color: 0xc4c2bd, map: skinTexture(opts.renderer), metalness: 0.05, roughness: 0.42, ...o }),
    black: (o) => material({ color: 0x151619, metalness: 0.2, roughness: 0.5, ...o }),
    metal: (o) => material({ color: 0x8d8f94, metalness: 0.85, roughness: 0.32, ...o }),
    nozzle: (o) => material({ color: 0x3a3532, metalness: 0.8, roughness: 0.38, emissive: 0xff6a1a, emissiveIntensity: 0, ...o }),
    gold: (o) => material({ color: 0xc89b3c, metalness: 0.9, roughness: 0.3, ...o }),
    panel: (o) => material({ color: 0x1d2a4a, metalness: 0.5, roughness: 0.3, emissive: 0x2a5cff, emissiveIntensity: 0.0, ...o }),
    flameCore: () => flame(0xfff0a8, 0.95),
    flameOuter: () => flame(0xff9a3c, 0.5),
    flameGlow: () => flame(0xff6a1a, 0.22),
    upperFlame: () => flame(0xbfd4ff, 0.55),
  }, opts.materials);

  const rocket = new THREE.Group();
  rocket.name = 'rocket';
  parts.rocket = rocket;
  // The core's nozzle hangs below its skirt; lift the stack so the base is y = 0.
  const LIFT = 1.7;
  const stack = new THREE.Group();
  stack.position.y = LIFT * M;
  rocket.add(stack);

  // --- core stage (with its engine) -----------------------------------------
  const coreStage = add(stack, new THREE.Group(), 'coreStage', { shadow: null });
  add(coreStage, new THREE.Mesh(lathe([[0.001, 0], [R * 1.1, 0], [R * 1.06, S.skirt * 0.6], [R, S.skirt], [0.001, S.skirt]]), mat.black), 'skirt', { framed: true });
  const skinGeo = lathe([[R, S.skirt], [R, S.core]], 72);
  add(coreStage, new THREE.Mesh(skinGeo, mat.skin), 'coreSkin', { framed: true });
  add(coreStage, new THREE.Mesh(lathe([[R, S.core], [R, S.inter], [0.001, S.inter]], 72), mat.black), 'interstage', { framed: true });
  const coreBell = add(coreStage, new THREE.Mesh(bell(0.45, 0.95, 1.6, 0.05), mat.nozzle), 'coreBell');
  coreBell.position.y = 0;
  const corePlume = add(coreStage, plume(0.9, 16, mat), 'corePlume', { shadow: false });
  corePlume.position.y = (0.05 - 1.6) * M;

  // --- boosters ---------------------------------------------------------------
  const boosters = [];
  const BR = 0.56;
  for (let i = 0; i < BOOSTERS; i += 1) {
    const a = Math.PI / 4 + (i / BOOSTERS) * Math.PI * 2;
    const booster = add(stack, new THREE.Group(), `booster${i}`, { shadow: null });
    booster.position.set(Math.cos(a) * (R + BR + 0.08) * M, 0, Math.sin(a) * (R + BR + 0.08) * M);
    const body = lathe([
      [0.001, 0.4], [BR * 1.08, 0.4], [BR, 0.9], [BR, 15.2],
      [BR * 0.93, 16.0], [BR * 0.7, 16.9], [BR * 0.35, 17.6], [0.001, 17.9],
    ], 40);
    add(booster, new THREE.Mesh(body, mat.white), `boosterBody${i}`, { framed: true });
    const band = new THREE.Mesh(lathe([[BR * 1.005, 13.6], [BR * 1.005, 14.2]], 40), mat.black);
    booster.add(band);
    const bBell = new THREE.Mesh(bell(0.22, 0.42, 0.8, 0.45), mat.nozzle);
    booster.add(bBell);
    // Struts to the core.
    for (const y of [2.2, 14.6]) {
      const strut = new THREE.Mesh(new THREE.BoxGeometry(0.22 * M, 0.18 * M, 0.22 * M), mat.metal);
      strut.position.set(-Math.cos(a) * (BR + 0.04) * M, y * M, -Math.sin(a) * (BR + 0.04) * M);
      booster.add(strut);
    }
    const bPlume = add(booster, plume(0.4, 9, mat), `boosterPlume${i}`, { shadow: false });
    bPlume.position.y = (0.45 - 0.8) * M;
    booster.traverse((o) => { if (o.isMesh && !o.material.blending) { o.castShadow = true; o.receiveShadow = true; } });
    boosters.push(booster);
  }

  // --- upper stage (its engine sits inside the interstage) -------------------
  const upperStage = add(stack, new THREE.Group(), 'upperStage', { shadow: null });
  add(upperStage, new THREE.Mesh(lathe([[0.001, S.inter], [R, S.inter], [R, S.upper], [R * 0.9, S.adapter], [0.001, S.adapter]], 72), mat.white), 'upperSkin', { framed: true });
  const upperBand = new THREE.Mesh(lathe([[R * 1.004, S.upper - 0.8], [R * 1.004, S.upper - 0.35]], 72), mat.black);
  upperStage.add(upperBand);
  const upperBell = add(upperStage, new THREE.Mesh(bell(0.3, 0.72, 1.5, S.inter), mat.nozzle), 'upperBell');
  upperBell.visible = true;
  const upperPlume = add(upperStage, plume(0.62, 7, { ...mat, flameCore: mat.upperFlame, flameOuter: mat.upperFlame, flameGlow: mat.flameGlow }), 'upperPlume', { shadow: false });
  upperPlume.position.y = (S.inter - 1.5) * M;

  // Payload: four small satellites round a central post, inside the fairing.
  const post = new THREE.Mesh(new THREE.CylinderGeometry(0.22 * M, 0.3 * M, 3.2 * M, 16), mat.metal);
  post.position.y = (S.adapter + 1.6) * M;
  upperStage.add(post);
  const payloads = [];
  for (let i = 0; i < 4; i += 1) {
    const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
    const sat = add(upperStage, new THREE.Group(), `payload${i}`, { shadow: null });
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.7 * M, 0.9 * M, 0.7 * M), mat.gold);
    sat.add(body);
    for (const side of [-1, 1]) {
      const wing = new THREE.Mesh(new THREE.BoxGeometry(1.4 * M, 0.04 * M, 0.55 * M), mat.panel);
      wing.position.x = side * 1.05 * M;
      sat.add(wing);
    }
    const dish = new THREE.Mesh(new THREE.ConeGeometry(0.22 * M, 0.12 * M, 16, 1, true), mat.metal);
    dish.position.y = 0.52 * M;
    sat.add(dish);
    sat.position.set(Math.cos(a) * 0.62 * M, (S.adapter + 0.7 + (i % 2) * 1.2) * M, Math.sin(a) * 0.62 * M);
    sat.rotation.y = -a;
    sat.scale.setScalar(0.62);              // folded: panels tucked inside the fairing
    sat.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
    payloads.push(sat);
  }

  // Fairing: two clamshell halves, seam across x.
  const fairPts = [[FR * 0.9, S.adapter], [FR, S.adapter + 0.4], [FR, S.fairBody]];
  for (let i = 1; i <= 12; i += 1) {
    const t = i / 12;
    fairPts.push([FR * Math.sqrt(Math.max(0, 1 - t * t)) * (1 - 0.06 * t) + 0.001, S.fairBody + (S.tip - S.fairBody) * Math.sin(t * Math.PI / 2)]);
  }
  for (const [name, start] of [['fairingL', 0], ['fairingR', Math.PI]]) {
    add(upperStage, new THREE.Mesh(lathe(fairPts, 48, start, Math.PI), mat.fairing), name, { framed: true });
  }

  // --- api --------------------------------------------------------------------
  const lerp = (a, b, t) => a + (b - a) * t;
  const plumes = { core: [corePlume], boosters: boosters.map((b) => b.getObjectByName(b.name.replace('booster', 'boosterPlume'))), upper: [upperPlume] };

  function shapePlume(group, k, time, seed) {
    group.visible = k > 0.002;
    if (!group.visible) return;
    const flicker = 1 + 0.06 * Math.sin(time * 2 * Math.PI * 24 + seed) + 0.04 * Math.sin(time * 2 * Math.PI * 37 + seed * 2.3);
    group.scale.set(lerp(0.55, 1, k) * (1 + 0.03 * Math.sin(time * 151 + seed)), Math.max(0.02, k) * flicker, lerp(0.55, 1, k));
    group.userData.layers.forEach((layer, i) => {
      layer.material.opacity = layer.material.userData.base * Math.min(1, k * (1.2 - 0.15 * i));
    });
  }

  function setThrust(thrust = {}, time = 0) {
    const core = thrust.core ?? 0;
    const boost = thrust.boosters ?? 0;
    const upper = thrust.upper ?? 0;
    shapePlume(corePlume, core, time, 0.3);
    plumes.boosters.forEach((p, i) => p && shapePlume(p, boost, time, 1.7 + i));
    shapePlume(upperPlume, upper, time, 4.1);
    mat.nozzle.emissiveIntensity = 0.6 * Math.max(core, boost, upper);
    mat.panel.emissiveIntensity = thrust.panels ?? 0;
  }
  setThrust({}, 0);

  const Y = (m) => (m + LIFT) * M;
  return {
    object: rocket,
    parts,
    framed,
    boosters,
    payloads,
    anchors: {
      base: new THREE.Vector3(0, 0, 0),
      coreNozzle: new THREE.Vector3(0, Y(0.05 - 1.6), 0),
      upperNozzle: new THREE.Vector3(0, Y(S.inter - 1.5), 0),
      stageJoint: new THREE.Vector3(0, Y(S.inter), 0),
      payloadCentre: new THREE.Vector3(0, Y(S.adapter + 1.4), 0),
      tip: new THREE.Vector3(0, Y(S.tip), 0),
    },
    materials: mat,
    setThrust,
    dims: { radius: R * M, height: Y(S.tip), lift: LIFT * M, stations: Object.fromEntries(Object.entries(S).map(([k, v]) => [k, Y(v)])) },
  };
}
