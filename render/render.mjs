/**
 * Render a manifest of diagram frames to PNG files with headless Chromium.
 *
 *   node render.mjs manifest.json
 *
 * make_diagrams.py writes the manifest; this file only draws it. Everything is
 * laid out in the browser, so mermaid diagrams, hand-drawn SVG scenes and text
 * cards and OpenCV-prepared inspired images share one font stack, one palette
 * and one frame size.
 *
 * The manifest looks like:
 *   {
 *     "browser": "C:/.../msedge.exe",       // optional, autodetected otherwise
 *     "outDir": ".../project-day6/diagrams",
 *     "width": 1080, "height": 1920, "scale": 1,
 *     "theme": { ... palette from themes.py ... },
 *     "fontStack": "'Nirmala UI', sans-serif",
 *     "frames": [ { "id": "01", "type": "mermaid", ... } ]
 *   }
 */

import { readFile, writeFile, mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { character, characterRadius, CHARACTER_VOCAB } from "./character.mjs";
import { backgroundCss } from "./backgrounds.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const MERMAID_JS = path.join(HERE, "node_modules", "mermaid", "dist", "mermaid.min.js");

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
    "No Chrome or Edge found. Set PUPPETEER_EXECUTABLE_PATH to a browser " +
      "executable, or pass --browser to make_diagrams.py."
  );
}

// Quotes have to go too: mermaid source is carried in a data- attribute, and
// an unescaped " in a node label truncates the diagram halfway through.
const escapeHtml = (value) =>
  String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

/** Text that keeps the line breaks the author typed. */
const richText = (value) => escapeHtml(value).replace(/\n/g, "<br>");

// --------------------------------------------------------------------------
// stick-figure scenes: a small vocabulary drawn as SVG inside a 1000x1000 box,
// so a frame can be written with normalised 0..1 coordinates.
// --------------------------------------------------------------------------

const BOX = 1000;

/* The scene canvas is as wide as BOX and as tall as the stage it sits in, so a
 * 9:16 frame gets a 9:16 canvas and y=0.1..0.9 spans the whole picture area
 * instead of a square floating in the middle. x and every SIZE stay relative to
 * the width, so figures and bubbles keep their proportions whatever the frame
 * shape is; only y is measured against the height. */
const geometry = (aspect) => ({ w: BOX, h: Math.round(BOX * aspect) });
const num = (value, fallback) => (typeof value === "number" ? value : fallback);
const ax = (value, fallback = 0.5) => num(value, fallback) * BOX;
const ay = (value, geom, fallback = 0.5) => num(value, fallback) * geom.h;
const sz = (value, fallback = 0.5) => num(value, fallback) * BOX;

const COLOR_ROLES = new Set([
  "ink", "muted", "primary", "accent", "line", "surface", "surface_2", "bg",
]);

/* Colours are named by role, never by hex, so a scene written for one theme
 * works in all of them. Beyond the roles a theme carries six ordered hues for
 * frames that need more than two colours - "hue1".."hue6" - and scene() turns
 * "auto" into those in order, so a five figure scene can be five colours
 * without the author picking any of them. */
const hueOf = (theme, n) => {
  const hues = theme.hues || [];
  return hues.length ? hues[(n - 1 + hues.length) % hues.length] : theme.primary;
};
const colorOf = (name, theme, fallback = "ink") => {
  if (COLOR_ROLES.has(name)) return theme[name];
  const hue = /^hue([1-9])$/.exec(name || "");
  if (hue) return hueOf(theme, Number(hue[1]));
  return name || theme[fallback];
};

/** Centred caption under a figure or icon. foreignObject, so Devanagari shapes. */
function label(cx, cy, text, color, size) {
  const w = BOX * 0.6;
  return (
    `<foreignObject x="${cx - w / 2}" y="${cy - size}" width="${w}" height="${size * 3}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-label" ` +
    `style="color:${color};font-size:${size}px">${richText(text)}</div>` +
    `</foreignObject>`
  );
}

/** A pose is two arm endpoints, two leg endpoints and a head tilt. Shared with
 *  the doodle figure, so the two can never grow different pose lists. */
function poseLimbs(pose, w, h, neckY, hipY, footY) {
  const arms = {
    stand: [[-w * 0.75, hipY - h * 0.05], [w * 0.75, hipY - h * 0.05]],
    listen: [[-w * 0.85, neckY + h * 0.02], [w * 0.55, neckY - h * 0.06]],
    shout: [[-w * 0.6, hipY - h * 0.02], [w * 0.95, neckY - h * 0.22]],
    point: [[-w * 0.55, hipY - h * 0.05], [w * 1.25, neckY + h * 0.04]],
    slump: [[-w * 0.5, hipY + h * 0.04], [w * 0.5, hipY + h * 0.04]],
    think: [[-w * 0.6, hipY - h * 0.04], [w * 0.35, neckY - h * 0.08]],
    celebrate: [[-w * 0.95, neckY - h * 0.24], [w * 0.95, neckY - h * 0.24]],
    open: [[-w * 1.1, neckY + h * 0.06], [w * 1.1, neckY + h * 0.06]],
    walk: [[-w * 0.85, hipY - h * 0.16], [w * 0.85, hipY + h * 0.06]],
    run: [[-w * 0.95, neckY - h * 0.06], [w * 0.9, hipY - h * 0.02]],
    jump: [[-w * 1.0, neckY - h * 0.28], [w * 1.0, neckY - h * 0.28]],
    wave: [[-w * 0.65, hipY - h * 0.04], [w * 1.05, neckY - h * 0.32]],
    lift: [[-w * 0.35, neckY - h * 0.36], [w * 0.35, neckY - h * 0.36]],
    push: [[w * 1.2, neckY + h * 0.02], [w * 1.2, neckY + h * 0.14]],
    reach: [[-w * 0.5, hipY - h * 0.04], [w * 1.15, neckY - h * 0.36]],
    kneel: [[-w * 0.75, hipY - h * 0.02], [w * 0.7, hipY - h * 0.12]],
    present: [[-w * 0.5, hipY - h * 0.02], [w * 1.35, neckY + h * 0.24]],
  }[pose] || [[-w * 0.75, hipY - h * 0.05], [w * 0.75, hipY - h * 0.05]];

  /* Legs are two lines from one hip, so a pose can only say how far apart and
   * how high the feet are - which is enough for a stride, a leap or a knee. */
  const legs = {
    slump: [[-w * 0.45, footY], [w * 0.45, footY]],
    walk: [[-w * 1.05, footY], [w * 0.5, footY]],
    run: [[-w * 1.25, footY - h * 0.02], [w * 0.8, footY - h * 0.16]],
    jump: [[-w * 1.0, footY - h * 0.14], [w * 1.0, footY - h * 0.14]],
    kneel: [[-w * 0.95, hipY + h * 0.1], [w * 0.55, footY]],
  }[pose] || [[-w * 0.6, footY], [w * 0.6, footY]];

  return {
    arms,
    legs,
    tilt: { listen: -10, slump: 14, think: -8, run: -8, push: -12, reach: -6,
      kneel: 6, walk: -3 }[pose] || 0,
    shoulderY: pose === "slump" ? neckY + h * 0.04 : neckY,
  };
}

/** One stick figure, centred on (x, y), scaled from a 460-unit default height.
 *
 * The default is deliberately large: these frames are watched on a phone at
 * arm's length, where a figure that looks generous on a desktop preview is
 * merely legible. Scenes are capped at 10 items, so bigger parts and fewer
 * of them is the trade being made. */
function figure(item, theme, geom) {
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  const h = 460 * (item.scale ?? 1);
  const stroke = colorOf(item.color, theme, "ink");
  const w = h * 0.42;
  const top = cy - h / 2;
  const headR = h * 0.13;
  const headY = top + headR;
  const neckY = headY + headR;
  const hipY = neckY + h * 0.34;
  const footY = top + h;
  const pose = item.pose || "stand";

  const { arms, legs, tilt, shoulderY } = poseLimbs(pose, w, h, neckY, hipY, footY);

  const parts = [];
  parts.push(
    `<g transform="rotate(${tilt} ${cx} ${headY + headR})">` +
      `<circle cx="${cx}" cy="${headY}" r="${headR}" fill="none" ` +
      `stroke="${stroke}" stroke-width="${h * 0.035}"/>` +
      (pose === "shout"
        ? `<ellipse cx="${cx}" cy="${headY + headR * 0.35}" rx="${headR * 0.3}" ` +
          `ry="${headR * 0.42}" fill="${stroke}"/>`
        : `<circle cx="${cx - headR * 0.35}" cy="${headY - headR * 0.1}" ` +
          `r="${headR * 0.11}" fill="${stroke}"/>` +
          `<circle cx="${cx + headR * 0.35}" cy="${headY - headR * 0.1}" ` +
          `r="${headR * 0.11}" fill="${stroke}"/>`) +
      `</g>`
  );

  if (pose === "meditate") {
    const seatY = hipY + h * 0.06;
    parts.push(
      `<path d="M ${cx} ${neckY} L ${cx} ${seatY}" stroke="${stroke}" ` +
        `stroke-width="${h * 0.035}" stroke-linecap="round" fill="none"/>` +
        `<path d="M ${cx - w} ${seatY} Q ${cx} ${seatY + h * 0.16} ${cx + w} ${seatY}" ` +
        `stroke="${stroke}" stroke-width="${h * 0.035}" fill="none" stroke-linecap="round"/>` +
        `<path d="M ${cx} ${neckY + h * 0.1} Q ${cx - w * 0.9} ${neckY + h * 0.14} ` +
        `${cx - w * 0.8} ${seatY - h * 0.02}" stroke="${stroke}" ` +
        `stroke-width="${h * 0.03}" fill="none" stroke-linecap="round"/>` +
        `<path d="M ${cx} ${neckY + h * 0.1} Q ${cx + w * 0.9} ${neckY + h * 0.14} ` +
        `${cx + w * 0.8} ${seatY - h * 0.02}" stroke="${stroke}" ` +
        `stroke-width="${h * 0.03}" fill="none" stroke-linecap="round"/>`
    );
  } else {
    parts.push(
      `<path d="M ${cx} ${neckY} L ${cx} ${hipY}" stroke="${stroke}" ` +
        `stroke-width="${h * 0.035}" stroke-linecap="round" fill="none"/>`
    );
    for (const [dx, y] of arms) {
      parts.push(
        `<path d="M ${cx} ${shoulderY + h * 0.06} L ${cx + dx} ${y}" ` +
          `stroke="${stroke}" stroke-width="${h * 0.03}" stroke-linecap="round" fill="none"/>`
      );
    }
    for (const [dx, y] of legs) {
      parts.push(
        `<path d="M ${cx} ${hipY} L ${cx + dx} ${y}" stroke="${stroke}" ` +
          `stroke-width="${h * 0.03}" stroke-linecap="round" fill="none"/>`
      );
    }
  }

  if (item.label) {
    parts.push(label(cx, footY + h * 0.12, item.label, stroke, h * 0.1));
  }
  return parts.join("");
}

function bubble(item, theme, geom) {
  const w = sz(item.w, 0.42);
  const h = sz(item.h, 0.16);
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  const size = 58 * (item.scale ?? 1);
  const fill = colorOf(item.fill, theme, "surface");
  const stroke = colorOf(item.color, theme, "primary");
  const text = colorOf(item.text_color, theme, "ink");
  const x = cx - w / 2;
  const y = cy - h / 2;
  const tail = item.tail || "down";
  // Plans on disk carry either form: make_diagrams.py used to rewrite the kind,
  // and the model is told to set the flag.
  const thought = item.thought === true || item.kind === "thought";

  const tails = {
    down: `${cx - 26},${y + h} ${cx + 26},${y + h} ${cx - 6},${y + h + 58}`,
    left: `${x},${cy - 22} ${x},${cy + 22} ${x - 58},${cy + 34}`,
    right: `${x + w},${cy - 22} ${x + w},${cy + 22} ${x + w + 58},${cy + 34}`,
    up: `${cx - 26},${y} ${cx + 26},${y} ${cx - 6},${y - 58}`,
  };

  const pointer = thought
    ? `<circle cx="${cx - 10}" cy="${y + h + 34}" r="18" fill="${fill}" ` +
      `stroke="${stroke}" stroke-width="4"/>` +
      `<circle cx="${cx - 34}" cy="${y + h + 74}" r="10" fill="${fill}" ` +
      `stroke="${stroke}" stroke-width="4"/>`
    : tail === "none"
      ? ""
      : `<polygon points="${tails[tail] || tails.down}" fill="${fill}" ` +
        `stroke="${stroke}" stroke-width="4"/>`;

  return (
    `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${thought ? h / 2 : 34}" ` +
    `fill="${fill}" stroke="${stroke}" stroke-width="5"/>` +
    pointer +
    `<foreignObject x="${x + 26}" y="${y}" width="${w - 52}" height="${h}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-bubble" ` +
    `style="color:${text};font-size:${size}px;height:${h}px">${richText(item.text)}</div>` +
    `</foreignObject>`
  );
}

function boxItem(item, theme, geom) {
  const w = sz(item.w, 0.5);
  const h = sz(item.h, 0.14);
  const x = ax(item.x) - w / 2;
  const y = ay(item.y, geom) - h / 2;
  const fill = colorOf(item.fill, theme, "surface");
  const stroke = colorOf(item.color, theme, "line");
  const text = colorOf(item.text_color, theme, "ink");
  const size = 58 * (item.scale ?? 1);
  return (
    `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${item.sharp ? 6 : 26}" ` +
    `fill="${fill}" stroke="${stroke}" stroke-width="5"/>` +
    `<foreignObject x="${x + 20}" y="${y}" width="${w - 40}" height="${h}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-bubble" ` +
    `style="color:${text};font-size:${size}px;height:${h}px">${richText(item.text)}</div>` +
    `</foreignObject>`
  );
}

function arrow(item, theme, geom) {
  const point = ([x, y]) => [x * BOX, y * geom.h];
  const [x1, y1] = point(item.from || [0.3, 0.5]);
  const [x2, y2] = point(item.to || [0.7, 0.5]);
  const stroke = colorOf(item.color, theme, "accent");
  const id = `h${Math.round(x1)}-${Math.round(y1)}-${Math.round(x2)}-${Math.round(y2)}`;
  const bend = item.curve ?? 0;
  const mx = (x1 + x2) / 2 - (y2 - y1) * bend;
  const my = (y1 + y2) / 2 + (x2 - x1) * bend;
  const d = bend
    ? `M ${x1} ${y1} Q ${mx} ${my} ${x2} ${y2}`
    : `M ${x1} ${y1} L ${x2} ${y2}`;
  const dash = item.dashed ? ` stroke-dasharray="18 14"` : "";
  return (
    `<defs><marker id="${id}" viewBox="0 0 12 12" refX="9" refY="6" markerWidth="7" ` +
    `markerHeight="7" orient="auto-start-reverse">` +
    `<path d="M 0 0 L 12 6 L 0 12 z" fill="${stroke}"/></marker></defs>` +
    `<path d="${d}" stroke="${stroke}" stroke-width="9" fill="none" ` +
    `stroke-linecap="round" marker-end="url(#${id})"${dash}/>` +
    (item.label ? label(mx, my - 26, item.label, stroke, 40) : "")
  );
}

const GLYPHS = {
  check: "\u2713", cross: "\u2715", star: "\u2605", heart: "\u2665",
  bulb: "\ud83d\udca1", question: "?", exclaim: "!", eye: "\ud83d\udc41",
  ear: "\ud83d\udc42", brain: "\ud83e\udde0", clock: "\u23f1", lock: "\ud83d\udd12",
  key: "\ud83d\udd11", spark: "\u2726", pause: "\u23f8", loop: "\u21bb",
  up: "\u2191", down: "\u2193",
};

function icon(item, theme, geom) {
  // Grown, but by less than the figures were: an icon is usually placed
  // beside something - an arrow, a bubble - and its ring plus its caption
  // are what collide first when everything gets bigger at once.
  const size = 180 * (item.scale ?? 1);
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  const color = colorOf(item.color, theme, "accent");
  const glyph = GLYPHS[item.name] || item.name || "\u2605";
  const ring =
    item.ring === false
      ? ""
      : `<circle cx="${cx}" cy="${cy}" r="${size * 0.62}" fill="none" ` +
        `stroke="${color}" stroke-width="6" opacity="0.55"/>`;
  return (
    ring +
    `<foreignObject x="${cx - size}" y="${cy - size * 0.75}" width="${size * 2}" ` +
    `height="${size * 1.6}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-label" ` +
    `style="color:${color};font-size:${size * 0.8}px;line-height:${size * 1.5}px">` +
    `${escapeHtml(glyph)}</div></foreignObject>` +
    (item.label
      ? label(cx, cy + size * 0.98, item.label, colorOf(item.color, theme, "muted"), 52)
      : "")
  );
}

function textItem(item, theme, geom) {
  const sizes = { xs: 44, sm: 56, md: 74, lg: 96, xl: 128 };
  const size = sizes[item.size] || sizes.md;
  const w = sz(item.w, 0.86);
  const color = colorOf(item.color, theme, "ink");
  const align = item.align || "center";
  const x = align === "left" ? ax(item.x, 0.07) : ax(item.x) - w / 2;
  const weight = item.weight || (size >= 76 ? 800 : 600);
  return (
    `<foreignObject x="${x}" y="${ay(item.y, geom) - size}" width="${w}" ` +
    `height="${size * 6}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-label" ` +
    `style="color:${color};font-size:${size}px;text-align:${align};font-weight:${weight};` +
    `line-height:1.3">${richText(item.text)}</div></foreignObject>`
  );
}

function divider(item, theme, geom) {
  const y = ay(item.y, geom);
  const w = sz(item.w, 0.7);
  const color = colorOf(item.color, theme, "line");
  return (
    `<line x1="${BOX / 2 - w / 2}" y1="${y}" x2="${BOX / 2 + w / 2}" y2="${y}" ` +
    `stroke="${color}" stroke-width="4" opacity="0.6" ` +
    `stroke-dasharray="${item.dashed ? "16 14" : "0"}"/>`
  );
}

const DRAWERS = {
  // "thought" is an alias, not a drawer: a plan written before the flag existed
  // names the kind that way, and without it the bubble drew nothing at all.
  figure, bubble, thought: bubble, box: boxItem, arrow, icon, text: textItem,
  divider,
};

function scene(items, theme, aspect) {
  const geom = geometry(aspect);
  // "auto" means "a different hue from the last one that asked", resolved here
  // in author order so the drawers themselves stay stateless.
  let next = 0;
  const body = (items || [])
    .map((item) =>
      item && item.color === "auto" ? { ...item, color: `hue${(next++ % 6) + 1}` } : item
    )
    // One group per item, exactly as doodle() does it: a stick figure is a
    // dozen loose paths, and an animator that staggered "the children of the
    // svg" would take it apart limb by limb. The wrapper draws nothing.
    .map((item, index) => {
      const drawn = item ? (DRAWERS[item.kind] || (() => ""))(item, theme, geom) : "";
      return drawn ? `<g class="item" data-item="${index}">${drawn}</g>` : "";
    })
    .join("\n");
  return (
    `<svg class="scene" viewBox="0 0 ${geom.w} ${geom.h}" ` +
    `preserveAspectRatio="xMidYMid meet">${body}</svg>`
  );
}

// --------------------------------------------------------------------------
// svg frames: one big illustration, drawn from the theme's hues
// --------------------------------------------------------------------------
// A "stick" scene is composed item by item, which suits a moment between
// characters. An "svg" frame is the opposite: one figure that carries the whole
// idea - a rising curve, a climb, a funnel - laid out by the renderer so it
// always fills the frame and can never come back malformed. The model chooses
// the art by name and supplies the labels; everything else is decided here.
//
// Each drawer is (labels, theme, geom) and returns SVG. Keep them bold: three
// or four big parts read on a phone, ten small ones do not.

/** A label placed under or beside a part of an illustration. */
function artLabel(cx, cy, text, color, size, width = BOX * 0.34) {
  if (!text) return "";
  return (
    `<foreignObject x="${cx - width / 2}" y="${cy}" width="${width}" height="${size * 4}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-label" ` +
    `style="color:${color};font-size:${size}px;font-weight:700;line-height:1.25">` +
    `${richText(text)}</div></foreignObject>`
  );
}

/** Text sitting inside a filled shape, so it takes the background colour. */
function artInset(x, y, w, h, text, theme, size) {
  return (
    `<foreignObject x="${x}" y="${y}" width="${w}" height="${h}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-label" ` +
    `style="color:${theme.bg};font-size:${size}px;font-weight:800">` +
    `${richText(text || "")}</div></foreignObject>`
  );
}

/** Rising bars under a sweeping arrow. "it grows". */
function artGrowth(labels, theme, geom) {
  const n = Math.max(2, Math.min(5, labels.length || 4));
  const base = geom.h * 0.74;
  const top = geom.h * 0.24;
  const gap = BOX * 0.04;
  const w = (BOX * 0.82 - gap * (n - 1)) / n;
  const left = BOX * 0.09;
  const parts = [];
  for (let i = 0; i < n; i++) {
    const h = (base - top) * (0.32 + 0.68 * ((i + 1) / n));
    const x = left + i * (w + gap);
    parts.push(
      `<rect x="${x}" y="${base - h}" width="${w}" height="${h}" rx="${w * 0.16}" ` +
        `fill="${hueOf(theme, i + 1)}" opacity="0.92"/>`
    );
    parts.push(artLabel(x + w / 2, base + 26, labels[i], theme.muted, 40, w * 1.12));
  }
  const y0 = base - (base - top) * 0.45;
  const y1 = top - geom.h * 0.03;
  const right = left + BOX * 0.82;
  parts.push(
    `<path d="M ${left} ${y0} Q ${BOX / 2} ${(y0 + y1) / 2 - geom.h * 0.06} ${right} ${y1}" ` +
      `stroke="${theme.ink}" stroke-width="10" fill="none" stroke-linecap="round" opacity="0.85"/>` +
      `<path d="M ${right - 46} ${y1 - 6} L ${right} ${y1} L ${right - 40} ${y1 + 46}" ` +
      `stroke="${theme.ink}" stroke-width="10" fill="none" stroke-linecap="round" ` +
      `stroke-linejoin="round" opacity="0.85"/>`
  );
  return parts.join("");
}

/** Numbered milestones down a winding path. "from here to there". */
function artJourney(labels, theme, geom) {
  const n = Math.max(2, Math.min(5, labels.length || 3));
  const top = geom.h * 0.20;
  const span = geom.h * 0.56;
  const at = (i) => [BOX * (i % 2 === 0 ? 0.30 : 0.70), top + span * (n === 1 ? 0.5 : i / (n - 1))];
  const parts = [];
  let d = "";
  for (let i = 0; i < n; i++) {
    const [x, y] = at(i);
    d += i === 0
      ? `M ${x} ${y}`
      : ` Q ${x < BOX / 2 ? BOX * 0.9 : BOX * 0.1} ${y - span / (n - 1) / 2} ${x} ${y}`;
  }
  parts.push(
    `<path d="${d}" stroke="${theme.line}" stroke-width="14" fill="none" ` +
      `stroke-linecap="round" stroke-dasharray="4 26" opacity="0.75"/>`
  );
  for (let i = 0; i < n; i++) {
    const [x, y] = at(i);
    const c = hueOf(theme, i + 1);
    const r = BOX * 0.055;
    parts.push(
      `<circle cx="${x}" cy="${y}" r="${r * 1.5}" fill="none" stroke="${c}" ` +
        `stroke-width="6" opacity="0.4"/>` +
        `<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>` +
        `<text x="${x}" y="${y + 18}" text-anchor="middle" fill="${theme.bg}" ` +
        `font-size="52" font-weight="800">${i + 1}</text>`
    );
    const side = x < BOX / 2 ? 1 : -1;
    parts.push(artLabel(x + side * BOX * 0.26, y - 44, labels[i], theme.ink, 50, BOX * 0.42));
  }
  return parts.join("");
}

/** A peak, a flag and the path up it. "the hard climb". */
function artMountain(labels, theme, geom) {
  const base = geom.h * 0.76;
  const peak = geom.h * 0.22;
  const c = hueOf(theme, 1);
  const flag = peak - geom.h * 0.075;
  const parts = [
    `<path d="M ${BOX * 0.08} ${base} L ${BOX * 0.5} ${peak} L ${BOX * 0.92} ${base} Z" ` +
      `fill="${c}" opacity="0.30"/>`,
    `<path d="M ${BOX * 0.08} ${base} L ${BOX * 0.5} ${peak} L ${BOX * 0.92} ${base}" ` +
      `stroke="${c}" stroke-width="12" fill="none" stroke-linejoin="round"/>`,
    `<path d="M ${BOX * 0.5} ${peak} L ${BOX * 0.62} ${peak + geom.h * 0.1} ` +
      `L ${BOX * 0.44} ${base * 0.99}" stroke="${theme.line}" stroke-width="9" ` +
      `fill="none" stroke-dasharray="18 20" stroke-linecap="round" opacity="0.9"/>`,
    `<line x1="${BOX * 0.5}" y1="${peak}" x2="${BOX * 0.5}" y2="${flag}" ` +
      `stroke="${theme.ink}" stroke-width="8"/>`,
    `<path d="M ${BOX * 0.5} ${flag} L ${BOX * 0.64} ${flag + geom.h * 0.02} ` +
      `L ${BOX * 0.5} ${flag + geom.h * 0.043} Z" fill="${hueOf(theme, 2)}"/>`,
    `<line x1="${BOX * 0.06}" y1="${base}" x2="${BOX * 0.94}" y2="${base}" ` +
      `stroke="${theme.line}" stroke-width="6" opacity="0.6"/>`,
  ];
  const spots = [
    [BOX * 0.2, base + 26, theme.muted],
    [BOX * 0.5, flag - geom.h * 0.06, theme.ink],
    [BOX * 0.8, base + 26, theme.muted],
  ];
  labels.slice(0, 3).forEach((text, i) => {
    parts.push(artLabel(spots[i][0], spots[i][1], text, spots[i][2], 48, BOX * 0.36));
  });
  return parts.join("");
}

/** A balance beam with two pans. "this against that". */
function artScale(labels, theme, geom) {
  const cx = BOX / 2;
  const pivot = geom.h * 0.6;
  const beam = geom.h * 0.36;
  const tilt = geom.h * 0.05;
  const armW = BOX * 0.32;
  const parts = [
    `<path d="M ${cx} ${pivot} L ${cx - BOX * 0.09} ${geom.h * 0.8} ` +
      `L ${cx + BOX * 0.09} ${geom.h * 0.8} Z" fill="${theme.line}" opacity="0.7"/>`,
    `<line x1="${cx}" y1="${pivot}" x2="${cx}" y2="${beam}" stroke="${theme.line}" stroke-width="12"/>`,
    `<line x1="${cx - armW}" y1="${beam + tilt}" x2="${cx + armW}" y2="${beam - tilt}" ` +
      `stroke="${theme.ink}" stroke-width="12" stroke-linecap="round"/>`,
  ];
  [[cx - armW, beam + tilt, hueOf(theme, 1)], [cx + armW, beam - tilt, hueOf(theme, 2)]]
    .forEach(([x, y, colour], i) => {
      parts.push(
        `<line x1="${x}" y1="${y}" x2="${x}" y2="${y + geom.h * 0.06}" ` +
          `stroke="${theme.line}" stroke-width="7"/>` +
          `<path d="M ${x - BOX * 0.13} ${y + geom.h * 0.06} Q ${x} ${y + geom.h * 0.13} ` +
          `${x + BOX * 0.13} ${y + geom.h * 0.06} Z" fill="${colour}" opacity="0.9"/>`
      );
      parts.push(artLabel(x, y - 100, labels[i], colour, 54, BOX * 0.4));
    });
  return parts.join("");
}

/** Bands narrowing downward. "many in, few out". */
function artFunnel(labels, theme, geom) {
  const n = Math.max(2, Math.min(5, labels.length || 3));
  const top = geom.h * 0.2;
  const bottom = geom.h * 0.78;
  const band = (bottom - top) / n;
  const parts = [];
  for (let i = 0; i < n; i++) {
    const y = top + band * i;
    const wTop = BOX * (0.84 - 0.6 * (i / n));
    const wBot = BOX * (0.84 - 0.6 * ((i + 1) / n));
    parts.push(
      `<path d="M ${BOX / 2 - wTop / 2} ${y} L ${BOX / 2 + wTop / 2} ${y} ` +
        `L ${BOX / 2 + wBot / 2} ${y + band - 10} L ${BOX / 2 - wBot / 2} ${y + band - 10} Z" ` +
        `fill="${hueOf(theme, i + 1)}" opacity="0.9"/>`
    );
    parts.push(artInset(BOX / 2 - wBot / 2, y + band * 0.18, wBot, band, labels[i], theme, 48));
  }
  return parts.join("");
}

/** One centre, several satellites. "it all meets here". */
function artNetwork(labels, theme, geom) {
  const n = Math.max(2, Math.min(6, labels.length ? labels.length - 1 : 4));
  const cx = BOX / 2;
  const cy = geom.h * 0.48;
  const R = Math.min(BOX * 0.34, geom.h * 0.26);
  const parts = [];
  for (let i = 0; i < n; i++) {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    const x = cx + R * Math.cos(a);
    const y = cy + R * Math.sin(a);
    parts.push(
      `<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="${theme.line}" ` +
        `stroke-width="7" opacity="0.7"/>` +
        `<circle cx="${x}" cy="${y}" r="${BOX * 0.062}" fill="${hueOf(theme, i + 2)}"/>`
    );
    parts.push(artLabel(x, y + BOX * 0.088, labels[i + 1], theme.muted, 42, BOX * 0.28));
  }
  parts.push(
    `<circle cx="${cx}" cy="${cy}" r="${BOX * 0.105}" fill="${hueOf(theme, 1)}"/>` +
      artInset(cx - BOX * 0.1, cy - BOX * 0.05, BOX * 0.2, BOX * 0.12, labels[0], theme, 44)
  );
  return parts.join("");
}

/** A ring of numbered stops. "and then it starts again". */
function artCycle(labels, theme, geom) {
  const n = Math.max(2, Math.min(5, labels.length || 3));
  const cx = BOX / 2;
  const cy = geom.h * 0.48;
  const R = Math.min(BOX * 0.3, geom.h * 0.24);
  const parts = [
    `<circle cx="${cx}" cy="${cy}" r="${R}" fill="none" stroke="${theme.line}" ` +
      `stroke-width="12" opacity="0.55" stroke-dasharray="26 22"/>`,
  ];
  for (let i = 0; i < n; i++) {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    const x = cx + R * Math.cos(a);
    const y = cy + R * Math.sin(a);
    parts.push(
      `<circle cx="${x}" cy="${y}" r="${BOX * 0.075}" fill="${hueOf(theme, i + 1)}"/>` +
        `<text x="${x}" y="${y + 18}" text-anchor="middle" fill="${theme.bg}" ` +
        `font-size="52" font-weight="800">${i + 1}</text>`
    );
    // Push the label clear of its own circle, then lift it by half a line so
    // the text sits beside the number rather than under it.
    const out = 1 + (BOX * 0.175) / R;
    parts.push(artLabel(cx + R * out * Math.cos(a), cy + R * out * Math.sin(a) - 28,
                        labels[i], theme.ink, 44, BOX * 0.3));
  }
  return parts.join("");
}

/** A staircase. "one step at a time". */
function artSteps(labels, theme, geom) {
  const n = Math.max(2, Math.min(4, labels.length || 3));
  const base = geom.h * 0.76;
  const top = geom.h * 0.24;
  const w = (BOX * 0.84) / n;
  const parts = [];
  for (let i = 0; i < n; i++) {
    const h = (base - top) * ((i + 1) / n);
    const x = BOX * 0.08 + i * w;
    parts.push(
      `<rect x="${x}" y="${base - h}" width="${w - 12}" height="${h}" rx="18" ` +
        `fill="${hueOf(theme, i + 1)}" opacity="0.92"/>`
    );
    parts.push(artInset(x, base - h + 22, w - 12, h, labels[i], theme, 46));
  }
  return parts.join("");
}

const ART = {
  growth: artGrowth, journey: artJourney, mountain: artMountain,
  scale: artScale, funnel: artFunnel, network: artNetwork,
  cycle: artCycle, steps: artSteps,
};

const ART_NAMES = Object.keys(ART);

function artwork(frame, theme, aspect) {
  const geom = geometry(aspect);
  const draw = ART[frame.art] || ART.journey;
  const labels = (frame.labels || []).map((value) => String(value ?? ""));
  return (
    `<svg class="scene" viewBox="0 0 ${geom.w} ${geom.h}" ` +
    `preserveAspectRatio="xMidYMid meet">${draw(labels, theme, geom)}</svg>`
  );
}


// --------------------------------------------------------------------------
// doodles: a hand-drawn sketch on the same 0..1 canvas a stick scene uses, but
// every stroke is laid down by a wobbly pen instead of drawn exactly. An "svg"
// frame is one illustration the renderer picks the layout for; a "doodle" is a
// scene the author composes out of things - a door, a bag, a wall - so a frame
// can show what the script actually names.
//
// The wobble is seeded from each item's own JSON, so a re-render comes back
// identical down to the byte and editing one item leaves the others alone.
// Every stroke carries data-order, in author order, so a draw-on animation
// could later reveal them one at a time without any generator changing.
// --------------------------------------------------------------------------

const r2 = (value) => Math.round(value * 10) / 10;

/* FNV-1a over the item's JSON, then mulberry32. Seeding on content rather than
 * on position is what makes a hand-edit local: change item 3 and items 1, 2
 * and 4 come back pixel-identical. */
const hash32 = (text) => {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
};
const mulberry32 = (a) => () => {
  a = (a + 0x6d2b79f5) | 0;
  let t = Math.imul(a ^ (a >>> 15), 1 | a);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};
const rngFor = (item, salt) =>
  mulberry32(hash32(JSON.stringify(item ?? null) + "|" + salt));

const wob = (rand, amount) => (rand() * 2 - 1) * amount;

/* Roughness in proportion to how long the stroke is, so a 900-unit ground line
 * and a 40-unit eyebrow look drawn by the same hand. */
const R = (len) => Math.min(9, Math.max(1.6, len * 0.014));

const WIDTHS = { hairline: 4, thin: 6, base: 9, bold: 14 };

/* Both reset per frame in doodle(). */
let ORDER = 0;
let CLIP = 0;

function inkPath(d, color, width, opts = {}) {
  if (!d) return "";
  ORDER += 1;
  const dash = opts.dashed ? ` stroke-dasharray="${opts.dash || "22 16"}"` : "";
  const opacity = opts.opacity ?? 1;
  return (
    `<path data-order="${ORDER}" d="${d}" fill="none" stroke="${color}" ` +
    `stroke-width="${r2(width)}" stroke-linecap="round" stroke-linejoin="round" ` +
    `opacity="${opacity}"${dash}/>`
  );
}

/** One straight run, bowed off its own normal so the pen looks unsteady. */
function rSeg(x1, y1, x2, y2, rand, a) {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const len = Math.hypot(dx, dy) || 1;
  const nx = -dy / len;
  const ny = dx / len;
  const bow = wob(rand, a) * 0.9;
  const c1x = x1 + dx * 0.33 + nx * bow + wob(rand, a * 0.4);
  const c1y = y1 + dy * 0.33 + ny * bow + wob(rand, a * 0.4);
  const c2x = x1 + dx * 0.67 + nx * bow * 0.6 + wob(rand, a * 0.4);
  const c2y = y1 + dy * 0.67 + ny * bow * 0.6 + wob(rand, a * 0.4);
  return (
    `M ${r2(x1 + wob(rand, a))} ${r2(y1 + wob(rand, a))} ` +
    `C ${r2(c1x)} ${r2(c1y)} ${r2(c2x)} ${r2(c2y)} ` +
    `${r2(x2 + wob(rand, a))} ${r2(y2 + wob(rand, a))}`
  );
}

/* Two passes, the second thinner, fainter and wobblier. One pass reads as a
 * wrong line; two read as pressure. */
function rLine(x1, y1, x2, y2, rand, color, width, opts = {}) {
  const a = opts.rough ?? R(Math.hypot(x2 - x1, y2 - y1));
  const passes = opts.passes ?? 2;
  const base = opts.opacity ?? 1;
  let out = "";
  for (let p = 0; p < passes; p++) {
    out += inkPath(rSeg(x1, y1, x2, y2, rand, a * (p ? 1.25 : 1)), color,
      width * (p ? 0.72 : 1), { ...opts, opacity: p ? base * 0.7 : base });
  }
  return out;
}

/** Catmull-Rom through the points, written as cubics. */
function smooth(pts, closed = false) {
  if (!pts || pts.length < 2) return "";
  const p = closed
    ? [pts[pts.length - 1], ...pts, pts[0], pts[1]]
    : [pts[0], ...pts, pts[pts.length - 1]];
  let d = `M ${r2(p[1][0])} ${r2(p[1][1])}`;
  for (let i = 1; i < p.length - 2; i++) {
    const [x0, y0] = p[i - 1];
    const [x1, y1] = p[i];
    const [x2, y2] = p[i + 1];
    const [x3, y3] = p[i + 2];
    d +=
      ` C ${r2(x1 + (x2 - x0) / 6)} ${r2(y1 + (y2 - y0) / 6)} ` +
      `${r2(x2 - (x3 - x1) / 6)} ${r2(y2 - (y3 - y1) / 6)} ${r2(x2)} ${r2(y2)}`;
  }
  return d + (closed ? " Z" : "");
}

const polyD = (pts) =>
  pts.map((p, i) => `${i ? "L" : "M"} ${r2(p[0])} ${r2(p[1])}`).join(" ") + " Z";

const bboxOf = (pts) => {
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  const x = Math.min(...xs);
  const y = Math.min(...ys);
  return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
};

const jitterPts = (pts, rand, a) =>
  pts.map(([x, y]) => [x + wob(rand, a), y + wob(rand, a)]);

/* Corners overshoot by a few percent. That "the pen ran past the corner" tell
 * sells hand-drawn harder than the wobble itself does. */
function rPoly(pts, rand, color, width, opts = {}) {
  const closed = opts.closed !== false;
  const list = closed ? [...pts, pts[0]] : pts;
  let out = "";
  for (let i = 0; i < list.length - 1; i++) {
    const [x1, y1] = list[i];
    const [x2, y2] = list[i + 1];
    const ox = (x2 - x1) * 0.03;
    const oy = (y2 - y1) * 0.03;
    out += rLine(x1 - ox * 0.4, y1 - oy * 0.4, x2 + ox, y2 + oy, rand, color, width, opts);
  }
  return out;
}

/** Two smoothed passes round a curved outline, the second wobblier - the way a
 *  shape drawn in one motion never quite closes on itself. */
function cStroke(pts, rand, color, width, opts = {}) {
  const box = bboxOf(pts);
  const a = opts.rough ?? R((box.w + box.h) * 0.25);
  const base = opts.opacity ?? 1;
  return (
    inkPath(smooth(jitterPts(pts, rand, a), true), color, width, opts) +
    inkPath(smooth(jitterPts(pts, rand, a * 1.3), true), color, width * 0.72,
      { ...opts, opacity: base * 0.7 })
  );
}

/** Sketchy shading inside an outline: hatch, cross-hatch, scribble or a flat
 *  wash. Bands are pushed past the outline's edges and then clipped to it, so
 *  their ends look uneven but can never leak. */
function rFill(outlineD, box, mode, color, rand) {
  if (!mode || mode === "none" || !outlineD) return "";
  if (mode === "solid") {
    ORDER += 1;
    return (
      `<path data-order="${ORDER}" data-fill="1" d="${outlineD}" fill="${color}" ` +
      `stroke="none" opacity="0.18"/>`
    );
  }
  CLIP += 1;
  const id = `hd${CLIP}`;
  const clip = `<defs><clipPath id="${id}"><path d="${outlineD}"/></clipPath></defs>`;

  if (mode === "scribble") {
    const rows = Math.max(4, Math.min(14, Math.round(box.h / 34)));
    const gap = box.h / rows;
    const left = box.x - 10;
    const right = box.x + box.w + 10;
    const pts = [];
    for (let i = 0; i <= rows; i++) {
      const y = box.y + gap * i;
      pts.push(i % 2 ? [right, y] : [left, y]);
      pts.push(i % 2 ? [left, y + gap * 0.5] : [right, y + gap * 0.5]);
    }
    return (
      clip + `<g clip-path="url(#${id})">` +
      inkPath(smooth(jitterPts(pts, rand, 7), false), color, 6, { opacity: 0.55 }) +
      `</g>`
    );
  }

  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2;
  const span = Math.hypot(box.w, box.h) / 2 + 20;
  const step = Math.max(26, Math.min(46, span / 6));
  const groups = [];
  for (const angle of mode === "cross" ? [-38, 44] : [-38]) {
    const lines = [];
    let count = 0;
    for (let y = cy - span; y <= cy + span && count < 40; y += step) {
      count += 1;
      const pad = 6 + rand() * 6;
      lines.push(rLine(cx - span - pad, y, cx + span + pad, y, rand, color, 5,
        { rough: 2.2, passes: 1, opacity: 0.9 }));
    }
    groups.push(`<g transform="rotate(${angle} ${r2(cx)} ${r2(cy)})">${lines.join("")}</g>`);
  }
  return clip + `<g clip-path="url(#${id})" opacity="0.7">${groups.join("")}</g>`;
}

/** Outline plus shading in one call: what every primitive is built from. */
function pShape(pts, rand, color, fill, curved = false, width = WIDTHS.base, opts = {}) {
  if (!pts || pts.length < 2) return "";
  const d = curved ? smooth(pts, true) : polyD(pts);
  return (
    rFill(d, bboxOf(pts), fill, color, rand) +
    (curved
      ? cStroke(pts, rand, color, width, opts)
      : rPoly(pts, rand, color, width, { ...opts, closed: true }))
  );
}

const ring = (cx, cy, rx, ry, n, radiusAt) => {
  const pts = [];
  for (let i = 0; i < n; i++) {
    const t = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    const k = radiusAt ? radiusAt(i) : 1;
    pts.push([cx + Math.cos(t) * rx * k, cy + Math.sin(t) * ry * k]);
  }
  return pts;
};

/** A rough ellipse placed by its centre - knobs, dots, heads, coins. */
function rEllipseAt(cx, cy, rx, ry, rand, color, width, fill = "none") {
  return pShape(ring(cx, cy, rx, ry, 12), rand, color, fill, true, width);
}

const arc = (cx, cy, rx, ry, from, to, rand, color, width, opts = {}) => {
  const pts = [];
  for (let i = 0; i <= 8; i++) {
    const t = from + ((to - from) * i) / 8;
    pts.push([cx + Math.cos(t) * rx, cy + Math.sin(t) * ry]);
  }
  const a = opts.rough ?? R((rx + ry) * 0.5);
  return inkPath(smooth(jitterPts(pts, rand, a), false), color, width, opts);
};

// --- named outlines -------------------------------------------------------

const SHAPES = {
  rect: (cx, cy, rx, ry) => ({
    pts: [[cx - rx, cy - ry], [cx + rx, cy - ry], [cx + rx, cy + ry], [cx - rx, cy + ry]],
    curved: false,
  }),
  triangle: (cx, cy, rx, ry) => ({
    pts: [[cx, cy - ry], [cx + rx, cy + ry], [cx - rx, cy + ry]],
    curved: false,
  }),
  diamond: (cx, cy, rx, ry) => ({
    pts: [[cx, cy - ry], [cx + rx, cy], [cx, cy + ry], [cx - rx, cy]],
    curved: false,
  }),
  star: (cx, cy, rx, ry) => ({
    pts: ring(cx, cy, rx, ry, 10, (i) => (i % 2 ? 0.44 : 1)),
    curved: false,
  }),
  circle: (cx, cy, rx, ry) => {
    const r = Math.min(rx, ry);
    return { pts: ring(cx, cy, r, r, 14), curved: true };
  },
  ellipse: (cx, cy, rx, ry) => ({ pts: ring(cx, cy, rx, ry, 14), curved: true }),
  blob: (cx, cy, rx, ry, rand) => ({
    pts: ring(cx, cy, rx, ry, 7, () => 0.78 + rand() * 0.44),
    curved: true,
  }),
  // Bumps outward only. Alternating in and out gives a spiky star, because
  // the smoothing pulls the inner points into corners.
  cloud: (cx, cy, rx, ry) => ({
    pts: ring(cx, cy, rx, ry, 10, (i) => (i % 2 ? 1 : 1.2)),
    curved: true,
  }),
  heart: (cx, cy, rx, ry) => {
    const pts = [];
    for (let i = 0; i < 16; i++) {
      const t = (i / 16) * Math.PI * 2;
      const x = 16 * Math.sin(t) ** 3;
      const y = 13 * Math.cos(t) - 5 * Math.cos(2 * t) - 2 * Math.cos(3 * t) - Math.cos(4 * t);
      pts.push([cx + (x / 16) * rx, cy - (y / 16) * ry]);
    }
    return { pts, curved: true };
  },
  arch: (cx, cy, rx, ry) => {
    const shoulder = cy - ry * 0.15;
    const pts = [[cx - rx, cy + ry]];
    for (let i = 0; i <= 8; i++) {
      const t = Math.PI - (i / 8) * Math.PI;
      pts.push([cx + Math.cos(t) * rx, shoulder - Math.sin(t) * ry * 0.85]);
    }
    pts.push([cx + rx, cy + ry]);
    return { pts, curved: true };
  },
  hexagon: (cx, cy, rx, ry) => ({ pts: ring(cx, cy, rx, ry, 6), curved: false }),
  pentagon: (cx, cy, rx, ry) => ({ pts: ring(cx, cy, rx, ry, 5), curved: false }),
  octagon: (cx, cy, rx, ry) => ({ pts: ring(cx, cy, rx, ry, 8), curved: false }),
  // Straight sided: smoothing five points rounds the shoulders off and the
  // shield turns into a bowl.
  shield: (cx, cy, rx, ry) => ({
    pts: [[cx - rx, cy - ry], [cx + rx, cy - ry], [cx + rx * 0.94, cy + ry * 0.3],
      [cx + rx * 0.58, cy + ry * 0.8], [cx, cy + ry], [cx - rx * 0.58, cy + ry * 0.8],
      [cx - rx * 0.94, cy + ry * 0.3]],
    curved: false,
  }),
  // A ribbon with a notched tail: the shape a label or a badge line sits on.
  banner: (cx, cy, rx, ry) => ({
    pts: [[cx - rx, cy - ry], [cx + rx, cy - ry], [cx + rx * 0.74, cy],
      [cx + rx, cy + ry], [cx - rx, cy + ry], [cx - rx * 0.74, cy]],
    curved: false,
  }),
  badge: (cx, cy, rx, ry) => ({
    pts: ring(cx, cy, rx, ry, 16, (i) => (i % 2 ? 0.84 : 1)),
    curved: false,
  }),
  plus: (cx, cy, rx, ry) => {
    const w = rx * 0.36;
    const h = ry * 0.36;
    return {
      pts: [[cx - w, cy - ry], [cx + w, cy - ry], [cx + w, cy - h], [cx + rx, cy - h],
        [cx + rx, cy + h], [cx + w, cy + h], [cx + w, cy + ry], [cx - w, cy + ry],
        [cx - w, cy + h], [cx - rx, cy + h], [cx - rx, cy - h], [cx - w, cy - h]],
      curved: false,
    };
  },
  // A stadium walked round properly. roundRectPts gives eight corners, and
  // smoothing those pulls the ends into a lens.
  capsule: (cx, cy, rx, ry) => {
    const r = Math.min(rx, ry);
    const flat = Math.max(0, rx - r);
    const pts = [];
    for (let i = 0; i <= 6; i++) {
      const t = -Math.PI / 2 + (i / 6) * Math.PI;
      pts.push([cx + flat + Math.cos(t) * r, cy + Math.sin(t) * r]);
    }
    for (let i = 0; i <= 6; i++) {
      const t = Math.PI / 2 + (i / 6) * Math.PI;
      pts.push([cx - flat + Math.cos(t) * r, cy + Math.sin(t) * r]);
    }
    return { pts, curved: false };
  },
  chevron: (cx, cy, rx, ry) => ({
    pts: [[cx - rx, cy - ry], [cx + rx * 0.42, cy - ry], [cx + rx, cy],
      [cx + rx * 0.42, cy + ry], [cx - rx, cy + ry], [cx - rx * 0.42, cy]],
    curved: false,
  }),
};

// --- props ----------------------------------------------------------------
//
// Every prop is drawn in its own -100..100 box and placed by a transform, so
// one glyph works at any size, in any theme, at either aspect. They are
// vectors, not characters, so unlike "icon" they need no emoji font installed.

const rRect = (x, y, w, h, rand, color, fill, width = WIDTHS.base) =>
  pShape([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], rand, color, fill, false, width);

const PROPS = {
  box: (rand, c, f) =>
    rRect(-72, -52, 144, 108, rand, c, f) +
    rLine(-72, -18, 72, -18, rand, c, WIDTHS.thin) +
    rLine(0, -52, 0, -18, rand, c, WIDTHS.thin),
  backpack: (rand, c, f) =>
    pShape(ring(0, 10, 66, 70, 10, (i) => (i < 3 ? 0.94 : 1)), rand, c, f, true) +
    // A grab handle on top, not two tall arcs - those read as ears.
    arc(0, -56, 24, 18, Math.PI, Math.PI * 2, rand, c, WIDTHS.thin) +
    rRect(-36, 22, 72, 46, rand, c, "none", WIDTHS.thin) +
    rLine(-62, -14, 62, -14, rand, c, WIDTHS.thin),
  bag: (rand, c, f) =>
    pShape([[-64, -30], [64, -30], [52, 74], [-52, 74]], rand, c, f) +
    arc(0, -30, 34, 40, Math.PI, Math.PI * 2, rand, c, WIDTHS.thin),
  door: (rand, c, f) =>
    rRect(-56, -92, 112, 184, rand, c, f) +
    rRect(-38, -72, 76, 96, rand, c, "none", WIDTHS.thin) +
    rEllipseAt(34, 34, 9, 9, rand, c, WIDTHS.thin, "solid"),
  window: (rand, c, f) =>
    rRect(-72, -72, 144, 144, rand, c, f) +
    rLine(0, -72, 0, 72, rand, c, WIDTHS.thin) +
    rLine(-72, 0, 72, 0, rand, c, WIDTHS.thin),
  // The hands are spinners (character_motion.js applySpinners): in a clip the
  // long hand ticks once a second and the short one creeps; a still is as ever.
  clock: (rand, c, f) =>
    pShape(ring(0, 0, 82, 82, 14), rand, c, f, true) +
    `<g data-spin="6" data-step="6" data-ox="0" data-oy="0">` +
    rLine(0, 0, 0, -50, rand, c, WIDTHS.thin) + `</g>` +
    `<g data-spin="0.5" data-ox="0" data-oy="0">` +
    rLine(0, 0, 40, 16, rand, c, WIDTHS.thin) + `</g>`,
  key: (rand, c, f) =>
    pShape(ring(-52, 0, 34, 34, 12), rand, c, f, true) +
    rLine(-18, 0, 82, 0, rand, c, WIDTHS.base) +
    rLine(58, 0, 58, 32, rand, c, WIDTHS.thin) +
    rLine(80, 0, 80, 26, rand, c, WIDTHS.thin),
  lock: (rand, c, f) =>
    rRect(-58, -8, 116, 92, rand, c, f) +
    arc(0, -8, 36, 44, Math.PI, Math.PI * 2, rand, c, WIDTHS.base) +
    rEllipseAt(0, 32, 11, 11, rand, c, WIDTHS.thin, "solid"),
  coin: (rand, c, f) =>
    pShape(ring(0, 0, 74, 74, 14), rand, c, f, true) +
    pShape(ring(0, 0, 44, 44, 12), rand, c, "none", true, WIDTHS.thin),
  bulb: (rand, c, f) =>
    pShape(ring(0, -18, 56, 62, 12), rand, c, f, true) +
    rRect(-24, 42, 48, 34, rand, c, "none", WIDTHS.thin) +
    rLine(-22, 58, 22, 58, rand, c, WIDTHS.hairline) +
    rLine(-86, -66, -62, -50, rand, c, WIDTHS.thin) +
    rLine(0, -100, 0, -78, rand, c, WIDTHS.thin) +
    rLine(86, -66, 62, -50, rand, c, WIDTHS.thin),
  weight: (rand, c, f) =>
    pShape([[-58, -18], [58, -18], [74, 76], [-74, 76]], rand, c, f) +
    arc(0, -18, 40, 46, Math.PI, Math.PI * 2, rand, c, WIDTHS.base),
  cloud: (rand, c, f) =>
    pShape(ring(0, 0, 92, 56, 12, (i) => (i % 2 ? 0.78 : 1.1)), rand, c, f, true),
  book: (rand, c, f) =>
    rRect(-70, -56, 140, 112, rand, c, f) +
    rLine(0, -56, 0, 56, rand, c, WIDTHS.thin) +
    rLine(-52, -22, -16, -22, rand, c, WIDTHS.hairline) +
    rLine(16, -22, 52, -22, rand, c, WIDTHS.hairline) +
    rLine(-52, 10, -16, 10, rand, c, WIDTHS.hairline),
  phone: (rand, c, f) =>
    rRect(-44, -86, 88, 172, rand, c, f) +
    rRect(-30, -66, 60, 116, rand, c, "none", WIDTHS.thin) +
    rEllipseAt(0, 66, 10, 10, rand, c, WIDTHS.hairline, "solid"),
  cup: (rand, c, f) =>
    pShape([[-54, -34], [54, -34], [42, 66], [-42, 66]], rand, c, f) +
    arc(54, 0, 30, 30, -Math.PI / 2, Math.PI / 2, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-20, -54], [-8, -74], [-20, -94]], rand, 5), false),
      c, WIDTHS.thin, { opacity: 0.75 }) +
    inkPath(smooth(jitterPts([[20, -54], [8, -74], [20, -94]], rand, 5), false),
      c, WIDTHS.thin, { opacity: 0.75 }),
  heart: (rand, c, f) => pShape(SHAPES.heart(0, 0, 84, 78).pts, rand, c, f, true),
  sun: (rand, c, f) => {
    let out = pShape(ring(0, 0, 50, 50, 12), rand, c, f, true);
    for (let i = 0; i < 8; i++) {
      const t = (i / 8) * Math.PI * 2;
      out += rLine(Math.cos(t) * 66, Math.sin(t) * 66,
        Math.cos(t) * 96, Math.sin(t) * 96, rand, c, WIDTHS.thin);
    }
    return out;
  },
  tree: (rand, c, f) =>
    pShape(ring(0, -26, 74, 66, 9, () => 0.82 + rand() * 0.36), rand, c, f, true) +
    rLine(0, 30, 0, 92, rand, c, WIDTHS.base) +
    rLine(0, 56, -30, 34, rand, c, WIDTHS.thin) +
    rLine(0, 68, 28, 48, rand, c, WIDTHS.thin),
  house: (rand, c, f) =>
    rRect(-64, -18, 128, 104, rand, c, f) +
    pShape([[-82, -18], [0, -88], [82, -18]], rand, c, "none") +
    rRect(-20, 30, 40, 56, rand, c, "none", WIDTHS.thin),
  mountain: (rand, c, f) =>
    pShape([[-92, 66], [0, -78], [92, 66]], rand, c, f) +
    inkPath(smooth(jitterPts(
      [[-30, -12], [-12, -26], [4, -14], [22, -30], [34, -16]], rand, 4), false),
      c, WIDTHS.thin, { opacity: 0.8 }),
  ladder: (rand, c) => {
    let out = rLine(-42, -94, -34, 94, rand, c, WIDTHS.base) +
      rLine(42, -94, 34, 94, rand, c, WIDTHS.base);
    for (let i = 0; i < 4; i++) {
      const y = -62 + i * 44;
      out += rLine(-40, y, 40, y, rand, c, WIDTHS.thin);
    }
    return out;
  },
  stairs: (rand, c, f) =>
    pShape([[-90, 84], [-90, 24], [-30, 24], [-30, -24], [30, -24],
      [30, -80], [90, -80], [90, 84]], rand, c, f),
  brick: (rand, c, f) =>
    rRect(-92, -50, 184, 100, rand, c, f) +
    rLine(-92, 0, 92, 0, rand, c, WIDTHS.thin) +
    rLine(-30, -50, -30, 0, rand, c, WIDTHS.thin) +
    rLine(30, 0, 30, 50, rand, c, WIDTHS.thin),
  chain: (rand, c) =>
    pShape(ring(-56, 0, 32, 22, 12), rand, c, "none", true, WIDTHS.thin) +
    pShape(ring(0, 0, 32, 22, 12), rand, c, "none", true, WIDTHS.thin) +
    pShape(ring(56, 0, 32, 22, 12), rand, c, "none", true, WIDTHS.thin),
  hourglass: (rand, c, f) =>
    pShape([[-58, -80], [58, -80], [-58, 80], [58, 80]], rand, c, f) +
    rLine(-70, -88, 70, -88, rand, c, WIDTHS.base) +
    rLine(-70, 88, 70, 88, rand, c, WIDTHS.base),
  flag: (rand, c, f) =>
    rLine(-52, -92, -46, 92, rand, c, WIDTHS.base) +
    pShape([[-48, -86], [70, -60], [-48, -26]], rand, c, f),
  rocket: (rand, c, f) =>
    pShape(ring(0, -6, 40, 78, 12, (i) => (i < 2 || i > 9 ? 0.7 : 1)), rand, c, f, true) +
    pShape([[-40, 34], [-74, 84], [-30, 70]], rand, c, "none") +
    pShape([[40, 34], [74, 84], [30, 70]], rand, c, "none") +
    arc(0, 84, 22, 26, 0, Math.PI, rand, c, WIDTHS.thin),
  gear: (rand, c, f) =>
    pShape(ring(0, 0, 84, 84, 16, (i) => (i % 2 ? 0.72 : 1)), rand, c, f) +
    pShape(ring(0, 0, 30, 30, 10), rand, c, "none", true, WIDTHS.thin),
  check: (rand, c) =>
    rLine(-70, 6, -18, 60, rand, c, WIDTHS.bold) +
    rLine(-18, 60, 72, -58, rand, c, WIDTHS.bold),
  cross: (rand, c) =>
    rLine(-62, -62, 62, 62, rand, c, WIDTHS.bold) +
    rLine(62, -62, -62, 62, rand, c, WIDTHS.bold),

  // --- work, trade and money ------------------------------------------------
  laptop: (rand, c, f) =>
    rRect(-64, -66, 128, 86, rand, c, f) +
    rRect(-50, -54, 100, 62, rand, c, "none", WIDTHS.hairline) +
    pShape([[-92, 20], [92, 20], [78, 50], [-78, 50]], rand, c, "none") +
    rLine(-26, 36, 26, 36, rand, c, WIDTHS.hairline),
  monitor: (rand, c, f) =>
    rRect(-86, -74, 172, 116, rand, c, f) +
    rRect(-70, -60, 140, 88, rand, c, "none", WIDTHS.hairline) +
    rLine(0, 42, 0, 74, rand, c, WIDTHS.base) +
    rLine(-44, 86, 44, 86, rand, c, WIDTHS.thin),
  briefcase: (rand, c, f) =>
    rRect(-84, -32, 168, 110, rand, c, f) +
    arc(0, -32, 34, 34, Math.PI, Math.PI * 2, rand, c, WIDTHS.thin) +
    rLine(-84, 12, 84, 12, rand, c, WIDTHS.thin) +
    rRect(-14, 0, 28, 24, rand, c, "none", WIDTHS.hairline),
  folder: (rand, c, f) =>
    pShape([[-84, -48], [-18, -48], [-2, -24], [84, -24], [84, 62], [-84, 62]], rand, c, f) +
    rLine(-84, -4, 84, -4, rand, c, WIDTHS.hairline),
  clipboard: (rand, c, f) =>
    rRect(-64, -74, 128, 158, rand, c, f) +
    rRect(-26, -90, 52, 30, rand, c, "none", WIDTHS.thin) +
    rLine(-38, -22, 38, -22, rand, c, WIDTHS.hairline) +
    rLine(-38, 10, 38, 10, rand, c, WIDTHS.hairline) +
    rLine(-38, 42, 10, 42, rand, c, WIDTHS.hairline),
  calendar: (rand, c, f) => {
    let out =
      rRect(-78, -64, 156, 140, rand, c, f) +
      rLine(-78, -22, 78, -22, rand, c, WIDTHS.thin) +
      rLine(-46, -90, -46, -52, rand, c, WIDTHS.thin) +
      rLine(46, -90, 46, -52, rand, c, WIDTHS.thin);
    for (let row = 0; row < 2; row++) {
      for (let col = 0; col < 3; col++) {
        out += rEllipseAt(-44 + col * 44, 6 + row * 40, 9, 9, rand, c, WIDTHS.hairline, "solid");
      }
    }
    return out;
  },
  envelope: (rand, c, f) =>
    rRect(-88, -58, 176, 116, rand, c, f) +
    inkPath(smooth(jitterPts([[-88, -58], [0, 12], [88, -58]], rand, 4), false),
      c, WIDTHS.thin) +
    rLine(-88, 58, -20, 2, rand, c, WIDTHS.hairline) +
    rLine(88, 58, 20, 2, rand, c, WIDTHS.hairline),
  // A bar chart, a line chart and a pie: the three shapes a number can take.
  chart: (rand, c, f) => {
    let out = rLine(-90, 80, 90, 80, rand, c, WIDTHS.base);
    for (const [x, top] of [[-78, 20], [-20, -24], [38, -68]]) {
      out += rRect(x, top, 50, 80 - top, rand, c, f, WIDTHS.thin);
    }
    return out;
  },
  graph: (rand, c) => {
    const pts = [[-70, 44], [-24, 6], [16, 26], [70, -58]];
    let out =
      rLine(-82, -74, -82, 76, rand, c, WIDTHS.thin) +
      rLine(-82, 76, 84, 76, rand, c, WIDTHS.thin) +
      inkPath(smooth(jitterPts(pts, rand, 4), false), c, WIDTHS.base);
    for (const [x, y] of pts) {
      out += rEllipseAt(x, y, 9, 9, rand, c, WIDTHS.hairline, "solid");
    }
    return out;
  },
  pie: (rand, c, f) => {
    const wedge = [[16, -8]];
    for (let i = 0; i <= 5; i++) {
      const t = -Math.PI / 2 + (i / 5) * Math.PI * 0.62;
      wedge.push([16 + Math.cos(t) * 76, -8 + Math.sin(t) * 76]);
    }
    return pShape(ring(0, 0, 78, 78, 14), rand, c, f, true) +
      pShape(wedge, rand, c, "solid", false, WIDTHS.thin);
  },
  target: (rand, c, f) =>
    pShape(ring(0, 0, 88, 88, 14), rand, c, f, true) +
    pShape(ring(0, 0, 56, 56, 12), rand, c, "none", true, WIDTHS.thin) +
    rEllipseAt(0, 0, 20, 20, rand, c, WIDTHS.thin, "solid"),
  trophy: (rand, c, f) =>
    pShape([[-56, -78], [56, -78], [44, 12], [-44, 12]], rand, c, f) +
    arc(-56, -50, 30, 30, Math.PI * 0.5, Math.PI * 1.5, rand, c, WIDTHS.thin) +
    arc(56, -50, 30, 30, -Math.PI * 0.5, Math.PI * 0.5, rand, c, WIDTHS.thin) +
    rLine(0, 12, 0, 54, rand, c, WIDTHS.base) +
    rRect(-46, 54, 92, 28, rand, c, "none", WIDTHS.thin),
  medal: (rand, c, f) =>
    rLine(-36, -92, -12, -14, rand, c, WIDTHS.thin) +
    rLine(36, -92, 12, -14, rand, c, WIDTHS.thin) +
    pShape(ring(0, 32, 58, 58, 14), rand, c, f, true) +
    pShape(ring(0, 32, 28, 28, 10, (i) => (i % 2 ? 0.44 : 1)), rand, c, "none",
      false, WIDTHS.thin),
  cart: (rand, c, f) =>
    pShape([[-58, -34], [84, -34], [66, 34], [-42, 34]], rand, c, f) +
    rLine(-92, -68, -64, -68, rand, c, WIDTHS.thin) +
    rLine(-64, -68, -50, 34, rand, c, WIDTHS.thin) +
    rEllipseAt(-32, 66, 16, 16, rand, c, WIDTHS.thin) +
    rEllipseAt(52, 66, 16, 16, rand, c, WIDTHS.thin),
  shop: (rand, c, f) => {
    let out =
      rRect(-84, -16, 168, 98, rand, c, f) +
      pShape([[-92, -52], [92, -52], [84, -16], [-84, -16]], rand, c, "none") +
      rRect(-26, 26, 52, 56, rand, c, "none", WIDTHS.thin);
    for (let i = 1; i < 4; i++) {
      out += rLine(-92 + i * 46, -52, -84 + i * 44, -16, rand, c, WIDTHS.hairline);
    }
    return out;
  },
  tag: (rand, c, f) =>
    pShape([[-88, 0], [-34, -64], [84, -64], [84, 64], [-34, 64]], rand, c, f) +
    rEllipseAt(-40, 0, 14, 14, rand, c, WIDTHS.thin),
  wallet: (rand, c, f) =>
    rRect(-84, -52, 168, 110, rand, c, f) +
    rLine(-84, -14, 84, -14, rand, c, WIDTHS.thin) +
    rRect(28, 2, 56, 34, rand, c, "none", WIDTHS.hairline) +
    rEllipseAt(50, 19, 9, 9, rand, c, WIDTHS.hairline, "solid"),
  cash: (rand, c, f) =>
    rRect(-90, -50, 180, 100, rand, c, f) +
    pShape(ring(0, 0, 28, 28, 12), rand, c, "none", true, WIDTHS.thin) +
    rLine(-72, -30, -72, 30, rand, c, WIDTHS.hairline) +
    rLine(72, -30, 72, 30, rand, c, WIDTHS.hairline),
  piggy: (rand, c, f) =>
    pShape(ring(-8, 8, 76, 58, 12, () => 0.9 + rand() * 0.2), rand, c, f, true) +
    pShape(ring(62, 14, 22, 20, 10), rand, c, "none", true, WIDTHS.thin) +
    pShape([[-42, -50], [-6, -58], [-16, -22]], rand, c, "none", false, WIDTHS.thin) +
    rLine(-28, -6, 6, -6, rand, c, WIDTHS.thin) +
    rLine(-44, 58, -44, 84, rand, c, WIDTHS.thin) +
    rLine(28, 58, 28, 84, rand, c, WIDTHS.thin),
  receipt: (rand, c, f) =>
    pShape([[-58, -90], [58, -90], [58, 74], [30, 58], [0, 82], [-30, 58], [-58, 74]],
      rand, c, f) +
    rLine(-38, -52, 38, -52, rand, c, WIDTHS.hairline) +
    rLine(-38, -20, 38, -20, rand, c, WIDTHS.hairline) +
    rLine(-38, 12, 10, 12, rand, c, WIDTHS.hairline),
  balance: (rand, c, f) => {
    const pan = (x) =>
      arc(x, 8, 30, 24, 0, Math.PI, rand, c, WIDTHS.thin) +
      rLine(x, -46, x, 8, rand, c, WIDTHS.hairline);
    return (
      rLine(-78, -46, 78, -46, rand, c, WIDTHS.base) +
      rLine(0, -46, 0, 74, rand, c, WIDTHS.base) +
      rLine(-44, 86, 44, 86, rand, c, WIDTHS.thin) +
      pShape(ring(0, -60, 14, 14, 10), rand, c, f, true, WIDTHS.thin) +
      pan(-78) + pan(78)
    );
  },
  signpost: (rand, c, f) =>
    rLine(0, -80, 4, 92, rand, c, WIDTHS.base) +
    pShape([[-6, -86], [64, -86], [88, -60], [64, -34], [-6, -34]], rand, c, f) +
    pShape([[6, -14], [-64, -14], [-88, 12], [-64, 38], [6, 38]], rand, c, f),
  megaphone: (rand, c, f) =>
    pShape([[-88, -22], [-30, -22], [38, -78], [38, 70], [-30, 14], [-88, 14]], rand, c, f) +
    arc(52, -4, 20, 28, -Math.PI * 0.5, Math.PI * 0.5, rand, c, WIDTHS.hairline) +
    arc(52, -4, 40, 54, -Math.PI * 0.5, Math.PI * 0.5, rand, c, WIDTHS.hairline),

  // --- tools and screens ----------------------------------------------------
  server: (rand, c, f) => {
    let out = "";
    for (let i = 0; i < 3; i++) {
      const y = -86 + i * 62;
      out +=
        rRect(-74, y, 148, 50, rand, c, f, WIDTHS.thin) +
        rEllipseAt(-50, y + 25, 8, 8, rand, c, WIDTHS.hairline, "solid") +
        rLine(-24, y + 25, 54, y + 25, rand, c, WIDTHS.hairline);
    }
    return out;
  },
  database: (rand, c, f) =>
    pShape([[-64, -60], [0, -84], [64, -60], [64, 60], [0, 84], [-64, 60]],
      rand, c, f, true, WIDTHS.thin) +
    pShape(ring(0, -60, 64, 22, 12), rand, c, "none", true, WIDTHS.thin) +
    arc(0, 0, 62, 22, 0, Math.PI, rand, c, WIDTHS.hairline),
  wifi: (rand, c) => {
    let out = rEllipseAt(0, 68, 12, 12, rand, c, WIDTHS.hairline, "solid");
    for (let i = 0; i < 3; i++) {
      const r = 36 + i * 32;
      out += arc(0, 68, r, r, Math.PI * 1.22, Math.PI * 1.78, rand, c,
        i ? WIDTHS.thin : WIDTHS.base);
    }
    return out;
  },
  battery: (rand, c, f) => {
    let out =
      rRect(-88, -46, 156, 92, rand, c, f) +
      rRect(68, -18, 22, 36, rand, c, "none", WIDTHS.thin);
    for (let i = 0; i < 3; i++) {
      out += rRect(-74 + i * 44, -30, 30, 60, rand, c, "none", WIDTHS.hairline);
    }
    return out;
  },
  plug: (rand, c, f) =>
    rRect(-46, -22, 92, 74, rand, c, f) +
    rLine(-24, -78, -24, -22, rand, c, WIDTHS.thin) +
    rLine(24, -78, 24, -22, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[0, 52], [0, 76], [42, 84], [42, 96]], rand, 4), false),
      c, WIDTHS.thin),
  robot: (rand, c, f) =>
    rRect(-62, -58, 124, 98, rand, c, f) +
    rEllipseAt(-26, -20, 12, 12, rand, c, WIDTHS.thin, "solid") +
    rEllipseAt(26, -20, 12, 12, rand, c, WIDTHS.thin, "solid") +
    rLine(-20, 16, 20, 16, rand, c, WIDTHS.hairline) +
    rLine(0, -58, 0, -84, rand, c, WIDTHS.thin) +
    rEllipseAt(0, -92, 10, 10, rand, c, WIDTHS.hairline, "solid") +
    rRect(-44, 48, 88, 42, rand, c, "none", WIDTHS.thin),
  camera: (rand, c, f) =>
    rRect(-88, -42, 176, 110, rand, c, f) +
    pShape([[-40, -42], [-26, -70], [26, -70], [40, -42]], rand, c, "none") +
    pShape(ring(0, 14, 38, 38, 12), rand, c, "none", true, WIDTHS.thin) +
    rEllipseAt(62, -20, 9, 9, rand, c, WIDTHS.hairline, "solid"),
  mic: (rand, c, f) =>
    pShape(ring(0, -40, 32, 54, 12), rand, c, f, true) +
    arc(0, -20, 56, 56, Math.PI * 0.12, Math.PI * 0.88, rand, c, WIDTHS.thin) +
    rLine(0, 36, 0, 84, rand, c, WIDTHS.base) +
    rLine(-34, 90, 34, 90, rand, c, WIDTHS.thin),
  headphones: (rand, c, f) =>
    arc(0, 6, 78, 76, Math.PI, Math.PI * 2, rand, c, WIDTHS.base) +
    pShape(roundRectPts(-92, 0, 40, 76, 16), rand, c, f, true, WIDTHS.thin) +
    pShape(roundRectPts(52, 0, 40, 76, 16), rand, c, f, true, WIDTHS.thin),
  gamepad: (rand, c, f) =>
    pShape([[-92, -14], [-46, -42], [46, -42], [92, -14], [76, 48], [38, 30],
      [-38, 30], [-76, 48]], rand, c, f, true) +
    rLine(-58, -8, -22, -8, rand, c, WIDTHS.thin) +
    rLine(-40, -26, -40, 10, rand, c, WIDTHS.thin) +
    rEllipseAt(34, -18, 11, 11, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(60, 2, 11, 11, rand, c, WIDTHS.hairline, "solid"),
  globe: (rand, c, f) =>
    pShape(ring(0, 0, 86, 86, 14), rand, c, f, true) +
    pShape(ring(0, 0, 34, 86, 12), rand, c, "none", true, WIDTHS.thin) +
    rLine(-86, 0, 86, 0, rand, c, WIDTHS.thin) +
    arc(0, -38, 76, 30, 0, Math.PI, rand, c, WIDTHS.hairline) +
    arc(0, 38, 76, 30, Math.PI, Math.PI * 2, rand, c, WIDTHS.hairline),
  code: (rand, c) =>
    inkPath(smooth(jitterPts([[-34, -58], [-86, 0], [-34, 58]], rand, 5), false),
      c, WIDTHS.base) +
    inkPath(smooth(jitterPts([[34, -58], [86, 0], [34, 58]], rand, 5), false),
      c, WIDTHS.base) +
    rLine(16, -66, -16, 66, rand, c, WIDTHS.thin),
  eye: (rand, c, f) =>
    pShape([[-92, 0], [-40, -48], [40, -48], [92, 0], [40, 48], [-40, 48]],
      rand, c, f, true) +
    rEllipseAt(0, 0, 26, 26, rand, c, WIDTHS.thin) +
    rEllipseAt(0, 0, 10, 10, rand, c, WIDTHS.hairline, "solid"),

  // --- time and place -------------------------------------------------------
  stopwatch: (rand, c, f) =>
    pShape(ring(0, 14, 76, 76, 14), rand, c, f, true) +
    rRect(-24, -96, 48, 24, rand, c, "none", WIDTHS.thin) +
    rLine(0, -72, 0, -62, rand, c, WIDTHS.thin) +
    rLine(0, 14, 0, -34, rand, c, WIDTHS.thin) +
    rLine(0, 14, 36, 36, rand, c, WIDTHS.hairline),
  bell: (rand, c, f) =>
    pShape([[-66, 46], [-56, -14], [0, -70], [56, -14], [66, 46]], rand, c, f, true) +
    rLine(-80, 48, 80, 48, rand, c, WIDTHS.thin) +
    rEllipseAt(0, 70, 14, 12, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(0, -80, 10, 10, rand, c, WIDTHS.hairline),
  checklist: (rand, c, f) => {
    let out = rRect(-82, -82, 164, 164, rand, c, f);
    for (let i = 0; i < 3; i++) {
      const y = -44 + i * 44;
      out +=
        rRect(-62, y - 14, 28, 28, rand, c, "none", WIDTHS.hairline) +
        rLine(-20, y, 60, y, rand, c, WIDTHS.hairline);
      if (i < 2) {
        out +=
          rLine(-56, y + 2, -48, y + 10, rand, c, WIDTHS.thin) +
          rLine(-48, y + 10, -30, y - 12, rand, c, WIDTHS.thin);
      }
    }
    return out;
  },
  pin: (rand, c, f) =>
    pShape([[0, 92], [-58, 4], [-58, -34], [0, -80], [58, -34], [58, 4]],
      rand, c, f, true) +
    rEllipseAt(0, -24, 22, 22, rand, c, WIDTHS.thin),
  map: (rand, c, f) =>
    pShape([[-88, -58], [-30, -78], [30, -58], [88, -78], [88, 58], [30, 78],
      [-30, 58], [-88, 78]], rand, c, f) +
    rLine(-30, -78, -30, 58, rand, c, WIDTHS.hairline) +
    rLine(30, -58, 30, 78, rand, c, WIDTHS.hairline) +
    inkPath(smooth(jitterPts([[-58, 40], [-16, -6], [22, 24], [64, -32]], rand, 4), false),
      c, WIDTHS.thin, { dashed: true, dash: "16 12" }),
  compass: (rand, c, f) =>
    pShape(ring(0, 0, 86, 86, 14), rand, c, f, true) +
    pShape([[0, -60], [24, 0], [0, 60], [-24, 0]], rand, c, "none", false, WIDTHS.thin) +
    rEllipseAt(0, 0, 9, 9, rand, c, WIDTHS.hairline, "solid") +
    rLine(0, -98, 0, -86, rand, c, WIDTHS.thin),

  // --- weather and growing things -------------------------------------------
  moon: (rand, c, f) => {
    const pts = [];
    const from = Math.PI * 0.32;
    const to = Math.PI * 1.68;
    for (let i = 0; i <= 10; i++) {
      const t = from + ((to - from) * i) / 10;
      pts.push([Math.cos(t) * 86, Math.sin(t) * 86]);
    }
    for (let i = 10; i >= 0; i--) {
      const t = from + ((to - from) * i) / 10;
      pts.push([38 + Math.cos(t) * 78, Math.sin(t) * 78]);
    }
    return pShape(pts, rand, c, f, true);
  },
  star: (rand, c, f) =>
    pShape(ring(0, 0, 92, 92, 10, (i) => (i % 2 ? 0.44 : 1)), rand, c, f),
  rain: (rand, c, f) => {
    let out = pShape(ring(0, -34, 88, 46, 12, (i) => (i % 2 ? 0.78 : 1.1)),
      rand, c, f, true);
    for (let i = 0; i < 3; i++) {
      const x = -48 + i * 48;
      out += rLine(x, 32, x - 14, 84, rand, c, WIDTHS.thin);
    }
    return out;
  },
  leaf: (rand, c, f) =>
    pShape([[-56, 46], [-52, -14], [-14, -60], [40, -66], [64, -22], [40, 30],
      [-14, 58]], rand, c, f, true) +
    inkPath(smooth(jitterPts([[-50, 50], [-6, 8], [46, -42]], rand, 4), false),
      c, WIDTHS.thin) +
    rLine(-50, 50, -84, 86, rand, c, WIDTHS.thin),
  plant: (rand, c, f) =>
    pShape([[-52, 26], [52, 26], [40, 92], [-40, 92]], rand, c, f) +
    rLine(-60, 26, 60, 26, rand, c, WIDTHS.thin) +
    rLine(0, 26, 0, -40, rand, c, WIDTHS.base) +
    pShape([[0, -10], [-64, -34], [-30, -68]], rand, c, "none", true, WIDTHS.thin) +
    pShape([[0, -30], [62, -54], [26, -88]], rand, c, "none", true, WIDTHS.thin),
  flower: (rand, c, f) => {
    let out = "";
    // Five petals rather than six: an odd count reads as a flower instead of
    // as a ring of circles.
    for (let i = 0; i < 5; i++) {
      const t = -Math.PI / 2 + (i / 5) * Math.PI * 2;
      out += pShape(ring(Math.cos(t) * 44, Math.sin(t) * 44 - 26, 32, 32, 10),
        rand, c, f, true, WIDTHS.thin);
    }
    return out +
      rEllipseAt(0, -26, 18, 18, rand, c, WIDTHS.thin, "solid") +
      rLine(0, 8, 0, 92, rand, c, WIDTHS.thin) +
      arc(-26, 56, 26, 18, -Math.PI * 0.5, Math.PI * 0.5, rand, c, WIDTHS.hairline);
  },
  drop: (rand, c, f) =>
    pShape([[0, -90], [46, -8], [46, 32], [0, 76], [-46, 32], [-46, -8]],
      rand, c, f, true),
  fire: (rand, c, f) =>
    pShape([[8, -94], [42, -42], [28, -8], [48, 24], [28, 68], [-8, 88],
      [-44, 60], [-46, 10], [-20, -28]], rand, c, f, true) +
    pShape([[2, 4], [24, 40], [0, 72], [-20, 40]], rand, c, "none", true, WIDTHS.thin),
  wave: (rand, c) => {
    let out = "";
    for (let i = 0; i < 3; i++) {
      const y = -44 + i * 44;
      out += inkPath(
        smooth(jitterPts([[-88, y], [-44, y - 22], [0, y], [44, y + 22], [88, y]],
          rand, 4), false),
        c, i === 1 ? WIDTHS.base : WIDTHS.thin);
    }
    return out;
  },

  // --- getting somewhere ----------------------------------------------------
  car: (rand, c, f) =>
    pShape([[-92, 34], [-70, -8], [-32, -46], [32, -46], [70, -8], [92, 34],
      [92, 52], [-92, 52]], rand, c, f, true) +
    rLine(-28, -44, -28, -6, rand, c, WIDTHS.hairline) +
    rLine(-70, -6, 68, -6, rand, c, WIDTHS.thin) +
    rEllipseAt(-50, 58, 20, 20, rand, c, WIDTHS.thin) +
    rEllipseAt(50, 58, 20, 20, rand, c, WIDTHS.thin),
  bike: (rand, c) =>
    pShape(ring(-54, 34, 42, 42, 14), rand, c, "none", true, WIDTHS.thin) +
    pShape(ring(54, 34, 42, 42, 14), rand, c, "none", true, WIDTHS.thin) +
    rLine(-54, 34, -2, -26, rand, c, WIDTHS.thin) +
    rLine(-2, -26, 54, 34, rand, c, WIDTHS.thin) +
    rLine(-54, 34, 30, -34, rand, c, WIDTHS.hairline) +
    rLine(30, -34, 54, 34, rand, c, WIDTHS.hairline) +
    rLine(14, -46, 46, -46, rand, c, WIDTHS.thin) +
    rLine(-2, -26, -26, -44, rand, c, WIDTHS.thin) +
    rLine(-42, -48, -12, -48, rand, c, WIDTHS.thin),
  plane: (rand, c, f) =>
    pShape([[0, -92], [20, -34], [88, 20], [88, 42], [16, 20], [10, 58],
      [38, 78], [38, 92], [0, 78], [-38, 92], [-38, 78], [-10, 58], [-16, 20],
      [-88, 42], [-88, 20], [-20, -34]], rand, c, f),
  boat: (rand, c, f) =>
    pShape([[-88, 28], [88, 28], [58, 80], [-58, 80]], rand, c, f) +
    rLine(0, 22, 0, -88, rand, c, WIDTHS.base) +
    pShape([[10, -82], [74, 14], [10, 14]], rand, c, "none") +
    pShape([[-10, -56], [-64, 14], [-10, 14]], rand, c, "none"),
  truck: (rand, c, f) =>
    rRect(-92, -52, 108, 98, rand, c, f) +
    pShape([[16, -10], [54, -10], [88, 22], [88, 46], [16, 46]], rand, c, "none") +
    rRect(26, 0, 34, 22, rand, c, "none", WIDTHS.hairline) +
    rEllipseAt(-50, 56, 20, 20, rand, c, WIDTHS.thin) +
    rEllipseAt(56, 56, 20, 20, rand, c, WIDTHS.thin),

  // --- body and everyday ----------------------------------------------------
  apple: (rand, c, f) =>
    pShape(ring(0, 16, 72, 72, 12, (i) => (i === 0 ? 0.84 : 1)), rand, c, f, true) +
    rLine(0, -56, 4, -92, rand, c, WIDTHS.thin) +
    pShape([[8, -84], [58, -92], [26, -58]], rand, c, "none", true, WIDTHS.hairline),
  bottle: (rand, c, f) =>
    rRect(-22, -94, 44, 34, rand, c, "none", WIDTHS.thin) +
    pShape([[-22, -60], [22, -60], [48, -16], [48, 84], [-48, 84], [-48, -16]],
      rand, c, f, true) +
    rLine(-46, 12, 46, 12, rand, c, WIDTHS.hairline),
  pill: (rand, c, f) =>
    `<g transform="rotate(-32)">` +
      pShape(roundRectPts(-88, -34, 176, 68, 34), rand, c, f, true) +
      rLine(0, -34, 0, 34, rand, c, WIDTHS.thin) +
    `</g>`,
  dumbbell: (rand, c, f) =>
    rLine(-48, 0, 48, 0, rand, c, WIDTHS.bold) +
    rRect(-88, -46, 42, 92, rand, c, f, WIDTHS.thin) +
    rRect(46, -46, 42, 92, rand, c, f, WIDTHS.thin),
  shoe: (rand, c, f) =>
    pShape([[-84, 40], [-84, -20], [-48, -20], [-16, 6], [66, 22], [88, 40]],
      rand, c, f, true) +
    rLine(-88, 56, 88, 56, rand, c, WIDTHS.thin),

  // --- making and learning --------------------------------------------------
  pencil: (rand, c, f) =>
    `<g transform="rotate(-38)">` +
      pShape([[-18, -90], [18, -90], [18, 48], [0, 90], [-18, 48]], rand, c, f) +
      rLine(-18, 48, 18, 48, rand, c, WIDTHS.hairline) +
      rLine(-18, -58, 18, -58, rand, c, WIDTHS.hairline) +
    `</g>`,
  note: (rand, c, f) =>
    pShape([[-78, -78], [78, -78], [78, 32], [32, 78], [-78, 78]], rand, c, f) +
    inkPath(smooth(jitterPts([[78, 32], [32, 32], [32, 78]], rand, 4), false),
      c, WIDTHS.hairline) +
    rLine(-52, -38, 52, -38, rand, c, WIDTHS.hairline) +
    rLine(-52, -6, 52, -6, rand, c, WIDTHS.hairline),
  cap: (rand, c, f) =>
    pShape([[0, -66], [96, -22], [0, 24], [-96, -22]], rand, c, f) +
    pShape([[-52, -8], [52, -8], [52, 44], [-52, 44]], rand, c, "none", true, WIDTHS.thin) +
    rLine(80, -14, 80, 54, rand, c, WIDTHS.hairline) +
    rEllipseAt(80, 64, 12, 12, rand, c, WIDTHS.hairline, "solid"),
  ruler: (rand, c, f) => {
    let out = rRect(-88, -34, 176, 68, rand, c, f);
    for (let i = 1; i < 6; i++) {
      out += rLine(-88 + i * 29, -34, -88 + i * 29, i % 2 ? -6 : 8, rand, c, WIDTHS.hairline);
    }
    return out;
  },
  brush: (rand, c, f) =>
    rLine(0, -92, 0, -4, rand, c, WIDTHS.base) +
    rRect(-30, -4, 60, 30, rand, c, "none", WIDTHS.thin) +
    rLine(-30, 12, 30, 12, rand, c, WIDTHS.hairline) +
    pShape([[-30, 26], [30, 26], [16, 92], [-16, 92]], rand, c, f, true),
  palette: (rand, c, f) => {
    let out =
      pShape(ring(0, 0, 88, 74, 10, () => 0.86 + rand() * 0.24), rand, c, f, true) +
      pShape(ring(34, 24, 20, 16, 10), rand, c, "none", true, WIDTHS.hairline);
    for (const [x, y] of [[-46, -22], [-8, -42], [30, -30]]) {
      out += rEllipseAt(x, y, 13, 13, rand, c, WIDTHS.hairline, "solid");
    }
    return out;
  },
  magnifier: (rand, c, f) =>
    pShape(ring(-18, -20, 58, 58, 14), rand, c, f, true) +
    rLine(22, 22, 84, 86, rand, c, WIDTHS.bold),
  puzzle: (rand, c, f) =>
    pShape([[-76, -76], [-10, -76], [-10, -50], [14, -50], [14, -76], [76, -76],
      [76, -14], [50, -14], [50, 10], [76, 10], [76, 76], [-76, 76]], rand, c, f),
  scissors: (rand, c) =>
    rLine(-48, -90, 34, 40, rand, c, WIDTHS.thin) +
    rLine(48, -90, -34, 40, rand, c, WIDTHS.thin) +
    rEllipseAt(-46, 66, 26, 26, rand, c, WIDTHS.thin) +
    rEllipseAt(46, 66, 26, 26, rand, c, WIDTHS.thin) +
    rEllipseAt(0, 16, 7, 7, rand, c, WIDTHS.hairline, "solid"),
  hammer: (rand, c, f) =>
    // Head across the top with a claw at one end, handle straight down: a
    // wedge on a stick reads as a signpost instead.
    pShape([[-78, -80], [40, -80], [40, -34], [-38, -34], [-54, -50], [-78, -36]],
      rand, c, f) +
    rRect(-16, -34, 32, 112, rand, c, f, WIDTHS.thin),
  wrench: (rand, c, f) =>
    // Two open jaws facing opposite ways. Closed rings turn it into a bone.
    `<g transform="rotate(-40)">` +
      arc(0, -62, 33, 33, Math.PI * 0.26, Math.PI * 1.74, rand, c, WIDTHS.base) +
      rRect(-15, -48, 30, 116, rand, c, f, WIDTHS.thin) +
      arc(0, 66, 30, 30, -Math.PI * 0.74, Math.PI * 0.74, rand, c, WIDTHS.base) +
    `</g>`,
  toolbox: (rand, c, f) =>
    rRect(-88, -24, 176, 98, rand, c, f) +
    arc(0, -24, 36, 40, Math.PI, Math.PI * 2, rand, c, WIDTHS.thin) +
    rLine(-88, 8, 88, 8, rand, c, WIDTHS.hairline) +
    rRect(-18, -8, 36, 32, rand, c, "none", WIDTHS.hairline),

  // --- signs and small symbols ----------------------------------------------
  gift: (rand, c, f) =>
    rRect(-82, -34, 164, 108, rand, c, f) +
    rRect(-88, -62, 176, 30, rand, c, "none", WIDTHS.thin) +
    rLine(0, -62, 0, 74, rand, c, WIDTHS.thin) +
    arc(-24, -76, 26, 20, 0, Math.PI * 2, rand, c, WIDTHS.hairline) +
    arc(24, -76, 26, 20, 0, Math.PI * 2, rand, c, WIDTHS.hairline),
  balloon: (rand, c, f) =>
    pShape(ring(0, -30, 58, 66, 12), rand, c, f, true) +
    pShape([[-12, 36], [12, 36], [0, 54]], rand, c, "none", false, WIDTHS.hairline) +
    inkPath(smooth(jitterPts([[0, 54], [18, 74], [-6, 94]], rand, 5), false),
      c, WIDTHS.hairline),
  umbrella: (rand, c, f) => {
    const dome = [];
    for (let i = 0; i <= 8; i++) {
      const t = Math.PI + (i / 8) * Math.PI;
      dome.push([Math.cos(t) * 92, 8 + Math.sin(t) * 84]);
    }
    let out = pShape(dome, rand, c, f, true);
    for (const x of [-46, 46]) out += rLine(x, 8, 0, -74, rand, c, WIDTHS.hairline);
    return out +
      rLine(0, 8, 0, 66, rand, c, WIDTHS.base) +
      arc(-20, 66, 20, 24, 0, Math.PI, rand, c, WIDTHS.thin);
  },
  anchor: (rand, c) =>
    pShape(ring(0, -72, 24, 24, 10), rand, c, "none", true, WIDTHS.thin) +
    rLine(0, -48, 0, 84, rand, c, WIDTHS.base) +
    rLine(-46, -24, 46, -24, rand, c, WIDTHS.thin) +
    arc(0, 8, 76, 76, Math.PI * 0.18, Math.PI * 0.82, rand, c, WIDTHS.thin) +
    rLine(-72, 30, -84, 8, rand, c, WIDTHS.hairline) +
    rLine(72, 30, 84, 8, rand, c, WIDTHS.hairline),
  bridge: (rand, c) => {
    let out =
      rLine(-92, 12, 92, 12, rand, c, WIDTHS.base) +
      rLine(-92, 36, 92, 36, rand, c, WIDTHS.hairline) +
      rLine(-56, -76, -56, 12, rand, c, WIDTHS.thin) +
      rLine(56, -76, 56, 12, rand, c, WIDTHS.thin) +
      inkPath(smooth(jitterPts([[-92, -18], [-56, -76], [0, -20], [56, -76], [92, -18]],
        rand, 4), false), c, WIDTHS.thin);
    for (const x of [-28, 0, 28]) {
      out += rLine(x, 12, x, -44 + Math.abs(x) * 0.5, rand, c, WIDTHS.hairline);
    }
    return out;
  },
  bolt: (rand, c, f) =>
    pShape([[18, -92], [-48, 12], [-6, 12], [-22, 92], [50, -18], [6, -18]], rand, c, f),
  crown: (rand, c, f) =>
    pShape([[-88, 52], [-72, -52], [-36, 2], [0, -68], [36, 2], [72, -52], [88, 52]],
      rand, c, f) +
    rLine(-84, 26, 84, 26, rand, c, WIDTHS.hairline),
  shield: (rand, c, f) =>
    pShape([[-72, -68], [72, -68], [66, 16], [0, 88], [-66, 16]], rand, c, f, true) +
    rLine(0, -52, 0, 62, rand, c, WIDTHS.hairline),
  infinity: (rand, c) => {
    const pts = [];
    for (let i = 0; i < 24; i++) {
      const t = (i / 24) * Math.PI * 2;
      const d = 1 + Math.sin(t) ** 2;
      pts.push([(90 * Math.cos(t)) / d, (90 * Math.sin(t) * Math.cos(t)) / d]);
    }
    return inkPath(smooth(jitterPts(pts, rand, 3), true), c, WIDTHS.base);
  },
  // The one currency mark these decks actually need, drawn rather than typed so
  // it never depends on the frame's font having the glyph.
  rupee: (rand, c) =>
    rLine(-56, -76, 52, -76, rand, c, WIDTHS.base) +
    rLine(-56, -32, 52, -32, rand, c, WIDTHS.base) +
    inkPath(smooth(jitterPts([[-56, 12], [8, 12], [34, -10], [8, -32]], rand, 4), false),
      c, WIDTHS.base) +
    rLine(-30, 12, 48, 90, rand, c, WIDTHS.base),
  dollar: (rand, c) =>
    inkPath(smooth(jitterPts(
      [[46, -52], [-8, -68], [-46, -40], [-4, -6], [40, 22], [4, 62], [-46, 44]],
      rand, 5), false), c, WIDTHS.base) +
    rLine(0, -92, 0, 88, rand, c, WIDTHS.thin),
  calculator: (rand, c, f) => {
    let out =
      rRect(-64, -90, 128, 180, rand, c, f) +
      rRect(-46, -72, 92, 40, rand, c, "none", WIDTHS.thin);
    for (let row = 0; row < 3; row++) {
      for (let col = 0; col < 3; col++) {
        out += rEllipseAt(-34 + col * 34, -2 + row * 32, 9, 9, rand, c,
          WIDTHS.hairline, "solid");
      }
    }
    return out;
  },
  parcel: (rand, c, f) =>
    // One tape band and two flap seams. A full cross of tape draws a window.
    rRect(-84, -50, 168, 108, rand, c, f) +
    rRect(-84, -8, 168, 26, rand, c, "none", WIDTHS.thin) +
    rLine(-30, -50, -30, -8, rand, c, WIDTHS.hairline) +
    rLine(30, -50, 30, -8, rand, c, WIDTHS.hairline),
  ticket: (rand, c, f) =>
    pShape([[-92, -54], [92, -54], [92, -12], [78, 0], [92, 12], [92, 54],
      [-92, 54], [-92, 12], [-78, 0], [-92, -12]], rand, c, f) +
    inkPath(smooth([[28, -54], [28, 54]], false), c, WIDTHS.hairline,
      { dashed: true, dash: "12 10" }) +
    rLine(-64, -16, -8, -16, rand, c, WIDTHS.hairline) +
    rLine(-64, 14, -30, 14, rand, c, WIDTHS.hairline),
  footsteps: (rand, c, f) =>
    pShape(ring(-42, -50, 26, 42, 12), rand, c, f, true) +
    pShape(ring(-42, 0, 16, 13, 10), rand, c, f, true) +
    pShape(ring(36, 8, 26, 42, 12), rand, c, f, true) +
    pShape(ring(36, 58, 16, 13, 10), rand, c, f, true),
  question: (rand, c) =>
    inkPath(smooth(jitterPts(
      [[-44, -48], [-16, -86], [30, -72], [26, -24], [0, -2], [0, 26]], rand, 5), false),
      c, WIDTHS.bold) +
    rEllipseAt(0, 68, 11, 11, rand, c, WIDTHS.thin, "solid"),
  exclaim: (rand, c) =>
    rLine(0, -86, 0, 26, rand, c, WIDTHS.bold) +
    rEllipseAt(0, 68, 11, 11, rand, c, WIDTHS.thin, "solid"),
  plus: (rand, c) =>
    rLine(-72, 0, 72, 0, rand, c, WIDTHS.bold) +
    rLine(0, -72, 0, 72, rand, c, WIDTHS.bold),
  minus: (rand, c) => rLine(-72, 0, 72, 0, rand, c, WIDTHS.bold),

  // --- animals --------------------------------------------------------------
  //
  // All side-on and all built the same way: a body, a head, four legs and one
  // feature that tells it apart from its neighbours - a mane, stripes, a
  // trunk, a fan. At a quarter of the frame that feature is the whole glyph.
  horse: (rand, c, f) =>
    pShape(ring(-8, 4, 60, 32, 12), rand, c, f, true) +
    pShape([[36, -6], [56, -62], [86, -58], [82, -30], [52, 14]], rand, c, f, true) +
    rEllipseAt(74, -50, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rLine(-44, 32, -50, 88, rand, c, WIDTHS.thin) +
    rLine(-18, 34, -20, 88, rand, c, WIDTHS.thin) +
    rLine(20, 34, 24, 88, rand, c, WIDTHS.thin) +
    rLine(44, 28, 50, 88, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-66, -8], [-90, 16], [-80, 56]], rand, 5), false),
      c, WIDTHS.thin) +
    rLine(50, -44, 38, -16, rand, c, WIDTHS.hairline),
  lion: (rand, c, f) =>
    pShape(ring(-18, 12, 54, 30, 12), rand, c, f, true) +
    pShape(ring(46, -28, 44, 44, 12, (i) => (i % 2 ? 0.8 : 1.08)), rand, c, f, true) +
    pShape(ring(46, -28, 25, 25, 10), rand, c, "none", true, WIDTHS.thin) +
    rEllipseAt(38, -32, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(56, -32, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rLine(-46, 38, -50, 86, rand, c, WIDTHS.thin) +
    rLine(-14, 40, -16, 86, rand, c, WIDTHS.thin) +
    rLine(16, 40, 20, 86, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-70, 4], [-92, 28], [-80, 54]], rand, 5), false),
      c, WIDTHS.thin) +
    rEllipseAt(-80, 62, 10, 10, rand, c, WIDTHS.hairline, "solid"),
  tiger: (rand, c, f) =>
    pShape(ring(-12, 10, 58, 30, 12), rand, c, f, true) +
    pShape(ring(50, -20, 30, 28, 12), rand, c, f, true) +
    pShape([[34, -42], [30, -62], [48, -48]], rand, c, "none", false, WIDTHS.hairline) +
    pShape([[66, -42], [70, -62], [52, -48]], rand, c, "none", false, WIDTHS.hairline) +
    rEllipseAt(42, -22, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(58, -22, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rLine(-36, -12, -32, 12, rand, c, WIDTHS.hairline) +
    rLine(-10, -16, -6, 10, rand, c, WIDTHS.hairline) +
    rLine(16, -14, 20, 10, rand, c, WIDTHS.hairline) +
    rLine(-46, 36, -50, 86, rand, c, WIDTHS.thin) +
    rLine(-14, 38, -16, 86, rand, c, WIDTHS.thin) +
    rLine(16, 38, 20, 86, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-68, 2], [-92, 22], [-84, 54]], rand, 5), false),
      c, WIDTHS.thin),
  monkey: (rand, c, f) =>
    pShape(ring(-4, 28, 42, 38, 12), rand, c, f, true) +
    pShape(ring(-4, -42, 34, 32, 12), rand, c, f, true) +
    rEllipseAt(-42, -44, 14, 14, rand, c, WIDTHS.thin) +
    rEllipseAt(34, -44, 14, 14, rand, c, WIDTHS.thin) +
    rEllipseAt(-16, -48, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(6, -48, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    arc(-5, -32, 14, 10, 0, Math.PI, rand, c, WIDTHS.hairline) +
    rLine(-40, 14, -62, 52, rand, c, WIDTHS.thin) +
    rLine(34, 14, 56, 52, rand, c, WIDTHS.thin) +
    rLine(-22, 62, -26, 90, rand, c, WIDTHS.thin) +
    rLine(16, 62, 20, 90, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[38, 42], [78, 32], [84, 68], [60, 76]], rand, 4), false),
      c, WIDTHS.thin),
  elephant: (rand, c, f) =>
    pShape(ring(-22, 0, 60, 46, 12), rand, c, f, true) +
    pShape(ring(46, -4, 34, 36, 12), rand, c, f, true) +
    pShape(ring(26, -14, 25, 27, 10), rand, c, "none", true, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[68, 22], [84, 52], [66, 78], [80, 92]], rand, 4), false),
      c, WIDTHS.base) +
    rLine(58, 24, 78, 42, rand, c, WIDTHS.hairline) +
    rEllipseAt(52, -14, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rLine(-58, 42, -60, 88, rand, c, WIDTHS.base) +
    rLine(-22, 46, -22, 88, rand, c, WIDTHS.base) +
    rLine(14, 44, 16, 88, rand, c, WIDTHS.base) +
    inkPath(smooth(jitterPts([[-80, 0], [-94, 16], [-86, 34]], rand, 4), false),
      c, WIDTHS.thin),
  cow: (rand, c, f) =>
    pShape(ring(-14, 6, 58, 32, 12), rand, c, f, true) +
    pShape(ring(52, -18, 28, 26, 12), rand, c, f, true) +
    pShape([[34, -38], [24, -62], [46, -46]], rand, c, "none", false, WIDTHS.thin) +
    pShape([[70, -38], [80, -62], [58, -46]], rand, c, "none", false, WIDTHS.thin) +
    rEllipseAt(44, -20, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(62, -20, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    pShape(ring(-26, 0, 20, 14, 9, () => 0.8 + rand() * 0.4), rand, c, "solid",
      true, WIDTHS.hairline) +
    rLine(-48, 34, -52, 86, rand, c, WIDTHS.thin) +
    rLine(-16, 36, -18, 86, rand, c, WIDTHS.thin) +
    rLine(14, 36, 18, 86, rand, c, WIDTHS.thin) +
    rLine(40, 32, 46, 86, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-72, 0], [-90, 24], [-84, 52]], rand, 5), false),
      c, WIDTHS.thin),
  dog: (rand, c, f) =>
    pShape(ring(-16, 16, 54, 28, 12), rand, c, f, true) +
    pShape(ring(48, -12, 28, 26, 12), rand, c, f, true) +
    pShape([[30, -28], [22, -66], [50, -38]], rand, c, f, true, WIDTHS.thin) +
    rEllipseAt(56, -12, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(74, -4, 8, 6, rand, c, WIDTHS.hairline, "solid") +
    rLine(-46, 40, -50, 86, rand, c, WIDTHS.thin) +
    rLine(-16, 42, -18, 86, rand, c, WIDTHS.thin) +
    rLine(12, 42, 16, 86, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-66, 6], [-86, -20], [-64, -40]], rand, 5), false),
      c, WIDTHS.thin),
  cat: (rand, c, f) =>
    pShape(ring(-12, 24, 48, 26, 12), rand, c, f, true) +
    pShape(ring(44, -6, 28, 26, 12), rand, c, f, true) +
    pShape([[24, -22], [20, -58], [46, -32]], rand, c, "none", false, WIDTHS.thin) +
    pShape([[64, -22], [70, -58], [46, -32]], rand, c, "none", false, WIDTHS.thin) +
    rEllipseAt(36, -6, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(54, -6, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rLine(-38, 46, -40, 84, rand, c, WIDTHS.thin) +
    rLine(-6, 48, -6, 84, rand, c, WIDTHS.thin) +
    rLine(22, 46, 24, 84, rand, c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-58, 14], [-86, 6], [-80, -34], [-56, -28]], rand, 4), false),
      c, WIDTHS.thin),
  bird: (rand, c, f) =>
    pShape(ring(-8, 8, 52, 38, 12), rand, c, f, true) +
    pShape(ring(44, -34, 24, 22, 12), rand, c, f, true) +
    pShape([[64, -32], [92, -24], [64, -16]], rand, c, "solid", false, WIDTHS.hairline) +
    rEllipseAt(48, -40, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    pShape(ring(-10, 2, 32, 18, 10), rand, c, "none", true, WIDTHS.thin) +
    pShape([[-54, 10], [-92, -14], [-88, 26]], rand, c, "none", false, WIDTHS.thin) +
    rLine(-16, 44, -20, 84, rand, c, WIDTHS.thin) +
    rLine(12, 44, 16, 84, rand, c, WIDTHS.thin),
  fish: (rand, c, f) =>
    pShape(ring(-4, 0, 62, 40, 12), rand, c, f, true) +
    pShape([[-50, 0], [-92, -38], [-92, 38]], rand, c, "none") +
    rEllipseAt(36, -12, 6, 6, rand, c, WIDTHS.hairline, "solid") +
    arc(-4, -40, 26, 20, Math.PI, Math.PI * 2, rand, c, WIDTHS.hairline) +
    arc(-4, 40, 26, 20, 0, Math.PI, rand, c, WIDTHS.hairline) +
    arc(6, 0, 24, 30, Math.PI * 0.5, Math.PI * 1.5, rand, c, WIDTHS.hairline),
  snake: (rand, c) =>
    inkPath(smooth(jitterPts(
      [[-86, 66], [-26, 34], [-62, -12], [-4, -44], [50, -34]], rand, 4), false),
      c, WIDTHS.bold) +
    rEllipseAt(64, -28, 15, 12, rand, c, WIDTHS.thin, "solid") +
    rLine(74, -18, 90, -2, rand, c, WIDTHS.hairline),
  // The one everybody in this audience recognises instantly.
  peacock: (rand, c, f) => {
    let out = "";
    for (let i = 0; i < 7; i++) {
      const t = Math.PI * (1.08 + (i / 6) * 0.84);
      const x = Math.cos(t) * 88;
      const y = 48 + Math.sin(t) * 88;
      out +=
        rLine(2, 48, 2 + (x - 2) * 0.78, 48 + (y - 48) * 0.78, rand, c, WIDTHS.hairline) +
        rEllipseAt(x, y, 11, 11, rand, c, WIDTHS.hairline, f);
    }
    return out +
      pShape(ring(2, 54, 25, 34, 12), rand, c, f, true) +
      pShape(ring(6, 6, 15, 15, 10), rand, c, f, true) +
      rLine(6, -10, 6, -28, rand, c, WIDTHS.hairline) +
      rEllipseAt(6, -32, 5, 5, rand, c, WIDTHS.hairline, "solid") +
      pShape([[20, 8], [40, 12], [20, 16]], rand, c, "solid", false, WIDTHS.hairline);
  },
  goat: (rand, c, f) =>
    pShape(ring(-14, 12, 52, 28, 12), rand, c, f, true) +
    pShape(ring(46, -16, 26, 24, 12), rand, c, f, true) +
    inkPath(smooth(jitterPts([[34, -36], [26, -66], [50, -76]], rand, 4), false),
      c, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[60, -36], [70, -66], [46, -76]], rand, 4), false),
      c, WIDTHS.thin) +
    rEllipseAt(52, -16, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    inkPath(smooth(jitterPts([[46, 8], [52, 32], [42, 46]], rand, 4), false),
      c, WIDTHS.hairline) +
    rLine(-44, 38, -48, 86, rand, c, WIDTHS.thin) +
    rLine(-14, 40, -16, 86, rand, c, WIDTHS.thin) +
    rLine(14, 40, 18, 86, rand, c, WIDTHS.thin) +
    rLine(-64, 4, -80, -20, rand, c, WIDTHS.thin),
  camel: (rand, c, f) =>
    pShape([[-66, 26], [-46, -28], [-14, 6], [18, -32], [50, 12], [58, 36], [-60, 40]],
      rand, c, f, true) +
    pShape([[48, 12], [58, -50], [86, -56], [88, -32], [70, -24], [64, 22]],
      rand, c, f, true) +
    rEllipseAt(76, -46, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rLine(-48, 38, -52, 88, rand, c, WIDTHS.thin) +
    rLine(-18, 40, -20, 88, rand, c, WIDTHS.thin) +
    rLine(14, 40, 18, 88, rand, c, WIDTHS.thin) +
    rLine(42, 38, 48, 88, rand, c, WIDTHS.thin),
  rabbit: (rand, c, f) =>
    pShape(ring(-10, 32, 44, 34, 12), rand, c, f, true) +
    pShape(ring(30, -8, 28, 26, 12), rand, c, f, true) +
    pShape(ring(16, -58, 11, 34, 10), rand, c, f, true) +
    pShape(ring(46, -60, 11, 34, 10), rand, c, f, true) +
    rEllipseAt(38, -10, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    rEllipseAt(-48, 24, 15, 15, rand, c, WIDTHS.thin) +
    rLine(-26, 64, -28, 86, rand, c, WIDTHS.thin) +
    rLine(6, 64, 8, 86, rand, c, WIDTHS.thin),
  butterfly: (rand, c, f) =>
    pShape(ring(-44, -30, 40, 34, 10), rand, c, f, true) +
    pShape(ring(44, -30, 40, 34, 10), rand, c, f, true) +
    pShape(ring(-34, 36, 30, 28, 10), rand, c, f, true) +
    pShape(ring(34, 36, 30, 28, 10), rand, c, f, true) +
    rLine(0, -58, 0, 60, rand, c, WIDTHS.thin) +
    rLine(0, -58, -18, -86, rand, c, WIDTHS.hairline) +
    rLine(0, -58, 18, -86, rand, c, WIDTHS.hairline),
  bee: (rand, c, f) =>
    pShape(ring(2, 16, 48, 36, 12), rand, c, f, true) +
    rLine(-14, -16, -20, 48, rand, c, WIDTHS.thin) +
    rLine(14, -18, 10, 50, rand, c, WIDTHS.thin) +
    pShape(ring(-30, -32, 26, 18, 10), rand, c, "none", true, WIDTHS.hairline) +
    pShape(ring(32, -32, 26, 18, 10), rand, c, "none", true, WIDTHS.hairline) +
    rEllipseAt(-36, 8, 5, 5, rand, c, WIDTHS.hairline, "solid") +
    pShape([[46, 32], [78, 46], [44, 48]], rand, c, "solid", false, WIDTHS.hairline),

  // --- land and water -------------------------------------------------------
  river: (rand, c, f) =>
    pShape([[-92, 86], [-22, -72], [20, -72], [88, 86]], rand, c, f) +
    inkPath(smooth(jitterPts([[-54, 42], [-18, 28], [22, 42], [58, 28]], rand, 4), false),
      c, WIDTHS.hairline) +
    inkPath(smooth(jitterPts([[-34, -8], [-8, -18], [18, -8], [46, -18]], rand, 4), false),
      c, WIDTHS.hairline),
  hill: (rand, c, f) =>
    pShape([[-92, 64], [-50, 4], [-4, 64]], rand, c, f, true) +
    pShape([[-22, 64], [32, -20], [88, 64]], rand, c, f, true) +
    rLine(-92, 66, 92, 66, rand, c, WIDTHS.thin),
  field: (rand, c, f) => {
    let out = pShape([[-92, 88], [-40, -36], [40, -36], [92, 88]], rand, c, f);
    for (let i = 1; i < 4; i++) {
      const t = i / 4;
      out += rLine(-92 + t * 184, 88, -40 + t * 80, -36, rand, c, WIDTHS.hairline);
    }
    return out;
  },
  wheat: (rand, c, f) => {
    let out = rLine(0, 92, 0, -18, rand, c, WIDTHS.thin);
    for (let i = 0; i < 5; i++) {
      const y = -56 + i * 20;
      out +=
        pShape(ring(-20, y, 18, 12, 8), rand, c, f, true, WIDTHS.hairline) +
        pShape(ring(20, y, 18, 12, 8), rand, c, f, true, WIDTHS.hairline);
    }
    return out + pShape(ring(0, -76, 15, 20, 8), rand, c, f, true, WIDTHS.hairline);
  },
  palm: (rand, c, f) => {
    let out = inkPath(smooth(jitterPts([[8, 92], [-4, 30], [10, -28]], rand, 4), false),
      c, WIDTHS.base);
    for (let i = 0; i < 6; i++) {
      const t = Math.PI * (1.02 + (i / 5) * 0.96);
      const tipX = 10 + Math.cos(t) * 84;
      const tipY = -28 + Math.sin(t) * 40 + 34;
      out += inkPath(smooth(jitterPts([
        [10, -28],
        [10 + Math.cos(t) * 50, -28 + Math.sin(t) * 44],
        [tipX, tipY],
      ], rand, 4), false), c, WIDTHS.thin);
      // A short second stroke off the spine is what makes a frond a frond.
      out += inkPath(smooth(jitterPts([
        [10 + Math.cos(t) * 34, -28 + Math.sin(t) * 30],
        [10 + Math.cos(t) * 52, -28 + Math.sin(t) * 30 + 20],
      ], rand, 3), false), c, WIDTHS.hairline, { opacity: 0.85 });
    }
    return out + rEllipseAt(10, -32, 10, 10, rand, c, WIDTHS.hairline, "solid");
  },
  bamboo: (rand, c, f) => {
    let out = "";
    for (const x of [-38, 18]) {
      out += rRect(x - 20, -92, 40, 184, rand, c, f, WIDTHS.thin);
      for (let i = 1; i < 5; i++) {
        out += rLine(x - 20, -92 + i * 37, x + 20, -92 + i * 37, rand, c, WIDTHS.hairline);
      }
    }
    return out +
      pShape([[38, -46], [84, -68], [64, -28]], rand, c, "none", true, WIDTHS.hairline) +
      pShape([[-58, 10], [-92, -12], [-72, 28]], rand, c, "none", true, WIDTHS.hairline);
  },
  cactus: (rand, c, f) =>
    pShape(roundRectPts(-24, -78, 48, 170, 20), rand, c, f) +
    pShape(roundRectPts(-74, -30, 32, 62, 15), rand, c, f) +
    rRect(-46, -4, 26, 16, rand, c, f, WIDTHS.thin) +
    pShape(roundRectPts(42, -50, 32, 62, 15), rand, c, f) +
    rRect(20, -26, 26, 16, rand, c, f, WIDTHS.thin),
  grass: (rand, c) => {
    let out = rLine(-92, 84, 92, 84, rand, c, WIDTHS.thin);
    for (let i = 0; i < 7; i++) {
      const x = -78 + i * 26;
      const lean = (i % 2 ? 1 : -1) * (14 + rand() * 12);
      out += inkPath(smooth(jitterPts(
        [[x, 84], [x + lean * 0.4, 28], [x + lean, -24 - rand() * 40]], rand, 3), false),
        c, WIDTHS.thin);
    }
    return out;
  },
  rock: (rand, c, f) =>
    pShape([[-84, 58], [-56, -20], [-6, -54], [46, -30], [82, 22], [70, 58]], rand, c, f) +
    rLine(-88, 60, 88, 60, rand, c, WIDTHS.thin) +
    rLine(-30, -40, -10, 2, rand, c, WIDTHS.hairline) +
    rLine(-10, 2, 36, -8, rand, c, WIDTHS.hairline),
  pond: (rand, c, f) =>
    pShape(ring(0, 18, 88, 46, 12, () => 0.9 + rand() * 0.2), rand, c, f, true) +
    inkPath(smooth(jitterPts([[-46, 6], [-18, -4], [8, 6]], rand, 3), false),
      c, WIDTHS.hairline) +
    inkPath(smooth(jitterPts([[10, 36], [36, 26], [58, 36]], rand, 3), false),
      c, WIDTHS.hairline) +
    pShape([[-62, -30], [-88, -64], [-50, -56]], rand, c, "none", true, WIDTHS.hairline),
  well: (rand, c, f) =>
    rRect(-56, 8, 112, 82, rand, c, f) +
    rLine(-56, 32, 56, 32, rand, c, WIDTHS.hairline) +
    rLine(-20, 8, -20, 90, rand, c, WIDTHS.hairline) +
    rLine(20, 32, 20, 90, rand, c, WIDTHS.hairline) +
    rLine(-54, 8, -46, -40, rand, c, WIDTHS.thin) +
    rLine(54, 8, 46, -40, rand, c, WIDTHS.thin) +
    pShape([[-72, -40], [72, -40], [0, -86]], rand, c, "none") +
    rLine(0, -40, 0, -14, rand, c, WIDTHS.hairline) +
    rRect(-16, -14, 32, 22, rand, c, "none", WIDTHS.hairline),
  waterfall: (rand, c, f) => {
    let out =
      pShape([[-88, -92], [-42, -92], [-32, 30], [-84, 42]], rand, c, f) +
      pShape([[42, -92], [88, -92], [84, 42], [32, 30]], rand, c, f);
    for (let i = 0; i < 3; i++) {
      const x = -22 + i * 22;
      out += inkPath(smooth(jitterPts([[x, -68], [x + 5, 12], [x - 5, 52]], rand, 3), false),
        c, WIDTHS.thin);
    }
    return out + inkPath(smooth(jitterPts(
      [[-74, 64], [-30, 76], [12, 64], [54, 78], [88, 68]], rand, 4), false),
      c, WIDTHS.thin);
  },
  rainbow: (rand, c) => {
    let out = "";
    for (let i = 0; i < 4; i++) {
      const r = 90 - i * 22;
      out += arc(0, 64, r, r, Math.PI, Math.PI * 2, rand, c, WIDTHS.thin,
        { opacity: 1 - i * 0.14 });
    }
    return out;
  },
  sunrise: (rand, c) => {
    let out = arc(0, 36, 46, 46, Math.PI, Math.PI * 2, rand, c, WIDTHS.base);
    for (let i = 0; i < 5; i++) {
      const t = Math.PI * (1.12 + (i / 4) * 0.76);
      out += rLine(Math.cos(t) * 60, 36 + Math.sin(t) * 60,
        Math.cos(t) * 88, 36 + Math.sin(t) * 88, rand, c, WIDTHS.hairline);
    }
    return out +
      rLine(-92, 36, 92, 36, rand, c, WIDTHS.base) +
      rLine(-68, 64, 68, 64, rand, c, WIDTHS.hairline);
  },
  forest: (rand, c, f) => {
    const pine = (x, y, s) =>
      pShape([[x - 34 * s, y], [x, y - 78 * s], [x + 34 * s, y]], rand, c, f) +
      rLine(x, y, x, y + 22 * s, rand, c, WIDTHS.thin);
    return pine(-54, 44, 0.9) + pine(4, 28, 1.12) + pine(58, 48, 0.85) +
      rLine(-92, 74, 92, 74, rand, c, WIDTHS.thin);
  },
  sprout: (rand, c, f) =>
    rLine(0, 92, 0, 2, rand, c, WIDTHS.base) +
    pShape([[0, 26], [-60, 6], [-32, -40], [-2, -8]], rand, c, f, true, WIDTHS.thin) +
    pShape([[0, 8], [58, -12], [30, -58], [2, -24]], rand, c, f, true, WIDTHS.thin) +
    inkPath(smooth(jitterPts([[-70, 92], [0, 78], [70, 92]], rand, 4), false),
      c, WIDTHS.hairline),
};

// --- faces ----------------------------------------------------------------

/* mouth is how far the corners bend (positive smiles), brow tilts the brows
 * inward (worry) or lifts one (think), eyes says how they are drawn. */
const FACES = {
  neutral: { mouth: 0, brow: 0, eyes: "dot" },
  smile: { mouth: 0.45, brow: 0, eyes: "dot" },
  frown: { mouth: -0.45, brow: 0, eyes: "dot" },
  worry: { mouth: -0.25, brow: 1, eyes: "dot" },
  shock: { mouth: 0, brow: 0, eyes: "wide", open: true },
  sleep: { mouth: 0.12, brow: 0, eyes: "closed" },
  think: { mouth: -0.1, brow: -1, eyes: "dot" },
  grin: { mouth: 0.72, brow: 0, eyes: "dot", teeth: true },
  wink: { mouth: 0.5, brow: 0, eyes: "wink" },
  calm: { mouth: 0.18, brow: 0, eyes: "line" },
  curious: { mouth: 0.08, brow: -1, eyes: "wide" },
  tired: { mouth: -0.18, brow: 1, eyes: "line" },
  angry: { mouth: -0.5, brow: 2, eyes: "dot" },
  sad: { mouth: -0.5, brow: 1, eyes: "dot", tear: true },
  proud: { mouth: 0.5, brow: 0, eyes: "closed" },
};

function faceParts(cx, cy, r, mood, rand, color) {
  const spec = FACES[mood] || FACES.neutral;
  const ex = r * 0.36;
  const ey = cy - r * 0.14;
  let out = "";
  /* One eye, drawn the way the mood asks: an arc when it is shut, a lid at
   * half mast for "line", otherwise a filled dot that only changes size. */
  const eye = (x, kind) => {
    if (kind === "closed") {
      return arc(x, ey, r * 0.17, r * 0.13, Math.PI, Math.PI * 2, rand, color, WIDTHS.thin);
    }
    if (kind === "line") {
      return rLine(x - r * 0.18, ey, x + r * 0.18, ey, rand, color, WIDTHS.thin);
    }
    const er = kind === "wide" ? r * 0.15 : r * 0.09;
    return rEllipseAt(x, ey, er, er, rand, color, WIDTHS.hairline, "solid");
  };
  if (spec.eyes === "wink") {
    out += eye(cx - ex, "dot") + eye(cx + ex, "closed");
  } else {
    out += eye(cx - ex, spec.eyes) + eye(cx + ex, spec.eyes);
  }
  if (spec.brow === 2) {
    // Angry: both brows drive down towards the middle of the face.
    out += rLine(cx - ex - r * 0.22, ey - r * 0.46, cx - ex + r * 0.18, ey - r * 0.24,
      rand, color, WIDTHS.thin);
    out += rLine(cx + ex - r * 0.18, ey - r * 0.24, cx + ex + r * 0.22, ey - r * 0.46,
      rand, color, WIDTHS.thin);
  } else if (spec.brow) {
    const lift = spec.brow > 0 ? r * 0.1 : 0;
    out += rLine(cx - ex - r * 0.2, ey - r * 0.34 + lift, cx - ex + r * 0.18, ey - r * 0.42,
      rand, color, WIDTHS.thin);
    out += rLine(cx + ex - r * 0.18, ey - r * 0.42, cx + ex + r * 0.2,
      ey - r * 0.34 + (spec.brow > 0 ? lift : -r * 0.08), rand, color, WIDTHS.thin);
  }
  const my = cy + r * 0.38;
  if (spec.open) {
    out += rEllipseAt(cx, my, r * 0.18, r * 0.24, rand, color, WIDTHS.thin);
  } else {
    const bend = spec.mouth * r * 0.5;
    out += inkPath(smooth(jitterPts(
      [[cx - r * 0.34, my], [cx, my + bend], [cx + r * 0.34, my]], rand, 3), false),
      color, WIDTHS.thin);
    // The chord across a wide smile is what turns it into an open grin.
    if (spec.teeth) {
      out += rLine(cx - r * 0.34, my, cx + r * 0.34, my, rand, color, WIDTHS.hairline);
    }
  }
  if (spec.tear) {
    out += pShape([[cx - ex, ey + r * 0.2], [cx - ex + r * 0.1, ey + r * 0.38],
      [cx - ex, ey + r * 0.52], [cx - ex - r * 0.1, ey + r * 0.38]],
      rand, color, "solid", true, WIDTHS.hairline);
  }
  return out;
}

/* Who the figure is, as opposed to what it is doing.
 *
 * A body only adds: a torso outline where the spine line was, something on the
 * head, and whether the legs still show. Poses, faces and carried props are
 * untouched, so all eighteen poses keep working for every build. "stick" is
 * the default and draws exactly what it always drew.
 */
const BODIES = {
  stick: {},
  man: { hair: "short" },
  woman: { hair: "long", torso: "dress" },
  saree: { hair: "long", torso: "saree", bindi: true, hideLegs: true },
  child: { small: true, hair: "tuft" },
  round: { torso: "round" },
  slim: { torso: "slim" },
  rishi: { hair: "bun", beard: true, torso: "robe", hideLegs: true },
  gentleman: { hat: true, torso: "jacket" },
};

/** Hair, hat, beard and bindi. Drawn inside the head's tilt group, so they
 *  lean with it. */
function headExtras(build, cx, cy, r, rand, color, width) {
  let out = "";
  const cap = () =>
    arc(cx, cy - r * 0.18, r * 1.03, r * 0.96, Math.PI, Math.PI * 2, rand, color, width);
  if (build.hair === "short" || build.hair === "long" || build.hair === "bun") {
    out += cap();
  }
  if (build.hair === "long") {
    for (const side of [-1, 1]) {
      out += inkPath(smooth(jitterPts([
        [cx + side * r * 1.0, cy - r * 0.2],
        [cx + side * r * 1.18, cy + r * 0.6],
        [cx + side * r * 0.86, cy + r * 1.2],
      ], rand, 3), false), color, width);
    }
  }
  if (build.hair === "bun") {
    out += rEllipseAt(cx, cy - r * 1.34, r * 0.34, r * 0.3, rand, color, width);
  }
  if (build.hair === "tuft") {
    for (const [from, to] of [[-0.3, -0.12], [0.06, 0.26]]) {
      out += inkPath(smooth(jitterPts([
        [cx + r * from, cy - r * 0.96], [cx + r * to, cy - r * 1.36],
      ], rand, 3), false), color, width);
    }
  }
  if (build.hat) {
    out += rLine(cx - r * 1.5, cy - r * 0.74, cx + r * 1.5, cy - r * 0.74,
      rand, color, width);
    out += pShape([
      [cx - r * 0.82, cy - r * 0.76], [cx - r * 0.7, cy - r * 1.62],
      [cx + r * 0.7, cy - r * 1.62], [cx + r * 0.82, cy - r * 0.76],
    ], rand, color, "none", false, width);
  }
  if (build.beard) {
    out += inkPath(smooth(jitterPts([
      [cx - r * 0.74, cy + r * 0.3], [cx - r * 0.52, cy + r * 1.5],
      [cx, cy + r * 2.0], [cx + r * 0.52, cy + r * 1.5],
      [cx + r * 0.74, cy + r * 0.3],
    ], rand, 4), false), color, width);
  }
  if (build.bindi) {
    out += rEllipseAt(cx, cy - r * 0.52, r * 0.1, r * 0.1, rand, color,
      width * 0.6, "solid");
  }
  return out;
}

/* Half the shoulder width and half the hem width, as fractions of w, for each
 * torso. The arms read from the same table as the outline: an arm that starts
 * at the centre of the body, the way a stick figure's does, draws a diagonal
 * straight across the chest. */
const TORSO = {
  round: { shoulder: 0.44, hem: 0.44 },
  slim: { shoulder: 0.20, hem: 0.18 },
  jacket: { shoulder: 0.42, hem: 0.34 },
  dress: { shoulder: 0.34, hem: 0.56 },
  saree: { shoulder: 0.32, hem: 0.74 },
  robe: { shoulder: 0.36, hem: 0.80 },
};

/** The torso outline that replaces the spine line for a build that has one.
 *
 * `hemY` is where the garment ends: the hip for a jacket, the floor for a
 * saree, and a little above the knee for a dress - which is also where that
 * figure's legs start, so they hang below the skirt rather than through it. */
function torsoShape(kind, cx, neckY, hipY, hemY, w, rand, color, fill, width) {
  const spec = TORSO[kind];
  if (!spec) return "";
  const shoulder = w * spec.shoulder;
  const hem = w * spec.hem;
  if (kind === "round") {
    return pShape(ring(cx, (neckY + hipY) / 2, w * 0.56, (hipY - neckY) / 2, 12),
      rand, color, fill, true, width);
  }
  const outline = pShape([
    [cx - shoulder, neckY], [cx + shoulder, neckY],
    [cx + hem, hemY], [cx - hem, hemY],
  ], rand, color, fill, false, width);
  if (kind === "jacket") {
    return outline + rLine(cx, neckY, cx, hemY, rand, color, width * 0.7);
  }
  if (kind === "saree") {
    // The drape across the body is the whole read; without it this is a cone.
    return outline + inkPath(smooth(jitterPts([
      [cx - shoulder * 0.9, neckY + (hipY - neckY) * 0.16],
      [cx + w * 0.34, hipY],
      [cx + w * 0.2, hemY - (hemY - hipY) * 0.24],
    ], rand, 4), false), color, width * 0.7);
  }
  if (kind === "robe") {
    return outline +
      rLine(cx - w * 0.42, hipY, cx + w * 0.42, hipY, rand, color, width * 0.7);
  }
  return outline;
}

/* Which way a carried thing hangs off the body, per pose: a fraction of the
 * shoulder width across, and of the figure's height down from its top. */
const PROP_ANCHOR = {
  stand: [0.85, 0.6],
  listen: [-0.85, 0.55],
  shout: [1.0, 0.36],
  point: [-0.85, 0.58],
  slump: [-0.7, 0.5],
  think: [0.6, 0.62],
  meditate: [0.95, 0.64],
  celebrate: [1.0, 0.3],
  open: [1.15, 0.5],
  walk: [0.9, 0.58],
  run: [0.95, 0.5],
  jump: [1.05, 0.22],
  wave: [-0.85, 0.58],
  lift: [0, 0.18],
  push: [1.25, 0.46],
  reach: [-0.8, 0.6],
  kneel: [0.8, 0.62],
  present: [1.35, 0.6],
};

const roundRectPts = (x, y, w, h, radius) => {
  const k = Math.min(radius, w / 2, h / 2);
  return [
    [x + k, y], [x + w - k, y], [x + w, y + k], [x + w, y + h - k],
    [x + w - k, y + h], [x + k, y + h], [x, y + h - k], [x, y + k],
  ];
};

// --- the ten primitives ---------------------------------------------------
//
// x, y and every size are the units a stick scene already uses: x and all
// sizes are fractions of the width, only y is measured against the height.

function dShape(item, theme, geom, rand) {
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  const rx = sz(item.w, 0.2) / 2;
  const ry = sz(item.h, 0.14) / 2;
  const color = colorOf(item.color, theme, "ink");
  const make = SHAPES[item.name] || SHAPES.rect;
  const { pts, curved } = make(cx, cy, rx, ry, rand);
  const rotate = item.rotate
    ? ` transform="rotate(${num(item.rotate, 0)} ${r2(cx)} ${r2(cy)})"`
    : "";
  return (
    `<g${rotate}>${pShape(pts, rand, color, item.fill, curved)}</g>` +
    (item.label ? label(cx, cy + ry + 30, item.label, color, 48) : "")
  );
}

function dProp(item, theme, geom, rand) {
  const draw = PROPS[item.name];
  if (!draw) return "";
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  // The glyph box is 200 units; 1.4 makes a scale-1 prop about a quarter of
  // the frame wide, which is the smallest that still reads held at arm's
  // length. Then clamped the way the doodle figure is, because a 16:9 stage is
  // barely 560 units tall and a prop sized purely off the width would fill it.
  const scale = Math.min(num(item.scale, 1) * 1.4, (geom.h * 0.62) / 200);
  const color = colorOf(item.color, theme, "ink");
  return (
    `<g transform="translate(${r2(cx)} ${r2(cy)}) rotate(${num(item.rotate, 0)}) ` +
    `scale(${r2(scale)})">${draw(rand, color, item.fill || "none")}</g>` +
    (item.label ? label(cx, cy + 100 * scale + 28, item.label, color, 48) : "")
  );
}

function dFigure(item, theme, geom, rand) {
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  // A 16:9 stage is only ~560 units tall, where a 460-unit figure would eat it
  // whole. The crisp figure() is deliberately left alone - only the doodle one
  // is clamped - so existing decks come back byte-identical.
  const h = Math.min(460 * num(item.scale, 1), geom.h * 0.72);
  const stroke = colorOf(item.color, theme, "ink");
  const build = BODIES[item.body] || BODIES.stick;
  const w = h * 0.42;
  const top = cy - h / 2;
  // A child is not a small adult: the head takes a bigger share and the torso
  // a smaller one, which is most of what makes the silhouette read young.
  const headR = h * (build.small ? 0.17 : 0.13);
  const headY = top + headR;
  const neckY = headY + headR;
  const hipY = neckY + h * (build.small ? 0.27 : 0.34);
  const footY = top + h;
  const pose = item.pose || "stand";
  const { arms, legs, tilt, shoulderY } = poseLimbs(pose, w, h, neckY, hipY, footY);
  const wide = WIDTHS.base * (h / 460);
  const thin = WIDTHS.thin * (h / 460) * 1.2;

  const parts = [
    `<g transform="rotate(${tilt} ${r2(cx)} ${r2(headY + headR)})">`,
    rEllipseAt(cx, headY, headR, headR, rand, stroke, wide),
    faceParts(cx, headY, headR, item.face || "neutral", rand, stroke),
    headExtras(build, cx, headY, headR, rand, stroke, thin),
    `</g>`,
  ];

  if (pose === "meditate") {
    const seatY = hipY + h * 0.06;
    parts.push(rLine(cx, neckY, cx, seatY, rand, stroke, wide));
    parts.push(inkPath(smooth(jitterPts(
      [[cx - w, seatY], [cx, seatY + h * 0.16], [cx + w, seatY]], rand, 5), false),
      stroke, wide));
    parts.push(rLine(cx, neckY + h * 0.1, cx - w * 0.8, seatY - h * 0.02, rand, stroke, thin));
    parts.push(rLine(cx, neckY + h * 0.1, cx + w * 0.8, seatY - h * 0.02, rand, stroke, thin));
  } else {
    // A dress stops above the knee and the legs carry on from there; a saree
    // or a robe reaches the floor and the legs are not drawn at all.
    const hemY = build.hideLegs
      ? footY
      : (build.torso === "dress" ? hipY + (footY - hipY) * 0.42 : hipY);
    parts.push(
      build.torso
        ? torsoShape(build.torso, cx, neckY, hipY, hemY, w, rand, stroke,
            item.body_fill || "none", wide)
        : rLine(cx, neckY, cx, hipY, rand, stroke, wide)
    );
    const shoulderHalf = build.torso ? w * (TORSO[build.torso]?.shoulder ?? 0) : 0;
    for (const [dx, y] of arms) {
      const from = dx < 0 ? -shoulderHalf : shoulderHalf;
      parts.push(rLine(cx + from, shoulderY + h * 0.06, cx + dx, y, rand, stroke, thin));
    }
    if (!build.hideLegs) {
      const legTop = build.torso === "dress" ? hemY : hipY;
      for (const [dx, y] of legs) {
        parts.push(rLine(cx, legTop, cx + dx, y, rand, stroke, thin));
      }
    }
  }

  const carried = item.prop && item.prop !== "none" ? PROPS[item.prop] : null;
  if (carried) {
    const [fx, fy] = PROP_ANCHOR[pose] || PROP_ANCHOR.stand;
    // Big enough to overlap the body a little: a carried thing that clears the
    // figure entirely reads as a second object standing next to it.
    const scale = (h / 460) * 0.85;
    parts.push(
      `<g transform="translate(${r2(cx + fx * w)} ${r2(top + fy * h)}) ` +
      `scale(${r2(scale)})">${carried(rand, stroke, item.prop_fill || "none")}</g>`
    );
  }

  if (item.label) parts.push(label(cx, footY + h * 0.12, item.label, stroke, h * 0.1));
  return parts.join("");
}

function dFace(item, theme, geom, rand) {
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  const r = Math.min(150 * num(item.scale, 1), geom.h * 0.22);
  const color = colorOf(item.color, theme, "ink");
  return (
    rEllipseAt(cx, cy, r, r, rand, color, WIDTHS.base) +
    faceParts(cx, cy, r, item.mood || "neutral", rand, color) +
    (item.label ? label(cx, cy + r + 34, item.label, color, 50) : "")
  );
}

function dBubble(item, theme, geom, rand) {
  const w = sz(item.w, 0.5);
  const h = sz(item.h, 0.14);
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  const x = cx - w / 2;
  const y = cy - h / 2;
  const stroke = colorOf(item.color, theme, "primary");
  const fill = colorOf(item.fill, theme, "surface");
  const textColor = colorOf(item.text_color, theme, "ink");
  const size = 58 * num(item.scale, 1);
  const thought = item.thought === true || item.kind === "thought";
  const tail = item.tail || "down";

  const pts = thought
    ? ring(cx, cy, w / 2, h / 2, 12, (i) => (i % 2 ? 0.84 : 1.06))
    : roundRectPts(x, y, w, h, h * 0.4);
  const outline = smooth(pts, true);
  const tips = {
    down: [[cx - 26, y + h], [cx + 26, y + h], [cx - 6, y + h + 62]],
    up: [[cx - 26, y], [cx + 26, y], [cx - 6, y - 62]],
    left: [[x, cy - 22], [x, cy + 22], [x - 62, cy + 34]],
    right: [[x + w, cy - 22], [x + w, cy + 22], [x + w + 62, cy + 34]],
  };

  // The balloon is painted opaque first so the tail and anything behind it do
  // not show through the text.
  ORDER += 1;
  let out = `<path data-order="${ORDER}" data-fill="1" d="${outline}" fill="${fill}" stroke="none"/>`;
  if (thought) {
    out += rEllipseAt(cx - 12, y + h + 34, 20, 18, rand, stroke, WIDTHS.thin, "none");
    out += rEllipseAt(cx - 40, y + h + 78, 12, 11, rand, stroke, WIDTHS.hairline, "none");
  } else if (tail !== "none") {
    const tri = tips[tail] || tips.down;
    ORDER += 1;
    out += `<path data-order="${ORDER}" data-fill="1" d="${polyD(tri)}" fill="${fill}" stroke="none"/>`;
    out += rLine(tri[0][0], tri[0][1], tri[2][0], tri[2][1], rand, stroke, WIDTHS.thin);
    out += rLine(tri[2][0], tri[2][1], tri[1][0], tri[1][1], rand, stroke, WIDTHS.thin);
  }
  out += cStroke(pts, rand, stroke, WIDTHS.thin);
  return (
    out +
    `<foreignObject x="${r2(x + 26)}" y="${r2(y)}" width="${r2(w - 52)}" height="${r2(h)}">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" class="svg-bubble" ` +
    `style="color:${textColor};font-size:${size}px;height:${r2(h)}px">` +
    `${richText(item.text)}</div></foreignObject>`
  );
}

function dArrow(item, theme, geom, rand) {
  const point = ([x, y]) => [num(x, 0.5) * BOX, num(y, 0.5) * geom.h];
  const [x1, y1] = point(item.from || [0.3, 0.5]);
  const [x2, y2] = point(item.to || [0.7, 0.5]);
  const stroke = colorOf(item.color, theme, "accent");
  const bend = num(item.curve, 0);
  const mx = (x1 + x2) / 2 - (y2 - y1) * bend;
  const my = (y1 + y2) / 2 + (x2 - x1) * bend;

  const pts = [];
  for (let i = 0; i <= 8; i++) {
    const t = i / 8;
    const u = 1 - t;
    pts.push([
      u * u * x1 + 2 * u * t * mx + t * t * x2,
      u * u * y1 + 2 * u * t * my + t * t * y2,
    ]);
  }
  const a = R(Math.hypot(x2 - x1, y2 - y1));
  let out =
    inkPath(smooth(jitterPts(pts, rand, a), false), stroke, WIDTHS.base, { dashed: item.dashed }) +
    inkPath(smooth(jitterPts(pts, rand, a * 1.3), false), stroke, WIDTHS.base * 0.7,
      { dashed: item.dashed, opacity: 0.7 });

  // The head is two drawn strokes back along the tangent, not a <marker>: it
  // matches the pen, and there is no shared marker id to collide with.
  const angle = Math.atan2(y2 - my, x2 - mx);
  const len = Math.max(34, Math.min(64, Math.hypot(x2 - x1, y2 - y1) * 0.16));
  for (const spread of [2.5, -2.5]) {
    out += rLine(x2, y2, x2 + Math.cos(angle + spread) * len,
      y2 + Math.sin(angle + spread) * len, rand, stroke, WIDTHS.base, { rough: 2 });
  }
  return out + (item.label ? label(mx, my - 30, item.label, stroke, 44) : "");
}

function dPath(item, theme, geom, rand) {
  const pts = (Array.isArray(item.points) ? item.points : [])
    .filter((p) => Array.isArray(p) && p.length === 2)
    .map(([x, y]) => [num(x, 0.5) * BOX, num(y, 0.5) * geom.h]);
  if (pts.length < 2) return "";
  const color = colorOf(item.color, theme, "ink");
  const width = WIDTHS[item.width] || WIDTHS.base;

  let shaped = pts;
  const waves = Math.max(0, Math.min(8, Math.round(num(item.wave, 0))));
  if (waves) {
    shaped = [];
    for (let i = 0; i < pts.length - 1; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[i + 1];
      const len = Math.hypot(x2 - x1, y2 - y1) || 1;
      const nx = -(y2 - y1) / len;
      const ny = (x2 - x1) / len;
      shaped.push(pts[i]);
      for (let k = 1; k <= waves; k++) {
        const t = k / (waves + 1);
        const swing = (k % 2 ? 1 : -1) * len * 0.06;
        shaped.push([x1 + (x2 - x1) * t + nx * swing, y1 + (y2 - y1) * t + ny * swing]);
      }
    }
    shaped.push(pts[pts.length - 1]);
  }

  const closed = item.closed === true;
  const box = bboxOf(shaped);
  const a = R(Math.hypot(box.w, box.h) * 0.4);
  const d = smooth(jitterPts(shaped, rand, a), closed);
  return (
    (closed ? rFill(d, box, item.fill, color, rand) : "") +
    inkPath(d, color, width, { dashed: item.dashed }) +
    inkPath(smooth(jitterPts(shaped, rand, a * 1.3), closed), color, width * 0.72,
      { dashed: item.dashed, opacity: 0.7 }) +
    (item.label ? label(shaped[0][0], shaped[0][1] - 44, item.label, color, 44) : "")
  );
}

function dBurst(item, theme, geom, rand) {
  const cx = ax(item.x);
  const cy = ay(item.y, geom);
  const r = sz(item.r, 0.14);
  const color = colorOf(item.color, theme, "accent");
  const rays = Math.max(4, Math.min(16, Math.round(num(item.rays, 8))));
  // Where the rays start and end, as multiples of r. A burst on its own fills
  // its radius; a glow ring sits entirely outside whatever it is lighting up.
  const from = num(item.inner, 0.52);
  const to = num(item.outer, 0.92);
  let out = item.halo
    ? rEllipseAt(cx, cy, r * 1.02, r * 1.02, rand, color, WIDTHS.hairline, "solid")
    : "";
  for (let i = 0; i < rays; i++) {
    const t = (i / rays) * Math.PI * 2 + wob(rand, 0.08);
    const inner = r * (from + rand() * 0.12);
    const outer = r * (to + rand() * 0.24);
    out += rLine(cx + Math.cos(t) * inner, cy + Math.sin(t) * inner,
      cx + Math.cos(t) * outer, cy + Math.sin(t) * outer,
      rand, color, WIDTHS.thin, { rough: 2, passes: 1 });
  }
  return out;
}

function dGround(item, theme, geom, rand) {
  const y = ay(item.y, geom, 0.86);
  const w = sz(item.w, 0.9);
  const color = colorOf(item.color, theme, "line");
  const left = BOX / 2 - w / 2;
  const right = BOX / 2 + w / 2;
  let out = rLine(left, y, right, y, rand, color, WIDTHS.thin, { rough: 3, opacity: 0.85 });
  const ticks = Math.max(4, Math.min(12, Math.round(w / 90)));
  for (let i = 0; i < ticks; i++) {
    const x = left + ((i + 0.5) * w) / ticks + wob(rand, 12);
    out += rLine(x, y + 6, x - 26, y + 32, rand, color, WIDTHS.hairline,
      { rough: 2, passes: 1, opacity: 0.6 });
  }
  if (item.hatch) {
    out += rFill(polyD([[left, y], [right, y], [right, y + 70], [left, y + 70]]),
      { x: left, y, w, h: 70 }, "hatch", color, rand);
  }
  return out;
}

const DOODLE = {
  shape: dShape,
  prop: dProp,
  figure: dFigure,
  face: dFace,
  bubble: dBubble,
  arrow: dArrow,
  path: dPath,
  burst: dBurst,
  ground: dGround,
  text: (item, theme, geom) => textItem(item, theme, geom),
  // The rigged presenter (character.mjs): clean lines and jointed limbs, where
  // a figure is a pen sketch.
  character: (item, theme, geom) => character(item, theme, geom, { ax, ay, colorOf }),
};

/* How far out a "glow" ring has to sit to clear the thing it is lighting up.
 * A prop glyph is 200 units wide before its 1.4, a shape carries its own w and
 * h, and a figure or a face is measured off its scale. */
function glowRadius(item) {
  if (item.kind === "shape") {
    return Math.max(num(item.w, 0.2), num(item.h, 0.14)) / 2 + 0.035;
  }
  if (item.kind === "face") return num(item.scale, 1) * 0.18;
  if (item.kind === "figure") return num(item.scale, 1) * 0.26;
  if (item.kind === "character") return characterRadius(item);
  return num(item.scale, 1) * 0.165;
}

function doodle(frame, theme, aspect) {
  const geom = geometry(aspect);
  // Reset per frame, so clip ids are unique on the page and stroke order
  // restarts at one. main() draws frames strictly one at a time in one
  // process, so a module counter beats threading a context through twenty
  // helpers.
  ORDER = 0;
  CLIP = 0;
  const salt = String(frame.seed ?? frame.id ?? "");
  let next = 0;
  const body = (frame.doodle || [])
    .map((raw, index) => {
      if (!raw || !DOODLE[raw.kind]) return "";
      const item = raw.color === "auto" ? { ...raw, color: `hue${(next++ % 6) + 1}` } : raw;
      const glow = item.glow
        ? dBurst(
            { x: item.x, y: item.y, r: glowRadius(item), rays: 12,
              inner: 1.0, outer: 1.2, color: "accent" },
            theme, geom, rngFor(item, salt + "glow")
          )
        : "";
      // The glow gets its own group so an animator can tell the halo from the
      // thing it lights - a morph pairs strokes by order and must skip it.
      const drawn =
        (glow ? `<g class="glow">${glow}</g>` : "") +
        DOODLE[item.kind](item, theme, geom, rngFor(item, salt));
      // One group per item, so an animator can fade, lift or draw a single
      // thing. A figure is half a dozen loose paths otherwise, and an entrance
      // that staggers "the children of the svg" would take it apart limb by
      // limb. Purely a wrapper: nothing inside it changes.
      return `<g class="item" data-item="${index}">${drawn}</g>`;
    })
    .join("");
  return (
    `<svg class="scene" viewBox="0 0 ${geom.w} ${geom.h}" ` +
    `preserveAspectRatio="xMidYMid meet">${body}</svg>`
  );
}

/* Every frame type whose stage is an SVG built here and injected after layout,
 * because the canvas has to be cut to the stage's measured shape. One table
 * rather than the same three-way test written out in frameHtml and again in
 * main(). */
const STAGE_SVG = {
  stick: (frame, theme, aspect) => scene(frame.scene, theme, aspect),
  scene: (frame, theme, aspect) => scene(frame.scene, theme, aspect),
  svg: (frame, theme, aspect) => artwork(frame, theme, aspect),
  doodle: (frame, theme, aspect) => doodle(frame, theme, aspect),
};


// --------------------------------------------------------------------------
// page
// --------------------------------------------------------------------------

function mermaidConfig(theme, fontStack) {
  return {
    startOnLoad: false,
    securityLevel: "loose",
    theme: "base",
    fontFamily: fontStack,
    flowchart: {
      htmlLabels: true, curve: "basis", padding: 24, nodeSpacing: 60, rankSpacing: 70,
    },
    sequence: {
      actorFontSize: 26, noteFontSize: 24, messageFontSize: 24, width: 200,
    },
    themeVariables: {
      darkMode: !!theme.dark,
      background: theme.bg,
      fontFamily: fontStack,
      fontSize: "30px",
      primaryColor: theme.surface,
      primaryTextColor: theme.ink,
      primaryBorderColor: theme.primary,
      secondaryColor: theme.surface_2,
      secondaryTextColor: theme.ink,
      secondaryBorderColor: theme.line,
      tertiaryColor: theme.bg_alt,
      tertiaryTextColor: theme.ink,
      tertiaryBorderColor: theme.line,
      // Edges carry the meaning in a flowchart, so they get the loud colour
      // rather than the border grey.
      lineColor: theme.accent,
      textColor: theme.ink,
      mainBkg: theme.surface,
      nodeBorder: theme.primary,
      nodeTextColor: theme.ink,
      clusterBkg: theme.bg_alt,
      clusterBorder: theme.line,
      edgeLabelBackground: theme.bg_alt,
      titleColor: theme.ink,
      actorBkg: theme.surface,
      actorBorder: theme.primary,
      actorTextColor: theme.ink,
      signalColor: theme.accent,
      signalTextColor: theme.ink,
      labelBoxBkgColor: theme.surface_2,
      labelBoxBorderColor: theme.primary,
      labelTextColor: theme.ink,
      noteBkgColor: theme.surface_2,
      noteTextColor: theme.ink,
      noteBorderColor: theme.accent,
      pie1: theme.primary, pie2: theme.accent, pie3: theme.line,
      pie4: theme.surface_2, pie5: theme.muted,
      cScale0: theme.primary, cScale1: theme.accent, cScale2: theme.line,
    },
  };
}

function styles(theme, fontStack, width, height) {
  return `
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body { width: ${width}px; height: ${height}px; }
    body {
      font-family: ${fontStack};
      background: ${theme.bg};
      color: ${theme.ink};
      -webkit-font-smoothing: antialiased;
    }
    .frame {
      position: relative; width: ${width}px; height: ${height}px;
      display: flex; flex-direction: column; overflow: hidden;
      padding: ${Math.round(height * 0.045)}px ${Math.round(width * 0.055)}px;
    }
    ${backgroundCss(theme, width, height)}
    .frame > * { position: relative; z-index: 1; }

    .head { display: flex; align-items: center; gap: 18px; }
    .badge {
      font-size: 26px; font-weight: 700; letter-spacing: 2px;
      color: ${theme.bg}; background: ${theme.accent};
      padding: 8px 20px; border-radius: 999px; white-space: nowrap;
    }
    .kicker {
      font-size: 28px; font-weight: 700; letter-spacing: 3px;
      text-transform: uppercase; color: ${theme.muted};
    }
    .title {
      font-size: ${Math.round(width * 0.075)}px; font-weight: 800; line-height: 1.15;
      color: ${theme.ink}; margin-top: 16px;
    }
    .subtitle {
      font-size: ${Math.round(width * 0.043)}px; line-height: 1.38;
      color: ${theme.muted}; margin-top: 14px; font-weight: 500;
    }
    .rule {
      height: 6px; width: 120px; border-radius: 4px; margin-top: 22px;
      background: linear-gradient(90deg, ${theme.primary}, ${theme.accent});
    }
    .stage {
      flex: 1; display: flex; align-items: center; justify-content: center;
      min-height: 0; margin: ${Math.round(height * 0.022)}px 0;
    }
    .stage svg { width: 100%; height: 100%; }
    /* mermaid returns an SVG sized to its own content; the slot is what gives
       it a definite box to fit inside. */
    .mermaid-slot {
      width: 100%; height: 100%;
      display: flex; align-items: center; justify-content: center;
    }
    .scene { width: 100%; height: 100%; }
    .svg-label {
      text-align: center; font-weight: 700; font-family: ${fontStack}; line-height: 1.25;
    }
    .svg-bubble {
      display: flex; align-items: center; justify-content: center;
      text-align: center; font-weight: 700; font-family: ${fontStack}; line-height: 1.25;
    }
    /* OpenCV prepares image pixels; the browser gives them the same considered
       framing, shadow and responsive layouts as a diagram. Every card is sized
       from its source's own proportions and then placed - rotated, tilted,
       overlapped - so a reference photo reads as composed, never pasted. */
    /* align-items/justify-items reset the centring .stage uses for its other
       frame types: a grid slot must fill its track, or the track would instead
       be sized by the card inside it and could push past the frame. */
    .inspired-stage {
      position: relative; width: 100%; height: 100%; display: grid; gap: 26px; perspective: 1800px;
      align-items: stretch; justify-items: stretch; align-content: stretch;
    }
    /* A single landscape photo on a portrait stage keeps its proportions, so it
       cannot fill the frame. Its own blurred, dimmed enlargement fills what is
       left, which reads as a designed poster rather than as leftover margin.
       It bleeds past the stage with no rounded edge, so it reads as depth
       behind the card rather than as a second, emptier card. */
    .inspired-backdrop {
      position: absolute; inset: -6%; z-index: 0; overflow: hidden;
      opacity: var(--backdrop, 0.4); pointer-events: none;
    }
    .inspired-backdrop::before {
      content: ""; position: absolute; inset: -10%;
      background: var(--inspired-image) center / cover no-repeat;
      filter: blur(46px) saturate(0.7) ${theme.dark ? "brightness(0.62)" : "brightness(1.06)"};
    }
    .inspired-backdrop::after {
      content: ""; position: absolute; inset: 0;
      background: radial-gradient(115% 78% at 50% 50%, transparent 0%, ${theme.bg} 78%);
    }
    .inspired-stage .inspired-slot { z-index: 1; }
    .inspired-slot {
      position: relative; min-width: 0; min-height: 0;
      display: flex; align-items: center; justify-content: center;
      transform-style: preserve-3d;
    }
    .inspired-image {
      /* content-box everywhere: the measured pass sizes the picture itself, so
         a printed polaroid border sits outside the image instead of eating it. */
      box-sizing: content-box; position: relative; isolation: isolate; overflow: hidden;
      /* The measured pass replaces this with an exact pixel size; the source's
         own ratio is the sane starting point it measures against. */
      width: 100%; height: auto; max-width: 100%; max-height: 100%;
      aspect-ratio: var(--ratio, 1);
      border: 3px solid ${theme.line}; border-radius: 30px; background: ${theme.bg};
      box-shadow: 0 20px 46px rgba(0, 0, 0, ${theme.dark ? 0.46 : 0.2});
      /* --fit is measured after layout so a rotated card still fills its slot
         as fully as it can without ever leaving the stage. */
      transform:
        translate(calc(var(--shift-x, 0) * 1%), calc(var(--shift-y, 0) * 1%))
        scale(calc(var(--fit, 1) * var(--scale, 1)))
        rotate(calc(var(--rotate, 0) * 1deg))
        rotateY(calc(var(--tilt, 0) * 1deg));
      transform-origin: center center;
    }
    /* A leaning or lifted card needs a deeper, softer shadow to sit believably
       above the page rather than floating with no weight. */
    .inspired-image[data-lift] {
      box-shadow:
        0 calc(var(--lift, 1) * 26px) calc(var(--lift, 1) * 58px) rgba(0, 0, 0, ${theme.dark ? 0.52 : 0.26}),
        0 4px 12px rgba(0, 0, 0, ${theme.dark ? 0.4 : 0.14});
    }
    /* The polaroid keeps the same picture area but adds the printed border a
       physical photo has, with the familiar heavier margin under the image. */
    .inspired-image.polaroid {
      border: none; border-radius: 12px;
      padding: 4% 4% 15%; background: ${theme.dark ? "#f2efe6" : "#fffdf7"};
    }
    .inspired-image.plain { border: none; background: transparent; }
    /* Keep a complete, proportion-preserving foreground image. Its softly
       blurred duplicate makes any deliberate contain-space feel designed,
       rather than stretching or cropping the supplied source to fill it. */
    .inspired-image::before {
      content: ""; position: absolute; inset: -24px; z-index: 0; pointer-events: none;
      background: var(--inspired-image) center / cover no-repeat;
      filter: blur(22px) saturate(0.8); opacity: 0.38; transform: scale(1.08);
    }
    .inspired-image.polaroid::before { display: none; }
    .inspired-image::after {
      content: ""; position: absolute; inset: 0; z-index: 2; pointer-events: none;
      background: linear-gradient(145deg, rgba(255,255,255,0.16), transparent 32%, rgba(0,0,0,0.16));
    }
    .inspired-image img {
      position: relative; z-index: 1; width: 100%; height: 100%; display: block;
    }
    .inspired-image.polaroid img { border-radius: 4px; }
    .inspired-hero { display: block; }
    .inspired-hero .inspired-slot { width: 100%; height: 100%; }
    .inspired-split { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .inspired-split .inspired-slot:only-child { grid-column: 1 / -1; }
    .inspired-collage { display: block; position: relative; }
    /* The staggered collage feels layered without hiding the references: the
       largest shared area between any two of these cards is below 30%. Each
       slot only bounds a card; the card takes its own shape inside it. */
    .inspired-collage .inspired-slot { position: absolute; width: 58%; height: 56%; }
    .inspired-collage .inspired-slot:nth-child(1) { left: 0; top: 1%; z-index: 1; }
    .inspired-collage .inspired-slot:nth-child(2) { right: 0; top: 15%; z-index: 2; }
    .inspired-collage .inspired-slot:nth-child(3) { left: 17%; bottom: 2%; z-index: 3; }
    /* Two cards get the whole stage on a diagonal instead of the top two
       corners of a three-card pile, which would leave the lower third empty. */
    .inspired-collage .inspired-slot:first-child:nth-last-child(2) {
      left: 0; right: auto; top: 0; bottom: auto; width: 70%; height: 52%;
    }
    .inspired-collage .inspired-slot:first-child:nth-last-child(2) ~ .inspired-slot {
      left: auto; right: 0; top: auto; bottom: 0; width: 70%; height: 52%;
    }

    .card {
      flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 34px;
      min-height: 0;
    }
    .card .quote {
      font-size: ${Math.round(width * 0.095)}px; font-weight: 800; line-height: 1.2;
      color: ${theme.ink};
    }
    .card .quote::before {
      content: "\\201C"; display: block; font-size: ${Math.round(width * 0.2)}px;
      line-height: 0.7; color: ${theme.accent}; opacity: 0.6;
    }
    .points { display: flex; flex-direction: column; gap: 22px; }
    .point {
      display: flex; gap: 22px; align-items: flex-start;
      background: ${theme.surface}; border: 3px solid ${theme.line};
      border-left: 12px solid ${theme.primary};
      border-radius: 22px; padding: 26px 30px;
      font-size: ${Math.round(width * 0.049)}px; font-weight: 600; line-height: 1.32;
    }
    .point .n { color: ${theme.accent}; font-weight: 800; min-width: 1.4em; }
    .foot {
      display: flex; justify-content: space-between; align-items: flex-end;
      gap: 20px; font-size: 34px; color: ${theme.muted}; font-weight: 600;
    }
    .foot .brand { color: ${theme.primary}; font-weight: 800; letter-spacing: 1px; }
    .progress {
      position: absolute; left: 0; bottom: 0; height: 10px; z-index: 2;
      background: linear-gradient(90deg, ${theme.primary}, ${theme.accent});
    }
  `;
}

function frameHtml(frame, manifest) {
  const { theme } = manifest;
  // Position in the whole deck, not in this render pass: --only 03 still has to
  // print "03 / 12" and fill the progress bar to a quarter.
  const total = manifest.total || manifest.frames.length;
  const index = frame.index || manifest.frames.indexOf(frame) + 1;
  const badge =
    frame.badge ??
    `${String(index).padStart(2, "0")} / ${String(total).padStart(2, "0")}`;

  const head = [];
  if (badge || frame.kicker) {
    // head.push(
    //   `<div class="head">` +
    //     (badge ? `<span class="badge">${escapeHtml(badge)}</span>` : "") +
    //     (frame.kicker ? `<span class="kicker">${escapeHtml(frame.kicker)}</span>` : "") +
    //     `</div>`
    // );
  }
  if (frame.title) head.push(`<div class="title">${richText(frame.title)}</div>`);
  if (frame.subtitle) head.push(`<div class="subtitle">${richText(frame.subtitle)}</div>`);
  if (frame.title || frame.subtitle) head.push(`<div class="rule"></div>`);

  let stage = "";
  if (frame.type === "mermaid") {
    stage =
      `<div class="stage"><div class="mermaid-slot" ` +
      `data-code="${escapeHtml(frame.mermaid || "")}"></div></div>`;
  } else if (frame.type === "inspired_by_images") {
    const layout = ["hero", "split", "collage"].includes(frame.layout) ? frame.layout : "hero";
    const usable = (frame.prepared_images || [])
      .filter((image) => image && typeof image.data_url === "string" && image.data_url.startsWith("data:image/"));
    const number = (value, fallback, low, high) =>
      Number.isFinite(Number(value)) ? Math.min(high, Math.max(low, Number(value))) : fallback;
    const images = usable
      .map((image) => {
        const positions = new Set(["center", "top", "bottom", "left", "right", "left top", "right top", "left bottom", "right bottom"]);
        const position = positions.has(image.position) ? image.position : "center";
        const dataUrl = escapeHtml(image.data_url);
        const ratio = number(image.ratio, 1, 0.05, 20);
        const crop = number(image.crop_limit, 0.2, 0, 0.45);
        const spot = (image.placement && typeof image.placement === "object") ? image.placement : {};
        const kind = ["card", "polaroid", "plain"].includes(spot.frame) ? spot.frame : "card";
        const lift = number(spot.lift, 1, 0, 2);
        const variables = [
          `--inspired-image:url('${dataUrl}')`,
          `--ratio:${ratio}`,
          `--rotate:${number(spot.rotate, 0, -14, 14)}`,
          `--tilt:${number(spot.tilt, 0, -32, 32)}`,
          `--scale:${number(spot.scale, 1, 0.55, 1.35)}`,
          `--shift-x:${number(spot.shift_x, 0, -30, 30)}`,
          `--shift-y:${number(spot.shift_y, 0, -30, 30)}`,
          `--lift:${lift}`,
        ].join(";");
        // The card is fitted to its slot after layout: only the browser knows
        // how much room a rotated card of this shape actually has.
        return `<div class="inspired-slot"><figure class="inspired-image ${kind}" ` +
          `data-ratio="${ratio}" data-crop="${crop}"${lift > 1 || spot.tilt ? ' data-lift="1"' : ""} ` +
          `style="${variables}"><img src="${dataUrl}" alt="" ` +
          `style="object-fit:cover;object-position:${position}"></figure></div>`;
      })
      .join("");
    // A split is laid out after the stage is measured: two landscape photos
    // fill a portrait stage far better stacked than squeezed side by side.
    // The hero backdrop is dropped by the same pass when the card fills the
    // stage on its own; a collage already covers the stage with its pile.
    const backdrop = layout === "hero" && usable.length
      ? `<div class="inspired-backdrop" style="--inspired-image:url('${escapeHtml(usable[0].data_url)}')"></div>`
      : "";
    stage = `<div class="stage inspired-stage inspired-${layout}">${backdrop}${images}</div>`;
  } else if (STAGE_SVG[frame.type]) {
    // Filled in after layout: the canvas is cut to the stage's real shape,
    // which only the browser can measure.
    stage = `<div class="stage"></div>`;
  } else {
    const points = (frame.points || [])
      .map(
        (p, i) =>
          `<div class="point"><span class="n">${i + 1}</span>` +
          `<span>${richText(p)}</span></div>`
      )
      .join("");
    stage =
      `<div class="card">` +
      (frame.quote ? `<div class="quote">${richText(frame.quote)}</div>` : "") +
      (points ? `<div class="points">${points}</div>` : "") +
      `</div>`;
  }

  const foot =
    `<div class="foot">` +
    `<span>${richText(frame.caption ?? "")}</span>` +
    `<span class="brand">${escapeHtml(manifest.brand ?? "")}</span>` +
    `</div>`;

  const progress = `<div class="progress" style="width:${(index / total) * 100}%"></div>`;

  return (
    `<!doctype html><html lang="${manifest.language || "en"}"><head><meta charset="utf-8">` +
    `<style>${styles(theme, manifest.fontStack, manifest.width, manifest.height)}</style>` +
    `</head><body><div class="frame">${head.join("")}${stage}${foot}${progress}</div></body></html>`
  );
}

/** Put one frame on the page, ready to be photographed or animated.
 *
 * Everything a still and a moving frame share lives here: the frame's own HTML,
 * the stage SVG cut to the stage's measured shape, a rendered mermaid diagram,
 * and the three measured passes that size an inspired image card. render.mjs
 * screenshots the result; render_motion.mjs hands it to GSAP first.
 *
 * `extras.mermaidSource` and `extras.mermaidConfig` are only read by a mermaid
 * frame, so a caller that never draws one may leave them out.
 */
async function prepareStage(page, frame, manifest, extras = {}) {
  const { mermaidSource, mermaidConfig: config } = extras;
  await page.setContent(frameHtml(frame, manifest), { waitUntil: "load" });
  const build = STAGE_SVG[frame.type];
  if (build) {
    const aspect = await page.evaluate(() => {
      const stage = document.querySelector(".stage");
      return stage.clientHeight / Math.max(1, stage.clientWidth);
    });
    const svg = build(frame, manifest.theme, aspect);
    await page.evaluate((html) => {
      document.querySelector(".stage").innerHTML = html;
    }, svg);
  }
  if (frame.type === "mermaid") {
    await page.addScriptTag({ content: mermaidSource });
    const error = await page.evaluate(async (cfg) => {
      const slot = document.querySelector(".mermaid-slot");
      if (!slot) return "no slot";
      mermaid.initialize(cfg);
      try {
        const id = "d" + Math.random().toString(36).slice(2);
        const { svg } = await mermaid.render(id, slot.dataset.code);
        slot.innerHTML = svg;
        const el = slot.querySelector("svg");
        if (el) {
          // Let it fill the stage rather than the pixel size mermaid
          // measured, but keep its own aspect ratio while doing so.
          el.setAttribute("width", "100%");
          el.setAttribute("height", "100%");
          el.setAttribute("preserveAspectRatio", "xMidYMid meet");
          el.style.maxWidth = "none";
          el.style.maxHeight = "none";
        }
        return null;
      } catch (err) {
        return String((err && err.message) || err);
      }
    }, config);
    if (error) throw new Error(`mermaid: ${error}`);
  }
  if (frame.type === "inspired_by_images") {
    const error = await page.evaluate(async () => {
      const images = Array.from(document.querySelectorAll(".inspired-image img"));
      if (!images.length) return "no prepared images";
      await Promise.all(images.map((image) => image.complete ? Promise.resolve() : new Promise((resolve) => {
        image.addEventListener("load", resolve, { once: true });
        image.addEventListener("error", resolve, { once: true });
      })));
      if (images.some((image) => !image.naturalWidth)) return "an inspired image did not load";

      // Three measured passes give each card the largest honest size it
      // can have. First the split's direction and weights: two landscape
      // photos fill a portrait stage far better stacked than squeezed
      // side by side, and each track is weighted by the shape it holds so
      // both pictures come out the same size.
      const split = document.querySelector(".inspired-split");
      const ratios = Array.from(document.querySelectorAll(".inspired-image"))
        .map((card) => Number(card.dataset.ratio) || 1);
      if (split && ratios.length === 2) {
        // Pin the stage to the height flex gave it. Without a definite
        // height the fr tracks fall back to content sizing and a tall
        // card pushes the whole composition off the frame.
        split.style.height = `${split.clientHeight}px`;
        const stageRatio = split.clientWidth / Math.max(1, split.clientHeight);
        const fill = (box) => Math.min(stageRatio / box, box / stageRatio);
        const beside = ratios[0] + ratios[1];
        const stacked = 1 / (1 / ratios[0] + 1 / ratios[1]);
        // minmax(0, ...) keeps a track from being pushed open by the card
        // inside it; the cards are fitted to the tracks, never the reverse.
        if (fill(stacked) > fill(beside)) {
          split.style.gridTemplateColumns = "minmax(0, 1fr)";
          split.style.gridTemplateRows = ratios.map((ratio) => `minmax(0, ${(1 / ratio).toFixed(4)}fr)`).join(" ");
        } else {
          split.style.gridTemplateColumns = ratios.map((ratio) => `minmax(0, ${ratio.toFixed(4)}fr)`).join(" ");
        }
      }

      // Then each card's shape: the source's own ratio, nudged at most
      // data-crop towards the slot's shape so a near-match fills the slot
      // instead of leaving a letterboxed band. The source is never
      // stretched - object-fit:cover trims the difference symmetrically.
      const cards = Array.from(document.querySelectorAll(".inspired-slot .inspired-image"));
      for (const card of cards) {
        const slot = card.parentElement;
        const chrome = getComputedStyle(card);
        const sides = (...names) => names.reduce((total, name) => total + (parseFloat(chrome[name]) || 0), 0);
        // A polaroid's printed border and a card's stroke live outside the
        // picture, so the room the picture actually has is smaller.
        const room = Math.max(1, slot.clientWidth - sides("paddingLeft", "paddingRight", "borderLeftWidth", "borderRightWidth"));
        const tall = Math.max(1, slot.clientHeight - sides("paddingTop", "paddingBottom", "borderTopWidth", "borderBottomWidth"));
        const slotRatio = room / tall;
        const ratio = Number(card.dataset.ratio) || 1;
        const crop = Math.min(0.45, Math.max(0, Number(card.dataset.crop) || 0));
        // Aim at the slot's shape, but never trim more than data-crop of
        // the source: at the limit the card keeps 1 - crop of the side it
        // gives up, and the rest of the slot stays honest empty space.
        const reach = 1 / (1 - crop);
        const box = Math.min(Math.max(slotRatio, ratio / reach), ratio * reach);
        // The largest box of that shape the slot can hold, in pixels: CSS
        // alone cannot express "fit this ratio into that box" reliably
        // once padding and grid tracks are involved.
        const width = Math.min(room, tall * box);
        card.style.width = `${width.toFixed(2)}px`;
        card.style.height = `${(width / box).toFixed(2)}px`;
      }
      // Then its scale: a rotated or tilted card sweeps a wider box than
      // it occupies flat, so shrink only by what that sweep overflows.
      for (const card of cards) {
        const slot = card.parentElement;
        card.style.setProperty("--fit", "1");
        const width = card.offsetWidth;
        const height = card.offsetHeight;
        if (!width || !height) continue;
        const radians = (Number(getComputedStyle(card).getPropertyValue("--rotate")) || 0) * Math.PI / 180;
        const swept = Math.abs(Math.cos(radians));
        const across = Math.abs(Math.sin(radians));
        const fit = Math.min(
          1,
          slot.clientWidth / Math.max(1, width * swept + height * across),
          slot.clientHeight / Math.max(1, width * across + height * swept),
        );
        card.style.setProperty("--fit", String(Math.max(0.4, fit)));
      }

      // A hero that already fills its stage needs no backdrop behind it.
      const backdrop = document.querySelector(".inspired-backdrop");
      if (backdrop) {
        const stage = backdrop.parentElement;
        const card = document.querySelector(".inspired-slot .inspired-image");
        const covered = card
          ? (card.offsetWidth * card.offsetHeight) / Math.max(1, stage.clientWidth * stage.clientHeight)
          : 0;
        backdrop.style.setProperty("--backdrop", covered > 0.8 ? "0" : String((0.34 * (1 - covered)).toFixed(3)));
      }
      return null;
    });
    if (error) throw new Error(`inspired image: ${error}`);
  }
  await page.evaluate(() => document.fonts.ready);
  await new Promise((resolve) => setTimeout(resolve, 120));
}

// --------------------------------------------------------------------------

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error("usage: node render.mjs <manifest.json>");
  const manifest = JSON.parse(await readFile(manifestPath, "utf-8"));
  manifest.fontStack =
    manifest.fontStack ||
    "'Nirmala UI','Noto Sans Devanagari','Segoe UI',system-ui,sans-serif";
  await mkdir(manifest.outDir, { recursive: true });

  const browser = await puppeteer.launch({
    executablePath: findBrowser(manifest.browser),
    headless: true,
    args: ["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb"],
  });

  const mermaidSource = await readFile(MERMAID_JS, "utf-8");
  const config = mermaidConfig(manifest.theme, manifest.fontStack);
  const written = [];
  const failures = [];

  try {
    const page = await browser.newPage();
    await page.setViewport({
      width: manifest.width,
      height: manifest.height,
      deviceScaleFactor: manifest.scale || 1,
    });

    for (const frame of manifest.frames) {
      const file = path.join(manifest.outDir, `${frame.id}${frame.suffix || ""}.png`);
      try {
        await prepareStage(page, frame, manifest,
          { mermaidSource, mermaidConfig: config });
        const shot = await page.screenshot({ type: "png" });
        await writeFile(file, shot);
        written.push(path.basename(file));
        console.log(`  ${path.basename(file)}  (${(shot.length / 1024).toFixed(0)} KB)`);
      } catch (err) {
        const message = String((err && err.message) || err);
        failures.push({ id: frame.id, error: message });
        console.error(`  ${frame.id}  FAILED  ${message.slice(0, 200)}`);
      }
    }
  } finally {
    await browser.close();
  }

  console.log("RESULT " + JSON.stringify({ written, failures }));
  if (failures.length) process.exitCode = 1;
}

// Exported so the generators can be exercised without launching a browser:
//   node -e "import('./render.mjs').then(m => console.log(m.doodle(frame, theme, 1.78)))"
// which is the fastest way to see what a new primitive actually emits.
// frameHtml is exported so render_animated.mjs can draw an `animated`
// deck frame on the very same page a still one uses - same title, same
// caption, same progress bar - and only animate what is on the stage.
export {
  doodle, scene, artwork, frameHtml, prepareStage, mermaidConfig, findBrowser,
  MERMAID_JS, STAGE_SVG, DOODLE, SHAPES, PROPS, ART, BODIES, CHARACTER_VOCAB,
};

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(String((err && err.message) || err));
    process.exit(1);
  });
}
