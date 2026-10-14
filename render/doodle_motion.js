/**
 * Motion for an animated doodle scene, built on GSAP and run in the render
 * page. render_animated.mjs loads gsap and its plugins, then this file, then
 * calls `window.__doodleMotion.build(spec)` once per scene and
 * `window.__doodleMotion.seek(t)` once per captured video frame.
 *
 * Nothing here reads a clock. The whole scene is one paused GSAP timeline and
 * every screenshot is `seek(t)` on it, so a frame is a pure function of its
 * time and a re-render matches the last one stroke for stroke. Anything that
 * needs chance - a scatter direction, a confetti burst, a phase offset - takes
 * it from a PRNG seeded from the scene, never from Math.random.
 *
 * The spec is plain data (see render_animated.mjs's motionSpec):
 *   seconds        length of the scene
 *   entrance       {style, stagger, seconds}
 *   motion         camera move over #stage
 *   life           idle motion after an item has arrived ("auto" picks by kind)
 *   titleAnimation how the deck's title block arrives
 *   exit           how the sketch leaves in the last beat, or "none"
 *   ambient        a particle weather that runs the whole scene, or "none"
 *   beats          [{at, item, effect, x, y, color, seconds}]
 *   items          [{kind, life, travel, morph, counter}] one per doodle item
 *   theme          the palette, for particles and highlights
 *   seed           string, for the PRNG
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
    ].filter(Boolean)
  );
  // A lazy tween records its start values on the next ticker tick, which is
  // after the screenshot has been taken. Everything here renders eagerly.
  g.defaults({ lazy: false, overwrite: false });
  g.ticker.lagSmoothing(0);

  const SVG_NS = "http://www.w3.org/2000/svg";
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const num = (v, fallback) => (Number.isFinite(Number(v)) ? Number(v) : fallback);

  /* Same PRNG the pen uses in render.mjs, so a seed means the same thing to
   * the wobble of a line and to the direction a scatter comes from. */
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
  const pick = (rand, list) => list[Math.floor(rand() * list.length) % list.length];

  let state = null;

  // ------------------------------------------------------------------------
  // the stage
  // ------------------------------------------------------------------------

  function stageGeometry() {
    const svg = document.querySelector("#stage svg.scene, #stage > svg");
    const box = svg && svg.viewBox && svg.viewBox.baseVal;
    return {
      svg,
      w: box && box.width ? box.width : 1000,
      h: box && box.height ? box.height : 1000,
    };
  }

  /** An overlay SVG over the scene, in the scene's own coordinate space, for
   * particles and highlight rings. It sits inside #stage so the camera move
   * carries it with the drawing. */
  function fxLayer(geom) {
    let fx = document.querySelector("#stage svg.fx");
    if (fx) return fx;
    fx = document.createElementNS(SVG_NS, "svg");
    fx.setAttribute("class", "fx");
    fx.setAttribute("viewBox", `0 0 ${geom.w} ${geom.h}`);
    fx.setAttribute("preserveAspectRatio", "xMidYMid meet");
    fx.style.cssText =
      "position:absolute;left:0;top:0;width:100%;height:100%;overflow:visible;pointer-events:none;";
    const stage = document.getElementById("stage");
    stage.style.position = stage.style.position || "relative";
    stage.appendChild(fx);
    return fx;
  }

  /** The items on stage, each wrapped so two animators never fight over one
   * transform: the outer .item takes the entrance, beats and exit; the inner
   * .body takes life, travel and morph. */
  function collectItems() {
    return Array.from(document.querySelectorAll("#stage svg.scene > g.item, #stage > svg > g.item")).map(
      (item) => {
        let body = item.querySelector(":scope > g.body");
        if (!body) {
          body = document.createElementNS(SVG_NS, "g");
          body.setAttribute("class", "body");
          while (item.firstChild) body.appendChild(item.firstChild);
          item.appendChild(body);
        }
        g.set([item, body], { transformOrigin: "50% 50%" });
        return { item, body };
      }
    );
  }

  /* The drawn paths inside an item, in pen order. Clip geometry in <defs> is
   * never inked, and a "glow" halo is scenery around the item, not the item. */
  const strokePaths = (root) =>
    Array.from(root.querySelectorAll("path")).filter((p) => !p.closest("defs") && !p.closest("g.glow"));

  /** An item's box in scene units. A text item is a wide foreignObject with
   * a short line of type in it, so its box is the type's, measured on screen
   * and mapped back through the SVG's own matrix. */
  const boxOf = (element, geom) => {
    const fallback = { cx: geom.w / 2, cy: geom.h / 2, w: 120, h: 120 };
    const typed = element.querySelector("foreignObject > div");
    if (typed && !element.querySelector("path")) {
      const svg = element.ownerSVGElement;
      const matrix = svg && svg.getScreenCTM();
      if (matrix) {
        const rect = typed.getBoundingClientRect();
        const inverse = matrix.inverse();
        const a = new DOMPoint(rect.left, rect.top).matrixTransform(inverse);
        const b = new DOMPoint(rect.right, rect.bottom).matrixTransform(inverse);
        return { cx: (a.x + b.x) / 2, cy: (a.y + b.y) / 2, w: Math.abs(b.x - a.x), h: Math.abs(b.y - a.y) };
      }
    }
    // The union of what is actually inked. A hatch fill is straight rules
    // clipped to the outline, and a group's own getBBox counts the rules
    // unclipped; a glow's rays sit well outside the thing they light.
    // A prop is drawn in its own translate/rotate/scale group, so each
    // shape's box is carried up into the item's space through the matrices
    // between them before the union is taken.
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    const drawn = Array.from(element.querySelectorAll("path, circle, ellipse, rect, line, polyline, polygon, text"))
      .filter((el) => !el.closest("defs") && !el.closest("g.glow") && !el.closest("[clip-path]"));
    const toItem = element.getScreenCTM();
    for (const el of drawn) {
      try {
        const box = el.getBBox();
        if (!box.width && !box.height) continue;
        const own = el.getScreenCTM();
        if (!toItem || !own) continue;
        const matrix = toItem.inverse().multiply(own);
        for (const [px, py] of [[box.x, box.y], [box.x + box.width, box.y], [box.x, box.y + box.height], [box.x + box.width, box.y + box.height]]) {
          const point = new DOMPoint(px, py).matrixTransform(matrix);
          x1 = Math.min(x1, point.x);
          y1 = Math.min(y1, point.y);
          x2 = Math.max(x2, point.x);
          y2 = Math.max(y2, point.y);
        }
      } catch (error) {
        /* not renderable */
      }
    }
    if (x2 > x1 && y2 > y1) return { cx: (x1 + x2) / 2, cy: (y1 + y2) / 2, w: x2 - x1, h: y2 - y1 };
    try {
      const box = element.getBBox();
      if (box.width || box.height) {
        return { cx: box.x + box.width / 2, cy: box.y + box.height / 2, w: box.width, h: box.height };
      }
    } catch (error) {
      /* an empty group has no box */
    }
    return fallback;
  };
  const centreOf = (element, geom) => {
    const box = boxOf(element, geom);
    return [box.cx, box.cy];
  };

  // ------------------------------------------------------------------------
  // entrances
  // ------------------------------------------------------------------------

  /** Ink an item stroke by stroke, in the order the pen drew it, over
   * `seconds`. Each stroke gets time in proportion to its length; a wash
   * cannot be drawn stroke-first so it fades in behind its outline. */
  function drawOn(tl, item, start, seconds) {
    const paths = strokePaths(item);
    const measured = paths.map((p) => {
      const fill = p.getAttribute("fill");
      const filled = Boolean(fill) && fill !== "none";
      let length = 0;
      if (!filled) {
        try {
          length = p.getTotalLength();
        } catch (error) {
          length = 0;
        }
      }
      return { p, filled, length };
    });
    const total = measured.reduce((sum, m) => sum + m.length, 0) || 1;
    let at = start;
    for (const m of measured) {
      if (m.filled) {
        tl.fromTo(m.p, { opacity: 0 }, { opacity: 1, duration: Math.max(0.05, seconds * 0.3), ease: "none" }, at);
      } else if (m.length && window.DrawSVGPlugin) {
        const share = Math.max(0.03, seconds * (m.length / total));
        tl.fromTo(m.p, { drawSVG: "0%" }, { drawSVG: "100%", duration: share, ease: "none" }, at);
        at += share;
      }
    }
    // Labels and text are typed, not drawn, and a glow is lit rather than
    // inked: both appear once the ink is down.
    const typed = Array.from(item.querySelectorAll("text, foreignObject, g.glow"));
    if (typed.length) {
      tl.fromTo(typed, { opacity: 0 }, { opacity: 1, duration: 0.25, ease: "none" }, Math.max(start, at - 0.1));
    }
  }

  function entranceFor(tl, entry, index, spec, rand, geom) {
    const { item } = entry;
    const { style, stagger, seconds } = spec.entrance;
    const start = index * stagger;
    const d = Math.max(0.05, seconds);
    const from = (vars, ease = "power2.out", dur = d) =>
      tl.from(item, { ...vars, duration: dur, ease }, start);
    switch (style) {
      case "draw-on":
        drawOn(tl, item, start, d);
        break;
      case "rise":
        from({ opacity: 0, y: 70 }, "power3.out");
        break;
      case "fade":
        from({ opacity: 0 }, "power1.inOut");
        break;
      case "sweep":
        from({ opacity: 0, x: -90 }, "power3.out");
        break;
      case "grow":
        from({ scale: 0.001 }, "power3.out");
        from({ opacity: 0 }, "power1.out", d * 0.5);
        break;
      case "bounce":
        from({ scale: 0.001 }, "back.out(2.2)");
        from({ opacity: 0 }, "power1.out", d * 0.4);
        break;
      case "elastic":
        from({ scale: 0.001 }, "elastic.out(1, 0.5)", d);
        from({ opacity: 0 }, "power1.out", Math.min(0.3, d * 0.3));
        break;
      case "spin-in":
        from({ rotation: -140, scale: 0.2 }, "back.out(1.6)");
        from({ opacity: 0 }, "power1.out", d * 0.5);
        break;
      case "flip":
        from({ scaleY: 0.02, skewX: 28 }, "back.out(1.7)");
        from({ opacity: 0 }, "power1.out", d * 0.35);
        break;
      case "drop":
        from({ y: -geom.h * 0.55 }, "bounce.out");
        from({ opacity: 0 }, "power1.out", d * 0.2);
        tl.from(item, { rotation: between(rand, -7, 7), duration: d, ease: "elastic.out(1, 0.4)" }, start);
        break;
      case "scatter": {
        const angle = between(rand, 0, Math.PI * 2);
        const reach = between(rand, geom.w * 0.55, geom.w * 0.9);
        from(
          { x: Math.cos(angle) * reach, y: Math.sin(angle) * reach, rotation: between(rand, -110, 110), scale: 0.6 },
          "power3.out"
        );
        from({ opacity: 0 }, "power1.out", d * 0.35);
        break;
      }
      case "blur-in":
        from({ opacity: 0, scale: 1.12, filter: "blur(18px)" }, "power2.out");
        break;
      case "wipe":
        from({ clipPath: "inset(0% 100% 0% 0%)" }, "power2.inOut");
        break;
      case "pop-in":
      default:
        from({ opacity: 0, y: 22, scale: 0.92 }, "power2.out");
        break;
    }
    return start + d;
  }

  // ------------------------------------------------------------------------
  // life: what an item does once it has arrived
  // ------------------------------------------------------------------------

  const AUTO_LIFE = {
    figure: "breathe", face: "sway", prop: "float", shape: "breathe", bubble: "sway",
    arrow: "nudge", burst: "pulse", ground: "none", text: "none", path: "none",
    // A character breathes and sways at its joints (character_motion.js); a
    // whole-body float on top of that reads as a ghost.
    character: "none",
  };

  function lifeFor(tl, entry, meta, start, spec, rand) {
    let style = meta.life || (meta.kind === "character" ? "auto" : spec.life) || "auto";
    if (style === "auto") style = AUTO_LIFE[meta.kind] || "float";
    if (style === "none" || meta.travel) return;
    const { body } = entry;
    const remaining = spec.seconds - start;
    if (remaining <= 0.3) return;
    // Every item breathes at its own pace and from its own phase, or the
    // whole sketch would heave in unison like a wallpaper.
    const rate = between(rand, 0.8, 1.25);
    const loop = (vars, period) => {
      const half = (period * rate) / 2;
      const repeat = Math.ceil(remaining / half) + 1;
      tl.fromTo(body, vars.from, { ...vars.to, duration: half, ease: "sine.inOut", repeat, yoyo: true }, start);
    };
    switch (style) {
      case "float":
        loop({ from: { y: 0 }, to: { y: -12 } }, 2.6);
        break;
      case "sway":
        loop({ from: { rotation: -2.5 }, to: { rotation: 2.5 } }, 3.0);
        break;
      case "breathe":
        loop({ from: { scale: 1 }, to: { scale: 1.035 } }, 2.4);
        break;
      case "pulse":
        loop({ from: { scale: 0.97 }, to: { scale: 1.06 } }, 1.2);
        break;
      case "bob":
        loop({ from: { y: 0 }, to: { y: -22 } }, 0.9);
        break;
      case "nudge":
        loop({ from: { x: -6 }, to: { x: 6 } }, 1.4);
        break;
      case "hover":
        loop({ from: { y: 0 }, to: { y: -14 } }, 2.4);
        loop({ from: { rotation: -1.5 }, to: { rotation: 1.5 } }, 3.4);
        break;
      case "wiggle": {
        if (!window.CustomWiggle) break;
        const period = 2.2 * rate;
        const repeat = Math.ceil(remaining / period);
        tl.to(body, { rotation: 4, duration: period, ease: "wiggle({wiggles:6, type:'easeInOut'})", repeat }, start);
        break;
      }
      case "spin": {
        const period = 8 * rate;
        const repeat = Math.ceil(remaining / period);
        tl.to(body, { rotation: 360, duration: period, ease: "none", repeat }, start);
        break;
      }
      default:
        break;
    }
  }

  // ------------------------------------------------------------------------
  // travel, morph and counters: the per-item extras
  // ------------------------------------------------------------------------

  /** Move an item along a `path` or `arrow` item's main stroke. */
  function travelFor(tl, entry, meta, entries, spec, arrived) {
    const travel = meta.travel;
    if (!travel || !window.MotionPathPlugin) return;
    const guide = entries[travel.along];
    if (!guide) return;
    const path = strokePaths(guide.item).find((p) => p.getAttribute("fill") === "none");
    if (!path) return;
    const T = spec.seconds;
    // MotionPath measures where the body is when it starts, so it must not
    // start while the entrance is still scaling the item around it.
    const from = Math.min(Math.max(arrived, clamp(num(travel.from, 0.2), 0, 1) * T), Math.max(0, T - 0.5));
    const to = Math.min(T, Math.max(from + 0.2, clamp(num(travel.to, 0.9), 0, 1) * T));
    tl.to(
      entry.body,
      {
        duration: to - from,
        ease: travel.ease || "power1.inOut",
        motionPath: {
          path,
          align: path,
          alignOrigin: [0.5, 0.5],
          autoRotate: Boolean(travel.rotate),
          start: 0,
          end: travel.back ? 0 : 1,
        },
      },
      from
    );
    if (travel.back) {
      // Out and back: the second half retraces the stroke.
      tl.to(entry.body, {
        duration: to - from, ease: travel.ease || "power1.inOut",
        motionPath: { path, align: path, alignOrigin: [0.5, 0.5], autoRotate: Boolean(travel.rotate), start: 1, end: 0 },
      }, to);
    }
  }

  /** Morph a shape's strokes into another shape's, pairwise. The renderer
   * supplied the target's path data, drawn with the same pen and seed. */
  function morphFor(tl, entry, meta, spec, arrived) {
    const morph = meta.morph;
    if (!morph || !window.MorphSVGPlugin || !Array.isArray(morph.strokes)) return;
    const T = spec.seconds;
    const at = Math.min(Math.max(arrived, clamp(num(morph.at, 0.5), 0, 1) * T), Math.max(0, T - 0.3));
    const d = clamp(num(morph.seconds, 0.7), 0.15, Math.max(0.15, T - at));
    const paths = strokePaths(entry.body);
    const strokes = paths.filter((p) => p.getAttribute("fill") === "none");
    const fills = paths.filter((p) => p.getAttribute("fill") !== "none");
    const pair = (sources, targets) => {
      const n = Math.min(sources.length, targets.length);
      for (let i = 0; i < n; i += 1) {
        tl.to(sources[i], { morphSVG: targets[i], duration: d, ease: "power2.inOut" }, at);
      }
      for (let i = n; i < sources.length; i += 1) {
        tl.to(sources[i], { opacity: 0, duration: d * 0.5, ease: "none" }, at);
      }
      for (let i = n; i < targets.length; i += 1) {
        const template = sources[sources.length - 1];
        if (!template) break;
        const extra = template.cloneNode(false);
        extra.setAttribute("d", targets[i]);
        extra.style.opacity = "0";
        template.parentNode.appendChild(extra);
        tl.to(extra, { opacity: 1, duration: d * 0.5, ease: "none" }, at + d * 0.5);
      }
    };
    pair(strokes, morph.strokes);
    pair(fills, morph.fills || []);
    // A hatch fill is a clip on straight lines; it cannot follow a morph, so
    // it steps aside for the new outline.
    const clipped = Array.from(entry.body.querySelectorAll("[clip-path]"));
    if (clipped.length) tl.to(clipped, { opacity: 0, duration: d * 0.4, ease: "none" }, at);
  }

  /** Count a text item's number up (or down) on screen. */
  function counterFor(tl, entry, meta, spec, arrived) {
    const counter = meta.counter;
    if (!counter) return;
    const label = entry.body.querySelector("foreignObject div, text");
    if (!label) return;
    const T = spec.seconds;
    const at = Math.min(Math.max(arrived, clamp(num(counter.at, 0.15), 0, 1) * T), Math.max(0, T - 0.4));
    const d = clamp(num(counter.seconds, Math.min(2.2, T * 0.35)), 0.2, Math.max(0.2, T - at));
    const decimals = clamp(Math.round(num(counter.decimals, 0)), 0, 3);
    const lang = document.documentElement.lang || "en";
    let format;
    try {
      format = new Intl.NumberFormat(lang === "hi" ? "en-IN" : lang, {
        minimumFractionDigits: decimals, maximumFractionDigits: decimals,
      });
    } catch (error) {
      format = { format: (v) => v.toFixed(decimals) };
    }
    const proxy = { value: num(counter.from, 0) };
    const prefix = counter.prefix || "";
    const suffix = counter.suffix || "";
    const render = () => {
      label.textContent = `${prefix}${format.format(proxy.value)}${suffix}`;
    };
    render();
    tl.to(proxy, { value: num(counter.to, 100), duration: d, ease: counter.ease || "power2.out", onUpdate: render }, at);
  }

  // ------------------------------------------------------------------------
  // beats: timed emphasis on one item, or on the whole frame
  // ------------------------------------------------------------------------

  const PARTICLE_KINDS = new Set(["confetti", "sparks", "stars", "hearts", "bubbles", "coins"]);

  function ringAround(fx, entry, geom, color, width) {
    const box = boxOf(entry.body, geom);
    const radius = Math.max(box.w, box.h) / 2 + 24;
    const ring = document.createElementNS(SVG_NS, "circle");
    ring.setAttribute("cx", box.cx);
    ring.setAttribute("cy", box.cy);
    ring.setAttribute("r", radius);
    ring.setAttribute("fill", "none");
    ring.setAttribute("stroke", color);
    ring.setAttribute("stroke-width", width);
    ring.style.opacity = "0";
    fx.appendChild(ring);
    g.set(ring, { transformOrigin: "50% 50%" });
    return ring;
  }

  function beatFor(tl, beat, entries, spec, fx, geom, rand) {
    const T = spec.seconds;
    const at = num(beat.at, 0.5) > 1 ? num(beat.at, 0) : clamp(num(beat.at, 0.5), 0, 1) * T;
    const d = clamp(num(beat.seconds, 0.6), 0.1, 4);
    const entry = entries[beat.item];
    const color = colorOf(beat.color, spec.theme);
    const stage = document.getElementById("stage");

    if (PARTICLE_KINDS.has(beat.effect)) {
      let x = num(beat.x, NaN) * geom.w;
      let y = num(beat.y, NaN) * geom.h;
      if (!Number.isFinite(x) || !Number.isFinite(y)) {
        [x, y] = entry ? centreOf(entry.body, geom) : [geom.w / 2, geom.h / 2];
      }
      burst(tl, fx, beat.effect, x, y, at, spec, rand, {
        count: beat.count, color: beat.color, seconds: beat.seconds,
      });
      return;
    }

    switch (beat.effect) {
      case "flash": {
        const veil = document.createElement("div");
        veil.style.cssText =
          `position:absolute;inset:0;z-index:9;pointer-events:none;background:${color};opacity:0;`;
        document.querySelector(".frame").appendChild(veil);
        tl.fromTo(veil, { opacity: 0 }, { opacity: 0.55, duration: 0.08, ease: "none" }, at);
        tl.to(veil, { opacity: 0, duration: d * 0.8, ease: "power2.out" }, at + 0.08);
        return;
      }
      case "quake":
        if (window.CustomWiggle) {
          tl.to(stage, { x: 14, duration: d, ease: "wiggle({wiggles:8, type:'easeOut'})" }, at);
          tl.to(stage, { y: 9, duration: d, ease: "wiggle({wiggles:6, type:'easeOut'})" }, at);
        }
        return;
      case "zoom-punch":
        tl.to(stage, { scale: "+=0.07", duration: 0.12, ease: "power3.out" }, at);
        tl.to(stage, { scale: "-=0.07", duration: d, ease: "power2.inOut" }, at + 0.12);
        return;
      default:
        break;
    }

    if (!entry) return;
    const { item } = entry;
    switch (beat.effect) {
      case "pulse":
        tl.to(item, { scale: 1.16, duration: d / 4, ease: "sine.inOut", repeat: 3, yoyo: true }, at);
        break;
      case "pop":
        tl.to(item, { scale: 1.3, duration: d * 0.3, ease: "power3.out" }, at);
        tl.to(item, { scale: 1, duration: d * 0.7, ease: "elastic.out(1, 0.45)" }, at + d * 0.3);
        break;
      case "shake":
        if (window.CustomWiggle) {
          tl.to(item, { x: 18, duration: d, ease: "wiggle({wiggles:9, type:'easeOut'})" }, at);
        }
        break;
      case "wiggle":
        if (window.CustomWiggle) {
          tl.to(item, { rotation: 9, duration: d, ease: "wiggle({wiggles:7, type:'easeOut'})" }, at);
        }
        break;
      case "spin":
        tl.to(item, { rotation: "+=360", duration: d, ease: "power2.inOut" }, at);
        break;
      case "bounce":
        tl.to(item, { y: "-=70", duration: d * 0.3, ease: "power2.out" }, at);
        tl.to(item, { y: "+=70", duration: d * 0.7, ease: "bounce.out" }, at + d * 0.3);
        break;
      case "blink":
        tl.to(item, { opacity: 0.15, duration: d / 4, ease: "none", repeat: 3, yoyo: true }, at);
        break;
      case "nudge":
        tl.to(item, { x: "+=26", duration: d * 0.35, ease: "power2.out" }, at);
        tl.to(item, { x: "-=26", duration: d * 0.65, ease: "power2.inOut" }, at + d * 0.35);
        break;
      case "glow": {
        // Two rings breathing out of the item, like the pulse-ring overlay
        // but fitted to the thing itself.
        for (let i = 0; i < 2; i += 1) {
          const ring = ringAround(fx, entry, geom, color, 8 - i * 3);
          // immediateRender off, or the ring's "from" state shows from t=0.
          tl.fromTo(ring, { opacity: 0.9, scale: 0.7 }, { opacity: 0, scale: 1.45, duration: d, ease: "power2.out", immediateRender: false }, at + i * d * 0.3);
        }
        break;
      }
      case "highlight": {
        const box = boxOf(entry.body, geom);
        const halo = document.createElementNS(SVG_NS, "circle");
        halo.setAttribute("cx", box.cx);
        halo.setAttribute("cy", box.cy);
        halo.setAttribute("r", Math.max(box.w, box.h) / 2 + 30);
        halo.setAttribute("fill", color);
        halo.style.opacity = "0";
        fx.insertBefore(halo, fx.firstChild);
        g.set(halo, { transformOrigin: "50% 50%" });
        tl.fromTo(halo, { opacity: 0, scale: 0.6 }, { opacity: 0.22, scale: 1, duration: d, ease: "back.out(1.5)", immediateRender: false }, at);
        break;
      }
      default:
        break;
    }
  }

  // ------------------------------------------------------------------------
  // particles: bursts and ambient weather, via Physics2D
  // ------------------------------------------------------------------------

  const hues = (theme) =>
    (Array.isArray(theme.hues) ? theme.hues : []).concat([theme.accent, theme.primary]).filter(Boolean);

  /** A theme role, "hue3", or a literal colour; the accent when unnamed. */
  const colorOf = (name, theme, fallback = "accent") => {
    if (!name) return theme[fallback];
    if (theme[name] && typeof theme[name] === "string") return theme[name];
    const hue = /^hue([1-9])$/.exec(name);
    if (hue && Array.isArray(theme.hues) && theme.hues.length) {
      return theme.hues[(Number(hue[1]) - 1) % theme.hues.length];
    }
    return name;
  };

  function particle(fx, kind, color, rand) {
    let el;
    if (kind === "confetti") {
      el = document.createElementNS(SVG_NS, "rect");
      const w = between(rand, 10, 18);
      el.setAttribute("width", w);
      el.setAttribute("height", w * between(rand, 1.4, 2.2));
      el.setAttribute("rx", 2);
      el.setAttribute("fill", color);
    } else if (kind === "sparks") {
      el = document.createElementNS(SVG_NS, "line");
      el.setAttribute("x1", 0);
      el.setAttribute("y1", 0);
      el.setAttribute("x2", 0);
      el.setAttribute("y2", between(rand, 14, 28));
      el.setAttribute("stroke", color);
      el.setAttribute("stroke-width", between(rand, 4, 7));
      el.setAttribute("stroke-linecap", "round");
    } else if (kind === "stars" || kind === "sparkles") {
      el = document.createElementNS(SVG_NS, "path");
      const r = kind === "stars" ? between(rand, 12, 22) : between(rand, 6, 12);
      const pts = [];
      for (let i = 0; i < 10; i += 1) {
        const a = (Math.PI / 5) * i - Math.PI / 2;
        const rr = i % 2 ? r * 0.45 : r;
        pts.push(`${(Math.cos(a) * rr).toFixed(1)},${(Math.sin(a) * rr).toFixed(1)}`);
      }
      el.setAttribute("d", `M${pts.join("L")}Z`);
      el.setAttribute("fill", color);
    } else if (kind === "hearts") {
      el = document.createElementNS(SVG_NS, "path");
      const s = between(rand, 0.8, 1.5);
      el.setAttribute("d", "M0 10 C-14 -2 -12 -14 -2 -12 C0 -11 0 -9 0 -8 C0 -9 0 -11 2 -12 C12 -14 14 -2 0 10Z");
      el.setAttribute("fill", color);
      el.setAttribute("transform", `scale(${s.toFixed(2)})`);
    } else if (kind === "coins") {
      el = document.createElementNS(SVG_NS, "g");
      const r = between(rand, 12, 18);
      el.innerHTML =
        `<circle r="${r}" fill="${color}" opacity="0.9"/>` +
        `<circle r="${r * 0.62}" fill="none" stroke="rgba(0,0,0,0.25)" stroke-width="3"/>`;
    } else {
      // bubbles, snow, rain, dust, leaves
      el = document.createElementNS(SVG_NS, kind === "rain" ? "line" : "circle");
      if (kind === "rain") {
        el.setAttribute("x1", 0);
        el.setAttribute("y1", 0);
        el.setAttribute("x2", -4);
        el.setAttribute("y2", between(rand, 26, 44));
        el.setAttribute("stroke", color);
        el.setAttribute("stroke-width", 3);
        el.setAttribute("stroke-linecap", "round");
        el.setAttribute("opacity", 0.55);
      } else if (kind === "leaves") {
        el = document.createElementNS(SVG_NS, "path");
        const s = between(rand, 0.9, 1.6);
        el.setAttribute("d", "M0 -12 C10 -8 12 6 0 12 C-12 6 -10 -8 0 -12Z");
        el.setAttribute("fill", color);
        el.setAttribute("opacity", 0.85);
        el.setAttribute("transform", `scale(${s.toFixed(2)})`);
      } else {
        const r = kind === "dust" ? between(rand, 2, 5) : kind === "snow" ? between(rand, 4, 9) : between(rand, 8, 20);
        el.setAttribute("r", r);
        if (kind === "bubbles") {
          el.setAttribute("fill", "none");
          el.setAttribute("stroke", color);
          el.setAttribute("stroke-width", 3);
        } else {
          el.setAttribute("fill", color);
          el.setAttribute("opacity", kind === "dust" ? 0.5 : 0.85);
        }
      }
    }
    el.style.opacity = "0";
    fx.appendChild(el);
    g.set(el, { transformOrigin: "50% 50%" });
    return el;
  }

  /** A one-off burst from (x, y): confetti thrown up and tumbling, sparks
   * flung out fast, stars and hearts and coins each with their own weight. */
  function burst(tl, fx, kind, x, y, at, spec, rand, options = {}) {
    if (!window.Physics2DPlugin) return;
    const palette = hues(spec.theme);
    const solid = options.color ? colorOf(options.color, spec.theme) : null;
    const count = clamp(Math.round(num(options.count, kind === "sparks" ? 18 : kind === "confetti" ? 26 : 14)), 3, 60);
    const life = clamp(num(options.seconds, kind === "sparks" ? 0.9 : 1.8), 0.4, 5);
    const profile = {
      confetti: { speed: [420, 820], angle: [-125, -55], gravity: 900, spin: 540 },
      sparks: { speed: [520, 980], angle: [-180, 180], gravity: 500, spin: 0 },
      stars: { speed: [300, 620], angle: [-135, -45], gravity: 700, spin: 260 },
      hearts: { speed: [140, 320], angle: [-115, -65], gravity: -80, spin: 40 },
      bubbles: { speed: [90, 220], angle: [-110, -70], gravity: -140, spin: 0 },
      coins: { speed: [380, 740], angle: [-120, -60], gravity: 1100, spin: 720 },
    }[kind] || { speed: [300, 600], angle: [-120, -60], gravity: 800, spin: 300 };
    for (let i = 0; i < count; i += 1) {
      const el = particle(fx, kind, solid || pick(rand, palette), rand);
      const velocity = between(rand, profile.speed[0], profile.speed[1]);
      const angle = between(rand, profile.angle[0], profile.angle[1]);
      const delay = between(rand, 0, 0.08);
      tl.set(el, { x, y, opacity: 1, scale: between(rand, 0.7, 1.2) }, at + delay);
      tl.to(el, {
        duration: life,
        ease: "none",
        physics2D: { velocity, angle, gravity: profile.gravity, friction: kind === "sparks" ? 0.08 : 0.02 },
      }, at + delay);
      if (profile.spin) {
        tl.to(el, { rotation: between(rand, -profile.spin, profile.spin), duration: life, ease: "none" }, at + delay);
      }
      tl.to(el, { opacity: 0, duration: life * 0.35, ease: "power1.in" }, at + delay + life * 0.65);
    }
  }

  /* Where a storm's lightning strikes, as fractions of the scene. Keep in step
   * with STORM_FLASHES in sfx.py, which lays the thunder on these moments. */
  const STORM_FLASHES = [0.28, 0.7];

  /** A white sheet over the whole picture that flickers twice per strike.
   * A div on the page's frame, not a shape in the fx svg: lightning lights
   * the title and the sky too, not only the stage. */
  function lightning(tl, fx, T) {
    const host = document.querySelector(".frame") || document.getElementById("stage");
    const sheet = document.createElement("div");
    sheet.style.cssText = "position:absolute;inset:0;background:#fff;opacity:0;" +
      "pointer-events:none;z-index:50;mix-blend-mode:screen";
    host.appendChild(sheet);
    for (const share of STORM_FLASHES) {
      const at = share * T;
      if (at > T - 0.3) continue;
      tl.fromTo(sheet, { opacity: 0 }, { opacity: 0.85, duration: 0.04, ease: "none", immediateRender: false }, at);
      tl.to(sheet, { opacity: 0.1, duration: 0.07, ease: "none" }, at + 0.04);
      tl.to(sheet, { opacity: 0.6, duration: 0.04, ease: "none" }, at + 0.11);
      tl.to(sheet, { opacity: 0, duration: 0.35, ease: "power2.out" }, at + 0.15);
    }
  }

  /** Weather for the whole scene: snow and leaves drifting down, rain
   * falling, bubbles and dust rising, sparkles winking. Emission times are
   * spread over the scene and every particle repeats with the same fall, so
   * the layer never runs out before the frame does. */
  function ambientFor(tl, fx, kind, spec, geom, rand) {
    if (!kind || kind === "none") return;
    const T = spec.seconds;
    if (kind === "storm") {
      // Heavy rain, and lightning at fixed moments so make_video.py can lay
      // the thunder on the very frame the sky lights up.
      lightning(tl, fx, T);
      kind = "rain";
      spec = { ...spec, stormy: true };
    }
    const palette = hues(spec.theme);
    const colorFor = () =>
      kind === "snow" ? (spec.theme.dark ? "#ffffff" : spec.theme.muted)
        : kind === "rain" ? spec.theme.muted
          : kind === "dust" ? spec.theme.muted
            : pick(rand, palette);
    const count = spec.stormy ? 60
      : { snow: 34, rain: 40, bubbles: 16, dust: 26, sparkles: 18, leaves: 12 }[kind] || 20;
    for (let i = 0; i < count; i += 1) {
      const el = particle(fx, kind, colorFor(), rand);
      const x = between(rand, 0, geom.w);
      if (kind === "sparkles") {
        const y = between(rand, 0, geom.h);
        const period = between(rand, 1.4, 2.8);
        const repeat = Math.ceil(T / period) + 1;
        tl.set(el, { x, y, opacity: 0, scale: 0.2 }, 0);
        tl.to(el, { opacity: 0.95, scale: 1, rotation: 90, duration: period / 2, ease: "sine.inOut", repeat, yoyo: true },
          between(rand, 0, period));
        continue;
      }
      const rising = kind === "bubbles" || kind === "dust";
      const fall = { snow: [6, 11], rain: [0.9, 1.4], bubbles: [5, 9], dust: [9, 14], leaves: [6, 10] }[kind] || [5, 9];
      const period = between(rand, fall[0], fall[1]);
      const startY = rising ? geom.h + 30 : -30;
      const endY = rising ? -30 : geom.h + 30;
      const opacity = kind === "rain" ? 0.55 : 0.85;
      // A timeline position below zero counts from the end, so a particle
      // that should already be mid-fall at t=0 gets a shortened first pass
      // instead, then repeats the whole fall for the rest of the scene.
      const phase = between(rand, 0, 1);
      const firstY = startY + (endY - startY) * phase;
      const first = period * (1 - phase);
      tl.set(el, { x, y: firstY, opacity }, 0);
      tl.to(el, { y: endY, duration: first, ease: "none" }, 0);
      const repeat = Math.ceil((T - first) / period);
      if (repeat >= 0) {
        tl.fromTo(el, { y: startY }, { y: endY, duration: period, ease: "none", repeat, immediateRender: false }, first);
      }
      if (kind !== "rain") {
        const swing = kind === "leaves" ? 70 : kind === "dust" ? 30 : 40;
        const swayPeriod = between(rand, 1.6, 3.2);
        tl.fromTo(el, { x: x - swing / 2 }, { x: x + swing / 2, duration: swayPeriod / 2, ease: "sine.inOut", repeat: Math.ceil(T / (swayPeriod / 2)) + 1, yoyo: true }, 0);
        if (kind === "leaves") {
          tl.to(el, { rotation: 360, duration: between(rand, 3, 6), ease: "none", repeat: Math.ceil(T / 3) }, 0);
        }
      }
    }
  }

  // ------------------------------------------------------------------------
  // camera, header, chrome and exit
  // ------------------------------------------------------------------------

  function cameraFor(tl, style, spec) {
    const stage = document.getElementById("stage");
    const T = spec.seconds;
    // Small on purpose: on a phone a 6% push reads as life and a 20% push
    // reads as a mistake.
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
          onUpdate: () => g.set(stage, { xPercent: Math.cos(proxy.a) * 1.3, yPercent: Math.sin(proxy.a) * 1.0 }),
        }, 0);
        break;
      }
      case "handheld":
        if (!window.CustomWiggle) break;
        g.set(stage, { scale: 1.04 });
        tl.to(stage, { xPercent: 0.7, duration: T, ease: `wiggle({wiggles:${Math.max(2, Math.round(T / 1.7))}, type:'easeInOut'})` }, 0);
        tl.to(stage, { yPercent: 0.5, duration: T, ease: `wiggle({wiggles:${Math.max(2, Math.round(T / 2.3))}, type:'easeInOut'})` }, 0);
        tl.to(stage, { rotation: 0.35, duration: T, ease: `wiggle({wiggles:${Math.max(2, Math.round(T / 2.9))}, type:'easeInOut'})` }, 0);
        break;
      case "punch-in":
        tl.fromTo(stage, { scale: 1 }, { scale: 1.08, duration: 0.45, ease: "power4.out" }, 0);
        tl.to(stage, { scale: 1.11, duration: Math.max(0.1, T - 0.45), ease: "none" }, 0.45);
        break;
      case "breathe": {
        const half = 2.2;
        tl.fromTo(stage, { scale: 1 }, { scale: 1.03, duration: half, ease: "sine.inOut", repeat: Math.ceil(T / half) + 1, yoyo: true }, 0);
        break;
      }
      case "tilt":
        tl.fromTo(stage, { scale: 1.05, rotation: -1 }, { rotation: 1, duration: T, ease: "none" }, 0);
        break;
      default:
        break;
    }
  }

  /** The deck's title block, caption and progress bar. In the episode layout
   * these are .copy and .footer instead; both are handled. */
  function headerFor(tl, style, spec) {
    const title = document.querySelector(".title");
    const subtitle = document.querySelector(".subtitle");
    const rule = document.querySelector(".rule");
    const copy = document.querySelector(".copy");
    if (style === "none" || !title) {
      if (copy) tl.from(copy, { opacity: 0, y: -16, duration: 0.34, ease: "power2.out" }, 0);
      return;
    }
    const T = spec.seconds;
    const d = clamp(T * 0.12, 0.45, 1.1);
    const SplitText = window.SplitText;
    const split = (type) => {
      if (!SplitText) return null;
      try {
        return new SplitText(title, { type, wordsClass: "w", charsClass: "c", aria: "none" });
      } catch (error) {
        return null;
      }
    };
    switch (style) {
      case "words-rise": {
        const s = split("words");
        const targets = s && s.words.length ? s.words : [title];
        tl.from(targets, { opacity: 0, yPercent: 70, duration: d * 0.8, ease: "power3.out", stagger: Math.min(0.12, (d * 0.6) / Math.max(1, targets.length)) }, 0);
        break;
      }
      case "words-slide": {
        const s = split("words");
        const targets = s && s.words.length ? s.words : [title];
        tl.from(targets, { opacity: 0, x: -40, duration: d * 0.7, ease: "power3.out", stagger: Math.min(0.1, (d * 0.6) / Math.max(1, targets.length)) }, 0);
        break;
      }
      case "chars-pop": {
        const s = split("words,chars");
        const targets = s && s.chars.length ? s.chars : [title];
        tl.from(targets, { opacity: 0, scale: 0.3, yPercent: 40, duration: 0.5, ease: "back.out(2)", stagger: Math.min(0.045, (d * 0.8) / Math.max(1, targets.length)) }, 0);
        break;
      }
      case "chars-wave": {
        const s = split("words,chars");
        const targets = s && s.chars.length ? s.chars : [title];
        tl.from(targets, { opacity: 0, yPercent: -60, rotation: -12, duration: 0.6, ease: "elastic.out(1, 0.6)", stagger: Math.min(0.05, (d * 0.8) / Math.max(1, targets.length)) }, 0);
        break;
      }
      case "line-wipe":
        tl.from(title, { clipPath: "inset(0% 100% 0% 0%)", duration: d, ease: "power3.inOut" }, 0);
        break;
      case "typewriter": {
        if (!window.TextPlugin) {
          tl.from(title, { opacity: 0, duration: d }, 0);
          break;
        }
        const text = title.innerHTML;
        title.style.minHeight = `${title.offsetHeight}px`;
        tl.fromTo(title, { text: "" }, { text: { value: text, delimiter: "" }, duration: d * 1.4, ease: "none" }, 0);
        break;
      }
      case "scramble": {
        if (!window.ScrambleTextPlugin) {
          tl.from(title, { opacity: 0, duration: d }, 0);
          break;
        }
        // Scramble with the title's own letters, so a Hindi title never flickers
        // through Latin capitals on its way in.
        const text = title.textContent;
        const chars = Array.from(new Set(Array.from(text.replace(/\s/g, "")))).join("") || "ABCDEFG";
        title.style.minHeight = `${title.offsetHeight}px`;
        tl.to(title, { scrambleText: { text, chars, speed: 0.6, revealDelay: d * 0.2 }, duration: d * 1.3, ease: "none" }, 0);
        break;
      }
      case "blur-in":
        tl.from(title, { opacity: 0, filter: "blur(16px)", scale: 1.04, duration: d, ease: "power2.out" }, 0);
        break;
      case "rise":
      default:
        tl.from(title, { opacity: 0, y: 24, duration: d, ease: "power3.out" }, 0);
        break;
    }
    if (subtitle) tl.from(subtitle, { opacity: 0, y: 18, duration: d * 0.8, ease: "power2.out" }, d * 0.4);
    if (rule) tl.from(rule, { scaleX: 0, transformOrigin: "left center", duration: d * 0.6, ease: "power3.out" }, d * 0.55);
    if (copy) tl.from(copy, { opacity: 0, y: -16, duration: 0.34, ease: "power2.out" }, 0);
  }

  function chromeFor(tl, spec) {
    const foot = document.querySelector(".foot");
    const footer = document.querySelector(".footer");
    const progress = document.querySelector(".progress");
    if (foot) tl.from(foot, { opacity: 0, y: 12, duration: 0.5, ease: "power2.out" }, 0.25);
    if (footer) tl.from(footer, { opacity: 0, duration: 0.35, ease: "power2.out" }, 0.24);
    if (progress && spec.progress) {
      // The bar creeps from the last frame's share to this one's over the
      // whole clip, so it moves the way the narration does.
      tl.fromTo(progress, { width: `${spec.progress.from * 100}%` }, { width: `${spec.progress.to * 100}%`, duration: spec.seconds, ease: "none" }, 0);
    }
  }

  function exitFor(tl, style, entries, spec, geom, rand) {
    if (!style || style === "none" || !entries.length) return;
    const T = spec.seconds;
    const d = clamp(T * 0.12, 0.3, 0.7);
    const at = Math.max(0, T - d);
    const items = entries.map((e) => e.item);
    const stagger = Math.min(0.05, (d * 0.4) / items.length);
    switch (style) {
      case "fade":
        tl.to(items, { opacity: 0, duration: d, ease: "power1.in" }, at);
        break;
      case "drop":
        items.forEach((item, i) => {
          tl.to(item, { y: `+=${geom.h * 0.7}`, rotation: between(rand, -25, 25), duration: d, ease: "power2.in" }, at + i * stagger);
        });
        break;
      case "shrink":
        tl.to(items, { scale: 0.001, opacity: 0, duration: d, ease: "back.in(1.6)", stagger }, at);
        break;
      case "sweep":
        tl.to(items, { x: `+=${geom.w * 0.7}`, opacity: 0, duration: d, ease: "power2.in", stagger }, at);
        break;
      case "blur":
        tl.to(items, { opacity: 0, filter: "blur(14px)", scale: 1.08, duration: d, ease: "power1.in" }, at);
        break;
      case "scatter":
        items.forEach((item, i) => {
          const angle = between(rand, 0, Math.PI * 2);
          const reach = between(rand, geom.w * 0.5, geom.w * 0.9);
          tl.to(item, { x: `+=${Math.cos(angle) * reach}`, y: `+=${Math.sin(angle) * reach}`, rotation: between(rand, -90, 90), opacity: 0, duration: d, ease: "power2.in" }, at + i * stagger);
        });
        break;
      default:
        break;
    }
  }

  // ------------------------------------------------------------------------
  // build and seek
  // ------------------------------------------------------------------------

  function build(spec) {
    if (state && state.tl) state.tl.kill();
    const geom = stageGeometry();
    const rand = rngFor(spec.seed || "", "motion");
    const tl = g.timeline({ paused: true, defaults: { lazy: false } });
    const entries = collectItems();
    const fx = fxLayer(geom);
    const metas = Array.isArray(spec.items) ? spec.items : [];
    const rigs = window.__characterMotion;
    if (rigs) rigs.reset();

    headerFor(tl, spec.titleAnimation, spec);
    chromeFor(tl, spec);
    cameraFor(tl, spec.motion, spec);
    ambientFor(tl, fx, spec.ambient, spec, geom, rngFor(spec.seed || "", "ambient"));

    entries.forEach((entry, index) => {
      const meta = metas[index] || {};
      const itemRand = rngFor(spec.seed || "", `item${index}`);
      const arrived = entranceFor(tl, entry, index, spec, itemRand, geom);
      lifeFor(tl, entry, meta, arrived, spec, itemRand);
      travelFor(tl, entry, meta, entries, spec, arrived);
      morphFor(tl, entry, meta, spec, arrived);
      counterFor(tl, entry, meta, spec, arrived);
      if (rigs && meta.kind === "character") rigs.add(tl, entry, meta, spec, arrived, itemRand);
    });

    (spec.beats || []).forEach((beat, index) => {
      beatFor(tl, beat, entries, spec, fx, geom, rngFor(spec.seed || "", `beat${index}`));
    });
    exitFor(tl, spec.exit, entries, spec, geom, rngFor(spec.seed || "", "exit"));

    state = { tl, spec };
    tl.seek(0, false);
    if (rigs) rigs.apply(0);
    return { duration: tl.duration(), items: entries.length, tweens: tl.getChildren(true, true, false).length };
  }

  function seek(time) {
    if (!state) throw new Error("build() first");
    state.tl.seek(Math.max(0, time), false);
    // Rigged characters are tweened as numbers and drawn from them here.
    if (window.__characterMotion) window.__characterMotion.apply(Math.max(0, time));
    return true;
  }

  /** Where every item is at `time`: what a render prints with "probe" set in
   * its manifest, for checking a move without opening the frames. */
  function probe(time) {
    seek(time);
    const read = (el) => ["x", "y", "scale", "rotation", "opacity"].map((k) => `${k}:${Number(g.getProperty(el, k)).toFixed(2)}`).join(" ");
    const geom = stageGeometry();
    return collectItems().map((e, i) => {
      const box = boxOf(e.body, geom);
      const centre = `centre:${(box.cx + Number(g.getProperty(e.body, "x"))).toFixed(0)},${(box.cy + Number(g.getProperty(e.body, "y"))).toFixed(0)}`;
      return `${i} item[${read(e.item)}] body[${read(e.body)}] ${centre}`;
    });
  }

  window.__doodleMotion = { build, seek, probe, version: 1 };
})();
