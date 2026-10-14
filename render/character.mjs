/**
 * A rigged character for doodle scenes: clean outlines, flat fills, and every
 * moving part in its own group, so character_motion.js can bend it at the
 * joints instead of only sliding the whole drawing about.
 *
 * The figure in render.mjs is a pen sketch - loose strokes with no joints - and
 * stays exactly as it was. This is the other kind of person: the presenter of a
 * stock illustration sheet, in a suit or a sweater, who points, explains,
 * holds a pointer, clutches a sore stomach, and moves their mouth as they talk.
 *
 * Everything is drawn in one local space, then placed on the stage with a
 * single translate+scale:
 *
 *   neck base at (0, 0), head centre (0, -92), shoulders at (+-74, 34),
 *   bust cut at y = 230, hips at y = 214 and feet near y = 465 in full framing.
 *
 * The rig is a tree of <g data-joint> groups. Each carries its pivot in
 * data-ox / data-oy and is drawn as translate(ox oy) rotate(angle), so the
 * static render and the animated one write the very same transform. Arms are
 * two capsules (upper arm, forearm) and a hand; an arm coming towards the
 * camera is foreshortened by shortening the upper-arm capsule (`f` below).
 *
 * Discrete things - which hand shape, which face, which mouth shape, which
 * emote - are sibling groups of which exactly one is displayed. The motion
 * code flips `display`; nothing is ever re-drawn in the page.
 */

const LINE = "#2b2b2b";
const SW = 3.2;
const MOUTH = "#8a3b3b";
const RED = "#e5484d";

/* Local geometry, in the character's own units. */
const HEAD_Y = -92;
const NECK_PIVOT = -40;
const SHOULDER = { x: 74, y: 34 };
const UPPER = 100;
const FORE = 92;
const BUST_CUT = 230;
const HIP = { x: 36, y: 214 };
const THIGH = 120;
const SHIN = 118;
const BUST_BOX = { top: -168, bottom: BUST_CUT };
const FULL_BOX = { top: -168, bottom: 468 };

const HAND_SCALE = 1.35;
const f1 = (v) => Math.round(v * 10) / 10;
const num = (value, fallback) => (Number.isFinite(Number(value)) ? Number(value) : fallback);

/* Arms are [shoulder, elbow, wrist, hand shape, upper-arm length factor].
 * Angles are degrees measured OUTWARD from hanging straight down: 90 is out
 * to the side, 180 straight up, negative swings the limb across the body.
 * The same numbers mean the mirror-image move on the other side.
 *
 * Optional `legs: [hip, knee]` folds the legs the same way (full framing
 * only), and `sit` drops the whole figure that many units so a folded figure
 * still rests on the ground line. */
const LOTUS = { legs: [82, -158], sit: 188 };
const POSES = {
  stand: { L: [6, 4, 0, "open"], R: [6, 4, 0, "open"] },
  explain: { L: [6, 4, 0, "open"], R: [20, 100, -10, "palm"], head: 3 },
  "point-up": { L: [6, 4, 0, "open"], R: [10, 158, 0, "point"], head: -2 },
  "point-side": { L: [6, 4, 0, "open"], R: [75, 10, 0, "point"], head: 6 },
  pointer: { L: [6, 4, 0, "open"], R: [35, 70, 40, "hold"], head: 4 },
  present: { L: [6, 4, 0, "open"], R: [60, 25, -10, "palm"], head: 5 },
  show: { L: [6, 4, 0, "open"], R: [18, 125, 0, "hold", 0.75], head: 3 },
  cheer: { L: [150, 15, 0, "palm"], R: [150, 15, 0, "palm"], head: 0 },
  fists: { L: [25, -115, 0, "fist"], R: [25, -115, 0, "fist"] },
  think: { L: [6, 4, 0, "open"], R: [-5, -155, 10, "fist", 0.55], head: -6 },
  shrug: { L: [40, 80, -15, "palm", 0.8], R: [40, 80, -15, "palm", 0.8], head: 7 },
  wave: { L: [6, 4, 0, "open"], R: [120, 30, 0, "palm"], head: 4 },
  "arms-crossed": { L: [15, -120, 0, "fist", 0.7], R: [15, -120, 0, "fist", 0.7] },
  "hands-on-hips": { L: [35, -75, 0, "fist"], R: [35, -75, 0, "fist"] },
  namaste: { L: [5, -130, 0, "palm", 0.6], R: [5, -130, 0, "palm", 0.6] },
  "pain-head": { L: [6, 4, 0, "open"], R: [150, 57, 0, "palm", 0.6], head: 8 },
  "pain-stomach": { L: [10, -95, 0, "open", 0.85], R: [10, -84, 0, "palm", 0.8], head: -4 },
  "pain-shoulder": { L: [6, 4, 0, "open"], R: [-20, -100, 0, "palm", 0.55], head: -8 },
  "pain-back": { L: [6, 4, 0, "open"], R: [25, -41, 0, "fist"], lean: -3, head: 5 },
  // Seated cross-legged, hands resting in the lap (dhyana mudra).
  meditate: { L: [8, -72, 10, "palm", 0.9], R: [8, -72, 10, "palm", 0.9], head: 0, ...LOTUS },
  // One hand raised, palm out (abhaya mudra), the other in the lap.
  blessing: { L: [8, -72, 10, "palm", 0.9], R: [4, 160, -14, "palm", 0.7], head: 2 },
  // The same blessing, seated.
  "blessing-seated": { L: [8, -72, 10, "palm", 0.9], R: [4, 160, -14, "palm", 0.7], head: 2, ...LOTUS },
  // Both hands out in front at the waist - over a laptop, a desk, a bowl.
  typing: { L: [14, -98, 4, "open", 0.72], R: [14, -98, 4, "open", 0.72], head: 6 },
  offer: { L: [14, -98, 4, "palm", 0.72], R: [14, -98, 4, "palm", 0.72], head: 4 },
  facepalm: { L: [6, 4, 0, "open"], R: [-8, -162, 0, "palm", 0.5], head: 10 },
  tired: { L: [2, 2, 0, "open"], R: [2, 2, 0, "open"], head: 12, lean: 3 },
  // A mug to the lips; the wrist turns so the mug stands upright.
  sip: { L: [6, 4, 0, "open"], R: [10, -150, -40, "hold", 0.55], head: -3 },
  carry: { L: [6, 4, 0, "open"], R: [4, 2, 0, "hold"], head: 2 },
  read: { L: [16, -112, 0, "hold", 0.7], R: [16, -112, 0, "hold", 0.7], head: 9 },
  "phone-call": { L: [6, 4, 0, "open"], R: [-6, -165, -10, "hold", 0.5], head: -6 },
};

/* The face and the emote a pose brings with it, unless the plan names one.
 * A pose without an entry hands the face back to the character's own. */
const POSE_MOOD = {
  pointer: { prop: "pointer" },
  cheer: { face: "grin", emote: "sparkle" },
  think: { face: "think" },
  shrug: { face: "worry" },
  "pain-head": { face: "pain", emote: "pain" },
  "pain-stomach": { face: "pain", emote: "pain" },
  "pain-shoulder": { face: "pain", emote: "pain" },
  "pain-back": { face: "pain", emote: "pain" },
  meditate: { face: "serene" },
  blessing: { face: "serene" },
  "blessing-seated": { face: "serene" },
  typing: { prop: "laptop" },
  facepalm: { face: "stressed" },
  tired: { face: "sleepy" },
  sip: { prop: "coffee" },
  carry: { prop: "briefcase" },
  read: { prop: "book" },
  "phone-call": { prop: "phone" },
};

const HANDS = ["open", "palm", "fist", "point", "hold"];
const VISEMES = ["rest", "mbp", "ee", "ah", "oh", "fv"];
const EMOTES = ["none", "pain", "sparkle", "sweat", "question", "idea", "love", "anger", "zzz", "shock"];
// Held in the right hand, they turn with it.
const HAND_PROPS = ["pointer", "mic", "phone", "coffee", "briefcase", "book", "mala", "clipboard"];
// Set in front of the body (on a desk, in the lap): they stay upright.
const BODY_PROPS = ["laptop", "bowl", "lotus"];
const PROPS = ["none", ...HAND_PROPS, ...BODY_PROPS];
const BUILDS = ["man", "woman", "child", "teen", "elder", "elder-woman", "monk"];
const HAIRS = ["short", "side-part", "long", "bob", "bun", "ponytail", "bald",
  "shaved", "ushnisha", "curly", "spiky", "topknot"];
const OUTFITS = ["suit", "sweater", "shirt", "hoodie", "kurta", "saree",
  "robe", "blazer", "tshirt", "formal", "labcoat"];
const BEARDS = ["none", "stubble", "moustache", "short", "long"];
const ACCESSORIES = ["badge", "bindi", "tilak", "urna", "earrings", "beads", "headset", "halo"];
const FRAMINGS = ["bust", "full"];

/* eyes, brows, rest mouth, and whether cheeks flush. */
const FACES = {
  neutral: { eyes: "dot", brows: "flat", mouth: "neutral" },
  smile: { eyes: "dot", brows: "flat", mouth: "smile" },
  grin: { eyes: "happy", brows: "raised", mouth: "grin", blush: true },
  worry: { eyes: "dot", brows: "worried", mouth: "wavy" },
  pain: { eyes: "squeeze", brows: "worried", mouth: "grimace" },
  shock: { eyes: "wide", brows: "raised", mouth: "o" },
  think: { eyes: "dot", brows: "think", mouth: "side" },
  sad: { eyes: "dot", brows: "worried", mouth: "frown" },
  proud: { eyes: "happy", brows: "flat", mouth: "smile", blush: true },
  angry: { eyes: "dot", brows: "angry", mouth: "frown" },
  serene: { eyes: "closed", brows: "flat", mouth: "smile" },
  stressed: { eyes: "wide", brows: "worried", mouth: "grimace" },
  sleepy: { eyes: "half", brows: "flat", mouth: "neutral" },
  laugh: { eyes: "happy", brows: "raised", mouth: "laugh", blush: true },
};

const BUILD_DEFAULTS = {
  man: { hair: "side-part", outfit: "suit", hairColor: "#5f5f66" },
  woman: { hair: "long", outfit: "sweater", hairColor: "#8a6a58" },
  child: { hair: "short", outfit: "hoodie", hairColor: "#4d4038", head: 1.14, body: 0.86 },
  teen: { hair: "spiky", outfit: "tshirt", hairColor: "#3b302a", head: 1.06 },
  elder: { hair: "bald", outfit: "kurta", hairColor: "#c9c9c9", glasses: true },
  "elder-woman": { hair: "bun", outfit: "saree", hairColor: "#d4d4d4", glasses: true },
  monk: { hair: "shaved", outfit: "robe", hairColor: "#3a3a3a", skin: "tan" },
};

/* Each outfit comes in a few colourways; `variant` picks one (wrapping), so
 * two office workers in shirts need not be twins. The first is the default. */
const OUTFIT_COLORS = {
  suit: [
    { top: "#b9b9bd", shirt: "#ffffff", tie: "#2f6fd6", pants: "#5b5f6b" },
    { top: "#34405a", shirt: "#ffffff", tie: "#c0392b", pants: "#2b3446" },
    { top: "#4a4a50", shirt: "#dfe9f7", tie: "#7a2e44", pants: "#3a3a40" },
  ],
  sweater: [
    { top: "#f4b5b0", shirt: "#f4b5b0", tie: null, pants: "#5b6b8c" },
    { top: "#e8b84a", shirt: "#e8b84a", tie: null, pants: "#4b5568" },
    { top: "#4fa3a5", shirt: "#4fa3a5", tie: null, pants: "#3d4658" },
  ],
  shirt: [
    { top: "#ffffff", shirt: "#ffffff", tie: null, pants: "#4b5568" },
    { top: "#a9cbef", shirt: "#a9cbef", tie: null, pants: "#3d4658" },
    { top: "#bfe3cf", shirt: "#bfe3cf", tie: null, pants: "#5b4e44" },
  ],
  hoodie: [
    { top: "#8fb3e0", shirt: "#8fb3e0", tie: null, pants: "#4b5568" },
    { top: "#9a9aa2", shirt: "#9a9aa2", tie: null, pants: "#2f3440" },
    { top: "#8e3b46", shirt: "#8e3b46", tie: null, pants: "#3a3a40" },
    { top: "#2f3136", shirt: "#2f3136", tie: null, pants: "#4b5568" },
  ],
  kurta: [
    { top: "#f3e3c3", shirt: "#f3e3c3", tie: null, pants: "#fbfaf6" },
    { top: "#a9cbef", shirt: "#a9cbef", tie: null, pants: "#fbfaf6" },
    { top: "#8e3b46", shirt: "#8e3b46", tie: null, pants: "#f3e3c3" },
  ],
  saree: [
    { top: "#e8a33d", shirt: "#c0392b", tie: null, pants: "#e8a33d" },
    { top: "#2a9d8f", shirt: "#e76f8a", tie: null, pants: "#2a9d8f" },
    { top: "#6c4ab6", shirt: "#e8b84a", tie: null, pants: "#6c4ab6" },
  ],
  // shirt is the sash across the chest.
  robe: [
    { top: "#e8892b", shirt: "#c96a14", tie: null, pants: "#e8892b" },
    { top: "#8e2c3a", shirt: "#e0a43a", tie: null, pants: "#8e2c3a" },
    { top: "#c9a24a", shirt: "#a8822e", tie: null, pants: "#c9a24a" },
  ],
  // shirt is the tee under the jacket.
  blazer: [
    { top: "#2f3d5c", shirt: "#ffffff", tie: null, pants: "#3a4252" },
    { top: "#c8b392", shirt: "#2f3136", tie: null, pants: "#4b4136" },
    { top: "#7d8590", shirt: "#a9cbef", tie: null, pants: "#3a3a40" },
  ],
  // shirt is the small chest logo.
  tshirt: [
    { top: "#2a9d8f", shirt: "#ffffff", tie: null, pants: "#3d4658" },
    { top: "#2f3136", shirt: "#e8b84a", tie: null, pants: "#5b6b8c" },
    { top: "#e8b84a", shirt: "#2f3136", tie: null, pants: "#3d4658" },
    { top: "#d9534f", shirt: "#ffffff", tie: null, pants: "#2f3440" },
  ],
  formal: [
    { top: "#cfe0f5", shirt: "#cfe0f5", tie: "#2b3a67", pants: "#2f3440" },
    { top: "#ffffff", shirt: "#ffffff", tie: "#8e2c3a", pants: "#3a3a40" },
    { top: "#e9e4f5", shirt: "#e9e4f5", tie: "#4a4a50", pants: "#4b5568" },
  ],
  // shirt (and tie) show at the open coat's neck.
  labcoat: [
    { top: "#fbfbfb", shirt: "#a9cbef", tie: "#2b3a67", pants: "#4b5568" },
    { top: "#fbfbfb", shirt: "#7fc8a9", tie: null, pants: "#3d4658" },
  ],
};

const SKINS = {
  fair: "#fff4ea", light: "#fde7d6", medium: "#e8b894", tan: "#c98f64", deep: "#8d5a3b",
};

let CLIP_SERIAL = 0;

const stroke = (width = SW, color = LINE) =>
  `stroke="${color}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"`;
const shape = (tag, attrs, fill, width = SW) =>
  `<${tag} ${attrs} fill="${fill}" ${stroke(width)}/>`;
const line = (d, width = SW, color = LINE) => `<path d="${d}" fill="none" ${stroke(width, color)}/>`;
const hidden = (on) => (on ? "" : ` style="display:none"`);

/** translate(ox oy) rotate(a), with the pivot recorded for the animator. */
const joint = (name, ox, oy, angle, inner) =>
  `<g data-joint="${name}" data-ox="${f1(ox)}" data-oy="${f1(oy)}" ` +
  `transform="translate(${f1(ox)} ${f1(oy)}) rotate(${f1(angle)})">${inner}</g>`;

// ---------------------------------------------------------------------------
// hands and props (hand-local: the wrist at 0,0, fingers towards +y)
// ---------------------------------------------------------------------------

function handShape(kind, skin) {
  const fist = shape("ellipse", `cx="0" cy="13" rx="14" ry="13"`, skin) +
    line("M -8 10 Q -2 14 5 10 M -7 17 Q -1 21 6 17", SW * 0.6);
  switch (kind) {
    case "palm": {
      const fingers = [-26, -9, 8, 25]
        .map((a) => shape("rect",
          `x="-4.2" y="0" width="8.4" height="18" rx="4.2" transform="translate(0 14) rotate(${a}) translate(0 8)"`,
          skin, SW * 0.8))
        .join("");
      const thumb = shape("rect",
        `x="-4.2" y="0" width="8.4" height="15" rx="4.2" transform="translate(-6 10) rotate(62)"`,
        skin, SW * 0.8);
      return fingers + thumb + shape("ellipse", `cx="0" cy="14" rx="13" ry="12"`, skin);
    }
    case "fist":
    case "hold":
      return fist;
    case "point":
      return shape("rect", `x="1" y="10" width="9" height="36" rx="4.5"`, skin, SW * 0.85) + fist;
    case "open":
    default:
      return shape("rect", `x="-4.5" y="0" width="9" height="16" rx="4.5" transform="translate(-9 8) rotate(28)"`,
        skin, SW * 0.8) +
        shape("ellipse", `cx="0" cy="15" rx="12" ry="16"`, skin) +
        line("M -4 22 L -4 29 M 3 23 L 3 30", SW * 0.55);
  }
}

function prop(kind) {
  switch (kind) {
    case "pointer":
      return `<g data-part="prop">${line("M 2 -18 L 2 146", 4, "#8b5a2b")}` +
        shape("circle", `cx="2" cy="148" r="4"`, "#d9534f", SW * 0.5) + `</g>`;
    case "mic":
      return `<g data-part="prop">` +
        shape("rect", `x="-6" y="-8" width="12" height="54" rx="5"`, "#3b3b40") +
        shape("circle", `cx="0" cy="58" r="15"`, "#9aa0a8") +
        line("M -10 52 L 10 52 M -12 60 L 12 60", SW * 0.5) + `</g>`;
    case "phone":
      return `<g data-part="prop">` +
        shape("rect", `x="-15" y="4" width="30" height="52" rx="5"`, "#2f3136") +
        shape("rect", `x="-11" y="9" width="22" height="40" rx="2"`, "#8ec5ff", SW * 0.5) + `</g>`;
    case "coffee":
      // Its rim faces the fingers: upright when the hand is raised to the lips.
      return `<g data-part="prop">` +
        shape("path", `d="M 15 2 C 30 2 30 22 15 22"`, "none", SW * 0.9) +
        shape("path", `d="M -15 -8 L 15 -8 L 13 34 L -13 34 Z"`, "#ffffff") +
        shape("rect", `x="-15" y="24" width="30" height="7"`, "#c96a14", SW * 0.5) +
        line("M -5 44 q 4 6 0 12 M 5 42 q 4 6 0 12", SW * 0.6, "#9aa0a8") + `</g>`;
    case "briefcase":
      return `<g data-part="prop">` +
        shape("path", `d="M -12 22 L -12 12 L 12 12 L 12 22"`, "none", SW * 0.9) +
        shape("rect", `x="-30" y="20" width="60" height="42" rx="5"`, "#7a4b2a") +
        line("M -30 36 L 30 36", SW * 0.6) +
        shape("rect", `x="-5" y="32" width="10" height="8" rx="1.5"`, "#e0a43a", SW * 0.5) + `</g>`;
    case "book":
      return `<g data-part="prop">` +
        shape("rect", `x="-26" y="-4" width="52" height="38" rx="3"`, "#2f6fd6") +
        shape("rect", `x="-22" y="0" width="44" height="30" rx="2"`, "#fbfaf6", SW * 0.5) +
        line("M 0 0 L 0 30", SW * 0.7) +
        line("M -17 8 L -5 8 M -17 15 L -5 15 M 5 8 L 17 8 M 5 15 L 17 15", SW * 0.4) + `</g>`;
    case "mala": {
      const beads = Array.from({ length: 14 }, (_, i) => {
        const a = (i / 14) * Math.PI * 2;
        return shape("circle", `cx="${f1(Math.sin(a) * 11)}" cy="${f1(36 + Math.cos(a) * 24)}" r="3.6"`,
          "#8b5a2b", SW * 0.4);
      }).join("");
      return `<g data-part="prop">${beads}` +
        shape("circle", `cx="0" cy="64" r="5"`, "#c0392b", SW * 0.5) + `</g>`;
    }
    case "clipboard":
      return `<g data-part="prop">` +
        shape("rect", `x="-22" y="0" width="44" height="58" rx="4"`, "#b07a45") +
        shape("rect", `x="-17" y="7" width="34" height="46" rx="2"`, "#ffffff", SW * 0.5) +
        shape("rect", `x="-9" y="-4" width="18" height="9" rx="2"`, "#9aa0a8", SW * 0.6) +
        line("M -12 18 L 12 18 M -12 27 L 12 27 M -12 36 L 6 36", SW * 0.45) + `</g>`;
    default:
      return "";
  }
}

/* Props set in front of the body in body space: a laptop on a desk, a bowl
 * or a lotus in the lap. `full` adds the desk the laptop stands on. */
function bodyProp(kind, full) {
  switch (kind) {
    case "laptop":
      return (full
        ? shape("rect", `x="-170" y="214" width="340" height="20" rx="4"`, "#b07a45") +
          shape("rect", `x="-150" y="234" width="18" height="234"`, "#8b5a2b") +
          shape("rect", `x="132" y="234" width="18" height="234"`, "#8b5a2b")
        : "") +
        // The lid seen from behind, the base's front edge under it.
        shape("path", `d="M -96 214 L 96 214 L 104 226 L -104 226 Z"`, "#9aa0a8") +
        shape("rect", `x="-84" y="112" width="168" height="104" rx="8"`, "#c7ccd3") +
        shape("circle", `cx="0" cy="162" r="11"`, "#ffffff", SW * 0.6);
    case "bowl":
      return shape("path", `d="M -46 168 L 46 168 C 44 206 22 220 0 220 C -22 220 -44 206 -46 168 Z"`, "#5a3a26") +
        shape("ellipse", `cx="0" cy="168" rx="46" ry="7"`, "#3b2a1e", SW * 0.7);
    case "lotus": {
      const petal = (a, fill) =>
        shape("path", `d="M 0 200 C -16 186 -14 160 0 146 C 14 160 16 186 0 200 Z"`, fill, SW * 0.8)
          .replace("<path", `<path transform="rotate(${a} 0 200)"`);
      return petal(-62, "#f7b3c8") + petal(62, "#f7b3c8") + petal(-32, "#f59ab5") +
        petal(32, "#f59ab5") + petal(0, "#ffc4d6") +
        shape("ellipse", `cx="0" cy="204" rx="40" ry="8"`, "#6fb36f", SW * 0.7);
    }
    default:
      return "";
  }
}

// ---------------------------------------------------------------------------
// arms and legs
// ---------------------------------------------------------------------------

/** One arm, shoulder to fingertips. `side` is +1 for the screen-left arm and
 * -1 for the screen-right one: a positive (outward) angle is a clockwise turn
 * on the left and an anticlockwise one on the right. */
function arm(name, side, spec, colors, props, startProp) {
  const [a, e, w, hand, f = 1] = spec;
  const upper = UPPER * f;
  const sleeve = colors.sleeve;
  const fore = colors.forearm;
  const cuff = colors.cuff
    ? shape("rect", `x="-14" y="${FORE - 12}" width="28" height="12" rx="4"`, colors.cuff, SW * 0.8)
    : "";
  const hands = HANDS.map((kind) =>
    `<g data-hand="${kind}"${hidden(kind === hand)}>${handShape(kind, colors.skin)}</g>`
  ).join("");
  // The screen-left hand is the right one mirrored, so thumbs sit the same way.
  const held = (props || []).map((kind) =>
    `<g data-prop="${kind}"${hidden(kind === startProp)}>${prop(kind)}</g>`).join("");
  const handInner = `<g transform="scale(${HAND_SCALE})">` + held +
    (side > 0 ? `<g transform="scale(-1 1)">${hands}</g>` : hands) + `</g>`;
  const handGroup = joint(`hand${name}`, 0, FORE, side * w, handInner);
  const foreGroup = joint(`fore${name}`, 0, upper, side * e,
    shape("rect", `data-seg="fore" x="-15" y="-15" width="30" height="${FORE + 15}" rx="15"`, fore) +
    cuff + handGroup);
  return joint(`arm${name}`, -side * SHOULDER.x, SHOULDER.y, side * a,
    shape("rect", `data-seg="upper" x="-17" y="-17" width="34" height="${f1(upper + 34)}" rx="17"`, sleeve) +
    foreGroup);
}

function leg(name, side, colors, spec) {
  const [hip, knee] = spec || [0, 0];
  const shoe = shape("ellipse", `cx="${-side * 6}" cy="${SHIN + 4}" rx="26" ry="12"`, colors.shoe);
  const shin = joint(`knee${name}`, 0, THIGH, side * knee,
    shape("rect", `x="-20" y="-20" width="40" height="${SHIN + 20}" rx="18"`, colors.pants) + shoe);
  return joint(`hip${name}`, -side * HIP.x, HIP.y, side * hip,
    shape("rect", `x="-23" y="-23" width="46" height="${THIGH + 23}" rx="20"`, colors.pants) + shin);
}

// ---------------------------------------------------------------------------
// torso and outfit
// ---------------------------------------------------------------------------

function torso(outfit, colors, bottom) {
  const body =
    `M -18 -2 C -40 4 -70 8 -82 26 C -94 44 -96 90 -95 ${bottom} ` +
    `L 95 ${bottom} C 96 90 94 44 82 26 C 70 8 40 4 18 -2 Z`;
  let out = shape("path", `d="${body}"`, colors.top);
  switch (outfit) {
    case "suit":
      out += shape("path", `d="M -19 -2 L 19 -2 L 0 70 Z"`, colors.shirt);
      if (colors.tie) {
        out += shape("path", `d="M -6 4 L 6 4 L 4 14 L -4 14 Z"`, colors.tie, SW * 0.8);
        out += shape("path", `d="M -4 14 L 4 14 L 8 56 L 0 66 L -8 56 Z"`, colors.tie, SW * 0.8);
      }
      out += line(`M -19 -2 L -30 30 L -12 34 L 0 72 M 19 -2 L 30 30 L 12 34 L 0 72`, SW * 0.9);
      out += line(`M 0 72 L 0 ${bottom}`, SW * 0.8);
      out += shape("circle", `cx="6" cy="120" r="3"`, LINE, 0) + shape("circle", `cx="6" cy="160" r="3"`, LINE, 0);
      break;
    case "sweater":
      out += line("M -22 -1 C -12 16 12 16 22 -1", SW * 0.9);
      out += line("M -26 4 C -14 24 14 24 26 4", SW * 0.6);
      break;
    case "shirt":
      out += shape("path", `d="M -19 -2 L -2 22 L -26 20 Z"`, colors.top, SW * 0.9);
      out += shape("path", `d="M 19 -2 L 2 22 L 26 20 Z"`, colors.top, SW * 0.9);
      out += line(`M 0 20 L 0 ${bottom}`, SW * 0.7);
      out += [50, 90, 130].map((y) => shape("circle", `cx="-6" cy="${y}" r="2.6"`, LINE, 0)).join("");
      break;
    case "hoodie":
      out += line("M -30 2 C -26 30 26 30 30 2", SW * 0.9);
      out += line("M -10 22 L -12 70 M 10 22 L 12 70", SW * 0.6);
      out += line("M -50 150 L 50 150 L 44 200 L -44 200 Z", SW * 0.7);
      break;
    case "kurta":
      out += line("M -16 0 C -8 12 8 12 16 0", SW * 0.8);
      out += line("M 0 8 L 0 90", SW * 0.7);
      out += [30, 55, 80].map((y) => shape("circle", `cx="0" cy="${y}" r="2.6"`, LINE, 0)).join("");
      break;
    case "saree":
      out += shape("path",
        `d="M -30 -1 C -70 20 -90 40 -92 80 L -95 ${bottom} L -40 ${bottom} C 10 150 60 60 30 -1 Z"`,
        colors.shirt, SW * 0.9);
      out += line("M -60 40 C -20 60 20 40 40 10", SW * 0.6);
      break;
    case "robe":
      // The screen-left shoulder bare, the sash running from it across to
      // the far shoulder, and a couple of folds in the cloth.
      out += shape("path",
        `d="M -18 -2 C -40 4 -70 8 -82 26 C -92 42 -95 66 -95 92 C -60 70 -20 30 18 -2 Z"`,
        colors.skin, SW * 0.9);
      out += shape("path",
        `d="M 18 -2 C -20 30 -60 70 -95 92 L -95 124 C -56 98 -12 58 40 4 Z"`,
        colors.shirt, SW * 0.9);
      out += line(`M 62 40 C 40 100 20 150 8 ${bottom}`, SW * 0.6);
      out += line(`M -40 120 C -30 150 -26 180 -28 ${bottom}`, SW * 0.5);
      break;
    case "blazer":
      out += shape("path", `d="M -24 -2 L 24 -2 L 16 ${bottom} L -16 ${bottom} Z"`, colors.shirt, SW * 0.9);
      out += line("M -20 -1 C -12 10 12 10 20 -1", SW * 0.7);
      out += shape("path", `d="M -24 -2 L -36 34 L -20 40 L -14 ${bottom} L -26 ${bottom} L -40 40 Z"`, colors.top, SW * 0.9);
      out += shape("path", `d="M 24 -2 L 36 34 L 20 40 L 14 ${bottom} L 26 ${bottom} L 40 40 Z"`, colors.top, SW * 0.9);
      out += line("M -60 120 L -36 120 M 36 120 L 60 120", SW * 0.6);
      break;
    case "tshirt":
      out += line("M -22 -1 C -12 14 12 14 22 -1", SW * 0.9);
      out += shape("circle", `cx="38" cy="60" r="11"`, colors.shirt, SW * 0.7);
      break;
    case "formal":
      out += shape("path", `d="M -19 -2 L -2 22 L -26 20 Z"`, colors.top, SW * 0.9);
      out += shape("path", `d="M 19 -2 L 2 22 L 26 20 Z"`, colors.top, SW * 0.9);
      if (colors.tie) {
        out += shape("path", `d="M -6 6 L 6 6 L 4 16 L -4 16 Z"`, colors.tie, SW * 0.8);
        out += shape("path", `d="M -4 16 L 4 16 L 9 96 L 0 108 L -9 96 Z"`, colors.tie, SW * 0.8);
      }
      out += shape("rect", `x="30" y="56" width="30" height="26" rx="3"`, colors.top, SW * 0.6);
      break;
    case "labcoat":
      out += shape("path", `d="M -19 -2 L 19 -2 L 0 84 Z"`, colors.shirt);
      if (colors.tie) {
        out += shape("path", `d="M -4 8 L 4 8 L 7 60 L 0 70 L -7 60 Z"`, colors.tie, SW * 0.7);
      }
      out += line(`M -19 -2 L -34 40 L -14 46 L 0 86 M 19 -2 L 34 40 L 14 46 L 0 86`, SW * 0.9);
      out += line(`M 0 86 L 0 ${bottom}`, SW * 0.8);
      out += shape("rect", `x="34" y="100" width="34" height="30" rx="3"`, colors.top, SW * 0.7);
      out += line("M 42 92 L 42 108", SW * 1.4, "#2f6fd6");
      break;
    default:
      break;
  }
  return out;
}

// ---------------------------------------------------------------------------
// head: hair, faces, mouth shapes, emotes
// ---------------------------------------------------------------------------

function hairBack(style, color) {
  switch (style) {
    case "long":
      return shape("path", `d="M -52 -110 C -74 -60 -72 -4 -60 20 L -32 20 C -38 -6 -42 -34 -40 -56 L 40 -56 C 42 -34 38 -6 32 20 L 60 20 C 72 -4 74 -60 52 -110 Z"`, color);
    case "bob":
      return shape("path", `d="M -54 -110 C -70 -80 -68 -50 -60 -34 L 60 -34 C 68 -50 70 -80 54 -110 Z"`, color);
    case "ponytail":
      return shape("path", `d="M 40 -130 C 86 -130 92 -70 70 -40 C 76 -80 64 -110 36 -112 Z"`, color);
    case "bun":
      return shape("circle", `cx="0" cy="-160" r="21"`, color);
    case "topknot":
      return shape("ellipse", `cx="0" cy="-168" rx="15" ry="17"`, color);
    case "ushnisha": {
      // The crown bump, in the same tight curls as the cap.
      const curls = [[-8, -172], [8, -172], [0, -182], [-12, -160], [12, -160], [0, -164]]
        .map(([x, y]) => shape("circle", `cx="${x}" cy="${y}" r="8"`, color, SW * 0.6)).join("");
      return shape("ellipse", `cx="0" cy="-166" rx="22" ry="20"`, color) + curls;
    }
    default:
      return "";
  }
}

/** A row of small bumps along the top of the head: curls, or spikes. */
function crownRow(color, count, radius, spiky) {
  let out = "";
  for (let i = 0; i < count; i += 1) {
    const a = Math.PI * (1.08 + (0.84 * i) / (count - 1));
    const x = Math.cos(a) * 50;
    const y = -96 + Math.sin(a) * 56;
    if (spiky) {
      const dx = Math.cos(a) * 20;
      const dy = Math.sin(a) * 22;
      out += shape("path",
        `d="M ${f1(x - 9)} ${f1(y + 4)} L ${f1(x + dx)} ${f1(y + dy)} L ${f1(x + 9)} ${f1(y + 4)} Z"`, color);
    } else {
      out += shape("circle", `cx="${f1(x)}" cy="${f1(y)}" r="${radius}"`, color);
    }
  }
  return out;
}

function hairFront(style, color) {
  switch (style) {
    case "short":
      return shape("path",
        `d="M -51 -86 C -58 -140 -24 -158 4 -157 C 36 -156 60 -136 51 -86 C 44 -112 20 -124 -4 -124 C -26 -122 -44 -108 -51 -86 Z"`,
        color);
    case "side-part":
      return shape("path",
        `d="M -51 -84 C -60 -140 -20 -160 8 -156 C 44 -152 60 -126 51 -84 C 46 -104 34 -120 14 -122 C -6 -110 -30 -106 -51 -84 Z"`,
        color);
    case "long":
    case "bob":
    case "ponytail":
    case "bun":
      return shape("path",
        `d="M -53 -78 C -60 -140 -20 -158 4 -156 C 40 -154 62 -130 53 -78 C 46 -108 22 -126 -8 -128 C -24 -116 -42 -102 -53 -78 Z"`,
        color);
    case "bald":
      return shape("path", `d="M -50 -84 C -56 -104 -52 -116 -46 -120 L -44 -96 Z"`, color, SW * 0.8) +
        shape("path", `d="M 50 -84 C 56 -104 52 -116 46 -120 L 44 -96 Z"`, color, SW * 0.8);
    case "shaved":
      // A shadow of hair on the scalp, no outline of its own.
      return `<path d="M -50 -96 C -50 -164 50 -164 50 -96 C 36 -120 -36 -120 -50 -96 Z" ` +
        `fill="${color}" fill-opacity="0.32" stroke="none"/>`;
    case "ushnisha":
      // A close cap of tight curls (the Buddha's), the bump drawn behind.
      return shape("path",
        `d="M -51 -90 C -58 -150 -24 -156 0 -156 C 24 -156 58 -150 51 -90 C 44 -112 22 -120 0 -120 C -22 -120 -44 -112 -51 -90 Z"`,
        color) +
        [[-34, -128], [-14, -136], [6, -138], [26, -132], [42, -116], [-44, -110], [-22, -146], [16, -148]]
          .map(([x, y]) => shape("circle", `cx="${x}" cy="${y}" r="5"`, color, SW * 0.5)).join("");
    case "curly":
      return crownRow(color, 9, 15, false) +
        shape("path",
          `d="M -51 -86 C -58 -140 -24 -158 4 -157 C 36 -156 60 -136 51 -86 C 44 -112 20 -124 -4 -124 C -26 -122 -44 -108 -51 -86 Z"`,
          color, 0);
    case "spiky":
      return crownRow(color, 7, 0, true) +
        shape("path",
          `d="M -51 -86 C -58 -140 -24 -158 4 -157 C 36 -156 60 -136 51 -86 C 44 -112 20 -124 -4 -124 C -26 -122 -44 -108 -51 -86 Z"`,
          color);
    case "topknot":
      return line("M -12 -150 L 12 -150", SW * 1.6, color) +
        shape("path",
          `d="M -51 -88 C -58 -140 -24 -156 0 -156 C 24 -156 58 -140 51 -88 C 44 -114 22 -126 0 -126 C -22 -126 -44 -114 -51 -88 Z"`,
          color);
    default:
      return "";
  }
}

const EYE_X = 19;
const EYE_Y = -88;
const MOUTH_Y = -61;

function eyes(kind) {
  const pair = (draw) => draw(-EYE_X, -1) + draw(EYE_X, 1);
  switch (kind) {
    case "wide":
      return pair((x) => shape("circle", `cx="${x}" cy="${EYE_Y}" r="8"`, "#ffffff", SW * 0.7) +
        shape("circle", `cx="${x}" cy="${EYE_Y + 1}" r="4"`, LINE, 0));
    case "happy":
      return pair((x) => line(`M ${x - 7} ${EYE_Y + 2} Q ${x} ${EYE_Y - 7} ${x + 7} ${EYE_Y + 2}`));
    case "squeeze":
      return pair((x, s) => line(
        `M ${x - 6 * s} ${EYE_Y - 6} L ${x + 5 * s} ${EYE_Y} L ${x - 6 * s} ${EYE_Y + 6}`));
    case "line":
      return pair((x) => line(`M ${x - 7} ${EYE_Y} L ${x + 7} ${EYE_Y}`));
    case "closed":
      // Lids down, curving the calm way.
      return pair((x) => line(`M ${x - 8} ${EYE_Y - 1} Q ${x} ${EYE_Y + 6} ${x + 8} ${EYE_Y - 1}`));
    case "half":
      return pair((x) => line(`M ${x - 8} ${EYE_Y - 1} L ${x + 8} ${EYE_Y - 1}`) +
        shape("path", `d="M ${x - 5} ${EYE_Y} Q ${x} ${EYE_Y + 7} ${x + 5} ${EYE_Y} Z"`, LINE, 0));
    case "dot":
    default:
      return pair((x) => shape("ellipse", `cx="${x}" cy="${EYE_Y}" rx="4.6" ry="5.6"`, LINE, 0));
  }
}

function brows(kind) {
  const y = EYE_Y - 17;
  switch (kind) {
    case "raised":
      return line(`M -27 ${y - 5} Q -19 ${y - 11} -11 ${y - 6} M 11 ${y - 6} Q 19 ${y - 11} 27 ${y - 5}`, SW * 0.8);
    case "worried":
      return line(`M -27 ${y + 2} L -11 ${y - 4} M 11 ${y - 4} L 27 ${y + 2}`, SW * 0.8);
    case "angry":
      return line(`M -27 ${y - 4} L -11 ${y + 3} M 11 ${y + 3} L 27 ${y - 4}`, SW * 0.8);
    case "think":
      return line(`M -27 ${y} L -11 ${y} M 11 ${y - 7} Q 19 ${y - 12} 27 ${y - 6}`, SW * 0.8);
    case "flat":
    default:
      return line(`M -26 ${y} Q -19 ${y - 3} -12 ${y} M 12 ${y} Q 19 ${y - 3} 26 ${y}`, SW * 0.8);
  }
}

function restMouth(kind) {
  const y = MOUTH_Y;
  switch (kind) {
    case "smile":
      return line(`M -12 ${y - 3} Q 0 ${y + 8} 12 ${y - 3}`);
    case "grin":
      return shape("path", `d="M -14 ${y - 5} Q 0 ${y + 16} 14 ${y - 5} Z"`, MOUTH, SW * 0.9);
    case "wavy":
      return line(`M -11 ${y} Q -5 ${y - 4} 0 ${y} Q 5 ${y + 4} 11 ${y}`);
    case "grimace":
      return shape("path", `d="M -13 ${y - 4} L 13 ${y - 4} L 10 ${y + 5} L -10 ${y + 5} Z"`, "#ffffff", SW * 0.9) +
        line(`M -11 ${y} L 11 ${y}`, SW * 0.5);
    case "o":
      return shape("ellipse", `cx="0" cy="${y + 1}" rx="7" ry="9"`, MOUTH, SW * 0.9);
    case "side":
      return line(`M -6 ${y} L 11 ${y - 3}`);
    case "frown":
      return line(`M -11 ${y + 3} Q 0 ${y - 6} 11 ${y + 3}`);
    case "laugh":
      return shape("path", `d="M -16 ${y - 6} Q 0 ${y + 22} 16 ${y - 6} Z"`, MOUTH, SW * 0.9) +
        shape("ellipse", `cx="0" cy="${y + 7}" rx="7" ry="3.5"`, "#e07a7a", 0);
    case "neutral":
    default:
      return line(`M -8 ${y} Q 0 ${y + 3} 8 ${y}`);
  }
}

function viseme(kind) {
  const y = MOUTH_Y;
  switch (kind) {
    case "mbp":
      return line(`M -9 ${y} L 9 ${y}`);
    case "ee":
      // Wide and toothy: at a phone's size a thin lens reads as the smile.
      return shape("path", `d="M -13 ${y - 3} L 13 ${y - 3} Q 11 ${y + 8} 0 ${y + 8} Q -11 ${y + 8} -13 ${y - 3} Z"`, MOUTH, SW * 0.9) +
        shape("rect", `x="-10" y="${y - 2}" width="20" height="4" rx="1.5"`, "#ffffff", 0);
    case "ah":
      return shape("ellipse", `cx="0" cy="${y + 2}" rx="10" ry="11"`, MOUTH, SW * 0.9) +
        shape("ellipse", `cx="0" cy="${y + 8}" rx="6" ry="3.5"`, "#e07a7a", 0);
    case "oh":
      return shape("ellipse", `cx="0" cy="${y + 1}" rx="6" ry="8"`, MOUTH, SW * 0.9);
    case "fv":
      return shape("rect", `x="-6" y="${y - 1}" width="12" height="4" rx="1.5"`, "#ffffff", SW * 0.5) +
        line(`M -9 ${y + 4} Q 0 ${y + 7} 9 ${y + 4}`);
    default:
      return "";
  }
}

function face(name, spec) {
  const blush = spec.blush
    ? shape("ellipse", `cx="-32" cy="-70" rx="8" ry="5"`, "#f7b3ad", 0) +
      shape("ellipse", `cx="32" cy="-70" rx="8" ry="5"`, "#f7b3ad", 0)
    : "";
  return blush +
    `<g class="eyes" data-cy="${EYE_Y}">${eyes(spec.eyes)}</g>` +
    `<g class="brows">${brows(spec.brows)}</g>` +
    `<g class="mouth-rest">${restMouth(spec.mouth)}</g>`;
}

const star = (x, y, r) =>
  shape("path",
    `d="M ${x} ${y - r} Q ${x + r * 0.2} ${y - r * 0.2} ${x + r} ${y} Q ${x + r * 0.2} ${y + r * 0.2} ${x} ${y + r} ` +
    `Q ${x - r * 0.2} ${y + r * 0.2} ${x - r} ${y} Q ${x - r * 0.2} ${y - r * 0.2} ${x} ${y - r} Z"`,
    "#f5c542", SW * 0.6);

const heart = (x, y, r) =>
  shape("path",
    `d="M ${x} ${y + r} C ${x - r * 1.6} ${y - r * 0.2} ${x - r * 0.8} ${y - r * 1.4} ${x} ${y - r * 0.5} ` +
    `C ${x + r * 0.8} ${y - r * 1.4} ${x + r * 1.6} ${y - r * 0.2} ${x} ${y + r} Z"`,
    "#ff6b8a", SW * 0.6);

const zigzag = (x, y, s) =>
  line(`M ${x} ${y} l ${9 * s} -7 l 2 11 l ${9 * s} -7`, SW * 1.05, RED) +
  line(`M ${x + 2 * s} ${y + 11} l ${8 * s} -6 l 2 9 l ${8 * s} -6`, SW * 0.9, RED);

function emote(kind) {
  switch (kind) {
    case "pain":
      return zigzag(-96, -116, 1) + zigzag(72, -104, 1) + zigzag(98, 40, 1);
    case "sparkle":
      return `<g data-twinkle="0">${star(-86, -150, 11)}</g><g data-twinkle="1">${star(84, -164, 14)}</g>` +
        `<g data-twinkle="2">${star(104, -112, 8)}</g><g data-twinkle="3">${star(-108, -104, 7)}</g>`;
    case "sweat":
      return `<g data-drip="1">` +
        shape("path", `d="M 58 -140 C 50 -126 50 -116 58 -114 C 66 -116 66 -126 58 -140 Z"`, "#9fd3f5", SW * 0.7) +
        `</g>`;
    case "question":
      return `<text x="66" y="-150" font-size="52" font-weight="800" fill="${LINE}" ` +
        `font-family="Segoe UI, Arial, sans-serif">?</text>`;
    case "idea":
      return shape("circle", `cx="0" cy="-210" r="17"`, "#ffe066") +
        shape("rect", `x="-8" y="-194" width="16" height="10" rx="2"`, "#c9c9c9", SW * 0.7) +
        line("M -30 -222 L -40 -228 M 30 -222 L 40 -228 M 0 -238 L 0 -250 M -24 -240 L -30 -250 M 24 -240 L 30 -250", SW * 0.8);
    case "love":
      return heart(78, -150, 11) + heart(100, -118, 7) + heart(-86, -140, 8);
    case "anger":
      return line("M 46 -148 q 6 6 12 0 M 46 -134 q 6 -6 12 0 M 44 -146 q -6 6 0 12 M 60 -146 q 6 6 0 12", SW * 1.1, RED);
    case "zzz":
      return `<text x="62" y="-140" font-size="30" font-weight="800" fill="${LINE}" ` +
        `font-family="Segoe UI, Arial, sans-serif">z<tspan dy="-16" font-size="40">Z</tspan></text>`;
    case "shock":
      return line("M -30 -176 L -40 -196 M 0 -182 L 0 -204 M 30 -176 L 40 -196", SW * 1.1);
    default:
      return "";
  }
}

function glasses() {
  return shape("circle", `cx="${-EYE_X}" cy="${EYE_Y}" r="13"`, "none", SW * 0.8) +
    shape("circle", `cx="${EYE_X}" cy="${EYE_Y}" r="13"`, "none", SW * 0.8) +
    line(`M -6 ${EYE_Y} L 6 ${EYE_Y}`, SW * 0.8);
}

/* Facial hair sits under the face layer, so every mouth shape still shows on
 * top of it. */
const JAW = "M -50 -88 C -52 -50 -28 -24 0 -22 C 28 -24 52 -50 50 -88 " +
  "C 44 -76 34 -72 22 -75 C 12 -79 -12 -79 -22 -75 C -34 -72 -44 -76 -50 -88 Z";

function beard(kind, color) {
  const moustache = shape("path",
    `d="M -22 -68 C -14 -78 -4 -76 0 -71 C 4 -76 14 -78 22 -68 C 12 -65 4 -66 0 -68 C -4 -66 -12 -65 -22 -68 Z"`,
    color, SW * 0.7);
  switch (kind) {
    case "stubble":
      return `<path d="${JAW}" fill="${color}" fill-opacity="0.28" stroke="none"/>`;
    case "moustache":
      return moustache;
    case "short":
      return shape("path", `d="${JAW}"`, color, SW * 0.8) + moustache;
    case "long":
      return shape("path",
        `d="M -50 -88 C -54 -40 -30 20 0 44 C 30 20 54 -40 50 -88 ` +
        `C 44 -76 34 -72 22 -75 C 12 -79 -12 -79 -22 -75 C -34 -72 -44 -76 -50 -88 Z"`, color, SW * 0.8) +
        line("M -18 -20 C -14 0 -8 16 -4 28 M 16 -20 C 12 0 8 14 4 26", SW * 0.5) + moustache;
    default:
      return "";
  }
}

/* Accessories, in the layer they belong to: behind the head, on the face,
 * over the hair, or on the chest. */
function accessory(kind, layer) {
  const GOLD = "#e0a43a";
  switch (`${layer}:${kind}`) {
    case "behind:halo":
      return `<circle cx="0" cy="${HEAD_Y}" r="84" fill="#ffd36b" fill-opacity="0.35" ` +
        `stroke="${GOLD}" stroke-width="${SW * 1.2}"/>` +
        `<circle cx="0" cy="${HEAD_Y}" r="72" fill="none" stroke="${GOLD}" stroke-width="${SW * 0.5}" stroke-opacity="0.6"/>`;
    case "face:bindi":
      return shape("circle", `cx="0" cy="-110" r="4"`, "#c0392b", 0);
    case "face:urna":
      return shape("circle", `cx="0" cy="-108" r="3.4"`, "#8a5a3b", SW * 0.4);
    case "face:tilak":
      return shape("path", `d="M -3 -126 L 3 -126 L 2 -104 L -2 -104 Z"`, "#e8892b", 0) +
        shape("circle", `cx="0" cy="-106" r="3"`, "#c0392b", 0);
    case "face:earrings":
      return shape("circle", `cx="-52" cy="-70" r="4.5"`, GOLD, SW * 0.5) +
        shape("circle", `cx="52" cy="-70" r="4.5"`, GOLD, SW * 0.5);
    case "over:headset":
      return line("M -56 -92 C -60 -170 60 -170 56 -92", SW * 1.8, "#2f3136") +
        shape("rect", `x="-64" y="-104" width="16" height="28" rx="6"`, "#2f3136") +
        shape("rect", `x="48" y="-104" width="16" height="28" rx="6"`, "#2f3136") +
        line("M -54 -78 C -50 -60 -36 -56 -22 -58", SW * 1.1, "#2f3136") +
        shape("circle", `cx="-20" cy="-58" r="5"`, "#2f3136", SW * 0.5);
    case "chest:badge":
      return line("M -22 0 L -6 96 M 22 0 L 6 96", SW * 0.9, "#2f6fd6") +
        shape("rect", `x="-16" y="94" width="32" height="40" rx="4"`, "#ffffff", SW * 0.8) +
        shape("rect", `x="-10" y="100" width="20" height="14" rx="2"`, "#a9cbef", SW * 0.4) +
        line("M -9 122 L 9 122 M -9 128 L 4 128", SW * 0.4);
    case "chest:beads": {
      const beads = Array.from({ length: 13 }, (_, i) => {
        const a = Math.PI * (i / 12);
        return shape("circle", `cx="${f1(-Math.cos(a) * 30)}" cy="${f1(4 + Math.sin(a) * 62)}" r="5"`,
          "#8b5a2b", SW * 0.45);
      }).join("");
      return beads;
    }
    default:
      return "";
  }
}

const accessories = (list, layer) => (list || []).map((kind) => accessory(kind, layer)).join("");

// ---------------------------------------------------------------------------
// the whole character
// ---------------------------------------------------------------------------

/** What a character needs drawn so its timeline can switch to it: every face,
 * emote and pose it starts with or is told to change to. */
function repertoire(item) {
  const acting = Array.isArray(item.acting) ? item.acting : [];
  const poses = [item.pose, ...acting.map((beat) => beat && beat.pose)].filter((p) => POSES[p]);
  const faces = new Set([FACES[item.face] ? item.face : "neutral"]);
  const emotes = new Set([EMOTES.includes(item.emote) ? item.emote : "none"]);
  const props = new Set([PROPS.includes(item.prop) ? item.prop : "none"]);
  for (const pose of poses) {
    const mood = POSE_MOOD[pose];
    if (mood && mood.face) faces.add(mood.face);
    if (mood && mood.emote) emotes.add(mood.emote);
    if (mood && mood.prop) props.add(mood.prop);
  }
  for (const beat of acting) {
    if (beat && FACES[beat.face]) faces.add(beat.face);
    if (beat && EMOTES.includes(beat.emote)) emotes.add(beat.emote);
    if (beat && PROPS.includes(beat.prop)) props.add(beat.prop);
  }
  emotes.delete("none");
  props.delete("none");
  return { faces: [...faces], emotes: [...emotes], props: [...props] };
}

/** The resolved look of a character: build defaults, then the plan's choices. */
function lookOf(item, theme, colorOf) {
  const build = BUILD_DEFAULTS[item.build] || BUILD_DEFAULTS.man;
  const outfit = OUTFITS.includes(item.outfit) ? item.outfit : build.outfit;
  const palette = item.palette && typeof item.palette === "object" ? item.palette : {};
  const pick = (key, fallback) => {
    const value = palette[key];
    if (!value) return fallback;
    if (key === "skin" && SKINS[value]) return SKINS[value];
    return colorOf ? colorOf(value, theme, "ink") : value;
  };
  const ways = OUTFIT_COLORS[outfit];
  const variant = Math.abs(Math.trunc(num(item.variant, 0)));
  const base = ways[variant % ways.length];
  const skin = pick("skin", SKINS[build.skin] || SKINS.fair);
  const top = pick("top", base.top);
  const shirt = pick("shirt", base.shirt);
  // Sleeves: a saree's blouse ends above the elbow, a tee's sleeve too; a
  // robe leaves the screen-left arm bare.
  const shortSleeve = outfit === "saree" || outfit === "tshirt";
  const sleeve = outfit === "saree" ? shirt : top;
  const colors = {
    skin,
    hair: pick("hair", build.hairColor),
    top,
    shirt,
    tie: base.tie ? pick("tie", base.tie) : null,
    pants: pick("pants", base.pants),
    shoe: outfit === "robe" ? skin : "#3a3a40",
    sleeve,
    forearm: shortSleeve ? skin : top,
    sleeveL: outfit === "robe" ? skin : sleeve,
    forearmL: outfit === "robe" ? skin : (shortSleeve ? skin : top),
    cuff: outfit === "suit" || outfit === "labcoat" ? shirt : null,
  };
  const extras = Array.isArray(item.accessories) ? item.accessories.filter((a) => ACCESSORIES.includes(a)) : [];
  return {
    build,
    outfit,
    colors,
    hair: HAIRS.includes(item.hair) ? item.hair : build.hair,
    beard: BEARDS.includes(item.beard) ? item.beard : (build.beard || "none"),
    accessories: extras,
    glasses: item.glasses ?? Boolean(build.glasses),
    framing: FRAMINGS.includes(item.framing) ? item.framing : "bust",
  };
}

/**
 * Draw one character. `ctx` carries render.mjs's own helpers so this module
 * does not import back into it: {ax, ay, colorOf, BOX}.
 */
function character(item, theme, geom, ctx) {
  const look = lookOf(item, theme, ctx.colorOf);
  const full = look.framing === "full";
  const box = full ? FULL_BOX : BUST_BOX;
  const height = box.bottom - box.top;
  const target = full
    ? Math.min(760 * num(item.scale, 1), geom.h * 0.86)
    : Math.min(560 * num(item.scale, 1), geom.h * 0.8);
  const s = target / height;
  const cx = ctx.ax(item.x);
  const cy = ctx.ay(item.y, geom);
  const mirror = item.facing === "left" ? -1 : 1;
  const centre = (box.top + box.bottom) / 2;

  const pose = POSES[item.pose] ? item.pose : "stand";
  const P = POSES[pose];
  const mood = POSE_MOOD[pose] || {};
  const startFace = FACES[item.face] ? item.face : (mood.face || "neutral");
  const startEmote = EMOTES.includes(item.emote) && item.emote !== "none" ? item.emote : (mood.emote || "none");
  const { faces, emotes, props } = repertoire(item);
  if (!faces.includes(startFace)) faces.push(startFace);
  if (startEmote !== "none" && !emotes.includes(startEmote)) emotes.push(startEmote);

  const colors = look.colors;
  const headScale = look.build.head || 1;
  const startProp = PROPS.includes(item.prop) && item.prop !== "none" ? item.prop : (mood.prop || "none");

  const faceGroups = faces.map((name) =>
    `<g data-face="${name}"${hidden(name === startFace)}>${face(name, FACES[name])}</g>`
  ).join("");
  const visemeGroups = VISEMES.filter((v) => v !== "rest").map((v) =>
    `<g data-viseme="${v}" style="display:none">${viseme(v)}</g>`
  ).join("");
  const emoteGroups = emotes.map((name) =>
    `<g data-emote="${name}"${hidden(name === startEmote)}>${emote(name)}</g>`
  ).join("");

  const headInner =
    `<g transform="translate(0 ${-NECK_PIVOT}) ${headScale !== 1 ? `translate(0 ${HEAD_Y}) scale(${headScale}) translate(0 ${-HEAD_Y})` : ""}">` +
    accessories(look.accessories, "behind") +
    hairBack(look.hair, colors.hair) +
    shape("ellipse", `cx="-50" cy="-86" rx="9" ry="12"`, colors.skin) +
    shape("ellipse", `cx="50" cy="-86" rx="9" ry="12"`, colors.skin) +
    shape("ellipse", `cx="0" cy="${HEAD_Y}" rx="50" ry="56"`, colors.skin) +
    beard(look.beard, colors.hair) +
    accessories(look.accessories, "face") +
    `<g data-part="faces">${faceGroups}</g>` +
    `<g data-part="visemes">${visemeGroups}</g>` +
    hairFront(look.hair, colors.hair) +
    (look.glasses ? glasses() : "") +
    accessories(look.accessories, "over") +
    `<g data-part="emotes">${emoteGroups}</g>` +
    `</g>`;

  const bottom = full ? HIP.y + 6 : BUST_CUT;
  const upper =
    shape("rect", `x="-15" y="-46" width="30" height="52"`, colors.skin) +
    torso(look.outfit, colors, bottom) +
    accessories(look.accessories, "chest") +
    joint("head", 0, NECK_PIVOT, num(P.head, 0), headInner) +
    arm("L", 1, P.L, { ...colors, sleeve: colors.sleeveL, forearm: colors.forearmL }, null, "none") +
    arm("R", -1, P.R, colors, props.filter((p) => HAND_PROPS.includes(p)), startProp);

  const legs = full ? leg("L", 1, colors, P.legs) + leg("R", -1, colors, P.legs) : "";
  // The upper body leans and breathes about the hips (full) or the cut (bust).
  const pivotY = full ? HIP.y : BUST_CUT;
  const body = joint("lean", 0, pivotY, num(P.lean, 0),
    `<g data-part="breath" data-pivot="${pivotY}" transform="translate(0 ${-pivotY})">${upper}</g>`);
  // Laptop, bowl, lotus: in front of everything, upright, not leaning.
  const fronts = props.filter((p) => BODY_PROPS.includes(p)).map((kind) =>
    `<g data-prop="${kind}"${hidden(kind === startProp)}>${bodyProp(kind, full)}</g>`).join("");
  // A seated pose drops the whole figure onto the ground line.
  const sit = full ? num(P.sit, 0) : 0;
  let inner = `<g data-part="seat" transform="translate(0 ${f1(sit)})">${legs + body + fronts}</g>`;
  let defs = "";
  if (!full) {
    CLIP_SERIAL += 1;
    const id = `char-cut-${CLIP_SERIAL}`;
    defs = `<defs><clipPath id="${id}"><rect x="-600" y="-700" width="1200" height="${700 + BUST_CUT}"/></clipPath></defs>`;
    inner = `<g clip-path="url(#${id})">${inner}</g>`;
  }
  const meta = { framing: look.framing, pose, face: startFace, emote: startEmote, prop: startProp,
    baseFace: FACES[item.face] ? item.face : "neutral",
    baseEmote: EMOTES.includes(item.emote) ? item.emote : "none",
    baseProp: PROPS.includes(item.prop) ? item.prop : "none" };
  return (
    `<g class="char" data-char='${JSON.stringify(meta)}' ` +
    `transform="translate(${f1(cx)} ${f1(cy)}) scale(${f1(s * mirror * 1000) / 1000} ${f1(s * 1000) / 1000}) translate(0 ${f1(-centre)})">` +
    defs + inner + `</g>`
  );
}

/** How far a glow ring has to sit from the centre, as a fraction of width. */
const characterRadius = (item) => (item.framing === "full" ? 0.3 : 0.26) * num(item.scale, 1);

const CHARACTER_VOCAB = {
  CHARACTER_POSES: Object.keys(POSES),
  CHARACTER_FACES: Object.keys(FACES),
  CHARACTER_EMOTES: EMOTES,
  CHARACTER_PROPS: PROPS,
  CHARACTER_BUILDS: BUILDS,
  CHARACTER_HAIRS: HAIRS,
  CHARACTER_OUTFITS: OUTFITS,
  CHARACTER_FRAMINGS: FRAMINGS,
  CHARACTER_BEARDS: BEARDS,
  CHARACTER_ACCESSORIES: ACCESSORIES,
  CHARACTER_SKINS: Object.keys(SKINS),
};

export {
  character, characterRadius, repertoire, CHARACTER_VOCAB,
  POSES, POSE_MOOD, FACES, HANDS, VISEMES, EMOTES,
  UPPER, FORE, THIGH, SHIN,
};
