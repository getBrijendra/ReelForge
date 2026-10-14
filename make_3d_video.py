"""Turn ``3d_models`` frames from diagrams.json into Three.js build plans.

A 3D frame is not rendered here.  Each one becomes a hand-built Three.js page
that plays a timed showcase of one supplied model, records itself in the
browser, and is then published into ``diagrams/`` under the frame's number so
make_video.py cuts it like any other clip.  This file owns the three steps
around that page:

    python make_3d_video.py project-day22                  # 3d_threejs/01/plan.md, 3d_threejs/05/plan.md ...
    python make_3d_video.py project-day22 --only 01
    python make_3d_video.py project-day22 --publish 01     # newest recording in 3d_threejs/01/ -> diagrams/01.mp4 + 01.png
    python make_3d_video.py project-day22 --publish 01 --recording path/to/take.webm

Models live one per folder below ``<project>/inspirations/3d_models/``.  Each
folder holds a ``manifest.json`` (title, licence, size, embedded animation
clips) beside its ``.glb``/``.gltf``; a frame names exactly one folder and the
plan is written from that manifest.  A frame may instead name a model from the
user's library ``3D_assets_lib/`` as ``lib:<pack>/<name>`` (see
``mesh_library.py``); it is loaded in place from there, never copied.  ``make_diagrams.py`` calls
``write_3d_plans`` for the same purpose during a normal render pass.

When the project has no model folder at all, a ``3d_models`` frame is still
planned: ``model`` is then a short English subject ("rocket", "oil lamp") and
``model_brief`` says what to build from Three.js primitives.  The plan.md is
written the same way and the same build -> record -> ``--publish`` steps follow;
only section 2 of the plan changes from "load this mesh" to "model this procedurally".

Anything reusable the page builds goes back into the shared library at
``generated-assets/3d/`` (see ``asset_library.py``): the plan lists the
library assets that match the frame, the page imports them through the
``@assets/`` import-map prefix, and ``--publish`` harvests new modules from
``3d_threejs/<id>/assets/`` so the next frame starts from them.

The older headless renderer (``render/render_3d.mjs``) is kept behind
``--render`` for a quick software-GPU preview; it is no longer the delivery
path.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import asset_library as alib
import common
import mesh_library as mlib
from make_video import ffmpeg_exe, media_seconds

HERE = Path(__file__).resolve().parent
RENDER_SCRIPT = HERE / "render" / "render_3d.mjs"
PLAN_FILENAME = "diagrams.json"
DIAGRAMS_DIRNAME = "diagrams"
PLANS_DIRNAME = "3d_threejs"
PLAN_MD = "plan.md"
MODEL_DIRNAME = Path("inspirations") / "3d_models"
MODEL_MANIFEST = "manifest.json"
MODEL_EXTENSIONS = {".glb", ".gltf"}
RECORDING_EXTENSIONS = {".webm", ".mp4", ".mkv", ".mov"}
ANIMATIONS = ("auto", "embedded", "launch", "orbit", "reveal", "idle", "landing", "flyby")
CAMERAS = ("hero", "orbit", "dolly", "rise", "low-angle")
ENVIRONMENTS = ("day", "sunset", "night", "studio")
DEFAULT_FPS = 30

# Text-overlay motion on the composite canvas, driven by GSAP (see §8 of the
# plan). Names match render/frame_motion.js so a planner's title_animation /
# subtitle_animation on the frame means the same thing on a still and on a 3D
# frame; only entries that can be drawn on a 2D canvas without the DOM are here.
TEXT_MOTIONS = (
    "rise", "words-rise", "words-slide", "words-pop", "chars-pop", "chars-wave",
    "chars-rise", "typewriter", "scramble", "blur-in", "line-wipe", "tracking-in",
    "mask-up", "pop-scale",
)
CAPTION_MOTIONS = ("rise", "fade", "line-wipe", "typewriter", "words-rise", "mask-up")
TEXT_BEATS = ("punch", "nudge", "flash", "shake", "tracking")


def plan_path(folder: Path, override: str | None = None) -> Path:
    """Resolve an explicit plan, otherwise use the established diagrams.json."""
    return Path(override).resolve() if override else folder / PLAN_FILENAME


def model_root(project: Path) -> Path:
    return (project / MODEL_DIRNAME).resolve()


def model_files(folder: Path) -> list[Path]:
    """Every mesh file below one model folder, stable order."""
    return sorted(
        path for path in folder.rglob("*")
        if path.is_file() and path.suffix.lower() in MODEL_EXTENSIONS
    )


def available_models(project: Path) -> list[Path]:
    """One folder per model: the immediate children of inspirations/3d_models
    that hold at least one .glb/.gltf somewhere below them."""
    root = model_root(project)
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.iterdir()
        if path.is_dir() and not path.name.startswith(".") and model_files(path)
    )


def load_manifest(folder: Path) -> dict[str, Any]:
    """The model folder's manifest.json, or an empty dict when it is absent or broken."""
    path = folder / MODEL_MANIFEST
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def manifest_model(manifest: dict[str, Any]) -> dict[str, Any]:
    """The first model entry of a manifest, which is the one a frame shows."""
    models = manifest.get("models")
    if isinstance(models, list) and models and isinstance(models[0], dict):
        return models[0]
    return {}


def primary_model_file(folder: Path, manifest: dict[str, Any]) -> Path | None:
    """The mesh the manifest points at, matched by basename because manifests
    are written for a packed layout (``pack/models/x.glb``) that a project
    folder flattens.  Falls back to the first mesh in the folder."""
    files = model_files(folder)
    if not files:
        return None
    wanted = Path(str(manifest_model(manifest).get("file") or "")).name.lower()
    for path in files:
        if wanted and path.name.lower() == wanted:
            return path
    return files[0]


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def resolve_model(project: Path, value: object = None) -> Path | None:
    """Resolve a frame's ``model`` to one folder below inspirations/3d_models.

    Accepts the folder name (``rocket``), a path into it (``rocket/manifest.json``,
    ``rocket/x.glb``), or - for plans written before models had folders - a bare
    mesh filename, which is looked up across every folder.  Anything outside
    the root resolves to None.
    """
    root = model_root(project)
    folders = available_models(project)
    if not value:
        return folders[0] if len(folders) == 1 else None
    candidate = Path(str(value).replace("\\", "/").strip().strip("/"))
    path = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    if _inside(path, root) and path != root:
        while path != root and not path.is_dir():
            path = path.parent
        # Only the first level below the root is a model folder; a deeper path
        # (``rocket/models``) climbs back to the folder that owns it.
        while path.parent != root and path != root:
            path = path.parent
        if path in folders:
            return path
    name = candidate.name.lower()
    if Path(name).suffix in MODEL_EXTENSIONS:
        for folder in folders:
            if any(file.name.lower() == name for file in model_files(folder)):
                return folder
    return None


def procedural_subject(frame: dict[str, Any]) -> str:
    """The English subject name of a frame built without a mesh, as a slug."""
    raw = str(frame.get("model") or frame.get("subject") or frame.get("title") or "").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")[:40]
    return slug or "subject"


def normalise_3d_frame(frame: dict[str, Any], project: Path) -> dict[str, Any] | None:
    """Return plan-ready 3D settings, or None when a model folder is named
    but none matches.

    With no model folder in the project at all, the frame becomes a
    *procedural* showcase: ``model`` is a subject name and ``model_brief``
    describes what to build from Three.js primitives.
    """
    named = frame.get("model") or frame.get("model_file")
    folder = resolve_model(project, named)
    lib_model = mlib.resolve(named) if folder is None else None
    if lib_model is None and str(named or "").strip().lower().startswith(mlib.PREFIX):
        return None    # a library ref that names nothing: the caller falls back to a card
    procedural = folder is None and lib_model is None and not available_models(project)
    if folder is None and lib_model is None and not procedural:
        return None
    root = model_root(project)
    manifest = load_manifest(folder) if folder else {}
    mesh = primary_model_file(folder, manifest) if folder else None
    if mesh is None and lib_model is None and not procedural:
        return None
    animation = str(frame.get("animation") or "auto").strip().lower()
    camera = str(frame.get("camera") or frame.get("camera_motion") or "hero").strip().lower()
    environment = str(frame.get("environment") or "sunset").strip().lower()
    physics_raw = frame.get("physics", True)
    physics: dict[str, Any]
    if isinstance(physics_raw, dict):
        physics = dict(physics_raw)
    else:
        physics = {"enabled": bool(physics_raw)}
    enabled = bool(physics.get("enabled", True))
    smoke = bool(physics.get("smoke", enabled))
    try:
        gravity = float(physics.get("gravity", -3.5))
    except (TypeError, ValueError):
        gravity = -3.5
    wind_raw = physics.get("wind", [0.45, 0.0, 0.15])
    wind = wind_raw if isinstance(wind_raw, list) else [0.45, 0.0, 0.15]
    wind = [float(value) if isinstance(value, (int, float)) else 0.0 for value in wind[:3]]
    wind += [0.0] * (3 - len(wind))
    try:
        model_scale = float(frame.get("model_scale", frame.get("modelScale", 1.0)))
    except (TypeError, ValueError):
        model_scale = 1.0

    if lib_model is not None:
        settings = {
            "model": lib_model.ref,
            "procedural": False,
            "library": True,
            "modelFolder": str(lib_model.pack_dir),
            "modelFile": lib_model.path.relative_to(lib_model.pack_dir).as_posix(),
            "modelPath": str(lib_model.path),
            "modelUrl": lib_model.path.as_uri(),
            "manifest": MODEL_MANIFEST if (lib_model.pack_dir / MODEL_MANIFEST).is_file() else None,
            "modelEntry": lib_model.entry,
        }
    elif procedural:
        settings = {
            "model": procedural_subject(frame),
            "procedural": True,
            "modelBrief": str(frame.get("model_brief") or frame.get("brief") or "").strip()[:600],
            "modelFolder": None,
            "modelFile": None,
            "modelPath": None,
            "modelUrl": None,
            "manifest": None,
        }
    else:
        manifest_path = folder / MODEL_MANIFEST
        settings = {
            "model": folder.relative_to(root).as_posix(),
            "procedural": False,
            "modelFolder": str(folder),
            "modelFile": mesh.relative_to(folder).as_posix(),
            "modelPath": str(mesh),
            "modelUrl": mesh.as_uri(),
            "manifest": MODEL_MANIFEST if manifest_path.is_file() else None,
        }
    settings.update({
        "animation": animation if animation in ANIMATIONS else "auto",
        "camera": camera if camera in CAMERAS else "hero",
        "environment": environment if environment in ENVIRONMENTS else "sunset",
        "modelScale": min(20.0, max(0.05, model_scale)),
        "physics": {
            "enabled": enabled,
            "smoke": smoke,
            "gravity": min(0.0, max(-20.0, gravity)),
            "wind": [min(5.0, max(-5.0, value)) for value in wind],
        },
    })
    animation_clip = str(frame.get("animation_clip") or frame.get("animationClip") or "").strip()[:120]
    if animation_clip:
        settings["animationClip"] = animation_clip
    material_mode = str(frame.get("material_mode") or "original").strip().lower()
    settings["materialMode"] = material_mode if material_mode in {"compatible", "original"} else "original"
    settings["assets"] = library_assets(frame, settings)
    return settings


def library_assets(frame: dict[str, Any], settings: dict[str, Any], limit: int = 5) -> list[str]:
    """Library asset ids for this frame: the ones the planner named in
    ``assets`` first, then the best matches for the subject and brief."""
    known = {entry["id"] for entry in alib.assets()}
    raw = frame.get("assets") or []
    named = [str(value).strip() for value in (raw if isinstance(raw, list) else [raw])]
    chosen = [value for value in dict.fromkeys(named) if value in known]
    text = " ".join(str(value) for value in (
        settings.get("model"), settings.get("modelBrief"), frame.get("model"),
        frame.get("model_brief"), frame.get("title"), frame.get("subtitle"),
    ) if value)
    for _, entry in alib.search(text.replace("-", " "), limit=limit):
        if entry["id"] not in chosen:
            chosen.append(entry["id"])
    return chosen[:limit]


# ---------------------------------------------------------------------------
# plan.md
# ---------------------------------------------------------------------------

def _fmt_bytes(value: object) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if number < 1024 or unit == "GB":
            return f"{number:.1f} {unit}" if unit != "B" else f"{int(number)} B"
        number /= 1024
    return "?"


def _fmt_int(value: object) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "?"


def _rel(target: Path, start: Path) -> str:
    """A forward-slash relative link from the plan's folder to a project file."""
    try:
        return Path(os.path.relpath(target, start)).as_posix()
    except ValueError:
        return target.as_uri()


def _phases(animation: str, seconds: float, clips: dict[str, float]) -> list[dict[str, Any]]:
    """The showcase timeline: named beats that together fill the frame.

    Boundaries are fractions of the frame so the same shape works for a 4s
    beat and a 20s one.  Each phase says what the model, the camera and the
    effects do, which is what the page author has to build.
    """
    def at(fraction: float) -> float:
        return round(seconds * fraction, 2)

    # Each clip lands in exactly one bucket, tested in this order.
    buckets: dict[str, list[str]] = {"long": [], "fire": [], "payload": [], "separation": [], "other": []}
    tests = (
        ("long", r"complete|full|entire|whole"),
        ("fire", r"fire|burn|thrust|ignit"),
        ("payload", r"panel|payload|fairing|solar|deploy"),
        ("separation", r"separat|jettison|stage|abort"),
    )
    for name in clips:
        for bucket, pattern in tests:
            if re.search(pattern, name, re.I):
                buckets[bucket].append(name)
                break
        else:
            buckets["other"].append(name)
    long_clips, fire_clips = buckets["long"], buckets["fire"]
    payload_clips, separation_clips, other_clips = buckets["payload"], buckets["separation"], buckets["other"]

    if animation == "launch":
        phases = [
            {"name": "Countdown", "start": 0.0, "end": at(0.10),
             "model": "at rest on the pad; a 0.2 Hz sway of ±0.15° sells the scale",
             "camera": "low, wide establishing shot; slow push-in from 1.35× to 1.2× the framing distance",
             "effects": "ambient only; vapour wisps (4-6 slow sprites) near the base",
             "clips": []},
            {"name": "Ignition", "start": at(0.10), "end": at(0.20),
             "model": "engine glow ramps 0 → 1 over the phase; 0.4 % vertical shake at 15 Hz",
             "camera": "hold the low angle; add 2 px handheld noise",
             "effects": "flame cone + point light on; ground-blast smoke burst (cannon-es bodies, "
                        "wind applied); bloom threshold drops so the flame blooms",
             "clips": fire_clips[:1]},
            {"name": "Liftoff", "start": at(0.20), "end": at(0.50),
             "model": "rise along +Y with smoothstep easing to about 1.2× model height; shake decays to 0",
             "camera": "tilt up and start tracking the model's centre; distance grows 10 %",
             "effects": "smoke trail follows the nozzle; ground smoke dissipates over 4 s",
             "clips": fire_clips[:1]},
            {"name": "Ascent & separations", "start": at(0.50), "end": at(0.85),
             "model": "continue climbing; play the separation clips one after another, evenly spaced across the phase, "
                      "in flight order (abort tower, boosters, core stage, adapters, upper stage)",
             "camera": "orbit 100-160° around the model while tracking; keep the horizon low",
             "effects": "thin exhaust trail; separated parts get their own cannon-es bodies and tumble away",
             "clips": separation_clips + fire_clips[1:] or other_clips},
            {"name": "Payload / high altitude", "start": at(0.85), "end": seconds,
             "model": "settle to a slow drift; payload / panel deployment clip if any",
             "camera": "pull back and rise to a three-quarter hero angle; slight slow zoom-out",
             "effects": "fade fog + darken sky toward space; star field fades in; final 0.6 s dip to black",
             "clips": payload_clips},
        ]
        if long_clips:
            fitted = seconds - phases[1]["start"]
            phases[3]["model"] += (
                f"; alternatively play `{long_clips[0]}` alone from Ignition to the end with "
                f"timeScale = {clips[long_clips[0]]:.2f} / {fitted:.2f} = {clips[long_clips[0]] / max(fitted, 0.01):.2f}"
            )
            if not separation_clips:
                phases[3]["clips"] = long_clips[:1]
        return phases
    if animation == "landing":
        return [
            {"name": "Approach", "start": 0.0, "end": at(0.35), "model": "descend from 1.1× height toward the pad, slight lateral drift corrected over time",
             "camera": "high wide shot tracking the model down", "effects": "retro flame + light, thin trail", "clips": fire_clips[:1]},
            {"name": "Flare", "start": at(0.35), "end": at(0.75), "model": "slow the descent (ease-out), legs/panels deploy clip if present",
             "camera": "descend with the model to a low angle", "effects": "dust kicked up by cannon-es smoke bodies, wind applied", "clips": separation_clips[:1]},
            {"name": "Touchdown", "start": at(0.75), "end": seconds, "model": "settle on the ground with a 2-frame compression bounce", "camera": "hold; slow push-in on the hero angle",
             "effects": "flame off, dust dissipates, bloom settles", "clips": []},
        ]
    if animation == "orbit":
        return [
            {"name": "Reveal", "start": 0.0, "end": at(0.15), "model": "fade in from black; scale 0.96 → 1", "camera": "hero angle, slow dolly-in", "effects": "rim light ramps up", "clips": other_clips[:1] or fire_clips[:1]},
            {"name": "Turntable", "start": at(0.15), "end": at(0.85), "model": "one full 360° around +Y with ease-in-out", "camera": "hold the hero angle, crane up 15 % of model height", "effects": "ground contact shadow, subtle reflections", "clips": list(clips)[:2]},
            {"name": "Settle", "start": at(0.85), "end": seconds, "model": "stop on the best three-quarter view", "camera": "slow push-in on the detail worth seeing", "effects": "vignette tightens, 0.5 s dip to black", "clips": []},
        ]
    if animation == "reveal":
        return [
            {"name": "Silhouette", "start": 0.0, "end": at(0.25), "model": "backlit only; materials unlit black", "camera": "wide, low, still", "effects": "fog thick, key light off", "clips": []},
            {"name": "Reveal", "start": at(0.25), "end": at(0.70), "model": "key light sweeps across (spotlight rotates 120°)", "camera": "dolly-in 30 % with a slight rise", "effects": "fog thins, bloom on highlights", "clips": list(clips)[:1]},
            {"name": "Hero", "start": at(0.70), "end": seconds, "model": "slow 20° yaw", "camera": "settle on the hero angle", "effects": "full lighting, vignette", "clips": list(clips)[1:2]},
        ]
    if animation == "flyby":
        return [
            {"name": "Enter", "start": 0.0, "end": at(0.30), "model": "cross from -0.6 × frame width toward centre", "camera": "static, model enters frame", "effects": "motion trail / exhaust", "clips": fire_clips[:1]},
            {"name": "Pass", "start": at(0.30), "end": at(0.70), "model": "hold speed; slight bank (roll 8°)", "camera": "pan with the model, keep it in the centre third", "effects": "camera shake 1 px on closest approach", "clips": list(clips)[:1]},
            {"name": "Exit", "start": at(0.70), "end": seconds, "model": "leave at +0.6 × frame width", "camera": "let it go, then hold the empty frame 0.4 s", "effects": "trail fades", "clips": []},
        ]
    if animation in {"embedded", "auto"} and clips:
        # Play the embedded clips back to back, each given a share of the
        # frame proportional to its own length, so nothing is skipped.
        total = sum(clips.values()) or 1.0
        phases = []
        cursor = 0.0
        for name, length in clips.items():
            share = seconds * length / total
            phases.append({
                "name": name, "start": round(cursor, 2), "end": round(cursor + share, 2),
                "model": f"play clip `{name}` ({length:.2f} s) with timeScale {length / max(share, 0.01):.2f} so it fits the slot",
                "camera": "slow orbit 25° per clip, tracking the model's bounds centre",
                "effects": "contact shadow, reflections", "clips": [name],
            })
            cursor += share
        return phases
    # idle, or auto with no embedded clips
    return [
        {"name": "Fade in", "start": 0.0, "end": at(0.15), "model": "fade from black, scale 0.97 → 1", "camera": "hero angle", "effects": "lights ramp", "clips": []},
        {"name": "Breathe", "start": at(0.15), "end": at(0.85), "model": "±1.5° yaw sine at 0.15 Hz, ±0.5 % bob", "camera": "slow drift: dolly-in 8 %, crane 5 %", "effects": "subtle reflections, particles/dust motes", "clips": list(clips)[:1]},
        {"name": "Hold", "start": at(0.85), "end": seconds, "model": "settle", "camera": "hold", "effects": "vignette, 0.5 s dip to black", "clips": []},
    ]


def _camera_notes(camera: str, size: list[float] | None) -> str:
    height = size[1] if size and len(size) >= 2 and size[1] else None
    hm = f"{height:.1f} m" if height else "H (model height)"
    presets = {
        "hero": f"three-quarter view: azimuth 35°, elevation 18°, distance 1.9 × max dimension; target at 0.47 × {hm}",
        "orbit": f"start azimuth -25°, sweep to +170° over the frame; elevation 22°; target at 0.5 × {hm}",
        "dolly": f"straight-on azimuth 30°; distance 2.3 × → 1.5 × max dimension over the frame; target at 0.45 × {hm}",
        "rise": f"azimuth 40°; elevation 6° → 40° over the frame (crane up); target at 0.4 × → 0.6 × {hm}",
        "low-angle": f"azimuth 32°; elevation 4-8° (camera height ≈ 0.12 × {hm}); fov 42° for drama; target at 0.42 × {hm}, rising with the model",
    }
    return presets.get(camera, presets["hero"])


def _environment_notes(environment: str) -> dict[str, str]:
    table = {
        "day": {"sky": "#74b9e9 gradient to #d9ecff at the horizon", "sun": "#fff4d6 at 4.5, position (7, 13, 5)",
                "hemi": "#a8d8ff / #334155 at 2.0", "fill": "#bcd4ff at 1.0 opposite the sun", "fog": "FogExp2 #9fc9ee 0.012", "exposure": "1.05"},
        "sunset": {"sky": "#24142f gradient to #ff8e4f at the horizon with a sun disc", "sun": "#ffac62 at 4.3, position (-7, 14, 8)",
                   "hemi": "#997fc4 / #1d1520 at 2.05", "fill": "#6b7fc8 at 1.15 from (9, 7, -8)", "fog": "FogExp2 #28152a 0.014", "exposure": "1.19"},
        "night": {"sky": "#030714 with a 2,000-point star field", "sun": "moon #aacbff at 2.2, position (-5, 12, -6)",
                  "hemi": "#253c72 / #0d1627 at 1.4", "fill": "pad floodlights: 2-4 SpotLights #fff2d0 aimed at the model", "fog": "FogExp2 #030714 0.022", "exposure": "1.3"},
        "studio": {"sky": "#15171d flat", "sun": "key #ffffff at 4.0, position (6, 10, 6)",
                   "hemi": "#aab4c9 / #282b34 at 1.6", "fill": "rim #dfe7ff at 2.0 behind the model", "fog": "none", "exposure": "1.1"},
    }
    return table.get(environment, table["sunset"])


def _seeded_pick(seed: str, options: tuple[str, ...], salt: str = "") -> str:
    """A stable choice per frame, so two plans of the same deck agree."""
    h = 2166136261
    for ch in f"{seed}:{salt}":
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return options[h % len(options)]


def text_motion(frame: dict[str, Any], phases: list[dict[str, Any]], seconds: float) -> dict[str, Any]:
    """How the overlay text moves with the scene: which GSAP treatment each
    field gets, when it lands, and a beat on every phase change. The planner
    may set title_animation / subtitle_animation / caption_animation on the
    frame; anything else is picked deterministically from the frame id."""
    frame_id = str(frame.get("id") or "3d")
    seconds = max(1.0, seconds)

    def pick(key: str, options: tuple[str, ...], salt: str) -> str:
        value = str(frame.get(key) or "").strip()
        return value if value in options else _seeded_pick(frame_id, options, salt)

    starts = [float(p["start"]) for p in phases] or [0.0]
    second = starts[1] if len(starts) > 1 else min(1.2, seconds * 0.3)
    last = starts[-1] if len(starts) > 1 else seconds * 0.6
    fields: dict[str, dict[str, Any]] = {}
    if str(frame.get("kicker") or "").strip():
        fields["kicker"] = {"animation": "tracking-in", "at": 0.15, "seconds": 0.6}
    if str(frame.get("title") or "").strip():
        fields["title"] = {"animation": pick("title_animation", TEXT_MOTIONS, "title"),
                           "at": 0.3, "seconds": 0.9}
    if str(frame.get("subtitle") or "").strip():
        fields["subtitle"] = {"animation": pick("subtitle_animation", TEXT_MOTIONS, "subtitle"),
                              "at": round(max(0.8, min(second, seconds - 1.2)), 2), "seconds": 0.8}
    if str(frame.get("caption") or "").strip():
        fields["caption"] = {"animation": pick("caption_animation", CAPTION_MOTIONS, "caption"),
                             "at": round(max(1.0, min(last, seconds - 1.0)), 2), "seconds": 0.7}
    beats = [
        {"at": round(start, 2), "phase": phase["name"],
         "effect": _seeded_pick(frame_id, TEXT_BEATS, f"beat{index}")}
        for index, (start, phase) in enumerate(zip(starts, phases)) if index > 0
    ]
    return {
        "fields": fields,
        "beats": beats,
        "exit": {"at": round(seconds - 0.5, 2), "animation": "fade"},
        "stagger": 0.05,
        "ease": "power3.out",
    }


def plan_markdown(frame: dict[str, Any], settings: dict[str, Any], *, project: Path,
                  plan_dir: Path, width: int, height: int, fps: int, aspect: str,
                  theme: str, language: str) -> str:
    """Everything a page author needs, written from the frame and the manifest."""
    frame_id = str(frame.get("id") or "3d")
    seconds = max(1.0, float(frame.get("seconds") or 4.0))
    procedural = bool(settings.get("procedural"))
    folder = Path(settings["modelFolder"]) if settings.get("modelFolder") else None
    mesh = Path(settings["modelPath"]) if settings.get("modelPath") else None
    manifest = load_manifest(folder) if folder else {}
    entry = settings.get("modelEntry") or manifest_model(manifest)
    clips: dict[str, float] = {}
    raw_seconds = entry.get("animation_seconds") if isinstance(entry.get("animation_seconds"), dict) else {}
    for name in entry.get("animations") or manifest.get("shared_animations") or []:
        try:
            clips[str(name)] = float(raw_seconds.get(name, 0.0))
        except (TypeError, ValueError):
            clips[str(name)] = 0.0
    size = entry.get("size_m") if isinstance(entry.get("size_m"), list) else None
    phases = _phases(settings["animation"], seconds, clips)
    motion = text_motion(frame, phases, seconds)
    env = _environment_notes(settings["environment"])
    physics = settings["physics"]
    render_dir = HERE / "render"
    modules_link = _rel(render_dir / "node_modules", plan_dir)
    folder_link = _rel(folder, plan_dir) if folder else ""
    mesh_link = _rel(mesh, plan_dir) if mesh else ""
    manifest_link = _rel(folder / MODEL_MANIFEST, plan_dir) if folder and settings.get("manifest") else None
    diagrams_link = _rel(project / DIAGRAMS_DIRNAME, plan_dir)
    ffmpeg_hint = ffmpeg_exe()
    page_url_path = f"{project.name}/{PLANS_DIRNAME}/{frame_id}/"
    total_frames = round(seconds * fps)

    lines: list[str] = []
    a = lines.append
    a(f"# 3D frame {frame_id} — {frame.get('title') or settings['model']}")
    a("")
    a(f"Generated by `make_3d_video.py` from `{PLAN_FILENAME}` on {datetime.now():%Y-%m-%d %H:%M}. "
      f"This folder (`{PLANS_DIRNAME}/{frame_id}/`) is where the Three.js page for this frame is built. "
      "Nothing is rendered automatically: build the page below, press **Record** in the browser, "
      f"then publish the download as `{DIAGRAMS_DIRNAME}/{frame_id}.mp4` so `make_video.py` cuts it into the episode.")
    a("")
    a("## 1. Frame")
    a("")
    a("| | |")
    a("|---|---|")
    a(f"| id | `{frame_id}` |")
    a("| type | `3d_models` |")
    a(f"| duration | **{seconds:.2f} s** — the recording must be exactly this long ({total_frames} frames @ {fps} fps) |")
    a(f"| canvas | **{width} × {height}** ({aspect}), {fps} fps, drawing buffer at exactly this size |")
    a(f"| theme | `{theme}` (match the deck's palette for overlay text) |")
    a(f"| language | `{language}` |")
    for key in ("kicker", "title", "subtitle", "caption"):
        value = str(frame.get(key) or "").strip()
        if value:
            a(f"| {key} | {value} |")
    narration = str(frame.get("narration") or "").strip()
    if narration:
        a(f"| narration | {narration} |")
    a("")
    a("## 2. Model")
    a("")
    if procedural:
        a(f"There is no model file for this frame (`{MODEL_DIRNAME.as_posix()}/` is empty). "
          f"Build the subject **procedurally in Three.js** - `BoxGeometry`, `CylinderGeometry`, `ConeGeometry`, "
          "`SphereGeometry`, `TorusGeometry`, `LatheGeometry`, `ExtrudeGeometry` from a `Shape`, `TubeGeometry` "
          "along a `CatmullRomCurve3` - grouped under one `THREE.Group` that plays the part of the loaded model.")
        a("")
        a(f"- subject: **{settings['model'].replace('-', ' ')}**")
        if settings.get("modelBrief"):
            a(f"- brief: {settings['modelBrief']}")
        a("- materials: `MeshStandardMaterial` / `MeshPhysicalMaterial` with 3-5 colours that match the deck theme; "
          "metalness/roughness per part; an emissive part where the subject has a light, screen or flame.")
        a("- name each part (`mesh.name`) so the timeline can move parts on their own (stages, doors, wheels, a lid).")
        a("- bevel or round edges where cheap (`RoundedBoxGeometry` from `three/addons/geometries/`, lathe profiles "
          "with a few extra points) so it reads as an object, not a pile of primitives; 5,000-60,000 triangles is plenty.")
        a("- after building, compute `Box3`, move the group so its footprint centre is at x=z=0 and `box.min.y` is at 0, "
          "then scale so the largest dimension is 10 scene units x `model_scale` - exactly what a loaded mesh would get.")
        a("- rigged: no; embedded clips: none - all motion comes from the timeline below "
          "(transforms of the group and of its named parts, camera, effects).")
    elif settings.get("library"):
        a(f"Use **only** this model from the user's model library (`{mlib.LIBRARY_DIR.name}/`). "
          "One `3d_models` frame shows one model. The library is read-only: load the mesh in place "
          "(the page is served from `ReelForge/`, so the link below works as a URL); never copy, "
          "edit or re-export it.")
        a("")
        a(f"- model: `{settings['model']}` in pack [`{mlib.LIBRARY_DIR.name}/{folder.name}/`]({folder_link})")
    else:
        a(f"Use **only** this model folder. One `3d_models` frame shows one model.")
        a("")
        a(f"- folder: [`{settings['model']}/`]({folder_link})")
    if not procedural:
        a(f"- mesh: [`{settings['modelFile']}`]({mesh_link}) — {_fmt_bytes(entry.get('bytes') or mesh.stat().st_size)}"
          + (f", {_fmt_int(entry.get('triangles'))} triangles, {_fmt_int(entry.get('vertices'))} vertices" if entry.get("triangles") else "")
          + (f", {entry.get('materials')} materials, {entry.get('textures')} textures" if entry.get("materials") is not None else ""))
        if manifest_link:
            a(f"- manifest: [`manifest.json`]({manifest_link}) — read it at runtime (`fetch`) for clip names and size instead of hard-coding them")
        else:
            a("- manifest: none in the folder; read clip names from `gltf.animations` after loading")
        if manifest.get("title"):
            a(f"- title: {manifest['title']}" + (f" ({manifest.get('kind')})" if manifest.get("kind") else ""))
        if manifest.get("license"):
            a(f"- licence: {manifest['license']}")
        if manifest.get("notes"):
            a(f"- notes: {manifest['notes']}")
        if size:
            a(f"- size (m): {size[0]:.1f} × {size[1]:.1f} × {size[2]:.1f} (W × H × D); unit scale {entry.get('unit_scale', manifest.get('unit_scale', 1.0))}")
        a(f"- sits on ground: {entry.get('sits_on_ground', 'unknown')}; centred on origin: {entry.get('centred_on_origin', 'unknown')}"
          " → after loading, compute `Box3`, move the root so its footprint centre is at x=z=0 and `box.min.y` is at 0, "
          "then scale so the largest dimension is 10 scene units × `model_scale`.")
        a(f"- rigged: {entry.get('rigged', False)}; bones: {entry.get('bones', 0)}")
    if clips:
        a("")
        a("Embedded animation clips (play with `THREE.AnimationMixer`):")
        a("")
        a("| clip | seconds | role in this frame |")
        a("|---|---|---|")
        used = {name: phase["name"] for phase in phases for name in phase.get("clips", [])}
        for name, length in clips.items():
            role = f"phase **{used[name]}**" if name in used else "available; not scheduled — use if it reads better"
            if re.search(r"loop", name, re.I):
                role += " (`LoopRepeat`)"
            else:
                role += " (`LoopOnce`, `clampWhenFinished = true`)"
            a(f"| `{name}` | {length:.2f} | {role} |")
    elif not procedural:
        a("")
        a("No embedded animation clips: all motion comes from the timeline below (transforms, camera, effects).")
    a("")
    library_section(a, settings, plan_dir=plan_dir)
    mesh_library_section(a, frame, settings, plan_dir=plan_dir)
    a("## 3. Shot brief (from diagrams.json)")
    a("")
    a("| setting | value | meaning |")
    a("|---|---|---|")
    a(f"| animation | `{settings['animation']}` | the showcase shape used for the timeline in §4 |")
    if settings.get("animationClip"):
        a(f"| animation_clip | `{settings['animationClip']}` | the embedded clip the planner asked for; give it the longest phase |")
    a(f"| camera | `{settings['camera']}` | {_camera_notes(settings['camera'], size)} |")
    a(f"| environment | `{settings['environment']}` | see §6 |")
    a(f"| model_scale | `{settings['modelScale']}` | multiplier on the 10-unit fit |")
    a(f"| physics | enabled `{physics['enabled']}`, smoke `{physics['smoke']}`, gravity `{physics['gravity']}`, wind `{physics['wind']}` | cannon-es world settings, §7 |")
    if procedural:
        a(f"| material_mode | `{settings['materialMode']}` | no effect on a procedural subject; author the materials (section 2) |")
    else:
        a(f"| material_mode | `{settings['materialMode']}` | `original` keeps every embedded texture (this runs on a real GPU in the browser); `compatible` swaps in compact PBR materials |")
    a("")
    a(f"## 4. Timeline — 0 → {seconds:.2f} s")
    a("")
    a("The page owns a single `time` value (seconds). Every visual state is a pure function of `time`, so scrubbing, "
      "playing and recording all go through the same `update(time)` — that is what makes the recording deterministic. "
      "Within the frame's length show every transition that flatters the model; the phases below are the minimum.")
    a("")
    a("| # | phase | from | to | model | camera | effects | clips |")
    a("|---|---|---|---|---|---|---|---|")
    for index, phase in enumerate(phases, start=1):
        clip_text = ", ".join(f"`{name}`" for name in phase.get("clips", [])) or "—"
        a(f"| {index} | **{phase['name']}** | {phase['start']:.2f} | {phase['end']:.2f} | {phase['model']} | {phase['camera']} | {phase['effects']} | {clip_text} |")
    a("")
    a("Transitions between phases: ease with `smoothstep` over the last 12 % of each phase; never cut the camera. "
      "Mark every phase start on the scrubber. The final 0.5 s should dip toward black so the cut to the next frame is clean.")
    a("")
    a("## 5. Camera")
    a("")
    a(f"- `PerspectiveCamera`, aspect {width}/{height}, fov {'42' if settings['camera'] == 'low-angle' else '34'}°, near 0.05, far 400.")
    a(f"- preset `{settings['camera']}`: {_camera_notes(settings['camera'], size)}.")
    a("- Key the position per phase (§4) and interpolate with `smoothstep`; always `lookAt` a target that tracks the model's bounds centre (plus lift for a launch).")
    a("- Add 1-2 px of low-frequency handheld noise (simplex or summed sines) to position, scaled up during ignition/impact beats and down to zero on the hold.")
    a("- `OrbitControls` (damped) for hand exploration, **disabled while playing or recording** so the take is repeatable; re-enable on pause.")
    a("- Keep the model inside the safe area: 8 % margin on all sides of the portrait canvas; leave the top 28 % and bottom 14 % clear for the overlay text.")
    a("")
    a("## 6. Rendering quality")
    a("")
    a("- `WebGLRenderer({ antialias: true, powerPreference: 'high-performance', preserveDrawingBuffer: false })`; `setPixelRatio(1)` and `setSize(" f"{width}, {height}, false)` so the buffer is the delivery size; CSS scales the canvas to fit the window.")
    a("- `outputColorSpace = SRGBColorSpace`, `toneMapping = ACESFilmicToneMapping`, `toneMappingExposure = " + env["exposure"] + "`.")
    a("- Shadows: `shadowMap.enabled`, `PCFSoftShadowMap`, sun `shadow.mapSize` 4096², shadow camera fitted to the model's bounds; ground `PlaneGeometry(200, 200)` with `MeshStandardMaterial` roughness 0.9 receiving shadows.")
    a("- Image-based lighting: `PMREMGenerator` + `RoomEnvironment` (from `three/addons/environments/RoomEnvironment.js`) as `scene.environment`, `envMapIntensity` 1.25 on every material.")
    a(f"- Lights for `{settings['environment']}`: sky {env['sky']}; sun {env['sun']}; hemisphere {env['hemi']}; fill {env['fill']}; fog {env['fog']}.")
    a("- Post-processing with `EffectComposer` (`three/addons/postprocessing/`): `RenderPass` → `UnrealBloomPass` (strength 0.55, radius 0.4, threshold 0.85 — drop the threshold to 0.6 during ignition/flame beats) → `OutputPass`. Optional `SMAAPass` if the GPU allows.")
    if procedural:
        a("- Materials: authored in code (section 2); set `castShadow`/`receiveShadow` on every mesh of the group.")
    else:
        a(f"- Materials: `material_mode = {settings['materialMode']}`. With `original`, keep the GLB's PBR maps and only set `castShadow`/`receiveShadow` on every mesh; with `compatible`, replace each material by a `MeshStandardMaterial` that keeps colour/emissive/roughness/metalness.")
    a("- Vignette: a full-canvas radial gradient drawn on the composite layer (§8) at 0 → 45 % opacity toward the corners.")
    a("")
    a("## 7. Physics and effects (cannon-es)")
    a("")
    a(f"- `CANNON.World({{ gravity: (0, {physics['gravity']}, 0) }})`, `allowSleep = true`, fixed step 1/60 with `world.fixedStep(1/60, dt, 3)`; a static `Plane` body at y=0 as the ground collider.")
    a(f"- Wind `{physics['wind']}` applied as a per-body force each step (`applyForce(wind × 0.08, body.position)`).")
    if physics["smoke"]:
        a("- Smoke: 120-180 sprite puffs (canvas radial-gradient texture) each bound to a small `Sphere` body (radius 0.15-0.4, mass 0.03-0.05, linearDamping 0.33); spawn them from the nozzle/contact point with an outward velocity; grow 20 %/s and fade opacity 0.55 → 0 over 6 s; recycle.")
    else:
        a("- Smoke disabled for this frame; keep dust motes (50 slow-drifting sprites) for depth.")
    if settings["animation"] in {"launch", "landing"}:
        a("- Flame: a `ConeGeometry` core with additive `MeshBasicMaterial` (#fff0a8) flickering in scale at ~24 Hz, a `PointLight` (#ff8b2c, intensity 5-8, distance 20) at the nozzle, and 2-3 layered translucent cones for the plume; all driven by a `thrust` value from the timeline.")
        a("- Separated stages: when a separation phase begins, detach the part's `Object3D` world transform, give it a `Box` body with the part's bounds and an initial impulse away from the axis, then copy body → mesh each step so it tumbles under gravity.")
    a("- Contact/impact beats trigger a 6-frame camera shake (amplitude 0.6 % of frame height).")
    a("- All physics is stepped from `update(time)` with `dt = time − previousTime`; on a seek backward, rebuild the world from scratch so the state stays a function of `time`.")
    a("")
    a("## 8. Page: layout, timeline view, record and download")
    a("")
    a("Files in this folder: `index.html`, `app.js`, `styles.css` (no build step; ES modules via an import map).")
    a("")
    a("```html")
    a('<script type="importmap">')
    a("{ \"imports\": {")
    a(f"  \"three\": \"{modules_link}/three/build/three.module.js\",")
    a(f"  \"three/addons/\": \"{modules_link}/three/examples/jsm/\",")
    a(f"  \"cannon-es\": \"{modules_link}/cannon-es/dist/cannon-es.js\",")
    a(f"  \"@assets/\": \"{_rel(alib.LIBRARY_DIR, plan_dir)}/\"")
    a("} }")
    a("</script>")
    a("```")
    a("")
    load_note = (
        "There is no mesh to load: `app.js` builds the subject from primitives (section 2)."
        if procedural else
        f"Load the mesh from `{folder_link}/{settings['modelFile']}` and the manifest from `{manifest_link or '(none)'}`."
    )
    a(f"Serve `ReelForge/` as the web root (`python -m http.server 8000` from `{HERE.name}/`) and open "
      f"`http://localhost:8000/{page_url_path}`. {load_note}")
    a("")
    a("**Composite layer (required for the recording).** `MediaRecorder` captures a canvas, not the DOM, so any overlay in HTML would be missing from the video. "
      f"Render Three.js into an offscreen WebGL canvas, then every frame draw it onto a visible 2D `<canvas>` of {width} × {height} with `drawImage`, "
      "followed by the kicker / title / subtitle / caption (Devanagari-capable font stack: `Noto Sans Devanagari, Nirmala UI, Segoe UI, sans-serif`), the vignette, "
      "and a thin progress bar along the bottom (`time / duration`) — the same furniture the other frames carry. Record **that** canvas.")
    a("")
    a("**Text overlay motion (GSAP).** The kicker / title / subtitle / caption are not painted once and left; "
      "they move with the scene, like the still frames of this deck do. Load GSAP from the same node_modules "
      f"(`{modules_link}/gsap/dist/gsap.min.js`, plus `ScrambleTextPlugin.min.js` when a field uses `scramble`) "
      "as classic scripts before `app.js`. Build ONE paused timeline, `textTl = gsap.timeline({ paused: true })`, "
      "that tweens plain proxy objects (never DOM nodes) - `{ opacity, y, scale, blur, tracking, progress, wipe }` "
      "per field, and per word / per character where the animation is a `words-*` / `chars-*` one (split the string "
      "yourself; there is no DOM for SplitText). `update(time)` calls `textTl.seek(time, false)` and then draws each "
      "field on the composite canvas from its proxy (`ctx.globalAlpha`, `translate`, `scale`, `filter: blur()`, "
      "letter-spacing via manual char advance, a clip rect for `wipe` / `mask-up`, `text.slice(0, n)` for "
      "`typewriter`, a seeded scramble for `scramble`). That keeps the text a pure function of `time`, so scrubbing "
      "and recording agree. Layout: kicker and title in the top 28 % safe band, caption in the bottom 14 % band, "
      "subtitle under the title; the same Devanagari-capable font stack; 6 % side margins.")
    a("")
    a("| field | animation | lands at | over | notes |")
    a("|---|---|---|---|---|")
    for name, spec in motion["fields"].items():
        staggered = spec["animation"].startswith(("words", "chars"))
        note = (f"words/chars staggered by {motion['stagger']:.2f} s, ease `{motion['ease']}`"
                if staggered else f"ease `{motion['ease']}`")
        a(f"| {name} | `{spec['animation']}` | {spec['at']:.2f} s | {spec['seconds']:.2f} s | {note} |")
    a("")
    if motion["beats"]:
        a("Beats on every phase change, so the text reacts to the scene and the move reads as one:")
        a("")
        a("| at | phase | effect on the title |")
        a("|---|---|---|")
        effect_notes = {
            "punch": "scale 1 → 1.06 → 1 over 0.25 s (`back.out(3)`)",
            "nudge": "y +6 px and back over 0.3 s",
            "flash": "opacity dip to 0.4 and back over 0.2 s",
            "shake": "x ±3 px, 4 cycles over 0.3 s (summed sines, no randomness)",
            "tracking": "letter-spacing +0.08 em and back over 0.35 s",
        }
        for beat in motion["beats"]:
            a(f"| {beat['at']:.2f} s | {beat['phase']} | `{beat['effect']}` - {effect_notes[beat['effect']]} |")
        a("")
    a(f"Exit: every field fades out from {motion['exit']['at']:.2f} s together with the dip to black, so the cut is clean. "
      "The animation names mean what they mean in `render/frame_motion.js` (TEXT section) - match its feel, not its DOM code. "
      "Keep the text inside the safe bands and never over the model's silhouette during the hold phase.")
    a("")
    a("**Timeline view.** A control dock under the canvas with:")
    a("")
    a("- ▶/⏸ play button; `<input type=range min=0 max=" f"{seconds:.2f} step=0.01>` scrubber; a timecode readout `mm:ss.ff`;")
    a("- phase markers on the scrubber at every phase start from §4, with the current phase name shown in a small HUD;")
    a("- seeking calls `update(time)` immediately (paused), so any moment can be inspected;")
    a("- a **● Record** button, and a **⬇ Download** button that appears when a take is ready.")
    a("")
    a("**Automatic recording.** Pressing Record (or opening the page with `?autorecord=1`, which waits for the model to "
      + ("be built" if procedural else "load") + " first):")
    a("")
    a(f"1. seek to 0, disable `OrbitControls`, hide the cursor over the canvas;")
    a(f"2. `const stream = composite.captureStream({fps});` then `new MediaRecorder(stream, {{ mimeType, videoBitsPerSecond: 16_000_000 }})` where `mimeType` is the first of "
      "`video/mp4;codecs=avc1.42E01E`, `video/mp4`, `video/webm;codecs=vp9`, `video/webm;codecs=vp8`, `video/webm` that `MediaRecorder.isTypeSupported` accepts "
      "(current Chrome/Edge produce MP4 directly; older builds fall back to WebM);")
    a(f"3. drive the timeline deterministically: on each `requestAnimationFrame`, advance `time` by the real elapsed delta, clamp to {seconds:.2f}, call `update(time)`; "
      f"stop the recorder exactly when `time >= {seconds:.2f}` (`recorder.stop()` after a final `update({seconds:.2f})`);")
    a(f"4. on `stop`, build a `Blob` from the chunks, create an object URL, set it on the Download link with filename `{frame_id}.mp4` or `{frame_id}.webm` to match the mime type, "
      "and click it automatically so the browser saves the take; keep the button visible for a second download;")
    a("5. show a red REC indicator with a countdown while recording; ignore scrubber input until it finishes.")
    a("")
    a("If the frame drops below the target rate on this machine, halve the shadow map and disable bloom rather than let the clip run short — the recording is realtime, so the timeline must keep up.")
    a("")
    a("## 9. Publish into the deck")
    a("")
    a(f"Save the downloaded take into this folder (`{PLANS_DIRNAME}/{frame_id}/`), then:")
    a("")
    a("```bash")
    a(f"python make_3d_video.py {project.name} --publish {frame_id}")
    a("```")
    a("")
    a(f"That transcodes the newest recording here to `{diagrams_link}/{frame_id}.mp4` (H.264, yuv420p, {width}×{height}, {fps} fps, exactly {seconds:.2f} s — padded with the last frame if the take stopped early) "
      f"and writes the poster `{frame_id}.png` beside it. Pass `--recording <file>` to choose a specific take. Then `python make_video.py {project.name}` cuts it in. "
      f"Until `{frame_id}.mp4` exists in `{DIAGRAMS_DIRNAME}/`, `make_video.py` simply skips this frame.")
    a("")
    a("Manual equivalent:")
    a("")
    a("```bash")
    a(f"\"{ffmpeg_hint}\" -y -i {frame_id}.webm -vf \"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},tpad=stop_mode=clone:stop_duration={seconds:.2f},format=yuv420p\" -t {seconds:.2f} -an -c:v libx264 -crf 18 -preset medium -movflags +faststart {diagrams_link}/{frame_id}.mp4")
    a("```")
    a("")
    a("## 10. Machine-readable spec")
    a("")
    a("```json")
    spec = {
        "id": frame_id,
        "seconds": round(seconds, 3),
        "fps": fps,
        "width": width,
        "height": height,
        "aspect": aspect,
        "theme": theme,
        "language": language,
        "copy": {key: str(frame.get(key) or "") for key in ("kicker", "title", "subtitle", "caption")},
        "text_motion": motion,
        "model": {
            "procedural": True,
            "subject": settings["model"],
            "brief": settings.get("modelBrief") or "",
            "clips": {},
        } if procedural else {
            "folder": settings["model"],
            "file": settings["modelFile"],
            "manifest": settings.get("manifest"),
            "size_m": size,
            "clips": clips,
        },
        "shot": {
            "animation": settings["animation"],
            "animation_clip": settings.get("animationClip"),
            "camera": settings["camera"],
            "environment": settings["environment"],
            "model_scale": settings["modelScale"],
            "material_mode": settings["materialMode"],
            "physics": physics,
        },
        "library": {"assets": settings.get("assets") or [], "contribute_to": "assets/"},
        "phases": phases,
        "recording": {
            "mime_preference": ["video/mp4;codecs=avc1.42E01E", "video/mp4", "video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"],
            "bits_per_second": 16_000_000,
            "download_name": f"{frame_id}.mp4",
        },
        "publish": {"target": f"{DIAGRAMS_DIRNAME}/{frame_id}.mp4", "poster": f"{DIAGRAMS_DIRNAME}/{frame_id}.png"},
    }
    a(json.dumps(spec, ensure_ascii=False, indent=2))
    a("```")
    a("")
    return "\n".join(lines)


def library_section(a, settings: dict[str, Any], *, plan_dir: Path) -> None:
    """Section 2b: what to reuse from generated-assets/3d and how to give back."""
    entries = [entry for entry in (alib.get(asset_id) for asset_id in settings.get("assets") or []) if entry]
    lib_link = _rel(alib.LIBRARY_DIR, plan_dir)
    a("")
    a("### 2b. Asset library - reuse first, then give back")
    a("")
    a(f"Shared, committed Three.js assets live in [`generated-assets/3d/`]({lib_link}/) "
      f"([manifest]({lib_link}/manifest.json); browse at `http://localhost:8000/generated-assets/3d/preview.html`). "
      "Every asset is an ES module whose `build(opts)` returns `{ object, parts, framed, anchors, materials, ...api }` "
      "with the base on y=0 at 40 units per metre, so pieces from different frames are in proportion.")
    a("")
    if entries:
        a("Matches for this frame - start from these instead of modelling again:")
        a("")
        a("| asset | kind | what it is | import | api / anchors |")
        a("|---|---|---|---|---|")
        for entry in entries:
            api = ", ".join([f"`{item}`" for item in entry.get("api") or []]
                            + [f"`anchors.{name}`" for name in entry.get("anchors") or []])
            uses = f" (built from {', '.join(entry['uses'])})" if entry.get("uses") else ""
            preview = f" [preview]({lib_link}/{entry['preview']})" if entry.get("preview") else ""
            a(f"| `{entry['id']}` | {entry['kind']} | {alib.clip(entry['description'], 140)}{uses}{preview} | "
              f"`import {{ build as build{_camel(entry['id'])} }} from '@assets/{entry['module']}'` | {api or '-'} |")
        a("")
        first = entries[0]
        name = f"build{_camel(first['id'])}"
        a("```js")
        a(f"import {{ {'build as ' + name} }} from '@assets/{first['module']}';")
        a("import { fitToUnits, collectMaterials } from '@assets/_lib/kit.js';")
        a(f"const lib = {name}({{ renderer }});   // every option: python asset_library.py show {first['id']}")
        a("subject.add(lib.object);            // then add further library props or new parts around it")
        a("fitToUnits(lib.object, 10 * SPEC.shot.modelScale, lib.framed);")
        a("```")
        a("")
        a("Recolour through `opts.materials` (a params object merges into the default, a Material replaces it) so the "
          "asset matches this deck's theme; drive the timeline through `parts` and the asset's own setters. "
          "Never edit a library module for one frame: pass options, or wrap it in a new asset.")
    else:
        a("No library asset matches this frame yet (`python asset_library.py search <words>` looks wider). "
          "Build the subject so the next frame does not have to.")
    a("")
    a("**Give back.** A subject, prop or effect built here that another story could use goes into "
      "`assets/<id>.js` in this folder, not inline in `app.js`:")
    a("")
    a("- `export const meta = {...}` as **strict JSON**: `id` (kebab-case, same as the file name), `name`, `kind` "
      "(`model` | `scene` | `effect`), `version`, `description`, `tags` (8-12 plain English words a planner would use), "
      "`size` [w, h, d] in library units, `parts`, `anchors`, `params` ({name: {default, doc}}), `api`, `uses` "
      "(library ids it imports), optional `files` (textures / .glb beside it to copy along);")
    a("- `export function build(opts = {})` with no page globals (`SPEC`, `renderer`, theme constants) - everything "
      "arrives in `opts`; helpers from `@assets/_lib/kit.js`; other assets via `@assets/models/<id>/<id>.js`;")
    a("- no words on textures (bars and glyphs instead) so the asset fits any language; the frame's timeline stays in `app.js`;")
    a("- a bigger set made of library pieces is a `scene` asset that imports them (see `scenes/desk-morning`).")
    a("")
    a("`--publish` harvests `assets/*.js` into the library (a changed asset needs a `version` bump) and records which "
      "library assets this frame imported; `python asset_library.py thumbs` renders their previews.")
    a("")


def mesh_library_section(a, frame: dict[str, Any], settings: dict[str, Any], *, plan_dir: Path,
                         limit: int = 5) -> None:
    """Section 2c: ready-made meshes from the user's library that could dress
    the set (ground, buildings, a character, a vehicle) around the subject."""
    text = " ".join(str(value) for value in (
        settings.get("model"), settings.get("modelBrief"), frame.get("model_brief"),
        frame.get("title"), frame.get("subtitle"), frame.get("caption"), frame.get("narration"),
    ) if value)
    main = str(settings.get("model") or "").removeprefix(mlib.PREFIX)
    matches = mlib.search(text.replace("-", " ").replace("_", " "), limit=limit, exclude={main})
    if not matches:
        return
    a(f"### 2c. User model library - ready-made meshes for the set")
    a("")
    a(f"Meshes from `{mlib.LIBRARY_DIR.name}/` (supplied by the user, read-only) that match this frame. "
      "Load one with `GLTFLoader` straight from its link when it makes the shot better - ground, a building, "
      "a vehicle, a character playing a clip - and fit it to the 10-unit scale beside the subject. "
      f"More: `python mesh_library.py search <words>`.")
    a("")
    a("| model | what it is | file | clips |")
    a("|---|---|---|---|")
    for _, model in matches:
        clips = ", ".join(f"`{c}`" for c in model.clips[:6]) or "-"
        a(f"| `{model.ref}` | {model.describe(110)} | [`{model.path.name}`]({_rel(model.path, plan_dir)}) | {clips} |")
    a("")


def _camel(asset_id: str) -> str:
    return "".join(part.capitalize() for part in asset_id.split("-"))


def write_3d_plans(frames: list[dict[str, Any]], project: Path, *, width: int, height: int,
                   fps: int = DEFAULT_FPS, aspect: str = "9:16", theme: str = "paper",
                   language: str = "hi", plans_root: Path | None = None,
                   verbose: bool = False) -> tuple[list[str], list[dict[str, str]]]:
    """Write ``3d_threejs/<id>/plan.md`` for every frame; return names and errors.

    Used by make_diagrams.py in place of rendering.  A frame whose model folder
    cannot be resolved is reported so the caller can fall back to a card.
    """
    plans_root = (plans_root or project / PLANS_DIRNAME).resolve()
    written: list[str] = []
    failures: list[dict[str, str]] = []
    for frame in frames:
        frame_id = str(frame.get("id") or "3d")
        settings = normalise_3d_frame(frame, project)
        if settings is None:
            failures.append({"id": frame_id, "error": f"No model folder below {MODEL_DIRNAME.as_posix()} "
                             f"or {mlib.LIBRARY_DIR.name}/ matches {frame.get('model')!r}."})
            continue
        plan_dir = plans_root / frame_id
        plan_dir.mkdir(parents=True, exist_ok=True)
        text = plan_markdown(
            frame, settings, project=project, plan_dir=plan_dir, width=width, height=height,
            fps=fps, aspect=aspect, theme=theme, language=language,
        )
        target = plan_dir / PLAN_MD
        target.write_text(text, encoding="utf-8")
        written.append(f"{PLANS_DIRNAME}/{frame_id}/{PLAN_MD}")
        where = f"{settings['model']} (procedural)" if settings.get("procedural") else f"{settings['model']}/{settings['modelFile']}"
        print(f"  {frame_id}  {where}  -> {target}")
        if verbose:
            print(f"     {settings['animation']} / {settings['camera']} / {settings['environment']}  {float(frame.get('seconds') or 4.0):.2f}s")
    return written, failures


# ---------------------------------------------------------------------------
# publish: recording -> diagrams/<id>.mp4 + <id>.png
# ---------------------------------------------------------------------------

def find_recording(plan_dir: Path, override: str | None = None) -> Path | None:
    """The take to publish: an explicit file, else the newest video in the folder."""
    if override:
        path = Path(override).resolve()
        return path if path.is_file() else None
    if not plan_dir.is_dir():
        return None
    takes = [
        path for path in plan_dir.iterdir()
        if path.is_file() and path.suffix.lower() in RECORDING_EXTENSIONS
    ]
    if not takes:
        return None
    return max(takes, key=lambda path: path.stat().st_mtime)


def publish_recording(ffmpeg: str, recording: Path, out_dir: Path, frame_id: str, *,
                      width: int, height: int, fps: int, seconds: float,
                      keep_audio: bool = False, verbose: bool = False) -> tuple[Path, Path]:
    """Transcode a browser take to the deck's clip + poster pair.

    A Three.js screen recording has nothing to say, so its audio is dropped and
    the deck's single narration track carries the whole video. `keep_audio` is
    for the one case where the take does have something to say - a person
    talking to a camera - and make_talking_head.py passes it.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    clip = out_dir / f"{frame_id}.mp4"
    poster = out_dir / f"{frame_id}.png"
    filters = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},"
        f"tpad=stop_mode=clone:stop_duration={seconds:.3f},format=yuv420p"
    )
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(recording),
        "-vf", filters, "-t", f"{seconds:.3f}",
    ]
    command += ["-c:a", "aac", "-b:a", "192k"] if keep_audio else ["-an"]
    command += [
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-movflags", "+faststart", str(clip),
    ]
    if verbose:
        print("  $ " + " ".join(command))
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if process.returncode:
        raise RuntimeError((process.stderr or "ffmpeg failed").strip()[-2000:])
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-sseof", "-0.2", "-i", str(clip), "-frames:v", "1", "-update", "1", str(poster),
    ]
    if verbose:
        print("  $ " + " ".join(command))
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if process.returncode or not poster.is_file():
        raise RuntimeError((process.stderr or "poster extraction failed").strip()[-2000:])
    return clip, poster


# ---------------------------------------------------------------------------
# legacy headless render (render/render_3d.mjs), kept for quick previews
# ---------------------------------------------------------------------------

def _run_name() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _render_manifest(node: str, manifest_path: Path, log_path: Path, *, verbose: bool) -> dict[str, Any]:
    command = [node, str(RENDER_SCRIPT), str(manifest_path)]
    if verbose:
        print("  $ " + " ".join(command))
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    log_path.write_text(
        "$ " + " ".join(command) + "\n\nSTDOUT\n" + (process.stdout or "")
        + "\nSTDERR\n" + (process.stderr or ""), encoding="utf-8"
    )
    result: dict[str, Any] = {}
    for line in (process.stdout or "").splitlines():
        if line.startswith("RESULT "):
            try:
                result = json.loads(line[7:])
            except json.JSONDecodeError:
                pass
        elif verbose and line.strip():
            print("  " + line)
    if process.returncode:
        details = (process.stderr or process.stdout or "renderer failed").strip()[-2000:]
        raise RuntimeError(details)
    if not result.get("written"):
        raise RuntimeError("Three.js renderer wrote no frames; see renderer.log.")
    return result


def encode_sequence(ffmpeg: str, frames_dir: Path, out: Path, *, fps: int,
                    seconds: float, verbose: bool) -> None:
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-framerate", str(fps),
        "-start_number", "1", "-i", str(frames_dir / "%06d.png"),
        "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-t", f"{seconds:.3f}", "-movflags", "+faststart", str(out),
    ]
    if verbose:
        print("  $ " + " ".join(command))
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if process.returncode:
        raise RuntimeError((process.stderr or "ffmpeg failed").strip()[-2000:])


def render_3d_frames(frames: list[dict[str, Any]], project: Path, out_dir: Path, *,
                     width: int, height: int, fps: int = DEFAULT_FPS,
                     scale: float = 1.0, browser: str | None = None,
                     debug_root: Path | None = None, verbose: bool = False) -> tuple[list[str], list[dict[str, str]]]:
    """Headless software-GPU preview of the shot; the browser recording is the
    delivery path, so this is only reached through ``--render``."""
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not on PATH. Install Node 18+ to render 3D frames.")
    if not RENDER_SCRIPT.is_file():
        raise SystemExit(f"Missing Three.js renderer: {RENDER_SCRIPT}")
    if not (HERE / "render" / "node_modules" / "three").is_dir():
        raise SystemExit("Three.js dependencies are missing. Run: cd render && npm install")
    ffmpeg = ffmpeg_exe()
    out_dir.mkdir(parents=True, exist_ok=True)
    debug_root = (debug_root or project / "3d_debug").resolve()
    debug_root.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    failures: list[dict[str, str]] = []

    for frame in frames:
        settings = normalise_3d_frame(frame, project)
        frame_id = str(frame.get("id") or "3d")
        if settings is None:
            failures.append({"id": frame_id, "error": f"No model folder below {MODEL_DIRNAME.as_posix()}."})
            continue
        seconds = max(1.0, float(frame.get("seconds") or 4.0))
        frame_count = max(2, round(seconds * fps))
        run_dir = debug_root / frame_id / _run_name()
        frames_dir = run_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=False)
        manifest = {
            "id": frame_id,
            "width": width,
            "height": height,
            "scale": min(2.0, max(1.0, scale)),
            "fps": fps,
            "frames": frame_count,
            "browser": browser,
            "debugDir": str(run_dir),
            "framesDir": str(frames_dir),
            "title": str(frame.get("title") or ""),
            "subtitle": str(frame.get("subtitle") or ""),
            "kicker": str(frame.get("kicker") or ""),
            "caption": str(frame.get("caption") or ""),
            **settings,
            # SwiftShader cannot carry the full texture graph of a large GLB.
            "materialMode": "compatible",
        }
        manifest_path = run_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        clip = out_dir / f"{frame_id}.mp4"
        try:
            _render_manifest(node, manifest_path, run_dir / "renderer.log", verbose=verbose)
            encode_sequence(ffmpeg, frames_dir, clip, fps=fps, seconds=seconds, verbose=verbose)
            poster = frames_dir / f"{frame_count:06d}.png"
            if not poster.is_file():
                poster = sorted(frames_dir.glob("*.png"))[-1]
            shutil.copyfile(poster, out_dir / f"{frame_id}.png")
            written.append(clip.name)
            print(f"  {clip.name}  ({frame_count} frames; debug: {run_dir})")
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            failures.append({"id": frame_id, "error": str(error)[:2000]})
            print(f"  {frame_id}  FAILED  {str(error)[:250]}", file=sys.stderr)
    return written, failures


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write Three.js build plans for diagrams.json 3d_models frames, and publish browser recordings into diagrams/.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("project", help="Project folder containing inspirations/3d_models/<model>/.")
    parser.add_argument("--plan", help="Default: <project>/diagrams.json.")
    parser.add_argument("--only", help="Comma-separated frame ids, e.g. 03,07.")
    parser.add_argument("--publish", metavar="ID", help="Transcode a recording from 3d_threejs/ID/ to diagrams/ID.mp4 (+ poster) instead of writing plans.")
    parser.add_argument("--recording", help="With --publish: the take to use. Default: newest video file in 3d_threejs/ID/.")
    parser.add_argument("--no-harvest", action="store_true", help="With --publish: do not copy 3d_threejs/ID/assets/*.js into generated-assets/3d.")
    parser.add_argument("--render", action="store_true", help="Legacy: headless software-GPU render via render/render_3d.mjs instead of a plan.")
    parser.add_argument("--model", help="Plan one model folder even when no diagrams.json exists (name below inspirations/3d_models).")
    parser.add_argument("--animation", choices=ANIMATIONS, default="auto")
    parser.add_argument("--camera", choices=CAMERAS, default="hero")
    parser.add_argument("--environment", choices=ENVIRONMENTS, default="sunset")
    parser.add_argument("--material-mode", choices=("original", "compatible"), default="original")
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument("--aspect", choices=sorted(common.ASPECTS), default=None)
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    parser.add_argument("--scale", type=float, default=1.0, help="With --render only.")
    parser.add_argument("--browser", help="With --render only: path to Chrome or Edge.")
    parser.add_argument("--out-dir", help="Default: <project>/diagrams.")
    parser.add_argument("--plans-dir", help=f"Default: <project>/{PLANS_DIRNAME}.")
    parser.add_argument("--debug-dir", help="With --render only. Default: <project>/3d_debug.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    args = build_parser().parse_args(argv)
    project = Path(args.project).resolve()
    if not project.is_dir():
        raise SystemExit(f"Not a project folder: {project}")
    _, brief = common.load_brief(project)
    if not 1 <= args.fps <= 60:
        raise SystemExit("--fps must be between 1 and 60.")
    plan_meta: dict[str, Any] = {}
    if args.model:
        frames = [{
            "id": "3d_01", "type": "3d_models", "model": args.model,
            "animation": args.animation, "camera": args.camera,
            "environment": args.environment, "physics": True, "seconds": args.seconds,
            "material_mode": args.material_mode,
        }]
        aspect = args.aspect or ("9:16" if not brief or brief.get("video_type") == "shorts" else "16:9")
    else:
        source = plan_path(project, args.plan)
        if not source.is_file():
            raise SystemExit(f"No drawing plan: {source}")
        payload = json.loads(source.read_text(encoding="utf-8"))
        plan_meta = payload.get("meta") or {}
        frames = [frame for frame in payload.get("frames", []) if frame.get("type") == "3d_models"]
        selected = {value.strip() for value in args.only.split(",") if value.strip()} if args.only else None
        if args.publish:
            selected = {args.publish.strip()}
        frames = [frame for frame in frames if not selected or str(frame.get("id")) in selected]
        if not frames:
            raise SystemExit("No matching 3d_models frames in the drawing plan.")
        aspect = args.aspect or str(plan_meta.get("aspect") or "9:16")
    width, height = common.ASPECTS[aspect]
    out_dir = Path(args.out_dir).resolve() if args.out_dir else project / DIAGRAMS_DIRNAME
    plans_dir = Path(args.plans_dir).resolve() if args.plans_dir else project / PLANS_DIRNAME
    theme = str(plan_meta.get("theme") or "paper")
    language = str(plan_meta.get("language") or brief.get("language") or "hi")
    print(f"project     {project}")
    print(f"models      {', '.join(path.name for path in available_models(project)) or 'none'}")
    print(f"library     {len(alib.assets())} assets in {alib.LIBRARY_DIR}")
    print(f"user models {len(mlib.models())} meshes in {mlib.LIBRARY_DIR}")
    print(f"shots       {len(frames)}")
    print(f"frame       {aspect}  {width}x{height} @ {args.fps} fps")
    print(f"plans       {plans_dir}")
    print(f"out         {out_dir}")

    if args.publish:
        frame = frames[0]
        frame_id = str(frame.get("id"))
        seconds = max(1.0, float(frame.get("seconds") or 4.0))
        recording = find_recording(plans_dir / frame_id, args.recording)
        if recording is None:
            raise SystemExit(
                f"No recording for frame {frame_id}. Save the browser download into "
                f"{plans_dir / frame_id} or pass --recording <file>."
            )
        ffmpeg = ffmpeg_exe()
        length = media_seconds(ffmpeg, recording)
        print(f"recording   {recording}" + (f"  ({length:.2f}s)" if length else ""))
        print(f"target      {out_dir / (frame_id + '.mp4')}  ({seconds:.2f}s)")
        if length and length < seconds - 0.5:
            print(f"            take is {seconds - length:.2f}s short; the last frame is held to fill", file=sys.stderr)
        if args.dry_run:
            return 0
        clip, poster = publish_recording(
            ffmpeg, recording, out_dir, frame_id, width=width, height=height,
            fps=args.fps, seconds=seconds, verbose=args.verbose,
        )
        print(f"\nwrote       {clip}\n            {poster}")
        if not args.no_harvest:
            # Reusable assets built for this frame go into generated-assets/3d
            # before the project folder is cleaned out.
            report = alib.harvest(project, [frame_id])
            if report["added"] or report["updated"]:
                print("            render previews: python asset_library.py thumbs")
        print(f"\nNext: python make_video.py {project.name}")
        return 0

    if args.dry_run:
        for frame in frames:
            resolved = normalise_3d_frame(frame, project)
            where = (
                "INVALID MODEL" if not resolved
                else f"{resolved['model']} (procedural)" if resolved.get("procedural")
                else f"{resolved['model']}/{resolved['modelFile']}"
            )
            print(f"  {frame.get('id')}  {where}  {frame.get('animation', 'auto')}  {float(frame.get('seconds') or 4.0):.2f}s")
        return 0

    if args.render:
        if not available_models(project):
            raise SystemExit("--render needs a mesh under inspirations/3d_models; procedural frames are built as pages from plan.md.")
        debug_dir = Path(args.debug_dir).resolve() if args.debug_dir else project / "3d_debug"
        written, failures = render_3d_frames(
            frames, project, out_dir, width=width, height=height, fps=args.fps,
            scale=args.scale, browser=args.browser, debug_root=debug_dir, verbose=args.verbose,
        )
        print(f"\n{len(written)}/{len(frames)} 3D clips written")
    else:
        written, failures = write_3d_plans(
            frames, project, width=width, height=height, fps=args.fps, aspect=aspect,
            theme=theme, language=language, plans_root=plans_dir, verbose=args.verbose,
        )
        print(f"\n{len(written)}/{len(frames)} plans written")
        if written:
            first = str(frames[0].get("id"))
            print(f"\nNext: build the page beside each plan.md, press Record, then\n"
                  f"      python make_3d_video.py {project.name} --publish {first}")
    if failures:
        for failure in failures:
            print(f"  {failure['id']}: {failure['error']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
