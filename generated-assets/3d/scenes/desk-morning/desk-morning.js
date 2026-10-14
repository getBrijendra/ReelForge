/**
 * Desk, morning: laptop centre, mug front-left, LED clock front-right on a
 * dark desk mat. A *scene* asset: it builds nothing new, it places library
 * models, so it is the template for composing bigger scenes from smaller ones.
 *
 *   const desk = build({ renderer, laptop: { screen: calendar }, clock: { time: '08:59' } });
 *   desk.laptop.setLid(46);  desk.clock.setTime('09:00');  desk.anchors.steam
 */

import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { material, partRegistry } from '../../_lib/kit.js';
import { build as buildLaptop } from '../../models/laptop/laptop.js';
import { build as buildMug } from '../../models/coffee-mug/coffee-mug.js';
import { build as buildClock } from '../../models/desk-clock/desk-clock.js';

export const meta = {
  "id": "desk-morning",
  "name": "Morning desk (laptop, mug, clock)",
  "kind": "scene",
  "version": 1,
  "description": "Work desk vignette: open laptop centre, coffee mug front-left, LED clock front-right on a dark mat. Each child keeps its own API (desk.laptop.setLid, desk.clock.setTime, desk.mug.setFill).",
  "tags": ["desk", "office", "work", "morning", "workspace", "routine", "productivity", "meeting", "deadline", "work from home"],
  "size": [30.0, 9.9, 22.0],
  "parts": ["deskRig", "deskMat", "laptop", "mug", "clock"],
  "anchors": ["steam", "screenCentre", "clockFace"],
  "params": {
    "laptop": {"default": {}, "doc": "options passed to laptop.build"},
    "mug": {"default": {}, "doc": "options passed to coffee-mug.build"},
    "clock": {"default": {}, "doc": "options passed to desk-clock.build"},
    "mat": {"default": true, "doc": "draw the desk mat (keep it >= 80x64 when the frame is portrait and the mat edge would show)"},
    "matSize": {"default": [30, 22], "doc": "mat width, depth"},
    "renderer": {"default": null, "doc": "passed through for texture anisotropy"}
  },
  "api": ["laptop", "mug", "clock"],
  "uses": ["laptop", "coffee-mug", "desk-clock"]
};

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const renderer = opts.renderer;

  const rig = new THREE.Group();
  rig.name = 'deskRig';
  parts.deskRig = rig;

  if (opts.mat !== false) {
    const [mw, md] = opts.matSize || [30, 22];
    const mat = new THREE.Mesh(
      new RoundedBoxGeometry(mw, 0.06, md, 2, 0.03),
      material({ color: 0x14171d, metalness: 0, roughness: 0.97 }),
    );
    mat.position.y = 0.03;
    add(rig, mat, 'deskMat', { shadow: false });
  }
  const lift = opts.mat !== false ? 0.06 : 0;

  const laptop = buildLaptop({ renderer, ...(opts.laptop || {}) });
  laptop.object.position.y = lift;
  add(rig, laptop.object, 'laptop', { shadow: null });

  const mug = buildMug({ renderer, ...(opts.mug || {}) });
  mug.object.position.set(-5.3, lift, 7.0);
  mug.object.rotation.y = THREE.MathUtils.degToRad(-35);
  add(rig, mug.object, 'mug', { shadow: null });

  const clock = buildClock({ renderer, ...(opts.clock || {}) });
  clock.object.position.set(5.4, lift, 6.7);
  clock.object.rotation.y = THREE.MathUtils.degToRad(-14);
  add(rig, clock.object, 'clock', { shadow: null });

  for (const child of [laptop, mug, clock]) framed.push(...child.framed);

  rig.updateMatrixWorld(true);
  const world = (built, v) => built.object.localToWorld(v.clone());
  return {
    object: rig,
    parts: { ...parts, ...laptop.parts, ...mug.parts, ...clock.parts },
    framed,
    materials: { ...laptop.materials, ...mug.materials, ...clock.materials },
    laptop,
    mug,
    clock,
    /* rig space, valid while the children stay where the scene put them */
    anchors: {
      steam: world(mug, mug.anchors.steam),
      screenCentre: laptop.parts.lidPivot.localToWorld(laptop.anchors.screenCentre.clone()),
      clockFace: world(clock, clock.anchors.face),
    },
  };
}
