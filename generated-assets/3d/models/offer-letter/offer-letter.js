/**
 * Offer letter: an A4 sheet standing upright with its top-right corner folded
 * over, dark ink bars (no words) and a red wax seal with two ribbon tails.
 * The page is a dense grid, so setBend() can curl it; the seal is its own part
 * so a frame can drop, stamp or peel it. First built for project-nhbe5dnh
 * frame 01.
 *
 *   import { build } from '@assets/models/offer-letter/offer-letter.js';
 *   const letter = build({ renderer });
 *   scene.add(letter.object);
 *   letter.setBend(0.6, time);                 // subtle curl + a slow ripple
 *   letter.parts.seal.position.copy(letter.anchors.seal);
 *   letter.parts.seal.position.z += letter.bendZ(x, y);   // ride the curl
 */

import * as THREE from 'three';
import { bars, canvasTexture, hash01, makeCanvas, material, materials, partRegistry } from '@assets/_lib/kit.js';

export const meta = {
  "id": "offer-letter",
  "name": "Offer letter with wax seal",
  "kind": "model",
  "version": 1,
  "description": "An upright A4 letter (8.4 x 11.9) with a folded top-right corner, dark ink bars instead of words, a signature stroke and a red wax seal with ribbon tails; the page bends through setBend() and the seal is a separate part that can be dropped or stamped.",
  "tags": ["letter", "offer", "job", "document", "paper", "contract", "seal", "wax", "certificate", "hiring", "career", "mail"],
  "size": [8.4, 11.88, 0.4],
  "parts": ["letter", "page", "pageBack", "flap", "seal", "sealBody", "emblem", "ribbons"],
  "anchors": ["seal", "centre", "top"],
  "params": {
    "width": {"default": 8.4, "doc": "page width (A4 = 8.4 library units)"},
    "height": {"default": 11.88, "doc": "page height"},
    "fold": {"default": 1.9, "doc": "leg length of the folded top-right corner; 0 = no fold"},
    "segments": {"default": [28, 40], "doc": "page grid used by setBend"},
    "sealAt": {"default": [1.9, 2.5], "doc": "seal centre on the page, x from the centre line, y from the bottom edge"},
    "sealRadius": {"default": 1.25, "doc": "wax seal radius"},
    "ink": {"default": null, "doc": "function (ctx, w, h) painting the page face (1024 x 1448 canvas); null = letterhead, paragraph bars and a signature"},
    "renderer": {"default": null, "doc": "WebGLRenderer, only for texture anisotropy"},
    "materials": {"default": {}, "doc": "overrides by name: paper, paperBack, flap, wax, emblem, ribbon"}
  },
  "api": ["setBend(k 0..1, time)", "bendZ(x, y) -> z offset of the page at page point (x, y)", "dims = { w, h, fold, sealRadius, sealHeight }"],
  "uses": []
};

const INK = '#1d2230';

/** Default face: a letterhead mark, a date bar, an address block, three
 *  paragraphs, a highlighted terms row, a signature stroke and a faint ring
 *  where the seal sits. Shapes only, so it fits any language. */
function paintLetter(g, w, h, sealUV, foldPx) {
  g.fillStyle = '#f4efe4';
  g.fillRect(0, 0, w, h);
  // Paper fibre: faint speckle and a slight warm vignette.
  for (let i = 0; i < 3800; i += 1) {
    const v = hash01(i, 3);
    g.fillStyle = v > 0.5 ? 'rgba(120,100,70,0.05)' : 'rgba(255,255,255,0.10)';
    g.fillRect(hash01(i, 4) * w, hash01(i, 5) * h, 1 + hash01(i, 6) * 2, 1 + hash01(i, 7) * 2);
  }
  const vg = g.createRadialGradient(w / 2, h / 2, h * 0.3, w / 2, h / 2, h * 0.75);
  vg.addColorStop(0, 'rgba(0,0,0,0)');
  vg.addColorStop(1, 'rgba(110,80,40,0.10)');
  g.fillStyle = vg;
  g.fillRect(0, 0, w, h);

  // Letterhead: a round mark, a heavy bar and a hairline rule.
  g.fillStyle = '#b4522a';
  g.beginPath(); g.arc(120, 130, 46, 0, Math.PI * 2); g.fill();
  g.fillStyle = '#f4efe4';
  g.beginPath(); g.arc(120, 130, 20, 0, Math.PI * 2); g.fill();
  bars(g, 190, 96, [360], 64, INK);
  bars(g, 190, 150, [240], 34, '#6a6f7c');
  g.fillStyle = '#b4522a';
  g.fillRect(80, 214, w - 160 - foldPx * 0.6, 5);

  // Date, right aligned but clear of the fold.
  bars(g, w - 80 - 200 - foldPx * 0.3, 262, [200], 34, '#6a6f7c');
  // Address block.
  bars(g, 80, 330, [300, 250, 280], 36, '#3b4150');

  // Salutation + paragraphs.
  bars(g, 80, 490, [220], 40, INK);
  let y = 560;
  for (const [n, seed] of [[5, 11], [4, 12], [5, 13]]) {
    const widths = [];
    for (let i = 0; i < n; i += 1) widths.push(i === n - 1 ? 380 + hash01(i, seed) * 260 : w - 160 - hash01(i, seed) * 40);
    bars(g, 80, y, widths, 34, INK);
    y += n * 34 + 42;
  }

  // Terms row: three boxed key figures (the numbers an offer is read for).
  for (let i = 0; i < 3; i += 1) {
    const x = 80 + i * 292;
    g.strokeStyle = '#b4522a';
    g.lineWidth = 4;
    g.beginPath(); g.roundRect(x, y + 6, 262, 110, 14); g.stroke();
    bars(g, x + 24, y + 30, [120], 30, '#6a6f7c');
    bars(g, x + 24, y + 66, [180], 44, INK);
  }
  y += 170;

  bars(g, 80, y, [w - 180, 520], 34, INK);

  // Signature stroke, left; seal target ring, where the seal comes to rest.
  g.strokeStyle = '#1d2a6b';
  g.lineWidth = 5;
  g.lineCap = 'round';
  g.beginPath();
  const sy = h - 230;
  g.moveTo(90, sy);
  g.bezierCurveTo(140, sy - 90, 180, sy + 60, 220, sy - 20);
  g.bezierCurveTo(250, sy - 70, 270, sy + 30, 320, sy - 10);
  g.bezierCurveTo(360, sy - 40, 390, sy + 10, 450, sy - 30);
  g.stroke();
  g.fillStyle = INK;
  g.fillRect(80, sy + 40, 340, 3);
  bars(g, 80, sy + 64, [220], 30, '#6a6f7c');

  const [su, sv] = sealUV;
  g.strokeStyle = 'rgba(160,30,26,0.35)';
  g.lineWidth = 3;
  g.setLineDash([10, 9]);
  g.beginPath(); g.arc(su * w, (1 - sv) * h, 118, 0, Math.PI * 2); g.stroke();
  g.setLineDash([]);
}

/** Flat triangle a-b-c, subdivided n times so it can bend with the page. */
function triangleGrid(a, b, c, n) {
  const pos = [];
  const uv = [];
  const index = [];
  const row = [];
  let k = 0;
  for (let i = 0; i <= n; i += 1) {
    row.push(k);
    for (let j = 0; j <= n - i; j += 1) {
      const u = i / n;
      const v = j / n;
      const x = a.x + (b.x - a.x) * u + (c.x - a.x) * v;
      const y = a.y + (b.y - a.y) * u + (c.y - a.y) * v;
      pos.push(x, y, 0);
      uv.push(u, v);
      k += 1;
    }
  }
  for (let i = 0; i < n; i += 1) {
    for (let j = 0; j < n - i; j += 1) {
      const p = row[i] + j;
      const q = row[i + 1] + j;
      index.push(p, q, p + 1);
      if (j < n - i - 1) index.push(p + 1, q, q + 1);
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setIndex(index);
  geo.computeVertexNormals();
  return geo;
}

/** A seal rim that is not a perfect circle: wax spreads unevenly. */
function sealGeometry(r, height) {
  const profile = [
    [0.001, 0], [r * 0.96, 0], [r * 1.0, height * 0.18], [r * 1.02, height * 0.46],
    [r * 0.95, height * 0.78], [r * 0.82, height * 0.96], [r * 0.7, height], [0.001, height],
  ].map(([x, y]) => new THREE.Vector2(x, y));
  const geo = new THREE.LatheGeometry(profile, 56);
  const p = geo.attributes.position;
  for (let i = 0; i < p.count; i += 1) {
    const x = p.getX(i);
    const z = p.getZ(i);
    const rad = Math.hypot(x, z);
    if (rad < r * 0.6) continue;
    const a = Math.atan2(z, x);
    const wobble = 1 + 0.05 * Math.sin(a * 5 + 0.7) + 0.035 * Math.sin(a * 11 + 2.1) + 0.02 * Math.sin(a * 17);
    p.setX(i, x * wobble);
    p.setZ(i, z * wobble);
  }
  geo.translate(0, -height / 2, 0);      // centred, like a physics cylinder
  geo.computeVertexNormals();
  return geo;
}

function starShape(outer, inner, points = 8) {
  const s = new THREE.Shape();
  for (let i = 0; i < points * 2; i += 1) {
    const a = (i / (points * 2)) * Math.PI * 2 + Math.PI / 2;
    const r = i % 2 ? inner : outer;
    if (i === 0) s.moveTo(Math.cos(a) * r, Math.sin(a) * r);
    else s.lineTo(Math.cos(a) * r, Math.sin(a) * r);
  }
  s.closePath();
  return s;
}

function ribbonShape(width, length, notch) {
  const s = new THREE.Shape();
  s.moveTo(-width / 2, 0);
  s.lineTo(width / 2, 0);
  s.lineTo(width / 2, -length);
  s.lineTo(0, -length + notch);
  s.lineTo(-width / 2, -length);
  s.closePath();
  return s;
}

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const w = opts.width ?? 8.4;
  const h = opts.height ?? 11.88;
  const fold = opts.fold ?? 1.9;
  const [segX, segY] = opts.segments ?? [28, 40];
  const [sealX, sealY] = opts.sealAt ?? [1.9, 2.5];
  const sealR = opts.sealRadius ?? 1.25;
  const sealH = sealR * 0.3;
  const hw = w / 2;

  // Face texture.
  const cw = 1024;
  const ch = Math.round(cw * (h / w));
  const face = makeCanvas(cw, ch);
  const paint = opts.ink ?? ((g, pw, ph) => paintLetter(g, pw, ph, [(sealX + hw) / w, sealY / h], (fold / w) * pw));
  paint(face.getContext('2d'), cw, ch);
  const faceTex = canvasTexture(face, opts.renderer);

  const mat = materials({
    paper: (o) => material({ color: 0xd8d2c4, map: faceTex, metalness: 0, roughness: 0.82, shadowSide: THREE.DoubleSide, ...o }),
    paperBack: (o) => material({ color: 0xc4bdae, metalness: 0, roughness: 0.88, side: THREE.BackSide, ...o }),
    flap: (o) => material({ color: 0xc9c2b2, metalness: 0, roughness: 0.86, side: THREE.DoubleSide, ...o }),
    wax: (o) => material({ color: 0x8e1418, emissive: 0xff3322, emissiveIntensity: 0, metalness: 0, roughness: 0.32, clearcoat: 0.6, clearcoatRoughness: 0.35, ...o }, { physical: true }),
    emblem: (o) => material({ color: 0xa81c1f, metalness: 0, roughness: 0.4, ...o }),
    ribbon: (o) => material({ color: 0x6d1216, metalness: 0.05, roughness: 0.55, side: THREE.DoubleSide, ...o }),
  }, opts.materials);

  const letter = new THREE.Group();
  letter.name = 'letter';
  parts.letter = letter;

  // Page grid, bottom edge on y = 0, the fold corner clipped onto the fold line.
  const pageGeo = new THREE.PlaneGeometry(w, h, segX, segY);
  pageGeo.translate(0, h / 2, 0);
  const fl = hw + h - fold;               // fold line: x + y = fl
  {
    const p = pageGeo.attributes.position;
    const uv = pageGeo.attributes.uv;
    for (let i = 0; i < p.count; i += 1) {
      let x = p.getX(i);
      let y = p.getY(i);
      const over = x + y - fl;
      if (fold > 0 && over > 0) { x -= over / 2; y -= over / 2; p.setXY(i, x, y); }
      uv.setXY(i, (x + hw) / w, y / h);
    }
    pageGeo.computeVertexNormals();
  }
  const page = add(letter, new THREE.Mesh(pageGeo, mat.paper), 'page', { framed: true });
  page.frustumCulled = false;
  const back = add(letter, new THREE.Mesh(pageGeo, mat.paperBack), 'pageBack', { shadow: false });
  back.frustumCulled = false;

  // The folded-over corner: the cut triangle mirrored across the fold line.
  let flapGeo = null;
  if (fold > 0) {
    flapGeo = triangleGrid(
      new THREE.Vector2(hw - fold, h), new THREE.Vector2(hw, h - fold), new THREE.Vector2(hw - fold, h - fold), 8,
    );
    const flap = add(letter, new THREE.Mesh(flapGeo, mat.flap), 'flap');
    flap.frustumCulled = false;
  }
  const pageBase = pageGeo.attributes.position.array.slice();
  const flapBase = flapGeo ? flapGeo.attributes.position.array.slice() : null;

  // Wax seal: centred like a cylinder body, axis along its local y. Rotated so
  // the face points out of the page (+z); ribbons run down the page.
  const seal = new THREE.Group();
  seal.name = 'seal';
  const sealBody = add(seal, new THREE.Mesh(sealGeometry(sealR, sealH), mat.wax), 'sealBody');
  const ring = add(seal, new THREE.Mesh(new THREE.TorusGeometry(sealR * 0.66, 0.05, 8, 48), mat.emblem), 'sealRing');
  ring.rotation.x = Math.PI / 2;
  ring.position.y = sealH / 2 - 0.01;
  const emblemGeo = new THREE.ExtrudeGeometry(starShape(sealR * 0.46, sealR * 0.22), {
    depth: 0.06, bevelEnabled: true, bevelThickness: 0.03, bevelSize: 0.03, bevelSegments: 2,
  });
  emblemGeo.rotateX(-Math.PI / 2);
  const emblem = add(seal, new THREE.Mesh(emblemGeo, mat.emblem), 'emblem');
  emblem.position.y = sealH / 2 - 0.03;
  const ribbons = new THREE.Group();
  const ribbonGeo = new THREE.ExtrudeGeometry(ribbonShape(0.6, 2.2, 0.42), { depth: 0.035, bevelEnabled: false });
  ribbonGeo.rotateX(-Math.PI / 2);       // shape -y -> +z (down the page)
  for (const [i, yaw] of [[0, 0.3], [1, -0.26]]) {
    const r = new THREE.Mesh(ribbonGeo, mat.ribbon);
    r.name = `ribbon${i}`;
    r.castShadow = true;
    r.receiveShadow = true;
    r.rotation.y = yaw;
    r.position.set(i ? 0.25 : -0.25, -sealH / 2 + 0.012, 0.2);
    ribbons.add(r);
  }
  add(seal, ribbons, 'ribbons');
  seal.rotation.x = Math.PI / 2;
  const sealRest = new THREE.Vector3(sealX, sealY, sealH / 2 + 0.03);
  seal.position.copy(sealRest);
  add(letter, seal, 'seal', { shadow: null });

  /** Out-of-page offset at page point (x, y) for bend k: a cylindrical curl
   *  across the width, the folded corner lifting a little more, and a slow
   *  travelling ripple. */
  let bendK = 0;
  let bendT = 0;
  function bendZ(x, y) {
    if (bendK === 0) return 0;
    const u = x / hw;
    const v = y / h;
    const curl = 0.55 * u * u;
    const lift = 0.45 * Math.max(0, u) * v * v * v;
    const ripple = 0.1 * Math.sin(2.4 * u + 3.1 * v - bendT * 1.7);
    return bendK * (curl + lift + ripple);
  }

  function deform(geo, base, dz = 0) {
    const p = geo.attributes.position;
    for (let i = 0; i < p.count; i += 1) {
      const x = base[i * 3];
      const y = base[i * 3 + 1];
      p.setZ(i, base[i * 3 + 2] + dz + bendZ(x, y));
    }
    p.needsUpdate = true;
    geo.computeVertexNormals();
  }

  function setBend(k = 0, time = 0) {
    bendK = k;
    bendT = time;
    deform(pageGeo, pageBase);
    if (flapGeo) deform(flapGeo, flapBase, 0.018);
  }
  setBend(0);

  return {
    object: letter,
    parts,
    framed,
    anchors: {
      seal: sealRest.clone(),
      centre: new THREE.Vector3(0, h / 2, 0),
      top: new THREE.Vector3(0, h, 0),
    },
    materials: mat,
    setBend,
    bendZ,
    dims: { w, h, fold, sealRadius: sealR, sealHeight: sealH },
  };
}
