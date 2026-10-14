# Animated doodles and Lottie overlays

There are two ways to get motion out of this vocabulary:

- **A whole animated episode** — `make_animated_video.py` and an
  `animation.json`, which is what this page is about.
- **One moving frame inside an ordinary deck** — an `animated` frame in
  `diagrams.json`, drawn by `make_diagrams.py` and cut in by `make_video.py`.
  See [DIAGRAMS.md](DIAGRAMS.md). It uses the same entrances, the same camera
  moves and the same renderer as an episode, so anything below applies to it
  too.
- **Every other frame in that deck** — a card, a flowchart, a stick scene, an
  illustration or an image poster, laid out as a still and then given its own
  GSAP timeline by `render/frame_motion.js`. That is a separate, text-first
  vocabulary; see
  [DIAGRAMS.md](DIAGRAMS.md#motion-on-a-still-frame). It shares this page's
  camera moves and exits, so a deck reads as one piece of work.

`make_animated_video.py` renders a project's declarative doodles — each one
arriving with an entrance from the library — alongside reusable local Lottie
overlays, then encodes one MP4. It needs no AI call and no narration to produce
a video.

```powershell
cd ReelForge
.venv\Scripts\python.exe make_animated_video.py project-doodletest
```

The sample writes `project-doodletest/animated_video.mp4`: six scenes that
between them use six entrances, six camera moves, four Lottie overlays, and a
spread of title animations, beats, a burst, a counter, a morph and a travel. Use `--theme midnight`, `--audio path\to\voice.wav`,
`--entrance doodle/draw-on`, `--motion zoom-in` or `--keep-frames` when
inspecting a render, and `--dry-run` to see the plan without drawing.

## Episode manifest

The source is `<project>/animation.json`:

```json
{
  "theme": "paper",
  "aspect": "9:16",
  "fps": 30,
  "scenes": [
    {
      "id": "01",
      "seconds": 3,
      "title": "A short headline",
      "entrance": "doodle/draw-on",
      "motion": "settle",
      "doodle": [{"kind": "prop", "x": 0.5, "y": 0.55, "name": "bulb"}],
      "lottie": {"asset": "lottie/idea-spark", "x": 0.7, "y": 0.3, "size": 0.2}
    }
  ]
}
```

`doodle` uses the same item vocabulary as `diagrams.json` — 155 props, 19
shapes, 18 poses, 15 face moods, 9 bodies; see [DIAGRAMS.md](DIAGRAMS.md), or
draw the whole vocabulary with `python make_catalog.py`. `lottie` may also be a list
when a scene needs several overlays. `x`, `y`, and `size` are relative to the
output frame. An asset reference may pin a version, for example
`"lottie/idea-spark@1.0.0"`.

When narration is supplied, scene frame counts are proportionally fitted to its
duration. Without narration, the declared `seconds` determine the video length.

## Motion

Every scene is one [GSAP](https://gsap.com/docs/v3/) timeline, built in the
render page by [render/doodle_motion.js](render/doodle_motion.js) and seeked
to each video frame's time before the screenshot - so a frame is a pure
function of its time, and a re-render matches the last one. The whole motion
vocabulary is documented once, in
[DIAGRAMS.md](DIAGRAMS.md#animated-frames); a scene here takes exactly the
same keys as an `animated` diagram frame:

| Key | Picks |
|---|---|
| `entrance` | how the sketch arrives: 14 entrances from `doodle/pop-in` and `doodle/draw-on` to `doodle/elastic`, `doodle/drop`, `doodle/scatter`, `doodle/blur-in` and `doodle/wipe` |
| `motion` | the camera: `none` `zoom-in` `zoom-out` `drift-left` `drift-right` `settle` `pan-up` `pan-down` `orbit` `handheld` `punch-in` `breathe` `tilt` |
| `title_animation` | how the title lands, via SplitText: `rise` `words-rise` `words-slide` `chars-pop` `chars-wave` `line-wipe` `typewriter` `scramble` `blur-in` or `none` |
| `life` | the idle motion after arrival, per scene or per item: `auto` `float` `sway` `breathe` `wiggle` `pulse` `spin` `hover` `bob` `nudge` `none` |
| `beats` | timed moments: `{"at": 0.6, "item": 2, "effect": "pop"}`, frame-wide `flash` / `quake` / `zoom-punch`, and Physics2D bursts of `confetti` `stars` `coins` `sparks` `hearts` `bubbles` |
| `ambient` | weather for the whole scene: `snow` `rain` `bubbles` `sparkles` `dust` `leaves` |
| `exit` | the last half second: `fade` `drop` `shrink` `sweep` `blur` `scatter` |
| per item | `travel` along a `path` or `arrow` (MotionPath), `morph` a shape into another (MorphSVG), `counter` a number up on a text item |

`entrance` and `motion` can also be set once at the top of the manifest, or
overridden for every scene with `--entrance` and `--motion`. A name outside
the vocabulary stops the run before a render is spent;
`python make_animated_video.py --check-vocab` confirms the Python lists still
match the renderer's.

By default, entrances use about 84% of the scene, leaving a short settling
beat instead of drawing everything at the start and holding a static image -
or about half of it when the scene also has `beats`, a `travel`, a `morph` or
a `counter`, so the sketch is on screen in time for them.
To choose a fixed, faster or slower rhythm for one scene, set either
`"stagger": 0.08` or `"entrance_seconds": 0.6` (or both). Explicit timing
disables the automatic scene-length pacing. `doodle/draw-on` is the slowest to
read, so give a scene using it a second or so more than you think it needs.

## Lottie overlays

| `asset` | Frames | What it is for |
|---|---|---|
| `lottie/idea-spark` | 60 | an idea landing — the original accent |
| `lottie/check-pop` | 45 | a ring pops and a tick inks itself: something is done |
| `lottie/pulse-ring` | 60 | rings breathing out of a dot; loops, so it can sit under a scene |
| `lottie/confetti-burst` | 36 | nine pieces thrown out and tumbling: the payoff |
| `lottie/arrow-nudge` | 42 | three chevrons pushing right; loops |
| `lottie/underline-swipe` | 30 | one stroke drawn left to right, under the word that matters |
| `lottie/star-twinkle` | 48 | a star springing in with a glint |
| `lottie/dot-loader` | 45 | three dots bouncing in turn: waiting, working |

An overlay layer takes `x`, `y`, `size`, `start` (seconds into the scene),
`duration`, `loop`, and `color` — a theme role (`accent`, `primary`, `ink`,
`muted`, …) or a hex. Every fill and stroke in the asset is repainted to it
when the scene loads, which is why an overlay never carries a colour that
fights the palette. Assets tagged `loop` default to looping.

## Library

Reusable source assets live in [animation_library](animation_library/README.md).
The renderer loads only assets listed in its `registry.json`; that avoids
episode manifests depending on machine-specific paths. Keep authored source
there and treat MP4/PNG files as generated output caches.

Dynamic episode text stays in the SVG/HTML doodle scene rather than being baked
into Lottie: a scene can be re-rendered in another language, an overlay cannot.
