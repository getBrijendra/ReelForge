/**
 * Render a text-safe thumbnail from a JSON manifest.
 *
 * The caller provides a data URL rather than a local source path. That keeps
 * Chromium's file permissions out of the equation and lets thumbnails use
 * PNG, JPG, WebP, or a still extracted from an MP4 in exactly the same way.
 *
 * A landscape thumbnail is seen at the size of a thumbnail, so the picture
 * covers the whole canvas and the copy sits on a scrim over one side of it. A
 * portrait (shorts) cover is read at phone width, where type over a photograph
 * fights it: the headline gets a solid band across the top ~40% and the
 * picture fills the rest, uncovered.
 *
 * A manifest "fit" of "contain" shows the whole source instead of cropping it
 * to the picture area: the image sits complete over a blurred, darkened copy
 * of itself, so a landscape cover in a portrait canvas loses nothing.
 */

import { readFile, mkdir, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import puppeteer from "puppeteer-core";

const BROWSER_CANDIDATES = [
  process.env.PUPPETEER_EXECUTABLE_PATH,
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];

// Share of a portrait cover given to the headline band above the picture.
const BAND_SHARE = 0.4;

const VARIANTS = ["left-panel", "right-panel", "top-ribbon", "bottom-ribbon", "diagonal-panel"];

const ACCENTS = {
  "left-panel": "#55e6c1",
  "right-panel": "#ffce4b",
  "top-ribbon": "#ff6b9b",
  "bottom-ribbon": "#ae8cff",
  "diagonal-panel": "#49b6ff",
};

function findBrowser(preferred) {
  for (const candidate of [preferred, ...BROWSER_CANDIDATES]) {
    if (candidate && existsSync(candidate)) return candidate;
  }
  throw new Error("No Chrome or Edge found. Set PUPPETEER_EXECUTABLE_PATH or pass --browser.");
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Indic scripts carry marks above and below the line. The tight tracking and
 * sub-1 line height that flatter Latin display type clip those marks, so the
 * type rules follow the text actually being set.
 */
function scriptOf(text) {
  if (/[\u0900-\u097F]/.test(text)) return "devanagari";
  if (/[\u0600-\u06FF\u0980-\u0DFF\u0E00-\u0E7F]/.test(text)) return "indic";
  if (/[\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]/.test(text)) return "cjk";
  return "latin";
}

function style(manifest, shape) {
  const { width, height, portrait } = shape;
  const copy = escapeHtml(manifest.headline) + escapeHtml(manifest.subheadline);
  const script = scriptOf(String(manifest.headline || "") + String(manifest.subheadline || ""));
  const tall = script === "latin" ? 0.98 : script === "cjk" ? 1.12 : 1.32;
  const track = script === "latin" ? "-.04em" : "0";
  // A portrait cover is read at phone width: its type has to be far larger in
  // proportion than a 16:9 thumbnail's, and it gets the full width to use.
  const headline = Math.round(width * (portrait ? 0.125 : 0.085));
  const subtitle = Math.round(headline * (portrait ? 0.4 : 0.42));
  const pad = Math.round(width * (portrait ? 0.062 : 0.05));
  const ink = "#ffffff";
  return [
    "* { box-sizing:border-box; margin:0; padding:0; }",
    `html,body { width:${width}px; height:${height}px; overflow:hidden; }`,
    "body { background:#0b0f1a; font-family:'Nirmala UI','Noto Sans Devanagari','Segoe UI',Arial,sans-serif; }",
    `.thumbnail { position:relative; width:${width}px; height:${height}px; overflow:hidden; background:#0b0f1a; color:${ink}; }`,
    // The picture: full bleed, never distorted, never boxed into a panel.
    ".visual { position:absolute; inset:0; z-index:0; overflow:hidden; }",
    ".visual img { position:absolute; width:var(--src-w,100%); height:var(--src-h,100%); left:var(--src-x,0); top:var(--src-y,0); object-fit:var(--fit,cover); object-position:var(--focus,center); display:block; }",
    // Behind a contained picture, the same image enlarged and blurred fills
    // the canvas so the whole source shows without a letterbox.
    ".visual .backdrop { inset:0; width:100%; height:100%; object-fit:cover; object-position:center; filter:blur(28px) brightness(.45) saturate(1.1); transform:scale(1.12); }",
    // The scrim is what makes text readable on any photograph. It is a layer
    // of its own so a shaped variant can cut the shading without ever cutting
    // a letter.
    ".scrim { position:absolute; inset:0; z-index:1; pointer-events:none; }",
    `.copy { position:absolute; z-index:2; display:flex; flex-direction:column; justify-content:flex-end; gap:${Math.round(headline * 0.2)}px; padding:${pad}px; }`,
    `.eyebrow { color:var(--accent); font-size:${Math.round(subtitle * 0.78)}px; font-weight:900; letter-spacing:.14em; text-transform:uppercase; }`,
    `.headline { font-size:${headline}px; font-weight:950; line-height:${tall}; letter-spacing:${track}; text-wrap:balance; text-shadow:0 ${Math.round(width * 0.004)}px ${Math.round(width * 0.02)}px rgba(0,0,0,.55); }`,
    `.subheadline { color:#e6eeff; font-size:${subtitle}px; font-weight:700; line-height:${Math.max(1.12, tall * 0.92)}; text-shadow:0 2px 12px rgba(0,0,0,.6); }`,
    `.slash { width:${Math.round(headline * 1.25)}px; height:${Math.max(9, Math.round(headline * 0.11))}px; background:var(--accent); border-radius:999px; box-shadow:0 4px 18px rgba(0,0,0,.4); }`,

    // ---- portrait: copy in a solid band across the top ~40%, picture below --
    // A 9:16 cover is read at phone width, where words over a photograph fight
    // it. Giving the headline its own band and the picture the rest keeps
    // both whole: nothing is scrimmed away and nothing is hidden under type.
    `.portrait .visual { top:${BAND_SHARE * 100}%; }`,
    `.portrait .copy { left:0; right:0; top:0; height:${BAND_SHARE * 100}%; justify-content:center; background:linear-gradient(160deg, #0b0f1a 0%, #131a2c 100%); overflow:hidden; }`,
    // The variant's colour wash keeps the layouts distinguishable: it tints
    // the band, never the picture.
    ".portrait .copy::before { content:''; position:absolute; inset:0; z-index:-1; background:radial-gradient(120% 90% at 0% 100%, var(--wash) 0%, transparent 60%); }",
    // A short shadow where the band meets the picture seats one on the other.
    `.portrait .scrim { top:${BAND_SHARE * 100}%; background:linear-gradient(to bottom, rgba(6,9,18,.5) 0%, transparent 12%); }`,

    // ---- landscape: the copy takes one side, over a directional scrim -------
    `.landscape .copy { top:0; bottom:0; width:52%; }`,
    ".landscape.left .copy { left:0; } .landscape.right .copy { right:0; }",
    // A full-height side column reads best optically centred; only the
    // ribbons hug the edge they sit against.
    ".landscape.left .copy, .landscape.right .copy, .landscape.diagonal .copy { justify-content:center; }",
    ".landscape.left .scrim { background:linear-gradient(to right, rgba(6,9,18,.95) 0%, rgba(6,9,18,.88) 34%, rgba(6,9,18,.35) 58%, transparent 84%); }",
    ".landscape.right .scrim { background:linear-gradient(to left, rgba(6,9,18,.95) 0%, rgba(6,9,18,.88) 34%, rgba(6,9,18,.35) 58%, transparent 84%); }",
    ".landscape.band .copy { left:0; right:0; width:100%; top:auto; bottom:0; height:52%; justify-content:flex-end; }",
    ".landscape.band .scrim { background:linear-gradient(to top, rgba(6,9,18,.95) 0%, rgba(6,9,18,.85) 30%, rgba(6,9,18,.3) 56%, transparent 82%); }",
    ".landscape.band-top .copy { left:0; right:0; width:100%; top:0; bottom:auto; height:52%; justify-content:flex-start; }",
    ".landscape.band-top .scrim { background:linear-gradient(to bottom, rgba(6,9,18,.95) 0%, rgba(6,9,18,.85) 30%, rgba(6,9,18,.3) 56%, transparent 82%); }",
    // The diagonal cuts the shading, not the words.
    ".landscape.diagonal .scrim { background:linear-gradient(to right, rgba(6,9,18,.96) 0%, rgba(6,9,18,.9) 40%, rgba(6,9,18,.55) 70%, transparent 100%); clip-path:polygon(0 0, 62% 0, 46% 100%, 0 100%); }",
    ".landscape.diagonal .copy { left:0; width:44%; }",
    ".landscape.left .scrim::after, .landscape.diagonal .scrim::after { content:''; position:absolute; inset:0; background:linear-gradient(to right, var(--wash) 0%, transparent 52%); }",
    ".landscape.right .scrim::after { content:''; position:absolute; inset:0; background:linear-gradient(to left, var(--wash) 0%, transparent 52%); }",
    ".landscape.band .scrim::after { content:''; position:absolute; inset:0; background:linear-gradient(to top, var(--wash) 0%, transparent 46%); }",
    ".landscape.band-top .scrim::after { content:''; position:absolute; inset:0; background:linear-gradient(to bottom, var(--wash) 0%, transparent 46%); }",
    // A hairline of the accent colour anchors the composition at the edge.
    `.edge { position:absolute; z-index:3; background:var(--accent); }`,
    `.portrait .edge { left:0; right:0; top:calc(${BAND_SHARE * 100}% - ${Math.max(4, Math.round(height * 0.003))}px); height:${Math.max(8, Math.round(height * 0.006))}px; }`,
    `.landscape .edge { top:0; bottom:0; width:${Math.max(8, Math.round(width * 0.006))}px; }`,
    ".landscape.left .edge, .landscape.band .edge, .landscape.band-top .edge, .landscape.diagonal .edge { left:0; }",
    ".landscape.right .edge { right:0; }",
    copy ? "" : ".copy, .scrim, .edge { display:none; }",
  ].filter(Boolean).join("\n");
}

/** Map a stored variant onto a layout this canvas shape can actually carry. */
function placement(variant, portrait) {
  if (portrait) return "portrait stack";
  return {
    "left-panel": "landscape left",
    "right-panel": "landscape right",
    "top-ribbon": "landscape band-top",
    "bottom-ribbon": "landscape band",
    "diagonal-panel": "landscape diagonal",
  }[variant] || "landscape right";
}

function html(manifest, shape) {
  const dataUrl = escapeHtml(manifest.source_data_url);
  const variant = VARIANTS.includes(manifest.variant) ? manifest.variant : "right-panel";
  // A channel colour keeps every cover recognisable; otherwise the layout's.
  const accent = /^#[0-9a-f]{6}$/i.test(String(manifest.accent || "")) ? manifest.accent : ACCENTS[variant];
  const head = escapeHtml(manifest.headline);
  const sub = escapeHtml(manifest.subheadline);
  const eyebrow = escapeHtml(manifest.eyebrow ?? "WATCH THIS");
  const chosen = ["center", "top", "bottom", "left", "right"].includes(manifest.focus);
  const focus = chosen ? manifest.focus : "center";
  // A rendered diagram frame carries its own heading, rule and brand footer.
  // Trimming those bands away leaves the thumbnail speaking with one voice.
  // The picture is enlarged so the kept region still covers the canvas, which
  // is a crop, not a stretch: its proportions are untouched.
  const crop = manifest.crop && typeof manifest.crop === "object" ? manifest.crop : {};
  const edge = (name) => Math.min(0.4, Math.max(0, Number(crop[name]) || 0));
  const [top, right, bottom, left] = ["top", "right", "bottom", "left"].map(edge);
  const contain = manifest.fit === "contain";
  const kept = { w: Math.max(0.2, 1 - left - right), h: Math.max(0.2, 1 - top - bottom) };
  const source = {
    w: `${(100 / kept.w).toFixed(4)}%`,
    h: `${(100 / kept.h).toFixed(4)}%`,
    x: `${(-100 * left / kept.w).toFixed(4)}%`,
    y: `${(-100 * top / kept.h).toFixed(4)}%`,
  };
  return `<!doctype html><html lang="${escapeHtml(manifest.language || "en")}"><head><meta charset="utf-8"><style>${
    style(manifest, shape)
  }</style></head><body><main class="thumbnail ${placement(variant, shape.portrait)}" style="--accent:${accent};--wash:${accent}30;--focus:${focus};--src-w:${source.w};--src-h:${source.h};--src-x:${source.x};--src-y:${source.y};--fit:${contain ? "contain" : "cover"}">` +
    `<section class="visual">` +
    (contain ? `<img class="backdrop" src="${dataUrl}" alt="">` : "") +
    `<img class="picture" src="${dataUrl}" alt=""${chosen || contain ? "" : ' data-auto-focus="1"'}></section>` +
    `<div class="scrim"></div><div class="edge"></div>` +
    `<section class="copy">` +
    (eyebrow ? `<div class="eyebrow">${eyebrow}</div>` : "") +
    `<div class="slash"></div>` +
    `<h1 class="headline">${head}</h1>` +
    (sub ? `<p class="subheadline">${sub}</p>` : "") +
    `</section></main></body></html>`;
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error("usage: node render_thumbnail.mjs manifest.json");
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  if (!String(manifest.source_data_url || "").startsWith("data:image/")) {
    throw new Error("manifest source_data_url must be an image data URL");
  }
  if (!manifest.out || !manifest.width || !manifest.height) {
    throw new Error("manifest needs out, width, and height");
  }
  const shape = {
    width: Number(manifest.width),
    height: Number(manifest.height),
    portrait: Number(manifest.height) > Number(manifest.width) * 1.08,
  };
  await mkdir(path.dirname(manifest.out), { recursive: true });
  const browser = await puppeteer.launch({
    executablePath: findBrowser(manifest.browser),
    headless: true,
    args: ["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });
  try {
    const page = await browser.newPage();
    await page.setViewport({ width: shape.width, height: shape.height, deviceScaleFactor: 1 });
    await page.setContent(html(manifest, shape), { waitUntil: "load" });
    await page.waitForFunction(() => {
      const image = document.querySelector(".visual img.picture");
      return image && image.complete && image.naturalWidth > 0;
    }, { timeout: 10000 });
    // A tall source in a wide canvas loses its top and bottom to the crop, and
    // a face is almost never in the lower half. Bias the crop upwards rather
    // than beheading the subject the thumbnail is about.
    await page.evaluate(() => {
      const image = document.querySelector(".visual img.picture[data-auto-focus]");
      if (!image) return;
      const source = image.naturalWidth / Math.max(1, image.naturalHeight);
      const box = image.clientWidth / Math.max(1, image.clientHeight);
      if (source < box * 0.9) image.style.objectPosition = "center 26%";
    });
    await page.evaluate(() => document.fonts.ready);
    // Fit the copy to its band. A headline that overflows is the one failure a
    // thumbnail cannot survive, so it shrinks - by up to a third - until the
    // whole block sits inside the space the layout gave it.
    const overhang = scriptOf(String(manifest.headline || "") + String(manifest.subheadline || "")) === "latin" ? 0.08 : 0.26;
    const fitted = await page.evaluate((overhang) => {
      const copy = document.querySelector(".copy");
      const headline = document.querySelector(".headline");
      if (!copy || !headline) return null;
      // Display glyphs - Devanagari matras and conjuncts above all - paint
      // past their line box, so the usable room is a little less than the box
      // arithmetic suggests. Without this the last line loses its tail.
      const room = () => copy.clientHeight
        - (parseFloat(getComputedStyle(copy).paddingTop) + parseFloat(getComputedStyle(copy).paddingBottom))
        - overhang * parseFloat(getComputedStyle(headline).fontSize);
      const used = () => Array.from(copy.children).reduce((total, child) => total + child.offsetHeight, 0)
        + (parseFloat(getComputedStyle(copy).rowGap) || 0) * Math.max(0, copy.children.length - 1);
      const start = parseFloat(getComputedStyle(headline).fontSize);
      let size = start;
      for (let step = 0; step < 24 && used() > room(); step += 1) {
        size *= 0.95;
        if (size < start * 0.62) break;
        headline.style.fontSize = `${size}px`;
      }
      // A two-word headline should not sit small in a band built for four:
      // grow it back into the space, stopping before it touches the edges.
      for (let step = 0; step < 12 && used() < room() * 0.88; step += 1) {
        const next = size * 1.06;
        if (next > start * 1.34) break;
        headline.style.fontSize = `${next}px`;
        if (used() > room()) { headline.style.fontSize = `${size}px`; break; }
        size = next;
      }
      return { start: Math.round(start), final: Math.round(size), room: Math.round(room()), used: Math.round(used()) };
    }, overhang);
    if (fitted && fitted.final !== fitted.start) {
      console.log(`FIT headline ${fitted.start}px -> ${fitted.final}px`);
    }
    const shot = await page.screenshot({ type: "png" });
    await writeFile(manifest.out, shot);
    console.log("WROTE " + manifest.out + " (" + Math.round(shot.length / 1024) + " KB)");
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(String((error && error.stack) || error));
  process.exitCode = 1;
});
