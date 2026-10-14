/**
 * Render the text layer of a talking-head edit as a TRANSPARENT PNG sequence.
 *
 *   node render_overlay.mjs manifest.json
 *   node render_overlay.mjs --vocab      # the overlay vocabulary, as JSON
 *
 * Every other renderer in this folder photographs a whole page: a themed
 * background with a stage on it. Here the background is the footage, which
 * ffmpeg owns, so the page is nothing but the captions and the screenshot is
 * taken with `omitBackground` - the one place in this repo that produces RGBA.
 * make_talking_head.py then composites the sequence over the take.
 *
 * Only the spans where something is on screen are rendered. A two-minute clip
 * with six captions is maybe forty seconds of actual overlay, and rendering
 * the other eighty seconds of fully transparent frames is eighty seconds of
 * screenshots thrown away.
 *
 * The manifest:
 *   width, height, fps, seconds     the finished video
 *   theme, seed, beats, chrome      handed straight to overlay_motion.js
 *   spans   [{ id, start, frames, outDir }]  what to actually photograph;
 *           frame i of a span is the video at `start + i / fps` seconds
 */

import { readFile, mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { findBrowser } from "./render.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const GSAP_DIST = path.join(HERE, "node_modules", "gsap", "dist");
// Order matters only for CustomWiggle and CustomBounce, which extend CustomEase.
const GSAP_SCRIPTS = [
  "gsap.min.js", "CustomEase.min.js", "CustomWiggle.min.js", "CustomBounce.min.js",
  "DrawSVGPlugin.min.js", "MorphSVGPlugin.min.js", "MotionPathPlugin.min.js",
  "SplitText.min.js", "Physics2DPlugin.min.js", "ScrambleTextPlugin.min.js",
  "TextPlugin.min.js",
];
// frame_motion.js first: overlay_motion.js takes its entrances off the
// helpers that file exports rather than carrying a second copy of them.
const MOTION_SCRIPTS = [
  path.join(HERE, "frame_motion.js"),
  path.join(HERE, "overlay_motion.js"),
];

/** The vocabulary, mirrored in make_talking_head.py so an overlay.json is
 * validated before a render is spent on it. */
async function vocabulary() {
  const source = await readFile(path.join(HERE, "frame_motion.js"), "utf-8");
  const read = (name) => {
    const match = new RegExp(`const ${name} = (\\[[\\s\\S]*?\\]);`).exec(source);
    if (!match) throw new Error(`frame_motion.js has no ${name} list`);
    return JSON.parse(match[1].replace(/,(\s*\])/g, "$1").replace(/'/g, '"'));
  };
  const overlay = await readFile(path.join(HERE, "overlay_motion.js"), "utf-8");
  const readOverlay = (name) => {
    const match = new RegExp(`const ${name} = (\\[[\\s\\S]*?\\]);`).exec(overlay);
    return match ? JSON.parse(match[1].replace(/,(\s*\])/g, "$1").replace(/'/g, '"')) : [];
  };
  return {
    TEXT: read("TEXT"), EXITS: read("EXITS"),
    ALIGN: readOverlay("ALIGN"), SCRIMS: readOverlay("SCRIMS"),
  };
}

/** A page with no background at all.
 *
 * `omitBackground` makes Chrome's default backdrop transparent, but only the
 * default one - any background this stylesheet painted would still be
 * photographed. So nothing here sets one, on html, on body or on the layer.
 */
function overlayPage(manifest) {
  return (
    `<!doctype html><html lang="${manifest.language || "en"}">` +
    `<head><meta charset="utf-8"><style>` +
    `*{box-sizing:border-box;margin:0;padding:0}` +
    `html,body{width:${manifest.width}px;height:${manifest.height}px;` +
    `overflow:hidden;font-family:${manifest.fontStack};` +
    `-webkit-font-smoothing:antialiased}` +
    `</style></head><body></body></html>`
  );
}

async function loadMotion(page, sources) {
  for (const content of sources) await page.addScriptTag({ content });
  const missing = await page.evaluate(() =>
    ["gsap", "SplitText", "TextPlugin", "__frameMotion", "__overlayMotion"]
      .filter((name) => !window[name])
  );
  if (missing.length) {
    throw new Error(`motion scripts did not load: ${missing.join(", ")}`);
  }
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error("usage: node render_overlay.mjs <manifest.json>");
  const manifest = JSON.parse(await readFile(manifestPath, "utf-8"));
  manifest.fontStack =
    manifest.fontStack ||
    "'Nirmala UI','Noto Sans Devanagari','Segoe UI',system-ui,sans-serif";
  const fps = Math.max(1, Number(manifest.fps || 30));

  for (const name of GSAP_SCRIPTS) {
    if (!existsSync(path.join(GSAP_DIST, name))) {
      throw new Error(`gsap is missing (${name}). Run: cd render && npm install`);
    }
  }
  const motionSources = [
    ...(await Promise.all(
      GSAP_SCRIPTS.map((name) => readFile(path.join(GSAP_DIST, name), "utf-8"))
    )),
    ...(await Promise.all(MOTION_SCRIPTS.map((file) => readFile(file, "utf-8")))),
  ];

  const browser = await puppeteer.launch({
    executablePath: findBrowser(manifest.browser),
    headless: true,
    args: ["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });
  let written = 0;
  let built = null;

  try {
    const page = await browser.newPage();
    await page.setViewport({
      width: manifest.width,
      height: manifest.height,
      deviceScaleFactor: manifest.scale || 1,
    });
    await page.setContent(overlayPage(manifest), { waitUntil: "load" });
    await page.evaluate(() => document.fonts.ready);
    await loadMotion(page, motionSources);

    // One timeline for the whole video, built once. Each span then seeks into
    // it at absolute times, so a caption that straddles two spans is the same
    // caption rather than two that happen to look alike.
    built = await page.evaluate((spec) => window.__overlayMotion.build(spec), {
      seconds: manifest.seconds,
      width: manifest.width,
      height: manifest.height,
      theme: manifest.theme,
      seed: manifest.seed,
      beats: manifest.beats || [],
      chrome: manifest.chrome || null,
    });

    for (const span of manifest.spans || []) {
      await mkdir(span.outDir, { recursive: true });
      const count = Math.max(1, Math.round(Number(span.frames)));
      for (let index = 0; index < count; index += 1) {
        const time = Number(span.start) + index / fps;
        await page.evaluate((t) => window.__overlayMotion.seek(t), time);
        const name = `${String(index + 1).padStart(6, "0")}.png`;
        await page.screenshot({
          path: path.join(span.outDir, name),
          type: "png",
          omitBackground: true,
        });
        written += 1;
      }
      console.log(
        `  span ${span.id}: ${count} frames  ` +
        `${Number(span.start).toFixed(2)}s -> ` +
        `${(Number(span.start) + count / fps).toFixed(2)}s`
      );
    }
  } finally {
    await browser.close();
  }

  console.log("RESULT " + JSON.stringify({
    written,
    beats: built ? built.beats : 0,
    tweens: built ? built.tweens : 0,
    duration: built ? built.duration : 0,
  }));
}

if (process.argv[2] === "--vocab") {
  vocabulary().then((vocab) => console.log(JSON.stringify(vocab)));
} else {
  main().catch((error) => {
    console.error(String((error && error.message) || error));
    process.exit(1);
  });
}
