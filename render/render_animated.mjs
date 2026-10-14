/**
 * Render a small manifest of animated doodle scenes to numbered PNG frames.
 *
 * This intentionally shares the existing declarative doodle renderer. A scene
 * picks an entrance from the library, may add one or more local Lottie assets
 * as overlays, and may drift or push slowly while it plays; the caller then
 * turns the PNG sequence into an MP4 in a single ffmpeg encode.
 *
 * The motion itself is one GSAP timeline per scene, built in the page by
 * doodle_motion.js from a plain spec (entrance, camera, idle life, title
 * animation, beats, particles, exit, and per-item travel / morph / counter)
 * and then seeked to each video frame's time before the screenshot. GSAP's
 * DrawSVG, MorphSVG, MotionPath, SplitText, Physics2D, ScrambleText, Text and
 * CustomWiggle plugins are loaded from node_modules; all ship free in gsap 3.13+.
 *
 *   node render_animated.mjs manifest.json
 *   node render_animated.mjs --vocab      # the motion vocabulary, as JSON
 */

import { readFile, mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { doodle, frameHtml } from "./render.mjs";
import { backgroundCss } from "./backgrounds.mjs";
import { CHARACTER_VOCAB, POSES, POSE_MOOD, UPPER } from "./character.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const LOTTIE_PLAYER = path.join(
  HERE, "node_modules", "lottie-web", "build", "player", "lottie_svg.min.js"
);
const GSAP_DIST = path.join(HERE, "node_modules", "gsap", "dist");
// Order matters only for CustomWiggle and CustomBounce, which extend CustomEase.
const GSAP_SCRIPTS = [
  "gsap.min.js", "CustomEase.min.js", "CustomWiggle.min.js", "CustomBounce.min.js",
  "DrawSVGPlugin.min.js", "MorphSVGPlugin.min.js", "MotionPathPlugin.min.js",
  "SplitText.min.js", "Physics2DPlugin.min.js", "ScrambleTextPlugin.min.js",
  "TextPlugin.min.js",
];
const MOTION_SCRIPT = path.join(HERE, "doodle_motion.js");
const CHARACTER_SCRIPT = path.join(HERE, "character_motion.js");
const BROWSER_CANDIDATES = [
  process.env.PUPPETEER_EXECUTABLE_PATH,
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];

function findBrowser(preferred) {
  for (const candidate of [preferred, ...BROWSER_CANDIDATES]) {
    if (candidate && existsSync(candidate)) return candidate;
  }
  throw new Error(
    "No Chrome or Edge found. Set PUPPETEER_EXECUTABLE_PATH or pass --browser."
  );
}

const escapeHtml = (value) =>
  String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/\"/g, "&quot;")
    .replace(/'/g, "&#39;");

const richText = (value) => escapeHtml(value).replace(/\n/g, "<br>");
const clamp = (number, low, high) => Math.min(high, Math.max(low, number));

/* The motion vocabulary. Each list is implemented in doodle_motion.js and
 * mirrored in make_animated_video.py, which validates a manifest before a
 * render is spent on it (`--vocab` prints these so the two can be checked).
 * Camera moves are small on purpose: on a phone a 6% push reads as life and a
 * 20% push reads as a mistake. */
const MOTIONS = [
  "none", "zoom-in", "zoom-out", "drift-left", "drift-right", "settle",
  "pan-up", "pan-down", "orbit", "handheld", "punch-in", "breathe", "tilt",
];
const LIFE = ["auto", "none", "float", "sway", "breathe", "wiggle", "pulse", "spin", "hover", "bob", "nudge"];
const TITLE_ANIMATIONS = [
  "none", "rise", "words-rise", "words-slide", "chars-pop", "chars-wave",
  "line-wipe", "typewriter", "scramble", "blur-in",
];
const EXITS = ["none", "fade", "drop", "shrink", "sweep", "blur", "scatter"];
const AMBIENT = ["none", "snow", "rain", "bubbles", "sparkles", "dust", "leaves", "storm"];
const BEAT_EFFECTS = [
  "pulse", "pop", "shake", "wiggle", "spin", "bounce", "blink", "nudge", "glow", "highlight",
  "flash", "quake", "zoom-punch",
  "confetti", "sparks", "stars", "hearts", "bubbles", "coins",
];
const VOCAB = { MOTIONS, LIFE, TITLE_ANIMATIONS, EXITS, AMBIENT, BEAT_EFFECTS, ...CHARACTER_VOCAB };
const oneOf = (value, list, fallback) => (list.includes(value) ? value : fallback);

function lottieConfigs(scene) {
  if (!scene.lottie) return [];
  return Array.isArray(scene.lottie) ? scene.lottie : [scene.lottie];
}

function assetPath(libraryRoot, entry) {
  const file = path.resolve(libraryRoot, entry);
  const relative = path.relative(libraryRoot, file);
  if (relative.startsWith("..") || path.isAbsolute(relative)) {
    throw new Error(`Library entry leaves the library directory: ${entry}`);
  }
  return file;
}

/** #rrggbb -> the 0..1 triple Lottie stores a colour as. */
function toLottieColor(hex) {
  const match = /^#?([0-9a-f]{6})$/i.exec(String(hex || "").trim());
  if (!match) return null;
  const value = parseInt(match[1], 16);
  return [
    ((value >> 16) & 255) / 255,
    ((value >> 8) & 255) / 255,
    (value & 255) / 255,
    1,
  ];
}

/** Repaint every fill and stroke in a Lottie asset to one theme colour.
 *
 * The library's overlays ship a placeholder hex. Recolouring the data beats a
 * CSS override: a rule strong enough to repaint a fill also paints a stroke
 * onto shapes that were never meant to have one. */
function recolour(node, colour) {
  if (Array.isArray(node)) {
    for (const child of node) recolour(child, colour);
    return;
  }
  if (!node || typeof node !== "object") return;
  if ((node.ty === "fl" || node.ty === "st") && node.c && Array.isArray(node.c.k)) {
    node.c.k = colour.slice();
  }
  for (const key of Object.keys(node)) {
    if (key !== "c") recolour(node[key], colour);
  }
}

async function loadLotties(scene, registry, libraryRoot, theme) {
  const assets = new Map((registry.assets || []).map((asset) => [asset.id, asset]));
  const configured = lottieConfigs(scene);
  const loaded = [];
  for (let index = 0; index < configured.length; index += 1) {
    const config = configured[index] || {};
    const asset = assets.get(config.asset);
    if (!asset || asset.kind !== "lottie") {
      throw new Error(`Scene ${scene.id}: unknown Lottie asset ${JSON.stringify(config.asset)}`);
    }
    const file = assetPath(libraryRoot, asset.entry);
    const data = JSON.parse(await readFile(file, "utf-8"));
    const colour = toLottieColor(theme[config.color] || config.color || theme.accent);
    if (colour) recolour(data.layers, colour);
    loaded.push({
      key: `lottie-${index}`,
      data,
      x: clamp(Number(config.x ?? 0.5), 0, 1),
      y: clamp(Number(config.y ?? 0.5), 0, 1),
      size: clamp(Number(config.size ?? 0.24), 0.05, 1),
      start: Math.max(0, Number(config.start ?? 0)),
      duration: Math.max(0, Number(config.duration ?? 0)),
      loop: config.loop ?? Boolean(asset.loops),
    });
  }
  return loaded;
}

/** Resolve a scene's entrance to {style, stagger, seconds}.
 *
 * Library metadata describes the relative rhythm between items.  Its original
 * sub-second values are a useful reference speed, but they must not determine
 * the length of a narrated scene: doing that left most clips as static holds.
 * Unless an author supplies either timing value, stretch that rhythm to use
 * most of the available scene and leave a short beat at the end to settle.
 */
async function loadEntrance(scene, registry, libraryRoot, sceneSeconds) {
  const wanted = scene.entrance || registry.default_entrance || "doodle/pop-in";
  const asset = (registry.assets || []).find(
    (candidate) => candidate.id === wanted && candidate.kind === "procedural"
  );
  if (!asset) {
    throw new Error(`Scene ${scene.id}: unknown entrance ${JSON.stringify(wanted)}`);
  }
  const meta = JSON.parse(
    await readFile(assetPath(libraryRoot, asset.entry), "utf-8")
  );
  const parameters = meta.parameters || {};
  const entrance = {
    id: asset.id,
    style: meta.style || "pop-in",
    // A scene may hurry or slow its entrance without forking the asset.
    stagger: Number(scene.stagger ?? parameters.stagger_seconds ?? 0.16),
    seconds: Math.max(0.05, Number(scene.entrance_seconds ?? parameters.entrance_seconds ?? 0.42)),
  };
  const hasCustomPacing = scene.stagger != null || scene.entrance_seconds != null;
  const items = Array.isArray(scene.doodle) ? scene.doodle : [];
  const itemCount = Math.max(1, items.length);
  const defaultSpan = entrance.seconds + entrance.stagger * (itemCount - 1);
  // A scene with nothing planned after its entrance can spend most of its
  // length arriving. One with beats, a travel, a morph or a counter needs
  // the sketch on screen in time for them, so its entrance takes half.
  const hasExtras = (Array.isArray(scene.beats) && scene.beats.length > 0) ||
    items.some((item) => item && (item.travel || item.morph || item.counter));
  const targetSpan = Math.max(0.05, sceneSeconds * (hasExtras ? 0.5 : 0.84));
  if (hasCustomPacing || defaultSpan <= 0) return entrance;

  const multiplier = targetSpan / defaultSpan;
  return {
    ...entrance,
    stagger: entrance.stagger * multiplier,
    seconds: Math.max(0.05, entrance.seconds * multiplier),
  };
}

/* The overlay layer CSS, and the stage hooks the timeline reaches for. In
 * episode mode these live in sceneHtml's own stylesheet; in deck mode they are
 * added to the deck's page instead of forking its styles. */
const OVERLAY_CSS = `
  .stage, #stage { will-change: transform; }
  .lottie-layer { position:absolute; z-index:5; aspect-ratio:1;
    transform:translate(-50%, -50%); pointer-events:none; }
  .lottie-layer svg { width:100%; height:100%; overflow:visible; }`;

const overlayDivs = (lotties) =>
  lotties
    .map(
      (layer) =>
        `<div class="lottie-layer" id="${layer.key}" style="left:${layer.x * 100}%;` +
        `top:${layer.y * 100}%;width:${layer.size * 100}%"></div>`
    )
    .join("");

/** A deck frame: render.mjs's own page, with the doodle put on its stage.
 *
 * The stage is measured in the browser and only then drawn, exactly as
 * render.mjs does it, because the canvas has to be cut to the stage's real
 * shape. It is then given id="stage" so the timeline code below - written
 * against the episode layout - needs no second code path.
 */
async function buildDeckPage(page, scene, manifest, lotties) {
  await page.setContent(
    frameHtml({ ...scene, type: "doodle" }, manifest), { waitUntil: "load" }
  );
  const aspect = await page.evaluate(() => {
    const stage = document.querySelector(".stage");
    return stage.clientHeight / Math.max(1, stage.clientWidth);
  });
  const svg = doodle(
    { id: scene.id, seed: scene.seed, doodle: scene.doodle || [] },
    manifest.theme,
    aspect
  );
  await page.evaluate(({ html, overlays, css }) => {
    const stage = document.querySelector(".stage");
    stage.id = "stage";
    stage.innerHTML = html;
    const style = document.createElement("style");
    style.textContent = css;
    document.head.appendChild(style);
    document.querySelector(".frame").insertAdjacentHTML("beforeend", overlays);
  }, { html: svg, overlays: overlayDivs(lotties), css: OVERLAY_CSS });
  return aspect;
}

function sceneHtml(scene, manifest, lotties) {
  const theme = manifest.theme;
  const stageAspect = (manifest.height * 0.70) / Math.max(1, manifest.width * 0.90);
  const svg = doodle(
    { id: scene.id, seed: scene.seed, doodle: scene.doodle || [] },
    theme,
    stageAspect
  );
  const overlays = overlayDivs(lotties);

  return `<!doctype html><html lang="${escapeHtml(manifest.language || "en")}">
  <head><meta charset="utf-8"><style>
    :root { --bg:${theme.bg}; --bg-alt:${theme.bg_alt}; --ink:${theme.ink};
            --muted:${theme.muted}; --primary:${theme.primary}; --accent:${theme.accent}; }
    * { box-sizing: border-box; }
    html, body { width:100%; height:100%; margin:0; overflow:hidden; background:var(--bg); }
    body { font-family:${manifest.fontStack || "system-ui,sans-serif"}; color:var(--ink); }
    .frame { width:100%; height:100%; position:relative; overflow:hidden;
      background:radial-gradient(circle at 78% 21%, var(--bg-alt), var(--bg) 58%); }
    ${theme.texture && theme.texture !== "wash" ? backgroundCss(theme, manifest.width, manifest.height) : ""}
    .copy { position:absolute; z-index:3; left:7%; right:7%; top:6%; text-align:center; }
    .title { color:var(--ink); font-size:${Math.round(manifest.width * 0.060)}px;
      font-weight:800; line-height:1.12; letter-spacing:-0.025em; }
    .subtitle { margin-top:${Math.round(manifest.width * 0.018)}px; color:var(--muted);
      font-size:${Math.round(manifest.width * 0.032)}px; font-weight:600; line-height:1.3; }
    #stage { position:absolute; z-index:1; left:5%; right:5%; top:22%; bottom:8%;
      will-change:transform; }
    #stage svg { width:100%; height:100%; display:block; }
    .lottie-layer { position:absolute; z-index:2; aspect-ratio:1; transform:translate(-50%, -50%); }
    .lottie-layer svg { width:100%; height:100%; overflow:visible; }
    .footer { position:absolute; z-index:3; bottom:2.6%; left:7%; right:7%; color:var(--muted);
      font-size:${Math.round(manifest.width * 0.025)}px; font-weight:700; letter-spacing:.08em;
      text-align:center; text-transform:uppercase; }
  </style></head>
  <body><div class="frame">
    <div class="copy"><div class="title">${richText(scene.title || "")}</div>
    ${scene.subtitle ? `<div class="subtitle">${richText(scene.subtitle)}</div>` : ""}</div>
    <div id="stage">${svg}</div>${overlays}
    ${manifest.brand ? `<div class="footer">${escapeHtml(manifest.brand)}</div>` : ""}
  </div></body></html>`;
}

async function initialiseLotties(page, lotties) {
  if (!lotties.length) return;
  await page.evaluate(async (layers) => {
    const waitForDom = (animation) => new Promise((resolve) => {
      let settled = false;
      const done = () => {
        if (!settled) {
          settled = true;
          resolve();
        }
      };
      animation.addEventListener("DOMLoaded", done);
      window.setTimeout(done, 1500);
    });
    const players = layers.map((layer) => {
      const animation = window.lottie.loadAnimation({
        container: document.getElementById(layer.key),
        renderer: "svg",
        loop: false,
        autoplay: false,
        animationData: layer.data,
        rendererSettings: { preserveAspectRatio: "xMidYMid meet" },
      });
      return { animation, config: layer };
    });
    await Promise.all(players.map(({ animation }) => waitForDom(animation)));
    window.__doodleLottiePlayers = players;
  }, lotties);
}

/** Strokes and fills of the shape an item morphs into, drawn by the same pen
 * so the pairing in the page is stroke for stroke. Only a `shape` morphs: a
 * prop is a different number of paths every time and would tear. */
function morphTargets(item, morph, theme, aspect, seed) {
  if (!morph || item.kind !== "shape" || typeof morph.to !== "string") return null;
  const markup = doodle(
    { id: "morph", seed, doodle: [{ ...item, name: morph.to, glow: false }] }, theme, aspect
  );
  const body = markup.replace(/<defs>[\s\S]*?<\/defs>/g, "");
  const strokes = [];
  const fills = [];
  for (const tag of body.match(/<path\b[^>]*>/g) || []) {
    const d = /\bd="([^"]*)"/.exec(tag);
    const fill = /\bfill="([^"]*)"/.exec(tag);
    if (!d) continue;
    (fill && fill[1] !== "none" ? fills : strokes).push(d[1]);
  }
  if (!strokes.length) return null;
  return { ...morph, strokes, fills };
}

/** The plain-data description doodle_motion.js turns into a GSAP timeline. */
function motionSpec(scene, manifest, entrance, sceneSeconds, aspect) {
  const items = (scene.doodle || []).map((item) => {
    if (!item || typeof item !== "object") return {};
    const meta = { kind: item.kind };
    if (item.life) meta.life = oneOf(item.life, LIFE, "auto");
    if (item.travel && typeof item.travel === "object") meta.travel = item.travel;
    if (item.counter && typeof item.counter === "object") meta.counter = item.counter;
    const morph = morphTargets(item, item.morph, manifest.theme, aspect, String(scene.seed ?? scene.id ?? ""));
    if (morph) meta.morph = morph;
    if (item.kind === "character") {
      if (Array.isArray(item.acting)) meta.acting = item.acting;
      if (item.gestures) meta.gestures = item.gestures;
      if (item.blink === false) meta.blink = false;
      // A narrator talks over the whole scene; the timing is whatever the
      // pipeline could find (words, loudness, or an estimate from the text).
      meta.talk = Boolean(item.talk ?? item.narrator);
      if (meta.talk) {
        const speech = item.speech || scene.speech;
        const envelope = item.envelope || scene.envelope;
        if (Array.isArray(speech)) meta.speech = speech;
        else if (envelope && Array.isArray(envelope.values)) meta.envelope = envelope;
      }
    }
    return meta;
  });
  const total = Math.max(1, Number(manifest.total || 0));
  const index = Number(scene.index || 0);
  return {
    seconds: sceneSeconds,
    seed: String(scene.seed ?? scene.id ?? ""),
    entrance,
    motion: oneOf(scene.motion || manifest.motion || "none", MOTIONS, "none"),
    life: oneOf(scene.life || manifest.life || "auto", LIFE, "auto"),
    titleAnimation: oneOf(scene.title_animation || manifest.title_animation || "rise", TITLE_ANIMATIONS, "rise"),
    exit: oneOf(scene.exit || "none", EXITS, "none"),
    ambient: oneOf(scene.ambient || "none", AMBIENT, "none"),
    beats: (Array.isArray(scene.beats) ? scene.beats : [])
      .filter((beat) => beat && typeof beat === "object" && BEAT_EFFECTS.includes(beat.effect)),
    items,
    theme: manifest.theme,
    characterRig: items.some((meta) => meta.kind === "character")
      ? { POSES, POSE_MOOD, UPPER }
      : null,
    // The deck's progress bar creeps from the last frame's share to this one's.
    progress: manifest.deck && index > 0 ? { from: (index - 1) / total, to: index / total } : null,
  };
}

async function loadMotion(page, sources) {
  for (const content of sources) await page.addScriptTag({ content });
  const missing = await page.evaluate(() =>
    ["gsap", "DrawSVGPlugin", "MorphSVGPlugin", "MotionPathPlugin", "SplitText",
      "Physics2DPlugin", "CustomWiggle", "__doodleMotion", "__characterMotion"].filter((name) => !window[name])
  );
  if (missing.length) throw new Error(`motion scripts did not load: ${missing.join(", ")}`);
}

async function buildTimeline(page, spec) {
  return page.evaluate((data) => window.__doodleMotion.build(data), spec);
}

/** Put the page at `seconds`: the GSAP timeline, then the Lottie overlays. */
async function seekFrame(page, seconds, sceneSeconds) {
  return page.evaluate(({ time, duration }) => {
    window.__doodleMotion.seek(time);
    (window.__doodleLottiePlayers || []).forEach(({ animation, config }) => {
      const local = Math.max(0, time - config.start);
      const span = config.duration || Math.max(0.1, duration - config.start);
      let progress = local / span;
      if (config.loop) progress %= 1;
      else progress = Math.min(1, progress);
      const frame = Math.round(Math.max(0, animation.totalFrames - 1) * progress);
      animation.goToAndStop(frame, true);
    });
  }, { time: seconds, duration: sceneSeconds });
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error("usage: node render_animated.mjs manifest.json");
  if (!existsSync(LOTTIE_PLAYER)) {
    throw new Error("lottie-web is missing. Run: cd render && npm install");
  }
  const manifest = JSON.parse(await readFile(manifestPath, "utf-8"));
  const libraryRoot = path.resolve(manifest.libraryDir);
  const registry = JSON.parse(await readFile(path.join(libraryRoot, "registry.json"), "utf-8"));
  const fps = Math.max(1, Number(manifest.fps || 30));
  await mkdir(manifest.outDir, { recursive: true });

  const browser = await puppeteer.launch({
    executablePath: findBrowser(manifest.browser),
    headless: true,
    args: ["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });
  const playerSource = await readFile(LOTTIE_PLAYER, "utf-8");
  for (const name of GSAP_SCRIPTS) {
    if (!existsSync(path.join(GSAP_DIST, name))) {
      throw new Error(`gsap is missing (${name}). Run: cd render && npm install`);
    }
  }
  const motionSources = [
    ...(await Promise.all(GSAP_SCRIPTS.map((name) => readFile(path.join(GSAP_DIST, name), "utf-8")))),
    await readFile(MOTION_SCRIPT, "utf-8"),
    await readFile(CHARACTER_SCRIPT, "utf-8"),
  ];
  const written = [];
  const failures = [];

  try {
    const page = await browser.newPage();
    await page.setViewport({
      width: manifest.width,
      height: manifest.height,
      deviceScaleFactor: manifest.scale || 1,
    });
    let globalFrame = 1;
    for (const scene of manifest.scenes || []) {
      try {
        const frames = Math.max(1, Math.round(Number(scene.frames || 1)));
        const sceneSeconds = frames / fps;
        const lotties = await loadLotties(scene, registry, libraryRoot, manifest.theme);
        const entrance = await loadEntrance(scene, registry, libraryRoot, sceneSeconds);
        const motionName = scene.motion || manifest.motion || "none";
        if (!MOTIONS.includes(motionName)) {
          throw new Error(
            `unknown motion ${JSON.stringify(motionName)}; pick one of ${MOTIONS.join(", ")}`
          );
        }
        let aspect;
        if (manifest.deck) {
          aspect = await buildDeckPage(page, scene, manifest, lotties);
        } else {
          aspect = (manifest.height * 0.70) / Math.max(1, manifest.width * 0.90);
          await page.setContent(sceneHtml(scene, manifest, lotties), { waitUntil: "load" });
        }
        await page.addScriptTag({ content: playerSource });
        await initialiseLotties(page, lotties);
        await page.evaluate(() => document.fonts.ready);
        await loadMotion(page, motionSources);
        const spec = motionSpec(scene, manifest, entrance, sceneSeconds, aspect);
        const built = await buildTimeline(page, spec);
        for (const time of Array.isArray(manifest.probe) ? manifest.probe : []) {
          const lines = await page.evaluate((t) => window.__doodleMotion.probe(t), Number(time));
          console.log(`  probe ${scene.id} @ ${time}s`);
          for (const line of lines) console.log(`    ${line}`);
        }

        for (let frame = 0; frame < frames; frame += 1) {
          await seekFrame(page, frame / fps, sceneSeconds);
          const filename = `${String(globalFrame).padStart(6, "0")}.png`;
          // optimizeForSpeed: faster (still lossless) zlib. PNG encoding is most
          // of the per-frame cost, ~2x on textured backgrounds whose grain
          // compresses poorly.
          await page.screenshot({ path: path.join(manifest.outDir, filename), type: "png", optimizeForSpeed: true });
          written.push(filename);
          globalFrame += 1;
        }
        const extras = [
          spec.motion !== "none" ? spec.motion : "",
          `life:${spec.life}`, `title:${spec.titleAnimation}`,
          spec.exit !== "none" ? `exit:${spec.exit}` : "",
          spec.ambient !== "none" ? `ambient:${spec.ambient}` : "",
          spec.beats.length ? `${spec.beats.length} beats` : "",
          `${built.tweens} tweens`,
        ].filter(Boolean).join("  ");
        console.log(`  ${scene.id}: ${frames} frames  ${entrance.id}  ${extras}`);
      } catch (error) {
        const message = String((error && error.message) || error);
        failures.push({ id: scene.id, error: message });
        console.error(`  ${scene.id} FAILED ${message.slice(0, 220)}`);
      }
    }
  } finally {
    await browser.close();
  }

  console.log("RESULT " + JSON.stringify({ written: written.length, failures }));
  if (failures.length) process.exitCode = 1;
}

// `--vocab` prints the motion vocabulary as JSON: make_animated_video.py's
// --check-vocab compares it with the Python lists, so the two cannot drift.
if (process.argv[2] === "--vocab") {
  console.log(JSON.stringify(VOCAB));
} else {
  main().catch((error) => {
    console.error(String((error && error.message) || error));
    process.exit(1);
  });
}
