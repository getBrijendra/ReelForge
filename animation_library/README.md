# Animation library

This is the small, versioned home for reusable motion assets. It is deliberately
separate from episode folders: an episode references an asset by its stable `id`,
while the registry resolves that id to an implementation.

`registry.json` is the catalogue. It holds twenty-two assets in two kinds:

- **14 procedural entrances** (`doodle/pop-in`, `draw-on`, `rise`, `fade`,
  `bounce`, `sweep`, `grow`, `elastic`, `spin-in`, `flip`, `drop`, `scatter`,
  `blur-in`, `wipe`) — how a declarative doodle arrives on screen. Each is a
  folder under `procedural/` holding one `metadata.json`: a `style` that
  `render/doodle_motion.js` implements as GSAP tweens, and the timing
  parameters a scene may override.
- **8 Lottie overlays** under `lottie/<name>/v1/asset.json` — short, silent
  gestures that accent a scene. They carry a placeholder colour;
  `render/render_animated.mjs` repaints every fill and stroke to the theme role
  the scene asks for.

`default_entrance` at the top of the registry is what a scene gets when it does
not name one.

Do not put rendered MP4 files here. They are output caches tied to a resolution,
theme and duration; the editable source remains SVG/code or Lottie JSON.

## The Lottie overlays are generated

`lottie/_generate.mjs` is the source of truth for the eight overlays shipped
here. Their shapes are simple enough — a ring, a tick, a chevron — that
hand-editing the JSON is mostly a way to introduce a typo.

```bash
cd animation_library/lottie
node _generate.mjs            # rewrite every asset.json
node _generate.mjs --check     # fail if one is out of date
```

An overlay with real artwork in it belongs here as an exported `.json` from a
design tool instead, and should be left out of `_generate.mjs`.

Two fields are easy to omit and fatal: a shape layer needs `st` (start time)
and `bm`. lottie-web subtracts `st` from the current frame, so a layer without
one renders nothing at all, silently.

## Add an asset

1. Put a procedural asset under `procedural/<name>/`, or a Lottie JSON source
   under `lottie/<name>/v1/`. A new entrance also needs its `style` handled in
   `entranceFor()` in `render/doodle_motion.js`. (Camera moves, idle life,
   title animations, beats, ambient weather and exits are not registry assets:
   they are lists at the top of `render/render_animated.mjs`, mirrored in
   `make_animated_video.py` and checked with `--check-vocab`.)
2. Add an entry with a unique, semantic id to `registry.json`, including
   `fps` and `duration_frames` for a Lottie asset, and `"loops": true` if it is
   meant to repeat.
3. Reference that id in an episode's `animation.json`.
4. Run the animated-video command in `../ANIMATIONS.md` to verify it — and
   look at a middle frame, not just the first: an asset that fails to load
   leaves an empty box rather than an error.

Use a new versioned directory and registry entry when changing an established
asset's appearance or timing. That keeps previous episode manifests repeatable.
