"""Render a small doodle + Lottie manifest into one MP4.

    python make_animated_video.py project-doodletest
    python make_animated_video.py project-doodletest --theme midnight --keep-frames
    python make_animated_video.py project-doodletest --audio narration.wav

The source is <project>/animation.json. Its doodles use the existing, editable
declarative vocabulary; its Lottie overlays are local, versioned assets in
animation_library/. Chromium renders a deterministic PNG sequence and ffmpeg
encodes it once, so no intermediate MP4 is part of the asset library.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import common
import themes
from make_video import AUDIO_NAMES, ffmpeg_exe, find_audio, media_seconds
import speech_timing

HERE = Path(__file__).resolve().parent
RENDER_DIR = HERE / "render"
RENDER_SCRIPT = RENDER_DIR / "render_animated.mjs"
LIBRARY_DIR = HERE / "animation_library"
DEFAULT_MANIFEST = "animation.json"
DEFAULT_FPS = 30


def read_json(path: Path, label: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SystemExit(f"No {label}: {path}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"{path} must contain one JSON object.")
    return data


def lottie_layers(scene: dict) -> list[dict]:
    value = scene.get("lottie")
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list) and all(isinstance(item, dict) for item in value):
        return value
    raise SystemExit(f"Scene {scene.get('id', '?')}: 'lottie' must be an object or list.")


# The motion vocabulary. Keep in step with the lists at the top of
# render/render_animated.mjs (implemented in render/doodle_motion.js on GSAP):
# a name the renderer does not know costs a whole render to find out about.
# `--check-vocab` asks the renderer for its lists and compares.
MOTIONS = ("none", "zoom-in", "zoom-out", "drift-left", "drift-right", "settle",
           "pan-up", "pan-down", "orbit", "handheld", "punch-in", "breathe", "tilt")
LIFE = ("auto", "none", "float", "sway", "breathe", "wiggle", "pulse", "spin",
        "hover", "bob", "nudge")
TITLE_ANIMATIONS = ("none", "rise", "words-rise", "words-slide", "chars-pop",
                    "chars-wave", "line-wipe", "typewriter", "scramble", "blur-in")
EXITS = ("none", "fade", "drop", "shrink", "sweep", "blur", "scatter")
AMBIENT = ("none", "snow", "rain", "bubbles", "sparkles", "dust", "leaves", "storm")
# Beats on one item, on the whole frame, and particle bursts.
ITEM_BEATS = ("pulse", "pop", "shake", "wiggle", "spin", "bounce", "blink", "nudge",
              "glow", "highlight")
FRAME_BEATS = ("flash", "quake", "zoom-punch")
PARTICLE_BEATS = ("confetti", "sparks", "stars", "hearts", "bubbles", "coins")
BEAT_EFFECTS = ITEM_BEATS + FRAME_BEATS + PARTICLE_BEATS
# The rigged `character` doodle item (render/character.mjs, moved by
# render/character_motion.js). A pose brings its own face and emote (pain
# poses wince, "cheer" grins) unless the plan names one.
CHARACTER_POSES = ("stand", "explain", "point-up", "point-side", "pointer", "present",
                   "show", "cheer", "fists", "think", "shrug", "wave", "arms-crossed",
                   "hands-on-hips", "namaste", "pain-head", "pain-stomach",
                   "pain-shoulder", "pain-back", "meditate", "blessing",
                   "blessing-seated", "typing", "offer", "facepalm", "tired", "sip",
                   "carry", "read", "phone-call")
CHARACTER_FACES = ("neutral", "smile", "grin", "worry", "pain", "shock", "think", "sad",
                   "proud", "angry", "serene", "stressed", "sleepy", "laugh")
CHARACTER_EMOTES = ("none", "pain", "sparkle", "sweat", "question", "idea", "love",
                    "anger", "zzz", "shock")
CHARACTER_PROPS = ("none", "pointer", "mic", "phone", "coffee", "briefcase", "book",
                   "mala", "clipboard", "laptop", "bowl", "lotus")
CHARACTER_BUILDS = ("man", "woman", "child", "teen", "elder", "elder-woman", "monk")
CHARACTER_HAIRS = ("short", "side-part", "long", "bob", "bun", "ponytail", "bald",
                   "shaved", "ushnisha", "curly", "spiky", "topknot")
CHARACTER_OUTFITS = ("suit", "sweater", "shirt", "hoodie", "kurta", "saree", "robe",
                     "blazer", "tshirt", "formal", "labcoat")
CHARACTER_FRAMINGS = ("bust", "full")
CHARACTER_BEARDS = ("none", "stubble", "moustache", "short", "long")
CHARACTER_ACCESSORIES = ("badge", "bindi", "tilak", "urna", "earrings", "beads",
                         "headset", "halo")
CHARACTER_SKINS = ("fair", "light", "medium", "tan", "deep")
VOCAB = {"MOTIONS": MOTIONS, "LIFE": LIFE, "TITLE_ANIMATIONS": TITLE_ANIMATIONS,
         "EXITS": EXITS, "AMBIENT": AMBIENT, "BEAT_EFFECTS": BEAT_EFFECTS,
         "CHARACTER_POSES": CHARACTER_POSES, "CHARACTER_FACES": CHARACTER_FACES,
         "CHARACTER_EMOTES": CHARACTER_EMOTES, "CHARACTER_PROPS": CHARACTER_PROPS,
         "CHARACTER_BUILDS": CHARACTER_BUILDS, "CHARACTER_HAIRS": CHARACTER_HAIRS,
         "CHARACTER_OUTFITS": CHARACTER_OUTFITS, "CHARACTER_FRAMINGS": CHARACTER_FRAMINGS,
         "CHARACTER_BEARDS": CHARACTER_BEARDS, "CHARACTER_ACCESSORIES": CHARACTER_ACCESSORIES,
         "CHARACTER_SKINS": CHARACTER_SKINS}
MAX_BEATS = 8


def _number(value: object, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return min(high, max(low, float(value)))


def _one_of(value: object, choices: tuple[str, ...]) -> str | None:
    name = str(value or "").strip().lower()
    return name if name in choices else None


def clean_motion(scene: dict, shapes: tuple[str, ...] | None = None) -> None:
    """Keep a scene's motion keys inside the vocabulary, in place.

    Shared by animation.json episodes and `animated` diagram frames, so a plan
    the model wrote and a manifest a person wrote are held to the same rules.
    A value the renderer would not understand is dropped rather than kept:
    the renderer has its own fallbacks, but a plan on disk should never carry
    a key that silently does nothing. Item indexes in `beats` and `travel`
    refer to the scene's final `doodle` list, so call this after that list
    has been fixed. `shapes` is the shape vocabulary, for `morph`; None skips
    that check.
    """
    items = scene.get("doodle") if isinstance(scene.get("doodle"), list) else []
    count = len(items)
    for key, choices in (("motion", MOTIONS), ("life", LIFE),
                         ("title_animation", TITLE_ANIMATIONS),
                         ("exit", EXITS), ("ambient", AMBIENT)):
        if key in scene:
            value = _one_of(scene[key], choices)
            if value is None:
                scene.pop(key)
            else:
                scene[key] = value

    beats = []
    for beat in scene.get("beats") or []:
        if not isinstance(beat, dict):
            continue
        effect = _one_of(beat.get("effect"), BEAT_EFFECTS)
        if effect is None:
            continue
        out: dict = {"effect": effect}
        # `at` is a fraction of the frame; a value above 1 is read as seconds,
        # for a hand-edited plan that knows its length.
        at = _number(beat.get("at"), 0.0, 60.0)
        out["at"] = round(at if at is not None else 0.5, 3)
        item = beat.get("item")
        if isinstance(item, int) and not isinstance(item, bool) and 0 <= item < count:
            out["item"] = item
        elif effect in ITEM_BEATS:
            continue
        for axis in ("x", "y"):
            value = _number(beat.get(axis), 0.0, 1.0)
            if value is not None:
                out[axis] = round(value, 3)
        seconds = _number(beat.get("seconds"), 0.1, 4.0)
        if seconds is not None:
            out["seconds"] = round(seconds, 2)
        number = _number(beat.get("count"), 3, 60)
        if number is not None and effect in PARTICLE_BEATS:
            out["count"] = int(number)
        color = str(beat.get("color") or "").strip()
        if color and len(color) <= 12:
            out["color"] = color
        # The spoken word this moment belongs to. With words.json the beat is
        # moved onto it (speech_timing.pin_words); without, `at` stands.
        word = str(beat.get("word") or "").strip()
        if word and len(word) <= 40:
            out["word"] = word
        beats.append(out)
    if beats:
        scene["beats"] = beats[:MAX_BEATS]
    else:
        scene.pop("beats", None)

    guides = {index for index, item in enumerate(items)
              if isinstance(item, dict) and item.get("kind") in ("path", "arrow")}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if "life" in item:
            life = _one_of(item["life"], LIFE)
            if life is None:
                item.pop("life")
            else:
                item["life"] = life
        travel = item.get("travel")
        if travel is not None:
            along = travel.get("along") if isinstance(travel, dict) else None
            if (isinstance(along, int) and not isinstance(along, bool)
                    and along in guides and along != index):
                out = {"along": along}
                for key, default in (("from", 0.2), ("to", 0.9)):
                    value = _number(travel.get(key), 0.0, 1.0)
                    out[key] = round(value if value is not None else default, 3)
                if out["to"] <= out["from"]:
                    out["to"] = min(1.0, out["from"] + 0.3)
                for flag in ("rotate", "back"):
                    if travel.get(flag) is True:
                        out[flag] = True
                item["travel"] = out
            else:
                item.pop("travel")
        morph = item.get("morph")
        if morph is not None:
            target = str(morph.get("to") or "").strip().lower() if isinstance(morph, dict) else ""
            known = shapes is None or target in shapes
            if item.get("kind") == "shape" and target and known and target != item.get("name"):
                out = {"to": target}
                at = _number(morph.get("at"), 0.0, 1.0)
                out["at"] = round(at if at is not None else 0.5, 3)
                seconds = _number(morph.get("seconds"), 0.15, 4.0)
                if seconds is not None:
                    out["seconds"] = round(seconds, 2)
                item["morph"] = out
            else:
                item.pop("morph")
        counter = item.get("counter")
        if counter is not None:
            to = _number(counter.get("to"), -1e9, 1e9) if isinstance(counter, dict) else None
            if item.get("kind") == "text" and to is not None:
                out = {"to": to}
                start = _number(counter.get("from"), -1e9, 1e9)
                out["from"] = start if start is not None else 0
                for key in ("prefix", "suffix"):
                    text = str(counter.get(key) or "")[:8]
                    if text:
                        out[key] = text
                decimals = _number(counter.get("decimals"), 0, 3)
                if decimals:
                    out["decimals"] = int(decimals)
                at = _number(counter.get("at"), 0.0, 1.0)
                if at is not None:
                    out["at"] = round(at, 3)
                seconds = _number(counter.get("seconds"), 0.2, 60.0)
                if seconds is not None:
                    out["seconds"] = round(seconds, 2)
                item["counter"] = out
            else:
                item.pop("counter")


def renderer_vocab() -> dict:
    """The vocabulary as the renderer reports it (`render_animated.mjs --vocab`)."""
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not on PATH.")
    process = run([node, str(RENDER_SCRIPT), "--vocab"])
    if process.returncode != 0:
        print((process.stderr or process.stdout).strip()[-2000:], file=sys.stderr)
        raise SystemExit("The renderer could not report its vocabulary.")
    return json.loads(process.stdout.strip().splitlines()[-1])


def check_vocab() -> int:
    """Compare these lists with the renderer's; 0 when they agree."""
    theirs = renderer_vocab()
    drift = 0
    for key, ours in VOCAB.items():
        a, b = set(ours), set(theirs.get(key, []))
        if a != b:
            drift += 1
            print(f"{key}: python-only {sorted(a - b) or '-'}  renderer-only {sorted(b - a) or '-'}")
    print("vocabulary agrees" if not drift else f"{drift} list(s) differ")
    return 1 if drift else 0


def registry_entrances(assets: dict[str, dict]) -> list[str]:
    return [
        asset_id for asset_id, asset in assets.items()
        if asset.get("kind") == "procedural"
    ]


def registry_assets() -> dict[str, dict]:
    registry = read_json(LIBRARY_DIR / "registry.json", "animation library registry")
    assets = registry.get("assets")
    if not isinstance(assets, list):
        raise SystemExit("animation_library/registry.json must contain an 'assets' list.")
    return {
        str(asset.get("id")): asset
        for asset in assets
        if isinstance(asset, dict) and asset.get("id")
    }


def asset_id_and_version(value: object) -> tuple[str, str | None]:
    if not isinstance(value, str) or not value.strip():
        raise SystemExit("Every Lottie overlay needs a non-empty 'asset' id.")
    asset_id, separator, version = value.strip().partition("@")
    if separator and not version:
        raise SystemExit(f"Invalid asset reference {value!r}; use id or id@version.")
    return asset_id, version or None


def normalise_scenes(raw: object, assets: dict[str, dict], fps: int,
                     audio_seconds: float | None,
                     entrance: str | None = None,
                     motion: str | None = None) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise SystemExit("animation.json needs a non-empty 'scenes' list.")

    scenes: list[dict] = []
    seen: set[str] = set()
    planned: list[float] = []
    for index, raw_scene in enumerate(raw, start=1):
        if not isinstance(raw_scene, dict):
            raise SystemExit(f"Scene {index} must be an object.")
        scene = dict(raw_scene)
        scene_id = str(scene.get("id") or f"{index:02d}").zfill(2)
        if scene_id in seen:
            raise SystemExit(f"Scene id {scene_id!r} occurs more than once.")
        seen.add(scene_id)
        scene["id"] = scene_id
        seconds = float(scene.get("seconds", 3.0))
        if not 0.2 <= seconds <= 60:
            raise SystemExit(f"Scene {scene_id}: seconds must be between 0.2 and 60.")
        if "doodle" in scene and not isinstance(scene["doodle"], list):
            raise SystemExit(f"Scene {scene_id}: 'doodle' must be a list of doodle items.")
        if entrance:
            scene["entrance"] = entrance
        if motion:
            scene["motion"] = motion
        wanted = scene.get("entrance")
        if wanted is not None:
            asset = assets.get(str(wanted))
            if asset is None or asset.get("kind") != "procedural":
                raise SystemExit(
                    f"Scene {scene_id}: unknown entrance {wanted!r}. "
                    f"Pick one of {', '.join(registry_entrances(assets))}."
                )
        if scene.get("motion") is not None and scene["motion"] not in MOTIONS:
            raise SystemExit(
                f"Scene {scene_id}: unknown motion {scene['motion']!r}. "
                f"Pick one of {', '.join(MOTIONS)}."
            )
        for key, choices in (("life", LIFE), ("title_animation", TITLE_ANIMATIONS),
                             ("exit", EXITS), ("ambient", AMBIENT)):
            if scene.get(key) is not None and scene[key] not in choices:
                raise SystemExit(
                    f"Scene {scene_id}: unknown {key} {scene[key]!r}. "
                    f"Pick one of {', '.join(choices)}."
                )
        for beat in scene.get("beats") or []:
            if not isinstance(beat, dict) or beat.get("effect") not in BEAT_EFFECTS:
                raise SystemExit(
                    f"Scene {scene_id}: every beat needs an 'effect' from "
                    f"{', '.join(BEAT_EFFECTS)}."
                )
        clean_motion(scene)
        for layer in lottie_layers(scene):
            asset_id, requested_version = asset_id_and_version(layer.get("asset"))
            asset = assets.get(asset_id)
            if asset is None or asset.get("kind") != "lottie":
                raise SystemExit(f"Scene {scene_id}: unknown Lottie asset {asset_id!r}.")
            if requested_version and requested_version != str(asset.get("version")):
                raise SystemExit(
                    f"Scene {scene_id}: {asset_id!r} is version {asset.get('version')}, "
                    f"not {requested_version}."
                )
            layer["asset"] = asset_id
        scenes.append(scene)
        planned.append(seconds)

    target = audio_seconds if audio_seconds and audio_seconds > 0 else sum(planned)
    raw_frames = [seconds / sum(planned) * target * fps for seconds in planned]
    frames = [max(1, int(value)) for value in raw_frames]
    remaining = max(len(frames), round(target * fps)) - sum(frames)
    order = sorted(range(len(frames)), key=lambda i: raw_frames[i] - int(raw_frames[i]), reverse=True)
    for index in order:
        if remaining <= 0:
            break
        frames[index] += 1
        remaining -= 1
    for scene, count in zip(scenes, frames):
        scene["frames"] = count
    return scenes


def attach_scene_speech(scenes: list[dict], folder: Path, audio: Path, fps: int,
                        ffmpeg: str) -> None:
    """What a talking character says in each scene. An episode is one take
    cut straight into scenes with no crossfade, so a scene starts where the
    frames before it end: words.json when there is one, else the loudness of
    the narration under that scene. With neither, the rig flaps on its own."""
    words = speech_timing.load_words(folder)
    start = 0.0
    for scene in scenes:
        hold = int(scene["frames"]) / fps
        if speech_timing.talks(scene):
            if words:
                scene["speech"] = speech_timing.words_in(words, start, hold)
            else:
                level = speech_timing.envelope(ffmpeg, audio, start, hold, fps)
                if level:
                    scene["envelope"] = level
        start += hold


def font_stack(language: str) -> str:
    language = language.lower()
    if language in {"hi", "mr", "ne", "sa"}:
        return "'Nirmala UI','Noto Sans Devanagari','Mangal','Segoe UI',sans-serif"
    if language in {"bn"}:
        return "'Nirmala UI','Noto Sans Bengali','Vrinda','Segoe UI',sans-serif"
    if language in {"ta"}:
        return "'Nirmala UI','Noto Sans Tamil','Latha','Segoe UI',sans-serif"
    return "'Segoe UI',system-ui,'Helvetica Neue',Arial,sans-serif"


def run(command: list[str], *, verbose: bool = False) -> subprocess.CompletedProcess:
    if verbose:
        print("  $ " + " ".join(command))
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def render_scene_frames(scenes: list[dict], frames_dir: Path, *, theme: dict,
                        width: int, height: int, fps: int, language: str = "en",
                        brand: str = "", scale: float = 1.0,
                        browser: str | None = None, deck: bool = False,
                        total: int = 0, verbose: bool = False) -> None:
    """Draw scenes to a numbered PNG sequence with render_animated.mjs.

    Shared with make_diagrams.py, which renders one scene at a time for an
    `animated` frame. Keeping it here means an episode and a diagram clip are
    drawn by exactly the same renderer with exactly the same manifest shape.
    """
    if not RENDER_SCRIPT.is_file():
        raise SystemExit(f"Animated renderer not found: {RENDER_SCRIPT}")
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not on PATH. Install Node 18+ to render animations.")
    frames_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="doodle-manifest-") as temporary:
        manifest = {
            "outDir": str(frames_dir), "libraryDir": str(LIBRARY_DIR),
            "browser": browser, "width": width, "height": height,
            "scale": max(1.0, min(2.0, scale)), "fps": fps, "theme": theme,
            "language": language, "fontStack": font_stack(language), "brand": brand,
            "scenes": scenes, "verbose": verbose,
            # deck: draw on render.mjs's frame page instead of the episode one,
            # so an animated diagram frame carries the same title block,
            # caption and progress bar as the stills either side of it.
            "deck": deck, "total": total,
        }
        path = Path(temporary) / "animation-render.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        process = run([node, str(RENDER_SCRIPT), str(path)], verbose=verbose)

    if verbose and process.stdout:
        print(process.stdout.rstrip())
    if process.returncode != 0:
        print((process.stderr or process.stdout).strip()[-3000:], file=sys.stderr)
        raise SystemExit("Animation renderer failed.")
    if not list(frames_dir.glob("*.png")):
        raise SystemExit("Animation renderer wrote no PNG frames.")


def encode_sequence(ffmpeg: str, frames_dir: Path, out: Path, *, fps: int,
                    audio: Path | None = None, crf: int = 20,
                    preset: str = "medium", seconds: float | None = None,
                    verbose: bool = False) -> None:
    """Turn a numbered PNG sequence into one MP4."""
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", str(fps), "-i", str(frames_dir / "%06d.png"),
    ]
    if audio:
        command += ["-i", str(audio)]
    command += ["-vf", "format=yuv420p", "-c:v", "libx264", "-preset", preset,
                "-crf", str(crf)]
    if audio:
        command += ["-c:a", "aac", "-b:a", "192k"]
    if seconds:
        command += ["-t", f"{seconds:.3f}"]
    command += ["-movflags", "+faststart", str(out)]
    process = run(command, verbose=verbose)
    if process.returncode != 0:
        print(process.stderr.strip()[-3000:], file=sys.stderr)
        raise SystemExit("ffmpeg failed.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render an animation.json of doodles and local Lottie overlays to MP4.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("project", nargs="?", help="Folder holding animation.json.")
    parser.add_argument("--manifest", help="Default: <project>/animation.json.")
    parser.add_argument("--theme", choices=themes.names(), help="Override the manifest theme.")
    parser.add_argument("--background", choices=themes.TEXTURES,
                        help="Override the theme's background texture.")
    parser.add_argument("--aspect", choices=sorted(common.ASPECTS),
                        help="Override the manifest aspect.")
    parser.add_argument("--fps", type=int, help="Override the manifest fps.")
    parser.add_argument("--entrance", help="Override every scene's entrance, e.g. doodle/draw-on.")
    parser.add_argument("--motion", choices=MOTIONS,
                        help="Override every scene's camera move.")
    parser.add_argument("--audio", help=f"Narration track. Default: the first of "
                        f"{', '.join(AUDIO_NAMES)} in the project.")
    parser.add_argument("--no-audio", action="store_true", help="Render a silent video.")
    parser.add_argument("--brand", default=None, help="Small footer mark.")
    parser.add_argument("--out", help="Default: <project>/animated_video.mp4.")
    parser.add_argument("--crf", type=int, default=20, help="H.264 quality; lower is larger.")
    parser.add_argument("--scale", type=float, default=1.0, help="Pixel density, 1-2.")
    parser.add_argument("--browser", help="Path to Chrome or Edge.")
    parser.add_argument("--ffmpeg", help="Path to an ffmpeg binary.")
    parser.add_argument("--keep-frames", action="store_true",
                        help="Keep rendered PNG frames in <project>/animated_frames.")
    parser.add_argument("--frames-dir", help="Where --keep-frames writes PNGs.")
    parser.add_argument("--dry-run", action="store_true", help="Validate and show the plan only.")
    parser.add_argument("--check-vocab", action="store_true",
                        help="Compare this file's motion vocabulary with the renderer's and exit.")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    args = build_parser().parse_args(argv)
    if args.check_vocab:
        return check_vocab()
    if not args.project:
        raise SystemExit("A project folder is required (or --check-vocab).")
    folder = Path(args.project).resolve()
    if not folder.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    manifest_path = Path(args.manifest).resolve() if args.manifest else folder / DEFAULT_MANIFEST
    source = read_json(manifest_path, "animation manifest")
    fps = args.fps or int(source.get("fps") or DEFAULT_FPS)
    if not 1 <= fps <= 60:
        raise SystemExit("--fps must be between 1 and 60.")
    aspect = args.aspect or str(source.get("aspect") or "9:16")
    if aspect not in common.ASPECTS:
        raise SystemExit(f"Unknown aspect {aspect!r}. Use one of {', '.join(common.ASPECTS)}.")
    theme = themes.get(args.theme or source.get("theme"),
                       texture=args.background or source.get("background"))
    ffmpeg = ffmpeg_exe(args.ffmpeg)
    audio = None if args.no_audio else find_audio(folder, args.audio)
    audio_seconds = media_seconds(ffmpeg, audio) if audio else None
    assets = registry_assets()
    scenes = normalise_scenes(source.get("scenes"), assets, fps, audio_seconds,
                              entrance=args.entrance,
                              motion=args.motion or source.get("motion"))
    if audio and any(speech_timing.talks(scene) for scene in scenes):
        attach_scene_speech(scenes, folder, audio, fps, ffmpeg)
    width, height = common.ASPECTS[aspect]
    total_frames = sum(int(scene["frames"]) for scene in scenes)
    total_seconds = total_frames / fps
    out = Path(args.out).resolve() if args.out else folder / "animated_video.mp4"
    brand = args.brand if args.brand is not None else str(source.get("brand") or "")
    language = str(source.get("language") or "en")

    print(f"manifest    {manifest_path}")
    print(f"scenes      {len(scenes)} ({total_frames} frames, {common.timecode(total_seconds)})")
    print(f"frame       {aspect}  {width}x{height} @ {fps} fps")
    print(f"theme       {theme['name']}")
    print(f"audio       {audio if audio else 'none'}"
          + (f"  ({common.timecode(audio_seconds)})" if audio_seconds else ""))
    print(f"out         {out}")
    if args.verbose or args.dry_run:
        for scene in scenes:
            overlays = ", ".join(layer["asset"] for layer in lottie_layers(scene)) or "none"
            extras = [f"{key}:{scene[key]}" for key in ("life", "title_animation", "exit", "ambient")
                      if scene.get(key)]
            if scene.get("beats"):
                extras.append(f"{len(scene['beats'])} beats")
            print(f"  {scene['id']}  {scene['frames']:3d} frames  "
                  f"{scene.get('entrance', 'doodle/pop-in')}  "
                  f"{scene.get('motion', 'none')}  lottie: {overlays}"
                  + (f"  {' '.join(extras)}" if extras else ""))
    if args.dry_run:
        return 0

    persistent_frames: Path | None = None
    if args.keep_frames:
        persistent_frames = Path(args.frames_dir).resolve() if args.frames_dir else folder / "animated_frames"
        if persistent_frames.exists() and any(persistent_frames.iterdir()):
            raise SystemExit(
                f"Refusing to mix new frames with existing files in {persistent_frames}. "
                "Choose an empty --frames-dir."
            )
        persistent_frames.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="doodle-animation-") as temporary:
        frames_dir = persistent_frames or Path(temporary) / "frames"
        print("\nrendering animation frames ...")
        render_scene_frames(
            scenes, frames_dir, theme=theme, width=width, height=height, fps=fps,
            language=language, brand=brand, scale=args.scale,
            browser=args.browser, verbose=args.verbose,
        )
        print("encoding ...")
        encode_sequence(ffmpeg, frames_dir, out, fps=fps, audio=audio,
                        crf=args.crf, seconds=total_seconds, verbose=args.verbose)

    written = media_seconds(ffmpeg, out) or 0.0
    print(f"\nwrote {out}  ({out.stat().st_size / 1_048_576:.1f} MB, "
          f"{common.timecode(written)})")
    if persistent_frames:
        print(f"frames      {persistent_frames}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
