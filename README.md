# ReelForge

**An automated script-to-video pipeline for faceless and talking-head YouTube channels.**

ReelForge takes an idea from a per-channel queue and turns it into a finished,
upload-ready video: it writes the script, narrates it with Gemini TTS, scores it
with generated music and sound effects, draws the frames (diagrams, doodles,
characters, photo-inspired art, AI images and Three.js 3D scenes), cuts it all
together with FFmpeg, and produces the thumbnail, title and description.

```
idea (SQLite) ─► script ─► narration (Gemini TTS) ─► music + SFX
                                    │
                                    ▼
      frames: Mermaid / SVG / doodles / characters / OpenCV-styled photos / AI images / 3D (Three.js, glTF)
                                    │
                                    ▼
          FFmpeg render (transitions, motion, ducking) ─► thumbnail + upload copy ─► rights audit
```

## Features

- **Narration** — Gemini TTS with 30 voices, style presets, free-form direction,
  two-speaker dialogue, Hindi and other languages, long-text chunking and retries.
  See [TTS.md](TTS.md).
- **Script & creatives** — brief → script → timecoded image prompts → images
  (OpenAI / Gemini). See [CREATIVES.md](CREATIVES.md).
- **Frames** — Mermaid, SVG, stick figures, doodles, cast characters, Lottie
  overlays, photo-inspired frames processed with OpenCV/Pillow, and 3D model
  showcases built in Three.js from a glTF/Blender asset library.
  See [DIAGRAMS.md](DIAGRAMS.md) and [ANIMATIONS.md](ANIMATIONS.md).
- **Audio** — offline, sample-free generative background music with emotional
  arcs, a self-building SFX library, and automatic voice ducking.
- **Video** — FFmpeg assembly with transitions, Ken Burns motion, captions and
  a talking-head mode (Whisper word timings, animated text, b-roll).
  See [TALKING_HEAD.md](TALKING_HEAD.md).
- **Publishing** — thumbnails, titles and descriptions from a packaging playbook,
  plus a rights/metadata sanitizer. See [YT_ALGO_OPT.md](YT_ALGO_OPT.md).
- **Channel database** — ideas, prompts, hooks, rules and pipeline state per
  channel in SQLite, so the whole run needs no arguments.
  See [CHANNEL_DB.md](CHANNEL_DB.md).
- **Studio** — a local Streamlit UI to browse and edit every project and setting.

## Tech stack

Python · Gemini API (`google-genai`) · OpenAI API · FFmpeg (`imageio-ffmpeg`) ·
OpenCV · Pillow · Streamlit · SQLite · Node.js + headless Chromium (Puppeteer),
Three.js, Mermaid, GSAP, Lottie, cannon-es.

## Setup

```powershell
git clone https://github.com/getBrijendra/ReelForge.git
cd ReelForge
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd render; npm install; cd ..
copy .env.example .env      # then add your keys
```

A Chromium-based browser is needed for the frame renderer.

## Usage

```powershell
# narrate a line
.venv\Scripts\python.exe gemini_tts.py --text "Ship it on Friday."

# create a channel database, then write scripts for queued ideas
.venv\Scripts\python.exe setup_db.py
.venv\Scripts\python.exe make_script.py

# run the full pipeline for every pending project
.venv\Scripts\python.exe run_video_pipeline.py

# open the studio at http://localhost:8501
studio.bat
```

Each stage also runs on its own (`make_diagrams.py`, `make_video.py`,
`make_background_music.py`, `make_upload_artifacts.py`, ...); every script has `--help`.

## Not included

Large or private local data is kept out of the repository: the 3D model packs
(`3D_assets_lib/`), channel databases (`db/`), generated projects
(`project-*/`), background-music stems, logs and `node_modules/`.

## Layout

| Path | What it holds |
|---|---|
| `run_video_pipeline.py` | Orchestrates every stage; all defaults live at its top |
| `gemini_tts.py`, `voices.py`, `audio_utils.py` | Narration |
| `make_script.py`, `make_creatives.py`, `make_images.py` | Script and image generation |
| `make_diagrams.py`, `themes.py`, `render/` | Frame planning and headless rendering |
| `make_3d_video.py`, `mesh_library.py`, `asset_library.py` | 3D frames |
| `make_video.py`, `transitions.py`, `sfx.py`, `make_background_music.py` | Assembly and sound |
| `make_talking_head.py`, `transcribe.py`, `overlay_plan.py` | Talking-head videos |
| `make_upload_artifacts.py`, `playbook.py`, `sanitize_media.py` | Thumbnails, copy and rights |
| `channel_db.py`, `setup_db.py`, `channels/` | Per-channel SQLite |
| `studio/` | Streamlit UI |

## License

[MIT](LICENSE)
