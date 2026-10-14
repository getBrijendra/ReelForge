/**
 * Preview stills for the 3D asset library.
 *
 *   node render/asset_thumbnail.mjs <library dir> <id>=<out.png> [<id>=<out.png> ...] [--browser path]
 *
 * Serves ReelForge/ over HTTP (ES modules do not load from file://),
 * opens generated-assets/3d/preview.html?asset=<id>&shot=1 on the machine's
 * real GPU and screenshots the canvas. Prints `RESULT {json}` last.
 */

import { createReadStream, existsSync, statSync } from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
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
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".css": "text/css" };

const args = process.argv.slice(2);
let browserPath = null;
const jobs = [];
let library = null;
for (let i = 0; i < args.length; i += 1) {
  if (args[i] === "--browser") browserPath = args[++i];
  else if (!library) library = path.resolve(args[i]);
  else {
    const at = args[i].indexOf("=");
    jobs.push({ id: args[i].slice(0, at), out: path.resolve(args[i].slice(at + 1)) });
  }
}
if (!library || !jobs.length) {
  console.error("usage: node asset_thumbnail.mjs <library dir> <id>=<out.png> ...");
  process.exit(2);
}
const libraryUrl = "/" + path.relative(ROOT, library).split(path.sep).join("/");

const browserExe = [browserPath, ...BROWSER_CANDIDATES].find((p) => p && existsSync(p));
if (!browserExe) {
  console.error("No Chrome or Edge found. Pass --browser.");
  process.exit(2);
}

const server = http.createServer((req, res) => {
  const url = decodeURIComponent(new URL(req.url, "http://x").pathname);
  const file = path.resolve(ROOT, "." + url);
  if (!file.startsWith(ROOT) || !existsSync(file) || !statSync(file).isFile()) {
    res.writeHead(404).end();
    return;
  }
  res.writeHead(200, { "Content-Type": TYPES[path.extname(file).toLowerCase()] || "application/octet-stream" });
  createReadStream(file).pipe(res);
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const port = server.address().port;

// Real GPU, no SwiftShader: software GL renders these scenes wrong and slowly.
const browser = await puppeteer.launch({
  executablePath: browserExe, headless: true,
  args: ["--no-sandbox", "--force-color-profile=srgb", "--ignore-gpu-blocklist", "--enable-webgl"],
});
const written = [];
const errors = [];
try {
  for (const job of jobs) {
    const page = await browser.newPage();
    const logs = [];
    page.on("console", (m) => { if (m.type() === "error") logs.push(m.text()); });
    page.on("pageerror", (e) => logs.push(String(e)));
    await page.setViewport({ width: 800, height: 600 });
    try {
      await page.goto(`http://127.0.0.1:${port}${libraryUrl}/preview.html?asset=${encodeURIComponent(job.id)}&shot=1`, { waitUntil: "load" });
      await page.waitForFunction("window.assetPreview && window.assetPreview.ready", { timeout: 30000 });
      const ok = await page.evaluate("window.assetPreview.ready.then(() => window.assetPreview.id)");
      if (!ok) throw new Error(`asset ${job.id} not in manifest`);
      await new Promise((r) => setTimeout(r, 400));
      const canvas = await page.$("#view");
      await canvas.screenshot({ path: job.out });
      written.push(job);
      console.log(`  ${job.id} -> ${job.out}`);
    } catch (error) {
      errors.push({ id: job.id, error: [String(error.message || error), ...logs].join(" | ").slice(0, 1500) });
      console.error(`  ${job.id}: ${errors.at(-1).error}`);
    } finally {
      await page.close();
    }
  }
} finally {
  await browser.close();
  server.close();
}
console.log("RESULT " + JSON.stringify({ written, errors }));
process.exit(errors.length ? 1 : 0);
