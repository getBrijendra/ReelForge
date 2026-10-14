// Frame background textures.
//
// A theme is a palette plus a `texture` name (see themes.py TEXTURES). This
// module turns the pair into CSS for `.frame` and its ::before / ::after
// layers. Everything is procedural - CSS gradients and inline SVG filters - so
// there are no image assets to ship, and every turbulence has a fixed seed so
// all frames of a video sit on the very same sheet of paper.
//
//   import { backgroundCss } from "./backgrounds.mjs";
//   css += backgroundCss(theme, width, height);

const svgUrl = (svg) => `url("data:image/svg+xml,${encodeURIComponent(svg)}")`;

// Two hex digits of alpha appended to a #RRGGBB colour.
const alpha = (hex, a) =>
  `${hex}${Math.round(Math.max(0, Math.min(1, a)) * 255).toString(16).padStart(2, "0")}`;

// Shared base for the two pseudo layers of every non-wash texture.
const layers = `
    .frame::before, .frame::after {
      content: ""; position: absolute; inset: 0; pointer-events: none; z-index: 0;
    }`;

// A small tile of film grain; tiled, so it stays cheap at 4K. The speckles are
// alpha in one colour (black on light themes, white on dark), so the layer
// composites normally: CSS blend modes would be re-composited on every
// captured frame and more than double clip render time.
function grainTile(size = 220, frequency = 0.9, light = false) {
  const c = light ? 1 : 0;
  return svgUrl(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}">` +
      `<filter id="g" x="0" y="0" width="100%" height="100%">` +
      `<feTurbulence type="fractalNoise" baseFrequency="${frequency}" numOctaves="2" seed="11" stitchTiles="stitch"/>` +
      `<feColorMatrix type="matrix" values="0 0 0 0 ${c}  0 0 0 0 ${c}  0 0 0 0 ${c}  2.2 0 0 0 -0.9"/></filter>` +
      `<rect width="100%" height="100%" filter="url(#g)"/></svg>`
  );
}

/** Today's look: radial gradient plus two blurred colour washes. */
function wash(theme, width, height) {
  return `
    .frame {
      background:
        radial-gradient(120% 70% at 50% 0%, ${theme.bg_alt} 0%, ${theme.bg} 62%),
        ${theme.bg};
    }
    /* two soft colour washes, so a flat diagram still reads as designed */
    .frame::before, .frame::after {
      content: ""; position: absolute; border-radius: 50%; filter: blur(120px);
      opacity: ${theme.dark ? 0.42 : 0.3}; pointer-events: none;
    }
    .frame::before {
      width: ${width * 0.9}px; height: ${width * 0.9}px;
      left: ${-width * 0.32}px; top: ${-width * 0.22}px; background: ${theme.primary};
    }
    .frame::after {
      width: ${width * 0.85}px; height: ${width * 0.85}px;
      right: ${-width * 0.34}px; bottom: ${-width * 0.2}px; background: ${theme.accent};
    }`;
}

// Small seeded PRNG, so the "random" crumple is the same sheet on every frame.
function mulberry32(seed) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Faceted crumple: a jittered grid of points, each lifted to a random height,
 * split into triangles. Every facet is shaded by how much it faces a light in
 * the top-left, so neighbouring facets meet in the sharp, straight creases of
 * a sheet that was balled up and flattened again. Grey only - it is
 * multiplied over the paper colour, so a flat facet leaves the paper as is.
 */
function crumpleFacets(width, height, { cols = 9, seed = 1729 } = {}) {
  const rand = mulberry32(seed);
  const cell = width / cols;
  const rows = Math.max(2, Math.round(height / cell));
  const cellY = height / rows;
  const points = [];
  for (let r = 0; r <= rows; r++) {
    const row = [];
    for (let c = 0; c <= cols; c++) {
      const edgeX = c === 0 || c === cols;
      const edgeY = r === 0 || r === rows;
      row.push([
        c * cell + (edgeX ? 0 : (rand() - 0.5) * cell * 0.9),
        r * cellY + (edgeY ? 0 : (rand() - 0.5) * cellY * 0.9),
        (rand() - 0.5) * cell * 0.55,
      ]);
    }
    points.push(row);
  }
  const L = (() => { const v = [-0.55, -0.65, 0.75]; const n = Math.hypot(...v); return v.map((x) => x / n); })();
  const flat = L[2];
  const shade = (a, b, c) => {
    const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    const v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    let n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    if (n[2] < 0) n = n.map((x) => -x);
    const len = Math.hypot(...n) || 1;
    const lit = (n[0] * L[0] + n[1] * L[1] + n[2] * L[2]) / len;
    // facets turned toward the light stay paper-white; away, they darken.
    const g = Math.round(255 * Math.max(0.62, Math.min(1, 1 - (flat - lit) * 0.9)));
    return `rgb(${g},${g},${g})`;
  };
  const polys = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const p00 = points[r][c], p10 = points[r][c + 1];
      const p01 = points[r + 1][c], p11 = points[r + 1][c + 1];
      const tris = rand() < 0.5 ? [[p00, p10, p11], [p00, p11, p01]] : [[p00, p10, p01], [p10, p11, p01]];
      for (const [a, b, d] of tris) {
        const pts = [a, b, d].map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        const fill = shade(a, b, d);
        polys.push(`<polygon points="${pts}" fill="${fill}" stroke="${fill}" stroke-width="1"/>`);
      }
    }
  }
  return polys.join("");
}

/**
 * Crumpled paper: faceted creases (crumpleFacets) softened a touch, with a
 * finer wrinkle relief and paper grain on top, multiplied over the paper
 * colour so the sheet keeps the theme's own hue.
 */
function crumpled(theme, width, height) {
  const relief = svgUrl(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
      `<filter id="soft"><feGaussianBlur stdDeviation="${(width / 900).toFixed(2)}"/></filter>` +
      `<filter id="w" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">` +
      `<feTurbulence type="turbulence" baseFrequency="${(9 / width).toFixed(5)}" numOctaves="3" seed="23"/>` +
      `<feDiffuseLighting surfaceScale="${(width / 400).toFixed(2)}" diffuseConstant="1" lighting-color="#ffffff">` +
      `<feDistantLight azimuth="225" elevation="50"/></feDiffuseLighting>` +
      // flat paper lights to sin(50deg) ~ 0.77; lift that to white.
      `<feComponentTransfer><feFuncR type="linear" slope="1.35" intercept="-0.02"/>` +
      `<feFuncG type="linear" slope="1.35" intercept="-0.02"/><feFuncB type="linear" slope="1.35" intercept="-0.02"/></feComponentTransfer>` +
      `</filter>` +
      // grey -> black at alpha (1 - grey): over a flat colour that is exactly
      // a multiply, without a CSS blend mode.
      `<filter id="ink" color-interpolation-filters="sRGB"><feColorMatrix type="matrix" ` +
      `values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  -1 0 0 0 1"/></filter>` +
      `<g filter="url(#ink)"><rect width="100%" height="100%" fill="#fff"/>` +
      `<g filter="url(#soft)">${crumpleFacets(width, height)}</g>` +
      `<rect width="100%" height="100%" filter="url(#w)" style="mix-blend-mode:multiply" opacity="0.55"/>` +
      `</g></svg>`
  );
  return `${layers}
    .frame { background: ${theme.bg}; }
    .frame::before {
      background: ${relief} center / 100% 100% no-repeat;
      opacity: 0.62;
    }
    /* light pooling in the middle, the sheet darkening toward its edges */
    .frame::after {
      background:
        radial-gradient(85% 60% at 45% 40%, rgba(255,255,255,0.22) 0%, transparent 70%),
        radial-gradient(140% 100% at 50% 50%, transparent 58%, ${alpha(theme.bg_alt, 0.8)} 100%),
        ${grainTile(200, 1.1)} 0 0 / 200px 200px;
      opacity: 0.22;
    }`;
}

/** Modern mesh gradient from the theme's own hues, with fine film grain on top. */
function grainMesh(theme) {
  const h = theme.hues || [theme.primary, theme.accent, theme.primary, theme.accent];
  const a = theme.dark ? 0.5 : 0.42;
  return `${layers}
    .frame {
      background:
        radial-gradient(60% 45% at 12% 8%, ${alpha(h[0], a)} 0%, transparent 70%),
        radial-gradient(55% 40% at 92% 22%, ${alpha(h[1], a * 0.9)} 0%, transparent 70%),
        radial-gradient(65% 45% at 80% 92%, ${alpha(h[2], a)} 0%, transparent 72%),
        radial-gradient(55% 40% at 8% 78%, ${alpha(h[3], a * 0.8)} 0%, transparent 70%),
        linear-gradient(160deg, ${theme.bg_alt} 0%, ${theme.bg} 60%);
    }
    .frame::after {
      background: ${grainTile(220, 0.95, theme.dark)} 0 0 / 220px 220px;
      opacity: ${theme.dark ? 0.12 : 0.16};
    }`;
}

/** Blueprint / engineering grid: minor lines plus a major line every fifth. */
function grid(theme, width) {
  const cell = Math.max(24, Math.round(width / 30));
  const major = cell * 5;
  return `${layers}
    .frame {
      background:
        linear-gradient(to right, ${alpha(theme.line, 0.30)} 2px, transparent 2px) 0 0 / ${major}px ${major}px,
        linear-gradient(to bottom, ${alpha(theme.line, 0.30)} 2px, transparent 2px) 0 0 / ${major}px ${major}px,
        linear-gradient(to right, ${alpha(theme.line, 0.12)} 1px, transparent 1px) 0 0 / ${cell}px ${cell}px,
        linear-gradient(to bottom, ${alpha(theme.line, 0.12)} 1px, transparent 1px) 0 0 / ${cell}px ${cell}px,
        radial-gradient(110% 70% at 50% 0%, ${theme.bg_alt} 0%, ${theme.bg} 65%);
    }
    .frame::before {
      background: radial-gradient(70% 50% at 50% 45%, ${alpha(theme.primary, 0.14)} 0%, transparent 70%);
    }
    .frame::after {
      background: radial-gradient(140% 100% at 50% 50%, transparent 55%, rgba(0,0,0,${theme.dark ? 0.45 : 0.12}) 100%);
    }`;
}

/** Dot-grid journal page. */
function dots(theme, width) {
  const step = Math.max(22, Math.round(width / 32));
  const r = Math.max(1.4, step / 18);
  return `${layers}
    .frame {
      background:
        radial-gradient(circle, ${alpha(theme.line, theme.dark ? 0.35 : 0.24)} ${r}px, transparent ${r + 0.8}px)
          ${step / 2}px ${step / 2}px / ${step}px ${step}px,
        radial-gradient(120% 70% at 50% 0%, ${theme.bg} 0%, ${theme.bg_alt} 100%);
    }
    .frame::before {
      background: ${grainTile(200, 0.8)} 0 0 / 200px 200px;
      opacity: ${theme.dark ? 0.0 : 0.06};
    }
    .frame::after {
      background: radial-gradient(140% 100% at 50% 50%, transparent 60%, ${alpha(theme.bg_alt, 0.9)} 100%);
    }`;
}

/** Chalkboard: broad erased-chalk smudges plus fine dust, in the ink colour. */
function chalk(theme, width, height) {
  const smudge = svgUrl(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
      `<filter id="s" x="0" y="0" width="100%" height="100%">` +
      `<feTurbulence type="fractalNoise" baseFrequency="${(1.6 / width).toFixed(5)} ${(5 / height).toFixed(5)}" numOctaves="4" seed="5"/>` +
      // alpha from noise: keep only the brighter blotches, as faint chalk.
      `<feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  1.6 0 0 0 -0.62"/>` +
      `</filter><rect width="100%" height="100%" filter="url(#s)"/></svg>`
  );
  const dust = svgUrl(
    `<svg xmlns="http://www.w3.org/2000/svg" width="240" height="240">` +
      `<filter id="d" x="0" y="0" width="100%" height="100%">` +
      `<feTurbulence type="fractalNoise" baseFrequency="1.2" numOctaves="1" seed="3" stitchTiles="stitch"/>` +
      `<feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  3 0 0 0 -1.9"/>` +
      `</filter><rect width="100%" height="100%" filter="url(#d)"/></svg>`
  );
  return `${layers}
    .frame {
      background: radial-gradient(120% 80% at 50% 35%, ${theme.bg_alt} 0%, ${theme.bg} 70%);
    }
    .frame::before {
      background: ${smudge} center / 100% 100% no-repeat, ${dust} 0 0 / 240px 240px;
      opacity: 0.16;
    }
    .frame::after {
      background: radial-gradient(140% 100% at 50% 50%, transparent 55%, rgba(0,0,0,0.42) 100%);
    }`;
}

const TEXTURES = {
  wash,
  crumpled,
  "grain-mesh": grainMesh,
  grid,
  dots,
  chalk,
};

/** CSS for `.frame` and its two pseudo layers, for this theme's texture. */
export function backgroundCss(theme, width, height) {
  const draw = TEXTURES[theme.texture] || wash;
  return draw(theme, width, height);
}
