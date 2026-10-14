# 3D asset library

Reusable Three.js models, scenes and effects built for `3d_models` frames.
Project folders (`project-*`) are gitignored and get cleaned out; this folder
is committed, so anything built here outlives the episode that needed it.

```
generated-assets/3d/
  manifest.json            index (written by asset_library.py - do not hand-edit entries)
  preview.html / .js       browser: /generated-assets/3d/preview.html?asset=<id>
  _lib/kit.js              shared helpers: material(), partRegistry(), fitToUnits(), canvasTexture() ...
  models/<id>/<id>.js      one object (laptop, coffee-mug, desk-clock)
  scenes/<id>/<id>.js      a set that imports other assets (desk-morning)
  effects/<id>/<id>.js     steam, dust, sparks ... (closed-form in time, no page state)
  <kind>/<id>/preview.png  thumbnail (python asset_library.py thumbs)
  <kind>/<id>/history/     earlier versions, kept when a version bump replaces a module
```

## Using an asset in a frame

The frame's `index.html` import map gets one extra line (plan.md writes it):

```json
"@assets/": "../../../generated-assets/3d/"
```

```js
import { build as buildDesk } from '@assets/scenes/desk-morning/desk-morning.js';
import { fitToUnits } from '@assets/_lib/kit.js';

const desk = buildDesk({ renderer, laptop: { screen: myCalendarTexture }, clock: { time: '08:59' } });
subject.add(desk.object);
fitToUnits(desk.object, 10 * SPEC.shot.modelScale, desk.framed);
// timeline: desk.laptop.setLid(46); desk.clock.setTime('09:00'); desk.anchors.steam
```

## Module contract

```js
export const meta = { /* strict JSON: double-quoted keys, no comments */
  "id": "oil-lamp", "name": "Oil lamp (diya)", "kind": "model", "version": 1,
  "description": "...", "tags": ["diya", "lamp", "flame", "diwali", ...],
  "size": [3, 2, 3], "parts": [...], "anchors": ["flame"],
  "params": {"color": {"default": "#b5651d", "doc": "..."}},
  "api": ["setFlame(0..1)"], "uses": [], "files": []
};
export function build(opts = {}) {
  return { object, parts, framed, anchors, materials /*, ...api */ };
}
```

- Scale: **40 units = 1 m** everywhere, base on y = 0, footprint centred on x = z = 0,
  front facing +z. Pieces from different episodes then compose without fudging.
- No page globals: `SPEC`, the renderer, theme colours all come in through `opts`.
- Materials overridable through `opts.materials` (params merge, a Material replaces).
- No words on textures (bars and glyphs), so an asset fits a Hindi or English deck.
- A frame's timeline stays in its `app.js`; the asset exposes `parts`, `anchors`
  and setters for the timeline to drive.
- Keep the library lighting notes in mind (albedo <= 0.55 on light colours,
  emissive <= 0.3, matte screens) - assets are lit by each frame, not by themselves.

## Growing the library

```bash
python asset_library.py list                       # everything, with reuse counts
python asset_library.py search "diwali lamp flame" # what fits a subject
python asset_library.py show laptop                # params, parts, anchors, api, where used
python asset_library.py harvest project-xyz        # 3d_threejs/*/assets/*.js -> library, + usage
python asset_library.py add path/to/thing.js --project project-xyz --frame 01
python asset_library.py thumbs                     # previews for assets that lack one
python asset_library.py sync                       # rebuild manifest.json from the modules
python asset_library.py validate                   # missing modules, unknown `uses`, cycles
```

While building a frame, put anything reusable in `3d_threejs/<id>/assets/<asset-id>.js`
(importing the kit and other assets through `@assets/...`, so the file works
unchanged once copied). `make_3d_video.py --publish <id>` harvests it
automatically. Changing an existing asset needs a `version` bump (or `--replace`);
the old file is kept in `history/`.

The planner (`make_diagrams.py`) sees this catalogue and may set
`"assets": ["desk-morning"]` on a `3d_models` frame; `plan.md` then lists those
assets first, followed by the best text matches for the subject.
