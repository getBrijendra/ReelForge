"""OpenCV preparation for ``inspired_by_images`` diagram frames.

The drawing plan deliberately keeps only portable, declarative instructions:
an image path relative to ``inspirations/images``, a list of transformations,
and an optional animation plan.  This module validates those instructions,
applies them with OpenCV, and gives the browser renderer compact PNG data URLs
to place in its normal themed layout.  The animation plan is consumed later by
``make_diagrams.py`` after that layout is rendered to a poster PNG.
"""

from __future__ import annotations

import base64
import hashlib
import math
import random
import re
from pathlib import Path
from typing import Any


IMAGE_DIRNAME = Path("inspirations") / "images"
IMAGE_SUFFIXES = {".avif", ".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
LAYOUTS = ("hero", "split", "collage")
# "auto" keeps the source's own proportions but lets the renderer grow the card
# towards the free space around it, cropping at most what "crop_limit" allows.
# "contain" refuses every crop; "cover" fills the card the layout hands it.
FITS = ("auto", "cover", "contain")
# How a card is placed on the stage once it has been sized.  These never touch
# the pixels: they rotate, tilt, lift and overlap the finished card, which is
# what makes a plain reference photo look composed rather than pasted.
PLACEMENT_STYLES = ("auto", "flat", "tilt", "polaroid", "stack", "fan", "depth")
CARD_FRAMES = ("card", "polaroid", "plain")
# These entrance treatments map to the stock ffmpeg transitions that can reveal
# a rendered image collage from the project background.  The camera moves work
# over the final composition, so they never resize an individual source out of
# proportion.
IMAGE_ENTRANCES = (
    "fade", "left-to-right-wipe", "right-to-left-wipe", "top-to-bottom-wipe",
    "bottom-to-top-wipe", "radial-reveal", "dissolve", "slide-left",
    "slide-right", "slide-up", "slide-down", "glitch-reveal", "particle-reveal",
)
IMAGE_MOTIONS = ("none", "zoom-in", "zoom-out", "pan-left", "pan-right")
TRANSFORM_TYPES = (
    "grayscale", "pencil_sketch", "sepia", "duotone", "color_grade",
    "brightness_contrast", "gamma", "blur", "sharpen", "emboss",
    "edges", "threshold", "adaptive_threshold", "morphology",
    "equalize_hist", "clahe", "frequency_filter", "blend_color",
    "rotate", "flip", "zoom", "crop", "perspective", "pixelate",
    "vignette", "posterize",
)


class InspiredImageError(ValueError):
    """A plan asks for an image source or transformation that cannot be used."""


def image_root(project: Path) -> Path:
    """The one project-owned directory an inspired frame may read from."""
    return project / IMAGE_DIRNAME


def _inside(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def available_images(project: Path) -> list[Path]:
    """Return usable reference images below the project's approved root."""
    root = image_root(project)
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES and _inside(path, root)
    )


def resolve_image(project: Path, reference: object) -> Path:
    """Resolve a plan path without ever letting it escape inspirations/images."""
    if not isinstance(reference, str) or not reference.strip():
        raise InspiredImageError('An inspired image needs a non-empty "file" path.')
    root = image_root(project)
    candidate = (root / reference.replace("\\", "/")).resolve()
    if not _inside(candidate, root):
        raise InspiredImageError(f'Image path must stay below {IMAGE_DIRNAME.as_posix()}.')
    if candidate.suffix.lower() not in IMAGE_SUFFIXES:
        raise InspiredImageError(f"Unsupported image type: {candidate.suffix or '(none)'}.")
    if not candidate.is_file():
        raise InspiredImageError(f"Image does not exist: {reference}.")
    return candidate


def image_vocabulary(project: Path) -> str:
    """Give the planner exact legal image names, just as 3D frames receive models."""
    root = image_root(project)
    images = available_images(project)
    if not images:
        return (
            "There are no usable image references in inspirations/images for this project. "
            "Do not return an inspired_by_images frame."
        )
    paths = "\n".join(f"  - {path.relative_to(root).as_posix()}" for path in images)
    return (
        "Image references available for type inspired_by_images "
        "(use a path exactly as written):\n" + paths
    )


def _number(value: object, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return min(high, max(low, number)) if math.isfinite(number) else default


def _integer(value: object, default: int, low: int, high: int) -> int:
    return round(_number(value, default, low, high))


def _odd(value: object, default: int, low: int = 3, high: int = 99) -> int:
    number = _integer(value, default, low, high)
    return number if number % 2 else min(high, number + 1)


def _bool(value: object, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _colour_name(value: object, fallback: str = "primary") -> str:
    value = str(value or fallback).strip().lower()
    return value if value in {"primary", "accent", "ink", "muted", "surface", "bg"} or re.fullmatch(
        r"#[0-9a-f]{3}(?:[0-9a-f]{3})?", value
    ) else fallback


def normalise_transform(raw: object) -> dict[str, Any] | None:
    """Clamp one OpenCV operation into a small, portable plan schema."""
    if isinstance(raw, str):
        raw = {"type": raw}
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("type") or raw.get("name") or "").strip().lower().replace("-", "_")
    aliases = {
        "grey": "grayscale", "gray": "grayscale", "black_and_white": "grayscale",
        "sketch": "pencil_sketch", "canny": "edges", "equalize": "equalize_hist",
        "brightness": "brightness_contrast", "contrast": "brightness_contrast",
        "frequency_denoise": "frequency_filter",
    }
    kind = aliases.get(kind, kind)
    if kind not in TRANSFORM_TYPES:
        return None
    out: dict[str, Any] = {"type": kind}

    if kind == "pencil_sketch":
        out["blur"] = _odd(raw.get("blur"), 21, 3, 99)
        out["strength"] = _number(raw.get("strength"), 0.85, 0.1, 2.0)
    elif kind in ("duotone", "blend_color"):
        out["color"] = _colour_name(raw.get("color"), "accent")
        if kind == "duotone":
            out["shadow"] = _colour_name(raw.get("shadow"), "bg")
            out["highlight"] = _colour_name(raw.get("highlight"), "accent")
        out["intensity"] = _number(raw.get("intensity"), 0.45, 0.0, 1.0)
    elif kind == "color_grade":
        preset = str(raw.get("preset") or "theme").strip().lower().replace("-", "_")
        out["preset"] = preset if preset in {
            "theme", "warm", "cool", "teal_orange", "cinematic", "desaturate", "mono",
        } else "theme"
        out["color"] = _colour_name(raw.get("color"), "primary")
        out["intensity"] = _number(raw.get("intensity"), 0.35, 0.0, 1.0)
    elif kind == "brightness_contrast":
        out["brightness"] = _number(raw.get("brightness"), 0.0, -120.0, 120.0)
        out["contrast"] = _number(raw.get("contrast"), 1.12, 0.2, 3.0)
    elif kind == "gamma":
        out["value"] = _number(raw.get("value", raw.get("gamma")), 1.0, 0.2, 3.0)
    elif kind == "blur":
        out["method"] = str(raw.get("method") or "gaussian").strip().lower()
        if out["method"] not in {"gaussian", "median", "box"}:
            out["method"] = "gaussian"
        out["kernel"] = _odd(raw.get("kernel"), 7, 3, 99)
    elif kind == "sharpen":
        out["amount"] = _number(raw.get("amount"), 1.1, 0.0, 4.0)
        out["radius"] = _odd(raw.get("radius"), 5, 3, 49)
    elif kind == "edges":
        out["method"] = str(raw.get("method") or "canny").strip().lower()
        if out["method"] not in {"canny", "sobel", "laplacian"}:
            out["method"] = "canny"
        out["threshold1"] = _integer(raw.get("threshold1"), 70, 0, 255)
        out["threshold2"] = _integer(raw.get("threshold2"), 150, 0, 255)
        out["invert"] = _bool(raw.get("invert"), False)
    elif kind in ("threshold", "adaptive_threshold"):
        out["invert"] = _bool(raw.get("invert"), False)
        if kind == "threshold":
            out["value"] = _integer(raw.get("value"), 140, 0, 255)
        else:
            out["block_size"] = _odd(raw.get("block_size"), 21, 3, 99)
            out["c"] = _integer(raw.get("c"), 5, -50, 50)
    elif kind == "morphology":
        operation = str(raw.get("operation") or "open").strip().lower()
        out["operation"] = operation if operation in {"open", "close", "erode", "dilate", "gradient"} else "open"
        out["kernel"] = _odd(raw.get("kernel"), 3, 1, 31)
        out["iterations"] = _integer(raw.get("iterations"), 1, 1, 8)
    elif kind == "clahe":
        out["clip_limit"] = _number(raw.get("clip_limit"), 2.0, 0.1, 12.0)
        out["grid"] = _integer(raw.get("grid"), 8, 2, 32)
    elif kind == "frequency_filter":
        mode = str(raw.get("mode") or "lowpass").strip().lower()
        out["mode"] = mode if mode in {"lowpass", "highpass"} else "lowpass"
        out["radius"] = _number(raw.get("radius"), 0.13, 0.02, 0.9)
    elif kind == "rotate":
        out["angle"] = _number(raw.get("angle"), 0.0, -180.0, 180.0)
        out["scale"] = _number(raw.get("scale"), 1.0, 0.2, 2.5)
        out["expand"] = _bool(raw.get("expand"), True)
    elif kind == "flip":
        direction = str(raw.get("direction") or "horizontal").strip().lower()
        out["direction"] = direction if direction in {"horizontal", "vertical", "both"} else "horizontal"
    elif kind == "zoom":
        out["scale"] = _number(raw.get("scale"), 1.1, 0.25, 3.0)
    elif kind == "crop":
        out.update({axis: _number(raw.get(axis), default, 0.0, 1.0) for axis, default in (
            ("x", 0.0), ("y", 0.0), ("w", 1.0), ("h", 1.0),
        )})
        # Keep a one-pixel-wide source region possible after rounding instead
        # of allowing x/y=1 to slice an empty OpenCV image.
        out["x"] = min(out["x"], 0.99)
        out["y"] = min(out["y"], 0.99)
        out["w"] = min(out["w"], 1.0 - out["x"])
        out["h"] = min(out["h"], 1.0 - out["y"])
    elif kind == "perspective":
        points = raw.get("points")
        if not isinstance(points, list) or len(points) != 4:
            return None
        normalised = []
        for point in points:
            if not isinstance(point, list) or len(point) != 2:
                return None
            normalised.append([_number(point[0], 0.5, 0.0, 1.0), _number(point[1], 0.5, 0.0, 1.0)])
        out["points"] = normalised
    elif kind == "pixelate":
        out["size"] = _integer(raw.get("size"), 14, 2, 120)
    elif kind == "vignette":
        out["strength"] = _number(raw.get("strength"), 0.35, 0.0, 1.0)
    elif kind == "posterize":
        out["levels"] = _integer(raw.get("levels"), 5, 2, 32)
    return out


def normalise_image_spec(raw: object, project: Path) -> dict[str, Any] | None:
    """Validate one source image and its declarative OpenCV pipeline."""
    if isinstance(raw, str):
        raw = {"file": raw}
    if not isinstance(raw, dict):
        return None
    reference = raw.get("file") or raw.get("image") or raw.get("source")
    try:
        path = resolve_image(project, reference)
    except InspiredImageError:
        return None
    root = image_root(project)
    transforms = raw.get("transformations", raw.get("transforms", []))
    if not isinstance(transforms, list):
        transforms = [transforms]
    cleaned = [item for item in (normalise_transform(value) for value in transforms) if item]
    # Every planned image has an intentional look, even when a hand-edited plan
    # omitted its transform list. This is particularly useful on dark themes.
    if not cleaned:
        cleaned = [{"type": "color_grade", "preset": "theme", "color": "primary", "intensity": 0.28}]
    # The image frame is a composition, not a crop tool.  A card is sized from
    # the source's own proportions, so nothing is ever stretched; "auto" only
    # lets it grow into nearby free space, trimming at most crop_limit of the
    # shorter side rather than leaving a letterboxed band around a small photo.
    fit = str(raw.get("fit") or "auto").strip().lower()
    position = str(raw.get("position") or raw.get("object_position") or "center").strip().lower()
    allowed_positions = {"center", "top", "bottom", "left", "right", "left top", "right top", "left bottom", "right bottom"}
    return {
        "file": path.relative_to(root.resolve()).as_posix(),
        "transformations": cleaned[:8],
        "fit": fit if fit in FITS else "auto",
        "crop_limit": _number(raw.get("crop_limit"), 0.0, 0.0, 0.45),
        "position": position if position in allowed_positions else "center",
        "placement": normalise_placement(raw.get("placement")),
    }


def normalise_placement(raw: object) -> dict[str, Any] | None:
    """Validate one card's placement transform, or None to let the style pick."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        raw = {"rotate": raw}
    if isinstance(raw, str):
        # A bare string names the card's treatment. A style name belongs to the
        # frame, so leave it to placement_style rather than silently flattening
        # this card to no rotation at all.
        value = raw.strip().lower()
        if value not in CARD_FRAMES:
            return None
        raw = {"frame": value}
    if not isinstance(raw, dict):
        return None
    frame = str(raw.get("frame") or "card").strip().lower()
    return {
        # A card reads as deliberately placed up to about a dozen degrees; past
        # that it reads as a mistake, so the plan cannot ask for more.
        "rotate": _number(raw.get("rotate", raw.get("angle")), 0.0, -14.0, 14.0),
        # A y-axis turn under perspective: the card leans into the frame.
        "tilt": _number(raw.get("tilt", raw.get("rotate_y")), 0.0, -32.0, 32.0),
        "scale": _number(raw.get("scale"), 1.0, 0.55, 1.35),
        "shift_x": _number(raw.get("shift_x", raw.get("x")), 0.0, -30.0, 30.0),
        "shift_y": _number(raw.get("shift_y", raw.get("y")), 0.0, -30.0, 30.0),
        "lift": _number(raw.get("lift"), 1.0, 0.0, 2.0),
        "frame": frame if frame in CARD_FRAMES else "card",
    }


def _placement(rotate: float = 0.0, tilt: float = 0.0, scale: float = 1.0,
               shift_x: float = 0.0, shift_y: float = 0.0, lift: float = 1.0,
               frame: str = "card") -> dict[str, Any]:
    return {
        "rotate": round(rotate, 2), "tilt": round(tilt, 2), "scale": round(scale, 3),
        "shift_x": round(shift_x, 2), "shift_y": round(shift_y, 2),
        "lift": round(lift, 2), "frame": frame,
    }


def placement_plan(style: str, layout: str, count: int, seed: str,
                   supplied: list[dict[str, Any] | None]) -> list[dict[str, Any]]:
    """Give every card a deliberate resting position on the stage.

    The result is written into diagrams.json, so a frame looks the same on
    every re-render and stays hand-editable.  Any placement the plan supplied
    itself is kept exactly as written; only the gaps are filled.
    """
    rng = random.Random(hashlib.sha256(f"{seed}|{style}|{layout}|{count}".encode()).hexdigest())
    if style == "auto":
        style = (
            rng.choice(("tilt", "depth", "flat")) if layout == "hero"
            else rng.choice(("tilt", "polaroid", "depth")) if layout == "split"
            else rng.choice(("polaroid", "stack", "fan"))
        )
    # A single sign per frame keeps the whole composition leaning one way
    # instead of each card fighting the next.
    lean = rng.choice((-1.0, 1.0))
    plan: list[dict[str, Any]] = []
    for index in range(count):
        # Alternating directions read as a considered spread; the jitter stops
        # three cards from looking mechanically identical.
        side = lean if index % 2 == 0 else -lean
        jitter = rng.uniform(0.75, 1.3)
        if style == "flat":
            spot = _placement()
        elif style == "tilt":
            spot = _placement(rotate=side * 2.6 * jitter, scale=1.0, lift=1.0)
        elif style == "polaroid":
            spot = _placement(
                rotate=side * 5.0 * jitter, shift_x=side * rng.uniform(0.0, 2.4),
                shift_y=rng.uniform(-2.2, 2.2), frame="polaroid",
            )
        elif style == "stack":
            # A loose pile: later cards sit slightly proud of the earlier ones.
            spot = _placement(
                rotate=side * rng.uniform(5.0, 9.5), shift_x=side * rng.uniform(1.5, 5.0),
                shift_y=rng.uniform(-4.0, 4.0), scale=1.0 + 0.03 * index, lift=1.0 + 0.25 * index,
            )
        elif style == "fan":
            # An even arc across the stage, hinged on the middle card.
            middle = (count - 1) / 2 or 1
            offset = (index - (count - 1) / 2) / middle
            spot = _placement(
                rotate=lean * offset * 8.5, shift_y=abs(offset) * 3.4 - 1.7,
                shift_x=offset * 1.8, lift=1.0 + 0.2 * (1 - abs(offset)),
            )
        else:  # depth
            spot = _placement(
                rotate=side * 1.4 * jitter, tilt=side * rng.uniform(9.0, 17.0),
                scale=1.0, lift=1.25,
            )
        given = supplied[index] if index < len(supplied) else None
        plan.append(given or spot)
    return plan


def normalise_animation(raw: object) -> dict[str, Any] | None:
    """Validate an optional animated entrance and a subtle camera move.

    A string is a convenient shorthand for an entrance.  Object form is more
    expressive and is what the planner writes, for example::

        {"entrance": "radial-reveal", "motion": "zoom-in", "seconds": 0.8}

    The timing only governs the entrance; the camera move lasts the whole
    frame.  Invalid optional values are deliberately ignored rather than
    risking a failed render for an otherwise usable reference image.
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = {"entrance": raw}
    if not isinstance(raw, dict):
        return None
    aliases = {
        "fade_in": "fade", "fade-in": "fade", "dissolve_in": "dissolve",
        "left_to_right_wipe": "left-to-right-wipe",
        "right_to_left_wipe": "right-to-left-wipe",
        "top_to_bottom_wipe": "top-to-bottom-wipe",
        "bottom_to_top_wipe": "bottom-to-top-wipe",
        "radial": "radial-reveal", "reveal": "radial-reveal",
        "radial_reveal": "radial-reveal",
        "slide_left": "slide-left", "slide_right": "slide-right",
        "slide_up": "slide-up", "slide_down": "slide-down",
        "glitch": "glitch-reveal", "glitch_reveal": "glitch-reveal",
        "particle": "particle-reveal", "particle_reveal": "particle-reveal",
    }
    entrance = str(raw.get("entrance") or raw.get("type") or "fade").strip().lower()
    entrance = aliases.get(entrance.replace(" ", "_").replace("-", "_"), entrance)
    # The aliases above are stored using the public hyphenated names.  A direct
    # public value should survive untouched; an unknown value falls back to a
    # quiet, universally suitable dissolve.
    if entrance not in IMAGE_ENTRANCES:
        entrance = "fade"
    motion = str(raw.get("motion") or "none").strip().lower().replace("_", "-")
    if motion not in IMAGE_MOTIONS:
        motion = "none"
    seconds = _number(raw.get("seconds", raw.get("duration")), 0.7, 0.15, 2.0)
    return {"entrance": entrance, "motion": motion, "seconds": seconds}


def normalise_frame_config(frame: dict[str, Any], project: Path) -> dict[str, Any] | None:
    """Return safe inspired-frame settings, or None when nothing can be drawn."""
    sources = frame.get("images", frame.get("image", frame.get("source")))
    if not isinstance(sources, list):
        sources = [sources]
    images = [item for item in (normalise_image_spec(value, project) for value in sources) if item]
    if not images:
        return None
    layout = str(frame.get("layout") or "").strip().lower()
    if layout not in LAYOUTS:
        layout = "hero" if len(images) == 1 else "split" if len(images) == 2 else "collage"
    images = images[:3]
    style = str(frame.get("placement_style") or frame.get("placement") or "auto").strip().lower()
    if style not in PLACEMENT_STYLES:
        style = "auto"
    spots = placement_plan(
        style, layout, len(images), str(frame.get("id") or frame.get("title") or "frame"),
        [image.get("placement") for image in images],
    )
    for image, spot in zip(images, spots):
        image["placement"] = spot
    config: dict[str, Any] = {"layout": layout, "placement_style": style, "images": images}
    animation = normalise_animation(frame.get("animation", frame.get("image_animation")))
    # Image-led beats should move.  A restrained default makes a hand-edited
    # frame animate safely while planned frames can still choose a more
    # expressive wipe, reveal, or pan that suits their narration.
    config["animation"] = animation or {
        "entrance": "fade", "motion": "zoom-in", "seconds": 0.7,
    }
    return config


def _opencv() -> tuple[Any, Any]:
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except ModuleNotFoundError as error:
        raise InspiredImageError(
            "OpenCV is required for inspired_by_images frames. Install dependencies with "
            ".venv\\Scripts\\python.exe -m pip install -r requirements.txt."
        ) from error
    return cv2, np


def _read_bgra(path: Path, cv2: Any, np: Any) -> Any:
    # imdecode keeps Windows paths with non-ASCII characters working too.
    encoded = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_UNCHANGED)
    if image is None or image.size == 0:
        raise InspiredImageError(f"OpenCV could not read {path.name}.")
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGRA)
    if image.shape[2] == 3:
        return cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    if image.shape[2] == 4:
        return image
    raise InspiredImageError(f"Unsupported pixel format in {path.name}.")


def _resize_limit(image: Any, maximum: int, cv2: Any) -> Any:
    height, width = image.shape[:2]
    longest = max(width, height)
    if longest <= maximum:
        return image
    scale = maximum / longest
    return cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)


def _parts(image: Any) -> tuple[Any, Any]:
    return image[:, :, :3], image[:, :, 3]


def _join(bgr: Any, alpha: Any, np: Any) -> Any:
    return np.dstack((bgr, alpha))


def _hex_bgr(value: str, theme: dict[str, Any], cv2: Any) -> tuple[int, int, int]:
    text = str(theme.get(value) or value or theme.get("primary") or "#7766ff")
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        text = "7766ff"
    rgb = tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))
    return rgb[2], rgb[1], rgb[0]


def _gray_bgr(bgr: Any, cv2: Any) -> Any:
    return cv2.cvtColor(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)


def _rotate(image: Any, spec: dict[str, Any], cv2: Any, np: Any) -> Any:
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), spec["angle"], spec["scale"])
    if spec["expand"]:
        cosine, sine = abs(matrix[0, 0]), abs(matrix[0, 1])
        new_width = max(1, round(height * sine + width * cosine))
        new_height = max(1, round(height * cosine + width * sine))
        matrix[0, 2] += new_width / 2 - width / 2
        matrix[1, 2] += new_height / 2 - height / 2
    else:
        new_width, new_height = width, height
    return cv2.warpAffine(
        image, matrix, (new_width, new_height), flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0),
    )


def _zoom(image: Any, scale: float, cv2: Any, np: Any) -> Any:
    height, width = image.shape[:2]
    resized = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
    canvas = np.zeros_like(image)
    source_x = max(0, (resized.shape[1] - width) // 2)
    source_y = max(0, (resized.shape[0] - height) // 2)
    dest_x = max(0, (width - resized.shape[1]) // 2)
    dest_y = max(0, (height - resized.shape[0]) // 2)
    copy_width = min(width, resized.shape[1])
    copy_height = min(height, resized.shape[0])
    canvas[dest_y:dest_y + copy_height, dest_x:dest_x + copy_width] = resized[
        source_y:source_y + copy_height, source_x:source_x + copy_width
    ]
    return canvas


def _frequency_filter(bgr: Any, spec: dict[str, Any], cv2: Any, np: Any) -> Any:
    """An OpenCV DFT low/high pass filter; useful for dreaminess or texture."""
    height, width = bgr.shape[:2]
    radius = max(1, round(min(width, height) * spec["radius"]))
    yy, xx = np.ogrid[:height, :width]
    mask = ((xx - width // 2) ** 2 + (yy - height // 2) ** 2 <= radius ** 2).astype(np.float32)
    if spec["mode"] == "highpass":
        mask = 1.0 - mask
    mask = np.dstack((mask, mask))
    channels = []
    for channel in cv2.split(bgr):
        transformed = cv2.dft(np.float32(channel), flags=cv2.DFT_COMPLEX_OUTPUT)
        transformed = np.fft.fftshift(transformed, axes=(0, 1)) * mask
        restored = cv2.idft(np.fft.ifftshift(transformed, axes=(0, 1)), flags=cv2.DFT_SCALE | cv2.DFT_REAL_OUTPUT)
        channels.append(cv2.normalize(restored, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8))
    return cv2.merge(channels)


def apply_transformations(image: Any, transformations: list[dict[str, Any]], theme: dict[str, Any]) -> Any:
    """Apply the ordered plan using OpenCV's geometric, intensity and spatial tools."""
    cv2, np = _opencv()
    for spec in transformations:
        kind = spec["type"]
        bgr, alpha = _parts(image)
        if kind == "grayscale":
            image = _join(_gray_bgr(bgr, cv2), alpha, np)
        elif kind == "pencil_sketch":
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            inverse = 255 - gray
            blur = cv2.GaussianBlur(inverse, (spec["blur"], spec["blur"]), 0)
            sketch = cv2.divide(gray, 255 - blur, scale=256)
            if spec["strength"] != 1:
                sketch = cv2.convertScaleAbs(sketch, alpha=spec["strength"])
            image = _join(cv2.cvtColor(sketch, cv2.COLOR_GRAY2BGR), alpha, np)
        elif kind == "sepia":
            matrix = np.array([[0.131, 0.534, 0.272], [0.168, 0.686, 0.349], [0.189, 0.769, 0.393]])
            image = _join(cv2.transform(bgr, matrix).clip(0, 255).astype(np.uint8), alpha, np)
        elif kind == "duotone":
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)[:, :, None] / 255.0
            shadow = np.array(_hex_bgr(spec["shadow"], theme, cv2), dtype=np.float32)
            highlight = np.array(_hex_bgr(spec["highlight"], theme, cv2), dtype=np.float32)
            toned = shadow + (highlight - shadow) * gray
            if spec["intensity"] < 1:
                toned = bgr.astype(np.float32) * (1 - spec["intensity"]) + toned * spec["intensity"]
            image = _join(toned.clip(0, 255).astype(np.uint8), alpha, np)
        elif kind == "color_grade":
            preset, amount = spec["preset"], spec["intensity"]
            if preset == "theme":
                colour = np.full_like(bgr, _hex_bgr(spec["color"], theme, cv2))
                graded = cv2.addWeighted(bgr, 1 - amount, colour, amount, 0)
            elif preset == "warm":
                graded = cv2.addWeighted(bgr, 1, np.full_like(bgr, (0, 20, 48)), amount, 0)
            elif preset == "cool":
                graded = cv2.addWeighted(bgr, 1, np.full_like(bgr, (44, 18, 0)), amount, 0)
            elif preset in {"teal_orange", "cinematic"}:
                lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
                lab[:, :, 1] -= 16 * amount
                lab[:, :, 2] += 18 * amount
                graded = cv2.cvtColor(lab.clip(0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)
            else:
                hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
                hsv[:, :, 1] *= 1 - amount
                graded = cv2.cvtColor(hsv.clip(0, 255).astype(np.uint8), cv2.COLOR_HSV2BGR)
            image = _join(graded, alpha, np)
        elif kind == "brightness_contrast":
            image = _join(cv2.convertScaleAbs(bgr, alpha=spec["contrast"], beta=spec["brightness"]), alpha, np)
        elif kind == "gamma":
            table = np.array([((value / 255.0) ** (1 / spec["value"])) * 255 for value in range(256)]).astype(np.uint8)
            image = _join(cv2.LUT(bgr, table), alpha, np)
        elif kind == "blur":
            kernel = spec["kernel"]
            if spec["method"] == "median":
                filtered = cv2.medianBlur(bgr, kernel)
            elif spec["method"] == "box":
                filtered = cv2.blur(bgr, (kernel, kernel))
            else:
                filtered = cv2.GaussianBlur(bgr, (kernel, kernel), 0)
            image = _join(filtered, alpha, np)
        elif kind == "sharpen":
            softened = cv2.GaussianBlur(bgr, (spec["radius"], spec["radius"]), 0)
            image = _join(cv2.addWeighted(bgr, 1 + spec["amount"], softened, -spec["amount"], 0), alpha, np)
        elif kind == "emboss":
            kernel = np.array([[-2, -1, 0], [-1, 1, 1], [0, 1, 2]])
            embossed = cv2.filter2D(bgr, cv2.CV_16S, kernel)
            image = _join(cv2.convertScaleAbs(embossed, alpha=1, beta=128), alpha, np)
        elif kind == "edges":
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            if spec["method"] == "sobel":
                edge = cv2.convertScaleAbs(cv2.Sobel(gray, cv2.CV_16S, 1, 1))
            elif spec["method"] == "laplacian":
                edge = cv2.convertScaleAbs(cv2.Laplacian(gray, cv2.CV_16S))
            else:
                edge = cv2.Canny(gray, spec["threshold1"], max(spec["threshold1"] + 1, spec["threshold2"]))
            if spec["invert"]:
                edge = 255 - edge
            image = _join(cv2.cvtColor(edge, cv2.COLOR_GRAY2BGR), alpha, np)
        elif kind in {"threshold", "adaptive_threshold"}:
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            mode = cv2.THRESH_BINARY_INV if spec["invert"] else cv2.THRESH_BINARY
            if kind == "threshold":
                _, binary = cv2.threshold(gray, spec["value"], 255, mode)
            else:
                binary = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, mode, spec["block_size"], spec["c"])
            image = _join(cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR), alpha, np)
        elif kind == "morphology":
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (spec["kernel"], spec["kernel"]))
            operation = {
                "open": cv2.MORPH_OPEN, "close": cv2.MORPH_CLOSE, "gradient": cv2.MORPH_GRADIENT,
            }.get(spec["operation"])
            if spec["operation"] == "erode":
                result = cv2.erode(binary, kernel, iterations=spec["iterations"])
            elif spec["operation"] == "dilate":
                result = cv2.dilate(binary, kernel, iterations=spec["iterations"])
            else:
                result = cv2.morphologyEx(binary, operation, kernel, iterations=spec["iterations"])
            image = _join(cv2.cvtColor(result, cv2.COLOR_GRAY2BGR), alpha, np)
        elif kind == "equalize_hist":
            lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
            lab[:, :, 0] = cv2.equalizeHist(lab[:, :, 0])
            image = _join(cv2.cvtColor(lab, cv2.COLOR_LAB2BGR), alpha, np)
        elif kind == "clahe":
            lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
            clahe = cv2.createCLAHE(clipLimit=spec["clip_limit"], tileGridSize=(spec["grid"], spec["grid"]))
            lab[:, :, 0] = clahe.apply(lab[:, :, 0])
            image = _join(cv2.cvtColor(lab, cv2.COLOR_LAB2BGR), alpha, np)
        elif kind == "frequency_filter":
            image = _join(_frequency_filter(bgr, spec, cv2, np), alpha, np)
        elif kind == "blend_color":
            colour = np.full_like(bgr, _hex_bgr(spec["color"], theme, cv2))
            image = _join(cv2.addWeighted(bgr, 1 - spec["intensity"], colour, spec["intensity"], 0), alpha, np)
        elif kind == "rotate":
            image = _rotate(image, spec, cv2, np)
        elif kind == "flip":
            image = cv2.flip(image, {"horizontal": 1, "vertical": 0, "both": -1}[spec["direction"]])
        elif kind == "zoom":
            image = _zoom(image, spec["scale"], cv2, np)
        elif kind == "crop":
            height, width = image.shape[:2]
            x, y = round(spec["x"] * width), round(spec["y"] * height)
            w, h = max(1, round(spec["w"] * width)), max(1, round(spec["h"] * height))
            image = image[y:min(height, y + h), x:min(width, x + w)]
        elif kind == "perspective":
            height, width = image.shape[:2]
            source = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
            target = np.float32([[x * (width - 1), y * (height - 1)] for x, y in spec["points"]])
            image = cv2.warpPerspective(image, cv2.getPerspectiveTransform(source, target), (width, height), borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
        elif kind == "pixelate":
            height, width = image.shape[:2]
            small = cv2.resize(image, (max(1, width // spec["size"]), max(1, height // spec["size"])), interpolation=cv2.INTER_LINEAR)
            image = cv2.resize(small, (width, height), interpolation=cv2.INTER_NEAREST)
        elif kind == "vignette":
            height, width = image.shape[:2]
            kernel_x = cv2.getGaussianKernel(width, width * 0.55)
            kernel_y = cv2.getGaussianKernel(height, height * 0.55)
            mask = kernel_y * kernel_x.T
            mask = mask / mask.max()
            mask = (1 - spec["strength"]) + spec["strength"] * mask
            image = _join((bgr.astype(np.float32) * mask[:, :, None]).clip(0, 255).astype(np.uint8), alpha, np)
        elif kind == "posterize":
            step = 256 / spec["levels"]
            image = _join((np.floor(bgr / step) * step + step / 2).clip(0, 255).astype(np.uint8), alpha, np)
    return image


def prepare_image_data(spec: dict[str, Any], project: Path, theme: dict[str, Any], maximum: int = 1600) -> dict[str, Any]:
    """Read, transform and encode one source for a temporary render manifest.

    The transformed pixel size travels with the data URL: it is the renderer's
    only honest way to give the card the source's own proportions instead of
    dropping a letterboxed photo into a box that was never its shape.
    """
    cv2, np = _opencv()
    image = _resize_limit(_read_bgra(resolve_image(project, spec["file"]), cv2, np), maximum, cv2)
    image = apply_transformations(image, spec["transformations"], theme)
    height, width = image.shape[:2]
    ok, encoded = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        raise InspiredImageError(f"OpenCV could not encode {spec['file']}.")
    return {
        "data_url": "data:image/png;base64," + base64.b64encode(encoded.tobytes()).decode("ascii"),
        "width": int(width),
        "height": int(height),
        "ratio": round(max(0.05, width / max(1, height)), 5),
    }


def crop_limit(spec: dict[str, Any], layout: str) -> float:
    """How much of a source the renderer may trim to fill its card.

    A card always keeps the source's proportions unless doing so would leave a
    conspicuous empty band; then it is allowed to grow towards the slot's shape
    by this fraction of the shorter side.  "contain" opts out entirely.
    """
    fit = spec.get("fit", "auto")
    if fit == "contain":
        return 0.0
    if fit == "cover":
        return 0.45
    asked = float(spec.get("crop_limit") or 0.0)
    if asked > 0.0:
        return asked
    # A hero card owns the whole stage, so a modest trim buys a lot of size;
    # collage cards overlap already and should stay closer to the original.
    return {"hero": 0.24, "split": 0.18, "collage": 0.15}.get(layout, 0.2)


def prepare_frames_for_render(
    frames: list[dict[str, Any]], project: Path, theme: dict[str, Any], maximum: int = 1600,
) -> list[dict[str, str]]:
    """Attach ephemeral data URLs to inspired frames and report safely recoverable errors."""
    failures: list[dict[str, str]] = []
    for frame in frames:
        if frame.get("type") != "inspired_by_images":
            continue
        try:
            config = normalise_frame_config(frame, project)
            if not config:
                raise InspiredImageError("No usable image under inspirations/images.")
            frame["layout"] = config["layout"]
            frame["images"] = config["images"]
            frame["animation"] = config["animation"]
            frame["placement_style"] = config["placement_style"]
            frame["prepared_images"] = [
                {
                    **prepare_image_data(image, project, theme, maximum),
                    "fit": image["fit"], "position": image["position"],
                    "crop_limit": round(crop_limit(image, config["layout"]), 3),
                    "placement": image["placement"],
                }
                for image in config["images"]
            ]
        except InspiredImageError as error:
            failures.append({"id": str(frame.get("id") or "?"), "error": str(error)})
    return failures
