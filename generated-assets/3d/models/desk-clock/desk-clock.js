/**
 * Desk clock: rounded LED alarm clock with a live canvas face (unlit "88 88"
 * ghost segments, blinking colon, AM badge, alarm bell). First built for
 * project-rk5uyuar frame 01, where 08:59 turned 09:00 on the alert beat.
 */

import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { canvasTexture, makeCanvas, material, materials, partRegistry } from '../../_lib/kit.js';

export const meta = {
  "id": "desk-clock",
  "name": "LED desk clock",
  "kind": "model",
  "version": 1,
  "description": "Rounded alarm clock with an LED face drawn on a canvas; setTime('09:00') and a blinking colon for deadline / morning / time-pressure beats.",
  "tags": ["clock", "alarm", "time", "deadline", "morning", "schedule", "desk", "led", "hour", "late"],
  "size": [3.3, 1.6, 1.4],
  "parts": ["clock", "clockBody", "clockDisplay"],
  "anchors": ["face"],
  "params": {
    "time": {"default": "08:59", "doc": "HH:MM shown on the face"},
    "suffix": {"default": "AM", "doc": "small badge text; '' hides it"},
    "ledColor": {"default": "#ff8a5c", "doc": "segment colour"},
    "alarm": {"default": true, "doc": "draw the alarm bell"},
    "materials": {"default": {}, "doc": "overrides by name: body"}
  },
  "api": ["setTime(label, colonOn = true)"],
  "uses": []
};

const MONO = 'Consolas, "Cascadia Mono", "Courier New", monospace';
const UI_FONT = '"Segoe UI", "Helvetica Neue", Arial, sans-serif';

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const mat = materials({
    body: (o) => material({ color: 0x1b1d22, metalness: 0.35, roughness: 0.5, ...o }),
  }, opts.materials);
  const led = opts.ledColor || '#ff8a5c';
  const suffix = opts.suffix ?? 'AM';

  const canvas = makeCanvas(512, 192);
  const texture = canvasTexture(canvas, opts.renderer);
  let drawn = null;
  const setTime = (label, colon = true) => {
    const key = `${label}|${colon}`;
    if (key === drawn) return;
    drawn = key;
    const g = canvas.getContext('2d');
    g.fillStyle = '#050608';
    g.fillRect(0, 0, 512, 192);
    g.textBaseline = 'middle';
    g.font = `600 118px ${MONO}`;
    g.globalAlpha = 0.08;
    g.fillStyle = led;
    g.fillText('88 88', 34, 100);           // unlit segments, as on a real LED face
    g.globalAlpha = 1;
    g.fillText(colon ? label : label.replace(':', ' '), 34, 100);
    if (suffix) {
      g.font = `700 44px ${UI_FONT}`;
      g.fillText(suffix, 404, 70);
    }
    if (opts.alarm !== false) {
      g.globalAlpha = 0.55;
      g.beginPath();
      g.arc(440, 140, 16, Math.PI, 0);
      g.lineTo(460, 156);
      g.lineTo(420, 156);
      g.closePath();
      g.fill();
      g.globalAlpha = 1;
    }
    texture.needsUpdate = true;
  };
  setTime(opts.time || '08:59');

  const clock = new THREE.Group();
  clock.name = 'clock';
  parts.clock = clock;

  const body = new THREE.Mesh(new RoundedBoxGeometry(3.3, 1.45, 1.3, 4, 0.22), mat.body);
  body.position.y = 0.74;
  body.rotation.x = THREE.MathUtils.degToRad(-8);
  add(clock, body, 'clockBody', { framed: true });

  const face = new THREE.Mesh(
    new THREE.PlaneGeometry(2.85, 1.07),
    new THREE.MeshBasicMaterial({ map: texture, toneMapped: false }),
  );
  face.position.set(0, 0, 0.656);
  add(body, face, 'clockDisplay', { shadow: false });
  mat.face = face.material;

  return {
    object: clock,
    parts,
    framed,
    materials: mat,
    anchors: { face: new THREE.Vector3(0, 0.74, 0.7) },
    setTime,
  };
}
