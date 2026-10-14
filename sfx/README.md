# Sound effect library

`sfx.py` plays the effects from this folder, one sub-folder per kind:

| kind | used for |
|---|---|
| `whoosh` | slide, wipe, whip and push cuts; into a talking-head cutaway |
| `swish` | zoom, circle and radial cuts; doodle entrances; `spin`/`flash` beats; wipe/slide captions |
| `pop` | `pop`/`bounce`/`hearts`/`bubbles` beats; titles; most caption entrances |
| `click` | `blink`/`wiggle`/`nudge` beats; `glitch` cuts; typewriter captions |
| `impact` | `shake`/`quake`/`zoom-punch` beats; `flash` cuts |
| `shimmer` | fade and dissolve cuts; `pulse`/`glow`/`highlight` beats |
| `sparkle` | `confetti`/`stars`/`sparks`/`coins` bursts |
| `riser` | not cued automatically yet; available to hand-edited cue lists |
| `ambient_rain` | `ambient: rain` |
| `ambient_wind` | `ambient: snow`, `leaves`, `dust` |
| `ambient_sparkle` | `ambient: sparkles` |
| `ambient_room` | `ambient: bubbles`, and any weather without its own bed |
| `ambient_storm` | `ambient: storm` (heavy rain and a rolling rumble) |
| `thunder` | each lightning flash of `ambient: storm`; a shaken or flashed `cloud`/`rain` prop |
| `door` | any beat on a `door` prop |
| `tick` | any beat on a `clock`, `stopwatch` or `hourglass` prop (tick, then tock) |
| `heartbeat` | a `pulse`/`pop`/`bounce`/`glow`/`shake` beat on a `heart` prop |
| `typing` | any beat on a `laptop`, `monitor` or `code` prop |

A beat on a prop that has a sound of its own plays that sound instead of the
beat's usual one (`OBJECT_SOUNDS` in `sfx.py`). A storm's lightning is drawn at
fixed moments (`STORM_FLASHES`, 28% and 70% of the frame) and its thunder is
laid on the same moments.

A beat, or a character's acting change, may name the spoken `"word"` it belongs
to. When the narration has been timed word by word (`words.json`, from
`transcribe.py` or `diagrams.transcribe` in the pipeline), make_diagrams.py moves
it onto that word before drawing, and saves the new `at` to `diagrams.json` so
the sound lands on it too.

## Your samples win

A folder with any file **not** named `synth_*` plays only those files. Drop a
short, trimmed WAV, MP3, OGG or FLAC into `whoosh/`, and every future video uses
it instead of the synthetic whooshes. You don't need to delete anything.
Stereo is fine: files are down-mixed to mono and peak-normalised when they
load, so their loudness does not matter.

On the next run the new file is listed in `library.json` with empty `source`
and `license` fields. Fill them in: where it came from and the licence it
is under (Pixabay, Freesound CC0, and so on).

## The synthetic set

A kind with no files is synthesized the first time a video needs it:
- 4 variants, or 2 for the long ambient beds
- saved as `synth_01.wav …`
- reused from disk after that

They are made from noise and sine waves by `sfx.py`, so they carry no licence
and are committed with the repo.

```powershell
.venv\Scripts\python.exe sfx.py --build-library             # fill in anything missing
.venv\Scripts\python.exe sfx.py --build-library --rebuild   # redo synth_* after tuning a recipe
.venv\Scripts\python.exe sfx.py --preview sfx_preview.wav   # hear them all
```

Only the `synth_*` files are committed. Anything else in this folder is
gitignored, because a downloaded sample's licence may not allow
redistribution.
