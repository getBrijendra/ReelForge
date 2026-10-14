/**
 * Library browser: ?asset=<id> builds one asset from manifest.json on a
 * studio floor and turns it. ?shot=1 hides the chrome and holds a fixed
 * three-quarter angle; `window.assetPreview.ready` resolves once the first
 * frame is drawn, which is what render/asset_thumbnail.mjs waits for.
 */

import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { fitToUnits } from './_lib/kit.js';

const params = new URLSearchParams(location.search);
const shot = params.has('shot');
if (shot) document.body.classList.add('shot');

const canvas = document.getElementById('view');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: shot });
renderer.setPixelRatio(shot ? 1 : Math.min(2, devicePixelRatio));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x1a2029);
scene.fog = new THREE.Fog(0x1a2029, 40, 90);
const pmrem = new THREE.PMREMGenerator(renderer);
scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
scene.environmentIntensity = 0.45;   // RoomEnvironment at full strength washes dark props grey

scene.add(new THREE.HemisphereLight(0xdfe8ff, 0x20242c, 0.9));
const sun = new THREE.DirectionalLight(0xfff1e0, 2.2);
sun.position.set(8, 16, 10);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
Object.assign(sun.shadow.camera, { left: -12, right: 12, top: 12, bottom: -12, near: 1, far: 60 });
scene.add(sun);
const rim = new THREE.DirectionalLight(0x9fc3ff, 1.1);
rim.position.set(-10, 8, -12);
scene.add(rim);

const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(1000, 1000),
  new THREE.MeshStandardMaterial({ color: 0x232a35, roughness: 0.92 }),
);
floor.rotation.x = -Math.PI / 2;
floor.receiveShadow = true;
scene.add(floor);

const camera = new THREE.PerspectiveCamera(34, 1, 0.05, 400);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.target.set(0, 3, 0);
camera.position.set(12, 9, 16);

function resize() {
  const { clientWidth: w, clientHeight: h } = canvas;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
addEventListener('resize', resize);

const manifest = await (await fetch('manifest.json', { cache: 'no-store' })).json();
const assets = manifest.assets || [];
const wanted = params.get('asset') || (assets[0] && assets[0].id);

document.getElementById('list').innerHTML = assets.map((a) => `
  <a href="?asset=${encodeURIComponent(a.id)}" class="${a.id === wanted ? 'on' : ''}">
    ${a.name}<small>${a.id} · ${a.kind}${a.uses && a.uses.length ? ' · uses ' + a.uses.join(', ') : ''}</small>
  </a>`).join('');

let subject = null;
const entry = assets.find((a) => a.id === wanted);
const info = document.getElementById('info');
if (entry) {
  const mod = await import(`./${entry.module}`);
  const built = mod.build({ renderer });
  subject = new THREE.Group();
  subject.add(built.object);
  scene.add(subject);
  fitToUnits(built.object, 10, built.framed && built.framed.length ? built.framed : null);
  // Frame the bounding sphere from a three-quarter view, whatever the asset's proportions.
  const sphere = new THREE.Box3().setFromObject(built.object).getBoundingSphere(new THREE.Sphere());
  const distance = (sphere.radius / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2))) * 1.05;
  controls.target.copy(sphere.center);
  camera.position.copy(sphere.center).add(new THREE.Vector3(0.55, 0.42, 0.72).normalize().multiplyScalar(distance));
  window.asset = built;   // poke at it from the console: asset.setLid(40)
  info.textContent = `${entry.name} — ${entry.description}  ·  parts: ${Object.keys(built.parts).length}  ·  api: ${(entry.api || []).join(', ')}`;
} else {
  info.textContent = wanted ? `No asset "${wanted}" in manifest.json` : 'The library is empty.';
}

resize();
let ready;
window.assetPreview = { ready: new Promise((r) => { ready = r; }), id: entry ? entry.id : null };
let first = true;
renderer.setAnimationLoop((t) => {
  if (subject && !shot) subject.rotation.y = t * 0.00025;
  if (subject && shot) subject.rotation.y = 0.35;
  controls.update();
  renderer.render(scene, camera);
  if (first) { first = false; requestAnimationFrame(() => ready(true)); }
});
