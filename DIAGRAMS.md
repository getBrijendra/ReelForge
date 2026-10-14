# Diagrams: script, frame plan, images, video

`make_images.py` turns a script into photographic stills. This is the other
half: `make_diagrams.py` turns the same script into **drawn** frames — mermaid
diagrams, stick-figure scenes, SVG illustrations, hand-drawn doodles, supplied
3D model shots, OpenCV-treated reference images, AI-generated stills, and text cards — numbered in
narration order, all in one colour theme. `make_video.py` cuts those frames to the narration.

```
script.txt ──► make_diagrams.py ──► diagrams.json ──► diagrams/01.png … 17.png
                                            │                 diagrams/03.mp4 (animated)
                                            └─► make_3d_video.py ──► 3d_threejs/03/plan.md
                                                  (build page, Record) ──► --publish 03 ──► diagrams/03.mp4
                 narration_with_music.wav ─────────────────┴──► video.mp4
```

Most frame types are drawn by code in a headless Chromium, so their re-render is
free and the text on screen is exactly the text you wrote. The optional
'ai_generated_images' type uses Gemini or OpenAI only for its text-free image
plate, then saves it as the same numbered PNG used by the video editor.

## Setup

Once, on top of the root `.venv`:

```bash
.venv\Scripts\python.exe -m pip install -r requirements.txt   # adds ffmpeg + OpenCV
cd ReelForge\render && npm install                        # mermaid + GSAP + Three.js + cannon-es + puppeteer-core
```

`npm install` pulls **puppeteer-core**, not puppeteer: it does not download a
browser. Rendering uses the Chrome or Edge already on the machine. On Windows
that is Edge, found automatically. Elsewhere, or to pin a build, set
`PUPPETEER_EXECUTABLE_PATH` or pass `--browser`.

ffmpeg comes from the `imageio-ffmpeg` wheel, so there is nothing to put on
PATH. A system ffmpeg, if you have one, wins.

## Quick start

```bash
# plan the frames and draw them  (one text-model call, then free)
python make_diagrams.py project-day6 --theme midnight --brand "बुद्ध लास्टमाइल"

# cut them to the narration
python make_video.py project-day6 --motion
```

That writes `project-day6/diagrams.json`, `project-day6/diagrams/01.png …`, and
`project-day6/video.mp4`.

## Step 1 — plan and draw

```bash
# what it would draw, without spending anything
python make_diagrams.py project-day6 --dry-run --verbose

# redraw from the plan already on disk — no model call at all
python make_diagrams.py project-day6 --render-only --theme neon

# ask the model again, this time for exactly 12 frames
python make_diagrams.py project-day6 --replan --frames 12

# fix one frame after hand-editing diagrams.json
python make_diagrams.py project-day6 --render-only --only 07
```

The plan is written once and then reused. `make_diagrams.py project-day6` twice
in a row costs one model call, not two. Pass `--replan` when you actually want a
new plan.

Finished frames are reused too. A rerun keeps every frame that already has its
output — a PNG for a still, an MP4 for an `animated` / inspired-image clip, a
published clip or an existing `3d_threejs/<id>/plan.md` for a `3d_models`
frame — and draws only what is missing. An `animated` frame that has a poster
PNG but no MP4 counts as unfinished and gets its clip. So an interrupted run,
or a project where the 3D pages were built by hand, is simply rerun. Pass
`--redraw` to draw every frame again; `--replan` and `--only` redraw as well.

### How many frames you get

One frame per ~7 seconds of narration, clamped to 6–20. The narration speed
comes from the script's language (8.9 characters per second for Devanagari,
15 for Latin), detected from the script itself when the folder has no
`input.json`. `--frames N` overrides it.

Each frame carries the lines of script it covers, and `seconds` computed from
that share of the text. `make_video.py` reads those numbers back.

### The nine frame types

| Type | What it draws | The model supplies |
|---|---|---|
| `mermaid` | flowchart, sequence, mindmap, timeline, pie, quadrant | mermaid source, 3–7 nodes |
| `stick` | a hand-drawn scene: figures, speech bubbles, arrows, icons | a list of items in 0..1 coordinates |
| `svg` | one big illustration: a curve, a climb, a funnel, a loop | an art name and 2–5 labels |
| `doodle` | a wobbly-pen sketch: props, shapes, figures, arrows | a list of 3–7 drawing items in 0..1 coordinates |
| `animated` | the same sketch, drawn on and moving — a short clip, not a still | a `doodle` list plus an `entrance` and a `motion` |
| `3d_models` | one supplied 3D model in a hand-built Three.js showcase, recorded in the browser — a short clip | an exact model folder plus camera, environment, physics and animation settings |
| `inspired_by_images` | one to three supplied images, transformed locally with OpenCV and placed - tilted, stacked, or printed as polaroids - in a themed layout | exact image paths, a layout, a placement style and ordered transformations |
| `ai_generated_images` | a newly generated, text-free cinematic still | English image prompt, optional style and negative prompt |
| `card` | a full-bleed quote plus up to three numbered points | the quote and the points |

Every frame also carries a kicker, a title, an optional subtitle, and a footer
caption, all drawn from the same palette with a progress bar along the bottom.

Every frame *moves*, too. `animated` and `3d_models` are clips by definition;
the other seven are laid out as stills and then given a GSAP timeline - the
heading lands, the stage arrives piece by piece, the frame keeps breathing to
the cut - and written out as clips beside their posters. See
[Motion on a still frame](#motion-on-a-still-frame).

### AI-generated image frames

This type replaces the old standalone creatives.json image route inside the
numbered diagrams.json plan. It is useful for a setting, object, atmosphere,
or historical moment that needs a cinematic image rather than an explanatory
drawing. The planner writes an editable English prompt; the renderer adds a
deck-wide style plus no-text/no-logo guard and saves diagrams/NN.png.

~~~json
{
  "id": "06",
  "type": "ai_generated_images",
  "title": "The moment everything changed",
  "narration": "Exact narration for this beat.",
  "image_prompt": "Wide cinematic view of a small workshop at blue hour, a single glowing prototype on the bench, rain on the window, intimate documentary framing",
  "style_suffix": "subtle film grain, cool shadows and one warm practical light",
  "negative_prompt": "text, logo, watermark, clutter"
}
~~~

Choose its provider separately from the planning model:

~~~bash
python make_diagrams.py project-day6 --types card,doodle,ai_generated_images --image-provider openai --image-quality medium --image-parallel 2
~~~

Existing diagrams/NN.png AI frames are reused by default. A --replan always
regenerates its AI image frames; pass --overwrite-ai-images after hand-editing
an image prompt in an otherwise reused plan.

### `3d_models` frames

Each model gets its own folder below `<project>/inspirations/3d_models/`:

```
inspirations/3d_models/
  rocket/
    manifest.json                     title, licence, size, embedded clip names
    rocket_launch_pad_artemis.glb
  satellite/
    manifest.json
    satellite.glb
```

The planner receives the folder names with each manifest's title, notes and
clip list, and a frame names exactly **one** folder; validation rejects a path
outside `inspirations/3d_models`, and a plan written before folders existed
(`"model": "rocket_launch_pad_artemis.glb"`) still resolves to the folder that
holds that mesh.

**No model folders at all?** The frame type is still used when `--types`
allows it: the planner is told to make every `3d_models` frame *procedural* -
`"model"` becomes a short English subject ("rocket", "oil lamp") and
`"model_brief"` says what to build from Three.js primitives. `plan.md` is
written the same way, with section 2 describing the build instead of a mesh, and
the same build -> Record -> `--publish` steps follow. The planner is also asked
to keep `3d_models` frames toward the start of the deck (the hook), within the
first third of the frames unless the narration places the subject later.

A 3D frame is **not drawn** by the render pass. It is the one frame type that
is worth building by hand, so `make_diagrams.py` (and `make_3d_video.py` on
its own) writes a build plan instead:

```
<project>/3d_threejs/01/plan.md
```

The plan is written from the frame and the model's manifest: the exact mesh
and manifest links, the model's size and clip lengths, a phase-by-phase
timeline that fills the frame's `seconds` (countdown → ignition → liftoff →
separations → payload for a `launch`; turntable for an `orbit`; the embedded
clips back to back for `embedded`), camera keys for the chosen preset, lights
and post-processing for the environment, cannon-es physics settings, and the
page itself: a timeline view with a scrubber and phase markers, a **Record**
button that captures the composite canvas with `MediaRecorder` for exactly the
frame's duration (MP4 where the browser supports it, WebM otherwise), and a
**Download** button for the take. A machine-readable copy of the spec closes
the file. Build `index.html`/`app.js`/`styles.css` beside the plan; the import
map in the plan points at the Three.js and cannon-es already vendored under
`render/node_modules`.

```json
{
  "id": "01",
  "type": "3d_models",
  "kicker": "LAUNCH",
  "title": "From the pad to the sky",
  "model": "rocket",
  "animation": "launch",
  "camera": "low-angle",
  "environment": "sunset",
  "model_scale": 1.0,
  "material_mode": "original",
  "physics": {"enabled": true, "smoke": true, "gravity": -3.5, "wind": [0.45, 0, 0.15]},
  "seconds": 16.55
}
```

`animation` shapes the timeline: `auto`, `embedded`, `launch`, `orbit`,
`reveal`, `idle`, `landing`, `flyby`; `animation_clip` names one embedded clip
to favour. Cameras are `hero`, `orbit`, `dolly`, `rise`, and `low-angle`;
environments are `day`, `sunset`, `night`, and `studio`. `material_mode`
defaults to `original` because the page runs on the machine's real GPU.

Once the page is built and a take is recorded, drop the download into the
plan's folder and publish it under the frame's number:

```bash
python make_3d_video.py project-day22                 # (re)write every 3d_threejs/<id>/plan.md
python make_3d_video.py project-day22 --only 01
python make_3d_video.py project-day22 --publish 01    # newest take in 3d_threejs/01/ -> diagrams/01.mp4 + 01.png
python make_3d_video.py project-day22 --publish 01 --recording path/to/take.webm
```

#### Reusable 3D asset library

Procedural subjects no longer have to be modelled from scratch each episode.
[`generated-assets/3d/`](generated-assets/3d/README.md) holds committed ES-module
assets (`models/`, `scenes/` that import models, `effects/`) indexed by
`manifest.json` and managed with [asset_library.py](asset_library.py):

- the planner sees the catalogue and may set `"assets": ["desk-morning", ...]` on a `3d_models` frame;
- `plan.md` §2b lists those assets plus the best text matches for the subject,
  with import lines; the page's import map maps `@assets/` to the library;
- anything reusable built for a frame goes in `3d_threejs/<id>/assets/<asset-id>.js`,
  and `--publish` harvests it into the library (and records which assets the frame
  imported), so each episode leaves the library richer than it found it;
- `python asset_library.py thumbs` renders previews; browse at
  `http://localhost:8000/generated-assets/3d/preview.html`.

#### Your own model library: `3D_assets_lib/`

Two libraries, two kinds of thing: `generated-assets/3d/` holds the Three.js
modules the pipeline *built* for earlier frames; `3D_assets_lib/` (gitignored)
holds ready-made meshes *you supplied* - characters, vehicles, planets,
buildings, props - indexed by [mesh_library.py](mesh_library.py). One folder
per pack; a pack's `manifest.json` lists its models (`models[].id` =
`<pack>/<name>`, `file` relative to the library root), and a pack without one
contributes every `.glb`/`.gltf` in it. Folders starting with `_` are skipped.
`MESH_LIBRARY_DIR` points at a library kept elsewhere.

- The planner sees the library, best matches for the script first, and a frame
  may set `"model": "lib:<pack>/<name>"` (and `"animation_clip"` for a rigged
  character). Order of preference: project model folder → `lib:` model →
  procedural. A `lib:` ref that names nothing falls back to a card.
- `plan.md` §2 then loads that mesh **in place** (read-only, never copied)
  with its own manifest entry: size, clips, licence; §2c lists other library
  meshes that could dress the set, for every 3D frame including procedural ones.
- `python mesh_library.py list | show vehicles | search "rocket at night"`.

`--publish` transcodes to H.264 at the project's canvas size and frame rate,
trims or last-frame-pads to exactly the frame's `seconds`, and writes the
poster beside it, so `make_video.py` cuts the clip like any `animated` frame.
Until the clip is published the frame is simply absent from `diagrams/` and
`make_video.py` skips it.

`--render` still runs the older headless SwiftShader renderer
(`render/render_3d.mjs`) into `3d_debug/<id>/<timestamp>/` for a quick
software preview; it is no longer the delivery path.

### `inspired_by_images` frames

Put reference files below `<project>/inspirations/images/`, including nested
folders if useful, or let `fetch_inspiration_images.py` fill it from the script:

```powershell
python fetch_inspiration_images.py project-day22 --count 12            # download 12 photos
python fetch_inspiration_images.py project-day22 --count 12 --dry-run  # only show the planned queries
python fetch_inspiration_images.py project-day22 -n 8 --clear --orientation any
```

One text-model call turns script.txt into a spread of English search queries -
a person, a group, a scene, a place, an object, a period detail, a mood - so the
folder is not twelve variations on one subject. When the script names a real
person, the first queries are that person's full name (`"person"` in the query
JSON): those go to the sources that know named subjects first - the Wikipedia
article's lead image, Wikimedia Commons, Google, Bing - so the frame gets a
photo *of* that person rather than a generic stand-in, and a portrait as small
as 300 px is accepted for them. The queries are searched round-robin, one
photo per query per pass, across: Wikipedia, Wikimedia Commons, Openverse and
Bing Images (no key); Google Images (Custom Search API, `GOOGLE_API_KEY` +
`GOOGLE_CSE_ID`), Pexels and Pixabay when their keys are in the root `.env`.
Every hit is kept by default and whatever the source says about the licence -
or `unknown` for a plain web image - is recorded; `--licensed-only` restricts
the run to files with an explicit free-to-use licence. Files are named
`NN_<query>.jpg` and every download's title, creator, licence and attribution
line is appended to `inspirations/images/credits.json` - keep that with the
video if a CC BY image is used. `--orientation` defaults to the brief's
video_type (shorts -> tall).

On planning, the model receives the exact relative filenames
that it may use; validation refuses paths outside that folder. When image frames
are planned, every supplied source is assigned to one of them (up to three per
frame). The originals are read-only: OpenCV creates a transient transformed PNG
for the browser renderer, which then lays it out with the usual title, caption,
progress bar and theme.

```json
{
  "id": "05",
  "type": "inspired_by_images",
  "kicker": "THE TURN",
  "title": "A new way forward",
  "layout": "collage",
  "placement_style": "polaroid",
  "animation": {
    "entrance": "radial-reveal",
    "motion": "zoom-in",
    "seconds": 0.8
  },
  "images": [
    {
      "file": "road-to-market.jpg",
      "fit": "auto",
      "position": "center",
      "placement": {"rotate": -5.4, "scale": 1.0, "frame": "polaroid"},
      "transformations": [
        {"type": "color_grade", "preset": "theme", "color": "primary", "intensity": 0.32},
        {"type": "vignette", "strength": 0.3}
      ]
    },
    {
      "file": "shop-owner.png",
      "fit": "auto",
      "transformations": [
        {"type": "pencil_sketch", "blur": 21, "strength": 0.85},
        {"type": "duotone", "shadow": "bg", "highlight": "accent", "intensity": 0.82}
      ]
    }
  ]
}
```

`layout` is `hero`, `split` or `collage`; use `hero` for one source, `split`
for two similarly framed sources, and `collage` for three sources or a creative
mix of distinct aspect ratios. Every source uses an exact `file` name and an
ordered `transformations` list. The list is applied from first to last, so
rotate before a themed grade if both effects are wanted. Plans should use 1–4
intentional transformations per source (up to 8 are accepted for careful hand
editing). If a hand-written source has none, the renderer supplies a restrained
theme grade rather than presenting an unstyled photo.

#### Sizing: proportions are never invented

Each card is built from its own source's proportions, so nothing is ever
stretched or squeezed, and the renderer then grows it to the largest size its
slot can hold. `fit` decides how far that is allowed to go:

| `fit` | Meaning |
|---|---|
| `auto` (default) | Take the slot's shape when the source is close to it, trimming at most 24% (hero), 18% (split) or 15% (collage) off the longer side. Set `crop_limit` (0–0.45) on a source to override that allowance. |
| `contain` | Never trim anything. Use it for a chart, screenshot or document whose edges carry meaning. |
| `cover` | Fill the slot outright. Use it for a texture or backdrop where framing does not matter. |

`position` (`center`, `top`, `bottom`, `left`, `right`, or a pair such as
`left top`) decides which part survives a trim. A `split` chooses its own
direction from the stage and the two sources: two landscape photos stack as
rows on a 9:16 stage and sit side by side on 16:9, with each track weighted so
both pictures come out the same size. A `hero` that cannot fill its stage - a
16:9 still on a 9:16 stage - gets a blurred, dimmed enlargement of itself
behind the card so the frame reads as a poster rather than as empty margin.

#### Placement: how a card rests on the stage

`placement_style` transforms the finished card - it never touches pixels.

| Style | Look |
|---|---|
| `auto` (default) | A style that suits the layout is chosen and written into the plan, so the frame renders the same every time. |
| `flat` | Square to the frame. Use for a chart or document that must be read straight. |
| `tilt` | A light editorial lean, alternating direction. |
| `polaroid` | Printed photo borders, rotated a few degrees. |
| `stack` | A loose pile, later cards proud of earlier ones. |
| `fan` | An even arc across the stage, hinged on the middle card. |
| `depth` | The card turns into perspective and lifts off the page. |

A source may also carry its own `placement` object, which wins over the style:
`rotate` (±14°), `tilt` (±32° of y-axis turn under perspective), `scale`
(0.55–1.35), `shift_x` / `shift_y` (±30% of the slot), `lift` (shadow weight,
0–2) and `frame` (`card`, `polaroid`, `plain`). A rotated card is scaled down
by exactly as much as its rotation sweeps beyond its slot, so it stays inside
the frame at full size.

Every image frame can carry an `animation` object. It turns the final
proportion-preserving poster into a same-number MP4, which `make_video.py`
prefers automatically. `entrance` is one of `fade`, `dissolve`,
`left-to-right-wipe`, `right-to-left-wipe`, `top-to-bottom-wipe`,
`bottom-to-top-wipe`, `radial-reveal`, `slide-left`, `slide-right`, `slide-up`,
`slide-down`, `glitch-reveal`, or `particle-reveal`. `motion` is `none`,
`zoom-in`, `zoom-out`, `pan-left`, or `pan-right`; `seconds` (0.15–2) sets only
the entrance length. The camera move applies to the completed collage, never
to individual source dimensions, so images cannot stretch.

| Need | Transform types |
|---|---|
| Monochrome or illustrative look | `grayscale`, `pencil_sketch`, `sepia`, `duotone`, `posterize` |
| Theme, colour and exposure | `color_grade`, `blend_color`, `brightness_contrast`, `gamma` |
| Smooth, sharpen or emboss | `blur`, `sharpen`, `emboss` |
| Find or clean shapes | `edges` (Canny/Sobel/Laplacian), `threshold`, `adaptive_threshold`, `morphology` |
| Improve tonal separation | `equalize_hist`, `clahe` |
| Remove/detail frequencies | `frequency_filter` with `lowpass` or `highpass` |
| Move the image in space | `rotate`, `flip`, `zoom`, `crop`, `perspective` |
| Stylise the presentation | `pixelate`, `vignette` |

`color_grade` presets are `theme`, `warm`, `cool`, `teal_orange`, `cinematic`,
`desaturate`, and `mono`. Theme-aware `color`, `shadow` and `highlight` values
can be `bg`, `surface`, `muted`, `ink`, `primary`, or `accent`; this makes a
source image belong naturally to `midnight`, `paper`, or any custom theme.
`perspective.points` provides four normalized destination corners in top-left,
top-right, bottom-right, bottom-left order. `morphology` accepts `open`,
`close`, `erode`, `dilate`, or `gradient`.

An unreadable source or missing OpenCV installation is reported as a frame
failure and redrawn as the frame's normal text card, so it cannot leave a hole
in the finished deck. Install or update the shared dependencies before rendering
these frames:

```bash
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

A `stick` scene is a small declarative vocabulary, drawn as SVG:

```json
{"kind": "figure", "x": 0.27, "y": 0.62, "pose": "listen", "color": "primary", "label": "आप"}
{"kind": "bubble", "x": 0.70, "y": 0.26, "w": 0.5, "text": "तू नहीं कर पाएगा", "tail": "down"}
{"kind": "arrow",  "from": [0.6, 0.55], "to": [0.4, 0.55], "label": "शोर", "dashed": true}
{"kind": "icon",   "x": 0.5, "y": 0.9, "name": "ear", "scale": 0.7}
{"kind": "box"}   {"kind": "text"}   {"kind": "divider"}
```

Poses: `stand listen shout point slump think meditate celebrate open`.
Icons: `check cross star heart bulb question exclaim eye ear brain clock lock
key spark pause loop up down`.
Colours are named by role — `ink muted primary accent line surface` — never by
hex, so a scene written for one theme works in all of them. Beyond those, every
theme carries six ordered extra colours: use `hue1`..`hue6` to colour things
apart from one another, or `auto` to let each item take the next one in turn.
Colour what is being contrasted and leave the rest `ink` or `muted`. `x` and every size
are fractions of the frame width; `y` is a fraction of the drawing area's
height, so a scene fills a 9:16 frame as readily as a 16:9 one.

### `svg` illustrations

Where a `stick` scene is composed item by item, an `svg` frame is one figure
that carries the whole idea. The renderer lays it out, so it always fills the
frame and can never come back malformed — the model only picks the art and
writes the labels:

```json
{"type": "svg", "art": "funnel", "labels": ["सब लोग", "जो सुनते हैं", "जो करते हैं"]}
```

| `art` | Reads as |
|---|---|
| `growth` | rising bars under an arrow — something increasing |
| `journey` | numbered milestones along a winding path — a sequence |
| `mountain` | a peak with a flag and a path — a hard climb (max 3 labels) |
| `scale` | a balance beam with two pans — a trade-off |
| `funnel` | bands narrowing downward — many in, few out |
| `network` | a centre with satellites — the **first** label is the centre |
| `cycle` | a ring of numbered stops — a loop that repeats |
| `steps` | a staircase — progress one stage at a time |

An unknown `art`, or fewer than two labels, falls back to a card rather than
drawing an empty frame. Add new art by copying an entry in `ART` in
[render/render.mjs](render/render.mjs) and adding its name to `ART_NAMES` in
[make_diagrams.py](make_diagrams.py) — the two lists have to agree. The same
applies to the doodle vocabulary below: `DOODLE`, `SHAPES` and `PROPS` in the
renderer have to match `DOODLE_KINDS`, `DOODLE_SHAPES` and `DOODLE_PROPS` in
`make_diagrams.py`.

### `doodle` sketches

A `doodle` is a `stick` scene drawn with a wobbly pen instead of an exact one,
out of a vocabulary of **things** rather than only people. Reach for it when the
script names something you could draw — a door, a weight, a road, a bag:

```json
{"type": "doodle",
 "doodle_prompt": "a person with a heavy backpack between two doors, one glowing",
 "doodle": [
   {"kind": "ground", "y": 0.88},
   {"kind": "prop", "x": 0.18, "y": 0.62, "name": "door", "fill": "hatch", "color": "muted"},
   {"kind": "prop", "x": 0.82, "y": 0.62, "name": "door", "color": "accent", "glow": true},
   {"kind": "figure", "x": 0.5, "y": 0.62, "pose": "slump", "face": "worry", "prop": "backpack"},
   {"kind": "bubble", "x": 0.5, "y": 0.16, "text": "किधर जाऊँ?", "thought": true}
 ]}
```

| `kind` | Draws |
|---|---|
| `prop` | a named object — this is what makes a doodle a doodle |
| `shape` | a named outline, from `rect` to `chevron` (below) |
| `figure` | a stick person, with a `pose`, a `face` mood and an optional carried `prop` |
| `face` | a big head alone, when the beat is a feeling rather than an action |
| `bubble` | speech balloon, or a thought cloud with `"thought": true` |
| `arrow` | a drawn shaft and head — no marker, so two arrows never collide |
| `path` | a polyline through `points`; `"wave": n` ripples it, `"closed": true` shades it |
| `burst` | radiating strokes; also what `"glow": true` draws behind any item |
| `ground` | a floor line with ticks — what makes loose items read as one scene |
| `text` | the same free text the `stick` vocabulary uses, never roughened |

### The vocabulary

```bash
python make_catalog.py --names             # every name, as text
python make_catalog.py --theme midnight    # every name, drawn, into catalog/
python make_catalog.py --check             # planner and renderer still agree?
```

Contact sheets beat a list: `make_catalog.py` draws all 216 items through the
same renderer a real frame uses, so what you pick off a sheet is exactly what
you get. It writes `catalog/props-01.png` and friends.

**155 props**, grouped by what a script is usually talking about:

| Group | Names |
|---|---|
| places, structures | `box backpack bag parcel door window house shop brick ladder stairs bridge tree mountain flag rocket signpost` |
| money, trade | `coin cash wallet piggy receipt cart tag ticket rupee dollar calculator chart graph pie balance` |
| work, tools | `laptop monitor phone briefcase folder clipboard calendar envelope note book pencil ruler brush palette hammer wrench toolbox scissors gear magnifier puzzle` |
| time, place, attention | `clock stopwatch hourglass bell checklist pin map compass megaphone eye question exclaim` |
| tech | `server database wifi battery plug robot camera mic headphones gamepad globe code` |
| nature, weather | `sun moon star cloud rain drop wave fire bolt leaf plant flower apple` |
| getting somewhere | `car bike truck plane boat footsteps shoe` |
| body, home, reward | `heart cup bottle pill dumbbell weight bulb key lock chain gift balloon umbrella anchor cap trophy medal crown shield target` |
| marks | `check cross plus minus infinity` |
| animals | `horse lion tiger elephant monkey cow goat camel dog cat rabbit bird peacock fish snake butterfly bee` |
| land and water | `hill mountain rock river pond waterfall well field wheat grass forest tree palm bamboo cactus sprout` |

**19 shapes**: `rect circle ellipse triangle diamond star heart cloud blob arch
hexagon pentagon octagon shield banner badge plus capsule chevron`.

**18 poses**: `stand walk run jump wave point open present shout listen think
reach lift push kneel meditate celebrate slump`.

**15 face moods**: `neutral smile grin wink calm proud curious think shock worry
sad frown angry tired sleep`. A `figure` takes one as `face`, a `face` item as
`mood`.

**9 bodies**: `stick man woman saree child round slim rishi gentleman` — who the
figure is, as opposed to what it is doing. A `figure` takes one as `body`;
`stick` is the default and is the plain stick person. A body only changes the
torso, the head and whether the legs show, so every build works in all eighteen
poses and with every mood and carried prop. `saree` and `rishi` reach the floor
and draw no legs; `child` is shorter with a bigger head.

`rupee` is drawn rather than typed, so it never depends on the frame's font
having the glyph. A name the renderer does not know is dropped, and a doodle
frame left with nothing to draw falls back to a card — so run `--check` after
adding one.

`fill` shades any prop, shape or closed path: `solid` washes it, `hatch` and
`cross` rule lines through it, `scribble` fills it back and forth. `glow: true`
rings an item with strokes in the accent colour — use it on the one item the
frame is about. Colours, `hue1`..`hue6` and `auto` work exactly as in a `stick`
scene, and `x` and every size are fractions of the width while `y` is a
fraction of the height, so one sketch survives both frame shapes.

The wobble is seeded from each item's own JSON, so a re-render draws the same
strokes and editing one item leaves the others alone. Set a frame-level
`"seed": 7` to reroll a sketch you do not like without changing its content.

### `animated` frames

An `animated` frame is a `doodle` frame that moves. It takes the same item
list and the same rules, plus a motion plan, and is rendered as a short MP4
by [render/render_animated.mjs](render/render_animated.mjs) on one
[GSAP](https://gsap.com/docs/v3/) timeline per frame
([render/doodle_motion.js](render/doodle_motion.js)). GSAP's plugins -
DrawSVG, MorphSVG, MotionPath, SplitText, Physics2D, ScrambleText, Text and
CustomWiggle - all ship free in the `gsap` package since 3.13, so `npm
install` in `render/` is the whole setup.

Newly generated plans make animated frames a strict majority (more than 50%).
Each animated frame therefore needs its own complete `doodle` list; it cannot
reuse a `stick` scene, Mermaid diagram, or SVG illustration.

```json
{"type": "animated",
 "entrance": "doodle/draw-on",
 "motion": "punch-in",
 "title_animation": "words-rise",
 "life": "auto",
 "beats": [
   {"at": 0.55, "item": 2, "effect": "pop"},
   {"at": 0.8, "item": 2, "effect": "confetti"}
 ],
 "exit": "none",
 "doodle": [
   {"kind": "ground", "y": 0.86},
   {"kind": "path", "points": [[0.1, 0.7], [0.5, 0.5], [0.9, 0.7]], "color": "muted"},
   {"kind": "prop", "x": 0.2, "y": 0.62, "name": "truck", "travel": {"along": 1, "from": 0.3, "to": 0.9}},
   {"kind": "shape", "x": 0.5, "y": 0.25, "name": "circle", "fill": "solid", "morph": {"to": "star", "at": 0.5}},
   {"kind": "text", "x": 0.8, "y": 0.3, "text": "0", "size": "xl", "counter": {"to": 250, "suffix": "%"}}
 ]}
```

Every key but `doodle` is optional. The planner is told to spread all of them
across the deck and never to let two consecutive animated frames share an
entrance, camera move or title animation; `spread_motion()` in
[make_diagrams.py](make_diagrams.py) enforces that after the fact, and
`make_animated_video.py --check-vocab` confirms the lists below still match
the renderer's.

#### `entrance` - how the sketch arrives

Items arrive one after another, in list order, with a stagger.

| `entrance` | How the sketch arrives |
|---|---|
| `doodle/pop-in` | fades and lifts each item, slightly scaled - the default |
| `doodle/draw-on` | inks each item stroke by stroke, the way it was drawn (DrawSVG) |
| `doodle/rise` | lifts each item from below, no scaling - calm |
| `doodle/fade` | the whole sketch at once, no stagger |
| `doodle/bounce` | overshoots each item before it settles |
| `doodle/sweep` | slides each item in from the left |
| `doodle/grow` | scales each item up from nothing |
| `doodle/elastic` | springs each item in with an elastic overshoot - a punchline with give |
| `doodle/spin-in` | spins each item in from small, settling with a slight overshoot |
| `doodle/flip` | flips each item up like a card turning over - a switch |
| `doodle/drop` | drops each item from above and lets it bounce to rest - weight |
| `doodle/scatter` | flings every item in from its own direction, tumbling into place - energy |
| `doodle/blur-in` | each item resolves out of a blur - memory, dream |
| `doodle/wipe` | reveals each item left to right behind a moving edge - clean, editorial |

The entrance automatically uses about 84% of the frame's duration, so its
drawing stays visible instead of finishing at the start of the clip - or
about half of it when the frame also has `beats`, a `travel`, a `morph` or a
`counter`, so the sketch is on screen in time for them. Set
`"stagger"` and/or `"entrance_seconds"` on an animated frame when a specific
fixed rhythm is wanted; these values are preserved on later render-only runs.

#### `motion` - the camera

Moves the whole stage slowly for the frame's full length. Small on purpose:
on a phone a 6% push reads as life and a 20% push reads as a mistake.

`none` (default) · `zoom-in` · `zoom-out` · `drift-left` · `drift-right` ·
`settle` (starts 5% in and relaxes) · `pan-up` · `pan-down` · `orbit` (a slow
circle) · `handheld` (a documentary wobble, for tension) · `punch-in` (a fast
push at the start, for a hook) · `breathe` (in and out, for calm) · `tilt`.

#### `title_animation` - how the title lands

Uses SplitText, so a Hindi title splits on words or grapheme clusters and
conjuncts stay shaped.

`none` · `rise` (the whole block, the default) · `words-rise` · `words-slide` ·
`chars-pop` · `chars-wave` · `line-wipe` · `typewriter` · `scramble` (with the
title's own letters, so no Latin flicker) · `blur-in`. The subtitle and the
rule follow the title in, the caption fades in, and the progress bar creeps
from the previous frame's share to this one's over the clip.

#### `life` - what items do once they are on screen

A frame that has finished arriving must not freeze. `life` gives every item
a small idle motion for the rest of the clip; set it on the frame for all
items, or on one item to give only that one a habit.

| `life` | Reads as |
|---|---|
| `auto` | the default: figures `breathe`, faces and bubbles `sway`, props `float`, arrows `nudge`, bursts `pulse`; ground, text and paths stay still |
| `none` | still |
| `float` | drifts up and down |
| `sway` | rocks a few degrees |
| `breathe` | swells and relaxes |
| `wiggle` | a nervous shiver (CustomWiggle) |
| `pulse` | a quicker swell - attention |
| `spin` | turns continuously - a gear, a sun, a loop |
| `hover` | float plus a slight sway |
| `bob` | a quick bounce - excitement |
| `nudge` | side to side - an arrow that keeps pointing |

Every item runs at its own rate, so the sketch never heaves in unison.

#### `beats` - timed moments

Up to eight `{"at", "item", "effect"}` objects, in narration order. `at` is a
fraction of the frame (0..1); a value above 1 is read as seconds. `item` is
an index into `doodle`. A beat is how the thing the narration is about does
something at the moment it is said.

| Effect | On | Does |
|---|---|---|
| `pulse` `pop` `bounce` `spin` `blink` `nudge` `shake` `wiggle` | an item | a swell, a punch with elastic settle, a hop, a turn, a flicker, a sideways push, a shudder, a shiver |
| `glow` | an item | two rings breathe out of it, fitted to its size |
| `highlight` | an item | a soft accent disc grows behind it and stays |
| `flash` | the frame | a white-out that decays - a cut, a realisation |
| `quake` | the frame | the whole stage shakes |
| `zoom-punch` | the frame | a fast 7% push and recover |
| `confetti` `stars` `coins` `sparks` `hearts` `bubbles` | a burst | Physics2D particles thrown from the item (or from `x`,`y`), in the theme's hues or one `color` role; `count` 3-60, `seconds` 0.1-4 |

#### `ambient` - weather over the whole frame

`none` (default) · `snow` · `rain` · `bubbles` · `sparkles` · `dust` ·
`leaves`. Use it on the frame whose mood earns it, not on every frame.

#### `exit` - the last half second

`none` (default) · `fade` · `drop` · `shrink` · `sweep` · `blur` · `scatter`.
`make_video.py` crossfades between frames anyway, so an exit is for a turn in
the story - `drop` for a loss, `scatter` for a shock, `shrink` for an end.

#### Per-item extras

| Key | On | Does |
|---|---|---|
| `travel` | any item | `{"along": <index of a path or arrow item>, "from": 0.3, "to": 0.9, "rotate": false, "back": false}` - rides that line between those two moments (MotionPath). The line stays drawn. Its `life` is switched off while it travels. |
| `morph` | a `shape` | `{"to": "star", "at": 0.5, "seconds": 0.7}` - the outline redraws itself into another shape, stroke for stroke (MorphSVG). A `hatch` fill steps aside; a `solid` wash morphs with it. |
| `counter` | a `text` item | `{"from": 0, "to": 250, "prefix": "₹", "suffix": "%", "decimals": 0, "at": 0.15, "seconds": 2}` - the number counts up on screen, grouped for the deck's language. |

Item indexes in `beats` and `travel` refer to the final `doodle` list after
validation, so an item dropped for naming an unknown prop shifts the ones
after it; run `--render-only --only NN` and look before trusting a hand edit.

Such a frame is drawn on the deck's own page - same title block, caption and
progress bar as the stills either side of it - and written to
`<project>/diagrams/NN.mp4`, with `NN.png` beside it as a poster.
[make_video.py](make_video.py) takes the clip over the poster, fits it to the
seconds the plan gave it, and crossfades it into the deck like any other frame.
Nothing else about step 2 changes.

Every frame is a screenshot of the timeline seeked to that instant, and every
random choice - a scatter direction, a confetti spread - comes from a PRNG
seeded from the frame, so a re-render is identical and `"seed"` rerolls it.
Add `"probe": [1.0, 2.5]` to a render manifest to print where every item is
at those times instead of opening the frames.

Clips cost a browser render per video frame. Since animated clips are the
majority by default, use `--no-clips` for a fast content check before committing
to the full render. A clip that fails to render falls back to the same still
rather than to a text card.

#### `character` - a rigged person who acts and talks

A `figure` is a pen sketch. A `character` is the clean-lined presenter of a
stock illustration sheet - suit or sweater, flat fills - drawn by
[render/character.mjs](render/character.mjs) as a tree of joints (shoulder →
elbow → wrist → hand, neck → head, hips → knees), and moved at those joints by
[render/character_motion.js](render/character_motion.js).

```json
{"kind": "character", "x": 0.32, "y": 0.68, "scale": 1, "framing": "bust",
 "build": "woman", "outfit": "saree", "hair": "long", "palette": {"skin": "medium"},
 "pose": "stand", "face": "smile", "narrator": true,
 "acting": [{"at": 0.1, "pose": "explain"},
            {"at": 0.5, "pose": "point-up", "emote": "idea"},
            {"at": 0.8, "pose": "pain-stomach"}]}
```

| Key | Values |
|---|---|
| `cast` | a cast id from the channel's cast (see below) - fills in the whole look |
| `pose` | stand explain point-up point-side pointer present show cheer fists think shrug wave arms-crossed hands-on-hips namaste pain-head pain-stomach pain-shoulder pain-back meditate blessing blessing-seated typing offer facepalm tired sip carry read phone-call |
| `face` | neutral smile grin worry pain shock think sad proud angry serene stressed sleepy laugh |
| `emote` | none pain sparkle sweat question idea love anger zzz shock |
| `prop` | none pointer mic phone coffee briefcase book mala clipboard (held in the right hand) laptop bowl lotus (set upright in front of the body; `laptop` stands on a desk in `full`). `pointer` typing sip carry read phone-call bring theirs |
| `build` / `outfit` / `hair` | man woman child teen elder elder-woman monk / suit sweater shirt hoodie kurta saree robe blazer tshirt formal labcoat / short side-part long bob bun ponytail bald shaved ushnisha curly spiky topknot |
| `beard` | none stubble moustache short long |
| `accessories` | any of badge bindi tilak urna earrings beads headset halo |
| `variant` | 0-3: the outfit's colourway (wraps), so two people in shirts differ |
| `framing` | `bust` (waist up, cut flat - seat it at y 0.66-0.72) or `full` (head to toe; walks while it `travel`s) |
| `facing` | `right` (default) or `left` - mirror it to point at something on its left |
| `palette` | `{"skin": fair/light/medium/tan/deep, "hair":, "top":, "shirt":, "tie":, "pants":}` - hex or theme role |

What it does with no instructions: blinks every 2-5 s, breathes, sways its
head and shifts its weight - it is never a still. `acting` beats (`at` a
fraction of the frame, or seconds when > 1) change pose, face, emote or prop;
each pose change has a small wind-up, the forearm and hand trail the upper arm,
and the arm overshoots and settles. A pose brings its own face and emote (pain
poses wince with red lines, `cheer` grins with sparkles) unless the beat names
one. `"gestures": "auto"` on a narrator drifts between talking poses on the
longest word every few seconds.

**Lip-sync.** `"narrator": true` moves the mouth with the voice, through six
mouth shapes. The timing comes from the best thing the project has
([speech_timing.py](speech_timing.py)):

1. `words.json` from [transcribe.py](transcribe.py) - exact. make_diagrams.py
   then also re-times every frame so it starts on its first spoken word and
   saves those seconds to `diagrams.json` (so make_video.py cuts the same way).
   Set `diagrams.transcribe` to `"local"` or `"openai"` in
   run_video_pipeline.py to produce it automatically after the narration.
2. the narration's loudness, per video frame - no transcript needed.
3. the frame's own `narration` text spread over its seconds - no audio yet.

`python speech_timing.py <project>` prints the timeline and which source a
render would use. See [examples/character.sample.json](examples/character.sample.json)
for a presenter, a pain/relief sequence beside a ticking clock, and a walk.

**Seated poses.** `meditate` and `blessing-seated` fold the legs cross-legged
in `full` framing and drop the figure onto the ground line; an acting beat
from a standing pose sits the character down (and back up).

#### The cast - recurring characters per channel

[characters/cast_library.json](characters/cast_library.json) holds reusable
presets: the Buddha, a monk, a young monk, a sage, engineers, a junior dev, a
manager, a founder, HR, office workers, a support agent, a doctor, a teacher,
a student, parents, grandparents and a kid. A channel picks its people under
`"cast"` in `channels/<channel>/settings.json` (or the `channel_settings`
table, which wins):

```json
"cast": ["buddha", "monk",
         {"id": "engineer", "from": "engineer_man", "label": "The engineer",
          "look": {"variant": 2}},
         {"id": "boss", "label": "The boss", "description": "a strict boss",
          "look": {"build": "man", "outfit": "suit", "beard": "moustache"}}]
```

make_diagrams.py shows the planner the cast. The planner writes
`{"kind": "character", "cast": "engineer", "pose": "typing"}`, and
[cast.py](cast.py) copies the look onto the item, replacing any look fields
the planner added. The resolved cast is saved as `<project>/cast.json`, so a
`--replan` keeps the same people. `python cast.py` lists the library;
`python cast.py --channel <name>` shows a channel's cast.

To add a new kind of person, add an entry to the library. A new outfit, hair
style, pose or prop needs drawing code in render/character.mjs and the name
added to the matching tuple in make_animated_video.py. Then
`python make_animated_video.py --check-vocab` confirms the two lists still
match.

A `clock` prop's hands tick in any animated frame: any element with
`data-spin` (degrees per second), `data-step` and `data-ox`/`data-oy` is
rotated by the timeline, so a new prop can carry a spinning part the same way.

### Motion on a still frame

An `animated` frame is a doodle that moves. Everything else moves too.

A `card`, `mermaid`, `stick`, `svg`, `inspired_by_images` or
`ai_generated_images` frame is laid out exactly as before by
[render/render.mjs](render/render.mjs), and then
[render/render_motion.mjs](render/render_motion.mjs) puts that same page back in
the browser, loads [GSAP](https://gsap.com/docs/v3/) and
[render/frame_motion.js](render/frame_motion.js) on top of it, and seeks one
timeline to each video frame's time before the screenshot. The result is written
to `<project>/diagrams/NN.mp4` with `NN.png` left in place as the poster, so
`make_video.py` prefers the clip with no change at all. The still and the moving
frame are the same design — there is no second layout to keep in step.

Four things happen on every such frame:

- **the heading** lands, split into lines, words or characters by SplitText;
- **the subheading** follows a beat later, so the two do not arrive as one block;
- **the stage** — the points of a card, the boxes and arrows of a flowchart, the
  parts of an illustration, the cards of a photo collage — arrives piece by piece;
- **the frame keeps moving** to the cut: a slow camera over the stage, a small
  idle drift on what is on it, and at most one flourish.

Nothing has to be asked for. A rotation gives each frame a heading animation no
neighbour shares, and a stage entrance chosen by what is actually on the stage —
so a deck of twelve never repeats itself. Name a key in `diagrams.json` only
where the narration wants something specific.

| Key | Picks | Names |
|---|---|---|
| `title_animation` | how the heading lands | `rise` `drop` `fade` `pop-scale` `blur-in` `skew-in` `tracking-in` `line-wipe` `mask-up` `bar-wipe` `clip-open` `words-rise` `words-slide` `words-blur` `words-pop` `chars-pop` `chars-wave` `chars-flip` `chars-drop` `chars-rise` `typewriter` `scramble` `glitch` `none` |
| `subtitle_animation` | the subheading | the same names |
| `stage_animation` | how the stage arrives | `auto` `fade` `cascade` `rise` `pop` `draw-on` `sketch` `wipe` `scatter-in` `flip` `zoom` `slide` `mask` `stack` `flow` `ken-burns` `reveal` `parallax` `swing` `none` |
| `motion` | the camera over the stage | the same 13 camera moves an `animated` frame uses |
| `life` | the idle drift after arrival | `auto` `float` `sway` `breathe` `pulse` `bob` `none` |
| `accent` | one flourish over the whole frame | `sweep` `spotlight` `sparkles` `rings` `confetti` `underline` `none` |
| `exit` | the last half second | `fade` `drop` `shrink` `sweep` `blur` `scatter` `none` |
| `push` | which way a picture drifts | `auto` `in` `out` `left` `right` |

`"auto"` on `stage_animation` reads the frame type: a card cascades its points,
a mermaid diagram grows along its own arrows, a `doodle` or `stick` sketch pops
in item by item, an `svg` illustration inks itself on with DrawSVG, and a
photograph is revealed rather than thrown in.

Some of it is worth knowing in detail:

- **A mermaid diagram grows the way a reader follows it.** Nodes land in order,
  and each arrow starts drawing as soon as the box it leaves is on screen —
  mermaid writes that relationship onto the path as `LS-<id>`, which is what the
  timeline reads. An arrowhead is painted where the path *ends*, not where the
  ink has reached, so it is taken off for the length of the draw and put back on
  arrival; otherwise it would sit alone in empty space.
- **A card's points cascade** and each number badge spins in a beat behind its
  panel — the one part of a point that can move on its own without fighting the
  panel's own entrance.
- **`draw-on` inks strokes** one at a time with DrawSVG, and lets fills and
  labels appear once their outline is most of the way round, which is how a
  sketch actually fills in. A shape with no stroke to draw fades instead.
- **A photograph pushes slowly for the whole beat**, on the picture rather than
  on the stage, so `inspired_by_images` keeps the measured fit `render.mjs`
  worked out for each card. In a collage each picture takes its own direction
  unless `push` says otherwise. An `inspired_by_images` frame's existing
  `animation` block is read as intent: its `entrance` chooses the stage
  entrance and its `motion` chooses the push.
- **`ai_generated_images` has no page of its own** — it is a finished picture —
  so the renderer gives it one: the image full bleed, with the same camera and
  flourishes every other frame gets.

`scramble` is worth avoiding on Devanagari and other Indic scripts: it shuffles
code points, and a shuffled matra is not a letter. Every other name is
script-safe.

Command-line overrides are there for tuning a whole deck at once:

```bash
# see what each frame would do, without drawing anything
python make_diagrams.py project-day6 --render-only --dry-run --verbose

# force one look across the deck
python make_diagrams.py project-day6 --render-only \
    --title-animation mask-up --stage-animation cascade --accent underline

# stills only, for a fast content check
python make_diagrams.py project-day6 --render-only --no-motion
```

Like an `animated` clip, every frame is a pure function of its time: the
timeline is paused and seeked, never played, and anything random comes from a
PRNG seeded from the frame. A re-render is identical to the last one.
`python make_diagrams.py --check-motion` confirms the Python vocabulary lists
still match the renderer's, and needs no project.

A frame whose motion will not render is reported as a warning rather than a
failure: its poster is already on disk and the deck cuts to that. Motion costs
one browser screenshot per video frame, so `--no-motion` (or `--no-clips`,
which covers both) is the fast path while the words are still changing.

### Themes

```bash
python themes.py          # list them
```

`midnight ember forest neon mono aurora blueprint chalkboard` are dark;
`paper sunrise slate sunshine crumpled kraft pastel notebook` are light.
Each is eight colours — background, surface, line, ink, muted, primary, accent —
plus six extra `hues` for frames that need more than two, all fed to both the CSS
and mermaid's `themeVariables`, so a mermaid flowchart and a stick scene in the
same deck match. Add your own by copying an entry in
[themes.py](themes.py); every theme has the same keys, so nothing else changes.

Every theme also names a background **texture**, drawn procedurally by
[render/backgrounds.mjs](render/backgrounds.mjs) (no image files; fixed seeds, so
every frame of a video sits on the same sheet):

| Texture | Look | Used by |
|---|---|---|
| `wash` | radial gradient + two blurred colour washes (the original look) | midnight ember forest neon mono paper sunrise slate sunshine |
| `crumpled` | faceted crumpled-and-flattened paper with fine wrinkles and grain | crumpled, kraft |
| `grain-mesh` | multi-colour mesh gradient from the theme's hues, with film grain | aurora, pastel |
| `grid` | engineering grid, minor lines plus a major line every fifth | blueprint |
| `dots` | dot-grid journal page | notebook |
| `chalk` | chalk smudges and dust on slate | chalkboard |

`--background <texture>` pairs any palette with any texture, e.g.
`--theme slate --background crumpled`. In `run_video_pipeline.py` set
`"background"` in the `diagrams` section.

### Parameters

| Flag | Default | Meaning |
|---|---|---|
| `--theme` | `midnight` | Palette every frame is drawn in. |
| `--background` | the theme's own | Background texture: `wash crumpled grain-mesh grid dots chalk`. |
| `--aspect` | `9:16`, or `16:9` when `input.json` says `full_length` | Frame shape. |
| `--frames N` | one per ~7s | How many frames to plan. |
| `--types a,b,c` | `all` | Frame types the planner may use, e.g. `card,doodle,animated`. A planned frame of another type is coerced to the nearest allowed one (`animated`↔`doodle`, else `card`). Planning only: pass `--replan` to apply it to an existing plan. |
| `--animated-share 0..1` | more than half | Minimum fraction of frames that must move (`animated` or `3d_models`). `0` lifts the requirement; it is also lifted when neither moving type is in `--types`. |
| `--provider` / `--model` | `gemini` | Text model that writes the plan. |
| `--replan` | off | Rewrite `diagrams.json` even though it exists. |
| `--render-only` | off | Draw the existing plan; never call a model. |
| `--only 03,07` | all | Redraw just these frames, numbering intact. |
| `--redraw` | off | Draw every frame again. Without it, frames whose PNG / MP4 / 3D plan already exists are kept and only the missing ones are drawn. |
| `--brand` | empty | Small mark in the frame footer. |
| `--scale` | 1 | Pixel density, 1–2. `--scale 2` for a 2160×3840 master. |
| `--browser` | autodetect | Path to Chrome or Edge. |
| `--out-dir` | `<project>/diagrams` | Where the PNGs go. |
| `--dry-run` | off | Print the plan and the filenames, draw nothing. |
| `--no-clips` | off | Draw `animated` frames as ordinary stills, and leave still frames still; skip every MP4. |
| `--no-motion` | off | Leave still frames still, but keep the `animated` clips. |
| `--title-animation` / `--subtitle-animation` | rotation | Force how every heading / subheading lands. |
| `--stage-animation` | rotation | Force how every still stage arrives. |
| `--camera` | rotation | Force the camera move over every still stage. |
| `--accent` | rotation | Force the frame-wide flourish. |
| `--check-motion` | off | Compare the still-frame motion vocabulary with the renderer's and exit. Needs no project. |

`make_catalog.py` takes `--kind props|shapes|faces|poses`, `--theme`, `--aspect`,
`--fill`, `--scale`, `--out-dir` and `--browser`, and defaults to every kind in
`paper` at 9:16.

### When a diagram will not parse

Models occasionally emit mermaid that mermaid rejects. Those frames are drawn a
second time as text cards, using the title and caption they already carried, so
the sequence never ends up with a hole in it. The run reports which ones fell
back. Fix the source in `diagrams.json` and `--render-only --only NN` to redraw
properly.

## Step 2 — cut the video

```bash
python make_video.py project-day6                 # crossfades, narration if present
python make_video.py project-day6 --no-fade       # hard cuts (much faster)
python make_video.py project-day6 --motion        # slow push into each frame
python make_video.py project-day6 --transition random   # a different cut each time
python make_video.py project-day6 --transition whip     # a whip pan at every cut
python make_video.py project-day6 --transition gl       # the per-pixel set, slowly
python make_video.py --transition list            # every transition available
python make_video.py project-day6 --dry-run       # the cut list, nothing encoded
```

Frames are taken from `diagrams/` in filename order. Their screen time comes
from `diagrams.json`; when a narration track is there, the whole sequence is
scaled to its exact length, so the last frame lands on the last word.

The default audio is `narration_with_music.wav`. If that mix is absent, the
first available narration-only file (`audio_output.wav`, `audio.wav`,
`narration.wav`, or `audio_output.mp3`) is used. `--no-background-music` skips
the mixed file and selects narration only. `--audio PATH` overrides both
behaviours, while `--no-audio` makes a silent cut.

### Parameters

| Flag | Default | Meaning |
|---|---|---|
| `--fade S` | `0.4` | Crossfade length. `--no-fade` for hard cuts. |
| `--transition NAME` | `fade` | A transition name, or a pool to shuffle: `random` / `cinematic` (11 blurred cuts), `calm` (11 quiet ones), `lively` (29 that move the frame), `gl` (10 per-pixel ones), `all` (58 built-in). |
| `--seed N` | project name | Reroll a shuffled `--transition`. |
| `--motion` | off | Ken-burns push, 1.00 → 1.06 over each frame. |
| `--seconds S` | `4` | Screen time for a frame the plan says nothing about. |
| `--fps` / `--crf` | `30` / `20` | Frame rate and quality (lower crf = bigger file). |
| `--background-music` / `--no-background-music` | on | Prefer the mixed soundtrack or use narration only. |
| `--audio` / `--no-audio` | autodetect | Explicit soundtrack override, or silent output. |
| `--out` | `<project>/video.mp4` | Output file. |
| `--ffmpeg` | bundled | A different ffmpeg binary. |

### Randomised transitions

`--transition` takes any transition by name, or a pool name to shuffle between
them. The shuffle avoids repeating any of the last three picks, so it reads as
variety rather than as a pattern.

Beyond ffmpeg's 58 built-in `xfade` transitions there are two sets of our own,
both defined in `transitions.py`:

- **`cinematic`** — a named cut with a directional blur ramped across it, which
  is how a whip pan is actually made: `whipleft` / `whipright` / `whipup` /
  `whipdown`, `blurdissolve`, `zoomblur`, `flash`. The blurring is done by
  ffmpeg's own filters, so it roughly doubles an encode.
- **`gl`** — `crosswarp`, `directionalwarp`, `crosszoom`, `glitch`, `ripple`,
  `swirl`, `burn`, `windowslice`, `polkadots`, `morph`. These are written as
  `xfade` expressions, the same looks the gl-transitions shader collection is
  known for. They are evaluated once per pixel per plane and cost about half a
  minute per cut at 1080x1920 — `make_video.py` says so before it starts.

It is seeded by the project folder name, so **the same project always cuts the
same way** — re-encoding after fixing one frame does not reshuffle the whole
video. `--seed 7` rolls a different set; `--dry-run` prints the chosen
transition at every cut before anything is encoded.

`cinematic` is the pool `random` draws from: whip pans, blur dissolves and flash
frames, mixed with the quieter built-ins so it does not tire the eye. `calm` is
the older default — fades, dissolves, smooth pushes and circle wipes, none of
which throw the diagram across the screen — and is still there by name. `lively`
slides, covers and reveals whole frames. `all` includes everything, `pixelize`
and `hblur` among them, which on a still diagram can look like a rendering fault.

Hard cuts go through ffmpeg's concat demuxer and take a few seconds. Crossfades
and `--motion` need a filter graph with every frame as its own input, and cost
roughly real time to encode — about three minutes for a two-minute vertical
video.

## Files

| File | Role |
|---|---|
| [make_diagrams.py](make_diagrams.py) | Plans `diagrams.json` from `script.txt`, then drives diagram, OpenCV image, animated and 3D renderers. |
| [inspired_frames.py](inspired_frames.py) | Validates project image paths and applies the declarative OpenCV transformation pipeline. |
| [make_3d_video.py](make_3d_video.py) | Writes `3d_threejs/<id>/plan.md` for `3d_models` frames from the model folder's manifest, and publishes a browser recording as `diagrams/<id>.mp4`. |
| [make_video.py](make_video.py) | Frames + narration -> mp4. |
| [themes.py](themes.py) | The colour palettes. `python themes.py` lists them. |
| [render/render.mjs](render/render.mjs) | Draws a frame manifest in headless Chromium. |
| [render/render_motion.mjs](render/render_motion.mjs) | Re-lays out a still frame with `render.mjs`'s own `prepareStage`, then seeks a GSAP timeline over it to a PNG sequence. |
| [render/frame_motion.js](render/frame_motion.js) | The still-frame timeline itself: heading, subheading, stage, camera, flourish, exit. |
| [asset_library.py](asset_library.py) | Reusable 3D asset library in `generated-assets/3d/`: list / search / show / add / harvest / sync / validate / thumbs. |
| [render/asset_thumbnail.mjs](render/asset_thumbnail.mjs) | Headless-GPU preview stills for library assets (`asset_library.py thumbs`). |
| [render/render_3d.mjs](render/render_3d.mjs) | Legacy headless Three.js preview of a 3D frame (`make_3d_video.py --render`). |
| [render/package.json](render/package.json) | mermaid + Three.js + cannon-es + puppeteer-core. |
| [project-day6/](project-day6/) | A worked example: script, plan, 17 frames, video. |

## Notes and limits

- The plan is one model call and nothing else costs anything, so iterate on
  `--render-only` and only `--replan` when the writing is wrong.
- `diagrams.json` is meant to be hand-edited. Fixing a node label or nudging a
  figure by 0.05 is usually faster than asking for a new plan.
- Screen text stays in the script's own language because it is copied, not
  generated as pixels — the model only chooses which words go on the frame.
- Emoji icons come from the system font (Segoe UI Emoji on Windows) and render
  in colour. On a machine without an emoji font they fall back to outlines.
  Doodle props are drawn as vectors instead, so they need no font at all.
- A stick scene is capped at 8 items and a doodle at 10, and coordinates are
  clamped into the canvas, so a bad plan degrades into a sparse frame rather
  than a broken one. `--render-only` skips that pass, so a hand-written frame
  is drawn exactly as typed.
- Screenshots are not quite reproducible: the first frame of a run can rasterise
  a hair differently while Chromium warms its font cache. The SVG behind it is
  identical either way.
