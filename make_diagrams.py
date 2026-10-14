"""Turn a project's script.txt into a numbered sequence of diagram images.

    python make_diagrams.py project-day6                      # plan + render
    python make_diagrams.py project-day6 --theme neon
    python make_diagrams.py project-day6 --replan --frames 12
    python make_diagrams.py project-day6 --dry-run            # costs nothing

Two steps, either of which can be run alone:

  plan    a text model reads script.txt and writes <project>/diagrams.json:
          one frame per beat of the narration, each frame either a mermaid
          diagram, a stick-figure scene, or a text card.
  render  headless Chromium draws every frame in the chosen colour theme and
          writes <project>/diagrams/01.png, 02.png, ... in narration order.

The plan is kept on disk, so you can hand-edit diagrams.json and re-render for
free. make_video.py turns the folder into an mp4.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cast as cast_lib
import common
import make_animated_video as mav
import asset_library as alib
import mesh_library as mlib
import channel_db as cdb
import playbook
import make_3d_video as m3v
import make_images as image_generator
import speech_timing
import inspired_frames as inspired
import themes

HERE = Path(__file__).resolve().parent
RENDER_DIR = HERE / "render"
RENDER_SCRIPT = RENDER_DIR / "render.mjs"
DIAGRAMS_DIRNAME = "diagrams"
PLAN_FILENAME = "diagrams.json"
# Optional producer guidance for the plan, one file per project; make_script.py
# writes it from channel_settings.diagram_prompt when the channel has one.
DIAGRAM_PROMPT_FILENAME = "diagram_prompt.txt"

FRAME_TYPES = (
    "mermaid", "stick", "card", "svg", "doodle", "animated", "3d_models",
    "inspired_by_images", "ai_generated_images",
)
# The types that count as "moving" for the animated-share target.
MOVING_TYPES = ("animated", "3d_models")
# Upper bound for --clip-parallel. Every clip in flight is a headless Chromium
# plus an x264 encode, so more than this just thrashes the CPU and GPU.
MAX_CLIP_PARALLEL = 4
# The illustrations render.mjs can draw for a type "svg" frame. Keep in step
# with ART there; a name that is not on this list falls back to "journey".
ART_NAMES = ("growth", "journey", "mountain", "scale", "funnel", "network",
             "cycle", "steps")

# The doodle vocabulary. Keep in step with DOODLE, SHAPES and PROPS in
# render.mjs: an item whose kind or name is not on these lists is dropped, and
# a doodle frame left with nothing to draw falls back to a card.
DOODLE_KINDS = ("shape", "prop", "figure", "face", "bubble", "arrow", "path",
                "burst", "ground", "text", "character")
DOODLE_SHAPES = ("rect", "circle", "ellipse", "triangle", "diamond", "star",
                 "heart", "cloud", "blob", "arch", "hexagon", "pentagon",
                 "octagon", "shield", "banner", "badge", "plus", "capsule",
                 "chevron")
# Grouped the way the planner is asked to think about them - see PROP_GROUPS
# below, which is what actually reaches the model.
DOODLE_PROPS = (
    # rooms and things you carry
    "box", "backpack", "bag", "door", "window", "clock", "key", "lock", "coin",
    "bulb", "weight", "cloud", "book", "phone", "cup", "heart", "sun", "tree",
    "house", "mountain", "ladder", "stairs", "brick", "chain", "hourglass",
    "flag", "rocket", "gear", "check", "cross",
    # work, trade and money
    "laptop", "monitor", "briefcase", "folder", "clipboard", "calendar",
    "envelope", "chart", "graph", "pie", "target", "trophy", "medal", "cart",
    "shop", "tag", "wallet", "cash", "piggy", "receipt", "balance", "signpost",
    "megaphone",
    # tools and screens
    "server", "database", "wifi", "battery", "plug", "robot", "camera", "mic",
    "headphones", "gamepad", "globe", "code", "eye",
    # time and place
    "stopwatch", "bell", "checklist", "pin", "map", "compass",
    # weather and growing things
    "moon", "star", "rain", "leaf", "plant", "flower", "drop", "fire", "wave",
    # getting somewhere
    "car", "bike", "plane", "boat", "truck",
    # body and everyday
    "apple", "bottle", "pill", "dumbbell", "shoe",
    # making and learning
    "pencil", "note", "cap", "ruler", "brush", "palette", "magnifier",
    "puzzle", "scissors", "hammer", "wrench", "toolbox",
    # signs and small symbols
    "gift", "balloon", "umbrella", "anchor", "bridge", "bolt", "crown",
    "shield", "infinity", "rupee", "dollar", "calculator", "parcel", "ticket",
    "footsteps", "question", "exclaim", "plus", "minus",
    # animals
    "horse", "lion", "tiger", "monkey", "elephant", "cow", "dog", "cat",
    "bird", "fish", "snake", "peacock", "goat", "camel", "rabbit",
    "butterfly", "bee",
    # land and water
    "river", "hill", "field", "wheat", "palm", "bamboo", "cactus", "grass",
    "rock", "pond", "well", "waterfall", "rainbow", "sunrise", "forest",
    "sprout",
)
DOODLE_POSES = ("stand", "walk", "run", "jump", "wave", "point", "open",
                "present", "shout", "listen", "think", "reach", "lift",
                "push", "kneel", "meditate", "celebrate", "slump")
DOODLE_MOODS = ("neutral", "smile", "grin", "wink", "calm", "proud", "curious",
                "think", "shock", "worry", "sad", "frown", "angry", "tired",
                "sleep")
# Who the figure is. Orthogonal to pose and mood, so any combination works.
DOODLE_BODIES = ("stick", "man", "woman", "saree", "child", "round", "slim",
                 "rishi", "gentleman")

# The prop list is long enough that a flat run of names is hard for a model to
# search. Grouped by what a script would be talking about, it picks better.
PROP_GROUPS = (
    ("places and things you carry",
     "box backpack bag parcel door window house shop brick ladder stairs "
     "bridge tree mountain flag rocket signpost"),
    ("money and trade",
     "coin cash wallet piggy receipt cart tag ticket rupee dollar calculator "
     "chart graph pie balance"),
    ("work and tools",
     "laptop monitor phone briefcase folder clipboard calendar envelope note "
     "book pencil ruler brush palette hammer wrench toolbox scissors gear "
     "magnifier puzzle"),
    ("time, place and attention",
     "clock stopwatch hourglass bell checklist pin map compass megaphone eye "
     "question exclaim"),
    ("tech",
     "server database wifi battery plug robot camera mic headphones gamepad "
     "globe code"),
    ("nature and weather",
     "sun moon star cloud rain drop wave fire bolt rainbow sunrise leaf plant "
     "flower sprout apple"),
    ("land and water",
     "hill mountain rock river pond waterfall well field wheat grass forest "
     "tree palm bamboo cactus"),
    ("animals",
     "horse lion tiger elephant monkey cow goat camel dog cat rabbit bird "
     "peacock fish snake butterfly bee"),
    ("getting somewhere",
     "car bike truck plane boat footsteps shoe"),
    ("body, health and home",
     "heart cup bottle pill dumbbell weight bulb key lock chain gift balloon "
     "umbrella anchor cap trophy medal crown shield target"),
    ("marks",
     "check cross plus minus infinity"),
)
DOODLE_FILLS = ("none", "solid", "hatch", "cross", "scribble")

# How an `animated` frame may move. The entrance ids come from the animation
# library's registry so the two can never disagree; the camera moves mirror
# MOTIONS in render/render_animated.mjs.
DEFAULT_ENTRANCE = "doodle/pop-in"
MOTIONS = mav.MOTIONS
# Frame-level motion keys beyond entrance and motion; validated by
# mav.clean_motion and handed to the clip renderer as they are.
MOTION_KEYS = ("life", "title_animation", "beats", "ambient", "exit")

# ---------------------------------------------------------------------------
# motion for a still frame
# ---------------------------------------------------------------------------
# A card, a flowchart, a stick scene, an illustration and an image poster are
# all laid out once and photographed. render/render_motion.mjs lays out the
# very same page and hands it to GSAP instead, so every one of them can arrive,
# breathe and leave. The lists below are frame_motion.js's own, mirrored here
# so a plan is checked before a render is spent on it; `--check-motion`
# compares the two.
MOTION_SCRIPT = RENDER_DIR / "render_motion.mjs"
# The still types worth giving a clip. A "doodle" is left out on purpose: its
# moving form is the `animated` type, which has a far richer vocabulary.
MOTION_TYPES = ("card", "mermaid", "stick", "svg", "inspired_by_images",
                "ai_generated_images")
# How a heading or subheading lands.
TEXT_ANIMATIONS = (
    "none", "fade", "rise", "drop", "pop-scale", "blur-in", "skew-in",
    "tracking-in", "line-wipe", "mask-up", "bar-wipe", "clip-open",
    "words-rise", "words-slide", "words-blur", "words-pop",
    "chars-pop", "chars-wave", "chars-flip", "chars-drop", "chars-rise",
    "typewriter", "scramble", "glitch",
)
# How the stage's own contents arrive.
STAGE_ANIMATIONS = (
    "auto", "none", "fade", "cascade", "rise", "pop", "draw-on", "sketch",
    "wipe", "scatter-in", "flip", "zoom", "slide", "mask", "stack", "flow",
    "ken-burns", "reveal", "parallax", "swing",
)
STILL_LIFE = ("auto", "none", "float", "sway", "breathe", "pulse", "bob")
ACCENTS = ("none", "sweep", "spotlight", "sparkles", "rings", "confetti",
           "underline")
STILL_EXITS = ("none", "fade", "drop", "shrink", "sweep", "blur", "scatter")
# What an author may set on a still frame to direct its motion. `motion`,
# `life` and `exit` mean the same thing here as on an `animated` frame.
STILL_MOTION_KEYS = ("title_animation", "subtitle_animation", "stage_animation",
                     "motion", "life", "accent", "exit")
# Frames rendered by one node process, and so one headless browser. Bigger is
# faster and holds more PNG frames on disk at once; three is about 200 MB.
MOTION_CHUNK = 3

# One rhythm per frame position, so no two frames in a row land their heading
# the same way. A deck longer than this repeats, by which point twelve frames
# have gone by and a repeat reads as a motif rather than as a rut.
MOTION_RHYTHMS = (
    # title,        subtitle,       camera,        accent
    ("mask-up",     "fade",         "settle",      "underline"),
    ("words-rise",  "words-blur",   "zoom-in",     "none"),
    ("chars-pop",   "rise",         "drift-left",  "sweep"),
    ("line-wipe",   "line-wipe",    "breathe",     "none"),
    ("blur-in",     "words-slide",  "pan-up",      "spotlight"),
    ("chars-flip",  "fade",         "zoom-out",    "none"),
    ("bar-wipe",    "rise",         "drift-right", "sweep"),
    ("skew-in",     "blur-in",      "punch-in",    "none"),
    ("tracking-in", "fade",         "tilt",        "rings"),
    ("words-pop",   "words-rise",   "settle",      "none"),
    ("chars-wave",  "rise",         "pan-down",    "sparkles"),
    ("clip-open",   "mask-up",      "zoom-in",     "none"),
)
# And one stage entrance per position, per type: the same six-beat rotation
# read through whatever is actually on the stage. A flowchart mostly grows
# along its own arrows, because that is how a reader follows it.
STAGE_ROTATION = {
    "card": ("cascade", "stack", "slide", "mask", "flip", "rise"),
    "mermaid": ("flow", "pop", "flow", "cascade", "flow", "zoom"),
    "stick": ("pop", "draw-on", "scatter-in", "rise", "swing", "pop"),
    "scene": ("pop", "draw-on", "scatter-in", "rise", "swing", "pop"),
    "svg": ("draw-on", "cascade", "rise", "draw-on", "wipe", "pop"),
    "doodle": ("pop", "draw-on", "scatter-in", "rise", "swing", "sketch"),
    "inspired_by_images": ("reveal", "zoom", "flip", "rise", "mask", "reveal"),
    "ai_generated_images": ("fade", "zoom", "fade", "mask", "reveal", "fade"),
}
# A photograph already gets its own slow push from the renderer, so a camera
# move over the stage on top of it is one motion too many.
IMAGE_TYPES = ("inspired_by_images", "ai_generated_images")
# What the inspired planner's own `animation` block means in this vocabulary,
# so a plan written for the ffmpeg path keeps its intent under GSAP.
INSPIRED_ENTRANCE_STAGE = {
    "fade": "fade",
    "slide-left": "slide", "slide-right": "slide",
    "slide-up": "rise", "slide-down": "rise",
    "left-to-right-wipe": "wipe", "right-to-left-wipe": "reveal",
    "top-to-bottom-wipe": "mask", "bottom-to-top-wipe": "mask",
    "radial-reveal": "zoom", "glitch-reveal": "reveal",
    "dissolve": "fade", "particle-reveal": "fade",
}
# An image frame's camera lives on the picture, not on the stage, so the
# planner's camera direction chooses which way the picture pushes.
INSPIRED_MOTION_PUSH = {
    "zoom-in": "in", "zoom-out": "out",
    "pan-left": "left", "pan-right": "right",
}
IMAGE_PUSHES = ("auto", "in", "out", "left", "right")


def _entrance_ids() -> tuple[str, ...]:
    try:
        assets = mav.registry_assets()
    except SystemExit:
        return (DEFAULT_ENTRANCE,)
    return tuple(
        asset_id for asset_id, asset in assets.items()
        if asset.get("kind") == "procedural"
    )


ENTRANCES = _entrance_ids()

# Fonts that actually ship the script we are drawing. Chromium picks the first
# one it has; the Devanagari faces have to come before the Latin defaults or
# Hindi text falls back to a font with no conjuncts.
FONT_STACKS = {
    "deva": "'Nirmala UI','Noto Sans Devanagari','Mangal','Segoe UI',sans-serif",
    "beng": "'Nirmala UI','Noto Sans Bengali','Vrinda','Segoe UI',sans-serif",
    "taml": "'Nirmala UI','Noto Sans Tamil','Latha','Segoe UI',sans-serif",
    "telu": "'Nirmala UI','Noto Sans Telugu','Gautami','Segoe UI',sans-serif",
    "arab": "'Segoe UI','Noto Naskh Arabic','Arial',sans-serif",
    "cjk": "'Yu Gothic UI','Microsoft YaHei','Malgun Gothic','Segoe UI',sans-serif",
    "latin": "'Segoe UI',system-ui,'Helvetica Neue',Arial,sans-serif",
}
LANGUAGE_STACK = {
    "hi": "deva", "mr": "deva", "ne": "deva", "sa": "deva",
    "bn": "beng", "ta": "taml", "te": "telu",
    "ur": "arab", "ar": "arab",
    "ja": "cjk", "zh": "cjk", "ko": "cjk",
}

SYSTEM = """\
You are a motion-graphics director. You turn a spoken script into a short deck of
diagram frames that a video editor can cut straight to the narration.

Rules you never break:
- One frame per beat of the script, in the script's own order. No frame invents
  an idea the script does not say.
- Every word you write for the screen is in the SAME LANGUAGE AND SCRIPT as the
  narration. Never transliterate a native word into Latin letters.
- Exception for mixed scripts (Hinglish and the like): a word that IS English -
  whether the script types it in Latin letters or spells it phonetically in the
  native script (मोबाइल, स्टार्टअप, रॉकेट, टीम, डेटा, "app", "AI", brand and
  product names, acronyms) - is written on screen in English, in Latin letters
  (mobile, startup, rocket, team, data). Native words stay in the native
  script. So a Hinglish line lands on screen as Hinglish: "आपका startup
  पहले साल में fail क्यों होता है?" not "आपका स्टार्टअप ... फेल ...".
  Every text field follows this: kicker, title, subtitle, caption, quote,
  points, mermaid node text, svg labels and doodle/stick labels.
- Screen text is short. A title is at most 6 words, a node label at most 4, a
  caption at most 8. The narration carries the sentences; the frame carries the
  shape of the idea.
- You vary the frame types. A deck of nothing but flowcharts is boring, and a
  deck of nothing but quote cards is not a diagram at all.
- You reply with one JSON object and nothing else.
"""

# The whole frame vocabulary, written out for the model. Keeping it here rather
# than in a schema file means the prompt and the renderer can never drift.
VOCABULARY_MARKER = "  <<VOCABULARY LISTS>>"

VOCABULARY = """\
Return: {"frames": [ ... ]}

Every frame has:
  "id"        two digits, "01" upward, in narration order
  "type"      "mermaid" | "stick" | "card" | "svg" | "doodle" | "animated" | "3d_models" | "inspired_by_images" | "ai_generated_images"
  "kicker"    2-3 word section label, UPPERCASE-ish, in the script's language
  "title"     the headline of this beat (<= 6 words), same language
  "subtitle"  optional single supporting line (<= 12 words), same language
  "caption"   optional footer, <= 8 words
  "narration" the exact lines of the script this frame covers (verbatim copy)

type "mermaid" adds:
  "mermaid"   valid mermaid source. Use flowchart TD / flowchart LR /
              sequenceDiagram / mindmap / timeline / pie / quadrantChart.
              Keep it to 3-7 nodes so it stays readable on a phone.
              Put node text in double quotes: A["मन"] --> B["आप"].
              No click handlers, no styles, no HTML tags, no <br>, no emoji in
              node ids. Node ids are plain ASCII letters/digits.

type "card" adds:
  "quote"     one short, punchy line from or about the script (this is the hero)
  "points"    optional list of up to 3 short lines

type "stick" adds:
  "scene"     a list of drawing items on a square canvas. x and y are 0..1,
              x=0 left, y=0 top. Items:
   {"kind":"figure","x":,"y":,"scale":1,"pose":<pose>,
       "color":"ink|primary|accent|muted","label":"short word"}
   {"kind":"bubble","x":,"y":,"w":0.44,"h":0.16,"text":"short line",
       "kind_hint":"speech","tail":"down|left|right|up|none","color":"primary|accent"}
       (set "kind":"thought" instead of "bubble" is NOT allowed - to draw a
        thought cloud use {"kind":"bubble", ..., "thought":true})
   {"kind":"box","x":,"y":,"w":0.5,"h":0.14,"text":"label","color":"line|primary|accent"}
   {"kind":"arrow","from":[x,y],"to":[x,y],"label":"optional","color":"accent",
       "dashed":false,"curve":0}
   {"kind":"icon","x":,"y":,"name":"check|cross|star|heart|bulb|question|exclaim|
       eye|ear|brain|clock|lock|key|spark|pause|loop|up|down","scale":1,
       "color":"accent","label":"optional"}
   {"kind":"text","x":,"y":,"text":"line","size":"xs|sm|md|lg|xl","color":"ink|
       muted|accent","align":"center|left"}
   {"kind":"divider","y":,"w":0.7,"dashed":true}
              The canvas sits below the title and fills the frame, so use all of
              it: spread 3-6 items between y=0.10 and y=0.90 and do not leave
              half the canvas empty. Give every figure something to react to -
              a bubble, an arrow, a second figure or an icon.
              Any "color" may also be "hue1".."hue6" for the theme's six extra
              colours, or "auto" to let each item take the next one. Colour the
              things being contrasted differently - two figures arguing, three
              options being weighed - and leave the rest ink or muted.

type "svg" adds a single big illustration. The renderer draws it, so it cannot
come out broken - name one and give it labels:
  "art"       growth   rising bars under an arrow: something increasing
              journey  numbered milestones along a winding path: a sequence
              mountain a peak with a flag and a path: a hard climb, a goal
              scale    a balance beam with two pans: a trade-off, this vs that
              funnel   bands narrowing downward: many in, few out
              network  a centre with satellites around it: one thing connecting many
              cycle    a ring of numbered stops: a loop that repeats
              steps    a staircase: progress one stage at a time
  "labels"    2-5 short labels, in order. For "network" the FIRST label is the
              centre and the rest are the satellites. For "mountain" they are
              base, peak, end - at most 3. Two or three words each, no sentences.

type "doodle" adds a hand-drawn sketch. Same 0..1 coordinates as "stick", but
every stroke is drawn with a wobbly pen, so it reads as a napkin sketch:
  "doodle_prompt"  one plain line describing the picture, in English
  "doodle"         3-7 items:
   {"kind":"prop","x":,"y":,"scale":1,"name":<prop>,"fill":"none|solid|hatch|
       cross|scribble","glow":false,"color":,"label":"optional"}
   {"kind":"shape","x":,"y":,"w":0.2,"h":0.14,"name":<shape>,"rotate":0,
       "fill":,"glow":false,"color":,"label":}
   {"kind":"figure","x":,"y":,"scale":1,"body":<body>,"pose":<pose>,
       "face":<mood>,"prop":<prop or "none">,"color":,"label":}
   {"kind":"face","x":,"y":,"scale":1,"mood":<mood>,"color":,"label":}
       a big head alone, for a feeling
   {"kind":"character","x":,"y":,"scale":1,"framing":"bust|full",
       "cast":<cast id, when the CAST below has this person>,
       "build":<build>,"outfit":<outfit>,"hair":<hair>,"beard":<beard>,
       "accessories":[<accessory>...],"palette":{"skin":<skin>},"variant":0-3,
       "pose":<cpose>,"face":<cface>,"emote":<emote>,"prop":<cprop>,
       "facing":"right|left","narrator":false,
       "acting":[{"at":0..1,"word":,"pose":,"face":,"emote":,"prop":}]}
       a clean-lined, fully jointed presenter - the stock-illustration person
       in a suit or a sweater, not a pen sketch. Use it for the PERSON the
       narration is about or speaking to: someone explaining, pointing at a
       chart, clutching a sore stomach, cheering. "bust" is waist up (a
       presenter) and is cut flat at the waist, so seat it on the bottom
       edge: y 0.66-0.72, never floating mid-frame. "full" is head to toe
       (walking, standing on a "ground" line) - y about 0.55. A character
       beside a chart or a board faces it ("facing": "left" when the thing
       is on the left) and uses "point-side" or "pointer" at it.
       "acting" is what they DO as the narration unfolds: 1-3 changes, each at
       the fraction of the frame where the line that motivates it is said, plus
       "word": that line's key word copied exactly from the script -
       "explain" as a point is made, "point-up" on a key idea, "pain-stomach"
       when the script names the ache, "cheer" on the win. A pose brings its
       own face and emote (pain poses wince, "cheer" grins with sparkles)
       unless you name one. They blink, breathe and shift their weight on
       their own; never add a "life" to a character. "narrator": true when
       this person is the one SPEAKING the narration: their mouth moves with
       the voice. At most one narrator per frame, at most one character per
       frame unless the script names two people. Put a character in no more
       than about one animated frame in three, and keep the same build,
       outfit and hair for the same person across frames - with a CAST,
       just reuse the same "cast" id. Without one, pick the look yourself:
       skin to suit the audience, "variant" (an outfit colourway) so two
       people in the same outfit differ. Seated poses ("meditate",
       "blessing-seated") fold the legs in "full" framing; "typing" puts a
       laptop (on a desk in "full"), "sip" a mug, "carry" a briefcase,
       "read" a book, "phone-call" a phone in the hand by itself.
   {"kind":"bubble","x":,"y":,"w":0.5,"h":0.14,"text":"short line",
       "thought":false,"tail":"down|left|right|up|none","color":}
   {"kind":"arrow","from":[x,y],"to":[x,y],"curve":0,"dashed":false,
       "label":"optional","color":}
   {"kind":"path","points":[[x,y],[x,y],...],"wave":0,"closed":false,"fill":,
       "color":}   a road, a wall, a wave, a shaded region
   {"kind":"burst","x":,"y":,"r":0.14,"rays":8,"color":}
   {"kind":"ground","y":0.86,"w":0.9,"color":}   the floor everything stands on
   {"kind":"text","x":,"y":,"text":,"size":"xs|sm|md|lg|xl","color":,"align":}
  <<VOCABULARY LISTS>>
type "animated" is a doodle that MOVES. Same "doodle" list, same items, same
rules - plus a motion plan, and it is cut into the video as a short clip
instead of a still. The motion plan is a small language of its own:
   "entrance"  how the sketch arrives, one item after another; one of
       <<ENTRANCES>>
   "motion"    a slow camera move over the whole frame for its full length;
       one of <<MOTIONS>>
   "title_animation"  how the title lands; one of <<TITLE_ANIMATIONS>>
   "life"      what items do once they have arrived, so the frame never
       freezes; one of <<LIFE>>. "auto" (the default) picks by kind:
       figures breathe, props float, bubbles sway, arrows nudge, bursts
       pulse. Set "life" on ONE item instead to give only it a habit -
       "spin" on a gear, a sun or a loop; "bob" on something excited;
       "wiggle" on something nervous; "none" on something still.
   "beats"     0-4 timed moments, in narration order, each
       {"at": 0..1 (fraction of the frame), "item": index into "doodle",
        "effect": one of <<ITEM_BEATS>>}
       - the item the narration is about, at the moment it is said. Or a
       whole-frame moment: {"at":, "effect": one of <<FRAME_BEATS>>}. Or a
       burst of particles: {"at":, "effect": one of <<PARTICLE_BEATS>>,
       "item": index (the burst starts on that item) or "x":,"y":}.
       "confetti"/"stars"/"coins" are a win, "sparks" a collision or an idea,
       "hearts" affection, "bubbles" ease. At most one burst per frame.
       Add "word": the one word of this frame's narration, copied exactly as
       the script writes it, that the moment belongs to ("दरवाज़ा", "slammed").
       When the narration has been timed word by word the beat lands on that
       word; otherwise "at" is used, so give both.
       A beat on these props makes the prop's own sound: a door slams, a
       clock/stopwatch/hourglass ticks, a heart beats, a laptop/monitor/code
       types, a cloud or rain that is shaken or flashed thunders. Put the beat
       on the prop when the script names that sound.
   "ambient"   weather over the whole frame; one of <<AMBIENT>>. Use it on
       at most one frame in five, when the mood earns it. "storm" is heavy
       rain with two lightning flashes and their thunder - for dread, a crisis,
       a turning point; never on two frames in a row.
   "exit"      how the sketch leaves in the last half second; one of
       <<EXITS>>. Default "none" - use an exit only when the next beat is a
       turn ("drop" for a loss, "scatter" for a shock, "shrink" for an end).
Per-item extras, on the item itself:
   "travel"    {"along": index of a "path" or "arrow" item, "from": 0..1,
       "to": 0..1, "rotate": false}  moves this item along that line - a
       truck down a road, a coin into a piggy, a figure up a slope. The
       path stays drawn; the item rides it between those two moments.
   "morph"     on a "shape" only: {"to": <shape>, "at": 0..1}  the outline
       redraws itself into another shape - a circle into a star, a cloud
       into a rect - for a transformation the script names.
   "counter"   on a "text" item only: {"from": 0, "to": 250, "prefix": "",
       "suffix": "%"}  the number counts up on screen. Use it for every
       statistic the script says aloud, with the exact figure.
Animated frames must be the dominant type: more than half of the returned
frames must use type "animated". Give each animated frame a complete 3-7 item
"doodle" list; it cannot use a "scene", "art", or "mermaid" field instead.
VARIETY IS THE RULE: two consecutive animated frames never share an entrance,
a camera move, or a title animation, and across the deck every entrance
appears at most twice before the others have been used. Match motion to
meaning - "doodle/draw-on" for a beat with room to think, "doodle/drop" for
weight or a fall, "doodle/scatter" or "doodle/elastic" for energy,
"doodle/blur-in" for memory or dream, "doodle/wipe" for a clean reveal,
"doodle/flip" for a switch, "doodle/spin-in" for a surprise; "handheld" or
"quake" for tension, "punch-in" for a hook, "breathe" or "orbit" for calm.
Give most animated frames at least one beat, so something happens when the
narration says it.

type "3d_models" is a cinematic Three.js showcase of ONE 3D subject.
Where the subject comes from, in this order of preference:
  1. a project model folder (when the list below supplies any) - the frame
     names exactly one folder and shows only that model;
  2. the USER 3D MODEL LIBRARY (below) - real, ready-made meshes: name one
     with its exact "lib:<pack>/<name>" ref. Rigged characters there can play
     their listed clips (walk, wave, sit...) to act out a beat;
  3. procedural - built from Three.js primitives: "model" is a short English
     subject name and "model_brief" describes it.
Use a supplied model only when the narration directly matches it, and never
the same model in two frames.
The frame is not drawn here: a build plan is written for a hand-made Three.js
page with real lighting, shadows, physics and an in-browser recording that is
later cut into the video. Put 3d_models frames TOWARD THE START of the deck:
the opening beat is the best place for a 3D showcase (it is the hook), and
every 3d_models frame should sit within the first third of the frames unless
the narration clearly places its subject later. It adds:
   "model"       an EXACT folder name from the supplied model list, or an
                 EXACT "lib:<pack>/<name>" ref from the USER 3D MODEL LIBRARY,
                 or (procedural) a short English subject name ("rocket",
                 "oil lamp", "human brain", "smartphone")
   "animation_clip" optional: the exact clip name of a library model to feature
   "model_brief" (procedural case only) one or two English sentences: the
                 object's parts, proportions, colours and what moves
   "animation"   auto | embedded | launch | orbit | reveal | idle | landing | flyby
   "camera"      hero | orbit | dolly | rise | low-angle
   "environment" day | sunset | night | studio
   "model_scale" optional 0.05..20, default 1
   "assets"      optional list of ids from the 3D ASSET LIBRARY below that the
                 page should build the shot from (a scene asset brings its
                 props with it); leave it out when nothing fits
   "physics"     true, or {"enabled":true,"smoke":true,
                 "gravity":-3.5,"wind":[0.45,0,0.15]}
"auto" plays the model's embedded animation clips when it has any; otherwise
it picks a safe cinematic motion. "launch" suits a rocket, "orbit" a product or
building, "reveal" a dramatic first look. This type already moves, so it counts
as an animated frame. Never invent folder names or "lib:" refs.
Its kicker / title / subtitle / caption are animated over the 3D scene with
GSAP, timed to the scene's phases: you may set "title_animation" and
"subtitle_animation" on it exactly as on a still frame (names below); leave
them out and the build plan picks. Give a 3d_models frame a real title and a
subtitle - a muted viewer sees only that text over the model.

type "inspired_by_images" turns one to three supplied reference images into a
themed, animated image frame. Use it only when an available image genuinely
fits the beat. It is rendered locally with OpenCV; do not describe a new image
or invent paths. When images are supplied, allocate EVERY supplied image across
these frames (at most three per frame); create enough image frames to cover
them. Do not silently leave a reference unused.
It adds:
   "layout"     hero | split | collage (hero for one image; split/collage for 2-3)
   "placement_style"  auto | flat | tilt | polaroid | stack | fan | depth
   "images"     one to three source objects, each with:
       "file"              an EXACT relative path from the supplied image list
       "fit"               auto (default) | contain | cover
       "position"          center | top | bottom | left | right (optional)
       "transformations"   an ORDERED list of 1-4 transform objects
   "animation"  required object: {"entrance":..., "motion":..., "seconds":...}
Each source MUST have one or more transformations. Choose an intentional stack,
not a random pile. A source image is never stretched or squeezed: each card is
built from the source's own proportions. "auto" additionally lets a card grow
into nearby empty space by trimming a little off its longer side, which is
almost always what you want; use "contain" only when every edge of a source
matters (a chart, a screenshot, a full document), and "cover" for a background
-like texture where framing does not matter. Use a "collage" for three sources,
or for two sources with clearly different aspect ratios.
"placement_style" decides how the cards rest on the stage: "tilt" for a light
editorial lean, "polaroid" for printed photos, "stack" for a loose pile, "fan"
for an arc of three, "depth" for a card leaning into perspective, "flat" when
the image is a document or chart that must be read straight. Leave it out (or
"auto") and a style that suits the layout is chosen for you. Useful transform
objects are:
   {"type":"grayscale"}
   {"type":"pencil_sketch","blur":21,"strength":0.85}
   {"type":"edges","method":"canny|sobel|laplacian","threshold1":70,"threshold2":150}
   {"type":"brightness_contrast","brightness":0,"contrast":1.15}
   {"type":"gamma","value":1.15}
   {"type":"blur","method":"gaussian|median|box","kernel":7}
   {"type":"sharpen","amount":1.1,"radius":5}
   {"type":"emboss"}
   {"type":"threshold","value":140,"invert":false}
   {"type":"adaptive_threshold","block_size":21,"c":5}
   {"type":"morphology","operation":"open|close|erode|dilate|gradient","kernel":3}
   {"type":"equalize_hist"} or {"type":"clahe","clip_limit":2,"grid":8}
   {"type":"frequency_filter","mode":"lowpass|highpass","radius":0.13}
   {"type":"rotate","angle":-7,"scale":1.05,"expand":true}
   {"type":"flip","direction":"horizontal|vertical|both"}
   {"type":"zoom","scale":1.15}
   {"type":"crop","x":0,"y":0,"w":1,"h":1}
   {"type":"perspective","points":[[.05,.04],[.95,0],[1,.96],[0,1]]}
   {"type":"pixelate","size":14} or {"type":"vignette","strength":0.35}
   {"type":"sepia"} or {"type":"posterize","levels":5}
   {"type":"duotone","shadow":"bg","highlight":"accent","intensity":0.8}
   {"type":"color_grade","preset":"theme|warm|cool|teal_orange|cinematic|desaturate|mono","color":"primary","intensity":0.35}
   {"type":"blend_color","color":"accent","intensity":0.25}
For theme-aware colour transforms, color/shadow/highlight may be a theme role:
bg, surface, muted, ink, primary, or accent. For example, a moody hero can use
rotate + color_grade(theme) + vignette; a two-up comparison can pair a pencil
sketch with a cool graded original. The order is the order OpenCV applies.
Every inspired image frame is a clip. Pick an entrance that fits the narration:
"fade", "dissolve", "left-to-right-wipe", "right-to-left-wipe",
"top-to-bottom-wipe", "bottom-to-top-wipe", "radial-reveal", "slide-left",
"slide-right", "slide-up", "slide-down", "glitch-reveal", or
"particle-reveal". Then add one restrained full-frame camera motion:
"none", "zoom-in", "zoom-out", "pan-left", or "pan-right". For example:
"animation":{"entrance":"radial-reveal","motion":"zoom-in","seconds":0.8}.
The entrance lasts 0.15-2 seconds; motion runs throughout the frame. The
movement animates the finished composition and never distorts its sources.

type "ai_generated_images" creates a new, text-free image with the configured
image model. Use it for a cinematic moment, setting, object, or historical
atmosphere that is genuinely clearer as an image than as a diagram. It is a
still frame, not a supplied-reference frame: never give it an image path. It
adds:
  "image_prompt"  a detailed English image prompt: subject, framing, lighting,
                  setting, palette and mood. Do not ask for any written words.
  "style_suffix"  optional short visual treatment, also in English
  "negative_prompt" optional comma-separated things to avoid
Use this type sparingly between the explanatory frame types so the edit has
visual breathing room. The generated image must contain no text, letters,
logos, watermarks, flags, or recognisable public figures.

EVERY still frame moves too. A "card", "mermaid", "stick", "svg",
"inspired_by_images" or "ai_generated_images" frame is rendered as a short clip
with a GSAP timeline on it: the heading lands, the stage arrives piece by
piece, and the frame keeps breathing until the cut. You do not have to ask for
any of this - a rotation gives each frame an entrance that no neighbour shares.
Name a key ONLY when the narration wants a particular feeling, and leave the
rest to the rotation:
   "title_animation"     how the heading lands; one of
       <<TEXT_ANIMATIONS>>
   "subtitle_animation"  the same names, for the supporting line
   "stage_animation"     how the stage's contents arrive; one of
       <<STAGE_ANIMATIONS>>
       "auto" (the default) picks by type: a card cascades, a mermaid grows
       along its own arrows, a sketch is drawn, a photograph is revealed.
   "motion"              a slow camera move over the stage; one of <<MOTIONS>>
   "accent"              one flourish over the whole frame; one of <<ACCENTS>>.
       Use it on at most one frame in three: "underline" under a claim,
       "sweep" for a turn, "confetti" for a win, "rings" for an idea landing.
   "exit"                how the stage leaves in the last half second; one of
       <<STILL_EXITS>>. Default "none".
Match motion to meaning: "mask-up" or "words-rise" for a statement,
"typewriter" or "scramble" for something being worked out, "chars-drop" or
"glitch" for a shock, "bar-wipe" for a hard turn, "tracking-in" for a slow
reveal. Never give two frames in a row the same "title_animation".

Reach for a doodle when the script names a THING you could draw - a door, a
weight, a road, a wall, a bag - and for "stick" when it is people talking.
Give ONE item the loud colour ("accent", or "glow":true) and leave the rest
"ink" or "muted": that one item is what the frame is about. 3-7 items, spread
between y=0.10 and y=0.90, and put a "ground" under a scene that stands on one.
Every y is the MIDDLE of the item, so a figure standing on a ground line at
y=0.86 sits at about y=0.62, not at 0.86.

Shape of a good deck: make moving frames (animated doodles plus 3d_models) the majority, use a card for a
particularly text-led hook or takeaway, use mermaid where the script compares,
sequences or splits something, use stick scenes sparingly for dialogue, and use
svg where the script describes a shape - growth, a climb, a trade-off, a loop.
Two consecutive animated doodles should not use the same props or entrance.

Above all these are watched on a phone, held at arm's length, for a few seconds
each. Big and simple beats detailed and clever every time: fewer items, larger,
with more space around them. If a frame needs a paragraph to work, it is the
wrong frame - split it in two or make it a card.
"""


def detect_language(text: str) -> str:
    """The script's own language, when input.json does not say."""
    ranges = [
        ("hi", 0x0900, 0x097F), ("bn", 0x0980, 0x09FF), ("pa", 0x0A00, 0x0A7F),
        ("gu", 0x0A80, 0x0AFF), ("ta", 0x0B80, 0x0BFF), ("te", 0x0C00, 0x0C7F),
        ("kn", 0x0C80, 0x0CFF), ("ml", 0x0D00, 0x0D7F), ("ar", 0x0600, 0x06FF),
        ("ja", 0x3040, 0x30FF), ("zh", 0x4E00, 0x9FFF), ("ko", 0xAC00, 0xD7AF),
    ]
    counts = {code: 0 for code, _, _ in ranges}
    for char in text:
        point = ord(char)
        for code, low, high in ranges:
            if low <= point <= high:
                counts[code] += 1
                break
    best = max(counts, key=counts.get)
    return best if counts[best] > len(text) * 0.15 else "en"


def font_stack(language: str) -> str:
    return FONT_STACKS[LANGUAGE_STACK.get(language.split("-")[0].lower(), "latin")]


def spoken_seconds(project: common.Project, language: str) -> float:
    """How long the script takes to read aloud. Project.language only knows what
    input.json says, and a folder holding nothing but script.txt says nothing —
    so the speed comes from the language we detected instead."""
    cps = common.CHARS_PER_SECOND.get(language, common.CHARS_PER_SECOND["default"])
    return project.estimated_seconds(cps)


def suggest_frames(project: common.Project, language: str) -> int:
    """One frame per ~7 seconds of narration, clamped to something cuttable."""
    return max(6, min(20, round(spoken_seconds(project, language) / 7)))


def motion_placeholders(text: str) -> str:
    """Fill the <<MOTIONS>>-style markers with the lists the renderer knows.

    The lists live in make_animated_video.py (and are checked against the
    renderer with --check-vocab), so the prompt can only ever name a move the
    clip renderer implements."""
    fills = {
        "<<ENTRANCES>>": "\n       ".join(" ".join(ENTRANCES[i:i + 5]) for i in range(0, len(ENTRANCES), 5)),
        "<<MOTIONS>>": " ".join(MOTIONS),
        "<<TITLE_ANIMATIONS>>": " ".join(mav.TITLE_ANIMATIONS),
        "<<LIFE>>": " ".join(mav.LIFE),
        "<<ITEM_BEATS>>": " ".join(mav.ITEM_BEATS),
        "<<FRAME_BEATS>>": " ".join(mav.FRAME_BEATS),
        "<<PARTICLE_BEATS>>": " ".join(mav.PARTICLE_BEATS),
        "<<AMBIENT>>": " ".join(mav.AMBIENT),
        "<<EXITS>>": " ".join(mav.EXITS),
        "<<TEXT_ANIMATIONS>>": "\n       ".join(
            " ".join(TEXT_ANIMATIONS[i:i + 6])
            for i in range(0, len(TEXT_ANIMATIONS), 6)
        ),
        "<<STAGE_ANIMATIONS>>": "\n       ".join(
            " ".join(STAGE_ANIMATIONS[i:i + 6])
            for i in range(0, len(STAGE_ANIMATIONS), 6)
        ),
        "<<ACCENTS>>": " ".join(ACCENTS),
        "<<STILL_EXITS>>": " ".join(STILL_EXITS),
    }
    for marker, value in fills.items():
        text = text.replace(marker, value)
    return text


def vocabulary_lists() -> str:
    """The names a doodle may use, dropped into VOCABULARY at prompt time.

    VOCABULARY is a literal block full of JSON braces, so it cannot be a format
    string. A marker plus one replace keeps these lists next to the tuples that
    define them, rather than spelled out a second time in prose."""
    lines = [
        "  <shape> is one of: " + " ".join(DOODLE_SHAPES),
        "  <body> is one of: " + " ".join(DOODLE_BODIES)
        + '   ("stick" is the plain stick person; the rest are who it is'
          ' - "saree" and "rishi" reach the floor, "child" is short and'
          ' big-headed)',
        "  <pose> is one of: " + " ".join(DOODLE_POSES),
        "  <mood> is one of: " + " ".join(DOODLE_MOODS),
        "  <prop> is one of these, grouped by what it is for:",
    ]
    lines += [f"   {label}: {names}" for label, names in PROP_GROUPS]
    lines += [
        "  <cpose> (character) is one of: " + " ".join(mav.CHARACTER_POSES),
        "  <cface> (character) is one of: " + " ".join(mav.CHARACTER_FACES),
        "  <emote> is one of: " + " ".join(mav.CHARACTER_EMOTES),
        "  <cprop> (held by a character) is one of: " + " ".join(mav.CHARACTER_PROPS),
        "  <build> is one of: " + " ".join(mav.CHARACTER_BUILDS)
        + "   <outfit> is one of: " + " ".join(mav.CHARACTER_OUTFITS)
        + "   <hair> is one of: " + " ".join(mav.CHARACTER_HAIRS),
        "  <beard> is one of: " + " ".join(mav.CHARACTER_BEARDS)
        + "   <accessory> is any of: " + " ".join(mav.CHARACTER_ACCESSORIES)
        + "   <skin> is one of: " + " ".join(mav.CHARACTER_SKINS),
    ]
    return "\n".join(lines)


# How many earlier episodes' 3D subjects and library assets are kept out of
# a new plan, so the channel's hook shot is not the same object every time.
RECENT_3D_EPISODES = 3


def recent_3d(project: common.Project) -> tuple[list[str], list[str]]:
    """(subjects, library asset ids) the channel's last episodes used."""
    conn = playbook.open_channel(project.brief.get("channel"))
    if conn is None:
        return [], []
    try:
        name = project.folder.name
        return (cdb.recent_by_folder(conn, "3d_subject", RECENT_3D_EPISODES, skip_folder=name),
                cdb.recent_by_folder(conn, "3d_asset", RECENT_3D_EPISODES, skip_folder=name))
    finally:
        conn.close()


def record_3d(project: common.Project, frames: list[dict]) -> None:
    """Count this plan's 3D subjects and assets in the channel's rotation log."""
    conn = playbook.open_channel(project.brief.get("channel"))
    if conn is None:
        return
    try:
        subjects, assets = playbook.three_d_choices(frames)
        cdb.record_technique_set(conn, "3d_subject", subjects, project.folder.name)
        cdb.record_technique_set(conn, "3d_asset", assets, project.folder.name)
    finally:
        conn.close()


def library_vocabulary(avoid: list[str] | None = None) -> str:
    """The reusable 3D assets built for earlier episodes. A subject that is
    already in the library costs minutes instead of hours, so the planner is
    nudged toward it when it genuinely fits the beat - except the ones the
    last episodes already showed, which are left off the list."""
    avoid = set(avoid or [])
    lines = [line for line in alib.catalog_lines()
             if line.split('"')[1:2] and line.split('"')[1] not in avoid]
    if not lines:
        return ""
    return (
        "\n\n3D ASSET LIBRARY (already built for earlier episodes; any 3d_models "
        "frame may list them in \"assets\"). Use one when it genuinely fits the "
        "narration - it is ready at once and can be dressed with new props - but "
        "never force one onto a beat it does not match; a new subject is just as good:\n"
        + "\n".join(lines)
    )


def recent_3d_rule(subjects: list[str], assets: list[str]) -> str:
    if not subjects and not assets:
        return ""
    used = ", ".join(dict.fromkeys(subjects + assets))
    return (
        f"\n\nRECENTLY USED 3D (the channel's last {RECENT_3D_EPISODES} episodes): {used}. "
        "Do NOT use any of these as a 3d_models \"model\" or in \"assets\" - viewers "
        "already saw them. Choose a different concrete object from THIS script."
    )


def model_vocabulary(project: common.Project) -> str:
    """List exactly the project-owned model folders a planner may reference,
    each with what its manifest says it is, so the planner can match a beat
    to a model rather than guess from a filename."""
    subjects, assets = recent_3d(project)
    return (_model_folders_vocabulary(project) + user_library_vocabulary(project)
            + library_vocabulary(assets + subjects) + recent_3d_rule(subjects, assets))


def user_library_vocabulary(project: common.Project) -> str:
    """The meshes the user keeps in 3D_assets_lib/, ranked against this
    episode's script and brief so the closest ones are listed first."""
    brief = project.brief.get("topic_details") if isinstance(project.brief.get("topic_details"), dict) else {}
    text = " ".join([project.script, *(str(v) for v in brief.values() if isinstance(v, str))])
    listing = mlib.catalog(text)
    if not listing:
        return ""
    return (
        f"\n\nUSER 3D MODEL LIBRARY ({mlib.LIBRARY_DIR.name}/, ready-made meshes the producer supplied). "
        "A 3d_models frame may name one as \"model\" with its exact quoted \"lib:\" ref. Prefer one over a "
        "procedural build whenever it genuinely shows what the narration says; never force one onto a beat "
        "it does not match:\n" + listing
    )


def _model_folders_vocabulary(project: common.Project) -> str:
    root = m3v.model_root(project.folder)
    folders = m3v.available_models(project.folder)
    if not folders:
        return (
            "There are no 3D model folders in inspirations/3d_models for this "
            "project, so a 3d_models frame uses a \"lib:\" model from the USER 3D MODEL "
            "LIBRARY below when one fits, and is otherwise PROCEDURAL: set \"model\" to a "
            "short English subject name that a Three.js page can build from "
            "primitives (a rocket, a lamp, a globe, a phone, a temple, a coin "
            "stack - a concrete object, never a person or an animal) and give "
            "\"model_brief\" in English: parts, proportions, colours, and what "
            "moves. Pick the one or two concrete objects the script is most "
            "about; one subject per frame, and no subject twice."
        )
    lines = []
    for folder in folders:
        manifest = m3v.load_manifest(folder)
        entry = m3v.manifest_model(manifest)
        name = folder.relative_to(root).as_posix()
        about = str(manifest.get("title") or entry.get("name") or "").strip()
        if manifest.get("notes"):
            about += (": " if about else "") + str(manifest["notes"]).strip()
        clips = entry.get("animations") or manifest.get("shared_animations") or []
        line = f"  - \"{name}\"" + (f" — {about[:240]}" if about else "")
        if clips:
            line += f" (embedded clips: {', '.join(str(clip) for clip in clips[:8])})"
        lines.append(line)
    return (
        "3D model folders available for type 3d_models (one folder per frame; "
        "use the quoted name exactly as written):\n" + "\n".join(lines)
    )


def plan_path(folder: Path, override: str | None = None) -> Path:
    """Resolve an explicit plan, otherwise use the established diagrams.json."""
    return Path(override).resolve() if override else folder / PLAN_FILENAME


def parse_types(value: str | None) -> tuple[str, ...]:
    """Turn a --types list into the subset of FRAME_TYPES it names, in order."""
    if not value or value.strip().lower() == "all":
        return FRAME_TYPES
    wanted = [t.strip().lower() for t in value.split(",") if t.strip()]
    unknown = [t for t in wanted if t not in FRAME_TYPES]
    if unknown:
        raise SystemExit(
            f"Unknown frame type(s) {', '.join(unknown)}; "
            f"choose from {', '.join(FRAME_TYPES)}."
        )
    return tuple(t for t in FRAME_TYPES if t in wanted)


def moving_minimum(frames: int, share: float | None,
                   allowed: tuple[str, ...] = FRAME_TYPES) -> int:
    """How many frames must move.

    None keeps the historical strict majority (more than half). A share is a
    fraction 0..1 of the deck, rounded up. Nothing is required when no moving
    type is allowed at all."""
    if not any(t in allowed for t in MOVING_TYPES):
        return 0
    if share is None:
        return frames // 2 + 1
    share = max(0.0, min(1.0, share))
    return min(frames, math.ceil(frames * share - 1e-9))


def type_restriction(allowed: tuple[str, ...], minimum: int) -> str:
    """Extra prompt lines when the caller narrows the vocabulary."""
    lines = []
    if allowed != FRAME_TYPES:
        lines.append(
            "ONLY these frame types are allowed in this deck: "
            + ", ".join(f'"{t}"' for t in allowed)
            + ". Any frame of another type will be discarded, and any sentence "
            "above that asks for a type outside this list does not apply."
        )
    if minimum == 0:
        lines.append(
            "No minimum number of moving frames applies to this deck; the "
            "\"more than half must be animated\" rule above is waived."
        )
    return ("\n\n" + "\n".join(lines)) if lines else ""


# What the recommendation system actually rewards (see YT_ALGO_OPT.md beside
# this file): a hook that lands before the swipe, no dead seconds, a re-hook
# every half minute, a loop-friendly ending, and packaging that matches the
# payoff. Written for the planner as frame rules rather than theory.
VIEWER_SATISFACTION = """VIEWER SATISFACTION - the deck is judged by whether a viewer stays, not by
how clever a frame is. These rules outrank the type variety rule:
- Frame 01 is the hook and has about 2 seconds to stop a swipe. Its title is
  the strongest 2-4 words of the opening line, huge, readable at a glance;
  no kicker-only or diagram-only opening. If a 3d_models or animated frame
  opens the deck, its title still carries those words.
- One idea per frame, stated once. A frame that needs two sentences of screen
  text is two frames.
- Something must change on screen at least every 5-7 seconds of narration:
  keep frames short and prefer two simple frames over one busy one.
- Re-hook about every 30 seconds of narration: a question card, a reveal, a
  contrast (before/after, expectation/reality) or a change of place, so there
  is a fresh reason to keep watching. Put one where the narration turns.
- Captions matter: most viewers watch muted. The title/subtitle of each frame
  must let a muted viewer follow the argument end to end.
- The last frame closes the loop: echo frame 01's words or image so a replay
  feels continuous, then the closing/brand line. No "subscribe" card.
- Packaging must match payoff: never promise on a frame what the narration
  does not deliver.
- Consistency of identity: same palette, same type, same kind of mark in every
  frame, so the channel is recognisable in the feed.
"""


def producer_guidelines(folder: Path, override: str | None = None) -> tuple[Path | None, str]:
    """The project's diagram_prompt.txt (or --diagram-prompt): free-form
    guidance from the producer that shapes the plan. Optional."""
    if override:
        path = Path(override).resolve()
        if not path.is_file():
            raise SystemExit(f"No such diagram prompt file: {path}")
    else:
        path = folder / DIAGRAM_PROMPT_FILENAME
        if not path.is_file():
            return None, ""
    return path, path.read_text(encoding="utf-8").strip()


def plan_prompt(project: common.Project, language: str, frames: int,
                allowed: tuple[str, ...] = FRAME_TYPES,
                animated_share: float | None = None,
                guidelines: str = "", cast_block: str = "") -> str:
    seconds = spoken_seconds(project, language)
    animated_minimum = moving_minimum(frames, animated_share, allowed)
    moving = " or ".join(f'"{t}"' for t in MOVING_TYPES if t in allowed)
    moving_rule = (
        f"At least {animated_minimum} frames MUST be moving frames: type {moving}. "
        f"Count them before returning the JSON."
        if animated_minimum else ""
    )
    return (
        f"Narration language: {language}. Spoken length: about "
        f"{common.timecode(seconds)} ({seconds:.0f}s).\n"
        f"Produce exactly {frames} frames covering the whole script end to end, "
        f"none of them longer than about {seconds / frames:.0f}s of narration. "
        f"{moving_rule}\n\n"
        f"{motion_placeholders(VOCABULARY.replace(VOCABULARY_MARKER, vocabulary_lists()))}"
        f"{type_restriction(allowed, animated_minimum)}"
        f"\n\n{VIEWER_SATISFACTION}"
        + (f"\nPRODUCER GUIDELINES for this project - follow them; where they conflict "
           f"with a rule above, the producer wins:\n{guidelines}\n" if guidelines else "")
        + (f"\n{cast_block}\n" if cast_block else "")
        + f"\n\n{model_vocabulary(project)}"
        f"\n\n{inspired.image_vocabulary(project.folder)}"
        f"\n\nSCRIPT\n------\n{project.script}\n"
    )


def ensure_animated_majority(frames: list[dict], required: int | None = None,
                             allowed: tuple[str, ...] = FRAME_TYPES) -> None:
    """Promote valid doodles, then reject a plan below the animation target.

    A doodle and an animated frame share the exact same declarative artwork, so
    promoting a valid doodle is safe. The planner is explicitly told to meet
    the target; this guard absorbs an occasional under-count without trying to
    animate incompatible card, stick, SVG, or Mermaid data.
    """
    if required is None:
        required = moving_minimum(len(frames), None, allowed)
    animated = sum(frame["type"] in MOVING_TYPES for frame in frames)
    for frame in frames:
        if animated >= required:
            break
        if frame["type"] != "doodle" or not frame.get("doodle"):
            continue
        if "animated" not in allowed:
            break
        entrance, motion, title = RHYTHMS[animated % len(RHYTHMS)]
        frame["type"] = "animated"
        frame["entrance"] = entrance
        frame["motion"] = motion
        frame["title_animation"] = title
        animated += 1
    if animated < required:
        raise SystemExit(
            f"The drawing plan has {animated} moving frames; at least {required} are required. "
            "Re-run --replan so the planner can supply more animated doodles or 3D scenes."
        )
    spread_motion(frames)


# Entrance, camera and title triples that read well together, in an order
# that never puts two alike side by side. Used to promote a still doodle to
# an animated frame, and to break a run of repeats the planner left behind.
RHYTHMS = (
    ("doodle/draw-on", "settle", "words-rise"),
    ("doodle/pop-in", "zoom-in", "rise"),
    ("doodle/elastic", "punch-in", "chars-pop"),
    ("doodle/rise", "drift-left", "line-wipe"),
    ("doodle/scatter", "handheld", "words-slide"),
    ("doodle/sweep", "drift-right", "blur-in"),
    ("doodle/drop", "breathe", "typewriter"),
    ("doodle/grow", "zoom-out", "chars-wave"),
    ("doodle/wipe", "pan-up", "rise"),
    ("doodle/spin-in", "orbit", "scramble"),
    ("doodle/blur-in", "tilt", "words-rise"),
    ("doodle/flip", "pan-down", "line-wipe"),
)


def spread_motion(frames: list[dict]) -> int:
    """Break runs of the same entrance, camera move or title animation.

    Planners repeat themselves - five frames of pop-in and zoom-in, or an
    A-B-A-B alternation, is the usual failure - and a deck that arrives the
    same way every beat reads as a slideshow. Walks the animated frames in
    order; wherever one repeats the previous frame's value, or repeats a
    value already used twice while others are still unused, the least-used
    value from RHYTHMS that differs from both neighbours goes in instead.
    Returns how many values were changed. Only animated frames are touched,
    and only the three keys named; the sketch itself is never altered."""
    animated = [frame for frame in frames if frame["type"] == "animated"]
    changed = 0
    for key, column in (("entrance", 0), ("motion", 1), ("title_animation", 2)):
        options = [rhythm[column] for rhythm in RHYTHMS]
        used = {option: 0 for option in options}
        for index, frame in enumerate(animated):
            current = frame.get(key)
            previous = animated[index - 1].get(key) if index else None
            following = animated[index + 1].get(key) if index + 1 < len(animated) else None
            if key == "motion" and current == "none":
                continue
            unused_left = any(count == 0 for count in used.values())
            repeat = current is not None and (
                current == previous or (used.get(current, 0) >= 2 and unused_left)
            )
            if repeat:
                candidates = sorted(
                    (option for option in options
                     if option != current and option != previous and option != following),
                    key=lambda option: (used[option], options.index(option)),
                )
                if candidates:
                    frame[key] = candidates[0]
                    changed += 1
            value = frame.get(key)
            if value in used:
                used[value] += 1
    return changed


def clean_mermaid(code: str) -> str:
    """Strip the things models add that mermaid then refuses to parse."""
    code = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", (code or "").strip())
    # An %%{init}%% block would fight the theme we inject at render time.
    code = re.sub(r"^\s*%%\{[^}]*\}%%\s*", "", code)
    code = code.replace("<br/>", " ").replace("<br>", " ")
    return code.strip()


AI_IMAGE_STYLE = (
    "cinematic editorial illustration, tactile detail, restrained colour palette, "
    "natural dramatic light, clean composition"
)
AI_IMAGE_NEGATIVE = (
    "text, letters, captions, watermark, logo, flags, recognisable public figures, "
    "gore, clutter, distorted anatomy"
)


def ai_image_prompt(frame: dict, project: common.Project) -> str:
    """Complete the declarative image idea with safe, deck-wide art direction.

    The plan carries the useful, editable image idea.  This function owns the
    rules shared by every provider so a generated frame cannot accidentally
    become a title card with misspelled image-model text.
    """
    series = str(project.brief.get("series") or project.folder.name).strip()
    parts = [
        f"A still image for the video series {series}",
        str(frame.get("image_prompt") or "").strip().rstrip("."),
        str(frame.get("style_suffix") or AI_IMAGE_STYLE).strip().rstrip("."),
        "No text, letters, captions, logos, watermark, flags, or typography anywhere in the image",
    ]
    negative = str(frame.get("negative_prompt") or AI_IMAGE_NEGATIVE).strip()
    if negative:
        parts.append(f"Avoid: {negative}")
    return ". ".join(part for part in parts if part) + "."


def ai_image_jobs(frames: list[dict], project: common.Project, out_dir: Path,
                  aspect: str, overwrite: bool) -> tuple[list[image_generator.Job], list[str]]:
    """Plan stable ``diagrams/NN.png`` files for AI-generated frame entries."""
    jobs: list[image_generator.Job] = []
    skipped: list[str] = []
    for frame in frames:
        path = out_dir / f"{frame['id']}.png"
        if path.is_file() and not overwrite:
            skipped.append(path.name)
            continue
        jobs.append(image_generator.Job(
            shot_id=str(frame["id"]),
            prompt=ai_image_prompt(frame, project),
            path=path,
            aspect=aspect,
        ))
    return jobs, skipped


def ensure_inspired_image_coverage(frames: list[dict], project: common.Project) -> None:
    """Assign every supplied reference to an inspired frame when one is used.

    The planner normally makes the narrative match itself.  This small guard
    prevents an otherwise valid plan from dropping an uploaded image merely
    because its list was long.  It only fills existing image frames with fewer
    than three sources—the renderer's deliberate maximum—so it never creates a
    new, narration-less beat.  A plan without sufficient image-frame capacity
    is rejected with a useful replan instruction instead of silently losing a
    source.
    """
    available = [
        path.relative_to(inspired.image_root(project.folder)).as_posix()
        for path in inspired.available_images(project.folder)
    ]
    image_frames = [frame for frame in frames if frame.get("type") == "inspired_by_images"]
    if not available or not image_frames:
        return
    used = {
        str(image.get("file"))
        for frame in image_frames
        for image in frame.get("images", [])
        if isinstance(image, dict) and image.get("file")
    }
    missing = [file for file in available if file not in used]
    for file in missing:
        candidates = [frame for frame in image_frames if len(frame.get("images", [])) < 3]
        if not candidates:
            break
        # Spreading additions across the least-populated frames avoids turning
        # every recovery into one crowded collage.
        frame = min(candidates, key=lambda item: (len(item["images"]), item["id"]))
        frame["images"].append({
            "file": file,
            "fit": "auto",
            "position": "center",
            "transformations": [
                {"type": "color_grade", "preset": "theme", "color": "primary", "intensity": 0.28},
            ],
        })
        frame["layout"] = "collage" if len(frame["images"]) > 1 else "hero"
        used.add(file)
    outstanding = [file for file in available if file not in used]
    if outstanding:
        raise SystemExit(
            "The inspired_by_images frames only have room for "
            f"{sum(3 - len(frame.get('images', [])) for frame in image_frames)} more source(s), "
            f"but these references were not assigned: {', '.join(outstanding)}. "
            "Replan with enough inspired_by_images frames (maximum three images per frame)."
        )


def coerce_type(kind: str, allowed: tuple[str, ...]) -> str:
    """Map a type the caller did not allow onto the nearest allowed one.

    A doodle and an animated frame share their artwork, so they swap freely.
    Everything else lands on "card", the one type every payload can become;
    it is kept available even when the caller left it off the list, because
    the alternative is an empty frame."""
    if kind in allowed:
        return kind
    if kind == "animated" and "doodle" in allowed:
        return "doodle"
    if kind == "doodle" and "animated" in allowed:
        return "animated"
    return "card"


STILL_MOTION_VOCAB = {
    "title_animation": TEXT_ANIMATIONS,
    "subtitle_animation": TEXT_ANIMATIONS,
    "stage_animation": STAGE_ANIMATIONS,
    "motion": tuple(MOTIONS),
    "life": STILL_LIFE,
    "accent": ACCENTS,
    "exit": STILL_EXITS,
    "push": IMAGE_PUSHES,
}


def keep_still_motion(frame: dict, out: dict) -> None:
    """Copy the motion keys a planner may set on a still frame, dropping any
    name the renderer does not implement."""
    for key, allowed in STILL_MOTION_VOCAB.items():
        value = str(frame.get(key) or "").strip()
        if value in allowed:
            out[key] = value


def normalise(raw: dict, project: common.Project, language: str,
              allowed: tuple[str, ...] = FRAME_TYPES,
              animated_share: float | None = None) -> list[dict]:
    """Renumber, clamp and sanity-check whatever the model returned."""
    frames = raw.get("frames") or raw.get("diagrams") or raw.get("shots") or []
    if not isinstance(frames, list) or not frames:
        raise SystemExit("The model returned no frames.")

    cleaned: list[dict] = []
    for index, frame in enumerate(frames, start=1):
        if not isinstance(frame, dict):
            continue
        # Deliberately not defaulted to "card" here: "card" is a valid type, so
        # defaulting would skip the inference below and turn a frame that only
        # forgot to name itself into an empty card. Falling through with "" lets
        # the payload speak, and still lands on a card when nothing else fits.
        kind = str(frame.get("type") or "").strip().lower()
        if kind not in FRAME_TYPES:
            kind = (
                "mermaid" if frame.get("mermaid")
                else "svg" if frame.get("art")
                else "3d_models" if frame.get("model") or frame.get("model_file")
                else "inspired_by_images" if frame.get("images") or frame.get("image")
                else "ai_generated_images" if frame.get("image_prompt")
                # A list, specifically: a model that answered with only a
                # description under "doodle" has nothing to draw, and should
                # fall through to the card at the end rather than land here.
                else "doodle" if isinstance(frame.get("doodle"), list)
                else "stick" if frame.get("scene")
                else "card"
            )
        kind = coerce_type(kind, allowed)

        out = {
            "id": f"{index:02d}",
            "type": kind,
            "kicker": str(frame.get("kicker") or "").strip()[:40],
            "title": str(frame.get("title") or "").strip(),
            "subtitle": str(frame.get("subtitle") or "").strip(),
            "caption": str(frame.get("caption") or "").strip(),
            "narration": str(frame.get("narration") or "").strip(),
        }
        if kind == "mermaid":
            out["mermaid"] = clean_mermaid(frame.get("mermaid", ""))
            if not out["mermaid"]:
                out["type"] = "card"
        if out["type"] == "svg":
            art = str(frame.get("art") or "").strip().lower()
            labels = [str(v).strip() for v in (frame.get("labels") or []) if str(v).strip()]
            # One label draws nothing worth looking at, and an art name the
            # renderer does not know would silently become a journey. Fall back
            # to a card in both cases rather than ship an empty frame.
            if art in ART_NAMES and len(labels) >= 2:
                out["art"] = art
                out["labels"] = labels[:5]
            else:
                out["type"] = "card"
        # An animated frame is a doodle that moves: same items, same fixer,
        # plus how it arrives and whether the camera drifts. Rendered to a short
        # MP4 beside the PNGs, which make_video.py then cuts in like any frame.
        if out["type"] == "animated":
            out["doodle_prompt"] = str(frame.get("doodle_prompt") or "").strip()[:200]
            items = frame.get("doodle")
            out["doodle"] = fix_doodle(items if isinstance(items, list) else [])
            entrance = str(frame.get("entrance") or "").strip()
            out["entrance"] = entrance if entrance in ENTRANCES else DEFAULT_ENTRANCE
            motion = str(frame.get("motion") or "").strip()
            out["motion"] = motion if motion in MOTIONS else "none"
            # Optional manual pacing survives planning and render-only passes.
            # Omit both values to use the renderer's scene-length-aware default.
            for key, low, high in (("stagger", 0.0, 10.0),
                                   ("entrance_seconds", 0.05, 60.0)):
                try:
                    value = float(frame[key])
                except (KeyError, TypeError, ValueError):
                    continue
                if low <= value <= high:
                    out[key] = value
            # The rest of the motion plan - title, idle life, beats, weather,
            # exit, and the per-item travel / morph / counter already sitting
            # on the doodle items - is held to the renderer's vocabulary by
            # the same cleaner an animation.json episode goes through.
            for key in MOTION_KEYS:
                if key in frame:
                    out[key] = frame[key]
            if "title_animation" not in out:
                out["title_animation"] = RHYTHMS[index % len(RHYTHMS)][2]
            mav.clean_motion(out, DOODLE_SHAPES)
            if not out["doodle"]:
                out["type"] = "card"
        if out["type"] == "3d_models":
            # A model is one folder below this project's inspirations/3d_models
            # directory. The folder name, not an absolute path, is what survives
            # in diagrams.json; the mesh inside it is resolved again at plan time.
            settings = m3v.normalise_3d_frame(frame, project.folder)
            if settings is None:
                out["type"] = "card"
            else:
                out["model"] = settings["model"]
                if settings.get("procedural"):
                    out["procedural"] = True
                    out["model_brief"] = settings.get("modelBrief") or ""
                else:
                    out["model_file"] = settings["modelFile"]
                out["animation"] = settings["animation"]
                out["camera"] = settings["camera"]
                out["environment"] = settings["environment"]
                out["model_scale"] = settings["modelScale"]
                out["physics"] = settings["physics"]
                out["material_mode"] = settings["materialMode"]
                if settings.get("assets"):
                    out["assets"] = settings["assets"]
                clip = str(frame.get("animation_clip") or "").strip()[:120]
                if clip:
                    out["animation_clip"] = clip
        if out["type"] == "inspired_by_images":
            # As with 3D models, the planner gets exact project-owned names and
            # the portable relative form is what belongs in diagrams.json.
            config = inspired.normalise_frame_config({**frame, "id": out["id"]}, project.folder)
            if config is None:
                out["type"] = "card"
            else:
                out.update(config)
        if out["type"] == "ai_generated_images":
            # The plan owns only the editable visual concept.  Provider-neutral
            # safety and no-text rules are appended at generation time.
            prompt = str(frame.get("image_prompt") or frame.get("prompt") or "").strip()
            if not prompt:
                out["type"] = "card"
            else:
                out["image_prompt"] = prompt[:1200]
                style = str(frame.get("style_suffix") or "").strip()
                negative = str(frame.get("negative_prompt") or "").strip()
                if style:
                    out["style_suffix"] = style[:400]
                if negative:
                    out["negative_prompt"] = negative[:400]
        if out["type"] == "doodle":
            # The description is kept next to the items it produced: it costs a
            # few tokens, and it is what a later "redraw just this frame" pass
            # would send back to the model.
            out["doodle_prompt"] = str(frame.get("doodle_prompt") or "").strip()[:200]
            raw = frame.get("doodle")
            out["doodle"] = fix_doodle(raw if isinstance(raw, list) else [])
            if not out["doodle"]:
                out["type"] = "card"
        if out["type"] == "stick":
            out["scene"] = fix_scene(frame.get("scene") or [])
            if not out["scene"]:
                out["type"] = "card"
        if out["type"] == "card":
            out["quote"] = str(frame.get("quote") or out["title"] or "").strip()
            points = frame.get("points") or []
            out["points"] = [str(p).strip() for p in points if str(p).strip()][:3]
        # A still frame is a moving frame too. Anything the planner asked for is
        # carried over; anything it invented is dropped here, so a name outside
        # the vocabulary can never reach a render. What it leaves out is decided
        # by the rotation at render time, not frozen into the plan - that way
        # re-rendering an old plan picks up a better default.
        if out["type"] in MOTION_TYPES or out["type"] == "3d_models":
            keep_still_motion(frame, out)
        cleaned.append(out)

    ensure_inspired_image_coverage(cleaned, project)
    total_chars = sum(len(f["narration"]) for f in cleaned) or 1
    seconds = spoken_seconds(project, language)
    for frame in cleaned:
        share = len(frame["narration"]) / total_chars
        frame["seconds"] = round(max(2.5, seconds * share), 2)
    ensure_animated_majority(
        cleaned, moving_minimum(len(cleaned), animated_share, allowed), allowed
    )
    return cleaned


def fix_scene(items: list) -> list[dict]:
    """Keep the scene inside the canvas and inside the vocabulary."""
    allowed = {"figure", "bubble", "box", "arrow", "icon", "text", "divider"}
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in allowed:
            continue
        item = dict(item)
        item["kind"] = kind
        # The model is told to write "thought": true, and sometimes writes the
        # hint instead. Normalise onto the flag and leave the kind alone: this
        # used to rewrite kind to "thought", which no drawer answered to, so
        # the bubble silently drew nothing.
        if kind == "bubble" and (item.get("thought") or item.get("kind_hint") == "thought"):
            item["thought"] = True
        item.pop("kind_hint", None)
        for axis in ("x", "y"):
            if isinstance(item.get(axis), (int, float)):
                item[axis] = min(0.95, max(0.05, float(item[axis])))
        for pair in ("from", "to"):
            point = item.get(pair)
            if isinstance(point, list) and len(point) == 2:
                item[pair] = [
                    min(0.98, max(0.02, float(v))) if isinstance(v, (int, float)) else 0.5
                    for v in point
                ]
        out.append(item)
    # Eight, not ten: the figures and type are drawn larger now, and a crowded
    # scene is the one thing that undoes that on a phone-sized frame.
    return out[:8]


def fix_doodle(items: list) -> list[dict]:
    """Keep a sketch inside the canvas and inside the vocabulary.

    Mirrors fix_scene. An item naming something the renderer does not know is
    dropped rather than drawn empty, and a frame left with no items at all is
    downgraded to a card by the caller."""
    named = {"shape": DOODLE_SHAPES, "prop": DOODLE_PROPS}
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in DOODLE_KINDS:
            continue
        item = dict(item)
        item["kind"] = kind
        if kind in named:
            name = str(item.get("name") or "").strip().lower()
            if name not in named[kind]:
                continue
            item["name"] = name
        if kind == "figure":
            if str(item.get("pose") or "").lower() not in DOODLE_POSES:
                item["pose"] = "stand"
            body = str(item.get("body") or "stick").lower()
            item["body"] = body if body in DOODLE_BODIES else "stick"
            prop = str(item.get("prop") or "none").lower()
            item["prop"] = prop if prop in DOODLE_PROPS else "none"
        if kind == "character":
            fix_character(item)
        if kind in ("figure", "face"):
            field = "face" if kind == "figure" else "mood"
            if str(item.get(field) or "").lower() not in DOODLE_MOODS:
                item[field] = "neutral"
        if str(item.get("fill") or "none").lower() not in DOODLE_FILLS:
            item["fill"] = "none"
        for axis in ("x", "y"):
            if isinstance(item.get(axis), (int, float)):
                item[axis] = min(0.95, max(0.05, float(item[axis])))
        if isinstance(item.get("scale"), (int, float)):
            item["scale"] = min(3.0, max(0.2, float(item["scale"])))
        for pair in ("from", "to"):
            point = item.get(pair)
            if isinstance(point, list) and len(point) == 2:
                item[pair] = [
                    min(0.98, max(0.02, float(v))) if isinstance(v, (int, float)) else 0.5
                    for v in point
                ]
        if isinstance(item.get("points"), list):
            item["points"] = [
                [min(0.98, max(0.02, float(p[0]))), min(0.98, max(0.02, float(p[1])))]
                for p in item["points"]
                if isinstance(p, list) and len(p) == 2
                and all(isinstance(v, (int, float)) for v in p)
            ][:12]
            if len(item["points"]) < 2:
                continue
        out.append(item)
    # Ten, not eight: a ground line and a carried prop are each one visual
    # thing, where a stick figure plus its bubble is two.
    return out[:10]


def save_timing(plan_file: Path, frames: list[dict]) -> None:
    """Write the frames' seconds, and the `at` of every beat and character
    acting change, back to the plan - touching nothing else - so
    make_video.py cuts and sounds the moments the clips were drawn with."""
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    by_id = {str(frame["id"]): frame for frame in frames}
    for frame in plan.get("frames") or []:
        live = by_id.get(str(frame.get("id")))
        if not live:
            continue
        if live.get("seconds"):
            frame["seconds"] = live["seconds"]
        for saved, used in zip(frame.get("beats") or [], live.get("beats") or []):
            if isinstance(saved, dict) and isinstance(used, dict) and "at" in used:
                saved["at"] = used["at"]
        for saved, used in zip(frame.get("doodle") or [], live.get("doodle") or []):
            if not (isinstance(saved, dict) and isinstance(used, dict)):
                continue
            for a, b in zip(saved.get("acting") or [], used.get("acting") or []):
                if isinstance(a, dict) and isinstance(b, dict) and "at" in b:
                    a["at"] = b["at"]
    plan_file.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")


def fix_character(item: dict) -> None:
    """Hold a rigged character to the names character.mjs draws.

    A field it does not know is dropped so the renderer's own default stands,
    and acting beats are cut to what can actually play: a fraction of the
    frame and at least one change the rig knows."""
    choices = {
        "pose": mav.CHARACTER_POSES, "face": mav.CHARACTER_FACES,
        "emote": mav.CHARACTER_EMOTES, "prop": mav.CHARACTER_PROPS,
        "build": mav.CHARACTER_BUILDS, "hair": mav.CHARACTER_HAIRS,
        "outfit": mav.CHARACTER_OUTFITS, "framing": mav.CHARACTER_FRAMINGS,
    }
    for field, allowed in choices.items():
        value = str(item.get(field) or "").strip().lower()
        if value in allowed:
            item[field] = value
        else:
            item.pop(field, None)
    if item.get("facing") not in ("left", "right"):
        item.pop("facing", None)
    # beard, accessories, glasses, variant, palette: checked the cast's way.
    look = cast_lib.clean_look(item)
    for field in ("beard", "accessories", "glasses", "variant", "palette"):
        if field in look:
            item[field] = look[field]
        else:
            item.pop(field, None)
    if item.get("cast") is not None:
        cid = str(item["cast"]).strip()
        if cid:
            item["cast"] = cid
        else:
            item.pop("cast")
    item["narrator"] = bool(item.get("narrator") or item.get("talk"))
    item.pop("talk", None)
    # The rig has its own idle motion; a whole-body "life" would fight it.
    item.pop("life", None)
    beats = []
    for beat in item.get("acting") or []:
        if not isinstance(beat, dict) or not isinstance(beat.get("at"), (int, float)):
            continue
        clean = {"at": round(min(0.95, max(0.0, float(beat["at"]))), 3)}
        word = str(beat.get("word") or "").strip()
        if word and len(word) <= 40:
            clean["word"] = word
        for field in ("pose", "face", "emote", "prop"):
            value = str(beat.get(field) or "").strip().lower()
            if value in choices[field]:
                clean[field] = value
        if len(set(clean) - {"at", "word"}):
            beats.append(clean)
    item["acting"] = sorted(beats, key=lambda b: b["at"])[:4]
    if not item["acting"]:
        item.pop("acting")


def write_plan(path: Path, project: common.Project, language: str, frames: list[dict],
               theme_name: str, aspect: str) -> None:
    payload = {
        "meta": {
            "project": project.folder.name,
            "episode": project.episode,
            "language": language,
            "theme": theme_name,
            "aspect": aspect,
            "frames": len(frames),
            "estimated_seconds": round(spoken_seconds(project, language), 1),
        },
        "frames": frames,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def render(manifest: dict, verbose: bool) -> tuple[list[str], list[dict]]:
    """Hand the manifest to render.mjs and read back what it drew."""
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not on PATH. Install Node 18+ to render frames.")
    if not (RENDER_DIR / "node_modules").is_dir():
        raise SystemExit(
            f"Render dependencies are missing. Run:\n  cd {RENDER_DIR} && npm install"
        )

    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as handle:
        json.dump(manifest, handle, ensure_ascii=False)
        manifest_path = Path(handle.name)
    try:
        process = subprocess.run(
            [node, str(RENDER_SCRIPT), str(manifest_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    finally:
        manifest_path.unlink(missing_ok=True)

    result = {"written": [], "failures": []}
    for line in (process.stdout or "").splitlines():
        if line.startswith("RESULT "):
            result = json.loads(line[len("RESULT "):])
        elif line.strip():
            print(line.rstrip())
    if process.stderr and (verbose or not result["written"]):
        print(process.stderr.rstrip(), file=sys.stderr)
    if not result["written"] and not result["failures"] and process.returncode != 0:
        raise SystemExit("The renderer failed before drawing anything.")
    return result["written"], result["failures"]


def _theme_colour(value: object) -> str:
    """Return a safe six-digit colour that ffmpeg's ``color`` source accepts."""
    colour = str(value or "#111111").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{3}", colour):
        colour = "".join(channel * 2 for channel in colour)
    return colour if re.fullmatch(r"[0-9a-fA-F]{6}", colour) else "111111"


def inspired_animation_filter(animation: dict, *, seconds: float, width: int,
                              height: int, fps: int, background: str) -> str:
    """Build the ffmpeg graph for one rendered inspired-image poster.

    The browser has already made the collage at its final output dimensions.
    We animate that complete composition with an optional alpha reveal and
    camera move; treating it as one camera plate preserves each image's aspect
    ratio exactly, including the breathing room introduced by ``fit: contain``.
    """
    frames = max(2, round(seconds * fps))
    last = max(1, frames - 1)
    motion = str(animation.get("motion") or "none")
    # The input is looped at the delivery frame rate before it reaches xfade.
    # `zoompan` looks tempting here, but it reports an indeterminate frame rate
    # to xfade on recent ffmpeg builds.  Frame-evaluated scale/crop gives the
    # same gentle camera behaviour with a dependable time base.
    base = (
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        f"fps={fps},settb=AVTB,setpts=PTS-STARTPTS"
    )
    if motion == "zoom-in":
        scale = f"1+0.06*n/{last}"
        camera = (
            f",scale=w='trunc(iw*({scale})/2)*2':"
            f"h='trunc(ih*({scale})/2)*2':eval=frame,"
            f"crop={width}:{height}:(in_w-out_w)/2:(in_h-out_h)/2"
        )
    elif motion == "zoom-out":
        scale = f"1.06-0.06*n/{last}"
        camera = (
            f",scale=w='trunc(iw*({scale})/2)*2':"
            f"h='trunc(ih*({scale})/2)*2':eval=frame,"
            f"crop={width}:{height}:(in_w-out_w)/2:(in_h-out_h)/2"
        )
    elif motion == "pan-left":
        enlarged_width = round(width * 1.06) // 2 * 2
        enlarged_height = round(height * 1.06) // 2 * 2
        camera = (
            f",scale={enlarged_width}:{enlarged_height},"
            f"crop={width}:{height}:'(in_w-out_w)*(1-n/{last})':(in_h-out_h)/2"
        )
    elif motion == "pan-right":
        enlarged_width = round(width * 1.06) // 2 * 2
        enlarged_height = round(height * 1.06) // 2 * 2
        camera = (
            f",scale={enlarged_width}:{enlarged_height},"
            f"crop={width}:{height}:'(in_w-out_w)*n/{last}':(in_h-out_h)/2"
        )
    else:
        camera = ""
    image = f"{base}{camera},format=rgba"
    entrance = str(animation.get("entrance") or "fade")
    reveal = min(seconds, max(0.15, float(animation.get("seconds") or 0.7)))
    progress = f"min(T/{reveal:.3f},1)"
    overlay = "overlay=shortest=1:format=auto"
    if entrance in {"slide-left", "slide-right", "slide-up", "slide-down"}:
        # A clipped overlay slide feels more deliberate than moving the entire
        # canvas, and it keeps the title/caption background stable.  `overlay`
        # names the timestamp `t`; only `geq` below knows it as `T`.
        slide = progress.replace("T/", "t/")
        if entrance == "slide-left":
            overlay = f"overlay=x='W*(1-{slide})':y=0:shortest=1:format=auto"
        elif entrance == "slide-right":
            overlay = f"overlay=x='-W*(1-{slide})':y=0:shortest=1:format=auto"
        elif entrance == "slide-up":
            overlay = f"overlay=x=0:y='H*(1-{slide})':shortest=1:format=auto"
        else:
            overlay = f"overlay=x=0:y='-H*(1-{slide})':shortest=1:format=auto"
        image += "[image]"
    elif entrance == "fade":
        image += f",fade=t=in:st=0:d={reveal:.3f}:alpha=1[image]"
    else:
        # `geq` works on the alpha channel only; RGB stays untouched.  The
        # masks give direction, a radial opening, or deliberately rough marks
        # without squeezing the completed image plate.
        if entrance == "left-to-right-wipe":
            alpha = f"if(lte(X,W*{progress}),255,0)"
        elif entrance == "right-to-left-wipe":
            alpha = f"if(gte(X,W*(1-{progress})),255,0)"
        elif entrance == "top-to-bottom-wipe":
            alpha = f"if(lte(Y,H*{progress}),255,0)"
        elif entrance == "bottom-to-top-wipe":
            alpha = f"if(gte(Y,H*(1-{progress})),255,0)"
        elif entrance == "radial-reveal":
            alpha = f"if(lte(hypot(X-W/2,Y-H/2),hypot(W/2,H/2)*{progress}),255,0)"
        elif entrance == "glitch-reveal":
            alpha = f"if(lte(mod(Y,48),48*{progress}),255,0)"
        else:  # dissolve and particle-reveal: a stable, dot-like reveal.
            alpha = f"if(lte(mod(X*37+Y*17,97),97*{progress}),255,0)"
        # GEQ is intentionally active only during the short entrance; after
        # that it passes the 1080p plate through untouched instead of paying a
        # per-pixel expression cost for the rest of the narration beat.
        image += (
            f",geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{alpha}':"
            f"enable='lte(t,{reveal:.3f})'[image]"
        )
    return (
        f"{image};color=c=0x{background}:s={width}x{height}:r={fps}:"
        f"d={seconds:.3f},fps={fps},settb=AVTB,setpts=PTS-STARTPTS,format=rgba[background];[background][image]"
        f"{overlay},"
        f"trim=duration={seconds:.3f},setpts=PTS-STARTPTS,format=yuv420p[out]"
    )


def render_inspired_clips(frames: list[dict], manifest: dict, ffmpeg: str,
                          verbose: bool) -> list[str]:
    """Turn planned inspired-image posters into animated clips beside the PNGs.

    A failed enhancement leaves the correctly rendered poster in place and is
    reported as a warning.  That is safer than replacing a usable source frame
    with a generic fallback card just because a video effect was unavailable.
    """
    written: list[str] = []
    out_dir = Path(manifest["outDir"])
    fps = int(manifest.get("fps") or mav.DEFAULT_FPS)
    background = _theme_colour((manifest.get("theme") or {}).get("bg"))

    for frame in frames:
        animation = frame.get("animation")
        if not isinstance(animation, dict):
            continue
        poster = out_dir / f"{frame['id']}.png"
        if not poster.is_file():
            print(f"  {frame['id']}  WARNING: no rendered poster; image animation skipped.", file=sys.stderr)
            continue
        seconds = max(1.0, float(frame.get("seconds") or 4.0))
        clip = out_dir / f"{frame['id']}.mp4"
        temporary = out_dir / f".{frame['id']}.inspired.tmp.mp4"
        graph = inspired_animation_filter(
            animation, seconds=seconds, width=int(manifest["width"]),
            height=int(manifest["height"]), fps=fps, background=background,
        )
        command = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-framerate", str(fps), "-t", f"{seconds:.3f}", "-i", str(poster),
            "-filter_complex", graph, "-map", "[out]", "-t", f"{seconds:.3f}",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "12",
            "-movflags", "+faststart", str(temporary),
        ]
        if verbose:
            print("  $ " + " ".join(command))
        process = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if process.returncode != 0 or not temporary.is_file():
            temporary.unlink(missing_ok=True)
            message = (process.stderr or process.stdout or "ffmpeg did not produce a clip").strip()
            print(f"  {frame['id']}  WARNING: image animation skipped: {message[-300:]}", file=sys.stderr)
            continue
        temporary.replace(clip)
        written.append(clip.name)
        print(f"  {clip.name}  ({round(seconds * fps)} frames, {clip.stat().st_size / 1024:.0f} KB)")
    return written


def motion_renderer_vocab() -> dict:
    """The vocabulary frame_motion.js actually implements, as JSON."""
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not on PATH.")
    process = subprocess.run(
        [node, str(MOTION_SCRIPT), "--vocab"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if process.returncode != 0:
        raise SystemExit((process.stderr or process.stdout).strip()[-2000:])
    return json.loads(process.stdout.strip().splitlines()[-1])


def check_motion_vocab() -> int:
    """Fail loudly if the Python lists and the renderer's have drifted apart.

    A name that only one side knows is the one way this vocabulary can break
    quietly: the plan validates, the render runs, and the frame comes back with
    no motion on it at all.
    """
    renderer = motion_renderer_vocab()
    here = {
        "TEXT": TEXT_ANIMATIONS, "STAGE": STAGE_ANIMATIONS,
        "MOTIONS": tuple(MOTIONS), "LIFE": STILL_LIFE,
        "ACCENTS": ACCENTS, "EXITS": STILL_EXITS,
    }
    problems = []
    for name, mine in here.items():
        theirs = tuple(renderer.get(name) or ())
        if tuple(mine) != theirs:
            problems.append(
                f"{name}:\n  python  {', '.join(mine)}\n  renderer {', '.join(theirs)}"
            )
    if problems:
        print("motion vocabulary has drifted:", file=sys.stderr)
        for problem in problems:
            print("  " + problem.replace("\n", "\n  "), file=sys.stderr)
        return 1
    total = sum(len(values) for values in here.values())
    print(f"motion vocabulary matches: {total} names across {len(here)} lists.")
    return 0


def _pick(frame: dict, key: str, allowed: tuple[str, ...],
          fallback: str, override: str | None = None) -> str:
    """What the author asked for, what the command line asked for, or the
    rotation's own choice - in that order, and never a name off the list."""
    for candidate in (frame.get(key), override, fallback):
        value = str(candidate or "").strip()
        if value in allowed:
            return value
    return fallback if fallback in allowed else allowed[0]


def motion_spec(frame: dict, index: int, total: int,
                overrides: dict | None = None) -> dict:
    """How one still frame should move.

    Nothing here is required of a planner: a frame with no motion keys at all
    still gets a considered entrance, because the rotation decides by position
    and by type. An author who does name a key wins over the rotation, so a
    frame can be directed without every other frame having to be.
    """
    overrides = overrides or {}
    rhythm = MOTION_RHYTHMS[(index - 1) % len(MOTION_RHYTHMS)]
    title, subtitle, camera, accent = rhythm
    kind = str(frame.get("type") or "")
    rotation = STAGE_ROTATION.get(kind)
    # The stage rotation counts this frame's place among frames of its OWN
    # type, not its place in the deck. A deck that alternates card, mermaid,
    # card, mermaid would otherwise only ever reach the even positions of each
    # rotation and give every card the same entrance.
    ordinal = int(frame.get("type_index") or index)
    stage = rotation[(ordinal - 1) % len(rotation)] if rotation else "auto"

    # An inspired frame may already carry the planner's own camera direction
    # from the ffmpeg path; honour it rather than overruling a deliberate choice.
    animation = frame.get("animation")
    push = "auto"
    if kind in IMAGE_TYPES:
        camera = "none"
        if isinstance(animation, dict):
            stage = INSPIRED_ENTRANCE_STAGE.get(str(animation.get("entrance")), stage)
            push = INSPIRED_MOTION_PUSH.get(str(animation.get("motion")), "auto")

    return {
        "push": _pick(frame, "push", IMAGE_PUSHES, push),
        "seed": str(frame.get("seed") or frame.get("id") or index),
        "title": _pick(frame, "title_animation", TEXT_ANIMATIONS, title,
                       overrides.get("title")),
        "subtitle": _pick(frame, "subtitle_animation", TEXT_ANIMATIONS, subtitle,
                          overrides.get("subtitle")),
        "stage": _pick(frame, "stage_animation", STAGE_ANIMATIONS, stage,
                       overrides.get("stage")),
        "motion": _pick(frame, "motion", tuple(MOTIONS), camera,
                        overrides.get("camera")),
        "life": _pick(frame, "life", STILL_LIFE, "auto", overrides.get("life")),
        "accent": _pick(frame, "accent", ACCENTS, accent, overrides.get("accent")),
        "exit": _pick(frame, "exit", STILL_EXITS, "none", overrides.get("exit")),
        # The deck's progress bar creeps from the last frame's share to this one's.
        "progress": ({"from": (index - 1) / total, "to": index / total}
                     if total and index else None),
    }


def render_motion_clips(frames: list[dict], manifest: dict, ffmpeg: str,
                        verbose: bool, parallel: int = 1,
                        overrides: dict | None = None) -> tuple[list[str], list[dict]]:
    """Give each finished still frame a GSAP timeline and write it as an MP4.

    The PNG stays where it is: it is the poster, the preview in the folder and
    the fallback if a clip is ever missing, exactly as it is for an `animated`
    frame. make_video.py prefers NN.mp4 over NN.png with no change at all.

    Frames are rendered in chunks so one headless browser draws several of
    them, and each chunk's PNG sequences are encoded and thrown away before the
    next chunk starts - a whole deck's uncompressed frames at once is gigabytes.
    """
    if not MOTION_SCRIPT.is_file():
        raise SystemExit(f"Motion renderer not found: {MOTION_SCRIPT}")
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not on PATH. Install Node 18+ to render motion.")

    out_dir = Path(manifest["outDir"])
    fps = int(manifest.get("fps") or mav.DEFAULT_FPS)
    total = int(manifest.get("total") or len(frames))
    written: list[str] = []
    failures: list[dict] = []
    lock = threading.Lock()
    chunks = [frames[at:at + MOTION_CHUNK]
              for at in range(0, len(frames), MOTION_CHUNK)]

    def draw(chunk: list[dict]) -> None:
        with tempfile.TemporaryDirectory(prefix="frame-motion-") as temporary:
            root = Path(temporary)
            plan = []
            for frame in chunk:
                seconds = max(1.0, float(frame.get("seconds") or 4.0))
                entry = dict(frame)
                entry["outDir"] = str(root / str(frame["id"]))
                entry["frames"] = max(2, round(seconds * fps))
                entry["motion"] = motion_spec(
                    frame, int(frame.get("index") or 0), total, overrides
                )
                if frame["type"] == "ai_generated_images":
                    entry["imageFile"] = str(out_dir / f"{frame['id']}.png")
                plan.append(entry)
            job = {**{key: value for key, value in manifest.items() if key != "frames"},
                   "fps": fps, "frames": plan}
            manifest_path = root / "motion.json"
            manifest_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
            process = subprocess.run(
                [node, str(MOTION_SCRIPT), str(manifest_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            result = {"written": [], "failures": []}
            for line in (process.stdout or "").splitlines():
                if line.startswith("RESULT "):
                    result = json.loads(line[len("RESULT "):])
                elif line.strip():
                    with lock:
                        print(line.rstrip(), flush=True)
            if process.stderr and (verbose or not result["written"]):
                print(process.stderr.rstrip()[-2000:], file=sys.stderr)
            drawn = {str(entry["id"]): entry for entry in result["written"]}
            with lock:
                failures.extend(result["failures"])

            for frame in chunk:
                frame_id = str(frame["id"])
                if frame_id not in drawn:
                    continue
                sequence = root / frame_id
                clip = out_dir / f"{frame_id}.mp4"
                # Encode beside the frames and move the clip over only once it
                # is whole: ffmpeg leaves a header-only stub when it fails part
                # way, and a rerun would take that stub for a finished frame.
                staged = sequence.parent / f"{frame_id}.mp4"
                try:
                    mav.encode_sequence(ffmpeg, sequence, staged, fps=fps, crf=12,
                                        preset="veryfast", verbose=verbose)
                    shutil.move(str(staged), clip)
                except SystemExit as error:
                    with lock:
                        failures.append({"id": frame_id, "error": str(error)})
                    continue
                with lock:
                    written.append(clip.name)
                    print(f"  {clip.name}  ({drawn[frame_id]['frames']} frames, "
                          f"{clip.stat().st_size / 1024:.0f} KB)", flush=True)

    if parallel <= 1 or len(chunks) <= 1:
        for chunk in chunks:
            draw(chunk)
    else:
        with ThreadPoolExecutor(max_workers=min(parallel, len(chunks))) as pool:
            list(pool.map(draw, chunks))
    order = {str(frame["id"]): index for index, frame in enumerate(frames)}
    written.sort(key=lambda name: order.get(Path(name).stem, len(order)))
    failures.sort(key=lambda failure: order.get(str(failure["id"]), len(order)))
    return written, failures


def render_clips(frames: list[dict], manifest: dict, ffmpeg: str,
                 verbose: bool, parallel: int = 1) -> tuple[list[str], list[dict]]:
    """Draw each `animated` frame as a short MP4 beside the deck's PNGs.

    The clip is encoded near-losslessly: make_video.py re-encodes it once more
    when it cuts the deck together, and two passes at delivery quality show.
    A poster PNG is written alongside so the frame still previews in the folder
    and so there is something to fall back on if the clip is ever missing.

    `parallel` clips are drawn at once. Each one is its own node process with
    its own Chromium, its own temp dir and its own NN.mp4 / NN.png, so nothing
    is shared between them; the returned lists keep the frames' plan order.
    """
    written: list[str] = []
    failures: list[dict] = []
    out_dir = Path(manifest["outDir"])
    fps = int(manifest.get("fps") or 30)
    lock = threading.Lock()

    def draw(frame: dict) -> None:
        seconds = max(1.0, float(frame.get("seconds") or 4.0))
        scene = {
            "id": frame["id"],
            "frames": max(2, round(seconds * fps)),
            "seed": frame.get("seed"),
            "index": frame.get("index"),
            "kicker": frame.get("kicker", ""),
            "title": frame.get("title", ""),
            "subtitle": frame.get("subtitle", ""),
            "caption": frame.get("caption", ""),
            "doodle": frame.get("doodle") or [],
            "entrance": frame.get("entrance") or DEFAULT_ENTRANCE,
            "motion": frame.get("motion") or "none",
        }
        for key in ("stagger", "entrance_seconds", *MOTION_KEYS):
            if key in frame:
                scene[key] = frame[key]
        if frame.get("lottie"):
            scene["lottie"] = frame["lottie"]
        # What a talking character says inside this clip (speech_timing.py).
        for key in ("speech", "envelope"):
            if frame.get(key):
                scene[key] = frame[key]
        clip = out_dir / f"{frame['id']}.mp4"
        try:
            with tempfile.TemporaryDirectory(prefix="diagram-clip-") as temporary:
                sequence = Path(temporary) / "frames"
                mav.render_scene_frames(
                    [scene], sequence,
                    theme=manifest["theme"], width=manifest["width"],
                    height=manifest["height"], fps=fps,
                    language=manifest.get("language", "en"),
                    brand=manifest.get("brand", ""), scale=manifest.get("scale", 1.0),
                    browser=manifest.get("browser"), deck=True,
                    total=manifest.get("total", 0), verbose=verbose,
                )
                # Encode beside the frames and move the clip over only once
                # it is whole: ffmpeg leaves a header-only stub when it fails
                # part way, and a rerun would take that stub for a finished
                # frame and hand it to make_video.py, which cannot read it.
                staged = Path(temporary) / clip.name
                mav.encode_sequence(ffmpeg, sequence, staged, fps=fps, crf=12,
                                    preset="veryfast", verbose=verbose)
                shutil.move(str(staged), clip)
                poster = sorted(sequence.glob("*.png"))[-1]
                shutil.copyfile(poster, out_dir / f"{frame['id']}.png")
            with lock:
                written.append(clip.name)
                print(f"  {clip.name}  ({scene['frames']} frames, "
                      f"{clip.stat().st_size / 1024:.0f} KB)", flush=True)
        except SystemExit as error:
            with lock:
                failures.append({"id": frame["id"], "error": str(error)})
                print(f"  {frame['id']}  FAILED  {str(error)[:200]}",
                      file=sys.stderr, flush=True)

    if parallel <= 1 or len(frames) <= 1:
        for frame in frames:
            draw(frame)
    else:
        with ThreadPoolExecutor(max_workers=min(parallel, len(frames))) as pool:
            list(pool.map(draw, frames))
        order = {frame["id"]: index for index, frame in enumerate(frames)}
        written.sort(key=lambda name: order.get(Path(name).stem, len(order)))
        failures.sort(key=lambda failure: order.get(failure["id"], len(order)))
    return written, failures


def finished_output(frame: dict, out_dir: Path, plans_root: Path,
                    no_clips: bool = False, motion: bool = False) -> str | None:
    """Name of the file that already finishes this frame, or None.

    A rerun must not throw away work that is done: a still is done when its PNG
    exists, a moving frame only when its MP4 exists (an `animated` frame that
    has a poster but no clip still owes us the clip), and a 3d_models frame is
    done when its clip is published or when its page has already been planned
    (the page under 3d_threejs/<id>/ is hand-built and is never regenerated).

    With motion on, a still frame is a moving frame too, so it owes a clip as
    well. Re-drawing its poster costs a screenshot; the one frame that costs
    real money, an `ai_generated_images` picture, is reused from disk by
    ai_image_jobs rather than requested again.
    """
    frame_id = str(frame["id"])
    kind = frame["type"]
    png = out_dir / f"{frame_id}.png"
    mp4 = out_dir / f"{frame_id}.mp4"
    if kind == "3d_models":
        if mp4.is_file():
            return mp4.name
        plan = plans_root / frame_id / m3v.PLAN_MD
        return f"{m3v.PLANS_DIRNAME}/{frame_id}/{plan.name}" if plan.is_file() else None
    moving = kind == "animated" or (
        kind == "inspired_by_images" and isinstance(frame.get("animation"), dict)
    ) or (motion and kind in MOTION_TYPES)
    if moving and not no_clips:
        return mp4.name if mp4.is_file() else None
    return png.name if png.is_file() else None


def fallback_frames(frames: list[dict], failures: list[dict]) -> list[dict]:
    """A mermaid diagram that would not parse still owes us an image; redraw it
    as the card it was already carrying the text for."""
    broken = {f["id"] for f in failures}
    out = []
    for frame in frames:
        if frame["id"] not in broken:
            continue
        # A clip that would not render is still a perfectly good sketch.
        if frame["type"] == "animated" and frame.get("doodle"):
            still = dict(frame)
            still["type"] = "doodle"
            out.append(still)
            continue
        card = dict(frame)
        card["type"] = "card"
        card["quote"] = frame.get("quote") or frame.get("title") or ""
        card["points"] = frame.get("points") or []
        card.pop("mermaid", None)
        card.pop("scene", None)
        card.pop("doodle", None)
        card.pop("images", None)
        card.pop("prepared_images", None)
        card.pop("layout", None)
        card.pop("image_prompt", None)
        card.pop("style_suffix", None)
        card.pop("negative_prompt", None)
        out.append(card)
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Plan and render a numbered diagram sequence from script.txt.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    # Optional so --check-motion can be run on its own, with no project.
    parser.add_argument("project", nargs="?", help="Folder holding script.txt.")
    parser.add_argument(
        "--plan", help="Default: <project>/diagrams.json."
    )
    parser.add_argument(
        "--theme", default=themes.DEFAULT_THEME, choices=themes.names(),
        help="Colour palette every frame is drawn in.",
    )
    parser.add_argument(
        "--background", choices=themes.TEXTURES, default=None,
        help="Background texture; default is the theme's own (e.g. crumpled, grain-mesh, grid).",
    )
    parser.add_argument(
        "--aspect", default=None, choices=sorted(common.ASPECTS),
        help="Frame shape. Default: 9:16 for shorts, 16:9 otherwise.",
    )
    parser.add_argument(
        "--frames", type=int, default=None, metavar="N",
        help="How many frames to plan. Default: one per ~7s of narration.",
    )
    parser.add_argument(
        "--types", default="all", metavar="TYPE,...",
        help="Frame types the planner may use, comma-separated, or 'all'. "
             f"Choose from {', '.join(FRAME_TYPES)}. A planned frame of any "
             "other type is redrawn as the nearest allowed one.",
    )
    parser.add_argument(
        "--animated-share", type=float, default=None, metavar="0..1",
        help="Minimum fraction of frames that must move (animated or "
             "3d_models). Default: more than half. 0 lifts the requirement.",
    )
    parser.add_argument(
        "--provider", choices=common.PROVIDERS, default="gemini",
        help="Which text model writes the plan.",
    )
    parser.add_argument("--model", help="Override the provider's default text model.")
    parser.add_argument("--api-key", help="Override the key from .env.")
    parser.add_argument(
        "--image-provider", choices=common.PROVIDERS, default="openai",
        help="Provider for ai_generated_images frames.",
    )
    parser.add_argument(
        "--image-quality", choices=("low", "medium", "high"), default="medium",
        help="Quality for ai_generated_images frames.",
    )
    parser.add_argument("--image-model", help="Override the selected image model.")
    parser.add_argument("--image-api-key", help="Override the image provider key from .env.")
    parser.add_argument(
        "--image-parallel", type=int, default=1, metavar="N",
        help=f"ai_generated_images requests in flight, 1-{image_generator.MAX_PARALLEL}.",
    )
    parser.add_argument(
        "--overwrite-ai-images", action="store_true",
        help="Regenerate existing diagrams/NN.png files for ai_generated_images frames.",
    )
    parser.add_argument(
        "--replan", action="store_true",
        help="Ask the model again even though the drawing plan already exists.",
    )
    parser.add_argument(
        "--render-only", action="store_true",
        help="Draw the existing diagrams.json without calling any model.",
    )
    parser.add_argument("--brand", default="", help="Small mark in the frame footer.")
    parser.add_argument(
        "--diagram-prompt", metavar="FILE",
        help=f"Producer guidance for the plan. Default: <project>/{DIAGRAM_PROMPT_FILENAME} when it exists.",
    )
    parser.add_argument("--out-dir", help=f"Default: <project>/{DIAGRAMS_DIRNAME}/.")
    parser.add_argument("--scale", type=float, default=1.0, help="Pixel density, 1-2.")
    parser.add_argument("--browser", help="Path to a Chrome or Edge executable.")
    parser.add_argument(
        "--only", help="Comma-separated frame ids to redraw, e.g. 03,07."
    )
    parser.add_argument(
        "--redraw", action="store_true",
        help="Draw every frame again. Default: keep frames whose PNG (stills), "
             "MP4 (animated / inspired clips) or 3D plan already exists and draw "
             "only what is missing. --replan and --only also redraw.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show the plan and the filenames, draw nothing, spend nothing.",
    )
    parser.add_argument("--retries", type=int, default=3, help="Attempts at the plan.")
    parser.add_argument(
        "--no-clips", action="store_true",
        help="Draw \"animated\" frames as ordinary stills; skip the MP4s.",
    )
    parser.add_argument(
        "--no-motion", action="store_true",
        help="Leave still frames still. Default: every card, mermaid, stick, "
             "svg and image frame also gets a GSAP clip beside its PNG.",
    )
    parser.add_argument(
        "--title-animation", choices=TEXT_ANIMATIONS, metavar="NAME",
        help="Force how every heading lands: " + ", ".join(TEXT_ANIMATIONS) + ".",
    )
    parser.add_argument(
        "--subtitle-animation", choices=TEXT_ANIMATIONS, metavar="NAME",
        help="Force how every subheading lands (same names as --title-animation).",
    )
    parser.add_argument(
        "--stage-animation", choices=STAGE_ANIMATIONS, metavar="NAME",
        help="Force how every stage arrives: " + ", ".join(STAGE_ANIMATIONS) + ".",
    )
    parser.add_argument(
        "--camera", choices=tuple(MOTIONS), metavar="NAME",
        help="Force the camera move over every still stage: "
             + ", ".join(MOTIONS) + ".",
    )
    parser.add_argument(
        "--accent", choices=ACCENTS, metavar="NAME",
        help="Force the frame-wide flourish: " + ", ".join(ACCENTS) + ".",
    )
    parser.add_argument(
        "--check-motion", action="store_true",
        help="Compare the still-frame motion vocabulary with the renderer's "
             "and exit.",
    )
    parser.add_argument(
        "--clip-parallel", type=int, default=2, metavar="N",
        help=f"\"animated\" clips rendered at once, 1-{MAX_CLIP_PARALLEL}. "
             "Each is a headless browser plus an ffmpeg encode; use 1 to keep "
             "the machine responsive for other work.",
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    common.load_env()
    args = build_parser().parse_args(argv)
    if args.check_motion:
        return check_motion_vocab()
    if not args.project:
        raise SystemExit("A project folder is required.")
    if not 1 <= args.image_parallel <= image_generator.MAX_PARALLEL:
        raise SystemExit(
            f"--image-parallel must be between 1 and {image_generator.MAX_PARALLEL} "
            f"(got {args.image_parallel})."
        )
    if not 1 <= args.clip_parallel <= MAX_CLIP_PARALLEL:
        raise SystemExit(
            f"--clip-parallel must be between 1 and {MAX_CLIP_PARALLEL} "
            f"(got {args.clip_parallel})."
        )

    project = common.load_project(args.project)
    language = str(project.brief.get("language") or "").lower() or detect_language(
        project.script
    )
    # A folder with no input.json is almost always a one-off short here, and a
    # vertical frame is the expensive thing to get wrong.
    aspect = args.aspect or (project.default_aspect() if project.brief else "9:16")
    width, height = common.ASPECTS[aspect]
    theme = themes.get(args.theme, texture=args.background)
    plan_file = plan_path(project.folder, args.plan)
    out_dir = Path(args.out_dir).resolve() if args.out_dir else project.folder / DIAGRAMS_DIRNAME
    wanted = args.frames or suggest_frames(project, language)
    allowed = parse_types(args.types)
    # --no-clips already means "this run produces stills only", so it covers
    # still-frame motion too rather than needing --no-motion as well.
    motion_on = not (args.no_motion or args.no_clips)
    motion_overrides = {
        "title": args.title_animation, "subtitle": args.subtitle_animation,
        "stage": args.stage_animation, "camera": args.camera,
        "accent": args.accent,
    }

    have_plan = plan_file.is_file()
    need_model = not (have_plan and not args.replan) and not args.render_only
    if args.render_only and not have_plan:
        raise SystemExit(f"--render-only needs an existing {plan_file}.")

    print(f"project     {project.folder}")
    spoken = spoken_seconds(project, language)
    print(f"script      {len(project.script)} chars, ~{common.timecode(spoken)} spoken")
    print(f"language    {language}")
    print(f"theme       {theme['name']}  ({'dark' if theme['dark'] else 'light'})")
    print(f"frame       {aspect}  {width}x{height} @{args.scale:g}x")
    print("motion      " + (
        "still frames animated with GSAP"
        + ("  (" + ", ".join(
            f"{key}={value}" for key, value in motion_overrides.items() if value
        ) + ")" if any(motion_overrides.values()) else "")
        if motion_on else "off (--no-motion)"
    ))
    print(f"plan        {plan_file}" + ("" if have_plan else "  (to be written)"))
    print(f"out         {out_dir}")

    guide_path, guidelines = producer_guidelines(project.folder, args.diagram_prompt)
    cast = cast_lib.for_project(project.folder, project.brief.get("channel")) if need_model else {}
    if need_model:
        print(f"guidelines  {guide_path if guide_path else 'none (no ' + DIAGRAM_PROMPT_FILENAME + ')'}")
        print(f"cast        {', '.join(cast) if cast else 'none (no cast in the channel settings)'}")
        model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]
        print(f"model       {args.provider}:{model}  -> {wanted} frames")
        if allowed != FRAME_TYPES:
            print(f"types       {', '.join(allowed)}")
        print(f"moving      >= {moving_minimum(wanted, args.animated_share, allowed)} frames")
        if args.dry_run:
            print("\n--dry-run: no plan on disk yet, so there is nothing to draw.")
            print("Run without --dry-run to write diagrams.json first.")
            return 0
        key = common.api_key_for(args.provider, args.api_key)
        if args.verbose:
            print(f"key         {common.mask(key)}")
        print("\nplanning ...")
        # Parse inside the retry: a malformed JSON reply (unterminated string,
        # missing comma) is a model glitch worth a second attempt, not a fatal error.
        plan_json = common.with_retries(
            lambda: common.extract_json(common.complete_json(
                args.provider, model, SYSTEM,
                plan_prompt(project, language, wanted, allowed, args.animated_share,
                            guidelines=guidelines,
                            cast_block=cast_lib.prompt_block(cast)), key,
                temperature=0.7, max_output_tokens=24000,
            )),
            retries=args.retries, label="plan: ", verbose=args.verbose,
        )
        frames = normalise(plan_json, project, language, allowed, args.animated_share)
        if cast:
            dressed = cast_lib.apply_frames(frames, cast)
            cast_lib.save(project.folder, cast)
            print(f"cast        {dressed} character(s) dressed from the cast")
        write_plan(plan_file, project, language, frames, theme["name"], aspect)
        print(f"wrote       {plan_file}  ({len(frames)} frames)")
        subjects, _ = playbook.three_d_choices(frames)
        repeated = set(subjects) & set(recent_3d(project)[0])
        if repeated:
            print(f"warning     3D subject(s) {', '.join(sorted(repeated))} were used in the last "
                  f"{RECENT_3D_EPISODES} episodes; pass --replan to ask again.")
        record_3d(project, frames)
    else:
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        frames = plan.get("frames") or []
        if not frames:
            raise SystemExit(f"{plan_file} has no frames.")
        print(f"plan        reused, {len(frames)} frames (pass --replan to rewrite)")

    only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
    seen: dict[str, int] = {}
    for position, frame in enumerate(frames, start=1):
        frame["index"] = position
        # Its place among frames of its own type, which is what the stage
        # rotation counts; see motion_spec.
        seen[frame["type"]] = seen.get(frame["type"], 0) + 1
        frame["type_index"] = seen[frame["type"]]
    draw = [f for f in frames if not only or f["id"] in only]
    if only and not draw:
        raise SystemExit(f"No frame matches --only {args.only}.")

    # Rerunning a project must not lose finished frames: by default only the
    # frames with no output yet are drawn. A fresh plan describes new frames,
    # and --only names frames on purpose, so both redraw.
    reused: list[tuple[str, str]] = []
    if not (args.redraw or args.replan or only):
        plans_root = project.folder / m3v.PLANS_DIRNAME
        pending = []
        for frame in draw:
            done = finished_output(frame, out_dir, plans_root, args.no_clips,
                                   motion=motion_on)
            if done and not (frame["type"] == "ai_generated_images" and args.overwrite_ai_images):
                reused.append((frame["id"], done))
            else:
                pending.append(frame)
        draw = pending
    if reused:
        print(f"reusing     {len(reused)} finished frame(s): "
              + " ".join(f"{fid}({name})" for fid, name in reused)
              + "  (pass --redraw to draw them again)")
    if not draw:
        print(f"\nNothing to draw: every frame is already in {out_dir}.")
        print(f"\nNext: python make_video.py {args.project}")
        return 0

    if args.dry_run:
        print()
        for frame in draw:
            moving = motion_on and frame["type"] in MOTION_TYPES
            print(
                f"{frame['id']}.{'mp4' if moving else 'png'}  "
                f"[{frame['type']:7s}] {frame.get('seconds', 0):5.1f}s  "
                f"{frame.get('title', '')}"
            )
            if args.verbose and moving:
                spec = motion_spec(frame, int(frame.get("index") or 0), len(frames),
                                   motion_overrides)
                print("    " + "  ".join(
                    f"{key}:{spec[key]}"
                    for key in ("title", "subtitle", "stage", "motion", "life", "accent", "exit")
                ))
            if args.verbose and frame.get("mermaid"):
                print("    " + frame["mermaid"].replace("\n", "\n    "))
            if args.verbose and frame.get("doodle"):
                print("    " + ", ".join(
                    str(item.get("name") or item.get("kind"))
                    for item in frame["doodle"]
                ))
        print(f"\n{len(draw)} frames would be drawn into {out_dir}")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "browser": args.browser,
        "outDir": str(out_dir),
        "width": width,
        "height": height,
        "scale": max(1.0, min(2.0, args.scale)),
        "theme": theme,
        "fontStack": font_stack(language),
        "language": language,
        "brand": args.brand,
        "total": len(frames),
        "frames": draw,
    }
    # Animated doodles are short MP4 clips. ai_generated_images are requested
    # through the shared legacy image worker; all remaining still types are
    # drawn locally by render.mjs. Everything uses diagrams/NN.png|mp4 so
    # make_video.py needs no special case for the new frame type.
    ai_frames = [f for f in draw if f["type"] == "ai_generated_images"]
    stills = [
        f for f in draw
        if f["type"] not in ("animated", "3d_models", "ai_generated_images")
    ]
    clips = [f for f in draw if f["type"] == "animated"]
    models = [f for f in draw if f["type"] == "3d_models"]
    if args.no_clips:
        for frame in clips:
            frame["type"] = "doodle"
        stills = [
            f for f in draw
            if f["type"] not in ("3d_models", "ai_generated_images")
        ]
        clips = []

    will_move = clips or [f for f in draw if motion_on and f["type"] in MOTION_TYPES]
    if will_move:
        # A clip must be drawn to the slot make_video.py will cut it into, or
        # it is cut short when the narration runs faster than the plan
        # guessed - taking its late beats, and their sounds, with it. The
        # same pass gives a talking character its lip-sync: from words.json,
        # else the narration's loudness, else the text itself.
        timing = speech_timing.attach(frames, project.folder, fps=mav.DEFAULT_FPS,
                                      verbose=args.verbose)
        notes = {
            "words": "each frame starts on its first spoken word (words.json)",
            "audio": "clips drawn to the narration's length",
            "text": "no narration yet; clips drawn to the plan's estimate",
        }
        print(f"\ntiming      {notes.get(timing['source'], timing['source'])}")
        if any(speech_timing.talks(frame) for frame in clips):
            lip = {"words": "words.json", "audio": "narration loudness (run transcribe.py for exact words)",
                   "text": "estimated from the script"}
            print(f"lip-sync    from {lip.get(timing['source'], timing['source'])}")
        if timing["reseconded"] or timing["pinned"]:
            save_timing(plan_file, frames)
            moved = (f"; {timing['pinned']} beat(s) moved onto their spoken word"
                     if timing["pinned"] else "")
            print(f"            frame lengths follow the spoken words{moved}; saved to "
                  f"{plan_file.name} (--redraw so earlier clips match)")

    written: list[str] = []
    failures: list[dict] = []
    ai_reused: list[str] = []
    if ai_frames:
        jobs, skipped = ai_image_jobs(
            ai_frames, project, out_dir, aspect,
            args.overwrite_ai_images or args.replan,
        )
        ai_reused = skipped
        model, _ = image_generator.image_model(
            args.image_provider, args.image_quality, args.image_model
        )
        print(
            f"\ngenerating {len(jobs)} AI image frame(s) with "
            f"{args.image_provider}:{model} ({args.image_quality})"
            + (f"; reusing {len(skipped)}" if skipped else "")
            + " ..."
        )
        if jobs:
            image_key = common.api_key_for(args.image_provider, args.image_api_key)
            if args.verbose:
                print(f"image key   {common.mask(image_key)}")
            images_written, image_failures = image_generator.generate_jobs(
                jobs,
                provider=args.image_provider,
                model=model,
                quality=args.image_quality,
                api_key=image_key,
                parallel=args.image_parallel,
                retries=args.retries,
                verbose=args.verbose,
                force_png=True,
            )
            written += [path.name for path in images_written]
            failures += [
                {"id": Path(name).stem, "error": error}
                for name, error in image_failures
            ]
    rendered_still_ids: set[str] = set()
    if stills:
        print(f"\ndrawing {len(stills)} frames ...")
        # The source files never leave the project. OpenCV supplies data URLs
        # only to this transient render manifest, and the Chromium renderer
        # handles their layout alongside the other still-frame types.
        preparation_failures = inspired.prepare_frames_for_render(
            stills, project.folder, theme,
            maximum=min(1600, max(width, height) * max(1, round(args.scale))),
        )
        failed_ids = {failure["id"] for failure in preparation_failures}
        manifest["frames"] = [frame for frame in stills if frame["id"] not in failed_ids]
        failures = preparation_failures
        if manifest["frames"]:
            more, render_failures = render(manifest, args.verbose)
            written += more
            failures += render_failures
            rendered_still_ids = {
                str(frame["id"]) for frame in manifest["frames"]
                if str(frame["id"]) not in {str(failure["id"]) for failure in render_failures}
            }
    # Every finished still is now a poster. Each one gets the same page back in
    # Chromium with GSAP on top of it, so the heading lands, the stage arrives
    # and the picture keeps moving; the clip is written beside the PNG and
    # make_video.py prefers it. An AI image is a finished picture rather than a
    # page, so it joins here rather than in the still render above.
    motion_ids = set(rendered_still_ids) | {
        str(frame["id"]) for frame in ai_frames
        if (out_dir / f"{frame['id']}.png").is_file()
    }
    motion_frames = [
        frame for frame in draw
        if motion_on and frame["type"] in MOTION_TYPES
        and str(frame["id"]) in motion_ids
    ]
    if motion_frames:
        workers = min(args.clip_parallel, max(1, -(-len(motion_frames) // MOTION_CHUNK)))
        print(f"\nanimating {len(motion_frames)} still frame(s)"
              + (f", {workers} at a time" if workers > 1 else "") + " ...")
        ffmpeg = mav.ffmpeg_exe(None)
        more, motion_failures = render_motion_clips(
            motion_frames, manifest, ffmpeg, args.verbose,
            parallel=args.clip_parallel, overrides=motion_overrides,
        )
        written += more
        # A frame whose motion would not render is still a correctly drawn
        # frame: its poster is already on disk and make_video.py will cut to
        # it. Reporting that as a failure would send a perfectly good mermaid
        # diagram through the card fallback below and lose it.
        for failure in motion_failures:
            print(f"  {failure['id']}  WARNING: motion skipped; the still stands: "
                  f"{failure['error'][:200]}", file=sys.stderr)

    # With motion off, an inspired image frame still moves: its finished poster
    # is treated as one camera plate and given its declarative entrance in
    # ffmpeg. That path is the fallback now, not the main one.
    animated_by_gsap = {str(frame["id"]) for frame in motion_frames}
    inspired_clips = [
        frame for frame in stills
        if frame["type"] == "inspired_by_images"
        and isinstance(frame.get("animation"), dict)
        and str(frame["id"]) in rendered_still_ids
        and str(frame["id"]) not in animated_by_gsap
    ]
    if inspired_clips and not args.no_clips:
        print(f"\nanimating {len(inspired_clips)} inspired image frame(s) ...")
        ffmpeg = mav.ffmpeg_exe(None)
        written += render_inspired_clips(inspired_clips, manifest, ffmpeg, args.verbose)
    if clips:
        workers = min(args.clip_parallel, len(clips))
        print(f"\nanimating {len(clips)} frames"
              + (f", {workers} at a time" if workers > 1 else "") + " ...")
        ffmpeg = mav.ffmpeg_exe(None)
        more, clip_failures = render_clips(clips, manifest, ffmpeg, args.verbose,
                                           parallel=args.clip_parallel)
        written += more
        failures += clip_failures
    plans: list[str] = []
    if models:
        print(f"\nplanning {len(models)} 3D frame(s) ...")
        plans, model_failures = m3v.write_3d_plans(
            models, project.folder, width=width, height=height,
            fps=mav.DEFAULT_FPS, aspect=aspect, theme=theme["name"],
            language=language, verbose=args.verbose,
        )
        written += plans
        failures += model_failures

    if failures:
        retry = fallback_frames(draw, failures)
        if retry:
            print(f"\nredrawing {len(retry)} frame(s) as stills ...")
            manifest["frames"] = retry
            more, failures = render(manifest, args.verbose)
            written += more

    # An inspired clip writes a poster and an MP4; count the frame once.
    finished = len({
        Path(name).parent.name if name.endswith(m3v.PLAN_MD) else Path(name).stem
        for name in written
    })
    print(f"\n{finished}/{len(draw)} frames written to {out_dir}"
          + (f"; {len(reused)} finished frame(s) kept" if reused else "")
          + (f"; {len(ai_reused)} AI image(s) reused" if ai_reused else ""))
    if plans:
        failed_ids = {failure["id"] for failure in failures}
        ids = ", ".join(f["id"] for f in models if f["id"] not in failed_ids)
        print(f"{len(plans)} 3D plan(s) under {project.folder / m3v.PLANS_DIRNAME}: "
              f"build each page, press Record, then\n"
              f"  python make_3d_video.py {args.project} --publish <id>   (frames {ids})\n"
              f"make_video.py skips a 3D frame until its clip is in {out_dir.name}/.")
    if failures:
        print(f"{len(failures)} failed:", file=sys.stderr)
        for failure in failures:
            print(f"  {failure['id']}: {failure['error'][:200]}", file=sys.stderr)
        return 1
    print(f"\nNext: python make_video.py {args.project}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
