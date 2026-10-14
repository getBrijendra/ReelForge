/**
 * Tally counter: a palm-sized dark-metal hand counter with a four-wheel cream
 * number drum behind a glass window, a brass thumb lever on top and a knurled
 * reset knob on the side. setCount(n) rolls the wheels like an odometer (a
 * fractional n is mid-roll), setPress(k) pushes the lever down. First built
 * for project-5zf8kym8 frame 01.
 *
 *   import { build } from '@assets/models/tally-counter/tally-counter.js';
 *   const counter = build({ renderer });
 *   scene.add(counter.object);
 *   counter.setCount(978.4);     // wheels show 0978 with the units wheel 40 % into 9
 *   counter.setPress(1);         // lever fully down
 */

import * as THREE from 'three';
import { material, materials, partRegistry, canvasTexture, makeCanvas } from '@assets/_lib/kit.js';

export const meta = {
  "id": "tally-counter",
  "name": "Mechanical tally counter",
  "kind": "model",
  "version": 1,
  "description": "A palm-sized dark gunmetal hand tally counter: four cream digit wheels behind a glass window that roll like an odometer, a brass thumb lever on top and a knurled reset knob on the side.",
  "tags": ["counter", "tally", "clicker", "counting", "number", "odometer", "habit", "tracking", "score", "metric", "repetition", "hand tool"],
  "size": [3.0, 3.1, 1.3],
  "parts": ["counter", "body", "bezel", "glass", "cavity", "wheel0", "wheel1", "wheel2", "wheel3", "leverPivot", "lever", "thumbPad", "spring", "knob", "feet"],
  "anchors": ["base", "top", "window", "leverTip"],
  "params": {
    "digits": {"default": 4, "doc": "number of digit wheels (1-6)"},
    "count": {"default": 0, "doc": "starting value; setCount() changes it"},
    "renderer": {"default": null, "doc": "WebGLRenderer, for texture anisotropy"},
    "materials": {"default": {}, "doc": "overrides by name: body, steel, brass, drum, cavity, rubber, glass"}
  },
  "api": ["setCount(n)", "setPress(k 0..1)", "digits"],
  "uses": []
};

/** Digit strip for one wheel: ten digits laid round the circumference. */
function digitTexture(renderer, ink) {
  const cell = 128;
  const c = makeCanvas(cell * 10, 192);
  const g = c.getContext('2d');
  g.fillStyle = '#efe3c4';
  g.fillRect(0, 0, c.width, c.height);
  // Hairlines between the cells, like printed wheel stock.
  g.fillStyle = 'rgba(60,45,25,0.18)';
  for (let d = 0; d <= 10; d += 1) g.fillRect(d * cell - 1, 0, 2, c.height);
  g.fillStyle = ink;
  g.font = `700 ${Math.round(cell * 0.86)}px "Segoe UI", "Helvetica Neue", Arial, sans-serif`;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  for (let d = 0; d < 10; d += 1) {
    // u runs round the wheel and v along its axle, so each digit is drawn
    // turned a quarter: its height lies along the circumference.
    g.save();
    g.translate((d + 0.5) * cell, c.height / 2);
    g.rotate(-Math.PI / 2);
    g.fillText(String(d), 0, cell * 0.04);
    g.restore();
  }
  const t = canvasTexture(c, renderer);
  t.wrapS = THREE.RepeatWrapping;
  return t;
}

function roundedRect(shape, x0, y0, x1, y1, r) {
  shape.moveTo(x0 + r, y0);
  shape.lineTo(x1 - r, y0);
  shape.quadraticCurveTo(x1, y0, x1, y0 + r);
  shape.lineTo(x1, y1 - r);
  shape.quadraticCurveTo(x1, y1, x1 - r, y1);
  shape.lineTo(x0 + r, y1);
  shape.quadraticCurveTo(x0, y1, x0, y1 - r);
  shape.lineTo(x0, y0 + r);
  shape.quadraticCurveTo(x0, y0, x0 + r, y0);
  return shape;
}

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const DIGITS = Math.max(1, Math.min(6, Math.round(opts.digits ?? 4)));

  // Body: 6.5 x 5.5 x 2.9 cm.
  const W = 2.6;
  const H = 2.2;
  const D = 1.15;
  const BEVEL = 0.08;
  const FOOT = 0.06;                      // rubber feet lift the body off the ground
  const WIN = { x0: -0.95, x1: 0.95, y0: 1.06, y1: 1.66, r: 0.12 };
  const WHEEL = { r: 0.42, w: (WIN.x1 - WIN.x0 - 0.12) / DIGITS - 0.04 };

  const mat = materials({
    body: (o) => material({ color: 0x2b2f36, metalness: 0.72, roughness: 0.36, ...o }),
    steel: (o) => material({ color: 0xa9adb3, metalness: 0.9, roughness: 0.27, ...o }),
    brass: (o) => material({ color: 0xb8893a, metalness: 0.85, roughness: 0.32, ...o }),
    drum: (o) => material({ color: 0xffffff, map: digitTexture(opts.renderer, '#1b1712'), metalness: 0, roughness: 0.55, ...o }),
    cavity: (o) => material({ color: 0x0b0c0f, metalness: 0.2, roughness: 0.8, ...o }),
    rubber: (o) => material({ color: 0x121214, metalness: 0, roughness: 0.95, ...o }),
    glass: (o) => material({
      color: 0xffffff, metalness: 0, roughness: 0.04, transmission: 0, transparent: true, opacity: 0.16,
      clearcoat: 1, clearcoatRoughness: 0.05, depthWrite: false, ...o,
    }, { physical: true }),
  }, opts.materials);

  const counter = new THREE.Group();
  counter.name = 'counter';
  parts.counter = counter;

  // Everything below is built on a "floor" at y = FOOT.
  const shell = new THREE.Group();
  shell.position.y = FOOT;
  counter.add(shell);

  // --- body: rounded block with the window cut through it -----------------
  const outline = roundedRect(new THREE.Shape(), -W / 2, 0, W / 2, H, 0.55);
  outline.holes.push(roundedRect(new THREE.Path(), WIN.x0, WIN.y0, WIN.x1, WIN.y1, WIN.r));
  const bodyGeo = new THREE.ExtrudeGeometry(outline, {
    depth: D - 2 * BEVEL, bevelEnabled: true, bevelThickness: BEVEL, bevelSize: BEVEL,
    bevelSegments: 4, curveSegments: 24,
  });
  bodyGeo.translate(0, 0, -(D - 2 * BEVEL) / 2);
  add(shell, new THREE.Mesh(bodyGeo, mat.body), 'body', { framed: true });

  // Dark cavity behind the wheels so the gaps between them read as depth.
  const cavity = add(shell, new THREE.Mesh(
    new THREE.BoxGeometry(WIN.x1 - WIN.x0 + 0.1, WIN.y1 - WIN.y0 + 0.1, 0.06), mat.cavity), 'cavity');
  cavity.position.set(0, (WIN.y0 + WIN.y1) / 2, -D / 2 + 0.16);

  // Steel bezel round the window, proud of the face.
  const bezelShape = roundedRect(new THREE.Shape(), WIN.x0 - 0.12, WIN.y0 - 0.12, WIN.x1 + 0.12, WIN.y1 + 0.12, WIN.r + 0.1);
  bezelShape.holes.push(roundedRect(new THREE.Path(), WIN.x0, WIN.y0, WIN.x1, WIN.y1, WIN.r));
  const bezelGeo = new THREE.ExtrudeGeometry(bezelShape, {
    depth: 0.04, bevelEnabled: true, bevelThickness: 0.025, bevelSize: 0.025, bevelSegments: 3, curveSegments: 16,
  });
  const bezel = add(shell, new THREE.Mesh(bezelGeo, mat.steel), 'bezel');
  bezel.position.z = D / 2 - 0.01;

  const glass = add(shell, new THREE.Mesh(
    new THREE.PlaneGeometry(WIN.x1 - WIN.x0, WIN.y1 - WIN.y0), mat.glass), 'glass', { shadow: false });
  glass.position.set(0, (WIN.y0 + WIN.y1) / 2, D / 2 + 0.035);
  glass.renderOrder = 2;

  // --- digit wheels ---------------------------------------------------------
  const wheelGeo = new THREE.CylinderGeometry(WHEEL.r, WHEEL.r, WHEEL.w, 48, 1);
  wheelGeo.rotateZ(-Math.PI / 2);          // axle along x
  const wheels = [];
  const pitch = WHEEL.w + 0.04;
  const wheelY = (WIN.y0 + WIN.y1) / 2;
  const wheelZ = D / 2 - WHEEL.r - 0.03;
  for (let i = 0; i < DIGITS; i += 1) {
    const wheel = add(shell, new THREE.Mesh(wheelGeo, mat.drum), `wheel${i}`);
    // wheel0 is the leftmost (most significant).
    wheel.position.set(-((DIGITS - 1) * pitch) / 2 + i * pitch, wheelY, wheelZ);
    wheels.push(wheel);
  }
  // Steel axle collars between wheels.
  for (let i = 0; i <= DIGITS; i += 1) {
    const collar = new THREE.Mesh(new THREE.CylinderGeometry(WHEEL.r * 0.55, WHEEL.r * 0.55, 0.03, 24), mat.steel);
    collar.rotation.z = Math.PI / 2;
    collar.position.set(-((DIGITS - 1) * pitch) / 2 + (i - 0.5) * pitch, wheelY, wheelZ);
    shell.add(collar);
  }

  // --- lever: hinged at the top-left, thumb pad over the right --------------
  const LEVER_REST = THREE.MathUtils.degToRad(13);
  const pivot = add(shell, new THREE.Group(), 'leverPivot', { shadow: null });
  pivot.position.set(-0.78, H + BEVEL + 0.1, 0);
  const hinge = new THREE.Mesh(new THREE.CylinderGeometry(0.12, 0.12, 0.62, 20), mat.brass);
  hinge.rotation.x = Math.PI / 2;
  pivot.add(hinge);
  const armLen = 1.75;
  const arm = add(pivot, new THREE.Mesh(new THREE.BoxGeometry(armLen, 0.11, 0.5), mat.brass), 'lever');
  arm.position.set(armLen / 2, 0.02, 0);
  const pad = add(pivot, new THREE.Mesh(new THREE.CylinderGeometry(0.34, 0.36, 0.13, 32), mat.brass), 'thumbPad');
  pad.position.set(armLen - 0.12, 0.1, 0);
  const dome = new THREE.Mesh(new THREE.SphereGeometry(0.34, 32, 12, 0, Math.PI * 2, 0, Math.PI * 0.18), mat.brass);
  dome.position.set(armLen - 0.12, 0.1 - 0.34 * Math.cos(Math.PI * 0.18) + 0.065, 0);
  pivot.add(dome);
  // Hinge block on the body.
  const block = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.16, 0.7), mat.steel);
  block.position.set(-0.78, H + BEVEL + 0.02, 0);
  shell.add(block);
  // Spring post under the pad: stretches as the lever rises.
  const spring = add(shell, new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.07, 1, 12), mat.steel), 'spring');
  const springX = pivot.position.x + armLen - 0.35;
  spring.position.x = springX;

  // --- reset knob on the right flank ----------------------------------------
  const knob = add(shell, new THREE.Group(), 'knob', { shadow: null });
  const knurl = new THREE.Mesh(new THREE.CylinderGeometry(0.24, 0.24, 0.2, 28), mat.steel);
  knurl.rotation.z = Math.PI / 2;
  knob.add(knurl);
  for (let i = 0; i < 28; i += 1) {
    const rib = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.03, 0.03), mat.steel);
    const a = (i / 28) * Math.PI * 2;
    rib.position.set(0, Math.cos(a) * 0.245, Math.sin(a) * 0.245);
    rib.rotation.x = a;
    knob.add(rib);
  }
  const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.1, 0.1, 0.12, 16), mat.steel);
  stem.rotation.z = Math.PI / 2;
  stem.position.x = -0.13;
  knob.add(stem);
  knob.position.set(W / 2 + BEVEL + 0.17, wheelY, 0);
  knob.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });

  // Two front screws and the rubber feet.
  for (const sx of [-0.85, 0.85]) {
    const screw = new THREE.Mesh(new THREE.CylinderGeometry(0.075, 0.075, 0.04, 16), mat.steel);
    screw.rotation.x = Math.PI / 2;
    screw.position.set(sx, 0.42, D / 2 + 0.01);
    shell.add(screw);
  }
  const feet = add(counter, new THREE.Group(), 'feet', { shadow: null });
  for (const fx of [-0.8, 0.8]) {
    const foot = new THREE.Mesh(new THREE.BoxGeometry(0.6, FOOT, D * 0.8), mat.rubber);
    foot.position.set(fx, FOOT / 2, 0);
    foot.receiveShadow = true;
    feet.add(foot);
  }

  shell.traverse((o) => { if (o.isMesh && o !== glass) { o.castShadow = true; o.receiveShadow = true; } });

  // --- api ------------------------------------------------------------------
  /** Odometer: each wheel shows floor(n / 10^place) % 10, and rolls into the
   *  next digit only while every wheel to its right is rolling past 9. */
  function setCount(n) {
    const value = Math.max(0, n);
    for (let i = 0; i < DIGITS; i += 1) {
      const place = DIGITS - 1 - i;
      const unit = Math.pow(10, place);
      const whole = Math.floor(value / unit);
      let digit = whole % 10;
      // How far the wheel to its right has gone past 9: that is this wheel's roll.
      const below = value - whole * unit;              // 0 .. unit
      const roll = place === 0 ? value - Math.floor(value) : Math.max(0, below - (unit - 1));
      digit += roll;
      // +0.5: the strip's cells start at the front, so centre the cell there.
      wheels[i].rotation.x = -((digit + 0.5) / 10) * Math.PI * 2;
    }
  }

  function setPress(k) {
    const press = Math.max(0, Math.min(1, k));
    pivot.rotation.z = LEVER_REST * (1 - press) - THREE.MathUtils.degToRad(1.5) * press;
    // Spring from the body top to the underside of the arm at its x.
    const top = H + BEVEL;
    const armY = pivot.position.y + Math.sin(pivot.rotation.z) * (springX - pivot.position.x) - 0.04;
    const len = Math.max(0.02, armY - top);
    spring.scale.y = len;
    spring.position.y = top + len / 2;
  }

  setCount(opts.count ?? 0);
  setPress(0);

  const tip = new THREE.Vector3(pivot.position.x + armLen - 0.12, 0, 0);
  return {
    object: counter,
    parts,
    framed,
    anchors: {
      base: new THREE.Vector3(0, 0, 0),
      top: new THREE.Vector3(0, FOOT + H + BEVEL, 0),
      window: new THREE.Vector3(0, FOOT + wheelY, D / 2 + 0.04),
      leverTip: tip.setY(FOOT + pivot.position.y + 0.2),
    },
    materials: mat,
    setCount,
    setPress,
    digits: DIGITS,
    dims: { w: W + 2 * BEVEL, h: FOOT + H + BEVEL, d: D, foot: FOOT },
  };
}
