/**
 * Motion for the rigged characters character.mjs draws. Loaded after
 * doodle_motion.js, which calls `add()` for every `character` item while it
 * builds its one paused timeline, and `apply()` after every seek.
 *
 * Nothing here moves the DOM from inside a tween. Each character owns one
 * plain proxy object - joint angles, blink, breath, which face, which mouth
 * shape - and the timeline tweens that object only. `apply()` then writes the
 * proxy onto the rig's transforms and display flags. That keeps the rig's
 * transforms in the exact form the static render wrote them in
 * (translate(pivot) rotate(angle)), and it makes a frame a pure function of
 * its time: every tween is a fromTo with values worked out at build time, so a
 * seek in any order lands on the same drawing.
 *
 * What a character does, and where it comes from (meta, see motionSpec):
 *   acting     [{at, pose?, face?, emote?, prop?, walk?}] from the plan; `at`
 *              is a fraction of the scene when <= 1, seconds otherwise
 *   gestures   "auto": while it talks, drift between talking poses on the
 *              longest word every few seconds
 *   talk       move the mouth, from `speech` [{word,start,end}] (seconds,
 *              scene-relative), else `envelope` {fps, values 0..1}, else a
 *              seeded flap
 *   blink      default true
 *   travel     the doodle travel; a full-framing character walks while on it
 *
 * Underneath all of it the idle layer never stops: breathing, a slow head
 * sway, a weight shift. A figure that holds perfectly still reads as a still.
 */
(function () {
  "use strict";
  const g = window.gsap;
  if (!g) throw new Error("gsap is not loaded");

  const TAU = Math.PI * 2;
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const num = (v, fallback) => (Number.isFinite(Number(v)) ? Number(v) : fallback);
  const between = (rand, lo, hi) => lo + rand() * (hi - lo);

  const TALK_POSES = ["explain", "point-up", "present", "stand", "explain", "think"];
  const ARM_KEYS = ["arm", "fore", "hand", "f"];

  let rigs = [];

  /* A fromTo inside a timeline renders its "from" at build time by default,
   * so the last one built would win the first frame. None of these may. */
  const fromTo = (tl, target, from, to, at) =>
    tl.fromTo(target, from, { ...to, immediateRender: false }, at);

  function reset() {
    rigs = [];
  }

  /** The proxy values a pose asks for. */
  function poseValues(rig, name) {
    const pose = rig.table.POSES[name] || rig.table.POSES.stand;
    const legs = Array.isArray(pose.legs) ? pose.legs : [0, 0];
    const out = { head: num(pose.head, 0), lean: num(pose.lean, 0),
      hip: num(legs[0], 0), knee: num(legs[1], 0), sit: num(pose.sit, 0) };
    for (const side of ["L", "R"]) {
      const [a, e, w, hand, f = 1] = pose[side];
      out[`arm${side}`] = a;
      out[`fore${side}`] = e;
      out[`hand${side}`] = w;
      out[`f${side}`] = f;
      out[`shape${side}`] = hand;
    }
    out.wave = name === "wave" ? 1 : 0;
    return out;
  }

  function jointsOf(root) {
    const joints = {};
    root.querySelectorAll("[data-joint]").forEach((el) => {
      joints[el.getAttribute("data-joint")] = {
        el,
        ox: Number(el.getAttribute("data-ox")),
        oy: Number(el.getAttribute("data-oy")),
      };
    });
    return joints;
  }

  const byAttr = (root, attr) => {
    const map = {};
    root.querySelectorAll(`[${attr}]`).forEach((el) => {
      map[el.getAttribute(attr)] = el;
    });
    return map;
  };

  // ------------------------------------------------------------------------
  // acting: a pose change, done the way an animator would
  // ------------------------------------------------------------------------

  /** Move from pose `from` to pose `to` starting at `t`.
   *
   * Anticipation (a small counter-move first), overlapping action (forearm
   * after the upper arm, hand after the forearm), an overshoot that settles,
   * and the head arriving a beat early. */
  function gesture(tl, rig, from, to, t) {
    const p = rig.p;
    const D = 0.42;
    const pre = 0.1;
    const start = Math.max(0, t - pre);
    for (const side of ["L", "R"]) {
      const arm = `arm${side}`;
      const delta = to[arm] - from[arm];
      if (Math.abs(delta) > 2) {
        const wind = from[arm] - Math.sign(delta) * Math.min(6, Math.abs(delta) * 0.15);
        fromTo(tl, p, { [arm]: from[arm] }, { [arm]: wind, duration: pre, ease: "power1.out" }, start);
        fromTo(tl, p, { [arm]: wind }, { [arm]: to[arm], duration: D, ease: "back.out(1.4)" }, start + pre);
      } else {
        fromTo(tl, p, { [arm]: from[arm] }, { [arm]: to[arm], duration: D, ease: "power2.inOut" }, start + pre);
      }
      fromTo(tl, p, { [`f${side}`]: from[`f${side}`] }, { [`f${side}`]: to[`f${side}`], duration: D, ease: "power2.inOut" }, start + pre);
      fromTo(tl, p, { [`fore${side}`]: from[`fore${side}`] }, { [`fore${side}`]: to[`fore${side}`], duration: D, ease: "back.out(1.6)" }, start + pre + 0.05);
      fromTo(tl, p, { [`hand${side}`]: from[`hand${side}`] }, { [`hand${side}`]: to[`hand${side}`], duration: D * 0.9, ease: "back.out(2)" }, start + pre + 0.09);
      if (from[`shape${side}`] !== to[`shape${side}`]) {
        tl.set(p, { [`shape${side}`]: to[`shape${side}`] }, start + pre + D * 0.4);
      }
    }
    fromTo(tl, p, { head: from.head }, { head: to.head, duration: D * 0.8, ease: "power2.out" }, start + pre - 0.04);
    fromTo(tl, p, { lean: from.lean }, { lean: to.lean, duration: D * 1.2, ease: "sine.inOut" }, start + pre);
    if (from.wave !== to.wave) {
      fromTo(tl, p, { wave: from.wave }, { wave: to.wave, duration: 0.3, ease: "power1.inOut" }, start + pre + D * 0.5);
    }
    // Sitting down or getting up: the legs fold as the body drops.
    if (from.sit !== to.sit || from.hip !== to.hip || from.knee !== to.knee) {
      const S = D * 1.8;
      fromTo(tl, p, { sit: from.sit }, { sit: to.sit, duration: S, ease: "power2.inOut" }, start + pre);
      fromTo(tl, p, { hip: from.hip }, { hip: to.hip, duration: S, ease: "power2.inOut" }, start + pre);
      fromTo(tl, p, { knee: from.knee }, { knee: to.knee, duration: S, ease: "power2.inOut" }, start + pre);
      return start + pre + S;
    }
    return start + pre + D;
  }

  const atOf = (value, T) => (num(value, 0) > 1 ? num(value, 0) : clamp(num(value, 0), 0, 1) * T);

  function scheduleActing(tl, rig, beats, T, arrived) {
    const mood = rig.table.POSE_MOOD;
    let current = poseValues(rig, rig.start.pose);
    let face = rig.start.face;
    let emote = rig.start.emote;
    let prop = rig.start.prop;
    let busyUntil = 0;
    const sorted = beats
      .filter((b) => b && typeof b === "object")
      .map((b) => ({ ...b, t: Math.max(arrived * 0.6, atOf(b.at, T)) }))
      .filter((b) => b.t < T - 0.2)
      .sort((a, b) => a.t - b.t);
    for (const beat of sorted) {
      // Two gestures cannot share one arm; a beat that lands mid-move waits.
      const t = Math.max(beat.t, busyUntil);
      if (t >= T - 0.2) break;
      if (beat.pose && rig.table.POSES[beat.pose]) {
        const next = poseValues(rig, beat.pose);
        busyUntil = gesture(tl, rig, current, next, t) + 0.05;
        current = next;
        const m = mood[beat.pose] || {};
        const nextFace = beat.face || m.face || rig.start.baseFace;
        const nextEmote = beat.emote || m.emote || rig.start.baseEmote;
        const nextProp = beat.prop || m.prop || rig.start.baseProp;
        if (nextFace !== face) tl.set(rig.p, { face: nextFace }, t + 0.12);
        if (nextEmote !== emote) tl.set(rig.p, { emote: nextEmote }, t + 0.18);
        if (nextProp !== prop) tl.set(rig.p, { prop: nextProp }, t + 0.25);
        face = nextFace;
        emote = nextEmote;
        prop = nextProp;
      } else {
        if (beat.face && beat.face !== face) {
          tl.set(rig.p, { face: beat.face }, t);
          face = beat.face;
        }
        if (beat.emote && beat.emote !== emote) {
          tl.set(rig.p, { emote: beat.emote }, t);
          emote = beat.emote;
        }
        if (beat.prop && beat.prop !== prop) {
          tl.set(rig.p, { prop: beat.prop }, t);
          prop = beat.prop;
        }
      }
      if (typeof beat.walk === "boolean") {
        fromTo(tl, rig.p, { walk: beat.walk ? 0 : 1 }, { walk: beat.walk ? 1 : 0, duration: 0.25, ease: "power1.inOut" }, t);
      }
    }
    return current;
  }

  /** Talking poses picked on the longest word every few seconds. */
  function autoGestures(words, T, arrived, rand) {
    const beats = [];
    if (!words.length) return beats;
    let from = Math.max(arrived, words[0].start);
    let last = "stand";
    while (from < T - 1.2) {
      const span = between(rand, 2.5, 5);
      const window_ = words.filter((w) => w.start >= from && w.start < from + span);
      if (!window_.length) {
        from += span;
        continue;
      }
      const longest = window_.reduce((a, b) => ((b.end - b.start) > (a.end - a.start) ? b : a));
      let pose = TALK_POSES[Math.floor(rand() * TALK_POSES.length) % TALK_POSES.length];
      if (pose === last) pose = pose === "explain" ? "present" : "explain";
      beats.push({ at: Math.max(1.0001, longest.start), pose });
      last = pose;
      from = longest.start + span * 0.6;
    }
    return beats;
  }

  // ------------------------------------------------------------------------
  // talking
  // ------------------------------------------------------------------------

  /** The mouth shapes a word goes through, one or two per syllable. */
  function visemesOf(word, rand) {
    const text = String(word || "").toLowerCase();
    const groups = text.match(/[^aeiouy]*[aeiouy]+/g);
    if (!groups) {
      // A script with no Latin vowels (Devanagari, Tamil...): a syllable is
      // roughly every two and a half characters; the shapes are chosen, not read.
      const count = Math.max(1, Math.round([...text].length / 2.5));
      const cycle = ["ah", "ee", "oh", "ah", "mbp", "ee"];
      return Array.from({ length: count }, () => cycle[Math.floor(rand() * cycle.length) % cycle.length]);
    }
    const out = [];
    for (const group of groups) {
      const lead = group.replace(/[aeiouy]+$/, "");
      const vowels = group.slice(lead.length);
      if (/[mbp]$/.test(lead)) out.push("mbp");
      else if (/[fv]$/.test(lead)) out.push("fv");
      out.push(/[ouw]/.test(vowels) ? "oh" : /a/.test(vowels) ? "ah" : "ee");
    }
    return out;
  }

  function scheduleSpeech(tl, rig, words, T, rand) {
    const p = rig.p;
    let mouth = "rest";
    const set = (value, t) => {
      if (value === mouth || t < 0 || t >= T) return;
      tl.set(p, { viseme: value }, t);
      mouth = value;
    };
    words.forEach((w, index) => {
      const start = num(w.start, 0);
      const end = Math.max(start + 0.06, num(w.end, start + 0.2));
      const shapes = visemesOf(w.word, rand);
      const step = (end - start) / shapes.length;
      shapes.forEach((shape, i) => set(shape, start + i * step));
      const next = words[index + 1];
      if (!next || num(next.start, end) - end > 0.12) set("rest", end);
      else set("mbp", end - Math.min(0.04, step * 0.3));
      // A small nod lands the stress of a long word.
      if (end - start > 0.35 && end < T) {
        fromTo(tl, p, { nod: 0 }, { nod: between(rand, 1.5, 3), duration: 0.14, ease: "power1.out", yoyo: true, repeat: 1 }, start);
      }
    });
  }

  function scheduleEnvelope(tl, rig, envelope, T) {
    const fps = num(envelope.fps, 30);
    const values = Array.isArray(envelope.values) ? envelope.values : [];
    let mouth = "rest";
    values.forEach((level, i) => {
      const t = i / fps;
      if (t >= T) return;
      const v = num(level, 0);
      let shape;
      if (v < 0.12) shape = "rest";
      else if (v < 0.32) shape = i % 2 ? "mbp" : "ee";
      else if (v < 0.6) shape = i % 3 ? "ee" : "ah";
      else shape = i % 2 ? "ah" : "oh";
      // Hold a shape for at least two frames or the mouth buzzes.
      if (shape !== mouth && (i % 2 === 0 || shape === "rest")) {
        tl.set(rig.p, { viseme: shape }, t);
        mouth = shape;
      }
    });
  }

  function scheduleFlap(tl, rig, from, T, rand) {
    let t = from;
    const cycle = ["ah", "ee", "oh", "mbp", "ah", "ee"];
    while (t < T - 0.2) {
      const phrase = between(rand, 1.2, 3.2);
      const stop = Math.min(T - 0.2, t + phrase);
      while (t < stop) {
        tl.set(rig.p, { viseme: cycle[Math.floor(rand() * cycle.length) % cycle.length] }, t);
        t += between(rand, 0.09, 0.16);
      }
      tl.set(rig.p, { viseme: "rest" }, t);
      t += between(rand, 0.25, 0.6);
    }
  }

  // ------------------------------------------------------------------------
  // add / apply
  // ------------------------------------------------------------------------

  function add(tl, entry, meta, spec, arrived, rand) {
    const root = entry.body.querySelector("g.char") || entry.item.querySelector("g.char");
    if (!root || !spec.characterRig) return;
    let start = {};
    try {
      start = JSON.parse(root.getAttribute("data-char") || "{}");
    } catch (error) {
      start = {};
    }
    const T = spec.seconds;
    const rig = {
      root,
      table: spec.characterRig,
      start,
      full: start.framing === "full",
      joints: jointsOf(root),
      hands: { L: byAttr(root.querySelector('[data-joint="handL"]'), "data-hand"), R: byAttr(root.querySelector('[data-joint="handR"]'), "data-hand") },
      faces: byAttr(root, "data-face"),
      visemes: byAttr(root, "data-viseme"),
      emotes: byAttr(root, "data-emote"),
      props: byAttr(root, "data-prop"),
      breath: root.querySelector('[data-part="breath"]'),
      seat: root.querySelector('[data-part="seat"]'),
      upper: { L: root.querySelector('[data-joint="armL"] > [data-seg="upper"]'), R: root.querySelector('[data-joint="armR"] > [data-seg="upper"]') },
      phase: [between(rand, 0, TAU), between(rand, 0, TAU), between(rand, 0, TAU)],
      last: {},
    };
    rig.p = {
      ...poseValues(rig, start.pose),
      face: start.face || "neutral",
      emote: start.emote || "none",
      prop: start.prop || "none",
      viseme: "rest",
      lid: 1,
      nod: 0,
      walk: 0,
      clock: 0,
    };
    const p = rig.p;
    fromTo(tl, p, { clock: 0 }, { clock: T, duration: T, ease: "none" }, 0);

    // Blinks: every 2-5 s, now and then a double.
    if (meta.blink !== false) {
      let t = between(rand, 0.4, 1.6);
      while (t < T - 0.2) {
        fromTo(tl, p, { lid: 1 }, { lid: 0.08, duration: 0.06, ease: "power1.in", yoyo: true, repeat: 1 }, t);
        if (rand() < 0.15 && t + 0.3 < T) {
          fromTo(tl, p, { lid: 1 }, { lid: 0.08, duration: 0.06, ease: "power1.in", yoyo: true, repeat: 1 }, t + 0.22);
        }
        t += between(rand, 2, 5);
      }
    }

    const words = Array.isArray(meta.speech)
      ? meta.speech.filter((w) => w && Number.isFinite(Number(w.start)))
      : [];
    let acting = Array.isArray(meta.acting) ? meta.acting.slice() : [];
    if (meta.gestures === "auto" && meta.talk) {
      acting = acting.concat(autoGestures(words, T, arrived, rand));
    } else if (Array.isArray(meta.gestures)) {
      acting = acting.concat(meta.gestures);
    }

    // Walking: while the item travels, or between walk beats.
    if (meta.travel && rig.full) {
      const from = Math.min(Math.max(arrived, clamp(num(meta.travel.from, 0.2), 0, 1) * T), Math.max(0, T - 0.5));
      const to = Math.min(T, Math.max(from + 0.2, clamp(num(meta.travel.to, 0.9), 0, 1) * T));
      fromTo(tl, p, { walk: 0 }, { walk: 1, duration: 0.2, ease: "power1.in" }, from);
      fromTo(tl, p, { walk: 1 }, { walk: 0, duration: 0.25, ease: "power1.out" }, Math.max(from + 0.2, to - 0.2));
    }

    scheduleActing(tl, rig, acting, T, arrived);

    if (meta.talk) {
      if (words.length) scheduleSpeech(tl, rig, words, T, rand);
      else if (meta.envelope && Array.isArray(meta.envelope.values)) scheduleEnvelope(tl, rig, meta.envelope, T);
      else scheduleFlap(tl, rig, Math.max(0.2, arrived * 0.5), T, rand);
    }
    rigs.push(rig);
  }

  const setOnce = (rig, key, value, write) => {
    if (rig.last[key] === value) return;
    rig.last[key] = value;
    write(value);
  };

  const show = (map, wanted) => {
    for (const [name, el] of Object.entries(map)) {
      el.style.display = name === wanted ? "" : "none";
    }
  };

  function place(joint, deg, oy) {
    if (!joint) return;
    const y = oy === undefined ? joint.oy : oy;
    joint.el.setAttribute("transform", `translate(${joint.ox} ${y.toFixed(2)}) rotate(${deg.toFixed(2)})`);
  }

  function applyRig(rig) {
    const p = rig.p;
    const c = p.clock;
    const [ph0, ph1, ph2] = rig.phase;
    const J = rig.joints;
    const walk = p.walk;
    const stride = Math.sin(TAU * 1.7 * c);

    // Idle layer: breathing, head sway, weight shift. Always on.
    const breath = 0.011 * Math.sin(TAU * c / 3.4 + ph0);
    const sway = 1.3 * Math.sin(TAU * c / 5.3 + ph1);
    const shift = 0.8 * Math.sin(TAU * c / 7.1 + ph2) + walk * 2;
    const bob = walk * Math.abs(Math.sin(TAU * 1.7 * c)) * -6;
    if (rig.breath) {
      const pivot = Number(rig.breath.getAttribute("data-pivot"));
      rig.breath.setAttribute("transform",
        `translate(0 ${bob.toFixed(2)}) scale(1 ${(1 + breath).toFixed(4)}) translate(0 ${-pivot})`);
    }
    place(J.lean, p.lean + shift);
    place(J.head, p.head + p.nod + sway);

    for (const side of ["L", "R"]) {
      const s = side === "L" ? 1 : -1;
      const f = p[`f${side}`];
      // Arms swing against the stride when walking, and the waving forearm
      // rocks about the elbow.
      const swing = walk * 16 * stride * (side === "L" ? 1 : -1);
      const waveRock = side === "R" ? p.wave * 20 * Math.sin(TAU * 2.2 * c) : 0;
      place(J[`arm${side}`], s * (p[`arm${side}`] + swing));
      place(J[`fore${side}`], s * (p[`fore${side}`] + waveRock), rig.table.UPPER * f);
      place(J[`hand${side}`], s * p[`hand${side}`]);
      const upper = rig.upper[side];
      if (upper) upper.setAttribute("height", (rig.table.UPPER * f + 34).toFixed(2));
      setOnce(rig, `shape${side}`, p[`shape${side}`], (v) => show(rig.hands[side], v));
    }

    if (rig.full) {
      const legSwing = walk * 22 * stride;
      place(J.hipL, p.hip + legSwing);
      place(J.hipR, -p.hip - legSwing);
      place(J.kneeL, p.knee - walk * Math.max(0, 34 * Math.sin(TAU * 1.7 * c + 1.2)));
      place(J.kneeR, -p.knee - walk * Math.max(0, -34 * Math.sin(TAU * 1.7 * c + 1.2)));
      if (rig.seat) setOnce(rig, "sit", p.sit.toFixed(2), (v) => rig.seat.setAttribute("transform", `translate(0 ${v})`));
    }

    setOnce(rig, "face", p.face, (v) => show(rig.faces, v));
    setOnce(rig, "emote", p.emote, (v) => show(rig.emotes, v));
    setOnce(rig, "prop", p.prop, (v) => show(rig.props, v));
    setOnce(rig, "mouth", `${p.face}|${p.viseme}`, () => {
      for (const [name, el] of Object.entries(rig.faces)) {
        const rest = el.querySelector(".mouth-rest");
        if (rest) rest.style.display = name === p.face && p.viseme !== "rest" ? "none" : "";
      }
      show(rig.visemes, p.viseme);
    });
    setOnce(rig, "lid", p.lid.toFixed(3), (v) => {
      for (const el of Object.values(rig.faces)) {
        const eyes = el.querySelector(".eyes");
        if (!eyes) continue;
        const cy = Number(eyes.getAttribute("data-cy"));
        eyes.setAttribute("transform", `translate(0 ${cy}) scale(1 ${v}) translate(0 ${-cy})`);
      }
    });

    // Emotes that live: stars twinkle, pain lines flicker, sweat runs.
    const live = rig.emotes[p.emote];
    if (live) {
      live.querySelectorAll("[data-twinkle]").forEach((el) => {
        const i = Number(el.getAttribute("data-twinkle"));
        const k = 0.65 + 0.35 * Math.sin(TAU * 1.6 * c + i * 1.9);
        el.style.transformBox = "fill-box";
        el.style.transformOrigin = "center";
        el.style.transform = `scale(${k.toFixed(3)}) rotate(${(20 * Math.sin(TAU * 0.5 * c + i)).toFixed(1)}deg)`;
      });
      if (p.emote === "pain" || p.emote === "anger") {
        live.style.opacity = (0.45 + 0.55 * (0.5 + 0.5 * Math.sin(TAU * 5 * c))).toFixed(3);
      } else {
        live.style.opacity = "";
      }
      live.querySelectorAll("[data-drip]").forEach((el) => {
        const cycle = (c * 0.7) % 1;
        el.setAttribute("transform", `translate(0 ${(cycle * 26).toFixed(1)})`);
        el.style.opacity = (1 - cycle * cycle).toFixed(3);
      });
    }
  }

  /** Spinning parts on anything on stage (a clock's hands, a fan, a gear):
   * data-spin is degrees per second, data-step makes it tick instead. */
  function applySpinners(time) {
    document.querySelectorAll("#stage [data-spin]").forEach((el) => {
      const rate = Number(el.getAttribute("data-spin")) || 0;
      const step = Number(el.getAttribute("data-step")) || 0;
      const base = Number(el.getAttribute("data-angle")) || 0;
      let angle = base + rate * time;
      if (step > 0) angle = base + Math.floor((rate * time) / step) * step;
      const ox = el.getAttribute("data-ox") || 0;
      const oy = el.getAttribute("data-oy") || 0;
      el.setAttribute("transform", `rotate(${angle.toFixed(2)} ${ox} ${oy})`);
    });
  }

  function apply(time) {
    for (const rig of rigs) applyRig(rig);
    applySpinners(num(time, rigs.length ? rigs[0].p.clock : 0));
  }

  /** Each rig's proxy values: what a render prints with "probe" set. */
  const snapshot = () => rigs.map((rig) => ({ ...rig.p }));

  window.__characterMotion = { add, apply, reset, snapshot, visemesOf, version: 1 };
})();
