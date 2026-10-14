/**
 * Motion for a *still* deck frame, built on GSAP and run in the render page.
 *
 * render_motion.mjs lays a frame out with render.mjs's own `prepareStage` -
 * same title block, same card, same mermaid diagram, same fitted image cards -
 * then loads gsap and this file and calls `window.__frameMotion.build(spec)`
 * once, followed by `seek(t)` once per captured video frame.
 *
 * Nothing here reads a clock. The whole frame is one paused GSAP timeline and
 * every screenshot is `seek(t)` on it, so a frame is a pure function of its
 * time and a re-render matches the last one pixel for pixel. Anything that
 * needs chance - a scatter direction, a sparkle's place - takes it from a PRNG
 * seeded from the frame, never from Math.random.
 *
 * This is the still-frame sibling of doodle_motion.js, which animates an
 * `animated` doodle scene. They deliberately share a vocabulary where the two
 * overlap (camera moves, exits) so a deck reads as one piece of work.
 *
 * The spec is plain data (see render_motion.mjs's motionSpec):
 *   seconds    length of the clip
 *   type       the frame type, which decides how the stage arrives
 *   title      how the heading lands   (TEXT vocabulary)
 *   subtitle   how the subheading lands (TEXT vocabulary)
 *   stage      how the stage's contents arrive (STAGE vocabulary)
 *   motion     the camera over the stage (MOTIONS)
 *   life       idle motion after everything has arrived (LIFE)
 *   accent     one frame-wide flourish (ACCENTS)
 *   exit       how the stage leaves in the last beat (EXITS)
 *   theme      the palette, for flourishes drawn here
 *   seed       string, for the PRNG
 *   progress   {from, to} for the deck's progress bar, or null
 */
(function () {
  "use strict";
  const g = window.gsap;
  if (!g) throw new Error("gsap is not loaded");
  g.registerPlugin(
    ...[
      window.DrawSVGPlugin, window.MorphSVGPlugin, window.MotionPathPlugin,
      window.SplitText, window.Physics2DPlugin, window.ScrambleTextPlugin,
      window.TextPlugin, window.CustomEase, window.CustomWiggle, window.CustomBounce,
      window.Flip,
    ].filter(Boolean)
  );
  // A lazy tween records its start values on the next ticker tick, which is
  // after the screenshot has been taken. Everything here renders eagerly.
  g.defaults({ lazy: false, overwrite: false });
  g.ticker.lagSmoothing(0);

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const num = (v, fallback) => (Number.isFinite(Number(v)) ? Number(v) : fallback);
  const list = (selector, root) =>
    Array.from((root || document).querySelectorAll(selector));

  /* The same PRNG render.mjs draws its wobble with, so one seed means the same
   * thing to a stroke and to the direction a card scatters in. */
  const hash32 = (text) => {
    let h = 2166136261;
    for (let i = 0; i < text.length; i += 1) {
      h ^= text.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  };
  const mulberry32 = (a) => () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const rngFor = (seed, salt) => mulberry32(hash32(`${seed}|${salt}`));
  const between = (rand, lo, hi) => lo + rand() * (hi - lo);

  /** #rrggbb -> rgba(), so a flourish can be drawn in the theme's own colour
   * at an opacity the palette never has to carry. */
  const rgba = (hex, alpha) => {
    const match = /^#?([0-9a-f]{6})$/i.exec(String(hex || "").trim());
    if (!match) return `rgba(255,255,255,${alpha})`;
    const value = parseInt(match[1], 16);
    return `rgba(${(value >> 16) & 255},${(value >> 8) & 255},${value & 255},${alpha})`;
  };

  let state = null;

  // ------------------------------------------------------------------------
  // vocabulary
  // ------------------------------------------------------------------------
  // Every list is mirrored in make_diagrams.py, which validates a plan before
  // a render is spent on it. `--vocab` on render_motion.mjs prints these so
  // the two can be checked against each other.

  const TEXT = [
    "none", "fade", "rise", "drop", "pop-scale", "blur-in", "skew-in",
    "tracking-in", "line-wipe", "mask-up", "bar-wipe", "clip-open",
    "words-rise", "words-slide", "words-blur", "words-pop",
    "chars-pop", "chars-wave", "chars-flip", "chars-drop", "chars-rise",
    "typewriter", "scramble", "glitch",
  ];
  const STAGE = [
    "auto", "none", "fade", "cascade", "rise", "pop", "draw-on", "sketch",
    "wipe", "scatter-in", "flip", "zoom", "slide", "mask", "stack", "flow",
    "ken-burns", "reveal", "parallax", "swing",
  ];
  const MOTIONS = [
    "none", "zoom-in", "zoom-out", "drift-left", "drift-right", "settle",
    "pan-up", "pan-down", "orbit", "handheld", "punch-in", "breathe", "tilt",
  ];
  const LIFE = ["auto", "none", "float", "sway", "breathe", "pulse", "bob"];
  const ACCENTS = [
    "none", "sweep", "spotlight", "sparkles", "rings", "confetti", "underline",
  ];
  const EXITS = ["none", "fade", "drop", "shrink", "sweep", "blur", "scatter"];
  const VOCAB = { TEXT, STAGE, MOTIONS, LIFE, ACCENTS, EXITS };
  const oneOf = (value, allowed, fallback) =>
    (allowed.includes(value) ? value : fallback);

  // ------------------------------------------------------------------------
  // text
  // ------------------------------------------------------------------------

  /** Split an element, tolerating a SplitText that is absent or unhappy. */
  function splitInto(el, type) {
    if (!window.SplitText || !el || !el.textContent.trim()) return null;
    try {
      return new window.SplitText(el, {
        type,
        linesClass: "fm-line",
        wordsClass: "fm-word",
        charsClass: "fm-char",
        aria: "none",
      });
    } catch (error) {
      return null;
    }
  }

  /** Wrap each split line in its own overflow-hidden box, so a line can rise
   * out from behind its own baseline. Done by hand rather than with
   * SplitText's `mask` option so the effect does not depend on a plugin build.
   * The padding keeps a descender - a "g", a Devanagari matra - from being
   * shaved off while the line sits still. */
  const MASK_PAD_TOP = 0.14;
  const MASK_PAD_BOTTOM = 0.18;
  /* How far down a masked line starts. It has to clear its own height AND the
   * padding the mask carries for descenders, or the top of the line shows
   * through the bottom of the mask before it has moved. */
  const MASK_FROM = 128;

  function maskLines(split) {
    if (!split || !split.lines || !split.lines.length) return [];
    return split.lines.map((line) => {
      const box = document.createElement("div");
      box.className = "fm-mask";
      box.style.cssText =
        "display:block;overflow:hidden;" +
        `padding:${MASK_PAD_TOP}em 0 ${MASK_PAD_BOTTOM}em;` +
        `margin:-${MASK_PAD_TOP}em 0 -${MASK_PAD_BOTTOM}em;`;
      line.parentNode.insertBefore(box, line);
      box.appendChild(line);
      return line;
    });
  }

  /** A coloured bar that crosses a line of type and leaves it behind. */
  function wipeBar(el, theme) {
    const bar = document.createElement("div");
    bar.className = "fm-bar";
    bar.style.cssText =
      "position:absolute;left:0;top:0;height:100%;width:100%;pointer-events:none;" +
      `z-index:4;background:linear-gradient(90deg, ${theme.primary}, ${theme.accent});` +
      "transform-origin:left center;";
    const host = el.parentNode;
    if (getComputedStyle(host).position === "static") host.style.position = "relative";
    el.style.position = el.style.position || "relative";
    el.appendChild(bar);
    return bar;
  }

  /** One heading, subheading or kicker arriving. `at` and `d` are seconds.
   *
   * Every style degrades: without SplitText a per-word move becomes the same
   * move on the whole block, which is duller but never broken or missing. */
  function textIn(tl, el, style, at, d, spec) {
    if (!el || !el.textContent.trim() || style === "none") return;
    const theme = spec.theme || {};
    const stag = (targets, span, cap) =>
      Math.min(cap, (d * span) / Math.max(1, targets.length));

    switch (style) {
      case "fade":
        tl.from(el, { opacity: 0, duration: d, ease: "power2.out" }, at);
        return;
      case "rise":
        tl.from(el, { opacity: 0, y: 28, duration: d, ease: "power3.out" }, at);
        return;
      case "drop":
        tl.from(el, { opacity: 0, y: -34, duration: d, ease: "power3.out" }, at);
        return;
      case "pop-scale":
        tl.from(el, {
          opacity: 0, scale: 0.84, transformOrigin: "left center",
          duration: d, ease: "back.out(1.8)",
        }, at);
        return;
      case "blur-in":
        tl.from(el, {
          opacity: 0, filter: "blur(18px)", scale: 1.05,
          duration: d, ease: "power2.out",
        }, at);
        return;
      case "skew-in": {
        const split = splitInto(el, "lines");
        const targets = split && split.lines.length ? split.lines : [el];
        tl.from(targets, {
          opacity: 0, x: -50, skewX: 12, duration: d * 0.85,
          ease: "power4.out", stagger: stag(targets, 0.5, 0.12),
        }, at);
        return;
      }
      case "tracking-in":
        tl.from(el, {
          opacity: 0, letterSpacing: "0.34em", scale: 0.96,
          duration: d * 1.1, ease: "power3.out",
        }, at);
        return;
      case "line-wipe":
        tl.from(el, {
          clipPath: "inset(0% 100% 0% 0%)", duration: d, ease: "power3.inOut",
        }, at);
        return;
      case "clip-open":
        tl.from(el, {
          clipPath: "inset(50% 0% 50% 0%)", opacity: 0,
          duration: d, ease: "power3.out",
        }, at);
        return;
      case "mask-up": {
        const split = splitInto(el, "lines");
        const lines = maskLines(split);
        const targets = lines.length ? lines : [el];
        tl.from(targets, {
          yPercent: MASK_FROM, opacity: lines.length ? 1 : 0,
          duration: d * 0.9, ease: "power4.out",
          stagger: stag(targets, 0.55, 0.14),
        }, at);
        return;
      }
      case "bar-wipe": {
        const bar = wipeBar(el, theme);
        const split = splitInto(el, "lines");
        const lines = maskLines(split);
        const targets = lines.length ? lines : [el];
        // The bar sweeps across, the type is behind it when it has passed.
        tl.fromTo(bar, { scaleX: 0, transformOrigin: "left center" },
          { scaleX: 1, duration: d * 0.42, ease: "power3.in" }, at);
        tl.to(bar, {
          scaleX: 0, transformOrigin: "right center",
          duration: d * 0.42, ease: "power3.out",
        }, at + d * 0.42);
        tl.from(targets, {
          opacity: 0, duration: 0.01, stagger: stag(targets, 0.3, 0.1),
        }, at + d * 0.46);
        tl.set(bar, { display: "none" }, at + d * 0.9);
        return;
      }
      case "words-rise": {
        const split = splitInto(el, "words");
        const targets = split && split.words.length ? split.words : [el];
        tl.from(targets, {
          opacity: 0, yPercent: 80, duration: d * 0.8, ease: "power3.out",
          stagger: stag(targets, 0.65, 0.12),
        }, at);
        return;
      }
      case "words-slide": {
        const split = splitInto(el, "words");
        const targets = split && split.words.length ? split.words : [el];
        tl.from(targets, {
          opacity: 0, x: -44, duration: d * 0.72, ease: "power3.out",
          stagger: stag(targets, 0.6, 0.1),
        }, at);
        return;
      }
      case "words-blur": {
        const split = splitInto(el, "words");
        const targets = split && split.words.length ? split.words : [el];
        tl.from(targets, {
          opacity: 0, filter: "blur(12px)", y: 16, duration: d * 0.8,
          ease: "power2.out", stagger: stag(targets, 0.7, 0.13),
        }, at);
        return;
      }
      case "words-pop": {
        const split = splitInto(el, "words");
        const targets = split && split.words.length ? split.words : [el];
        tl.from(targets, {
          opacity: 0, scale: 0.55, rotationX: -55, transformPerspective: 700,
          transformOrigin: "50% 100%", duration: d * 0.7, ease: "back.out(2.2)",
          stagger: stag(targets, 0.7, 0.1),
        }, at);
        return;
      }
      case "chars-pop": {
        const split = splitInto(el, "words,chars");
        const targets = split && split.chars.length ? split.chars : [el];
        tl.from(targets, {
          opacity: 0, scale: 0.3, yPercent: 40, duration: 0.5,
          ease: "back.out(2)", stagger: stag(targets, 0.85, 0.045),
        }, at);
        return;
      }
      case "chars-wave": {
        const split = splitInto(el, "words,chars");
        const targets = split && split.chars.length ? split.chars : [el];
        tl.from(targets, {
          opacity: 0, yPercent: -65, rotation: -12, duration: 0.6,
          ease: "elastic.out(1, 0.6)", stagger: stag(targets, 0.85, 0.05),
        }, at);
        return;
      }
      case "chars-flip": {
        const split = splitInto(el, "words,chars");
        const targets = split && split.chars.length ? split.chars : [el];
        tl.from(targets, {
          opacity: 0, rotationX: -92, transformPerspective: 600,
          transformOrigin: "50% 50% -0.4em", duration: 0.55, ease: "power3.out",
          stagger: stag(targets, 0.85, 0.04),
        }, at);
        return;
      }
      case "chars-drop": {
        const split = splitInto(el, "words,chars");
        const targets = split && split.chars.length ? split.chars : [el];
        const ease = window.CustomBounce
          ? window.CustomBounce.create("fm-drop", { strength: 0.52, squash: 1 })
          : "bounce.out";
        tl.from(targets, {
          opacity: 0, yPercent: -160, duration: 0.85, ease,
          stagger: stag(targets, 0.8, 0.04),
        }, at);
        return;
      }
      case "chars-rise": {
        const split = splitInto(el, "words,chars");
        const targets = split && split.chars.length ? split.chars : [el];
        tl.from(targets, {
          opacity: 0, yPercent: 100, duration: 0.5, ease: "power3.out",
          stagger: stag(targets, 0.85, 0.028),
        }, at);
        return;
      }
      case "typewriter": {
        if (!window.TextPlugin) {
          tl.from(el, { opacity: 0, duration: d, ease: "power2.out" }, at);
          return;
        }
        const text = el.innerHTML;
        el.style.minHeight = `${el.offsetHeight}px`;
        tl.fromTo(el, { text: "" },
          { text: { value: text, delimiter: "" }, duration: d * 1.4, ease: "none" }, at);
        return;
      }
      case "scramble": {
        if (!window.ScrambleTextPlugin) {
          tl.from(el, { opacity: 0, duration: d, ease: "power2.out" }, at);
          return;
        }
        // Scramble with the line's own letters, so a Hindi heading never
        // flickers through Latin capitals on its way in.
        const text = el.textContent;
        const chars = Array.from(new Set(Array.from(text.replace(/\s/g, "")))).join("")
          || "ABCDEFG";
        el.style.minHeight = `${el.offsetHeight}px`;
        tl.to(el, {
          scrambleText: { text, chars, speed: 0.6, revealDelay: d * 0.2 },
          duration: d * 1.3, ease: "none",
        }, at);
        return;
      }
      case "glitch": {
        const split = splitInto(el, "words,chars");
        const targets = split && split.chars.length ? split.chars : [el];
        const rand = rngFor(spec.seed || "", "glitch");
        tl.from(targets, {
          opacity: 0, duration: 0.18, ease: "steps(1)",
          stagger: { each: stag(targets, 0.6, 0.03), from: "random" },
        }, at);
        targets.forEach((target, index) => {
          if (index % 3) return;
          tl.fromTo(target, { x: between(rand, -18, 18), color: theme.accent },
            { x: 0, color: "", duration: 0.24, ease: "power2.out" },
            at + index * 0.02);
        });
        return;
      }
      case "none":
        return;
      default:
        tl.from(el, { opacity: 0, y: 24, duration: d, ease: "power3.out" }, at);
    }
  }

  /** The frame's whole copy block: kicker, heading, subheading, rule. */
  function headingFor(tl, spec) {
    const T = spec.seconds;
    const d = clamp(T * 0.14, 0.5, 1.15);
    const kicker = document.querySelector(".kicker");
    const title = document.querySelector(".title");
    const subtitle = document.querySelector(".subtitle");
    const rule = document.querySelector(".rule");
    const badge = document.querySelector(".badge");

    if (badge) tl.from(badge, { opacity: 0, scale: 0.4, duration: 0.45, ease: "back.out(2)" }, 0);
    if (kicker) {
      tl.from(kicker, {
        opacity: 0, x: -26, letterSpacing: "0.6em",
        duration: d * 0.7, ease: "power3.out",
      }, 0);
    }
    textIn(tl, title, spec.title, kicker ? d * 0.18 : 0, d, spec);
    // The subheading follows the heading in rather than landing with it: two
    // lines of type arriving together read as one block and lose the beat.
    textIn(tl, subtitle, spec.subtitle, d * 0.45, d * 0.85, spec);
    if (rule) {
      tl.from(rule, {
        scaleX: 0, transformOrigin: "left center",
        duration: d * 0.7, ease: "power3.out",
      }, d * 0.6);
    }
  }

  function chromeFor(tl, spec) {
    const foot = document.querySelector(".foot");
    const progress = document.querySelector(".progress");
    if (foot) tl.from(foot, { opacity: 0, y: 14, duration: 0.5, ease: "power2.out" }, 0.28);
    if (progress && spec.progress) {
      // The bar creeps from the last frame's share to this one's over the
      // whole clip, so it moves the way the narration does.
      tl.fromTo(progress,
        { width: `${spec.progress.from * 100}%` },
        { width: `${spec.progress.to * 100}%`, duration: spec.seconds, ease: "none" }, 0);
    }
  }

  // ------------------------------------------------------------------------
  // the stage
  // ------------------------------------------------------------------------

  const stageEl = () => document.querySelector(".stage");

  /** The things on the stage that should move as one. A doodle and a stick
   * scene wrap each item in g.item; an `svg` illustration is a flat pile of
   * parts, and staggering those parts is exactly the effect we want. */
  function svgUnits() {
    const svg = document.querySelector(".stage svg.scene, .stage > svg");
    if (!svg) return { svg: null, units: [] };
    const items = Array.from(svg.querySelectorAll(":scope > g.item"));
    if (items.length) return { svg, units: items };
    const loose = Array.from(svg.children).filter(
      (node) => node.tagName.toLowerCase() !== "defs"
    );
    return { svg, units: loose };
  }

  /** Every stroked shape inside a unit, for a draw-on. */
  function strokesOf(unit) {
    const shapes = "path,line,polyline,polygon,circle,ellipse,rect";
    const all = unit.matches && unit.matches(shapes)
      ? [unit]
      : Array.from(unit.querySelectorAll(shapes));
    return all.filter((node) => {
      const stroke = node.getAttribute("stroke") || getComputedStyle(node).stroke;
      return stroke && stroke !== "none" && stroke !== "rgba(0, 0, 0, 0)";
    });
  }

  const fillsOf = (unit) =>
    Array.from(unit.querySelectorAll("foreignObject,text,image")).concat(
      unit.tagName && unit.tagName.toLowerCase() === "foreignobject" ? [unit] : []
    );

  /** A hand-drawn sketch inking itself in, stroke by stroke. Falls back to a
   * fade when DrawSVG is not loaded, so the frame is never blank. */
  function drawOn(tl, units, at, span, spec) {
    const draw = Boolean(window.DrawSVGPlugin);
    const each = span / Math.max(1, units.length);
    units.forEach((unit, index) => {
      const start = at + index * each;
      const strokes = draw ? strokesOf(unit) : [];
      const labels = fillsOf(unit);
      if (!strokes.length) {
        tl.from(unit, { opacity: 0, duration: each * 1.2, ease: "power2.out" }, start);
        return;
      }
      tl.fromTo(strokes, { drawSVG: "0% 0%" },
        { drawSVG: "0% 100%", duration: each * 1.4, ease: "power1.inOut" }, start);
      // Fills and labels are not drawn - they appear once their outline is
      // most of the way round, which is how a sketch actually fills in.
      const painted = Array.from(unit.querySelectorAll("[fill]")).filter(
        (node) => {
          const fill = node.getAttribute("fill");
          return fill && fill !== "none" && strokes.indexOf(node) < 0;
        }
      );
      if (painted.length) {
        tl.from(painted, { opacity: 0, duration: each * 0.8, ease: "power1.out" },
          start + each * 0.75);
      }
      if (labels.length) {
        tl.from(labels, { opacity: 0, y: 10, duration: each * 0.8, ease: "power2.out" },
          start + each * 0.9);
      }
    });
  }

  /** The shared entrance vocabulary, applied to any list of elements. */
  function arrive(tl, targets, style, at, span, spec, geom) {
    if (!targets.length || style === "none") return;
    const rand = rngFor(spec.seed || "", "stage");
    const each = Math.min(0.24, span / Math.max(1, targets.length + 1));
    // The span is how long the whole arrival takes; one element must not
    // stretch its own move across all of it. A picture fading up over two
    // seconds does not read as an entrance, it reads as a slow connection.
    const d = clamp(span - each * (targets.length - 1), 0.36, 1.1);
    const stagger = each;
    const base = { duration: d, stagger };

    switch (style) {
      case "fade":
        tl.from(targets, { ...base, opacity: 0, ease: "power2.out" }, at);
        break;
      case "rise":
        tl.from(targets, { ...base, opacity: 0, y: geom.h * 0.06, ease: "power3.out" }, at);
        break;
      case "cascade":
        tl.from(targets, {
          ...base, opacity: 0, x: -geom.w * 0.08, y: geom.h * 0.02,
          ease: "power3.out",
        }, at);
        break;
      case "pop":
        tl.from(targets, {
          ...base, opacity: 0, scale: 0.4, transformOrigin: "50% 50%",
          ease: "back.out(2)",
        }, at);
        break;
      case "stack":
        tl.from(targets, {
          ...base, opacity: 0, y: geom.h * 0.12, scale: 0.92,
          transformOrigin: "50% 100%", ease: "back.out(1.4)",
        }, at);
        break;
      case "zoom":
        tl.from(targets, {
          ...base, opacity: 0, scale: 1.3, transformOrigin: "50% 50%",
          ease: "power3.out",
        }, at);
        break;
      case "slide":
        targets.forEach((target, index) => {
          tl.from(target, {
            opacity: 0, x: (index % 2 ? 1 : -1) * geom.w * 0.16, duration: d,
            ease: "power3.out",
          }, at + index * stagger);
        });
        break;
      case "flip":
        tl.from(targets, {
          ...base, opacity: 0, rotationY: -78, transformPerspective: 1400,
          transformOrigin: "50% 50%", ease: "power3.out",
        }, at);
        break;
      case "swing":
        tl.from(targets, {
          ...base, opacity: 0, rotation: -9, y: -geom.h * 0.05,
          transformOrigin: "50% 0%", ease: "elastic.out(1, 0.7)",
        }, at);
        break;
      case "mask":
        tl.from(targets, {
          ...base, opacity: 0, clipPath: "inset(0% 0% 100% 0%)", ease: "power3.out",
        }, at);
        break;
      case "wipe":
        tl.from(targets, {
          ...base, clipPath: "inset(0% 100% 0% 0%)", ease: "power3.inOut",
        }, at);
        break;
      case "scatter-in":
        targets.forEach((target, index) => {
          const angle = between(rand, 0, Math.PI * 2);
          const reach = between(rand, 0.25, 0.55);
          tl.from(target, {
            opacity: 0, x: Math.cos(angle) * geom.w * reach,
            y: Math.sin(angle) * geom.h * reach,
            rotation: between(rand, -40, 40), scale: 0.7,
            duration: d, ease: "power3.out",
          }, at + index * stagger);
        });
        break;
      case "reveal":
        tl.from(targets, {
          ...base, opacity: 0, clipPath: "inset(0% 0% 0% 100%)", ease: "power3.out",
        }, at);
        break;
      default:
        tl.from(targets, { ...base, opacity: 0, y: geom.h * 0.05, ease: "power3.out" }, at);
    }
  }

  /** A sketch, a stick scene or an illustration arriving. */
  function svgStage(tl, spec, at, span, geom) {
    const { svg, units } = svgUnits();
    if (!svg || !units.length) return [];
    const style = spec.stage;
    if (style === "draw-on" || style === "sketch") {
      drawOn(tl, units, at, span * 0.92, spec);
      if (style === "sketch") {
        tl.from(svg, { scale: 0.97, opacity: 0.6, duration: span * 0.4, ease: "power2.out" }, at);
      }
      return units;
    }
    arrive(tl, units, style, at, span, spec, geom);
    return units;
  }

  /** A quote card and its numbered points. The points are the frame's rhythm,
   * so they get the stagger and the quote leads them in. */
  function cardStage(tl, spec, at, span, geom) {
    const quote = document.querySelector(".card .quote");
    const points = list(".card .point");
    const badges = list(".card .point .n");
    if (quote) {
      const split = splitInto(quote, "lines");
      const lines = maskLines(split);
      const targets = lines.length ? lines : [quote];
      tl.from(targets, {
        yPercent: lines.length ? MASK_FROM : 0, opacity: lines.length ? 1 : 0,
        duration: Math.min(0.9, span * 0.6), ease: "power4.out",
        stagger: Math.min(0.12, (span * 0.3) / Math.max(1, targets.length)),
      }, at);
    }
    const pointsAt = at + (quote ? Math.min(0.45, span * 0.3) : 0);
    const pointsSpan = Math.max(0.4, span - (pointsAt - at));
    arrive(tl, points, spec.stage, pointsAt, pointsSpan, spec, geom);
    // The number is the one piece of a point that can move on its own without
    // fighting the panel's entrance, so it lands a beat late and with spin.
    badges.forEach((badge, index) => {
      tl.from(badge, {
        opacity: 0, scale: 0.2, rotation: -90, transformOrigin: "50% 50%",
        duration: 0.45, ease: "back.out(2.6)",
      }, pointsAt + index * Math.min(0.24, pointsSpan / Math.max(1, badges.length + 1)) + 0.12);
    });
    return points.concat(quote ? [quote] : []);
  }

  const nodeKey = (el) => {
    const match = /^flowchart-(.+?)-\d+$/.exec(el.id || "");
    return match ? match[1] : null;
  };

  /** A mermaid diagram assembling itself: boxes land, then the arrows between
   * them ink in from the box each one leaves. */
  function mermaidStage(tl, spec, at, span, geom) {
    const svg = document.querySelector(".mermaid-slot svg");
    if (!svg) return [];
    const nodes = list(
      ".node, .nodes > g, .statediagram-state, .actor, .classGroup, .er.entityBox," +
      " .cluster, .pieCircle, .taskText", svg
    ).filter((node, index, all) => !all.some((other) => other !== node && other.contains(node)));
    const edges = list(
      ".edgePath path, path.flowchart-link, .messageLine0, .messageLine1," +
      " .relation, .transition, .edge-pattern-solid, .link", svg
    );
    const labels = list(".edgeLabel, .messageText, .noteText, .titleText", svg);
    if (!nodes.length && !edges.length) {
      tl.from(svg, { opacity: 0, scale: 0.94, duration: span, ease: "power3.out" }, at);
      return [svg];
    }

    const style = spec.stage;
    const nodeSpan = edges.length ? span * 0.6 : span;
    const nodeEach = Math.min(0.26, nodeSpan / Math.max(1, nodes.length + 1));
    if (style === "flow" || style === "auto") {
      tl.from(nodes, {
        opacity: 0, scale: 0.55, transformOrigin: "50% 50%", duration: 0.5,
        ease: "back.out(1.9)", stagger: nodeEach,
      }, at);
    } else {
      arrive(tl, nodes, style, at, nodeSpan, spec, geom);
    }

    // When an arrow says which box it leaves - mermaid writes that on the path
    // as LS-<id> - it is drawn as soon as that box is there, so the diagram
    // grows the way a reader follows it. Otherwise arrows are spread evenly.
    const arrival = new Map();
    nodes.forEach((node, index) => {
      const key = nodeKey(node);
      if (key) arrival.set(key, at + index * nodeEach + 0.3);
    });
    const edgeEach = Math.min(0.3, (span * 0.5) / Math.max(1, edges.length));
    const draw = Boolean(window.DrawSVGPlugin);
    edges.forEach((edge, index) => {
      const source = (edge.getAttribute("class") || "")
        .split(/\s+/).find((name) => name.startsWith("LS-"));
      const key = source ? source.slice(3) : null;
      const start = (key && arrival.has(key))
        ? arrival.get(key)
        : at + nodeSpan * 0.45 + index * edgeEach;
      const d = Math.max(0.3, edgeEach * 2.2);
      if (!draw) {
        tl.from(edge, { opacity: 0, duration: d, ease: "power2.out" }, start);
        return;
      }
      // An arrowhead is painted where the path ends, not where the ink has
      // reached, so it would otherwise sit alone in empty space while the line
      // crawls towards it. It comes off straight away rather than on the
      // timeline - a tween that has not been reached yet has not run, and the
      // very first frame of the clip is exactly where the orphan shows - and
      // goes back on when the ink arrives.
      const marker = edge.getAttribute("marker-end");
      if (marker) {
        g.set(edge, { attr: { "marker-end": "none" } });
        tl.set(edge, { attr: { "marker-end": marker } }, start + d);
      }
      tl.fromTo(edge, { drawSVG: "0% 0%" },
        { drawSVG: "0% 100%", duration: d, ease: "power1.inOut" }, start);
    });
    if (labels.length) {
      tl.from(labels, {
        opacity: 0, scale: 0.7, transformOrigin: "50% 50%", duration: 0.38,
        ease: "power2.out", stagger: Math.min(0.14, (span * 0.3) / labels.length),
      }, at + span * 0.55);
    }
    return nodes;
  }

  /** Photographs and generated images: the card arrives, then the picture
   * inside it keeps moving for the whole beat. The card's own transform is
   * written by render.mjs's measured fit pass in CSS variables, so nothing
   * here ever touches it - the slot around it takes the entrance instead. */
  function imageStage(tl, spec, at, span, geom) {
    const slots = list(".inspired-slot");
    const plate = document.querySelector(".motion-image");
    const backdrop = document.querySelector(".inspired-backdrop");
    const pictures = list(".inspired-image img").concat(plate ? [plate] : []);
    const rand = rngFor(spec.seed || "", "images");
    const T = spec.seconds;
    const holders = slots.length ? slots : (plate ? [plate.parentElement || plate] : []);

    if (backdrop) {
      tl.from(backdrop, { opacity: 0, scale: 1.06, duration: Math.min(1.2, T * 0.4), ease: "power2.out" }, 0);
    }
    if (holders.length && spec.stage !== "none") {
      const style = spec.stage === "ken-burns" || spec.stage === "parallax" || spec.stage === "auto"
        ? "reveal"
        : spec.stage;
      arrive(tl, holders, style, at, span, spec, geom);
    }

    // The slow push is what keeps a still photograph alive for four seconds,
    // and it belongs on the picture rather than on the stage: a camera move
    // over the stage as well would be two motions doing one job. `push` says
    // which way, so a plan that asked for a zoom or a pan still gets it.
    // On "auto" each picture takes its own direction, so a collage of three
    // never drifts as one block.
    const push = ["in", "out", "left", "right"].includes(spec.push) ? spec.push : "auto";
    pictures.forEach((picture, index) => {
      const zoom = between(rand, 0.05, 0.1);
      const angle = between(rand, 0, Math.PI * 2);
      const drift = spec.stage === "parallax" ? between(rand, 2.4, 4.5) : between(rand, 1.2, 2.4);
      const inward = push === "in" ? true : push === "out" ? false : index % 2 === 0;
      const across = push === "left" ? -1 : push === "right" ? 1 : 0;
      const dx = across ? across * drift * 1.6 : Math.cos(angle) * drift;
      const dy = across ? 0 : Math.sin(angle) * drift;
      const sign = inward ? 1 : -1;
      tl.fromTo(picture,
        {
          scale: 1 + (inward ? 0 : zoom),
          xPercent: across ? -dx : -dx * sign,
          yPercent: across ? 0 : -dy * sign,
        },
        {
          scale: 1 + (inward ? zoom : 0),
          xPercent: across ? dx : dx * sign,
          yPercent: across ? 0 : dy * sign,
          duration: T, ease: "none",
        }, 0);
    });
    if (spec.stage === "parallax") {
      holders.forEach((holder, index) => {
        tl.fromTo(holder, { yPercent: index % 2 ? 1.6 : -1.6 },
          { yPercent: index % 2 ? -1.6 : 1.6, duration: T, ease: "none" }, 0);
      });
    }
    return holders;
  }

  /** Anything with no stage of its own still gets an arrival, so a frame type
   * added later is never simply static. */
  function genericStage(tl, spec, at, span, geom) {
    const stage = stageEl();
    if (!stage) return [];
    const units = Array.from(stage.children).filter((node) => node.className !== "fm-fx");
    const targets = units.length ? units : [stage];
    arrive(tl, targets, spec.stage, at, span, spec, geom);
    return targets;
  }

  function stageFor(tl, spec, at, span, geom) {
    switch (spec.type) {
      case "card":
        return cardStage(tl, spec, at, span, geom);
      case "mermaid":
        return mermaidStage(tl, spec, at, span, geom);
      case "stick":
      case "scene":
      case "svg":
      case "doodle":
        return svgStage(tl, spec, at, span, geom);
      case "inspired_by_images":
      case "ai_generated_images":
        return imageStage(tl, spec, at, span, geom);
      default:
        return genericStage(tl, spec, at, span, geom);
    }
  }

  // ------------------------------------------------------------------------
  // camera, life, flourish, exit
  // ------------------------------------------------------------------------

  /** The camera over the stage. Small on purpose: on a phone a 6% push reads
   * as life and a 20% push reads as a mistake. Shares its vocabulary with
   * doodle_motion.js so a still frame and an animated one move alike. */
  function cameraFor(tl, style, spec) {
    const stage = stageEl();
    if (!stage || !style || style === "none") return;
    const T = spec.seconds;
    switch (style) {
      case "zoom-in":
        tl.fromTo(stage, { scale: 1 }, { scale: 1.06, duration: T, ease: "none" }, 0);
        break;
      case "zoom-out":
        tl.fromTo(stage, { scale: 1.06 }, { scale: 1, duration: T, ease: "none" }, 0);
        break;
      case "drift-left":
        tl.fromTo(stage, { scale: 1.04, xPercent: 1.6 }, { xPercent: -1.6, duration: T, ease: "none" }, 0);
        break;
      case "drift-right":
        tl.fromTo(stage, { scale: 1.04, xPercent: -1.6 }, { xPercent: 1.6, duration: T, ease: "none" }, 0);
        break;
      case "settle":
        tl.fromTo(stage, { scale: 1.05 }, { scale: 1, duration: T, ease: "none" }, 0);
        break;
      case "pan-up":
        tl.fromTo(stage, { scale: 1.05, yPercent: 1.8 }, { yPercent: -1.8, duration: T, ease: "none" }, 0);
        break;
      case "pan-down":
        tl.fromTo(stage, { scale: 1.05, yPercent: -1.8 }, { yPercent: 1.8, duration: T, ease: "none" }, 0);
        break;
      case "orbit": {
        const proxy = { a: 0 };
        g.set(stage, { scale: 1.05 });
        tl.to(proxy, {
          a: Math.PI * 2, duration: T, ease: "none",
          onUpdate: () => g.set(stage, {
            xPercent: Math.cos(proxy.a) * 1.3, yPercent: Math.sin(proxy.a) * 1.0,
          }),
        }, 0);
        break;
      }
      case "handheld":
        if (!window.CustomWiggle) break;
        g.set(stage, { scale: 1.04 });
        tl.to(stage, { xPercent: 0.7, duration: T, ease: `wiggle({wiggles:${Math.max(2, Math.round(T / 1.7))}, type:'easeInOut'})` }, 0);
        tl.to(stage, { yPercent: 0.5, duration: T, ease: `wiggle({wiggles:${Math.max(2, Math.round(T / 2.3))}, type:'easeInOut'})` }, 0);
        break;
      case "punch-in":
        tl.fromTo(stage, { scale: 1 }, { scale: 1.08, duration: 0.45, ease: "power4.out" }, 0);
        tl.to(stage, { scale: 1.11, duration: Math.max(0.1, T - 0.45), ease: "none" }, 0.45);
        break;
      case "breathe": {
        const half = 2.2;
        tl.fromTo(stage, { scale: 1 },
          { scale: 1.03, duration: half, ease: "sine.inOut", repeat: Math.ceil(T / half) + 1, yoyo: true }, 0);
        break;
      }
      case "tilt":
        tl.fromTo(stage, { scale: 1.05, rotation: -1 }, { rotation: 1, duration: T, ease: "none" }, 0);
        break;
      default:
        break;
    }
  }

  /** Idle motion once everything has arrived, so the last two seconds of a
   * frame are not a frozen picture. Deliberately tiny. */
  function lifeFor(tl, units, style, from, spec) {
    if (!units.length || !style || style === "none") return;
    const T = spec.seconds;
    const left = T - from;
    if (left < 0.6) return;
    const rand = rngFor(spec.seed || "", "life");
    units.forEach((unit, index) => {
      const phase = rand() * 1.4;
      const cycle = between(rand, 1.7, 2.6);
      const repeat = Math.ceil(left / cycle) + 1;
      const common = { duration: cycle, repeat, yoyo: true, ease: "sine.inOut" };
      const start = from + phase;
      switch (style) {
        case "float":
          tl.to(unit, { ...common, y: `-=${between(rand, 5, 11)}` }, start);
          break;
        case "bob":
          tl.to(unit, { ...common, yPercent: `+=${between(rand, -1.4, -0.6)}` }, start);
          break;
        case "sway":
          tl.to(unit, { ...common, rotation: between(rand, 0.8, 1.9), transformOrigin: "50% 100%" }, start);
          break;
        case "breathe":
          tl.to(unit, { ...common, scale: 1 + between(rand, 0.012, 0.028), transformOrigin: "50% 50%" }, start);
          break;
        case "pulse":
          tl.to(unit, { ...common, opacity: between(rand, 0.82, 0.92) }, start);
          break;
        default:
          break;
      }
    });
  }

  /** The overlay a flourish is drawn on: above the frame, never in its flow. */
  function fxLayer() {
    let layer = document.querySelector(".fm-fx");
    if (layer) return layer;
    layer = document.createElement("div");
    layer.className = "fm-fx";
    layer.style.cssText =
      "position:absolute;inset:0;z-index:6;pointer-events:none;overflow:hidden;";
    (document.querySelector(".frame") || document.body).appendChild(layer);
    return layer;
  }

  const dot = (layer, css) => {
    const node = document.createElement("div");
    node.style.cssText = `position:absolute;${css}`;
    layer.appendChild(node);
    return node;
  };

  /** One frame-wide flourish. Each is cheap, happens once, and is drawn in the
   * theme's own colours so it can never fight the palette. */
  function accentFor(tl, style, spec) {
    if (!style || style === "none") return;
    const theme = spec.theme || {};
    const T = spec.seconds;
    const rand = rngFor(spec.seed || "", "accent");
    const layer = fxLayer();

    switch (style) {
      case "sweep": {
        const bar = dot(layer,
          "inset:-20% -40%;transform:skewX(-18deg);" +
          `background:linear-gradient(90deg, transparent 38%, ${rgba(theme.accent, 0.3)} 50%, transparent 62%);`);
        tl.fromTo(bar, { xPercent: -130 },
          { xPercent: 130, duration: Math.min(1.6, T * 0.55), ease: "power2.inOut" },
          Math.min(0.9, T * 0.3));
        tl.set(bar, { opacity: 0 }, Math.min(0.9, T * 0.3) + Math.min(1.6, T * 0.55));
        break;
      }
      case "spotlight": {
        const light = dot(layer,
          "width:120%;height:120%;left:-10%;top:-10%;" +
          `background:radial-gradient(circle at 50% 50%, ${rgba(theme.accent, 0.22)} 0%, transparent 46%);`);
        tl.fromTo(light, { xPercent: -18, yPercent: -12, scale: 0.9 },
          { xPercent: 16, yPercent: 10, scale: 1.1, duration: T, ease: "sine.inOut" }, 0);
        break;
      }
      case "sparkles": {
        const count = 16;
        for (let index = 0; index < count; index += 1) {
          const size = between(rand, 6, 15);
          const hue = index % 2 ? theme.accent : theme.primary;
          const node = dot(layer,
            `left:${between(rand, 4, 94).toFixed(2)}%;top:${between(rand, 6, 90).toFixed(2)}%;` +
            `width:${size}px;height:${size}px;border-radius:50%;` +
            `background:radial-gradient(circle, ${rgba(hue, 0.95)} 0%, ${rgba(hue, 0)} 70%);`);
          const at = between(rand, 0, Math.max(0.2, T - 0.8));
          // Hidden from the outset, not from the tween: a particle that has
          // not been reached yet is a particle nothing has touched, and it
          // would sit on the frame at full size until its moment came.
          g.set(node, { scale: 0, opacity: 0 });
          tl.to(node, { scale: 1, opacity: 1, duration: 0.3, ease: "back.out(3)" }, at);
          tl.to(node, { scale: 0.2, opacity: 0, duration: 0.5, ease: "power2.in" }, at + 0.34);
        }
        break;
      }
      case "rings": {
        for (let index = 0; index < 3; index += 1) {
          const node = dot(layer,
            "left:50%;top:52%;width:36%;aspect-ratio:1;border-radius:50%;" +
            `border:4px solid ${rgba(theme.primary, 0.5)};transform:translate(-50%,-50%);`);
          const at = Math.min(T * 0.2, 0.5) + index * 0.42;
          g.set(node, { scale: 0.2, opacity: 0 });
          tl.to(node, { opacity: 0.85, duration: 0.12, ease: "none" }, at);
          tl.to(node, { scale: 2.1, duration: Math.min(2.2, T * 0.7), ease: "power2.out" }, at);
          tl.to(node, { opacity: 0, duration: Math.min(2.1, T * 0.7) - 0.12, ease: "power2.out" },
            at + 0.12);
        }
        break;
      }
      case "confetti": {
        if (!window.Physics2DPlugin) break;
        const at = Math.min(T * 0.45, 1.4);
        for (let index = 0; index < 26; index += 1) {
          const hue = [theme.accent, theme.primary, theme.hue1 || theme.accent][index % 3];
          const node = dot(layer,
            `left:50%;top:58%;width:${between(rand, 9, 16).toFixed(1)}px;` +
            `height:${between(rand, 5, 10).toFixed(1)}px;background:${hue};border-radius:2px;`);
          g.set(node, { opacity: 0 });
          tl.set(node, { opacity: 1 }, at);
          tl.to(node, {
            duration: Math.min(1.8, T - at),
            physics2D: {
              velocity: between(rand, 380, 760), angle: between(rand, -150, -30),
              gravity: 900,
            },
            rotation: between(rand, -420, 420),
            opacity: 0, ease: "none",
          }, at);
        }
        break;
      }
      case "underline": {
        const title = document.querySelector(".title");
        if (!title) break;
        const mark = document.createElement("div");
        mark.style.cssText =
          "position:absolute;left:0;bottom:-0.12em;height:0.1em;width:100%;border-radius:999px;" +
          `background:linear-gradient(90deg, ${theme.primary}, ${theme.accent});transform-origin:left center;`;
        title.style.position = title.style.position || "relative";
        title.appendChild(mark);
        tl.fromTo(mark, { scaleX: 0 },
          { scaleX: 1, duration: Math.min(0.9, T * 0.3), ease: "power3.inOut" },
          Math.min(1.1, T * 0.35));
        break;
      }
      default:
        break;
    }
  }

  function exitFor(tl, style, units, spec, geom) {
    if (!style || style === "none" || !units.length) return;
    const T = spec.seconds;
    const d = clamp(T * 0.12, 0.3, 0.7);
    const at = Math.max(0, T - d);
    const rand = rngFor(spec.seed || "", "exit");
    const stagger = Math.min(0.05, (d * 0.4) / units.length);
    switch (style) {
      case "fade":
        tl.to(units, { opacity: 0, duration: d, ease: "power1.in" }, at);
        break;
      case "drop":
        units.forEach((unit, index) => {
          tl.to(unit, {
            y: `+=${geom.h * 0.7}`, rotation: between(rand, -25, 25),
            duration: d, ease: "power2.in",
          }, at + index * stagger);
        });
        break;
      case "shrink":
        tl.to(units, {
          scale: 0.001, opacity: 0, transformOrigin: "50% 50%",
          duration: d, ease: "back.in(1.6)", stagger,
        }, at);
        break;
      case "sweep":
        tl.to(units, { x: `+=${geom.w * 0.7}`, opacity: 0, duration: d, ease: "power2.in", stagger }, at);
        break;
      case "blur":
        tl.to(units, { opacity: 0, filter: "blur(14px)", scale: 1.08, duration: d, ease: "power1.in" }, at);
        break;
      case "scatter":
        units.forEach((unit, index) => {
          const angle = between(rand, 0, Math.PI * 2);
          const reach = between(rand, geom.w * 0.4, geom.w * 0.8);
          tl.to(unit, {
            x: `+=${Math.cos(angle) * reach}`, y: `+=${Math.sin(angle) * reach}`,
            rotation: between(rand, -90, 90), opacity: 0, duration: d, ease: "power2.in",
          }, at + index * stagger);
        });
        break;
      default:
        break;
    }
  }

  // ------------------------------------------------------------------------
  // build and seek
  // ------------------------------------------------------------------------

  /** What "auto" means for a stage, per frame type: the entrance that suits
   * what is actually on the stage. A card is a list and cascades; a sketch is
   * drawn; a photograph is revealed rather than thrown in. */
  const AUTO_STAGE = {
    card: "cascade",
    mermaid: "flow",
    stick: "pop",
    scene: "pop",
    doodle: "pop",
    svg: "draw-on",
    inspired_by_images: "reveal",
    ai_generated_images: "fade",
  };
  const AUTO_LIFE = {
    card: "none",
    mermaid: "none",
    inspired_by_images: "none",
    ai_generated_images: "none",
  };

  function build(spec) {
    if (state && state.tl) state.tl.kill();
    const stage = stageEl();
    const geom = {
      w: stage ? stage.clientWidth : window.innerWidth,
      h: stage ? stage.clientHeight : window.innerHeight,
    };
    const T = Math.max(0.2, num(spec.seconds, 4));
    const clean = {
      ...spec,
      seconds: T,
      title: oneOf(spec.title, TEXT, "rise"),
      subtitle: oneOf(spec.subtitle, TEXT, "fade"),
      stage: oneOf(spec.stage, STAGE, "auto"),
      motion: oneOf(spec.motion, MOTIONS, "none"),
      life: oneOf(spec.life, LIFE, "none"),
      accent: oneOf(spec.accent, ACCENTS, "none"),
      exit: oneOf(spec.exit, EXITS, "none"),
      theme: spec.theme || {},
    };
    if (clean.stage === "auto") clean.stage = AUTO_STAGE[clean.type] || "rise";
    if (clean.life === "auto") {
      // A list of panels and a flowchart are read, not watched, so they hold
      // still. An image already has its own slow push, and a second idle move
      // on the same element would fight the camera for its transform.
      clean.life = AUTO_LIFE[clean.type] || "float";
    }

    const tl = g.timeline({ paused: true, defaults: { lazy: false } });
    // A stage built out of parts can take its time arriving; a picture that
    // fills the frame cannot, because until it is there the frame is empty.
    const pictorial = clean.type === "inspired_by_images"
      || clean.type === "ai_generated_images";
    const at = pictorial ? Math.min(0.12, T * 0.05) : Math.min(0.4, T * 0.14);
    const span = pictorial ? clamp(T * 0.22, 0.45, 1.0) : clamp(T * 0.55, 0.7, 2.8);

    headingFor(tl, clean);
    chromeFor(tl, clean);
    cameraFor(tl, clean.motion, clean);
    const units = stageFor(tl, clean, at, span, geom) || [];
    accentFor(tl, clean.accent, clean);
    lifeFor(tl, units, clean.life, at + span, clean);
    exitFor(tl, clean.exit, units, clean, geom);

    state = { tl, spec: clean };
    tl.seek(0, false);
    return {
      duration: tl.duration(),
      units: units.length,
      tweens: tl.getChildren(true, true, false).length,
      resolved: {
        title: clean.title, subtitle: clean.subtitle, stage: clean.stage,
        motion: clean.motion, life: clean.life, accent: clean.accent, exit: clean.exit,
      },
    };
  }

  function seek(time) {
    if (!state) throw new Error("build() first");
    state.tl.seek(Math.max(0, time), false);
    return true;
  }

  /* The text vocabulary is the one piece another renderer needs whole:
   * render_overlay.mjs animates captions over footage with exactly these
   * entrances, so a caption on a talking head and a heading on a card are
   * the same move rather than two that have to be kept in step. */
  window.__frameMotion = {
    build, seek, vocab: VOCAB, version: 1,
    helpers: { textIn, clamp, num, rngFor, between, rgba, splitInto },
  };
})();
