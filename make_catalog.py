#!/usr/bin/env python
"""Draw the doodle vocabulary itself: contact sheets of every prop, shape,
face and pose the renderer knows.

Picking an item out of a list of a hundred names is guesswork; picking it off a
sheet is not. This writes one PNG per page into <out-dir>, in whichever theme
you are about to use, so the sheet looks like the deck it is feeding.

    python make_catalog.py                       # everything, paper theme
    python make_catalog.py --theme midnight      # in the dark palette
    python make_catalog.py --kind props --fill hatch
    python make_catalog.py --names               # just print the vocabulary

It shares render.mjs with make_diagrams.py, so a sheet can never drift from
what a real frame would draw: both call the same primitives.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import common
import themes
from make_diagrams import RENDER_DIR, RENDER_SCRIPT, font_stack, render

HERE = Path(__file__).resolve().parent
CATALOG_DIRNAME = "catalog"

# Each kind gets the grid its items are shaped for: props are square-ish and
# fit five across, a stick figure is tall and needs the taller row. The last
# number is how far under the item its caption sits, as a fraction of the
# frame - a figure's feet are much further from its centre than a prop's edge.
GRID = {
    "props": (5, 6, 0.075),
    "shapes": (4, 5, 0.058),
    "faces": (5, 3, 0.082),
    "poses": (4, 3, 0.132),
    "bodies": (4, 3, 0.132),
}
TOP = 0.10
BOTTOM = 0.90


def vocabulary() -> dict[str, list[str]]:
    """Ask render.mjs what it can draw, rather than keeping a second list here
    that would quietly fall out of step with it."""
    # Run from the render directory so the import is a plain relative
    # specifier: a Windows drive letter is not a URL scheme node will accept.
    script = (
        "import('./render.mjs').then(m => {"
        "  console.log(JSON.stringify({"
        "    props: Object.keys(m.PROPS), shapes: Object.keys(m.SHAPES),"
        "    bodies: Object.keys(m.BODIES)"
        "  }));"
        "});"
    )
    out = subprocess.run(
        ["node", "-e", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(RENDER_DIR),
    )
    if out.returncode != 0:
        raise SystemExit(f"Could not read the vocabulary from render.mjs:\n{out.stderr}")
    found = json.loads(out.stdout.strip().splitlines()[-1])
    return {
        "props": found["props"],
        "shapes": found["shapes"],
        # These two live in render.mjs as internal tables, so they are named
        # here and checked against a render: a typo shows up as a blank cell.
        "faces": ["neutral", "smile", "grin", "wink", "calm", "proud", "curious",
                  "think", "shock", "worry", "sad", "frown", "angry", "tired",
                  "sleep"],
        "poses": ["stand", "walk", "run", "jump", "wave", "point", "open",
                  "present", "shout", "listen", "think", "reach", "lift",
                  "push", "kneel", "meditate", "celebrate", "slump"],
        "bodies": found["bodies"],
    }


def cell(kind: str, index: int) -> tuple[float, float]:
    """Where the nth item on a page sits, in 0..1 frame coordinates."""
    columns, rows, _ = GRID[kind]
    x = (index % columns + 0.5) / columns
    y = TOP + (index // columns + 0.5) * (BOTTOM - TOP) / rows
    return round(x, 4), round(y, 4)


def item_for(kind: str, name: str, index: int, fill: str) -> list[dict]:
    """The item, plus its name as a separate caption.

    The built-in `label` is centred in a box wide enough for a sentence, which
    is right under a lone figure and wrong in a grid - "clipboard" would run
    into "monitor". A `text` item takes a width, so each caption stays inside
    its own column and wraps instead of colliding.
    """
    x, y = cell(kind, index)
    columns, _, drop = GRID[kind]
    colour = "primary" if index % 3 == 0 else ("accent" if index % 3 == 1 else "ink")
    if kind == "props":
        item = {"kind": "prop", "x": x, "y": y, "name": name, "scale": 0.5,
                "fill": fill, "color": colour}
    elif kind == "shapes":
        item = {"kind": "shape", "x": x, "y": y, "name": name, "w": 0.15, "h": 0.08,
                "fill": fill, "color": colour}
    elif kind == "faces":
        item = {"kind": "face", "x": x, "y": y, "mood": name, "scale": 0.42,
                "color": colour}
    elif kind == "bodies":
        # One neutral pose throughout: the sheet is about who the figure is,
        # and a different pose per cell would hide that.
        item = {"kind": "figure", "x": x, "y": y, "body": name, "pose": "stand",
                "scale": 0.5, "face": "smile", "color": colour}
    else:
        item = {"kind": "figure", "x": x, "y": y, "pose": name, "scale": 0.5,
                "face": "smile", "color": colour}
    # A shade wider than the column: a long single word cannot wrap, and a
    # box cut to the column clips "headphones" to "headphon".
    caption = {"kind": "text", "x": x, "y": round(y + drop, 4), "text": name,
               "size": "xs", "w": round(1 / columns + 0.06, 4), "color": "muted"}
    return [item, caption]


# The manifest key each sheet is showing off, printed in its caption.
KIND_KEY = {"props": "prop", "shapes": "shape", "faces": "face",
            "poses": "figure", "bodies": "figure"}

TITLES = {
    "props": "Props",
    "shapes": "Shapes",
    "faces": "Faces",
    "poses": "Poses",
    "bodies": "Bodies",
}


def pages(kind: str, names: list[str], fill: str) -> list[dict]:
    """One frame per page of the grid."""
    columns, rows, _ = GRID[kind]
    per_page = columns * rows
    # Spread the items evenly over the pages they need, so 122 props come out
    # as five full-looking sheets rather than four and a sheet holding two.
    sheets = max(1, -(-len(names) // per_page))
    size = -(-len(names) // sheets)
    chunks = [names[i:i + size] for i in range(0, len(names), size)]
    frames = []
    for number, chunk in enumerate(chunks, start=1):
        suffix = f" {number}/{len(chunks)}" if len(chunks) > 1 else ""
        frames.append({
            "id": f"{kind}-{number:02d}",
            "type": "doodle",
            "title": f"{TITLES[kind]}{suffix}",
            "subtitle": f"{len(names)} in the vocabulary",
            "caption": f'"kind": "{KIND_KEY[kind]}"',
            "seed": 11,
            "doodle": [part for i, name in enumerate(chunk)
                       for part in item_for(kind, name, i, fill)],
        })
    return frames


def check_vocabulary(vocab: dict[str, list[str]]) -> int:
    """Fail loudly when make_diagrams.py and render.mjs have drifted apart.

    The planner drops any item whose name it does not recognise, so a prop
    added to render.mjs and forgotten here is simply never drawn - and nothing
    reports it. This is the cheap way to notice."""
    import make_diagrams

    pairs = [
        ("props", make_diagrams.DOODLE_PROPS),
        ("shapes", make_diagrams.DOODLE_SHAPES),
        ("faces", make_diagrams.DOODLE_MOODS),
        ("poses", make_diagrams.DOODLE_POSES),
        ("bodies", make_diagrams.DOODLE_BODIES),
    ]
    problems = 0
    for kind, planned in pairs:
        drawable = set(vocab[kind])
        missing = sorted(drawable - set(planned))
        extra = sorted(set(planned) - drawable)
        if missing:
            print(f"{kind}: drawable but never planned: {' '.join(missing)}")
        if extra:
            print(f"{kind}: planned but not drawable: {' '.join(extra)}")
        problems += len(missing) + len(extra)

    grouped: set[str] = set()
    for _label, names in make_diagrams.PROP_GROUPS:
        grouped |= set(names.split())
    ungrouped = sorted(set(make_diagrams.DOODLE_PROPS) - grouped)
    unknown = sorted(grouped - set(make_diagrams.DOODLE_PROPS))
    if ungrouped:
        print(f"props: missing from the prompt's groups: {' '.join(ungrouped)}")
    if unknown:
        print(f"props: grouped in the prompt but unknown: {' '.join(unknown)}")
    problems += len(ungrouped) + len(unknown)

    if problems:
        print(f"\n{problems} vocabulary problem(s).")
        return 1
    print("vocabulary in step: "
          + ", ".join(f"{len(vocab[kind])} {kind}" for kind, _ in pairs))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Draw contact sheets of the doodle vocabulary.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--kind", default="all",
        choices=["all", "props", "shapes", "faces", "poses", "bodies"],
        help="Which part of the vocabulary to draw.",
    )
    parser.add_argument("--theme", default="paper", help="Palette to draw in.")
    parser.add_argument(
        "--aspect", default="9:16", choices=sorted(common.ASPECTS),
        help="Sheet shape.",
    )
    parser.add_argument(
        "--fill", default="none",
        choices=["none", "solid", "hatch", "cross", "scribble"],
        help="Shading to draw every item with.",
    )
    parser.add_argument("--out-dir", help=f"Default: ./{CATALOG_DIRNAME}/.")
    parser.add_argument("--scale", type=float, default=1.0, help="Pixel density, 1-2.")
    parser.add_argument("--browser", help="Path to a Chrome or Edge executable.")
    parser.add_argument(
        "--names", action="store_true",
        help="Print the vocabulary as text and draw nothing.",
    )
    parser.add_argument(
        "--check", action="store_true",
        help="Compare the planner's vocabulary against render.mjs and exit.",
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    args = build_parser().parse_args(argv)
    vocab = vocabulary()
    kinds = list(TITLES) if args.kind == "all" else [args.kind]

    if args.check:
        return check_vocabulary(vocab)

    if args.names:
        for kind in kinds:
            print(f"\n{TITLES[kind]} ({len(vocab[kind])})")
            print("  " + " ".join(vocab[kind]))
        return 0

    theme = themes.get(args.theme)
    width, height = common.ASPECTS[args.aspect]
    out_dir = Path(args.out_dir).resolve() if args.out_dir else HERE / CATALOG_DIRNAME
    frames: list[dict] = []
    for kind in kinds:
        frames.extend(pages(kind, vocab[kind], args.fill))
    for position, frame in enumerate(frames, start=1):
        frame["index"] = position

    print(f"theme       {theme['name']}  ({'dark' if theme['dark'] else 'light'})")
    print(f"frame       {args.aspect}  {width}x{height} @{args.scale:g}x")
    print(f"drawing     {sum(len(vocab[k]) for k in kinds)} items "
          f"on {len(frames)} sheets")
    print(f"out         {out_dir}\n")

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "browser": args.browser,
        "outDir": str(out_dir),
        "width": width,
        "height": height,
        "scale": max(1.0, min(2.0, args.scale)),
        "theme": theme,
        "fontStack": font_stack("latin"),
        "language": "en",
        "brand": "doodle vocabulary",
        "total": len(frames),
        "frames": frames,
    }
    written, failures = render(manifest, args.verbose)
    print(f"\n{len(written)}/{len(frames)} sheets written to {out_dir}")
    if failures:
        for failure in failures:
            print(f"  {failure['id']}: {failure['error'][:200]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
