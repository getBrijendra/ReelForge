/**
 * Write the library's Lottie overlays from a compact spec.
 *
 *   node _generate.mjs            # rewrite every asset.json
 *   node _generate.mjs --check    # fail if one is out of date
 *
 * Lottie JSON is verbose enough that hand-editing an overlay is how a typo
 * gets in. The shapes here are simple - a ring, a tick, a chevron - so the
 * source of truth is this file and each `v1/asset.json` is generated from it.
 * Anything with real artwork in it belongs in an exported .json instead, and
 * should not be regenerated from here.
 *
 * Colour is deliberately a flat placeholder: render_animated.mjs repaints
 * every fill and stroke to the theme role the scene asks for, so an overlay
 * never carries a hex that fights the palette.
 */

import { writeFile, readFile, mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SIZE = 512;
const MID = SIZE / 2;
const PLACEHOLDER = [1, 0.77, 0.42, 1]; // repainted at render time

const EASE = { i: { x: [0.62], y: [1] }, o: { x: [0.38], y: [0] } };
const EASE2 = { i: { x: [0.62, 0.62], y: [1, 1] }, o: { x: [0.38, 0.38], y: [0, 0] } };

/** Keyframes in the shape lottie-web reads: [{t, s, e}, ..., {t}]. */
function keys(stops, ease) {
  const out = [];
  for (let i = 0; i < stops.length - 1; i += 1) {
    out.push({ ...ease, t: stops[i][0], s: stops[i][1], e: stops[i + 1][1] });
  }
  out.push({ t: stops[stops.length - 1][0] });
  return { a: 1, k: out };
}

const fixed = (value) => ({ a: 0, k: value });
const fill = () => ({ ty: "fl", c: fixed(PLACEHOLDER), o: fixed(100), nm: "fill" });
const stroke = (width) => ({
  ty: "st", c: fixed(PLACEHOLDER), o: fixed(100), w: fixed(width),
  lc: 2, lj: 2, nm: "stroke",
});

/** A shape group's own transform. Every `gr` needs one. */
const groupTransform = (position = [0, 0]) => ({
  ty: "tr", p: fixed(position), a: fixed([0, 0]), s: fixed([100, 100]),
  r: fixed(0), o: fixed(100),
});

const group = (items, name, position) => ({
  ty: "gr", nm: name, it: [...items, groupTransform(position)],
});

const ellipse = (size, position = [0, 0]) => ({
  ty: "el", d: 1, s: fixed(size), p: fixed(position), nm: "ellipse",
});

const rect = (size, roundness = 0, position = [0, 0]) => ({
  ty: "rc", d: 1, s: fixed(size), p: fixed(position), r: fixed(roundness), nm: "rect",
});

const star = (points, outer, inner) => ({
  ty: "sr", sy: 1, d: 1, pt: fixed(points), p: fixed([0, 0]), r: fixed(0),
  ir: fixed(inner), is: fixed(0), or: fixed(outer), os: fixed(0), nm: "star",
});

/** An open polyline: three points is a tick, two is a stroke. */
const polyline = (points) => ({
  ty: "sh", d: 1, nm: "path",
  ks: fixed({
    c: false,
    v: points,
    i: points.map(() => [0, 0]),
    o: points.map(() => [0, 0]),
  }),
});

/** Trim paths - how a stroke draws itself on. */
const trim = (endKeys) => ({
  ty: "tm", s: fixed(0), e: endKeys, o: fixed(0), m: 1, nm: "trim",
});

function layer(index, name, shapes, transform = {}, span = {}) {
  return {
    // st and bm are not optional in practice: lottie-web subtracts st from the
    // current frame, and a layer without one renders nothing at all.
    ddd: 0, ind: index, ty: 4, nm: name, sr: 1, ao: 0, st: 0, bm: 0,
    ip: span.ip ?? 0, op: span.op ?? 9999,
    ks: {
      o: transform.o || fixed(100),
      r: transform.r || fixed(0),
      p: transform.p || fixed([MID, MID, 0]),
      a: transform.a || fixed([0, 0, 0]),
      s: transform.s || fixed([100, 100, 100]),
    },
    shapes,
  };
}

const animation = (name, frames, layers) => ({
  v: "5.7.4", fr: 30, ip: 0, op: frames, w: SIZE, h: SIZE,
  nm: name, ddd: 0, assets: [],
  // A layer that outlives the composition is harmless but noisy; clip the
  // default span to the animation instead.
  layers: layers.map((one) => ({ ...one, op: Math.min(one.op, frames) })),
});

// --------------------------------------------------------------------------
// The assets. Each is one short, silent gesture: something arrives, lands, or
// repeats. Nothing here carries text - episode wording stays in the doodle
// scene, where it can be translated and re-rendered.

const ASSETS = {
  "check-pop": () =>
    animation("Check pop", 45, [
      layer(1, "Tick", [
        group([
          polyline([[-70, 6], [-18, 58], [76, -60]]),
          trim(keys([[6, [0]], [26, [100]]], EASE)),
          stroke(26),
        ], "tick"),
      ]),
      layer(2, "Ring", [
        group([ellipse([210, 210]), stroke(18)], "ring"),
      ], {
        s: keys([[0, [40, 40, 100]], [14, [112, 112, 100]], [24, [100, 100, 100]]], EASE2),
        o: keys([[0, [0]], [8, [100]]], EASE),
      }),
    ]),

  "pulse-ring": () =>
    animation("Pulse ring", 60, [
      layer(1, "Ring far", [group([ellipse([160, 160]), stroke(14)], "ring")], {
        s: keys([[0, [30, 30, 100]], [60, [190, 190, 100]]], EASE2),
        o: keys([[0, [90]], [60, [0]]], EASE),
      }),
      layer(2, "Ring near", [group([ellipse([160, 160]), stroke(14)], "ring")], {
        s: keys([[0, [20, 20, 100]], [22, [30, 30, 100]], [60, [140, 140, 100]]], EASE2),
        o: keys([[0, [0]], [22, [100]], [60, [0]]], EASE),
      }),
      layer(3, "Dot", [group([ellipse([70, 70]), fill()], "dot")], {
        s: keys([[0, [100, 100, 100]], [30, [118, 118, 100]], [60, [100, 100, 100]]], EASE2),
      }),
    ]),

  "confetti-burst": () => {
    const layers = [];
    const count = 9;
    for (let i = 0; i < count; i += 1) {
      const angle = (i / count) * Math.PI * 2;
      const reach = 150 + (i % 3) * 34;
      const start = i % 4;
      layers.push(
        layer(i + 1, `Piece ${i + 1}`, [
          group([rect([26, 16], 4), fill()], "piece"),
        ], {
          p: keys([
            [start, [MID, MID, 0]],
            [start + 26, [MID + Math.cos(angle) * reach,
              MID + Math.sin(angle) * reach + 26, 0]],
          ], EASE2),
          r: keys([[start, [0]], [start + 26, [(i % 2 ? 1 : -1) * 220]]], EASE),
          o: keys([[start, [0]], [start + 4, [100]], [start + 20, [100]],
            [start + 30, [0]]], EASE),
          s: fixed([100, 100, 100]),
        }),
      );
    }
    // 36 frames: the last piece has faded by 33, and trailing empty frames
    // only push the burst earlier when a scene stretches it.
    return animation("Confetti burst", 36, layers);
  },

  "arrow-nudge": () => {
    const chevron = (offset, delay) =>
      layer(offset + 1, `Chevron ${offset + 1}`, [
        group([
          polyline([[-34, -46], [26, 0], [-34, 46]]),
          stroke(22),
        ], "chevron", [offset * 62 - 62, 0]),
      ], {
        o: keys([[delay, [20]], [delay + 12, [100]], [delay + 30, [20]]], EASE),
        p: keys([[delay, [MID - 14, MID, 0]], [delay + 12, [MID + 10, MID, 0]],
          [delay + 30, [MID - 14, MID, 0]]], EASE2),
      });
    return animation("Arrow nudge", 42, [chevron(0, 0), chevron(1, 5), chevron(2, 10)]);
  },

  "underline-swipe": () =>
    animation("Underline swipe", 30, [
      layer(1, "Underline", [
        group([
          polyline([[-200, 0], [200, 0]]),
          trim(keys([[0, [0]], [22, [100]]], EASE)),
          stroke(30),
        ], "underline"),
      ]),
    ]),

  "star-twinkle": () =>
    animation("Star twinkle", 48, [
      layer(1, "Star", [group([star(5, 120, 54), fill()], "star")], {
        s: keys([[0, [0, 0, 100]], [14, [116, 116, 100]], [24, [100, 100, 100]],
          [48, [100, 100, 100]]], EASE2),
        r: keys([[0, [-40]], [24, [0]], [48, [0]]], EASE),
        o: keys([[0, [0]], [8, [100]], [40, [100]], [48, [70]]], EASE),
      }),
      layer(2, "Glint", [group([ellipse([40, 40], [96, -96]), fill()], "glint")], {
        s: keys([[16, [0, 0, 100]], [28, [100, 100, 100]], [44, [0, 0, 100]]], EASE2),
      }),
    ]),

  "dot-loader": () => {
    const dot = (index) => {
      const delay = index * 7;
      return layer(index + 1, `Dot ${index + 1}`, [
        group([ellipse([56, 56]), fill()], "dot"),
      ], {
        p: keys([
          [delay, [MID + (index - 1) * 96, MID, 0]],
          [delay + 9, [MID + (index - 1) * 96, MID - 52, 0]],
          [delay + 18, [MID + (index - 1) * 96, MID, 0]],
          [45, [MID + (index - 1) * 96, MID, 0]],
        ], EASE2),
      });
    };
    return animation("Dot loader", 45, [dot(0), dot(1), dot(2)]);
  },
};

async function main() {
  const check = process.argv.includes("--check");
  let stale = 0;
  for (const [name, build] of Object.entries(ASSETS)) {
    const file = path.join(HERE, name, "v1", "asset.json");
    const text = JSON.stringify(build(), null, 1) + "\n";
    const current = existsSync(file) ? await readFile(file, "utf-8") : null;
    if (current === text) {
      console.log(`  ${name}  unchanged`);
      continue;
    }
    if (check) {
      console.error(`  ${name}  OUT OF DATE`);
      stale += 1;
      continue;
    }
    await mkdir(path.dirname(file), { recursive: true });
    await writeFile(file, text, "utf-8");
    console.log(`  ${name}  written`);
  }
  if (stale) {
    console.error(`\n${stale} asset(s) differ. Run: node _generate.mjs`);
    process.exitCode = 1;
  }
}

main().catch((error) => {
  console.error(String((error && error.message) || error));
  process.exit(1);
});
