/**
 * The text layer that rides over a recorded take.
 *
 * A deck frame is a whole page that arrives and leaves inside its own clip;
 * an overlay is a handful of captions that come and go at absolute times over
 * footage that never stops. So this file builds ONE paused timeline spanning
 * the whole video and places every beat on it at its own second - seek(t) with
 * an absolute time and the frame is a pure function of t, exactly as
 * frame_motion.js is inside a clip.
 *
 * The entrances are not re-implemented here. `textIn` comes straight out of
 * frame_motion.js's helpers, so a caption popping onto a talking head and a
 * heading landing on a card are the same 24 moves rather than two vocabularies
 * that have to be kept in step.
 *
 * The spec:
 *   seconds   length of the whole video
 *   width     stage size in px, for exit distances
 *   height
 *   theme     the palette, for scrims and bar wipes
 *   seed      string, for the PRNG
 *   beats     [{ text, at, out, anim, exit, x, y, align, size, width,
 *                color, weight, caps, scrim }]
 *   chrome    { progress: bool, foot: string } - both span the whole runtime,
 *             so switching either on makes every frame an active frame
 */
(function () {
  "use strict";
  const g = window.gsap;
  if (!g) throw new Error("gsap is not loaded");
  const fm = window.__frameMotion;
  if (!fm || !fm.helpers) throw new Error("frame_motion.js must be loaded first");
  const { textIn, clamp, num, rngFor, between, rgba } = fm.helpers;

  // Mirrored in make_talking_head.py, which validates overlay.json before a
  // render is spent on it.
  const TEXT = fm.vocab.TEXT;
  const EXITS = fm.vocab.EXITS;
  const ALIGN = ["center", "left", "right"];
  const SCRIMS = ["none", "auto", "soft", "bar", "full"];

  const oneOf = (value, allowed, fallback) =>
    (allowed.includes(value) ? value : fallback);

  let state = null;

  /** The layer every beat is built into, made once and emptied on rebuild. */
  function root() {
    let node = document.querySelector(".overlay");
    if (!node) {
      node = document.createElement("div");
      node.className = "overlay";
      node.style.cssText =
        "position:fixed;inset:0;overflow:hidden;pointer-events:none;";
      document.body.appendChild(node);
    }
    node.innerHTML = "";
    return node;
  }

  /** A scrim is what makes type readable over footage: the palette's own
   * entrances were designed against a flat background, and a bright shirt
   * eats them. Drawn behind the text, fading with the beat. */
  function scrimFor(kind, beat, theme, geom) {
    if (kind === "none") return null;
    const node = document.createElement("div");
    const dark = theme.dark === false ? "255,255,255" : "0,0,0";
    const styles = {
      soft:
        `position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);` +
        `width:${Math.round(geom.w * 1.25)}px;height:${Math.round(geom.h * 0.34)}px;` +
        `background:radial-gradient(closest-side, rgba(${dark},0.62) 0%, rgba(${dark},0) 100%);`,
      bar:
        `position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);` +
        `width:120%;height:132%;border-radius:${Math.round(geom.h * 0.012)}px;` +
        `background:rgba(${dark},0.55);`,
      full:
        `position:fixed;inset:0;background:rgba(${dark},0.42);`,
    };
    node.className = "ov-scrim";
    node.style.cssText = (styles[kind] || styles.soft) + "pointer-events:none;z-index:0;";
    return node;
  }

  /** One beat: an outer box that gates visibility and holds position, and an
   * inner block that the entrance actually animates.
   *
   * They are two elements on purpose. Some entrances never touch opacity -
   * `scramble` tweens `to` the finished text, so without a gate the finished
   * words would sit on the footage from the first frame of the video. The
   * outer box is set hidden at build and revealed on the beat; the inner one
   * is free to be animated however the entrance likes. */
  function beatNodes(layer, beat, theme, geom) {
    const box = document.createElement("div");
    const align = oneOf(beat.align, ALIGN, "center");
    const x = clamp(num(beat.x, 0.5), 0, 1);
    const y = clamp(num(beat.y, 0.78), 0, 1);
    const width = clamp(num(beat.width, 0.82), 0.1, 1);
    // `size` is a share of the frame height, so one overlay.json reads the
    // same at 1080x1920 and at 720x1280.
    const size = clamp(num(beat.size, 0.052), 0.012, 0.3) * geom.h;
    const shiftX = align === "left" ? "0" : align === "right" ? "-100%" : "-50%";
    const left = align === "left" ? `${x * 100}%`
      : align === "right" ? `${x * 100}%` : `${x * 100}%`;

    box.className = "ov-beat";
    box.style.cssText =
      `position:absolute;left:${left};top:${y * 100}%;` +
      `transform:translate(${shiftX},-50%);` +
      `width:${width * 100}%;text-align:${align};pointer-events:none;`;

    const scrim = scrimFor(oneOf(beat.scrim, SCRIMS, "auto") === "auto" ? "soft"
      : oneOf(beat.scrim, SCRIMS, "auto"), beat, theme, geom);
    if (scrim) box.appendChild(scrim);

    const text = document.createElement("div");
    text.className = "ov-text";
    text.style.cssText =
      `position:relative;z-index:1;font-size:${size.toFixed(2)}px;` +
      `line-height:1.18;font-weight:${num(beat.weight, 800)};` +
      `color:${beat.color || theme.ink};` +
      `letter-spacing:${beat.caps ? "0.04em" : "-0.01em"};` +
      (beat.caps ? "text-transform:uppercase;" : "") +
      // A hard shadow rather than a blur: over moving footage a soft glow
      // smears, a tight rim stays put and keeps the edge of the letter.
      `text-shadow:0 ${Math.max(1, geom.h * 0.0012).toFixed(1)}px ` +
      `${Math.max(2, geom.h * 0.004).toFixed(1)}px rgba(0,0,0,0.55);`;
    text.textContent = String(beat.text == null ? "" : beat.text);
    box.appendChild(text);
    layer.appendChild(box);
    return { box, text };
  }

  /** How a beat leaves. The stage exits in frame_motion.js are tied to the end
   * of a clip and act on a pile of stage units; a caption leaves at its own
   * second, alone, so the shapes are shared but the timing is not. */
  function textOut(tl, el, style, at, d, geom, seed) {
    if (!el || style === "none") return;
    const rand = rngFor(seed || "", "ov-exit");
    switch (style) {
      case "fade":
        tl.to(el, { opacity: 0, duration: d, ease: "power1.in" }, at);
        return;
      case "drop":
        tl.to(el, {
          y: geom.h * 0.34, opacity: 0, duration: d, ease: "power2.in",
        }, at);
        return;
      case "shrink":
        tl.to(el, {
          scale: 0.6, opacity: 0, transformOrigin: "50% 50%",
          duration: d, ease: "back.in(1.6)",
        }, at);
        return;
      case "sweep":
        tl.to(el, {
          x: geom.w * 0.5, opacity: 0, duration: d, ease: "power2.in",
        }, at);
        return;
      case "blur":
        tl.to(el, {
          opacity: 0, filter: "blur(14px)", scale: 1.08,
          duration: d, ease: "power1.in",
        }, at);
        return;
      case "scatter": {
        const angle = between(rand, 0, Math.PI * 2);
        const reach = between(rand, geom.w * 0.3, geom.w * 0.6);
        tl.to(el, {
          x: Math.cos(angle) * reach, y: Math.sin(angle) * reach,
          rotation: between(rand, -60, 60), opacity: 0,
          duration: d, ease: "power2.in",
        }, at);
        return;
      }
      default:
        tl.to(el, { opacity: 0, duration: d, ease: "power1.in" }, at);
    }
  }

  /** The bar and the footer, both of which run the length of the video. */
  function chromeFor(tl, chrome, theme, geom, seconds) {
    if (!chrome) return;
    const layer = document.querySelector(".overlay");
    if (chrome.progress) {
      const track = document.createElement("div");
      track.style.cssText =
        `position:absolute;left:0;bottom:0;width:100%;` +
        `height:${Math.max(3, Math.round(geom.h * 0.004))}px;` +
        `background:${rgba(theme.ink, 0.18)};`;
      const bar = document.createElement("div");
      bar.style.cssText =
        `position:absolute;left:0;top:0;height:100%;width:0%;` +
        `background:linear-gradient(90deg, ${theme.primary}, ${theme.accent});`;
      track.appendChild(bar);
      layer.appendChild(track);
      tl.fromTo(bar, { width: "0%" },
        { width: "100%", duration: seconds, ease: "none" }, 0);
    }
    if (chrome.foot) {
      const foot = document.createElement("div");
      foot.style.cssText =
        `position:absolute;left:0;bottom:${Math.round(geom.h * 0.022)}px;` +
        `width:100%;text-align:center;color:${theme.muted};` +
        `font-size:${Math.round(geom.h * 0.018)}px;letter-spacing:0.08em;` +
        `text-shadow:0 1px 3px rgba(0,0,0,0.6);`;
      foot.textContent = String(chrome.foot);
      layer.appendChild(foot);
      g.set(foot, { autoAlpha: 0 });
      tl.to(foot, { autoAlpha: 1, duration: 0.5, ease: "power2.out" }, 0.28);
    }
  }

  function build(spec) {
    if (state && state.tl) state.tl.kill();
    const layer = root();
    const geom = {
      w: num(spec.width, window.innerWidth),
      h: num(spec.height, window.innerHeight),
    };
    const theme = spec.theme || {};
    const seconds = Math.max(0.2, num(spec.seconds, 10));
    const seed = spec.seed || "";
    Math.random = rngFor(seed, "build");
    const tl = g.timeline({ paused: true, defaults: { lazy: false } });

    const resolved = [];
    (spec.beats || []).forEach((raw, index) => {
      const at = Math.max(0, num(raw.at, 0));
      const out = Math.max(at + 0.3, num(raw.out, at + 2.5));
      const anim = oneOf(raw.anim, TEXT, "rise");
      const exit = oneOf(raw.exit, EXITS, "fade");
      // The entrance gets a fifth of the beat, capped either side: long
      // enough to read as a move, never so long that a two-second caption is
      // still arriving when it starts to leave.
      const span = clamp((out - at) * 0.22, 0.35, 0.9);
      const exitSpan = clamp((out - at) * 0.16, 0.25, 0.6);
      const { box, text } = beatNodes(layer, raw, theme, geom);
      const beatSpec = { theme, seed: `${seed}|beat${index}` };

      g.set(box, { autoAlpha: 0 });
      tl.set(box, { autoAlpha: 1 }, at);
      textIn(tl, text, anim, at, span, beatSpec);
      const scrim = box.querySelector(".ov-scrim");
      if (scrim) {
        g.set(scrim, { autoAlpha: 0 });
        tl.to(scrim, { autoAlpha: 1, duration: span * 0.6, ease: "power2.out" }, at);
        tl.to(scrim, { autoAlpha: 0, duration: exitSpan, ease: "power1.in" }, out);
      }
      textOut(tl, text, exit, out, exitSpan, geom, `${seed}|beat${index}`);
      // Whatever the exit did to opacity, the box is gone after it: an exit
      // that only moves the type would otherwise leave it parked off-frame
      // but still composited.
      tl.set(box, { autoAlpha: 0 }, out + exitSpan);
      resolved.push({ at, out, anim, exit, text: String(raw.text || "").slice(0, 40) });
    });

    chromeFor(tl, spec.chrome, theme, geom, seconds);

    state = { tl, seconds, seed };
    reseed(0);
    tl.seek(0, false);
    return {
      duration: tl.duration(),
      beats: resolved.length,
      tweens: tl.getChildren(true, true, false).length,
      resolved,
    };
  }

  /* Some plugins reach for Math.random() of their own accord - Scramble picks
   * its filler letters that way - and a seeded PRNG held somewhere else does
   * not reach them, so the global is replaced with one keyed on the frame's
   * own time before every seek.
   *
   * What this buys is the guarantee that matters: the same manifest rendered
   * twice is byte-identical, so re-rendering after an edit changes only what
   * was edited, and a frame can be compared against the last run.
   *
   * What it does NOT buy is agreement between two different span layouts.
   * ScrambleTextPlugin advances internal state on every render, not only on
   * its first, so a beat reached in one seek and the same beat reached in two
   * hundred show different filler letters - reseeding cannot undo a different
   * number of render calls. It shows up only under `scramble`, only during
   * its entrance, and only as which random glyphs flicker past on the way to
   * text that ends up identical either way. If you need two span layouts to
   * agree frame for frame, use `typewriter` or `chars-pop` instead. */
  function reseed(time) {
    Math.random = rngFor(state.seed, `frame|${time.toFixed(6)}`);
  }

  function seek(time) {
    if (!state) throw new Error("build() first");
    const t = Math.max(0, time);
    reseed(t);
    state.tl.seek(t, false);
    return true;
  }

  window.__overlayMotion = { build, seek, vocab: { TEXT, EXITS, ALIGN, SCRIMS }, version: 1 };
})();
