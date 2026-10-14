/**
 * Shared helpers for generated-assets/3d modules.
 *
 * Every library asset is an ES module that imports `three` through the page's
 * import map (frame pages and preview.html both map it to render/node_modules)
 * and exports:
 *
 *   export const meta = { ...strict JSON... };   // read by asset_library.py
 *   export function build(opts = {}) {           // -> Built (see below)
 *
 * Built = {
 *   object,            // THREE.Group, base on y = 0, footprint centred on x = z = 0
 *   parts,             // { name: Object3D } for the timeline to move on their own
 *   anchors,           // { name: Vector3 } in object space: steam origin, screen centre ...
 *   framed,            // meshes that define the silhouette (for camera fit / safe area)
 *   materials,         // { name: Material } so a frame can dim / recolour them
 *   ...api             // asset-specific setters, e.g. setLid(deg), setTime('09:00')
 * }
 *
 * Scale: 40 units = 1 metre across the whole library (a laptop is ~14 wide,
 * a mug ~3 tall), so assets composed into one scene are in proportion without
 * any per-asset fudge. A frame still fits the finished scene to its 10-unit
 * frame size with `fitToUnits` afterwards.
 */

import * as THREE from 'three';

export const UNITS_PER_METRE = 40;

/** Standard/physical material with the library's IBL strength. */
export function material(params = {}, { physical = false, envMapIntensity = 1.25 } = {}) {
  const m = physical ? new THREE.MeshPhysicalMaterial(params) : new THREE.MeshStandardMaterial(params);
  m.envMapIntensity = envMapIntensity;
  return m;
}

/** Merge caller overrides into an asset's default material table. A value may
 *  be a Material (used as is) or a params object (merged into the default). */
export function materials(defaults, overrides = {}) {
  const out = {};
  for (const [name, factory] of Object.entries(defaults)) {
    const override = overrides[name];
    if (override && override.isMaterial) out[name] = override;
    else out[name] = factory(override || {});
  }
  return out;
}

/** A part registry: `add(parent, mesh, name, {framed, shadow})`.
 *  `shadow: null` keeps the flags an already-built child asset chose. */
export function partRegistry() {
  const parts = {};
  const framed = [];
  const add = (parent, object, name, { framed: isFramed = false, shadow = true } = {}) => {
    object.name = name;
    if (shadow !== null) {
      object.traverse((o) => {
        if (o.isMesh) {
          o.castShadow = shadow;
          o.receiveShadow = true;
        }
      });
    }
    parts[name] = object;
    if (parent) parent.add(object);
    if (isFramed) framed.push(object);
    return object;
  };
  return { parts, framed, add };
}

export function canvasTexture(canvas, renderer) {
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  if (renderer) texture.anisotropy = renderer.capabilities.getMaxAnisotropy();
  return texture;
}

export function makeCanvas(w, h) {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  return c;
}

/** Deterministic 0..1 hash, so textures come out identical every build. */
export function hash01(a, b = 0) {
  const s = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return s - Math.floor(s);
}

/** Rounded "text" bars: the library draws UI without words, so it never
 *  carries a language and fits any deck. */
export function bars(g, x, y, widths, step, colour) {
  g.fillStyle = colour;
  widths.forEach((w, i) => {
    g.beginPath();
    g.roundRect(x, y + i * step, w, step * 0.42, 4);
    g.fill();
  });
}

/** Move `object` so its footprint centre is at x = z = 0 and its base at
 *  y = 0; scale so the largest dimension is `units`. Returns the scale used.
 *  `from` limits the measured bounds to the framed meshes. Assumes the parent
 *  sits at the world origin unrotated (true for a subject added to the scene). */
export function fitToUnits(object, units = 10, from = null) {
  object.updateMatrixWorld(true);
  const box = new THREE.Box3();
  if (from && from.length) for (const o of from) box.union(new THREE.Box3().setFromObject(o));
  else box.setFromObject(object);
  const size = box.getSize(new THREE.Vector3());
  const scale = units / Math.max(size.x, size.y, size.z, 1e-6);
  const centre = box.getCenter(new THREE.Vector3());
  object.position.x -= centre.x;
  object.position.z -= centre.z;
  object.position.y -= box.min.y;
  // Scaling about the object's own origin: multiplying its position by the same
  // factor keeps the base on y = 0 and the footprint centred.
  object.position.multiplyScalar(scale);
  object.scale.multiplyScalar(scale);
  object.updateMatrixWorld(true);
  return scale;
}

/** Every unique material under an object (for dimming or recolouring). */
export function collectMaterials(object) {
  const set = new Set();
  object.traverse((o) => {
    if (!o.material) return;
    for (const m of Array.isArray(o.material) ? o.material : [o.material]) set.add(m);
  });
  return [...set];
}

/** Free geometries, materials and textures of a built asset. */
export function dispose(object) {
  object.traverse((o) => {
    if (o.geometry) o.geometry.dispose();
    for (const m of o.material ? (Array.isArray(o.material) ? o.material : [o.material]) : []) {
      for (const value of Object.values(m)) if (value && value.isTexture) value.dispose();
      m.dispose();
    }
  });
}
