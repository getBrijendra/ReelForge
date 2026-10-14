# Editing a recorded take

Everything else in this folder renders a video from nothing: a deck of frames,
each one a page photographed by a headless browser. `make_talking_head.py` is
the other direction — somebody said something to a camera, and the job is to
put a text layer over them and cut away from them.

```powershell
cd ReelForge
mkdir project-day40\takes
copy my-recording.mp4 project-day40\takes\
.venv\Scripts\python.exe make_talking_head.py project-day40 --draft --foot "@yourhandle"
```

That transcribes the take, drafts the captions, renders them and cuts the
video. Then you edit `overlay.json` and run it again — the draft is never
redrafted unless you ask, so your edits survive every rerun.

The take is discovered the same way a 3D take is: drop any `.mp4` `.webm`
`.mkv` `.mov` `.m4v` `.avi` into `<project>/takes/` and the newest one wins.
`--take path\to\file` picks a specific one.

## The five stages

| Stage | What it does |
|---|---|
| `ingest` | The take, normalised to the project's size and frame rate, **audio kept**. Phone and browser recordings are usually variable frame rate; this forces CFR so everything downstream can index frames by time. |
| `transcribe` | [transcribe.py](transcribe.py) → `words.json`: every word with the second it was said on. |
| `plan` | [overlay_plan.py](overlay_plan.py) → a draft `overlay.json`. **Skipped when one already exists.** |
| `overlay` | [render/render_overlay.mjs](render/render_overlay.mjs) draws the beats as a **transparent** PNG sequence — the one place in this repo that produces RGBA. |
| `composite` | One ffmpeg graph: the take, the cutaways dissolved over it, the text over both, and the audio brought to −14 LUFS. |

`--from <stage>` restarts at any of them, reusing what is already on disk.
After a text edit, `--from overlay` is the whole loop.

Unlike `make_3d_video.py`'s `publish_recording()`, ingest does **not** fit the
clip to a planned slot. On a talking head the footage sets the timeline, and a
`tpad=stop_mode=clone` would freeze a face mid-sentence.

## Transcribing

```powershell
.venv\Scripts\python.exe transcribe.py project-day40
.venv\Scripts\python.exe transcribe.py project-day40 --provider local
```

| Provider | What it is |
|---|---|
| `openai` (default) | The Whisper API. Needs no install — `openai` is already a dependency — and returns word timestamps directly. About $0.006 a minute. |
| `local` | `faster-whisper`, if you install it. Nothing depends on it; it is there because a back catalogue is cheaper on your own CPU. |

When the project has a `script.txt` — and it usually will, because
`make_script.py` wrote the thing the person then read to camera — its tail is
passed to Whisper as a prompt. The model uses it to bias decoding, so names,
jargon and spellings come back as the script spells them. That is most of the
value of writing the script first.

### Read the timing warnings

Word timings are the whole product here, and Whisper's alignment is **not
always sound**. On a re-encoded take, a noisy room, or a language the model is
weaker in, the text can be perfect while the clock is useless. `transcribe.py`
checks and says so:

```
warning: 2 word(s) held longer than 3s (worst: 'अचीव्मेंट' for 13.6s)
warning: 1 run(s) of words share one timestamp (longest: 23 words)
warning: 3 silent gap(s) over 5s (longest: 28.6s at 58.9s)
```

Those are the two real failure modes: a whole clause collapsed onto one
timestamp, and a single word stretched across half a minute. The planner
refuses to place a caption against either, and tells you which:

```
dropped 'अपनी जर्नी vs उसकी प्रमोशन': 19 words spread over 47.1s -
        the transcript's timings are broken here
dropped 'रियलिटी ≠ रैंकिंग = दुख': 15 words share one timestamp (88.90s) -
        alignment collapsed here
```

A missing caption is a smaller problem than one that lands nowhere near the
words it quotes. If it happens a lot, transcribe the **original** take rather
than a re-encode, or try `--provider local` with a larger model.

## Planning

```powershell
.venv\Scripts\python.exe overlay_plan.py project-day40 --beats 8 --foot "@yourhandle"
.venv\Scripts\python.exe overlay_plan.py project-day40 --dry-run
```

**The model is never asked what second anything happens on.** It is asked which
words are worth putting on screen, and it answers by quoting them; the seconds
are read off `words.json`, where they were measured. A language model asked for
a timecode will produce a plausible one, and a plausible timecode is exactly
the kind of wrong that survives review and reaches the finished video.

So each beat comes back with a `quote` — the words as spoken — and a `text`,
which is what appears on screen and is deliberately shorter. The quote is
located in the word stream by a sliding window that tolerates casing,
punctuation and a dropped word; anything it cannot find is dropped and named.

The result is a **draft**. Read it, cut the beats that do not earn their place,
shorten the text, nudge the timings. That is the job the file exists for.

## overlay.json

```json
{
  "beats": [
    {"text": "40% cheaper", "at": 2.0, "out": 5.0,
     "anim": "chars-pop", "exit": "blur", "y": 0.22, "size": 0.075, "caps": true},
    {"text": "no vendor lock-in", "at": 6.5, "out": 10.0,
     "anim": "words-rise", "exit": "fade", "y": 0.78, "scrim": "bar"}
  ],
  "cutaways": [
    {"clip": "diagrams/07.mp4", "at": 11.0, "seconds": 3.5, "fade": 0.4}
  ],
  "chrome": {"progress": true, "foot": "@yourhandle"}
}
```

Every key is validated against the renderer's own vocabulary before a render is
spent, and every problem in the file is reported at once.

### A beat

| Key | Meaning |
|---|---|
| `text` | what it says |
| `at` / `out` | seconds into the video; `out` is when it starts to leave |
| `anim` | how it lands — any of the **24** entrances in [frame_motion.js](render/frame_motion.js): `fade` `rise` `drop` `pop-scale` `blur-in` `skew-in` `tracking-in` `line-wipe` `mask-up` `bar-wipe` `clip-open` `words-rise` `words-slide` `words-blur` `words-pop` `chars-pop` `chars-wave` `chars-flip` `chars-drop` `chars-rise` `typewriter` `scramble` `glitch` `none` |
| `exit` | `fade` `drop` `shrink` `sweep` `blur` `scatter` `none` |
| `x` / `y` | position, 0–1 of the frame. Default centre, 0.78 down |
| `align` | `center` `left` `right` |
| `size` | share of frame **height**, default `0.052`. So one file reads the same at 1080×1920 and at 540×960 |
| `width` | share of frame width the text may use, default `0.82` |
| `scrim` | `auto` `soft` `bar` `full` `none` — see below |
| `color` `weight` `caps` | overrides; default is the theme's ink, 800, sentence case |

The entrances are not a second vocabulary. `render_overlay.mjs` loads
`frame_motion.js` first and takes `textIn` off the helpers it exports, so a
caption popping onto a talking head and a heading landing on a card are the
same move rather than two that have to be kept in step.

### Scrims

A scrim is what makes type readable over footage. The palette's entrances were
designed against a flat themed background, and a bright shirt eats them.

| `scrim` | What it draws |
|---|---|
| `auto` | the default — same as `soft` |
| `soft` | a radial wash behind the text, fading to nothing |
| `bar` | a solid rounded plate the width of the text |
| `full` | the whole frame dimmed, for a full-screen statement |
| `none` | nothing, for text over a dark or quiet part of the shot |

### Cutaways

A cutaway is **composited over** the take, not cut into it, and it dissolves in
and out over `fade` seconds. That is deliberate. The speaker keeps talking
underneath the b-roll, which is what an editor would do anyway, and it means
the base video and its own audio are never cut — so there is no cut for the two
of them to drift apart at.

`clip` is relative to the project folder, so anything `make_diagrams.py`
already produced — `diagrams/07.mp4`, a mermaid flowchart, a card, a 3D frame —
is usable as b-roll as it stands. They are never cut in automatically; you
place them.

Cutaways go **under** the text layer. A caption or a progress bar is the
graphics layer and belongs over whatever picture is showing.

### Chrome

`progress` draws a bar creeping across the bottom edge for the whole runtime;
`foot` puts a line of muted type above it. Both run the length of the video, so
switching either on makes **every** frame an active frame — see below.

## Only the active spans are rendered

A two-minute clip with six captions is maybe forty seconds of overlay, and
rendering the other eighty seconds of fully transparent frames is eighty
seconds of screenshots thrown away. So the beats are merged into as few runs as
possible, with a second of air either side, and only those are photographed.
`--dry-run` prints the frame budget and the coverage before you spend it.

Turning `chrome` on defeats this, and the tool says so.

## In the pipeline

`run_video_pipeline.py` has a `talking_head` stage, **off by default**. Turn it
on for a project and, when a take is present, the recording carries the
soundtrack — so the narration, music and cut stages are skipped and this
replaces them:

```python
"talking_head": {
    "enabled": True,
    "foot": "@yourhandle",
    "draft": True,          # while you are still moving captions around
    "cutaways": False,      # True also runs the diagrams stage, for b-roll
},
```

A project with no `takes/` folder is completely unaffected — the check is for a
take on disk, not just the flag.

The diagrams stage is skipped in take mode unless `cutaways` is on, because a
deck costs image calls to generate and a talking head does not need one.

## Speed

Measured on this machine, 1080×1920: the overlay renders at about **7 frames
per second**, and the composite of a 20-second clip takes about 23 seconds.

| Stage | 2-minute clip, 1080×1920 @30fps |
|---|---|
| Ingest | ~70 s |
| Transcribe (`openai`) | ~30 s |
| Plan | ~20 s |
| Overlay, 50% span coverage (1,800 frames) | ~4.5 min |
| Overlay, chrome on (3,600 frames) | ~9 min |
| Composite + two-pass loudnorm | ~2.5 min |
| **Total, 50% coverage** | **~9 min** |
| `--draft` (half size, 15fps) | **~2.5 min**, or ~3.5 min with chrome on |

`--draft` is roughly 3.3× faster and is the right default while you are still
moving captions around. `--hwaccel` swaps `libx264` for `h264_qsv`.

## Determinism

The timeline is paused and seeked to each frame's time, and `Math.random` is
replaced before every seek with a stream keyed on that frame's own time. So
**the same manifest rendered twice is byte-identical** — verified — which is
what makes "re-render after fixing one caption" a safe thing to do.

One exception. `ScrambleTextPlugin` advances internal state on every render,
not just its first, so a beat reached in one seek and the same beat reached in
two hundred show different filler glyphs. It shows up only under `scramble`,
only during its entrance, and only in which random letters flicker past on the
way to text that ends up identical either way. If you need two different span
layouts to agree frame for frame, use `typewriter` or `chars-pop`.

## Audio

The take's own voice is the soundtrack. It is measured and then normalised to
**−14 LUFS** in two passes — single-pass `loudnorm` guesses at the programme
level from what it has heard so far and rides the gain to get there, which on
speech is audible.

`--music path\to\track.wav` ducks a bed under the voice with a real
`sidechaincompress`, rather than `make_background_music.py`'s hand-rolled RMS
detector — there the music and the voice are both numpy arrays in one process,
here they are two streams in one graph.

## Non-Latin scripts

The caption font stack is `'Nirmala UI','Noto Sans Devanagari','Segoe UI'`, and
Devanagari conjuncts and matras render correctly. Two things are worth knowing:

- Quote matching splits on Unicode **category**, not `\w`. Python's `\w` does
  not match combining marks, so it cuts `मैं` into `म` — which would lose every
  Hindi and Marathi quote. Letters, numbers and marks stay together.
- Whisper reports a language by English name (`hindi`); it is mapped to an ISO
  code (`hi`), because guessing from the first two letters gets `marathi`
  wrong.

## What this does not do yet

- **No jump cuts or silence removal.** `silencedetect` is available and unused.
- **No face detection**, so nothing stops a caption landing on the speaker's
  chin. `opencv-python-headless` is already a dependency.
- **No reframe.** A 16:9 take in a 9:16 project is pillarboxed, not cropped to
  follow the speaker.
- **Cutaways dissolve only.** The 58 xfade transitions in
  [transitions.py](transitions.py) need the base to be cut, which is what the
  dissolve deliberately avoids.
- **No subtitle file.** `words.json` carries everything an SRT or VTT would
  need; nothing writes one yet.
