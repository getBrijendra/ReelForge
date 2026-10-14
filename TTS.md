# Narration — Gemini text-to-speech, and the creatives that go with it

Turn text into narrated audio using Google's Gemini TTS models. Point it at a
string, a file, or a pipe; steer the delivery with a style preset or your own
direction; get a WAV (or MP3/OGG/FLAC/M4A if you have ffmpeg).

The same folder also holds the rest of the video pipeline: `make_script.py` turns
a brief into the narration, `make_creatives.py` turns that script into timecoded
image prompts, and `make_images.py` draws them — so `input.json → script.txt →
creatives.json → shots/` runs end to end. Those three are documented separately
in **[CREATIVES.md](CREATIVES.md)**. Ideas, the script prompt and the state of
every episode can instead live in a per-channel SQLite database, so
`make_script.py` and `run_video_pipeline.py` need no arguments at all — see
**[CHANNEL_DB.md](CHANNEL_DB.md)**.

## Programmatic instrumental music

`make_background_music.py` is an offline, non-AI soundtrack generator. It reads
each script paragraph, uses mood keywords to choose an emotional musical arc,
and renders an original lyric-free WAV from oscillators (no samples, API key,
or network connection). Its default energetic arrangement has 110 BPM kick,
snare, hi-hat, and synthesized guitar. When `audio_output.wav` is present, the
score is made to its exact duration.

```powershell
cd ReelForge
.venv\Scripts\python.exe make_background_music.py project-day20 --energy energetic --mix

# One fixed emotion and a custom band.
.venv\Scripts\python.exe make_background_music.py project-day20 `
  --mood excited --tempo 118 --intensity 0.9 `
  --instruments drums,guitar,bass,pad --mix

# A deliberate emotional journey across the script paragraphs.
.venv\Scripts\python.exe make_background_music.py project-day20 `
  --emotion-arc tense,inspiring,peaceful `
  --instruments kick,snare,hi-hat,guitar,flute,pad --mix

# The mixed soundtrack is now selected automatically; opt out when needed.
.venv\Scripts\python.exe make_video.py project-day20
.venv\Scripts\python.exe make_video.py project-day20 --no-background-music
```

The separate `background_music.wav` is stereo and suitable for editing. `--mix`
also writes `narration_with_music.wav`, automatically lowering the music during
spoken passages. Use `--seed` for a reproducible musical variation.

Mood choices are `auto`, `excited`, `inspiring`, `tense`, `peaceful`, and
`reflective`. `auto` derives an arc from the script. Instruments can be selected
as `bass`, `pad`, `kick`, `snare`, `hi-hat`, `guitar`, `flute`, `chime`, and
`pluck`; the convenient name `drums` enables the complete drum kit.

## Sound effects

`make_video.py` lays sound effects under the soundtrack by default:
- **Transitions**: a whoosh, swish or shimmer on each cut, chosen by the transition.
- **Beats**: pops, impacts and sparkles on each diagram beat.
- **Entrances**: a swish as a doodle enters, a pop as a title lands.
- **Ambient**: a bed under frames with `ambient` weather.

`make_talking_head.py` adds a pop as each caption lands and a whoosh into each cutaway.

The timings come from the same numbers the picture uses:
- `diagrams.json` beats and `seconds`, and the crossfade offsets
- `overlay.json` `at`

```powershell
.venv\Scripts\python.exe make_video.py project-day20 --dry-run      # cue list per frame
.venv\Scripts\python.exe make_video.py project-day20 --sfx-gain 0.4 --no-ambient
.venv\Scripts\python.exe make_video.py project-day20 --sfx-only transitions
.venv\Scripts\python.exe make_video.py project-day20 --no-sfx
.venv\Scripts\python.exe sfx.py --preview sfx_preview.wav            # audition every kind
```

The effects are mixed into `<project>/soundtrack_sfx.wav`, ducked 4 dB under the voice, and that file is what gets encoded. The cues are written to `<project>/sfx_cues.json`. To keep hand edits (move, delete or regain a cue), set `"locked": true` in that file, and later runs will use it as it is.

The samples come from [sfx/](sfx/README.md). This library builds itself: a kind with no files is synthesized once and saved there, and a WAV or MP3 of your own dropped into a kind's folder replaces the synthetic ones. In the pipeline, the `sfx` block in `run_video_pipeline.py` DEFAULTS, or a row's `pipeline_settings`, controls all of this, for example `{"sfx": {"ambient": false, "gain": 0.4}}`.

## Setup

Uses the shared root `.venv` and the shared root `.env`. From the repo root:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Put your key in `.env` (get one at <https://aistudio.google.com/apikey>):

```
GEMINI_API_KEY=AIza...
```

## Video Studio (local UI)

`studio.bat` (or `.venv\Scripts\python.exe -m streamlit run studio\app.py`)
opens <http://localhost:8501>: every channel database in `db/`, the idea queue
with status / date / project filters, each project's brief, script, frames,
audio, video, thumbnails, upload copy and pipeline runs, the channel tables
(settings, hooks, rules, prompt, examples, any other table), and the command
for the next step. Edits are saved straight to the database or the project
folder. `/project?p=idea:15` links to one project.

A project's **Settings** section edits its `pipeline_settings` with chips,
toggles and number boxes, one stage at a time (voice, frame types, theme,
music mood, transitions, thumbnail strategy, ...). It shows the value the
pipeline would use and saves only what differs from `run_video_pipeline.py`
DEFAULTS (plus the folder's PROJECTS entry and the channel brand). The option
lists and help text come from the pipeline modules, so they stay current.

## Quick start

```powershell
cd ReelForge

# simplest thing that works
.venv\Scripts\python.exe gemini_tts.py --text "Ship it on Friday."

# a narrated file, with a chosen voice and style
.venv\Scripts\python.exe gemini_tts.py -f examples\sample.txt -v Sulafat -s narration -o output\story.wav

# two-speaker dialogue (the labels must match the text)
.venv\Scripts\python.exe gemini_tts.py -f examples\dialogue.txt --speaker Joe=Puck --speaker Jane=Kore

# free-form direction instead of a preset
.venv\Scripts\python.exe gemini_tts.py -t "We are out of stock." -i "Say this apologetically, slowly, almost wincing"

# see exactly what would be sent, without spending a call
.venv\Scripts\python.exe gemini_tts.py -f examples\sample.txt -s news --dry-run
```

## Parameters

### Input — pick one, or pipe on stdin
| Flag | Meaning |
|---|---|
| `--text`, `-t` | Text to speak, inline. |
| `--file`, `-f` | Read the text from a UTF-8 file. |
| *(stdin)* | `echo "hello" \| python gemini_tts.py` |

### Voice
| Flag | Default | Meaning |
|---|---|---|
| `--voice`, `-v` | `Kore` | One of 30 prebuilt voices. Case-insensitive. `--list-voices` prints them with their character (Bright, Breathy, Gravelly, …). |
| `--speaker NAME=VOICE` | — | Multi-speaker mode, repeatable, max 2. `NAME` must match the speaker labels in the text (`Jane: …`). Overrides `--voice`. |
| `--language`, `-l` | auto | BCP-47 nudge, e.g. `en-US`, `hi-IN`. `--list-languages` for the set. The model auto-detects, so this is a hint, not a switch. |

### Style and generation
| Flag | Default | Meaning |
|---|---|---|
| `--style`, `-s` | `neutral` | A preset delivery direction: `narration`, `news`, `podcast`, `excited`, `calm`, `cheerful`, `serious`, `whisper`, `sarcastic`, `ad`, `tutorial`, `customer-support`, `storyteller`, `kids`. `--list-styles` shows the exact wording each one sends. |
| `--instruct`, `-i` | — | Your own direction in plain English; replaces `--style` entirely. This is the real control surface — the model follows prose like "read the first line flatly, then brighten". |
| `--temperature` | model default | Delivery variability, roughly 0.0–2.0. Low is steady and repeatable, high is more expressive and more erratic. |
| `--seed` | — | Makes a run repeatable-ish for a fixed prompt and temperature. |
| `--model`, `-m` | `gemini-2.5-flash-preview-tts` | `…-pro-preview-tts` reads complex style direction better and costs more. `--list-models`. |

### Output
| Flag | Default | Meaning |
|---|---|---|
| `--out`, `-o` | `output/tts-<timestamp>.wav` | Output path. Its extension picks the format when `--format` is omitted. |
| `--format` | `wav` | `wav`, `mp3`, `ogg`, `flac`, `m4a`. Everything but `wav` shells out to ffmpeg, which must be on PATH. |
| `--chunk-chars` | `1200` | Long text is split at paragraph, then sentence, boundaries and synthesized in several calls, then joined. `0` sends it all in one request. Lower it if the model keeps stopping early. |
| `--gap-ms` | `350` | Silence inserted between joined chunks. |
| `--keep-silence` | off | Keep the near-silent tail the model sometimes appends instead of trimming it. |

### Misc
| Flag | Meaning |
|---|---|
| `--api-key` | Overrides `GEMINI_API_KEY` / `GOOGLE_API_KEY` from the environment or `.env`. |
| `--retries` | Attempts per chunk, with exponential backoff (default 3). |
| `--dry-run` | Print the resolved settings and the first chunk's prompt, then exit. Costs nothing. |
| `--verbose` | Progress and per-attempt failures on stderr. |
| `--list-voices` / `--list-styles` / `--list-models` / `--list-languages` | Print a table and exit. |

## Hindi (and other non-English) audio

The same voices speak every supported language — there is no separate Hindi
voice list. Three things make Hindi come out well:

1. Write the text in Devanagari, in a UTF-8 file.
2. Pass `-l hi-IN` so the model does not drift into an English accent.
3. Write the delivery direction (`-i`) **in Hindi too**. An English instruction
   in front of Hindi text sometimes colours the accent.

```powershell
.venv\Scripts\python.exe gemini_tts.py -f examples\hindi_script.txt -v Sulafat -l hi-IN -i "इस कहानी को शांत, गहरी और आत्मीय आवाज़ में धीरे-धीरे सुनाइए" -o output\hindi_sample.wav
```

Voices that sit well on Hindi narration: `Sulafat` (warm), `Achernar` (soft),
`Gacrux` (mature), `Charon` (informative), `Leda` (youthful).

Other languages work the same way — swap `hi-IN` for `ta-IN`, `mr-IN`, `ja-JP`
and so on; `--list-languages` prints the set.

## How the style prompt is built

Gemini TTS has no pitch/rate/volume dials. Delivery is steered with language, so
the tool sends:

```
<style preset or --instruct text>:

<your text>
```

That is the whole mechanism — which is why `--instruct` beats any preset once you
know what you want. Presets exist so you don't have to write one every time.

## Troubleshooting: audio is the right length but silent

Gemini TTS sometimes stops reading partway through a long prompt and pads the
rest of the response with a near-inaudible hum. You get a file of plausible
length whose second half is dead — a 174-second WAV holding 81 seconds of
speech, say.

It is an input-length problem, not a settings problem. The tool now handles it:

- every chunk is scanned for a near-silent tail and the tail is trimmed;
- a chunk that comes back mostly silent is treated as a failed generation and
  retried, keeping whichever attempt spoke longest;
- if it still truncates, you get a warning naming how much was actually spoken.

`--chunk-chars` defaults to 1200 for this reason. If a warning still appears,
drop it further:

```powershell
.venv\Scripts\python.exe gemini_tts.py -f examples\day-2.txt -l hi-IN --chunk-chars 800
```

Roughly 10 characters of Devanagari become one second of audio, so a 1200-char
chunk is about two minutes — comfortably inside what the model handles well.

## Troubleshooting: the audio is far too short

The other failure mode, and the one the silence test above cannot see: the model
reads a sentence or two, stops, and returns a short clip with no padded tail at
all. Nothing is silent, so nothing looks wrong — you just get 3 seconds where 75
were expected.

Every chunk is now also checked against how long its text should take to read
(8.9 characters of Devanagari per second). Under half of that counts as a failed
generation and is retried, and the warning names both numbers:

```
warning: the model stopped reading early (3s of speech for 672 chars,
         which should take about 75s).
```

This almost never means the chunk was too long. It means the model treated the
text as something to **reply to** rather than perform — most often when the text
opens with a question, or the style prompt reads like conversation. Tell it to
read, explicitly:

```powershell
.venv\Scripts\python.exe gemini_tts.py -f project-day3\script.txt -v Gacrux -l hi-IN `
  -i "नीचे दिया गया पूरा पाठ शुरू से आख़िर तक जस का तस पढ़कर सुनाइए। कुछ जोड़िए या हटाइए मत, किसी सवाल का जवाब मत दीजिए। एक गहरी, ठहरी हुई आवाज़ में" `
  -o project-day3\audio_output.wav
```

The same 672-char script that returned 3 seconds under a conversational style
prompt returns the full 70 seconds under this one.

> **The free tier allows 10 TTS requests per day** (`gemini-2.5-flash-tts`), and
> a retry spends one. Three chunks × three attempts is the whole daily quota, so
> fix the style prompt before reaching for a smaller `--chunk-chars`.

## Output format

The API returns raw 16-bit little-endian PCM at 24 kHz mono; the exact rate is
read back from the response's mime type rather than assumed. `audio_utils.py`
wraps it in a WAV header, and transcodes through ffmpeg for other containers.

## Files

| File | Role |
|---|---|
| [gemini_tts.py](gemini_tts.py) | CLI, request building, chunking, retries. |
| [voices.py](voices.py) | Voice / model / language catalogue and style presets. Edit this to add your own preset. |
| [audio_utils.py](audio_utils.py) | PCM format parsing, WAV writing, silence, ffmpeg transcode. |
| [setup_db.py](setup_db.py) / [channel_db.py](channel_db.py) / [channels/](channels/) | Per-channel SQLite: ideas queue, script prompt, hooks, rules, pipeline state. See [CHANNEL_DB.md](CHANNEL_DB.md). |
| [make_creatives.py](make_creatives.py) / [make_images.py](make_images.py) / [common.py](common.py) | Script -> image prompts -> images. See [CREATIVES.md](CREATIVES.md). |
| [make_diagrams.py](make_diagrams.py) / [make_video.py](make_video.py) / [themes.py](themes.py) | Script -> drawn diagram frames -> video. See [DIAGRAMS.md](DIAGRAMS.md). |
| [fetch_inspiration_images.py](fetch_inspiration_images.py) | Script -> photos (Wikipedia lead images for named people, Wikimedia Commons, Openverse, Bing, Google, Pexels, Pixabay) into `<project>/inspirations/images/` with credits.json; free-licence files only by default (`--no-licensed-only` keeps every hit). See [DIAGRAMS.md](DIAGRAMS.md#inspired_by_images-frames). |
| [playbook.py](playbook.py) | The packaging playbook as data (content classes, title formulas, triggers, thumbnail creatives and devices, description openings, script structures) and the rotation that picks from it: weighted random, never what the channel's last episodes used, counted in the DB tables `technique_usage` / `technique_log`. Used by make_script.py (class, structure, hook), make_upload_artifacts.py (titles, creative, layout, description) and make_diagrams.py (recent 3D subjects and library assets are kept out of the plan). Re-weight or switch off names with the channel setting `technique_weights`. |
| [sanitize_media.py](sanitize_media.py) | Last pipeline stage. `audit` writes `rights_report.json` and fails a project whose frames, sfx or music have no known or a non-commercial licence; `scrub` strips EXIF/XMP/GPS and container tags from the video and thumbnails (stream copy); `text` drops spam tags, tracking params and markdown from `upload_artifacts.json` (channel rules in `channels/<channel>/text_filters.json`) and appends CC-BY credits. Never removes third-party copyright notices or AI provenance. |
| [make_catalog.py](make_catalog.py) | Contact sheets of every prop, shape, face and pose the renderer knows. |
| [make_animated_video.py](make_animated_video.py) / [animation_library/](animation_library/) | Declarative doodle scenes + local Lottie overlays -> MP4. See [ANIMATIONS.md](ANIMATIONS.md). |
| [make_talking_head.py](make_talking_head.py) | A recorded take -> animated text over the speaker, b-roll dissolved in, audio at -14 LUFS. See [TALKING_HEAD.md](TALKING_HEAD.md). |
| [transcribe.py](transcribe.py) | A take -> `words.json`: every word with the second it was said on. OpenAI Whisper by default (no install), or faster-whisper locally. |
| [overlay_plan.py](overlay_plan.py) | `words.json` -> a draft `overlay.json`. The model quotes the words; the seconds are measured, never guessed. |
| [examples/](examples/) | Sample narration and dialogue text. |
| [project-day2/](project-day2/) | A worked project: brief, script, creatives.json, images. |
| [project-day6/](project-day6/) | A worked project the other way: script, diagrams.json, drawn frames, video. |
| [output/](output/) | Default destination, gitignored. |

## Notes and limits

- Multi-speaker is capped at two speakers by the API.
- The TTS models are audio-out only: they read text, they do not answer it.
- Preview models can change or be retired; if a model name starts failing, check
  <https://ai.google.dev/gemini-api/docs/speech-generation> and update `voices.py`.
- The free tier is rate-limited. `--retries` backs off, but a long book will hit
  quota before it hits a bug.
