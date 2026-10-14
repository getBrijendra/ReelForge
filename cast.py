"""A channel's recurring characters: named looks for the rigged `character`.

The rig (render/character.mjs) can be anyone - a build, an outfit, a hair
style, a beard, accessories, a colourway and a palette. Left to itself the
planner invents that look afresh in every frame, so "the engineer" changes
shirt between frames and the Buddha is a different man each episode. A cast
pins it down once:

    characters/cast_library.json        reusable presets (buddha, monk, sage,
                                        engineer_man, manager, doctor, ...)
    channels/<channel>/settings.json    "cast": which of them the channel uses,
      (or channel_settings.cast)        each optionally re-dressed
    <project>/cast.json                 the cast this episode was planned with

A channel's "cast" is a list. Each entry is a library id, or an object:

    "cast": [
      "buddha",
      "engineer_man",
      {"id": "priya", "from": "engineer_woman", "label": "Priya",
       "look": {"hair": "bob", "variant": 2}},
      {"id": "boss", "label": "The boss", "description": "...",
       "look": {"build": "man", "outfit": "suit", "beard": "moustache"},
       "poses": ["arms-crossed", "point-side"]}
    ]

The planner is shown the cast and writes {"kind": "character", "cast":
"priya", "pose": ...}; apply() then copies the look onto the item, so the same
person looks the same in every frame of every episode.

    python cast.py                       list the library
    python cast.py --channel <name>      the channel's resolved cast
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import make_animated_video as mav

HERE = Path(__file__).resolve().parent
LIBRARY_FILE = HERE / "characters" / "cast_library.json"
PROJECT_FILE = "cast.json"

# The item fields a cast entry owns. Everything else (pose, face, acting,
# x/y, framing, narrator) stays the planner's choice frame by frame.
LOOK_FIELDS = ("build", "outfit", "hair", "beard", "accessories", "glasses", "variant", "palette")
PALETTE_KEYS = ("skin", "hair", "top", "shirt", "tie", "pants")


def library() -> dict[str, dict]:
    """The reusable presets, by id."""
    if not LIBRARY_FILE.is_file():
        return {}
    data = json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
    return data.get("cast") or {}


def clean_look(look: dict) -> dict:
    """Keep only the look fields and values the renderer draws."""
    if not isinstance(look, dict):
        return {}
    named = {"build": mav.CHARACTER_BUILDS, "outfit": mav.CHARACTER_OUTFITS,
             "hair": mav.CHARACTER_HAIRS, "beard": mav.CHARACTER_BEARDS}
    out: dict = {}
    for field, allowed in named.items():
        value = str(look.get(field) or "").strip().lower()
        if value in allowed:
            out[field] = value
    if isinstance(look.get("accessories"), list):
        extras = [str(a).strip().lower() for a in look["accessories"]]
        out["accessories"] = [a for a in dict.fromkeys(extras) if a in mav.CHARACTER_ACCESSORIES]
    if isinstance(look.get("glasses"), bool):
        out["glasses"] = look["glasses"]
    if isinstance(look.get("variant"), int) and not isinstance(look.get("variant"), bool):
        out["variant"] = max(0, look["variant"])
    palette = look.get("palette")
    if isinstance(palette, dict):
        clean = {k: str(v).strip() for k, v in palette.items() if k in PALETTE_KEYS and str(v or "").strip()}
        if "skin" in clean and clean["skin"].lower() not in mav.CHARACTER_SKINS \
                and not clean["skin"].startswith("#"):
            clean.pop("skin")
        if clean:
            out["palette"] = clean
    return out


def merge_look(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in over.items():
        if key == "palette":
            out["palette"] = {**out.get("palette", {}), **value}
        else:
            out[key] = copy.deepcopy(value)
    return out


def resolve(spec: object, lib: dict[str, dict] | None = None) -> dict[str, dict]:
    """A channel's "cast" setting (list, or {id: entry}) as {id: entry} with
    every look complete and checked. Unknown library ids are skipped."""
    lib = library() if lib is None else lib
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = [s.strip() for s in spec.split(",") if s.strip()]
    if isinstance(spec, dict):
        spec = [{"id": key, **(value if isinstance(value, dict) else {"from": value})}
                for key, value in spec.items()]
    if not isinstance(spec, list):
        return {}
    cast: dict[str, dict] = {}
    for entry in spec:
        if isinstance(entry, str):
            entry = {"id": entry}
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        cid = str(entry["id"]).strip()
        source = str(entry.get("from") or cid)
        base = lib.get(source, {}) if source in lib else {}
        if not base and "look" not in entry and not any(f in entry for f in LOOK_FIELDS):
            print(f"cast        '{cid}': no such library character, skipped")
            continue
        own = entry.get("look") if isinstance(entry.get("look"), dict) else \
            {f: entry[f] for f in LOOK_FIELDS if f in entry}
        look = merge_look(clean_look(base.get("look", {})), clean_look(own))
        poses = entry.get("poses") or base.get("poses") or []
        cast[cid] = {
            "label": str(entry.get("label") or base.get("label") or cid),
            "description": str(entry.get("description") or base.get("description") or ""),
            "look": look,
            "poses": [p for p in poses if p in mav.CHARACTER_POSES],
        }
    return cast


def channel_spec(channel: str | None) -> object:
    """The channel's "cast" setting: the database first, then the seed file."""
    if not channel:
        return None
    import channel_db as cdb
    name = cdb.normalise_channel(str(channel))
    if cdb.db_path(name).is_file():
        conn = cdb.connect(name, create=False)
        try:
            value = cdb.settings(conn).get("cast")
        finally:
            conn.close()
        if value:
            return value
    seed = cdb.seed_dir(name) / "settings.json"
    if seed.is_file():
        return json.loads(seed.read_text(encoding="utf-8")).get("cast")
    return None


def for_project(folder: Path, channel: str | None) -> dict[str, dict]:
    """The cast an episode is planned with: its own cast.json when it has one
    (so a replan keeps the same people), else the channel's."""
    path = folder / PROJECT_FILE
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        return resolve(data.get("cast", data) if isinstance(data, dict) and "cast" in data else data)
    return resolve(channel_spec(channel))


def save(folder: Path, cast: dict[str, dict]) -> Path:
    """Write the resolved cast into the project, once."""
    path = folder / PROJECT_FILE
    if cast and not path.is_file():
        path.write_text(json.dumps({"cast": cast}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def prompt_block(cast: dict[str, dict]) -> str:
    """The cast, as the planner sees it."""
    if not cast:
        return ""
    lines = [
        "CAST - this channel's recurring characters. When a frame shows one of",
        'these people, write {"kind":"character","cast":"<id>", ...} with the pose,',
        "face, framing and acting you want, and NO build/outfit/hair/beard/palette:",
        "the cast fixes the look so the person is recognisable across frames and",
        "episodes. Only invent a character outside the cast for a passer-by.",
    ]
    for cid, entry in cast.items():
        poses = f" (suits: {' '.join(entry['poses'])})" if entry.get("poses") else ""
        lines.append(f'  "{cid}": {entry["label"]} - {entry["description"]}{poses}')
    return "\n".join(lines)


def apply(item: dict, cast: dict[str, dict]) -> None:
    """Dress a planned character as its cast member; an unknown id is dropped."""
    cid = str(item.get("cast") or "").strip()
    if not cid:
        return
    if cid not in cast:
        item.pop("cast", None)
        return
    item["cast"] = cid
    # The cast owns the whole look: whatever the planner added is dropped.
    for field in LOOK_FIELDS:
        item.pop(field, None)
    for field, value in cast[cid]["look"].items():
        item[field] = copy.deepcopy(value)


def apply_frames(frames: list[dict], cast: dict[str, dict]) -> int:
    """Apply the cast to every character in a plan; the number dressed."""
    dressed = 0
    for frame in frames:
        for item in frame.get("doodle") or []:
            if isinstance(item, dict) and item.get("kind") == "character" and item.get("cast"):
                apply(item, cast)
                dressed += "cast" in item
    return dressed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List the character library or a channel's cast.")
    parser.add_argument("--channel", help="show this channel's resolved cast")
    args = parser.parse_args(argv)
    if args.channel:
        cast = resolve(channel_spec(args.channel))
        if not cast:
            print(f"channel {args.channel} has no cast (add \"cast\" to its settings)")
            return 0
    else:
        cast = resolve(list(library()))
    for cid, entry in cast.items():
        print(f"{cid:<16} {entry['label']:<26} {json.dumps(entry['look'], ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
