"""Generate one image per shot in a project's creatives.json.

    python make_images.py project-day2              # sequential
    python make_images.py project-day2 --parallel 3 # 3 at a time

Files land next to creatives.json, named after the shot id: 01.png, 02.png, …
and 21_thumbnail.png for shots marked "shot_type": "thumbnail".
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import common

MAX_PARALLEL = 4
DEFAULT_QUALITY = "medium"
SHOTS_DIRNAME = "shots"

# Used when --no-render-text leaves the caption to the video editor instead.
NO_TEXT_RULE = "no text, no lettering, no captions, no watermark"

# The writing system the caption has to be drawn in. Naming it matters: without
# it the model tends to transliterate Hindi into Latin letters.
SCRIPTS = {
    "hi": "Devanagari (Hindi)",
    "mr": "Devanagari (Marathi)",
    "ne": "Devanagari (Nepali)",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "gu": "Gujarati",
    "pa": "Gurmukhi (Punjabi)",
    "kn": "Kannada",
    "ml": "Malayalam",
    "ur": "Urdu (Nastaliq)",
    "ar": "Arabic",
    "ja": "Japanese",
    "zh": "Chinese",
    "ko": "Korean",
}
SIZE_WORDS = {
    "sm": "small",
    "md": "medium-sized",
    "lg": "large",
    "xl": "very large, poster-scale",
}

EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


@dataclass
class Job:
    """One model-generated image.

    This deliberately does not know about ``creatives.json``.  The legacy
    command below creates these jobs from that file, while make_diagrams.py
    creates the same jobs from ai_generated_images frames.  Keeping the API
    here avoids two subtly different implementations of retries, parallelism
    and provider handling.
    """
    shot_id: str
    prompt: str
    path: Path
    aspect: str


def script_name(language: str) -> str:
    return SCRIPTS.get((language or "en").split("-")[0].lower(), "Latin")


def typography(texts: list[dict], zone: str | None, language: str) -> str:
    """Ask for the caption in a way an image model actually obeys: the exact
    string, the writing system, where it sits, and how big it is."""
    pieces = []
    for item in texts:
        words = str(item.get("text") or "").strip()
        if not words:
            continue
        size = SIZE_WORDS.get(str(item.get("size") or "").lower(), "large")
        role = str(item.get("type") or "caption")
        where = str(item.get("position") or zone or "top")
        pieces.append(f'{size} {role} "{words}" placed at the {where} of the frame')
    if not pieces:
        return ""
    return (
        "Render this text into the image, spelled exactly as written, in "
        f"{script_name(language)} script: " + "; ".join(pieces) + ". "
        "Clean bold sans-serif, high contrast against the background, generous "
        "margins, fully inside the frame, correctly spelled, and no other "
        "words anywhere in the image"
    )


def build_prompt(
    shot: dict,
    defaults: dict,
    *,
    render_text: bool,
    language: str = "en",
    context: str = "",
) -> str:
    """The shot's own idea, the series context, the house style, the caption,
    and what to keep out of the frame."""
    parts = []
    if context:
        parts.append(context)
    parts.append(shot["prompt"].strip().rstrip("."))

    style = (shot.get("style_suffix") or defaults.get("style_suffix") or "").strip()
    if style:
        parts.append(style)

    zone = shot.get("text_safe_zone")
    texts = shot.get("text_content_on_image") or []
    caption = typography(texts, zone, language) if render_text else ""
    if caption:
        parts.append(caption)
    else:
        if zone:
            parts.append(f"leave the {zone} of the frame clear for text added later")
        parts.append(NO_TEXT_RULE)

    negative = (
        shot.get("negative_prompt") or defaults.get("negative_prompt") or ""
    ).strip()
    if negative:
        if caption:
            # The house negative list bans "text, letters, watermark" — leaving
            # those in while asking for a caption tells the model both things at
            # once, and it obeys the ban.
            negative = ", ".join(
                p for p in (x.strip() for x in negative.split(","))
                if p and p.lower() not in {"text", "letters", "lettering", "words",
                                           "typography", "captions", "caption"}
            )
        if negative:
            parts.append(f"avoid: {negative}")

    return ". ".join(p for p in parts if p) + "."


def series_context(creatives: dict, total: int) -> str:
    """One English sentence naming what these frames belong to, so every shot is
    generated as part of the same film rather than as an unrelated picture."""
    meta = creatives.get("meta") or {}
    series = str(meta.get("series") or "").strip()
    episode = meta.get("episode")
    who = f'the short documentary series "{series}"' if series else "a short documentary"
    if episode is not None:
        who += f", episode {episode}"
    return (
        f"A still frame from {who}, one of {total} images cut to a single "
        "narration; keep the palette, era and lighting consistent with the rest"
    )


def plan(creatives: dict, out_dir: Path, *, render_text: bool, only: set[str] | None,
         overwrite: bool, extension: str) -> tuple[list[Job], list[str]]:
    defaults = creatives.get("defaults") or {}
    default_aspect = (defaults.get("dimension_image") or {}).get("aspect_ratio", "9:16")
    language = str((creatives.get("meta") or {}).get("language") or "en")
    all_shots = creatives.get("shots") or []
    context = series_context(creatives, len(all_shots))

    jobs: list[Job] = []
    skipped: list[str] = []
    for shot in all_shots:
        shot_id = str(shot.get("id") or "").strip()
        if not shot_id or not shot.get("prompt"):
            continue
        if only and shot_id not in only:
            continue
        is_thumb = shot.get("shot_type") == "thumbnail"
        suffix = "_thumbnail" if is_thumb else ""
        path = out_dir / f"{shot_id}{suffix}{extension}"
        if path.exists() and not overwrite:
            skipped.append(path.name)
            continue
        aspect = (shot.get("dimension_image") or {}).get("aspect_ratio", default_aspect)
        shot_context = (
            "A YouTube thumbnail poster for " + context.split("A still frame from ")[-1]
            if is_thumb else context
        )
        jobs.append(
            Job(
                shot_id,
                build_prompt(
                    shot, defaults,
                    render_text=render_text, language=language, context=shot_context,
                ),
                path,
                aspect,
            )
        )
    return jobs, skipped


def image_model(provider: str, quality: str, override: str | None = None) -> tuple[str, str]:
    """Resolve the provider model and provider-specific quality argument."""
    model, size = common.IMAGE_MODELS[provider][quality]
    return override or model, size


def _as_png(data: bytes, mime: str) -> bytes:
    """Normalise a provider's JPEG/WebP response into a PNG when a caller
    needs a stable ``NN.png`` contract (the diagram/video workflow does).

    OpenAI currently returns PNG, but Gemini may return another common image
    type.  OpenCV is already a required dependency for inspired-image frames.
    """
    if mime == "image/png":
        return data
    try:
        import cv2
        import numpy as np

        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise ValueError("decoder returned no image")
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            raise ValueError("PNG encoder failed")
        return encoded.tobytes()
    except Exception as exc:
        raise RuntimeError(f"Could not convert the generated {mime} image to PNG: {exc}") from exc


def generate_jobs(
    jobs: list[Job],
    *,
    provider: str,
    model: str,
    quality: str,
    api_key: str,
    parallel: int = 1,
    retries: int = 3,
    verbose: bool = False,
    force_png: bool = False,
) -> tuple[list[Path], list[tuple[str, str]]]:
    """Generate arbitrary image jobs and return the files written and errors.

    This is the reusable half of the former creatives-only implementation.
    It intentionally prints compact per-file progress because its callers are
    command-line pipeline stages.
    """
    if not 1 <= parallel <= MAX_PARALLEL:
        raise ValueError(f"parallel must be between 1 and {MAX_PARALLEL} (got {parallel})")
    if quality not in common.IMAGE_MODELS[provider]:
        raise ValueError(f"Unknown image quality {quality!r}.")
    _, size = image_model(provider, quality, model)

    lock = threading.Lock()
    failures: list[tuple[str, str]] = []
    written: list[Path] = []
    fatal = threading.Event()  # billing/auth: do not burn the rest of the list

    def run(job: Job) -> None:
        if fatal.is_set():
            return

        def call():
            return common.generate_image(
                provider, model, job.prompt,
                api_key=api_key, aspect=job.aspect, size=size,
            )

        try:
            data, mime = common.with_retries(
                call, retries=retries, label=f"{job.shot_id}: ", verbose=verbose
            )
            if force_png:
                data = _as_png(data, mime)
                path = job.path.with_suffix(".png")
            else:
                path = job.path.with_suffix(EXT.get(mime, job.path.suffix))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except Exception as exc:
            with lock:
                failures.append((job.path.name, str(exc)[:200]))
                print(f"  {job.path.name}  FAILED  {str(exc)[:160]}", file=sys.stderr)
                if isinstance(exc, common.FatalApiError):
                    fatal.set()
                    print("  stopping: that error will repeat for every image.", file=sys.stderr)
            return
        with lock:
            written.append(path)
            print(f"  {path.name}  ({len(data) / 1024:.0f} KB)", flush=True)

    if parallel == 1:
        for job in jobs:
            run(job)
    else:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            list(pool.map(run, jobs))
    return written, failures


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate the images described by a project's creatives.json.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("project", help="Folder holding creatives.json.")
    parser.add_argument(
        "--provider", choices=common.PROVIDERS, default="openai",
        help="Which image model to use.",
    )
    parser.add_argument(
        "--quality", choices=("low", "medium", "high"), default=DEFAULT_QUALITY,
        help="Cheap and fast, or slow and detailed.",
    )
    parser.add_argument("--model", help="Override the model chosen by --quality.")
    parser.add_argument("--api-key", help="Override the key from .env.")
    parser.add_argument(
        "--parallel", type=int, default=1, metavar="N",
        help=f"Images in flight at once, 1-{MAX_PARALLEL}.",
    )
    parser.add_argument(
        "--only", help="Comma-separated shot ids to (re)generate, e.g. 03,07,12."
    )
    parser.add_argument(
        "--out-dir", help=f"Where to write. Default: <project>/{SHOTS_DIRNAME}/."
    )
    parser.add_argument(
        "--creatives", help="Path to creatives.json. Default: <project>/creatives.json."
    )
    parser.add_argument(
        "--overwrite", action="store_true",
        help="Regenerate images that already exist instead of skipping them.",
    )
    parser.add_argument(
        "--render-text", action=argparse.BooleanOptionalAction, default=True,
        help="Draw text_content_on_image into the image. --no-render-text leaves "
             "the safe zone empty for your editor to caption instead.",
    )
    parser.add_argument("--retries", type=int, default=3, help="Attempts per image.")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="List the prompts and filenames, then exit. Costs nothing.",
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    logging.getLogger("google_genai.models").setLevel(logging.ERROR)
    common.load_env()

    args = build_parser().parse_args(argv)
    if not 1 <= args.parallel <= MAX_PARALLEL:
        print(
            f"--parallel must be between 1 and {MAX_PARALLEL} (got {args.parallel}).",
            file=sys.stderr,
        )
        return 2

    folder = Path(args.project).resolve()
    creatives_file = Path(args.creatives) if args.creatives else folder / "creatives.json"
    if not creatives_file.is_file():
        print(
            f"No creatives.json at {creatives_file}. Run make_creatives.py first.",
            file=sys.stderr,
        )
        return 1
    creatives = json.loads(creatives_file.read_text(encoding="utf-8"))

    out_dir = (
        Path(args.out_dir).resolve() if args.out_dir else folder / SHOTS_DIRNAME
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None

    model, _ = image_model(args.provider, args.quality, args.model)

    jobs, skipped = plan(
        creatives, out_dir,
        render_text=args.render_text, only=only,
        overwrite=args.overwrite, extension=".png",
    )

    print(f"creatives   {creatives_file}")
    print(f"model       {args.provider}:{model}  ({args.quality} quality)")
    print(f"out         {out_dir}")
    print(f"images      {len(jobs)} to generate, {len(skipped)} already there")
    print(f"text        {'burned into the image' if args.render_text else 'left to the editor'}")
    if skipped and args.verbose:
        print("            skipping " + ", ".join(skipped))
    print(f"parallel    {args.parallel}")

    if args.dry_run:
        for job in jobs:
            print(f"\n{job.path.name}  [{job.aspect}]\n  {job.prompt}")
        return 0
    if not jobs:
        print("\nNothing to do. Pass --overwrite to regenerate.")
        return 0

    key = common.api_key_for(args.provider, args.api_key)
    if args.verbose:
        print(f"key         {common.mask(key)}")
    print()

    written, failures = generate_jobs(
        jobs,
        provider=args.provider,
        model=model,
        quality=args.quality,
        api_key=key,
        parallel=args.parallel,
        retries=args.retries,
        verbose=args.verbose,
    )

    skipped_by_abort = len(jobs) - len(written) - len(failures)
    print(f"\n{len(written)}/{len(jobs)} images written to {out_dir}")
    if skipped_by_abort:
        print(f"{skipped_by_abort} not attempted.")
    if failures:
        print(f"{len(failures)} failed:", file=sys.stderr)
        for name, error in failures:
            print(f"  {name}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
