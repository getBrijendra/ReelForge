/**
 * Give a *still* deck frame motion, and write it out as a numbered PNG
 * sequence the caller turns into one MP4.
 *
 *   node render_motion.mjs manifest.json
 *   node render_motion.mjs --vocab      # the motion vocabulary, as JSON
 *
 * A card, a mermaid diagram, a stick scene, an `svg` illustration, an inspired
 * image poster and a generated image all already have a page: render.mjs lays
 * one out and photographs it. This file lays out the very same page with
 * render.mjs's own `prepareStage`, loads GSAP and frame_motion.js on top of it,
 * and seeks one timeline to each video frame's time before the screenshot. So
 * a moving frame is the still frame plus motion - never a second design that
 * has to be kept in step with the first.
 *
 * The manifest is render.mjs's, with two additions per frame:
 *   "outDir"  where this frame's %06d.png sequence goes (one dir per frame)
 *   "frames"  how many video frames to capture
 *   "motion"  the spec frame_motion.js builds its timeline from
 *
 * A generated image frame has no HTML of its own - it is a finished PNG - so
 * this file gives it the one page it needs: the picture, full bleed, with the
 * same camera and flourishes every other frame gets.
 */

import { readFile, mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { prepareStage, mermaidConfig, findBrowser, MERMAID_JS } from "./render.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const GSAP_DIST = path.join(HERE, "node_modules", "gsap", "dist");
// Order matters only for CustomWiggle and CustomBounce, which extend CustomEase.
const GSAP_SCRIPTS = [
  "gsap.min.js", "CustomEase.min.js", "CustomWiggle.min.js", "CustomBounce.min.js",
  "DrawSVGPlugin.min.js", "MorphSVGPlugin.min.js", "MotionPathPlugin.min.js",
  "SplitText.min.js", "Physics2DPlugin.min.js", "ScrambleTextPlugin.min.js",
  "TextPlugin.min.js", "Flip.min.js",
];
const MOTION_SCRIPT = path.join(HERE, "frame_motion.js");

/* The vocabulary, mirrored in make_diagrams.py so a plan is validated before a
 * render is spent on it. Read out of frame_motion.js rather than written twice:
 * the file declares it once, in the code that implements it. */
async function vocabulary() {
  const source = await readFile(MOTION_SCRIPT, "utf-8");
  const read = (name) => {
    const match = new RegExp(`const ${name} = (\\[[\\s\\S]*?\\]);`).exec(source);
    if (!match) throw new Error(`frame_motion.js has no ${name} list`);
    return JSON.parse(match[1].replace(/,(\s*\])/g, "$1").replace(/'/g, '"'));
  };
  return {
    TEXT: read("TEXT"), STAGE: read("STAGE"), MOTIONS: read("MOTIONS"),
    LIFE: read("LIFE"), ACCENTS: read("ACCENTS"), EXITS: read("EXITS"),
  };
}

const escapeHtml = (value) =>
  String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

/** The one page a finished, full-bleed picture needs to be animated on. */
function imagePage(frame, manifest, dataUrl) {
  const theme = manifest.theme;
  return (
    `<!doctype html><html lang="${escapeHtml(manifest.language || "en")}">` +
    `<head><meta charset="utf-8"><style>` +
    `*{box-sizing:border-box;margin:0;padding:0}` +
    `html,body{width:${manifest.width}px;height:${manifest.height}px;` +
    `background:${theme.bg};overflow:hidden}` +
    `.frame{position:relative;width:100%;height:100%;overflow:hidden;background:${theme.bg}}` +
    `.stage{position:absolute;inset:0;overflow:hidden}` +
    `.motion-image{width:100%;height:100%;display:block;object-fit:cover;` +
    `object-position:center;will-change:transform}` +
    `</style></head><body><div class="frame"><div class="stage">` +
    `<img class="motion-image" src="${dataUrl}" alt=""></div></div></body></html>`
  );
}

/** Read a finished PNG in as a data URL.
 *
 * The page is served from about:blank, which cannot reach file:// at all, so
 * inlining is not an optimisation here - it is the only way the picture loads.
 */
async function inlineImage(file) {
  const bytes = await readFile(file);
  const kind = path.extname(file).toLowerCase() === ".jpg" ? "jpeg" : "png";
  return `data:image/${kind};base64,${bytes.toString("base64")}`;
}

async function loadMotion(page, sources) {
  for (const content of sources) await page.addScriptTag({ content });
  const missing = await page.evaluate(() =>
    ["gsap", "DrawSVGPlugin", "SplitText", "Physics2DPlugin", "TextPlugin",
      "__frameMotion"].filter((name) => !window[name])
  );
  if (missing.length) throw new Error(`motion scripts did not load: ${missing.join(", ")}`);
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error("usage: node render_motion.mjs <manifest.json>");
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
    await readFile(MOTION_SCRIPT, "utf-8"),
  ];
  const needsMermaid = (manifest.frames || []).some((frame) => frame.type === "mermaid");
  const mermaidSource = needsMermaid ? await readFile(MERMAID_JS, "utf-8") : null;
  const config = mermaidConfig(manifest.theme, manifest.fontStack);

  const browser = await puppeteer.launch({
    executablePath: findBrowser(manifest.browser),
    headless: true,
    args: ["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });
  const written = [];
  const failures = [];

  try {
    const page = await browser.newPage();
    await page.setViewport({
      width: manifest.width,
      height: manifest.height,
      deviceScaleFactor: manifest.scale || 1,
    });

    for (const frame of manifest.frames || []) {
      const outDir = frame.outDir;
      const count = Math.max(2, Math.round(Number(frame.frames || fps * 4)));
      try {
        await mkdir(outDir, { recursive: true });
        if (frame.type === "ai_generated_images") {
          if (!frame.imageFile || !existsSync(frame.imageFile)) {
            throw new Error(`no generated image at ${frame.imageFile}`);
          }
          await page.setContent(
            imagePage(frame, manifest, await inlineImage(frame.imageFile)),
            { waitUntil: "load" }
          );
          await page.evaluate(async () => {
            const image = document.querySelector(".motion-image");
            if (image && !image.complete) {
              await new Promise((resolve) => {
                image.addEventListener("load", resolve, { once: true });
                image.addEventListener("error", resolve, { once: true });
              });
            }
            await document.fonts.ready;
          });
        } else {
          await prepareStage(page, frame, manifest, { mermaidSource, mermaidConfig: config });
        }

        await loadMotion(page, motionSources);
        // The theme comes from the manifest rather than from the plan: a
        // flourish is drawn here, in the palette's own colours, and a spec
        // without one paints every accent in `undefined`.
        const spec = {
          ...(frame.motion || {}),
          seconds: count / fps,
          type: frame.type,
          theme: manifest.theme,
        };
        const built = await page.evaluate((data) => window.__frameMotion.build(data), spec);

        for (let index = 0; index < count; index += 1) {
          await page.evaluate((time) => window.__frameMotion.seek(time), index / fps);
          const name = `${String(index + 1).padStart(6, "0")}.png`;
          await page.screenshot({ path: path.join(outDir, name), type: "png" });
        }
        written.push({ id: frame.id, frames: count, ...built.resolved });
        const how = Object.entries(built.resolved)
          .filter(([, value]) => value && value !== "none")
          .map(([key, value]) => `${key}:${value}`)
          .join("  ");
        console.log(`  ${frame.id}: ${count} frames  ${built.tweens} tweens  ${how}`);
      } catch (error) {
        const message = String((error && error.message) || error);
        failures.push({ id: frame.id, error: message });
        console.error(`  ${frame.id}  FAILED  ${message.slice(0, 220)}`);
      }
    }
  } finally {
    await browser.close();
  }

  console.log("RESULT " + JSON.stringify({ written, failures }));
  if (failures.length) process.exitCode = 1;
}

if (process.argv[2] === "--vocab") {
  vocabulary().then((vocab) => console.log(JSON.stringify(vocab)));
} else {
  main().catch((error) => {
    console.error(String((error && error.message) || error));
    process.exit(1);
  });
}
