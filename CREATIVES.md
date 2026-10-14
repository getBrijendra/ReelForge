# Creatives: script, image prompts, then images

Three programs either side of a narration script — the one
[gemini_tts.py](gemini_tts.py) reads out loud.

0. `make_script.py` reads a project folder's `input.json` (and `notes.txt`, if
   there is one) and writes **`script.txt`**: the narration itself.
1. `make_creatives.py` reads a project folder's `script.txt` + `input.json` and
   writes **`creatives.json`**: one image prompt per shot, timecoded against the
   script, plus thumbnail prompts and the YouTube title/description/tags.
2. `make_images.py` reads that `creatives.json` and **generates the images**
   into `<project>/shots/` as `01.png`, `02.png`, …, and `21_thumbnail.png`
   for shots marked as thumbnails.

Both take `--provider gemini` or `--provider openai`. The prompts default to
Gemini; the images default to **OpenAI**.

## A project folder

```
project-day2/
├── input.json        the brief                  <- you supply this
├── notes.txt         verified facts, optional   <- and this, for real events
├── script.txt        written by make_script.py
├── creatives.json    written by make_creatives.py
└── shots/            written by make_images.py
    ├── 01.png … 20.png
    └── 21_thumbnail.png
```

Nothing about the folder's location is special — pass its path and the tools
work on it. `project-day2/` is the worked example, and its `script.txt` is the
same text `gemini_tts.py` narrated into `output/day-2_output.wav`.

## Setup

Shared root `.venv` and shared root `.env`, like every idea here.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```
GEMINI_API_KEY=AQ...      # https://aistudio.google.com/apikey
OPENAI_API_KEY=sk-...     # https://platform.openai.com/api-keys
```

Both keys are needed for the default path: Gemini writes the prompts, OpenAI
draws the images.

> **Image generation is a paid call on both providers.** `make_creatives.py`
> runs on the Gemini free tier fine, but `make_images.py` needs credit:
> OpenAI answers `429 … no credits remaining` and Gemini answers
> `429 RESOURCE_EXHAUSTED … limit: 0` until billing is set up. Both are
> detected as fatal, so the run stops on the first one instead of
> repeating it 21 times.

## Step 0 — write the script

```powershell
cd ReelForge

# see the whole prompt and the resolved word target without spending a call
.venv\Scripts\python.exe make_script.py project-day3 --dry-run

# write script.txt
.venv\Scripts\python.exe make_script.py project-day3

# shorter, and rewrite over the existing file
.venv\Scripts\python.exe make_script.py project-day3 --words 330 --force
```

### Facts come from `notes.txt`, not from the model

A brief with `"based_on_real_event": true` is asking for names, titles and dates,
and a language model will supply them whether or not it knows them. So it is not
allowed to: everything real must come from `<project>/notes.txt`, which you
write. Without that file the run prints a warning and the script is written
*around* the missing facts — an unnamed film, an unnamed person — which is the
honest failure rather than a confident one.

This is the only thing standing between a real-event brief and a plausible
fabrication. There is no verification step; `notes.txt` is the verification.

### How long the script comes out

`video_type_presets[video_type].word_limit` wins. The top-level `word_limit` is
used only when that preset is blank, and `--words` overrides both. The result is
printed with its estimated spoken length, and a `shorts` brief asking for more
than 400 words is flagged — `project-day3` asks for 1000, which is ten minutes.

A response outside ±25% of the target is rejected and re-rolled. If every attempt
comes back short, the target is longer than the story supports: lower `--words`,
or fix `word_limit` in `input.json`.

### Parameters

| Flag | Default | Meaning |
|---|---|---|
| `project` | — | Folder holding `input.json`. |
| `--provider` | `gemini` | `gemini` or `openai`. |
| `--model` | `gemini-3.5-flash` / `gpt-4.1` | Override the text model. |
| `--words` | from `input.json` | Word target. |
| `--notes` | `<project>/notes.txt` | Verified facts to write from. |
| `--example` | `sample_project/script_example.txt` | A previous script to match in style. |
| `--no-example` | off | Write without a house-style example. |
| `--out` | `<project>/script.txt` | Output path. |
| `--temperature` | `0.9` | Sampling temperature. |
| `--force` | off | Overwrite an existing `script.txt`. |
| `--dry-run` | off | Print the prompt and exit. |
| `--retries` / `--verbose` / `--api-key` | | As in `gemini_tts.py`. |

`sample_project/script_example.txt` is the house style, the same way
`creatives_schema.json` is for the prompts — edit it to change the voice.

## Step 1 — write the prompts

```powershell
cd ReelForge

# see the whole prompt and the shot plan without spending a call
.venv\Scripts\python.exe make_creatives.py project-day2 --dry-run

# write creatives.json
.venv\Scripts\python.exe make_creatives.py project-day2

# fewer, longer shots; a second thumbnail option; OpenAI instead
.venv\Scripts\python.exe make_creatives.py project-day2 --shots 12 --thumbnails 2 --force
.venv\Scripts\python.exe make_creatives.py project-day2 --provider openai --model gpt-4.1 --force
```

### How many shots you get

The script's running time is estimated from its length — 8.9 characters of
Devanagari per second of narration, measured against the audio `ReelForge`
produces — and divided by `--seconds-per-shot`. `project-day2` is 2085
characters, so ~3:51, so 20 shots at 12 seconds each. The real WAV is 3:55, so
the timecodes land close enough to cut against. Override with `--shots` when you
already know, or `--chars-per-second` for a different language or voice speed.

### Parameters

| Flag | Default | Meaning |
|---|---|---|
| `project` | — | Folder holding `script.txt` and `input.json`. |
| `--provider` | `gemini` | `gemini` or `openai`. |
| `--model` | `gemini-3.5-flash` / `gpt-4.1` | Override the text model. |
| `--shots` | derived | Number of timed shots. |
| `--seconds-per-shot` | `12` | Target screen time per shot when `--shots` is absent. |
| `--max-shots` | `60` | Ceiling on the derived count. |
| `--thumbnails` | `1` | Thumbnail options appended after the shots. |
| `--chars-per-second` | by language | Narration speed used for the estimate. |
| `--aspect` | `9:16` for shorts | `9:16`, `16:9`, `1:1`, `4:5`, `3:4`. |
| `--schema` | auto | The `creatives_schema.json` used as the worked example. |
| `--out` | `<project>/creatives.json` | Output path. |
| `--temperature` | `0.8` | Sampling temperature. |
| `--force` | off | Overwrite an existing `creatives.json`. |
| `--dry-run` | off | Print the prompt and exit. |
| `--retries` / `--verbose` / `--api-key` | | As in `gemini_tts.py`. |

The example file is found automatically: `<project>/../sample_project/creatives_schema.json`
first, then this folder. **Editing that file is how you change the house style** —
it is sent to the model verbatim as the format to match.

## Step 2 — generate the images

```powershell
# sequential, medium quality, captions burned in, OpenAI (the defaults)
.venv\Scripts\python.exe make_images.py project-day2

# three at a time (max 4)
.venv\Scripts\python.exe make_images.py project-day2 --parallel 3

# redo three shots at full quality
.venv\Scripts\python.exe make_images.py project-day2 --only 03,07,21 --quality high --overwrite

# check the final prompts without spending anything
.venv\Scripts\python.exe make_images.py project-day2 --dry-run
```

Existing files are skipped, so re-running after a failure only fills the gaps —
`--overwrite` forces a redo.

Failures are handled in two tiers. A transient one (a rate limit, a dropped
connection) is retried with exponential backoff, `--retries` times. One that
cannot improve by waiting — no credits, a rejected key, a disabled model — aborts
the whole run immediately and reports how many images were never attempted, so a
misconfigured key costs one call rather than sixty.

### Parameters

| Flag | Default | Meaning |
|---|---|---|
| `project` | — | Folder holding `creatives.json`. |
| `--provider` | `openai` | `openai` or `gemini`. |
| `--quality` | `medium` | See the model table below. |
| `--model` | by quality | Override the image model. |
| `--parallel N` | `1` | Images in flight at once. 1–4; higher is refused. |
| `--only` | all | Comma-separated shot ids, e.g. `03,07,12`. |
| `--out-dir` | `<project>/shots/` | Where the PNGs go. |
| `--creatives` | `<project>/creatives.json` | Input path. |
| `--overwrite` | off | Regenerate images that already exist. |
| `--render-text` | **on** | Draw `text_content_on_image` into the image. `--no-render-text` leaves the safe zone empty instead. |
| `--dry-run` | off | List prompts and filenames, then exit. |
| `--retries` / `--verbose` / `--api-key` | | Per image, with exponential backoff. |

| `--quality` | OpenAI (default) | Gemini |
|---|---|---|
| `low` | `gpt-image-1`, quality `low` | `gemini-3.1-flash-lite-image`, 1K |
| `medium` | `gpt-image-1`, quality `medium` | `gemini-3.1-flash-image`, 1K |
| `high` | `gpt-image-1`, quality `high` | `gemini-3-pro-image`, 2K |

`gpt-image-1` only offers three sizes, so 9:16 / 4:5 / 3:4 all map to
1024×1536, and 16:9 to 1536×1024.

### Text on the images

Each shot's `text_content_on_image` is drawn into the image by default. The
prompt names the exact string, the writing system (`Devanagari (Hindi)` for a
`hi` project — without that the model transliterates into Latin), the corner it
belongs in, and the size, then forbids any other words in the frame.

**How well it works, measured on `project-day2`:** ordinary Hindi renders
correctly, ellipsis included — `एक सुबह की कहानी` and `दुनिया का सारा दर्द...`
both came back letter-perfect. **Conjuncts do not.** `दुक्ख` came back as
`दुक्व` on one roll and `दुख्म` on the next; the model reaches for a
similar-looking letter and no amount of rerolling fixes it.

So: leave it on for sentence captions, and when a title word contains a conjunct,
redo that one shot without text and caption it in your editor:

```powershell
.venv\Scripts\python.exe make_images.py project-day2 --only 21 --no-render-text --overwrite
```

### Context each image gets

Every prompt opens with the series and the shot's place in it — *"A still frame
from the short documentary series "Buddha Lastmile", episode 2, one of 21 images
cut to a single narration; keep the palette, era and lighting consistent"* — and
thumbnails open as a poster instead of a frame. That plus the shared
`style_suffix` is what keeps twenty separately-generated images looking like one
film rather than twenty stock photos.

## Parallelism, honestly

`--parallel` is capped at 4 because image endpoints rate-limit per minute, and
past four concurrent requests you spend the run backing off rather than
generating. At `--parallel 1` a failure is obvious and cheap to retry; that is
why sequential is the default.

## Files

| File | Role |
|---|---|
| [make_script.py](make_script.py) | `input.json` → `script.txt`: length resolution, fact grounding, validation. |
| [make_creatives.py](make_creatives.py) | Script → `creatives.json`: prompt building, shot planning, validation. |
| [make_images.py](make_images.py) | `creatives.json` → PNGs: prompt assembly, the worker pool, skip/overwrite. |
| [common.py](common.py) | Project loading, both providers, retries, JSON extraction. |
| [sample_project/](sample_project/) | The worked example sent to the model as the format to match. |

## Notes and limits

- The prompts come back in English even for a Hindi script — image models are
  trained on English captions. The on-screen text stays in the script language.
- The art-direction rules in `make_creatives.py`'s `SYSTEM` string steer away
  from named people, flags, trademarks and depicted violence, which is what
  keeps a script about a real incident from tripping the image safety filters.
- `script_line` is meant to be copied verbatim from the script so you can line
  the shot list up against the narration; spot-check it before cutting.
