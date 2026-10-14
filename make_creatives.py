"""Turn a project folder's script.txt into creatives.json — one image prompt
per shot of the video, plus thumbnail prompts and the YouTube publishing block.

    python make_creatives.py project-day2

The output follows sample_project/creatives_schema.json, which is also sent to
the model as the worked example, so editing that file changes the house style.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
from pathlib import Path

import common

DEFAULT_SECONDS_PER_SHOT = 12
DEFAULT_MAX_SHOTS = 60
DEFAULT_THUMBNAILS = 1
DEFAULT_TEMPERATURE = 0.8

DEFAULT_STYLE_SUFFIX = (
    "cinematic minimalism, muted palette, single light source, heavy negative "
    "space, film grain, shallow depth of field"
)
DEFAULT_NEGATIVE_PROMPT = (
    "text, letters, watermark, logo, flags, real people, blood, explosions, "
    "cartoon, oversaturated, cluttered"
)

SYSTEM = """You are an art director for a short documentary-style YouTube channel.
You are given a narration script and the brief it was written from. You return a
single JSON object: the shot list of still images that will be cut under the
narration, plus thumbnail options and the publishing metadata.

Rules for the image prompts:
- Write every "prompt" in English, even when the script is in another language.
  Image models understand English best.
- One concrete visual idea per shot. Name the subject, the framing (extreme
  close-up / wide / macro / over-the-shoulder), the light, and the background.
- Prefer objects, textures, hands, landscapes, instruments, weather and light
  over depictions of identifiable people. Never name a real person, a real
  company, a country's flag, or a real trademark.
- Do not describe gore, corpses, wounds, or the moment of a violent act. Imply
  it: an empty seat, a scattered object, a silent radar screen.
- Do not put words inside the image. Text is added later in the edit, which is
  what "text_safe_zone" reserves room for.
- Keep the whole shot list visually coherent: same palette, same era, same
  lighting language, so the cuts do not jar.
- "script_line" must be copied verbatim from the script, not paraphrased.
- Cover the script from beginning to end, in order, with no gaps in the
  timecodes.

Return only the JSON object. No commentary, no markdown fence."""


def build_prompt(
    project: common.Project,
    example: dict,
    *,
    shots: int,
    thumbnails: int,
    aspect: str,
    width: int,
    height: int,
    duration: float,
) -> str:
    brief = json.dumps(project.brief, ensure_ascii=False, indent=2)
    schema = json.dumps(example, ensure_ascii=False, indent=2)
    lines = "\n".join(
        f"[{i:02d}] {para}"
        for i, para in enumerate(
            (p.strip() for p in project.script.split("\n") if p.strip()), start=1
        )
    )
    return f"""## The brief this video was written from

```json
{brief}
```

## The narration script ({len(project.script)} characters, paragraphs numbered \
for your reference only)

{lines}

## The format you must return

This is a worked example from a previous episode. Match its structure, its key
names and its level of detail exactly. Do not copy its content.

```json
{schema}
```

## This episode

- Spoken length: about {duration:.0f} seconds ({common.timecode(duration)}).
- Produce exactly {shots} entries in "shots" that carry a timecode, in script
  order, covering 00:00 to {common.timecode(duration)} continuously — each shot's
  timecode starts where the previous one ends. Roughly {duration / max(shots, 1):.0f}
  seconds each; give a shot more time when its line is long.
- Then append exactly {thumbnails} more entr{'y' if thumbnails == 1 else 'ies'} with
  "shot_type": "thumbnail", "timecode": null and "script_line": null. A thumbnail
  is a poster, not a frame from the film: bolder, higher contrast, one clear
  subject, and space on one side for the title.
- "id" is a zero-padded string, "01", "02", … numbered straight through the
  shots and then the thumbnails.
- Every "dimension_image" is {{"width": {width}, "height": {height}, \
"aspect_ratio": "{aspect}"}}.
- "text_content_on_image" is written in the script's language \
({project.language}); it is the on-screen text, so keep it to a few words. Put it
in the same corner as "text_safe_zone", and leave the list empty for shots that
should carry no text.
- "meta.title" is in the script's language. "publishing.youtube.description"
  opens with the hook, then two or three lines about the series, then the tags.
"""


def plan_shots(
    project: common.Project,
    *,
    shots: int | None,
    seconds_per_shot: int,
    max_shots: int,
    chars_per_second: float | None,
) -> tuple[int, float]:
    duration = project.estimated_seconds(chars_per_second)
    if shots:
        return shots, duration
    count = int(math.ceil(duration / max(seconds_per_shot, 1)))
    return max(4, min(count, max_shots)), duration


def normalise(
    data: dict,
    project: common.Project,
    *,
    aspect: str,
    width: int,
    height: int,
) -> dict:
    """Fill in what the model left out and make the ids/dimensions consistent."""
    meta = dict(data.get("meta") or {})
    meta.setdefault("series", project.brief.get("series") or project.folder.name)
    if project.episode is not None:  # the folder name is the authority, not the model
        meta["episode"] = project.episode
    meta.setdefault("title", (project.brief.get("topic_details") or {}).get("title", ""))
    meta["language"] = project.language

    dimension = {"width": width, "height": height, "aspect_ratio": aspect}
    defaults = dict(data.get("defaults") or {})
    defaults["dimension_image"] = dimension
    defaults.setdefault("style_suffix", DEFAULT_STYLE_SUFFIX)
    defaults.setdefault("negative_prompt", DEFAULT_NEGATIVE_PROMPT)

    raw_shots = data.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ValueError("the response has no 'shots' list")

    shots = []
    for index, item in enumerate(raw_shots, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"shot {index} is not an object")
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            raise ValueError(f"shot {index} has no prompt")
        shot = dict(item)
        shot["id"] = f"{index:02d}"
        shot["prompt"] = prompt
        shot["dimension_image"] = dimension
        text = shot.get("text_content_on_image")
        shot["text_content_on_image"] = text if isinstance(text, list) else []
        if shot.get("shot_type") == "thumbnail":
            shot["timecode"] = None
            shot["script_line"] = None
        shots.append(shot)

    publishing = data.get("publishing") or {}
    return {
        "meta": meta,
        "defaults": defaults,
        "shots": shots,
        "publishing": publishing,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write creatives.json (image prompts) for a project folder.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("project", help="Folder holding script.txt and input.json.")
    parser.add_argument(
        "--provider", choices=common.PROVIDERS, default="gemini",
        help="Which LLM writes the prompts.",
    )
    parser.add_argument("--model", help="Override the provider's default text model.")
    parser.add_argument("--api-key", help="Override the key from .env.")

    parser.add_argument(
        "--shots", type=int,
        help="Number of timed shots. Default: derived from the script's length.",
    )
    parser.add_argument(
        "--seconds-per-shot", type=int, default=DEFAULT_SECONDS_PER_SHOT,
        help="Target screen time per shot when --shots is not given.",
    )
    parser.add_argument(
        "--max-shots", type=int, default=DEFAULT_MAX_SHOTS,
        help="Ceiling on the derived shot count.",
    )
    parser.add_argument(
        "--thumbnails", type=int, default=DEFAULT_THUMBNAILS,
        help="Thumbnail options appended after the shots.",
    )
    parser.add_argument(
        "--chars-per-second", type=float,
        help="Narration speed used to estimate the running time.",
    )
    parser.add_argument(
        "--aspect", choices=sorted(common.ASPECTS),
        help="Frame shape. Default: 9:16 for shorts, else 16:9.",
    )

    parser.add_argument(
        "--schema", help="creatives_schema.json to use as the example."
    )
    parser.add_argument(
        "--out", help="Output path. Default: <project>/creatives.json."
    )
    parser.add_argument(
        "--temperature", type=float, default=DEFAULT_TEMPERATURE,
        help="Sampling temperature.",
    )
    parser.add_argument("--max-output-tokens", type=int, help="Response length cap.")
    parser.add_argument("--retries", type=int, default=3, help="Attempts before giving up.")
    parser.add_argument(
        "--force", action="store_true", help="Overwrite an existing creatives.json."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Print the prompt and exit. Costs nothing."
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    logging.getLogger("google_genai.models").setLevel(logging.ERROR)
    common.load_env()

    args = build_parser().parse_args(argv)
    project = common.load_project(args.project)
    example = json.loads(
        common.find_schema_example(project, args.schema).read_text(encoding="utf-8")
    )

    aspect = args.aspect or project.default_aspect()
    width, height = common.ASPECTS[aspect]
    shots, duration = plan_shots(
        project,
        shots=args.shots,
        seconds_per_shot=args.seconds_per_shot,
        max_shots=args.max_shots,
        chars_per_second=args.chars_per_second,
    )
    thumbnails = max(0, args.thumbnails)
    prompt = build_prompt(
        project, example,
        shots=shots, thumbnails=thumbnails, aspect=aspect,
        width=width, height=height, duration=duration,
    )

    out = Path(args.out) if args.out else project.folder / "creatives.json"
    model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]

    print(f"project     {project.folder}")
    print(f"script      {len(project.script)} chars, ~{common.timecode(duration)} spoken")
    print(f"shots       {shots} timed + {thumbnails} thumbnail(s), {aspect}")
    print(f"model       {args.provider}:{model}")
    print(f"out         {out}")

    if args.dry_run:
        print("\n--- system ---\n" + SYSTEM)
        print("\n--- user ---\n" + prompt)
        return 0

    if out.exists() and not args.force:
        print(f"\n{out} already exists. Pass --force to overwrite.", file=sys.stderr)
        return 1

    key = common.api_key_for(args.provider, args.api_key)
    if args.verbose:
        print(f"key         {common.mask(key)}")

    def attempt() -> dict:
        raw = common.complete_json(
            args.provider, model, SYSTEM, prompt, key,
            temperature=args.temperature,
            max_output_tokens=args.max_output_tokens,
        )
        return normalise(
            common.extract_json(raw), project,
            aspect=aspect, width=width, height=height,
        )

    print("\nwriting prompts...", flush=True)
    creatives = common.with_retries(
        attempt, retries=args.retries, verbose=args.verbose
    )

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(creatives, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    timed = [s for s in creatives["shots"] if s.get("shot_type") != "thumbnail"]
    thumbs = [s for s in creatives["shots"] if s.get("shot_type") == "thumbnail"]
    print(
        f"\n{out}  ({len(timed)} shots + {len(thumbs)} thumbnail(s))"
    )
    last = timed[-1].get("timecode") if timed else None
    if last:
        print(f"coverage    00:00 -> {re.split(r'[-–]', str(last))[-1].strip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
