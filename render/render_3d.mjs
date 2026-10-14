/**
 * Headless Three.js renderer for make_3d_video.py.
 *
 * A resolved JSON manifest is read from disk.  The browser page and every
 * frame are written next to that manifest in the project's 3d_debug folder;
 * nothing here uses an OS temporary directory, on purpose.
 */

import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createReadStream, existsSync } from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const MODULES = path.join(HERE, "node_modules");
const BROWSER_CANDIDATES = [
  process.env.PUPPETEER_EXECUTABLE_PATH,
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];

function findBrowser(preferred) {
  for (const candidate of [preferred, ...BROWSER_CANDIDATES]) {
    if (candidate && existsSync(candidate)) return candidate;
  }
  throw new Error("No Chrome or Edge found. Pass --browser to make_3d_video.py.");
}

function pageHtml(baseUrl) {
  return `<!doctype html>
<html><head><meta charset="utf-8"><style>
html,body,#stage { margin:0; width:100%; height:100%; overflow:hidden; background:#071018; }
canvas { display:block; width:100%; height:100%; }
#copy { position:fixed; inset:0; pointer-events:none; color:#f8fafc; font-family:Segoe UI,Nirmala UI,sans-serif;
  text-shadow:0 2px 12px #000; padding:6.4% 7%; box-sizing:border-box; display:flex; flex-direction:column; }
#kicker { color:#fbbf24; letter-spacing:.16em; font-size:clamp(12px,1.7vw,31px); font-weight:800; }
#title { margin-top:.35em; max-width:75%; font-size:clamp(27px,4vw,72px); line-height:1.06; font-weight:800; }
#subtitle { margin-top:.4em; max-width:68%; font-size:clamp(16px,2vw,34px); line-height:1.25; color:#e2e8f0; }
#caption { margin-top:auto; align-self:center; text-align:center; font-size:clamp(13px,1.45vw,25px); color:#dbeafe; }
#vignette { position:fixed; inset:0; pointer-events:none; background:radial-gradient(ellipse at center,transparent 45%,rgba(0,0,0,.46) 100%); }
</style>
<script type="importmap">{"imports":{"three":"${baseUrl}/modules/three/build/three.module.js","three/addons/":"${baseUrl}/modules/three/examples/jsm/","cannon-es":"${baseUrl}/modules/cannon-es/dist/cannon-es.js"}}</script>
</head><body><div id="stage"></div><div id="vignette"></div><div id="copy"><div id="kicker"></div><div id="title"></div><div id="subtitle"></div><div id="caption"></div></div>
<script type="module">
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import * as CANNON from "cannon-es";

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const smooth = (value) => { const x = clamp(value, 0, 1); return x * x * (3 - 2 * x); };
const v3 = (input, fallback) => Array.isArray(input) && input.length >= 3 ? input : fallback;
const palette = {
  day: { bg: 0x74b9e9, ground: 0x334155, sun: 0xfff4d6, hemi: 0xa8d8ff },
  sunset: { bg: 0x24142f, ground: 0x241b2a, sun: 0xffac62, hemi: 0x8464b6 },
  night: { bg: 0x030714, ground: 0x0d1627, sun: 0xaacbff, hemi: 0x253c72 },
  studio: { bg: 0x15171d, ground: 0x282b34, sun: 0xffffff, hemi: 0xaab4c9 },
};

let state;

function setCopy(spec) {
  for (const key of ["kicker", "title", "subtitle", "caption"]) {
    document.getElementById(key).textContent = spec[key] || "";
  }
}

function shadowPlane(scene, color) {
  const surface = new THREE.Mesh(
    new THREE.PlaneGeometry(150, 150),
    new THREE.MeshStandardMaterial({ color, roughness: 0.9, metalness: 0.05 })
  );
  surface.rotation.x = -Math.PI / 2;
  surface.receiveShadow = true;
  scene.add(surface);
}

function makeFlame(parent) {
  const flame = new THREE.Group();
  const core = new THREE.Mesh(
    new THREE.ConeGeometry(0.28, 1.7, 18),
    new THREE.MeshBasicMaterial({ color: 0xfff0a8, transparent: true, opacity: 0.93 })
  );
  core.rotation.x = Math.PI;
  core.position.y = -0.82;
  const glow = new THREE.PointLight(0xff8b2c, 7, 19, 2);
  glow.position.y = -0.55;
  flame.add(core, glow);
  flame.visible = false;
  parent.add(flame);
  return { flame, core, glow };
}

function createPhysics(scene, spec) {
  const world = new CANNON.World({ gravity: new CANNON.Vec3(0, spec.physics.gravity, 0) });
  world.allowSleep = true;
  const ground = new CANNON.Body({ mass: 0, shape: new CANNON.Plane() });
  ground.quaternion.setFromEuler(-Math.PI / 2, 0, 0);
  world.addBody(ground);
  const smoke = [];
  if (!spec.physics.enabled || !spec.physics.smoke) return { world, smoke };
  for (let index = 0; index < 22; index += 1) {
    const radius = 0.16 + (index % 5) * 0.045;
    const body = new CANNON.Body({ mass: 0.03 + radius * 0.04, shape: new CANNON.Sphere(radius) });
    const angle = index * 2.39996;
    const spread = 0.1 + (index % 6) * 0.055;
    body.position.set(Math.cos(angle) * spread, 0.12 + (index % 4) * 0.025, Math.sin(angle) * spread);
    body.velocity.set(Math.cos(angle) * 0.25, 1.2 + (index % 4) * 0.18, Math.sin(angle) * 0.25);
    body.linearDamping = 0.33;
    body.angularDamping = 0.9;
    body.collisionFilterMask = 1;
    world.addBody(body);
    const mesh = new THREE.Mesh(
      new THREE.SphereGeometry(radius, 12, 10),
      new THREE.MeshStandardMaterial({ color: 0xc6c9cd, transparent: true, opacity: 0.44, roughness: 1 })
    );
    mesh.castShadow = true;
    scene.add(mesh);
    smoke.push({ body, mesh, radius, delay: index * 0.045 });
  }
  return { world, smoke };
}

function environment(scene, spec) {
  const colors = palette[spec.environment] || palette.sunset;
  scene.background = new THREE.Color(colors.bg);
  scene.fog = new THREE.FogExp2(colors.bg, spec.environment === "night" ? 0.022 : 0.014);
  scene.add(new THREE.HemisphereLight(colors.hemi, colors.ground, 2.0));
  const sun = new THREE.DirectionalLight(colors.sun, 4.3);
  sun.position.set(7, 13, 5);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.camera.left = -12; sun.shadow.camera.right = 12;
  sun.shadow.camera.top = 12; sun.shadow.camera.bottom = -12;
  scene.add(sun);
  shadowPlane(scene, colors.ground);
}

async function loadModel(spec, scene) {
  const loader = new GLTFLoader();
  const gltf = await loader.loadAsync(spec.modelUrl);
  const root = gltf.scene || gltf.scenes[0];
  const compatible = (material) => new THREE.MeshStandardMaterial({
    // Complex embedded texture graphs can exhaust SwiftShader on machines
    // without a discrete GPU. Retain each material's base/emissive colour but
    // use one compact, physically lit PBR program for dependable headless
    // output. Set material_mode: original in diagrams.json for a GPU-rich host.
    color: material?.color?.clone?.() || new THREE.Color(0xb9c4d0),
    emissive: material?.emissive?.clone?.() || new THREE.Color(0x000000),
    emissiveIntensity: Math.min(2, Number(material?.emissiveIntensity) || 0),
    roughness: clamp(Number(material?.roughness) || 0.58, 0.18, 0.95),
    metalness: clamp(Number(material?.metalness) || 0.12, 0, 0.72),
    // Embedded alpha maps are intentionally omitted in compatible mode. Keep
    // the fallback opaque so overlapping decal layers do not z-fight into a
    // dotted pattern on SwiftShader.
    transparent: false,
    opacity: 1,
    depthWrite: true,
    side: material?.side ?? THREE.FrontSide,
  });
  root.traverse((object) => {
    if (!object.isMesh) return;
    object.castShadow = true;
    object.receiveShadow = true;
    if (spec.materialMode !== "original" && object.material) {
      object.material = Array.isArray(object.material)
        ? object.material.map(compatible)
        : compatible(object.material);
    } else if (object.material) {
      for (const material of Array.isArray(object.material) ? object.material : [object.material]) {
        material.envMapIntensity = 1.25;
      }
    }
  });
  root.updateMatrixWorld(true);
  const initial = new THREE.Box3().setFromObject(root);
  const initialSize = initial.getSize(new THREE.Vector3());
  const largest = Math.max(initialSize.x, initialSize.y, initialSize.z, 0.001);
  root.scale.multiplyScalar((8 / largest) * spec.modelScale);
  root.updateMatrixWorld(true);
  const fitted = new THREE.Box3().setFromObject(root);
  const center = fitted.getCenter(new THREE.Vector3());
  root.position.x -= center.x;
  root.position.z -= center.z;
  root.position.y -= fitted.min.y;
  root.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(root);
  const size = box.getSize(new THREE.Vector3());
  scene.add(root);
  const mixer = gltf.animations.length ? new THREE.AnimationMixer(root) : null;
  if (mixer && (spec.animation === "auto" || spec.animation === "embedded" || spec.animation === "launch" || spec.animationClip)) {
    const requested = String(spec.animationClip || "").toLowerCase();
    const launchLoop = spec.animation === "launch"
      ? gltf.animations.find((clip) => /engine.*fire|launch/i.test(clip.name))
      : null;
    const wanted = gltf.animations.find((clip) => clip.name.toLowerCase() === requested) || launchLoop || gltf.animations[0];
    mixer.clipAction(wanted).play();
  }
  return { root, box, size, mixer, animations: gltf.animations.map((clip) => clip.name) };
}

function configureCamera(camera, spec, size) {
  const max = Math.max(size.x, size.y, size.z, 1);
  const distance = max * 1.9;
  camera.near = 0.02; camera.far = 300; camera.fov = spec.camera === "low-angle" ? 42 : 34;
  camera.position.set(distance * 0.8, max * 0.7, distance);
  return { distance, target: new THREE.Vector3(0, size.y * 0.47, 0), max };
}

window.render3dInitialize = async (spec) => {
  setCopy(spec);
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, preserveDrawingBuffer: true, powerPreference: "high-performance" });
  // Keep the captured canvas at the requested delivery resolution. A higher
  // device pixel ratio here turns a 1080x1920 Short into a 4K GPU allocation.
  renderer.setPixelRatio(1);
  renderer.setSize(spec.width, spec.height, false);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = spec.environment === "night" ? 1.3 : 1.1;
  document.getElementById("stage").append(renderer.domElement);
  const scene = new THREE.Scene();
  environment(scene, spec);
  const camera = new THREE.PerspectiveCamera(34, spec.width / spec.height, 0.02, 300);
  const model = await loadModel(spec, scene);
  const cameraState = configureCamera(camera, spec, model.size);
  const flame = makeFlame(model.root);
  const physics = createPhysics(scene, spec);
  state = { THREE, renderer, scene, camera, model, cameraState, flame, physics, spec, elapsed: 0 };
  return { animations: model.animations, size: model.size.toArray() };
};

window.render3dFrame = (frame, total) => {
  const s = state; const { spec, model, camera, cameraState, physics, flame } = s;
  const elapsed = frame / spec.fps;
  const progress = total <= 1 ? 1 : frame / (total - 1);
  const delta = frame === 0 ? 0 : 1 / spec.fps;
  s.elapsed = elapsed;
  if (model.mixer) model.mixer.update(delta);
  const activeLaunch = spec.animation === "launch" || (spec.animation === "auto" && !model.mixer);
  const activeLanding = spec.animation === "landing";
  const launchProgress = smooth((progress - 0.10) / 0.72);
  const landingProgress = 1 - smooth((progress - 0.10) / 0.78);
  const lift = activeLaunch ? launchProgress * cameraState.max * 1.25 : activeLanding ? landingProgress * cameraState.max * 0.85 : 0;
  model.root.position.y = lift;
  if (spec.animation === "orbit" || spec.animation === "reveal" || spec.animation === "idle") {
    model.root.rotation.y = (spec.animation === "orbit" ? progress * Math.PI * 2 : elapsed * 0.25);
  }
  if (spec.animation === "flyby") model.root.position.x = (progress - 0.5) * cameraState.max * 1.2;
  model.root.rotation.z = activeLaunch ? Math.sin(elapsed * 19) * 0.006 * (1 - launchProgress) : 0;
  flame.flame.visible = activeLaunch || activeLanding;
  flame.core.scale.set(1, 0.65 + Math.sin(elapsed * 24) * 0.13, 1);
  flame.glow.intensity = 5 + Math.sin(elapsed * 32) * 1.5;
  if (physics.world && spec.physics.enabled) {
    const wind = v3(spec.physics.wind, [0, 0, 0]);
    for (const puff of physics.smoke) {
      if (elapsed > puff.delay) puff.body.applyForce(new CANNON.Vec3(wind[0] * 0.08, wind[1] * 0.03, wind[2] * 0.08), puff.body.position);
    }
    physics.world.fixedStep(1 / 60, Math.min(delta, 0.1), 3);
    for (const puff of physics.smoke) {
      const visible = elapsed >= puff.delay && (activeLaunch || spec.animation === "landing");
      puff.mesh.visible = visible;
      puff.mesh.position.copy(puff.body.position);
      const grow = 1 + Math.max(0, elapsed - puff.delay) * 0.2;
      puff.mesh.scale.setScalar(grow);
      puff.mesh.material.opacity = clamp(0.44 - Math.max(0, elapsed - puff.delay) * 0.03, 0.04, 0.44);
    }
  }
  const target = cameraState.target.clone();
  target.y += lift * 0.58;
  const d = cameraState.distance;
  if (spec.camera === "orbit") {
    const angle = -0.45 + progress * Math.PI * 1.1;
    camera.position.set(Math.sin(angle) * d, cameraState.max * 0.62 + lift * 0.22, Math.cos(angle) * d);
  } else if (spec.camera === "dolly") {
    camera.position.set(d * 0.62, cameraState.max * 0.68, d * (1.28 - progress * 0.52));
  } else if (spec.camera === "rise") {
    camera.position.set(d * 0.7, cameraState.max * (0.42 + progress * 0.62), d * 0.92);
  } else if (spec.camera === "low-angle") {
    camera.position.set(d * 0.6, cameraState.max * 0.20, d * 0.94);
  } else {
    camera.position.set(d * (0.72 + Math.sin(elapsed * 0.32) * 0.05), cameraState.max * 0.7 + lift * 0.16, d * 0.98);
  }
  camera.lookAt(target);
  s.renderer.render(s.scene, camera);
};
</script></body></html>`;
}

const mimeFor = (file) => ({
  ".js": "text/javascript; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".glb": "model/gltf-binary",
  ".gltf": "model/gltf+json; charset=utf-8",
  ".bin": "application/octet-stream",
  ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
  ".webp": "image/webp", ".ktx2": "image/ktx2",
}[path.extname(file).toLowerCase()] || "application/octet-stream");

function inside(candidate, root) {
  const relative = path.relative(root, candidate);
  return relative && !relative.startsWith("..") && !path.isAbsolute(relative);
}

function sendFile(response, file) {
  if (!existsSync(file)) { response.writeHead(404); response.end("Not found"); return; }
  response.writeHead(200, { "content-type": mimeFor(file), "cache-control": "no-store" });
  createReadStream(file).on("error", () => response.destroy()).pipe(response);
}

async function startAssetServer(modelPath) {
  const modelDir = path.dirname(modelPath);
  let sceneHtml = "";
  const server = http.createServer((request, response) => {
    const requestPath = decodeURIComponent(new URL(request.url || "/", "http://127.0.0.1").pathname);
    if (requestPath === "/scene.html") {
      response.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      response.end(sceneHtml);
      return;
    }
    if (requestPath === "/model") { sendFile(response, modelPath); return; }
    if (requestPath.startsWith("/asset/")) {
      const file = path.resolve(modelDir, requestPath.slice("/asset/".length));
      if (!inside(file, modelDir) && file !== modelDir) { response.writeHead(403); response.end(); return; }
      sendFile(response, file);
      return;
    }
    if (requestPath.startsWith("/modules/")) {
      const file = path.resolve(MODULES, requestPath.slice("/modules/".length));
      if (!inside(file, MODULES)) { response.writeHead(403); response.end(); return; }
      sendFile(response, file);
      return;
    }
    response.writeHead(404); response.end("Not found");
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Could not start local asset server.");
  return {
    server,
    baseUrl: `http://127.0.0.1:${address.port}`,
    setScene: (html) => { sceneHtml = html; },
  };
}

function closeServer(server) {
  return new Promise((resolve) => server.close(resolve));
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error("Usage: node render_3d.mjs <manifest.json>");
  const spec = JSON.parse(await readFile(manifestPath, "utf8"));
  if (!spec.modelPath || !existsSync(spec.modelPath)) throw new Error(`Model not found: ${spec.modelPath}`);
  await mkdir(spec.framesDir, { recursive: true });
  await mkdir(spec.debugDir, { recursive: true });
  const htmlPath = path.join(spec.debugDir, "three_scene.html");
  const assets = await startAssetServer(spec.modelPath);
  const sceneHtml = pageHtml(assets.baseUrl);
  await writeFile(htmlPath, sceneHtml, "utf8");
  assets.setScene(sceneHtml);
  const browser = await puppeteer.launch({
    executablePath: findBrowser(spec.browser), headless: true,
    timeout: 120_000,
    args: ["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb", "--allow-file-access-from-files", "--enable-webgl", "--ignore-gpu-blocklist", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-dev-shm-usage"],
  });
  const page = await browser.newPage();
  // A first load of a 30+ MB GLB can exceed Puppeteer's browser-oriented
  // 30-second default on an integrated GPU. The Python caller keeps the log in
  // the project, so give asset loading an honest two-minute budget instead.
  page.setDefaultTimeout(120_000);
  page.setDefaultNavigationTimeout(120_000);
  const browserLog = [];
  page.on("console", (message) => browserLog.push(`[console:${message.type()}] ${message.text()}`));
  page.on("pageerror", (error) => browserLog.push(`[pageerror] ${error.message}`));
  try {
    await page.setViewport({ width: spec.width, height: spec.height, deviceScaleFactor: 1 });
    await page.goto(`${assets.baseUrl}/scene.html`, { waitUntil: "domcontentloaded", timeout: 120_000 });
    // Serving through /asset/<file> (rather than an opaque /model URL) means a
    // .gltf can resolve its sibling buffers and textures as normal relative URLs.
    const browserSpec = {
      ...spec,
      modelUrl: `${assets.baseUrl}/asset/${encodeURIComponent(path.basename(spec.modelPath))}`,
    };
    const info = await page.evaluate((manifest) => window.render3dInitialize(manifest), browserSpec);
    for (let index = 0; index < spec.frames; index += 1) {
      await page.evaluate((frame, total) => window.render3dFrame(frame, total), index, spec.frames);
      await page.screenshot({ path: path.join(spec.framesDir, `${String(index + 1).padStart(6, "0")}.png`), type: "png" });
    }
    await writeFile(path.join(spec.debugDir, "browser.log"), browserLog.join("\n") + "\n", "utf8");
    console.log("RESULT " + JSON.stringify({ written: spec.frames, animations: info.animations, frameDir: spec.framesDir }));
  } finally {
    await writeFile(path.join(spec.debugDir, "browser.log"), browserLog.join("\n") + "\n", "utf8");
    await browser.close();
    await closeServer(assets.server);
  }
}

main().catch((error) => { console.error(error?.stack || String(error)); process.exitCode = 1; });
