/**
 * Airport luggage trolley: a bent tubular-steel frame with a shallow ribbed
 * platform, a leaning backrest of thin rods, a blue plastic push handle with a
 * dead-man brake bar under it, two fixed rear wheels and two swivel casters at
 * the nose. Front faces +z (the platform nose), the handle is at -z.
 * First built for project-whv83cfv frame 01.
 *
 *   import { build } from '@assets/models/airport-trolley/airport-trolley.js';
 *   const trolley = build();
 *   scene.add(trolley.object);
 *   trolley.setTravel(distance);          // rolls every wheel for a distance along +z
 *   trolley.setSwivel(rad);               // front casters (0 = trailing straight)
 *   suitcase.object.position.copy(trolley.anchors.platform);
 */

import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { material, materials, partRegistry } from '@assets/_lib/kit.js';

export const meta = {
  "id": "airport-trolley",
  "name": "Airport luggage trolley",
  "kind": "model",
  "version": 1,
  "description": "Tubular-steel airport baggage trolley with a shallow ribbed luggage platform, leaning rod backrest, blue plastic push handle with brake bar, fixed rear wheels and swivelling front casters; wheels roll with setTravel().",
  "tags": ["airport", "trolley", "luggage", "baggage", "cart", "travel", "arrivals", "terminal", "wheels", "journey", "trip", "flight"],
  "size": [24.4, 43.2, 42.6],
  "parts": ["trolley", "frameLeft", "frameRight", "nose", "crossbars", "backrest", "platform", "handle", "handleBar", "brakeBar", "wheelRL", "wheelRR", "casterFL", "casterFR", "wheelFL", "wheelFR"],
  "anchors": ["platform", "handle", "backrestBase", "contactRL", "contactRR", "contactFL", "contactFR"],
  "params": {
    "handleColor": {"default": "#2a5cb0", "doc": "plastic push-handle colour"},
    "width": {"default": 21, "doc": "rail-to-rail width (centre of the tubes)"},
    "materials": {"default": {}, "doc": "overrides by name: steel, handle, mat, rubber, hub, dark"}
  },
  "api": ["setTravel(distance)", "setSwivel(rad | [left, right])", "setBrake(k 0..1)"],
  "uses": []
};

export function build(opts = {}) {
  const { parts, framed, add } = partRegistry();
  const RAIL = (opts.width ?? 21) / 2;
  const TUBE = 0.72;
  const ROD = 0.34;

  const mat = materials({
    steel: (o) => material({ color: 0x9ea5af, metalness: 0.92, roughness: 0.24, ...o }),
    handle: (o) => material({ color: new THREE.Color(opts.handleColor ?? '#2a5cb0'), metalness: 0.0, roughness: 0.36, ...o }),
    mat: (o) => material({ color: 0x2a2d34, metalness: 0.0, roughness: 0.82, ...o }),
    rubber: (o) => material({ color: 0x19191c, metalness: 0.0, roughness: 0.78, ...o }),
    hub: (o) => material({ color: 0x8b929c, metalness: 0.6, roughness: 0.38, ...o }),
    dark: (o) => material({ color: 0x33363d, metalness: 0.5, roughness: 0.45, ...o }),
  }, opts.materials);

  const trolley = new THREE.Group();
  trolley.name = 'trolley';
  parts.trolley = trolley;

  // --- geometry of the frame -------------------------------------------------
  const CHASSIS_Y = 8.6;          // centre of the lower rails
  const PLATFORM_TOP = 10.2;
  const LEAN = 0.12;              // backrest runs back 0.12 per unit of rise
  const zAt = (y) => -15.8 - (y - 10) * LEAN;   // backrest line (tube centres)
  const HANDLE_Y = 41.4;
  const HANDLE_Z = zAt(HANDLE_Y) - 0.9;

  /* One continuous tube per side: nose lip, under the platform, round the heel
     and up the backrest to the handle. */
  const sideProfile = [
    [19.0, 13.2], [19.6, 11.6], [18.4, 9.3], [15.0, CHASSIS_Y], [0, CHASSIS_Y], [-12.0, CHASSIS_Y],
    [-15.0, 9.3], [zAt(13) + 0.1, 13], [zAt(24), 24], [zAt(35), 35], [zAt(39.6), 39.6], [HANDLE_Z, HANDLE_Y],
  ];
  for (const [side, sx] of [['frameLeft', -RAIL], ['frameRight', RAIL]]) {
    const curve = new THREE.CatmullRomCurve3(sideProfile.map(([z, y]) => new THREE.Vector3(sx, y, z)), false, 'catmullrom', 0.3);
    add(trolley, new THREE.Mesh(new THREE.TubeGeometry(curve, 160, TUBE, 14, false), mat.steel), side, { framed: true });
  }

  const tubeAcross = (y, z, r = TUBE, span = RAIL * 2, m = mat.steel) => {
    const mesh = new THREE.Mesh(new THREE.CylinderGeometry(r, r, span, 16), m);
    mesh.rotation.z = Math.PI / 2;
    mesh.position.set(0, y, z);
    return mesh;
  };

  // Nose bumper closes the U at the front; it is the platform's front lip.
  const nose = add(trolley, tubeAcross(13.2, 19.0), 'nose', { framed: true });
  for (const sx of [-RAIL, RAIL]) {
    const cap = new THREE.Mesh(new THREE.SphereGeometry(TUBE, 14, 10), mat.steel);
    cap.position.set(sx, 13.2, 19.0);
    add(trolley, cap, `noseJoint${sx < 0 ? 'L' : 'R'}`);
  }
  nose.userData.round = true;

  const cross = new THREE.Group();
  add(trolley, cross, 'crossbars');
  for (const z of [-12, -1, 11]) cross.add(tubeAcross(CHASSIS_Y, z, 0.6));
  for (const y of [20, 31]) cross.add(tubeAcross(y, zAt(y), 0.6));
  cross.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });

  // Backrest: thin vertical rods following the lean.
  const rest = new THREE.Group();
  add(trolley, rest, 'backrest');
  const RODS = 7;
  for (let i = 0; i < RODS; i += 1) {
    const x = lerp(-RAIL + 2.6, RAIL - 2.6, i / (RODS - 1));
    const a = new THREE.Vector3(x, 11.0, zAt(11));
    const b = new THREE.Vector3(x, 34.5, zAt(34.5));
    const rod = new THREE.Mesh(new THREE.TubeGeometry(new THREE.LineCurve3(a, b), 1, ROD, 8, false), mat.steel);
    rod.castShadow = true;
    rod.receiveShadow = true;
    rest.add(rod);
  }
  const topRail = tubeAcross(34.5, zAt(34.5), 0.5);
  topRail.castShadow = true;
  rest.add(topRail);

  // Platform: a shallow rubber-topped deck between the rails, ribbed lengthwise.
  const platform = new THREE.Group();
  add(trolley, platform, 'platform');
  const deckLen = 18.0 - (-14.6);
  const deck = new THREE.Mesh(new RoundedBoxGeometry(RAIL * 2 - 0.6, 1.1, deckLen, 3, 0.4), mat.mat);
  deck.position.set(0, PLATFORM_TOP - 0.55 - 0.25, (18.0 + -14.6) / 2);
  deck.castShadow = true;
  deck.receiveShadow = true;
  platform.add(deck);
  framed.push(deck);
  for (let i = 0; i < 9; i += 1) {
    const x = lerp(-RAIL + 2.2, RAIL - 2.2, i / 8);
    const rib = new THREE.Mesh(new RoundedBoxGeometry(0.9, 0.5, deckLen - 2.4, 2, 0.2), mat.mat);
    rib.position.set(x, PLATFORM_TOP - 0.25, deck.position.z + 0.3);
    rib.castShadow = true;
    rib.receiveShadow = true;
    platform.add(rib);
  }

  // Push handle: steel bar with a blue plastic sleeve and rounded end caps.
  const bar = add(trolley, tubeAcross(HANDLE_Y, HANDLE_Z, TUBE, RAIL * 2 + 1.4), 'handleBar', { framed: true });
  bar.userData.round = true;
  const sleeveLen = RAIL * 2 - 3.4;
  const sleeve = new THREE.Mesh(new THREE.CapsuleGeometry(1.45, sleeveLen, 6, 20), mat.handle);
  sleeve.rotation.z = Math.PI / 2;
  sleeve.position.set(0, HANDLE_Y, HANDLE_Z);
  add(trolley, sleeve, 'handle', { framed: true });
  for (const sx of [-RAIL - 0.7, RAIL + 0.7]) {
    const cap = new THREE.Mesh(new THREE.SphereGeometry(TUBE * 1.15, 14, 10), mat.dark);
    cap.position.set(sx, HANDLE_Y, HANDLE_Z);
    add(trolley, cap, `handleCap${sx < 0 ? 'L' : 'R'}`);
  }

  // Dead-man brake bar under the handle, on two short arms from the uprights.
  const brake = new THREE.Group();
  brake.position.set(0, 36.8, zAt(36.8));
  add(trolley, brake, 'brakeBar');
  const brakeBar = tubeAcross(0, 0, 0.55, RAIL * 2 - 2.0);
  brakeBar.position.set(0, -0.4, -3.6);
  brake.add(brakeBar);
  for (const sx of [-RAIL + 1.2, RAIL - 1.2]) {
    const arm = new THREE.Mesh(new THREE.TubeGeometry(new THREE.LineCurve3(
      new THREE.Vector3(sx, 0, 0), new THREE.Vector3(sx, -0.4, -3.6)), 1, 0.4, 8, false), mat.steel);
    brake.add(arm);
  }
  brake.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });

  // --- wheels ----------------------------------------------------------------
  /** A wheel that rolls about its local x axis: rubber tyre, hub and five
   *  spoke plates so the rotation reads. */
  function wheel(name, r, width) {
    const g = new THREE.Group();
    const tyreProfile = [];
    const inner = r * 0.62;
    const bevel = width * 0.32;
    for (let i = 0; i <= 10; i += 1) {
      const a = -Math.PI / 2 + (i / 10) * Math.PI;
      tyreProfile.push(new THREE.Vector2(r - bevel + Math.cos(a) * bevel, Math.sin(a) * width / 2));
    }
    tyreProfile.unshift(new THREE.Vector2(inner, -width / 2));
    tyreProfile.push(new THREE.Vector2(inner, width / 2));
    const tyreGeo = new THREE.LatheGeometry(tyreProfile, 36);
    tyreGeo.rotateZ(Math.PI / 2);
    g.add(new THREE.Mesh(tyreGeo, mat.rubber));

    const hubGeo = new THREE.CylinderGeometry(inner, inner, width * 0.84, 28);
    hubGeo.rotateZ(Math.PI / 2);
    g.add(new THREE.Mesh(hubGeo, mat.hub));
    for (let k = 0; k < 5; k += 1) {
      const a = (k / 5) * Math.PI * 2;
      const spoke = new THREE.Mesh(new THREE.BoxGeometry(width * 0.9, inner * 0.18, inner * 0.62), mat.dark);
      spoke.position.set(0, Math.cos(a) * inner * 0.52, Math.sin(a) * inner * 0.52);
      spoke.rotation.x = -a;
      g.add(spoke);
    }
    const capGeo = new THREE.CylinderGeometry(inner * 0.28, inner * 0.28, width + 0.3, 16);
    capGeo.rotateZ(Math.PI / 2);
    g.add(new THREE.Mesh(capGeo, mat.dark));
    return g;
  }

  const fork = (height, width, m = mat.dark) => new THREE.Mesh(new RoundedBoxGeometry(0.35, height, width, 2, 0.12), m);

  // Rear wheels: fixed, on brackets under the heel.
  const R_REAR = 4.3;
  const W_REAR = 2.6;
  const REAR_Z = -11.5;
  const wheels = {};
  for (const [name, sx] of [['wheelRL', -RAIL + 0.3], ['wheelRR', RAIL - 0.3]]) {
    const w = add(trolley, wheel(name, R_REAR, W_REAR), name, { framed: true });
    w.position.set(sx, R_REAR, REAR_Z);
    w.userData.round = true;
    w.userData.axis = 'x';
    wheels[name] = { object: w, r: R_REAR };
    for (const dx of [-W_REAR / 2 - 0.35, W_REAR / 2 + 0.35]) {
      const plate = fork(CHASSIS_Y - R_REAR + 1.0, 2.6);
      plate.position.set(sx + dx, (CHASSIS_Y + R_REAR) / 2 + 0.3, REAR_Z);
      add(trolley, plate, `${name}Bracket${dx < 0 ? 'A' : 'B'}`);
    }
  }

  // Front casters: a swivel housing under the rail, the wheel trailing behind it.
  const R_FRONT = 3.3;
  const W_FRONT = 2.2;
  const PIVOT_Z = 13.8;
  const TRAIL = 1.7;
  const casters = {};
  for (const [name, wname, sx] of [['casterFL', 'wheelFL', -RAIL + 0.3], ['casterFR', 'wheelFR', RAIL - 0.3]]) {
    const pivot = new THREE.Group();
    pivot.position.set(sx, CHASSIS_Y - TUBE, PIVOT_Z);
    add(trolley, pivot, name, { shadow: null });
    const housing = new THREE.Mesh(new THREE.CylinderGeometry(1.1, 1.3, 1.2, 20), mat.dark);
    housing.position.y = -0.4;
    pivot.add(housing);
    const drop = CHASSIS_Y - TUBE - R_FRONT;
    for (const dx of [-W_FRONT / 2 - 0.3, W_FRONT / 2 + 0.3]) {
      const plate = fork(drop + 0.6, 2.2);
      plate.position.set(dx, -drop / 2 - 0.3, -TRAIL * 0.6);
      plate.rotation.x = 0.28;
      pivot.add(plate);
    }
    const w = wheel(wname, R_FRONT, W_FRONT);
    w.position.set(0, -drop, -TRAIL);
    w.name = wname;
    pivot.add(w);
    parts[wname] = w;
    pivot.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
    casters[name] = pivot;
    wheels[wname] = { object: w, r: R_FRONT };
  }

  // --- api -------------------------------------------------------------------
  function setTravel(distance) {
    for (const { object, r } of Object.values(wheels)) object.rotation.x = distance / r;
  }

  function setSwivel(angle) {
    const [l, r] = Array.isArray(angle) ? angle : [angle, angle];
    casters.casterFL.rotation.y = l;
    casters.casterFR.rotation.y = r;
  }

  function setBrake(k) {
    brake.rotation.x = -0.22 * THREE.MathUtils.clamp(k, 0, 1);
  }

  return {
    object: trolley,
    parts,
    framed,
    anchors: {
      platform: new THREE.Vector3(0, PLATFORM_TOP, 1.7),
      handle: new THREE.Vector3(0, HANDLE_Y, HANDLE_Z),
      backrestBase: new THREE.Vector3(0, PLATFORM_TOP, zAt(PLATFORM_TOP) + ROD),
      contactRL: new THREE.Vector3(-RAIL + 0.3, 0, REAR_Z),
      contactRR: new THREE.Vector3(RAIL - 0.3, 0, REAR_Z),
      contactFL: new THREE.Vector3(-RAIL + 0.3, 0, PIVOT_Z - TRAIL),
      contactFR: new THREE.Vector3(RAIL - 0.3, 0, PIVOT_Z - TRAIL),
    },
    materials: mat,
    setTravel,
    setSwivel,
    setBrake,
    dims: {
      rail: RAIL,
      platformTop: PLATFORM_TOP,
      platformZ: [-14.6, 18.0],
      backrest: { lean: LEAN, zAt, rodRadius: ROD, top: 34.5 },
      wheelRadius: { rear: R_REAR, front: R_FRONT },
    },
  };
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}
