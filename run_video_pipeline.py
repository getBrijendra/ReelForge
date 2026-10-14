#!/usr/bin/env python
"""Run the whole video pipeline for one or more project folders.

For every folder listed in PROJECTS below (all beside this file, in ReelForge/), this
runs, in order:

    script.txt --> gemini_tts.py             --> audio_output.wav
               --> make_background_music.py  --> background_music.wav (+ narration_with_music.wav with mix)
               --> make_diagrams.py          --> diagrams.json + diagrams/NN.png|mp4
               --> make_video.py             --> video.mp4
               --> make_upload_artifacts.py  --> upload_artifacts.json + thumbnail.png
               --> sanitize_media.py         --> rights_report.json, tag-free video/thumbnails,
                                                 tidied upload_artifacts.json (+ credits)

Which folders run comes from, in this order:

    folders on the command line               (DEFAULTS, plus any PROJECTS / DB overrides)
    the channel database  ReelForge/db/<CHANNEL_NAME>.sqlite3   when it exists: every row of
               <channel>_Content that make_script.py has written (Completed = 1,
               folder_name set) and whose pipeline_status is not "done". A row's
               pipeline_settings JSON overrides DEFAULTS for that folder;
               channel_settings.pipeline_settings (same shape as DEFAULTS) is the
               channel's own voice/language/theme/..., and channel_settings.brand
               becomes the diagram footer mark. The row's
               pipeline_status / pipeline_error are written back after the run
               (done | paused | failed) and every stage is logged in pipeline_runs.
    PROJECTS below                            when there is no database (--source projects forces this)

Every knob of every stage lives in the dicts at the top of this file:

    DEFAULTS   the settings every project starts from, channel-neutral; a
               channel's look and voice live in its channel_settings.pipeline_settings
               (channels/<channel>/settings.json), layered as
               DEFAULTS < channel < PROJECTS entry < DB row pipeline_settings
    PROJECTS   one entry per folder; anything you put there overrides DEFAULTS
               for that folder only (nested keys merge, so you can override a
               single value such as {"music": {"mood": "peaceful"}})

Usage (from ReelForge/, or double-click run_video_pipeline.bat):

    ..\\.venv\\Scripts\\python.exe run_video_pipeline.py                     # every unfinished topic in the DB (or PROJECTS)
    ..\\.venv\\Scripts\\python.exe run_video_pipeline.py --source projects   # ignore the DB, run PROJECTS
    ..\\.venv\\Scripts\\python.exe run_video_pipeline.py --retry-failed      # include DB rows whose last run failed
    ..\\.venv\\Scripts\\python.exe run_video_pipeline.py project-day22       # only these folders (DEFAULTS if not in PROJECTS)
    ..\\.venv\\Scripts\\python.exe run_video_pipeline.py --dry-run           # print the commands, run nothing
    ..\\.venv\\Scripts\\python.exe run_video_pipeline.py --stages diagrams,video
    ..\\.venv\\Scripts\\python.exe run_video_pipeline.py --from music        # skip audio, run the rest

A stage that fails stops that project; later projects still run unless
RUN["continue_on_error"] is False. The one exception is the audio stage
(Gemini TTS is rate-limited and flaky): when it fails the project carries on
with the stages that do not need the narration - background music (composed,
not mixed), diagrams and upload artifacts - and only the video is left out.
The project is still reported as failed; the next run reuses everything that
was made and only has to record the narration, mix it and cut the video.

3D frames: when the diagrams stage plans a 3d_models frame, its clip is not
rendered automatically - a Three.js page has to be built from
3d_threejs/<id>/plan.md, recorded, and published with
make_3d_video.py --publish <id> into diagrams/. Until every such clip is in
diagrams/, the project stops after the diagrams stage (video and
upload_artifacts are not run) and says so; rerun with --from video once the
clips are published. video.require_3d_published = False cuts without them.
"""

from __future__ import annotations

import argparse
import copy
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PIPELINE_ROOT                 # .venv and .env live here
PYTHON = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
# channel_db.py lives beside this file; make it importable from any cwd.
sys.path.insert(0, str(PIPELINE_ROOT))
#STAGES = ("music", "video")
STAGES = ("audio", "music", "diagrams", "talking_head", "video", "upload_artifacts", "sanitize")
# What counts as a take in <project>/takes/, mirrored from make_talking_head.py.
TAKE_EXTENSIONS = {".webm", ".mp4", ".mkv", ".mov", ".m4v", ".avi"}

# =============================================================================
# SETTINGS - edit these.
# =============================================================================

RUN = {
    "continue_on_error": True,   # True: a failing project does not stop the others
    "verbose": False,            # pass --verbose to every stage
}

DEFAULTS = {
    # ---- 1. NARRATION  (gemini_tts.py) -------------------------------------
    # The free tier allows ~10 TTS requests per day and a long script is several
    # requests, so `skip_if_exists` is on by default: an existing audio_output.wav
    # is reused. Delete the file, or set it to False, to re-record.
    "audio": {
        "enabled": True,
        "skip_if_exists": True,
        "output": "audio_output.wav",       # file name inside the project folder
        "voice": "Gacrux",                  # 30 voices: see ReelForge/voices.py (VOICES dict)
                                            #   or run: gemini_tts.py --list-voices
                                            #   good for Hindi: Sulafat, Achernar, Gacrux, Charon, Leda
        "speakers": {},                     # multi-speaker dialogue, max 2, overrides "voice":
                                            #   {"Joe": "Puck", "Jane": "Kore"}  (labels must match "Joe: ..." lines)
        "language": None,                   # BCP-47 hint: see voices.py (LANGUAGES) or --list-languages
                                            #   en-US en-IN hi-IN mr-IN ta-IN te-IN bn-BD ja-JP ...  None = auto
        "style": None,                      # preset, used only when "instruct" is None:
                                            #   neutral narration news podcast excited calm cheerful serious
                                            #   whisper sarcastic ad tutorial customer-support storyteller kids
        "instruct": None,
                                            # free-form delivery direction; replaces "style". Write it in the
                                            #   script's language. None = use "style".
        "temperature": 0.7,                 # 0.0-2.0 (steady .. expressive), None = model default
        "seed": None,                       # int for a repeatable-ish take, None = random
        "model": None,                      # None = gemini-2.5-flash-preview-tts | gemini-2.5-pro-preview-tts
        "fallback_model": None,             # model for the last retry when a chunk comes back with no audio,
                                            #   e.g. "gemini-3.1-flash-tts-preview"; None = keep "model"
                                            #   (retries after an empty answer always change seed/temperature)
        "chunk_chars": 1200,                # split long text into requests of this size; 0 = one request
        "gap_ms": 350,                      # silence between joined chunks
        "keep_silence": False,              # keep the near-silent tail the model sometimes appends
        "retries": 3,                       # attempts per chunk (each retry spends quota)
    },

    # ---- 2. BACKGROUND MUSIC  (make_background_music.py) -------------------
    "music": {
        "enabled": True,                    # False = no music; the video uses the plain narration
        "skip_if_exists": True,             # reuse an existing narration_with_music.wav (or background_music.wav
                                            #   when "mix" is off); delete the file, or set False, to regenerate.
                                            #   With "mix" on, an existing background_music.wav is also reused:
                                            #   only the narration_with_music.wav mix is (re)made from it
        "mix": True,                        # also write narration_with_music.wav (music ducked under speech);
                                            #   the video stage uses that file when it exists
        "volume": 0.50,                     # 0.0-1.0 music level in speech gaps (None = script default 0.35)
        "duck_db": 6,                       # dB the music drops under speech (None = script default 6);
                                            #   0 = no ducking. Louder music: volume 0.45, duck_db 5
        "energy": "energetic",              # energetic | calm   (preset for tempo/intensity/instruments)
        "mood": "auto",                     # auto | excited | inspiring | tense | peaceful | reflective
        "emotion_arc": None,                # ordered moods across the script, e.g. "tense,inspiring,peaceful";
                                            #   overrides "mood". None = off
        "tempo": 110,                       # 40-180 BPM, None = preset default (110 energetic, 72 calm)
        "intensity": 0.85,                  # 0.0-1.0, None = preset default (0.85 energetic, 0.35 calm)
        "instruments": "auto",              # "auto" or comma list of:
                                            #   bass pad kick snare hi-hat guitar flute chime pluck
                                            #   ("drums" = kick,snare,hi-hat)
        "seed": 20,                         # int, repeatable variation
        "duration": None,                   # seconds; None = follow the narration length
        "sample_rate": None,                # None = narration rate, else 24000
    },

    # ---- 3. DIAGRAM FRAMES  (make_diagrams.py) -----------------------------
    # "frames", "types" and "animated_share" shape the PLAN. An existing
    # diagrams.json is reused as-is, so set "replan": True (or delete the file)
    # for them to take effect on a folder that already has a plan.
    "diagrams": {
        "enabled": True,
        "theme": "paper",                   # aurora | blueprint | chalkboard | crumpled | ember | forest | kraft | midnight
                                            # | mono | neon | notebook | paper | pastel | slate | sunrise | sunshine
        "background": None,                 # None = theme's own | wash | crumpled | grain-mesh | grid | dots | chalk
        "aspect": None,                     # 9:16 | 16:9 | 1:1 | 4:5 | 3:4   None = 9:16 (shorts), 16:9 with input.json
        "frames": None,                     # how many frames to plan; None = auto (~1 per 7s of narration)
        "types": [                          # frame types the planner may use (any subset of):
            "card", "mermaid", "svg",       #   card               text hook / takeaway
            "stick", "doodle", "animated",  #   mermaid            flowchart / sequence / mindmap / timeline / pie
            "inspired_by_images", "3d_models",          #   svg                growth, journey, mountain, scale, funnel, network, cycle, steps
            "ai_generated_images",          #   ai_generated_images new text-free AI still image
                                            #   stick              stick-figure dialogue scene
                                            #   doodle             hand-drawn props/shapes/figures (still)
                                            #   animated           a doodle that moves (short MP4 clip)
                                            #   3d_models          Three.js showcase of a model from inspirations/3d_models/
                                            #                        (or a procedural subject when that folder is empty)
                                            #                        NOT automatic: needs a hand-built page + make_3d_video.py --publish;
                                            #                        the project pauses before the video stage until it is published
                                            #   inspired_by_images animated frame built from images in inspirations/
                                            # "all" = every type
        ],
        "animated_share": None,             # min fraction of frames that must move (animated / 3d_models):
                                            #   None = more than half, 0.0 = no requirement, 1.0 = all
        "brand": "",                        # small mark in the frame footer, "" = none
                                            #   (channel_settings.brand fills it per channel)
        "provider": "openai",               # gemini | openai   (which text model writes the plan)
        "model": "gpt-5.6-sol",             # None = provider default text model
        "image_provider": "openai",         # gemini | openai   (only ai_generated_images)
        "image_model": None,                # None = image provider/quality default
        "image_quality": "medium",          # low | medium | high
        "image_parallel": 1,                # 1-4 image requests at once
        "overwrite_ai_images": False,       # False = keep a previous diagrams/NN.png
        "replan": False,                    # True = ask the model again even if diagrams.json exists (redraws everything)
        "redraw": False,                    # False = keep finished frames (PNG stills, MP4 clips, 3D plans/clips)
                                            #         and draw only the missing ones; True = draw every frame again
        "render_only": False,               # True = draw the existing diagrams.json, call no model
        "no_clips": False,                  # True = draw "animated" frames as stills, skip the MP4s
        "clip_parallel": 2,                 # 1-4 "animated" clips rendered at once (each = a browser + ffmpeg)
        "scale": 1.0,                       # pixel density 1-2
        "retries": 3,                       # attempts at the plan
        "browser": None,                    # path to a Chrome/Edge executable, None = auto
        "transcribe": None,                 # None | "local" | "openai": before drawing, time the narration
                                            #   word by word (transcribe.py -> words.json) so a talking
                                            #   `character` lip-syncs exactly and every frame starts on its
                                            #   first word. None = lip-sync follows the narration's loudness.
                                            #   "local" needs faster-whisper; "openai" costs ~$0.006/min.
    },

    # ---- 3b. SOUND EFFECTS  (sfx.py, used by make_video / make_talking_head) --
    # Library-first: ReelForge/sfx/<kind>/ plays your own samples when the
    # folder has any, else synthesized synth_*.wav files (built once, then
    # reused by every project). python ReelForge/sfx.py --preview x.wav
    "sfx": {
        "enabled": True,                    # False = no effects on either kind of video
        "gain": None,                       # overall effect level (0 .. 2); None = each script's default:
                                            #   diagram videos 1.0, sized against the narration's own
                                            #   loudness (sfx.mix); talking head 0.6
        "dir": None,                        # library folder (relative to ReelForge); None = sfx/
        "transitions": True,                # whoosh/swish/shimmer on each cut (diagram videos)
        "beats": True,                      # pops/impacts/sparkles on diagram beats
        "entrances": True,                  # swish as a doodle enters, pop as a title lands
        "ambient": True,                    # a bed under frames with rain/snow/sparkles weather
        "overlays": True,                   # pop as a caption lands, whoosh into a cutaway (talking head)
        "density": 4,                       # about one effect per this many seconds (diagram videos);
                                            #   the biggest moments win, gentle fades are silent. 0 = every event
        "min_gap": 0.8,                     # closer effects are thinned to the strongest
        "duck_db": 2,                       # how far effects drop under speech (diagram videos)
    },

    # ---- 4. FINAL VIDEO  (make_video.py) -----------------------------------
    "video": {
        "enabled": True,
        "output": "video.mp4",              # file name inside the project folder
        "motion": True,                     # slow zoom into each frame (slower to encode)
        "transition": "random",             # one transition name, or a pool to shuffle from:
                                            #   random | cinematic | calm | lively | gl | all
                                            #   (make_video.py --transition list prints every name)
        "seed": None,                       # int seed for a shuffled transition pool; None = from project name
        "fade": 0.4,                        # crossfade seconds between frames
        "no_fade": False,                   # True = hard cuts
        "seconds": 4.0,                     # screen time for a frame the plan gives no duration
        "fps": 30,
        "crf": 20,                          # quality, lower = bigger file (18 great .. 28 small)
        "no_audio": False,                  # True = silent video
        "audio": None,                      # explicit soundtrack path; None = auto (mixed if music+mix, else narration)
        "require_3d_published": True,       # pause the project before the video stage until every 3d_models
                                            #   frame has its clip in diagrams/ (False = cut without them)
        "ffmpeg": None,                     # path to an ffmpeg binary, None = PATH
    },

    # ---- 4b. TALKING HEAD  (make_talking_head.py) -------------------------
    # For a project built on a RECORDING of somebody talking rather than on
    # synthesised narration. Off by default, because a project with no take in
    # <project>/takes/ has nothing for it to do.
    #
    # When it is on and a take is present the take carries the soundtrack, so
    # the audio and music stages are skipped and this replaces the video stage.
    # See ReelForge/TALKING_HEAD.md.
    "talking_head": {
        "enabled": False,
        "output": "video.mp4",              # filename inside the project folder
        "take": None,                       # explicit take; None = newest in takes/
        "cutaways": False,                  # True = also run the diagrams stage, so its frames are
                                            #   available as b-roll. They are NOT cut in automatically:
                                            #   add them to overlay.json's "cutaways" yourself. Off by
                                            #   default because a deck costs image calls to generate.
        "theme": "midnight",                # palette for scrims, chrome and captions
        "aspect": "9:16",
        "fps": 30,
        "crf": 20,
        "draft": False,                     # half size at 15fps, ~3x faster, for proofing
        "hwaccel": False,                   # h264_qsv instead of libx264
        "asr_provider": "openai",           # openai (API, no install) | local (faster-whisper)
        "plan_provider": "openai",          # who drafts the captions
        "language": None,                   # ISO code for the take; None = detect
        "beats": None,                      # how many captions; None = ~1 per 16s
        "foot": None,                       # footer text, e.g. "@yourhandle"
        "progress": False,                  # progress bar (makes every frame an active frame)
        "replan": False,                    # redraft overlay.json, DISCARDING hand edits
        "music": None,                      # bed to duck under the voice
        "seed": None,
    },

    # ---- 5. UPLOAD ARTIFACTS  (make_upload_artifacts.py) ------------------
    "upload_artifacts": {
        "enabled": True,
        "skip_if_exists": True,             # reuse only when both JSON and thumbnail exist
        "output": "upload_artifacts.json",  # filename inside the project folder
        "thumbnail": "thumbnail.png",       # filename inside the project folder
        "provider": "openai",               # text provider for title/description/hashtags
        "model": None,                      # None = provider default text model
        "image_provider": "openai",         # only used when AI thumbnail art is selected
        "image_model": None,                # None = image provider/quality default
        "image_quality": "medium",          # low | medium | high
        "thumbnail_strategy": "random",     # random | ai_generated | frame_composite | inspiration_image
                                            #   random = AI art ~70% of the time; when the main cover is not
                                            #   AI, thumbnail_b gets its own AI picture (one image call)
                                            #   an image in <project>/inspirations/thumbnail/ always wins
                                            #   under "random"; shorts put the headline in a top band over
                                            #   the picture, long-form keeps the side/ribbon layouts
        "seed": None,                       # locks the strategy and visual layout when set
        "ab_thumbnails": 3,                 # thumbnail.png + _b/_c with the other headlines, same
                                            #   picture (no extra image call); 1 = main only
        "overwrite": False,                 # write fresh copy and replace thumbnail
        "retries": 3,
        "browser": None,                    # Chrome/Edge override for thumbnail typography
    },

    # ---- 6. SANITIZE  (sanitize_media.py) ----------------------------------
    # The rights audit also runs just before the video is cut, so a project
    # that uses an unlicensed photo/track fails before the render, not after.
    # Tags inside the files do not decide reach or Content ID claims; the
    # media does. See the docstring of sanitize_media.py.
    "sanitize": {
        "enabled": True,
        "audit": True,                      # rights_report.json; unknown/NC licences fail the project
        "allow_unlicensed": False,          # True = report them but carry on
        "scrub": True,                      # strip EXIF/XMP/container tags from video + thumbnails
        "text": True,                       # spam tags, tracking params, markdown out; credits in
        "channel": None,                    # text_filters.json channel; None = upload_artifacts meta
    },
}

# One dict per folder. "folder" is required; everything else overrides DEFAULTS
# for that folder only. Comment an entry out to skip it.
PROJECTS = [
    # {
    #     "folder": "project-day24",
    #     "diagrams": {"theme": "neon", "types": ["mermaid", "svg","card", "doodle", "animated", "inspired_by_images"], "animated_share": 0.5},
    # },
    {
        "folder": "project-day40",
        "diagrams": {"theme": "paper", "aspect": "9:16", "frames": 20, "types": ["mermaid", "svg", "card", "doodle", "animated", "inspired_by_images"]},
        "video": {"fps": 10},
        "talking_head": {"enabled": True, "cutaways": True},
    },
    {
        "folder": "project-6xuwd939",
        "diagrams": {"theme": "sunshine", "aspect": "9:16", "frames": 20, "types": ["svg", "doodle", "animated"]}
    },
    # {
    #     "folder": "project-day34",
    #     "diagrams": {"theme": "sunshine", "types": ["mermaid", "svg", "card", "doodle", "animated", "inspired_by_images"], "animated_share": 0.7},
    #     "video": {"fps": 15},
    # },
    # {
    #     "folder": "project-day35",
    #     "diagrams": {"theme": "paper", "types": ["mermaid", "svg", "card", "doodle", "animated", "inspired_by_images"], "animated_share": 0.7},
    #     "video": {"fps": 7},
    # },
    # {
    #     "folder": "project-day23",
    #     "audio": {"voice": "Sulafat", "temperature": 0.5},
    #     "music": {"mood": "peaceful", "tempo": 80, "instruments": "pad,flute,chime"},
    #     "diagrams": {"theme": "sunrise", "types": ["card", "doodle", "animated"], "animated_share": 0.7},
    #     "video": {"transition": "calm", "motion": False},
    # },
    # {
    #     "folder": "project-day-S",
    #     "music": {"enabled": False},          # narration only
    #     "diagrams": {"types": "all", "frames": 12},
    # },
]

# =============================================================================
# Nothing below needs editing.
# =============================================================================


def load_env() -> None:
    """CHANNEL_NAME (and the API keys the stages read) from the root .env."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        path = REPO_ROOT / ".env"
        if path.is_file():
            import os
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.split("#", 1)[0].strip())
        return
    load_dotenv(REPO_ROOT / ".env")


def merge(base: dict, override: dict) -> dict:
    """Deep-merge override into a copy of base (dicts merge, everything else replaces)."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def channel_layer_from_db(channel_override: str | None) -> dict | None:
    """channel_layer() read straight from the channel database, for runs that
    do not use it as a queue (--source projects). None without a database."""
    import channel_db as cdb
    try:
        conn = cdb.connect(cdb.channel_name(channel_override), create=False)
    except SystemExit:
        return None
    try:
        return channel_layer(cdb.settings(conn))
    finally:
        conn.close()


def channel_layer(channel_settings: dict | None) -> dict:
    """The channel's own pipeline settings: channel_settings.pipeline_settings
    (same shape as DEFAULTS) with channel_settings.brand as the footer mark."""
    channel_settings = channel_settings or {}
    layer = channel_settings.get("pipeline_settings")
    layer = copy.deepcopy(layer) if isinstance(layer, dict) else {}
    if channel_settings.get("brand") is not None:
        layer = merge(layer, {"diagrams": {"brand": str(channel_settings["brand"])}})
    return layer


def settings_for(folder: str, overrides: dict | None = None, channel: dict | None = None) -> dict:
    """DEFAULTS, then `channel` (channel_layer()), then the PROJECTS entry for
    this folder if there is one, then `overrides` (the DB row's pipeline_settings)."""
    cfg = copy.deepcopy(DEFAULTS)
    if channel:
        cfg = merge(cfg, channel)
    for entry in PROJECTS:
        if entry.get("folder") == folder:
            cfg = merge(cfg, {k: v for k, v in entry.items() if k != "folder"})
    if overrides:
        cfg = merge(cfg, overrides)
    return cfg


def flag(name: str, value) -> list[str]:
    """`--name value`, or nothing when value is None / empty."""
    if value is None or value == "":
        return []
    return [name, str(value)]


def switch(name: str, on) -> list[str]:
    return [name] if on else []


def audio_command(project: Path, cfg: dict) -> list[str]:
    cmd = ["gemini_tts.py", "-f", str(project / "script.txt"),
           "-o", str(project / cfg["output"])]
    if cfg.get("speakers"):
        for label, voice in cfg["speakers"].items():
            cmd += ["--speaker", f"{label}={voice}"]
    else:
        cmd += flag("-v", cfg.get("voice"))
    cmd += flag("-l", cfg.get("language"))
    if cfg.get("instruct"):
        cmd += ["-i", cfg["instruct"]]
    else:
        cmd += flag("-s", cfg.get("style"))
    cmd += flag("--temperature", cfg.get("temperature"))
    cmd += flag("--seed", cfg.get("seed"))
    cmd += flag("-m", cfg.get("model"))
    cmd += flag("--fallback-model", cfg.get("fallback_model"))
    cmd += flag("--chunk-chars", cfg.get("chunk_chars"))
    cmd += flag("--gap-ms", cfg.get("gap_ms"))
    cmd += switch("--keep-silence", cfg.get("keep_silence"))
    cmd += flag("--retries", cfg.get("retries"))
    return cmd


def music_command(project: Path, cfg: dict, audio_cfg: dict, reuse_music: bool = False,
                  mix: bool | None = None) -> list[str]:
    """`mix` overrides cfg["mix"]; pass False to compose only, when there is no narration to mix under."""
    cmd = ["make_background_music.py", project.name]
    narration = project / audio_cfg["output"]
    if narration.is_file():
        cmd += ["--narration", str(narration)]
    # Mix levels apply to both a fresh --mix and a --reuse-music remix.
    cmd += flag("--music-volume", cfg.get("volume"))
    cmd += flag("--duck", cfg.get("duck_db"))
    if reuse_music:
        # Existing background_music.wav + narration -> narration_with_music.wav only.
        return cmd + ["--reuse-music"]
    cmd += flag("--energy", cfg.get("energy"))
    cmd += flag("--mood", cfg.get("mood"))
    cmd += flag("--emotion-arc", cfg.get("emotion_arc"))
    cmd += flag("--tempo", cfg.get("tempo"))
    cmd += flag("--intensity", cfg.get("intensity"))
    cmd += flag("--instruments", cfg.get("instruments"))
    cmd += flag("--seed", cfg.get("seed"))
    cmd += flag("--duration", cfg.get("duration"))
    cmd += flag("--sample-rate", cfg.get("sample_rate"))
    cmd += switch("--mix", cfg.get("mix") if mix is None else mix)
    return cmd


def diagrams_command(project: Path, cfg: dict) -> list[str]:
    cmd = ["make_diagrams.py", project.name]
    cmd += flag("--theme", cfg.get("theme"))
    cmd += flag("--background", cfg.get("background"))
    cmd += flag("--aspect", cfg.get("aspect"))
    cmd += flag("--frames", cfg.get("frames"))
    types = cfg.get("types")
    if isinstance(types, (list, tuple)):
        types = ",".join(types)
    cmd += flag("--types", types)
    cmd += flag("--animated-share", cfg.get("animated_share"))
    cmd += ["--brand", cfg.get("brand") or ""]
    cmd += flag("--provider", cfg.get("provider"))
    cmd += flag("--model", cfg.get("model"))
    cmd += flag("--image-provider", cfg.get("image_provider"))
    cmd += flag("--image-model", cfg.get("image_model"))
    cmd += flag("--image-quality", cfg.get("image_quality"))
    cmd += flag("--image-parallel", cfg.get("image_parallel"))
    cmd += switch("--overwrite-ai-images", cfg.get("overwrite_ai_images"))
    cmd += switch("--replan", cfg.get("replan"))
    cmd += switch("--redraw", cfg.get("redraw"))
    cmd += switch("--render-only", cfg.get("render_only"))
    cmd += switch("--no-clips", cfg.get("no_clips"))
    cmd += flag("--clip-parallel", cfg.get("clip_parallel"))
    cmd += flag("--scale", cfg.get("scale"))
    cmd += flag("--retries", cfg.get("retries"))
    cmd += flag("--browser", cfg.get("browser"))
    return cmd


def upload_artifacts_command(project: Path, cfg: dict) -> list[str]:
    """Build the publishing-copy/thumbnail stage command."""
    cmd = ["make_upload_artifacts.py", project.name]
    cmd += flag("--out", project / cfg["output"])
    cmd += flag("--thumbnail", project / cfg["thumbnail"])
    cmd += flag("--provider", cfg.get("provider"))
    cmd += flag("--model", cfg.get("model"))
    cmd += flag("--image-provider", cfg.get("image_provider"))
    cmd += flag("--image-model", cfg.get("image_model"))
    cmd += flag("--image-quality", cfg.get("image_quality"))
    cmd += flag("--thumbnail-strategy", cfg.get("thumbnail_strategy"))
    cmd += flag("--ab-thumbnails", cfg.get("ab_thumbnails"))
    cmd += flag("--seed", cfg.get("seed"))
    cmd += flag("--retries", cfg.get("retries"))
    cmd += flag("--browser", cfg.get("browser"))
    cmd += switch("--overwrite", cfg.get("overwrite"))
    return cmd


def sanitize_command(project: Path, cfg: dict, command: str, video_name: str,
                     extra_media: str | None = None) -> list[str]:
    """sanitize_media.py audit | all | text | scrub for this project."""
    cmd = ["sanitize_media.py", command, project.name, "--video", video_name]
    cmd += flag("--extra-media", extra_media)
    cmd += flag("--channel", cfg.get("channel"))
    cmd += switch("--allow-unlicensed", cfg.get("allow_unlicensed"))
    return cmd


def sanitize_subcommand(cfg: dict) -> str | None:
    """The one sanitize_media.py subcommand that covers the enabled parts."""
    parts = [part for part in ("audit", "text", "scrub") if cfg.get(part)]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else "all"


def has_take(project: Path) -> bool:
    """Whether this project is built on a recording of somebody talking."""
    folder = project / "takes"
    if not folder.is_dir():
        return False
    return any(
        path.is_file() and path.suffix.lower() in TAKE_EXTENSIONS
        and path.name != "take_normalised.mp4"
        for path in folder.iterdir()
    )


def sfx_flags(cfg: dict, talking_head: bool = False) -> list[str]:
    """The sfx block as flags for make_video.py / make_talking_head.py."""
    enabled = cfg.get("enabled") and (cfg.get("overlays", True) if talking_head else True)
    if not enabled:
        return ["--no-sfx"]
    cmd = flag("--sfx-gain", cfg.get("gain")) + flag("--sfx-dir", cfg.get("dir"))
    if talking_head:
        return cmd
    groups = [g for g in ("transitions", "beats", "entrances", "ambient") if cfg.get(g, True)]
    if not groups:
        return ["--no-sfx"]
    cmd += ["--sfx-only", ",".join(groups)]
    cmd += flag("--sfx-min-gap", cfg.get("min_gap"))
    cmd += flag("--sfx-density", cfg.get("density"))
    cmd += flag("--sfx-duck", cfg.get("duck_db"))
    return cmd


def talking_head_command(project: Path, cfg: dict, sfx_cfg: dict | None = None) -> list[str]:
    cmd = ["make_talking_head.py", project.name,
           "--out", str(project / cfg["output"])]
    cmd += flag("--take", cfg.get("take"))
    cmd += flag("--theme", cfg.get("theme"))
    cmd += flag("--aspect", cfg.get("aspect"))
    cmd += flag("--fps", cfg.get("fps"))
    cmd += flag("--crf", cfg.get("crf"))
    cmd += flag("--asr-provider", cfg.get("asr_provider"))
    cmd += flag("--plan-provider", cfg.get("plan_provider"))
    cmd += flag("--language", cfg.get("language"))
    cmd += flag("--beats", cfg.get("beats"))
    cmd += flag("--foot", cfg.get("foot"))
    cmd += flag("--music", cfg.get("music"))
    cmd += flag("--seed", cfg.get("seed"))
    cmd += switch("--draft", cfg.get("draft"))
    cmd += switch("--hwaccel", cfg.get("hwaccel"))
    cmd += switch("--progress", cfg.get("progress"))
    cmd += switch("--replan", cfg.get("replan"))
    cmd += sfx_flags(sfx_cfg or {}, talking_head=True)
    return cmd


def video_command(project: Path, cfg: dict, music_cfg: dict,
                  sfx_cfg: dict | None = None) -> list[str]:
    cmd = ["make_video.py", project.name, "--out", str(project / cfg["output"])]
    cmd += switch("--motion", cfg.get("motion"))
    cmd += flag("--transition", cfg.get("transition"))
    cmd += flag("--seed", cfg.get("seed"))
    cmd += flag("--fade", cfg.get("fade"))
    cmd += switch("--no-fade", cfg.get("no_fade"))
    cmd += flag("--seconds", cfg.get("seconds"))
    cmd += flag("--fps", cfg.get("fps"))
    cmd += flag("--crf", cfg.get("crf"))
    cmd += flag("--ffmpeg", cfg.get("ffmpeg"))
    if cfg.get("no_audio"):
        cmd += ["--no-audio"]
    elif cfg.get("audio"):
        cmd += ["--audio", str(cfg["audio"])]
    elif not (music_cfg.get("enabled") and music_cfg.get("mix")):
        cmd += ["--no-background-music"]
    cmd += sfx_flags(sfx_cfg or {})
    return cmd


class Paused(Exception):
    """A project stopped on purpose before the video stage; not a failure."""


def unpublished_3d_frames(project: Path) -> list[str]:
    """Ids of 3d_models frames whose clip has not been published into diagrams/."""
    plan = project / "diagrams.json"
    if not plan.is_file():
        return []
    frames = json.loads(plan.read_text(encoding="utf-8")).get("frames") or []
    return [
        f["id"] for f in frames
        if f.get("type") == "3d_models" and not (project / "diagrams" / f"{f['id']}.mp4").is_file()
    ]


def run_step(name: str, cmd: list[str], dry_run: bool, verbose: bool) -> None:
    full = [str(PYTHON)] + cmd + (["--verbose"] if verbose else [])
    print(f"\n==> {name}")
    print("    " + " ".join(shlex.quote(part) for part in full))
    if dry_run:
        return
    started = time.monotonic()
    result = subprocess.run(full, cwd=PIPELINE_ROOT)
    if result.returncode != 0:
        raise RuntimeError(f"{name} failed with exit code {result.returncode}")
    print(f"    done in {time.monotonic() - started:.0f}s")


def run_project(folder: str, stages: tuple[str, ...], dry_run: bool,
                overrides: dict | None = None, channel: dict | None = None) -> None:
    cfg = settings_for(folder, overrides, channel)
    project = PIPELINE_ROOT / folder
    if not project.is_dir():
        raise RuntimeError(f"project folder not found: {project}")
    verbose = bool(RUN.get("verbose"))

    audio, music, diagrams, video, upload_artifacts, talking_head, sanitize = (
        cfg["audio"], cfg["music"], cfg["diagrams"], cfg["video"],
        cfg["upload_artifacts"], cfg["talking_head"], cfg["sanitize"]
    )
    # A project built on a recording gets its soundtrack from the person who
    # made it, so there is no narration to synthesise and no cut to time
    # against one. The take is the timeline; see ReelForge/TALKING_HEAD.md.
    take_mode = bool(talking_head.get("enabled")) and has_take(project)
    if not (project / "script.txt").is_file() and not take_mode:
        raise RuntimeError(f"narration script not found: {project / 'script.txt'}")
    if take_mode:
        print(f"\n==> {folder}: a take is present, so the recording carries the "
              f"audio; the narration, music and cut stages are skipped.")

    # A failed narration (TTS quota, 503s) must not waste the run: everything
    # that does not need audio_output.wav is still made, and the error is
    # raised at the end so the project counts as failed and gets rerun.
    audio_error: RuntimeError | None = None
    if "audio" in stages and audio["enabled"] and not take_mode:
        target = project / audio["output"]
        if audio.get("skip_if_exists") and target.is_file():
            print(f"\n==> Creating audio: reusing {target.name} (audio.skip_if_exists)")
        else:
            try:
                run_step("Creating audio", audio_command(project, audio), dry_run, verbose)
            except RuntimeError as error:
                audio_error = error
                print(f"\nwarning: {error}; continuing with the stages that do not need the "
                      f"narration (video is skipped).", file=sys.stderr)
    narration_missing = audio_error is not None or (
        not dry_run and audio["enabled"] and not (project / audio["output"]).is_file()
    )

    if "music" in stages and music["enabled"] and not take_mode:
        # The mixed file is what the video stage plays, so it is the one that
        # marks the stage as done; without --mix the bare music track is.
        target = project / ("narration_with_music.wav" if music.get("mix") else "background_music.wav")
        bare_music = project / "background_music.wav"
        if music.get("skip_if_exists") and target.is_file():
            print(f"\n==> Creating background music: reusing {target.name} (music.skip_if_exists)")
        elif narration_missing and music.get("mix"):
            # No narration to mix under: compose the track now (or keep the
            # one already composed); the next run mixes it via --reuse-music.
            if bare_music.is_file():
                print(f"\n==> Creating background music: keeping {bare_music.name}; "
                      f"mixing waits for the narration")
            else:
                run_step("Creating background music (no narration yet, composing without --mix)",
                         music_command(project, music, audio, mix=False), dry_run, verbose)
        elif music.get("skip_if_exists") and music.get("mix") and bare_music.is_file():
            # Music already composed; only mix it under the (possibly new) narration.
            run_step(f"Mixing existing {bare_music.name} with narration",
                     music_command(project, music, audio, reuse_music=True), dry_run, verbose)
        else:
            run_step("Creating background music", music_command(project, music, audio), dry_run, verbose)

    if "diagrams" in stages and diagrams["enabled"] and take_mode and not talking_head.get("cutaways"):
        print("\n==> Creating diagrams: SKIPPED - the take is the picture.\n"
              "    Set talking_head.cutaways = True to generate frames to cut away to.")
    elif "diagrams" in stages and diagrams["enabled"]:
        narration = project / audio["output"]
        words = project / "words.json"
        if diagrams.get("transcribe") and not take_mode and not words.is_file() and (
                dry_run or narration.is_file()):
            try:
                run_step("Timing the narration word by word",
                         ["transcribe.py", project.name, "--media", str(narration),
                          "--provider", diagrams["transcribe"]], dry_run, verbose)
            except RuntimeError as error:
                # Exact words are a refinement: without them a talking
                # character follows the narration's loudness instead.
                print(f"\nwarning: {error}; lip-sync falls back to the narration's loudness.",
                      file=sys.stderr)
        run_step("Creating diagrams", diagrams_command(project, diagrams), dry_run, verbose)

    # Which file is the final cut, and what else goes into it that the audit
    # cannot find on its own (a talking head's music bed).
    final_name = talking_head["output"] if take_mode else video["output"]
    extra_media = talking_head.get("music") if take_mode else None
    rendering = ("talking_head" in stages and take_mode) or (
        "video" in stages and video["enabled"] and not take_mode and not narration_missing)
    if rendering and sanitize["enabled"] and sanitize.get("audit") and "sanitize" in stages:
        run_step("Checking asset rights before the render",
                 sanitize_command(project, sanitize, "audit", final_name, extra_media), dry_run, verbose)

    if "talking_head" in stages and take_mode:
        run_step("Editing the take", talking_head_command(project, talking_head, cfg["sfx"]),
                 dry_run, verbose)
        if not dry_run:
            print(f"\nCompleted: {project / talking_head['output']}")
    elif ("video" in stages and video["enabled"] and narration_missing
            and not (video.get("no_audio") or video.get("audio"))):
        # The cut is timed to the narration; a silent video would only be thrown away.
        print(f"\n==> Creating video: SKIPPED - no {audio['output']} yet\n"
              f"    finish this project once the narration exists with:\n"
              f"        python run_video_pipeline.py {folder}")
    elif "video" in stages and video["enabled"] and not take_mode:
        # A 3d_models frame is a hand-built Three.js page, recorded in the
        # browser and published into diagrams/ by make_3d_video.py. The
        # final video is not cut until every such clip is there.
        pending = [] if dry_run else unpublished_3d_frames(project)
        if pending:
            ids = ", ".join(pending)
            message = (
                f"3d_models frame(s) {ids} have no clip in diagrams/ yet.\n"
                f"    For each id: build the Three.js page beside "
                f"ReelForge/{folder}/3d_threejs/<id>/plan.md, open it, press Record,\n"
                f"    save the take into that folder, then publish it into diagrams/:\n"
                f"        ReelForge> python make_3d_video.py {folder} --publish <id>\n"
                f"    then finish this project with:\n"
                f"        python run_video_pipeline.py {folder} --from video"
            )
            if video.get("require_3d_published"):
                print(f"\n==> Creating video: SKIPPED - waiting for 3D clip(s)\n    {message}\n"
                      f"    (set video.require_3d_published = False to cut without them)")
                raise Paused(f"waiting for 3D clip(s) {ids} in diagrams/")
            print(f"\nwarning: {message}\n    continuing without them (video.require_3d_published is False).")
        run_step("Creating video", video_command(project, video, music, cfg["sfx"]), dry_run, verbose)
        if not dry_run:
            print(f"\nCompleted: {project / video['output']}")

    if "upload_artifacts" in stages and upload_artifacts["enabled"]:
        artifact_file = project / upload_artifacts["output"]
        thumbnail_file = project / upload_artifacts["thumbnail"]
        if (upload_artifacts.get("skip_if_exists") and artifact_file.is_file()
                and thumbnail_file.is_file() and not upload_artifacts.get("overwrite")):
            print(
                f"\n==> Creating upload artifacts: reusing {artifact_file.name} and "
                f"{thumbnail_file.name} (upload_artifacts.skip_if_exists)"
            )
        else:
            run_step(
                "Creating upload artifacts",
                upload_artifacts_command(project, upload_artifacts),
                dry_run, verbose,
            )

    # Sanitize step disabled for now.
    # if "sanitize" in stages and sanitize["enabled"]:
    #     subcommand = sanitize_subcommand(sanitize)
    #     if subcommand:
    #         run_step("Sanitizing tags and upload copy",
    #                  sanitize_command(project, sanitize, subcommand, final_name, extra_media),
    #                  dry_run, verbose)

    if audio_error is not None:
        raise RuntimeError(f"{audio_error} (music, diagrams and upload artifacts were still made; "
                           f"rerun to record the narration and cut the video)")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folders", nargs="*", help="Project folders to run. Default: every entry in PROJECTS.")
    parser.add_argument("--stages", default=",".join(STAGES), metavar="A,B",
                        help=f"Which stages to run, from {', '.join(STAGES)}. Default: all.")
    parser.add_argument("--from", dest="start", choices=STAGES, metavar="STAGE",
                        help="Start at this stage and run everything after it.")
    parser.add_argument("--source", choices=("auto", "db", "projects"), default="auto",
                        help="Where the folder list comes from when none is given: the channel "
                             "database, the PROJECTS list, or the database when it exists (auto).")
    parser.add_argument("--channel", help="Channel whose database to use. Default: CHANNEL_NAME from .env.")
    parser.add_argument("--retry-failed", action="store_true",
                        help="DB source: also run rows whose last pipeline run failed.")
    parser.add_argument("--dry-run", action="store_true", help="Print every command, run nothing.")
    parser.add_argument("--continue-on-error", dest="cont", action=argparse.BooleanOptionalAction,
                        default=None, help="Override RUN['continue_on_error'].")
    return parser.parse_args(argv)


class ChannelQueue:
    """The channel database as a source of folders to run, and the place the
    result of each run is written back to. None of it is required: without a
    database (or with --source projects) the PROJECTS list is used as before."""

    def __init__(self, channel_override: str | None, *, retry_failed: bool):
        import channel_db as cdb   # from ReelForge/, see sys.path above
        self.cdb = cdb
        self.channel = cdb.channel_name(channel_override)
        self.conn = cdb.connect(self.channel, create=False)
        cdb.ensure_schema(self.conn, self.channel)
        self.settings = cdb.settings(self.conn)
        self.layer = channel_layer(self.settings)
        self.retry_failed = retry_failed
        self.rows: dict[str, dict] = {}

    @classmethod
    def open(cls, channel_override: str | None, *, retry_failed: bool) -> "ChannelQueue | None":
        """None when there is no channel or no database for it."""
        try:
            return cls(channel_override, retry_failed=retry_failed)
        except SystemExit as why:
            print(f"(no channel database: {str(why).splitlines()[0]})")
            return None

    def folders(self) -> list[str]:
        rows = self.cdb.pipeline_candidates(self.conn, self.channel, include_failed=self.retry_failed)
        self.rows = {str(r["folder_name"]): r for r in rows}
        return list(self.rows)

    def overrides(self, folder: str) -> dict:
        """The row's pipeline_settings (the channel-wide ones are self.layer)."""
        row = self.rows.get(folder)
        if row is None:
            # A folder named on the command line: look it up so its status is tracked.
            table = self.cdb.content_table(self.channel)
            found = self.conn.execute(
                f"SELECT * FROM {self.cdb.quote(table)} WHERE folder_name = ?", (folder,)
            ).fetchone()
            if found is not None:
                row = self.rows[folder] = dict(found)
        return self.cdb.pipeline_overrides(row) if row else {}

    def record(self, folder: str, status: str, message: str = "", *, dry_run: bool) -> None:
        row = self.rows.get(folder)
        if row is None or dry_run:
            return
        self.cdb.update_pipeline(self.conn, self.channel, int(row["id"]), status, message or None)
        self.cdb.log_run(self.conn, content_id=int(row["id"]), folder=folder, stage="pipeline",
                         status=status, message=message)

    def close(self) -> None:
        self.conn.close()


def main(argv: list[str] | None = None) -> int:
    # Settings and commands carry Devanagari; a cp1252 console must not choke
    # on echoing them, and progress must not lag behind a child's output.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    args = parse_args(argv)
    load_env()
    stages = tuple(s.strip() for s in args.stages.split(",") if s.strip())
    unknown = [s for s in stages if s not in STAGES]
    if unknown:
        raise SystemExit(f"unknown stage(s): {', '.join(unknown)}; choose from {', '.join(STAGES)}")
    if args.start:
        stages = tuple(s for s in STAGES if STAGES.index(s) >= STAGES.index(args.start) and s in stages)

    queue = None if args.source == "projects" else ChannelQueue.open(args.channel, retry_failed=args.retry_failed)
    if args.source == "db" and queue is None:
        raise SystemExit("--source db, but there is no channel database. Run setup_db.py first.")

    if args.folders:
        folders = list(args.folders)
    elif queue is not None:
        folders = queue.folders()
        print(f"channel {queue.channel}: {len(folders)} unfinished topic(s) in the database"
              + ("" if folders else " - nothing to do (make_script.py writes new ones; "
                 "--retry-failed reruns failed ones)"))
        if not folders:
            queue.close()
            return 0
    else:
        folders = [entry["folder"] for entry in PROJECTS]
    if not folders:
        raise SystemExit("PROJECTS is empty and no folder was given.")
    if not args.dry_run and not PYTHON.is_file():
        raise SystemExit(f"Python environment not found: {PYTHON}")

    continue_on_error = RUN.get("continue_on_error", True) if args.cont is None else args.cont
    projects_layer = None if queue is not None else channel_layer_from_db(args.channel)
    failures: list[tuple[str, str]] = []
    paused: list[tuple[str, str]] = []
    for folder in folders:
        print(f"\n{'=' * 70}\n{folder}   stages: {', '.join(stages)}\n{'=' * 70}")
        overrides = queue.overrides(folder) if queue is not None else None
        channel = queue.layer if queue is not None else projects_layer
        if queue is not None:
            queue.record(folder, "running", dry_run=args.dry_run)
        try:
            run_project(folder, stages, args.dry_run, overrides, channel)
        except Paused as why:
            print(f"\nPAUSED [{folder}]: {why}")
            paused.append((folder, str(why)))
            if queue is not None:
                queue.record(folder, "paused", str(why), dry_run=args.dry_run)
        except RuntimeError as error:
            print(f"\nERROR [{folder}]: {error}", file=sys.stderr)
            failures.append((folder, str(error)))
            if queue is not None:
                queue.record(folder, "failed", str(error), dry_run=args.dry_run)
            if not continue_on_error:
                break
        else:
            if queue is not None:
                # "done" only when the run produced the video (a partial --stages
                # run leaves the row unfinished so the next full run picks it up).
                finished = stages[-1:] == STAGES[-1:] and (
                    (PIPELINE_ROOT / folder / settings_for(folder, overrides, channel)["video"]["output"]).is_file()
                    or args.dry_run
                )
                queue.record(folder, "done" if finished else "pending",
                             "" if finished else f"ran stages {', '.join(stages)}", dry_run=args.dry_run)
    if queue is not None:
        queue.close()

    print(f"\n{'=' * 70}")
    print(f"{len(folders) - len(failures) - len(paused)} of {len(folders)} project(s) completed"
          + (" (dry run)" if args.dry_run else ""))
    for folder, why in paused:
        print(f"  paused before video: {folder}: {why}")
        print(f"      publish the clip(s) with make_3d_video.py --publish, then: "
              f"python run_video_pipeline.py {folder} --from video")
    for folder, error in failures:
        print(f"  failed: {folder}: {error.splitlines()[0]}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
