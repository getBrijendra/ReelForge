"""The user's own 3D model library: ready-made meshes in ``3D_assets_lib/``.

Two libraries feed ``3d_models`` frames, and they hold different things:

    generated-assets/3d/   Three.js ES modules the pipeline BUILT for earlier
                           frames (``build()`` + ``meta``); grows by harvest.
                           See asset_library.py.
    3D_assets_lib/         meshes the USER supplied (.glb / .gltf packs:
                           characters, vehicles, planets, buildings, props).
                           Read-only to the pipeline: models are loaded in
                           place, never copied, edited or re-exported. This file.

A pack is one folder below ``3D_assets_lib/``. A pack with a ``manifest.json``
lists its models (``models[].id`` is ``<pack>/<name>``, ``file`` is relative
to the library root); a pack without one contributes every .glb/.gltf in it.
Folders starting with ``_`` or ``.`` are skipped (``_archive``).

A frame refers to a library model as ``lib:<pack>/<name>`` (``lib:vehicles/
ambulance``); ``lib:<pack>`` means the pack's first model.

    python mesh_library.py list                         # packs, one line each
    python mesh_library.py show vehicles                # every model of a pack
    python mesh_library.py search "rocket launch at night"
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
# MESH_LIBRARY_DIR in the environment points at a library kept elsewhere.
LIBRARY_DIR = Path(os.environ.get("MESH_LIBRARY_DIR") or HERE / "3D_assets_lib").resolve()
MANIFEST = "manifest.json"
MESH_EXTENSIONS = {".glb", ".gltf"}
PREFIX = "lib:"
STOPWORDS = {
    "a", "an", "and", "the", "of", "on", "in", "at", "to", "with", "for", "from", "is", "it",
    "its", "that", "this", "by", "as", "or", "be", "one", "two", "into", "over", "under", "up",
    "out", "what", "your", "you", "are", "was", "not", "but", "all", "final", "model", "models",
    "glb", "pack", "static", "prop", "animation", "animations", "clip", "clips", "triangle",
    "triangles", "scene", "tall", "long", "file", "piece", "pieces", "separate", "named", "holding",
}


@dataclass(frozen=True)
class Model:
    id: str                 # "<pack>/<name>", the part after "lib:"
    pack: str
    name: str
    path: Path              # the mesh file
    entry: dict             # the manifest's model entry ({} when the pack has no manifest)
    pack_title: str
    pack_kind: str

    @property
    def ref(self) -> str:
        return PREFIX + self.id

    @property
    def pack_dir(self) -> Path:
        return LIBRARY_DIR / self.pack

    @property
    def clips(self) -> list[str]:
        return [str(c) for c in self.entry.get("animations") or []]

    def describe(self, limit: int = 150) -> str:
        bits = [self.entry.get("name") or self.name.replace("_", " ")]
        if self.entry.get("category"):
            bits.append(str(self.entry["category"]))
        text = " · ".join(bits)
        if self.entry.get("description"):
            text += f": {self.entry['description']}"
        return clip(text, limit)


def clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:·") + "..."


def load_manifest(pack_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((pack_dir / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _mesh_for(entry: dict, pack_dir: Path) -> Path | None:
    """A manifest entry's mesh: ``file`` relative to the library root (the
    packed layout), else relative to the pack, else matched by basename."""
    raw = str(entry.get("file") or "").replace("\\", "/").strip("/")
    if not raw:
        return None
    for candidate in (LIBRARY_DIR / raw, pack_dir / raw):
        if candidate.is_file():
            return candidate
    name = Path(raw).name.lower()
    return next((p for p in pack_dir.rglob("*") if p.name.lower() == name and p.is_file()), None)


def packs() -> list[Path]:
    if not LIBRARY_DIR.is_dir():
        return []
    return sorted((p for p in LIBRARY_DIR.iterdir()
                   if p.is_dir() and not p.name.startswith(("_", "."))), key=lambda p: p.name.lower())


@lru_cache(maxsize=1)
def _index(stamp: tuple) -> tuple[Model, ...]:
    models: list[Model] = []
    for pack_dir in packs():
        manifest = load_manifest(pack_dir)
        title = str(manifest.get("title") or pack_dir.name.replace("_", " "))
        kind = str(manifest.get("kind") or "")
        entries = [e for e in manifest.get("models") or [] if isinstance(e, dict)]
        if entries:
            for entry in entries:
                mesh = _mesh_for(entry, pack_dir)
                if mesh is None:
                    continue
                model_id = str(entry.get("id") or f"{pack_dir.name}/{mesh.stem}")
                if "/" not in model_id:
                    model_id = f"{pack_dir.name}/{model_id}"
                models.append(Model(model_id, pack_dir.name, model_id.split("/", 1)[1], mesh,
                                    entry, title, kind))
        else:
            for mesh in sorted(p for p in pack_dir.rglob("*") if p.suffix.lower() in MESH_EXTENSIONS):
                models.append(Model(f"{pack_dir.name}/{mesh.stem}", pack_dir.name, mesh.stem, mesh,
                                    {}, title, kind))
    return tuple(models)


def models() -> list[Model]:
    """Every model in the library. Cached until a pack folder or manifest changes."""
    stamp = tuple((p.name, p.stat().st_mtime_ns,
                   (p / MANIFEST).stat().st_mtime_ns if (p / MANIFEST).is_file() else 0)
                  for p in packs())
    return list(_index(stamp))


def pack_models(pack: str) -> list[Model]:
    return [m for m in models() if m.pack.lower() == pack.lower()]


def resolve(value: object) -> Model | None:
    """A frame's ``model`` as a library model: ``lib:<pack>/<name>``, the same
    without the prefix, a ``3D_assets_lib/...`` path, or ``lib:<pack>``."""
    raw = str(value or "").replace("\\", "/").strip().strip("/")
    if not raw:
        return None
    prefixed = raw.lower().startswith(PREFIX)
    raw = raw[len(PREFIX):] if prefixed else raw
    marker = LIBRARY_DIR.name.lower() + "/"
    if marker in raw.lower():
        raw = raw[raw.lower().index(marker) + len(marker):]
        prefixed = True
    key = raw.lower()
    every = models()
    for m in every:
        if m.id.lower() == key:
            return m
    stem = Path(key).stem
    pack = key.split("/", 1)[0]
    for m in every:          # a path into the pack: "<pack>/models/<name>.glb"
        if m.pack.lower() == pack and m.path.stem.lower() == stem:
            return m
    if prefixed:
        in_pack = [m for m in every if m.pack.lower() == key]
        if in_pack:
            return in_pack[0]
    return None


# ---------------------------------------------------------------------------
# finding
# ---------------------------------------------------------------------------

def _tokens(text: str) -> set[str]:
    # Split camelCase / snake_case names too: "BaseCharacter" -> base, character.
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text))
    out = set()
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in STOPWORDS or len(word) < 3 or word.isdigit():
            continue
        out.add(word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word)
    return out


def search(text: str, *, limit: int = 8, exclude: set[str] | None = None) -> list[tuple[float, Model]]:
    """Rank models by word overlap with free text (subject, brief, script)."""
    query = _tokens(text)
    if not query:
        return []
    exclude = {e.lower() for e in exclude or set()}
    ranked = []
    for m in models():
        if m.id.lower() in exclude:
            continue
        score = 3.0 * len(query & _tokens(m.name + " " + str(m.entry.get("name") or "")))
        score += 2.0 * len(query & _tokens(m.pack + " " + m.pack_title + " " + str(m.entry.get("category") or "")))
        score += 1.0 * len(query & _tokens(m.pack_kind))
        score += 0.5 * len(query & _tokens(m.entry.get("description") or ""))
        if score > 0:
            ranked.append((score, m))
    ranked.sort(key=lambda pair: (-pair[0], pair[1].id))
    return ranked[:limit]


def catalog(text: str = "", *, per_pack: int = 12, best: int = 12) -> str:
    """The library as a planner prompt section: the best matches for `text`
    first, then every pack with its exact model refs (most relevant first)."""
    every = models()
    if not every:
        return ""
    matches = search(text, limit=best) if text else []
    rank = {m.id: score for score, m in search(text, limit=len(every))} if text else {}
    lines = []
    if matches:
        lines.append("Best matches for this script:")
        lines += [f"  - \"{m.ref}\" — {m.describe(160)}"
                  + (f" (clips: {', '.join(m.clips[:6])})" if m.clips else "") for _, m in matches]
        lines.append("Every pack:")
    by_pack: dict[str, list[Model]] = {}
    for m in every:
        by_pack.setdefault(m.pack, []).append(m)
    for pack, items in by_pack.items():
        first = items[0]
        items = sorted(items, key=lambda m: (-rank.get(m.id, 0.0), m.id.lower()))
        head = f"  - {pack} — {first.pack_title}" + (f" [{first.pack_kind}]" if first.pack_kind else "")
        if len(items) == 1:
            lines.append(f"{head}: \"{items[0].ref}\" — {clip(items[0].entry.get('description') or '', 110)}")
            continue
        names = ", ".join(f"\"{m.ref}\"" for m in items[:per_pack])
        more = f" (+{len(items) - per_pack} more)" if len(items) > per_pack else ""
        lines.append(f"{head}, {len(items)} models: {names}{more}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _size(path: Path) -> str:
    n = float(path.stat().st_size)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "?"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"Search the user's 3D model library ({LIBRARY_DIR}).")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="Every pack, one line each.")
    show = sub.add_parser("show", help="Every model of one pack, or one model.")
    show.add_argument("ref", help="A pack name, or lib:<pack>/<name>.")
    find = sub.add_parser("search", help="Rank models against free text.")
    find.add_argument("text", nargs="+")
    find.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)

    if not LIBRARY_DIR.is_dir():
        print(f"No library at {LIBRARY_DIR}", file=sys.stderr)
        return 1
    if args.command == "list":
        by_pack: dict[str, list[Model]] = {}
        for m in models():
            by_pack.setdefault(m.pack, []).append(m)
        for pack, items in by_pack.items():
            print(f"{pack:<28} {len(items):>4}  {items[0].pack_kind:<16} {items[0].pack_title}")
        print(f"\n{len(models())} models in {len(by_pack)} packs at {LIBRARY_DIR}")
    elif args.command == "show":
        one = resolve(args.ref) if "/" in args.ref else None
        items = [one] if one else pack_models(args.ref.removeprefix(PREFIX))
        if not items:
            print(f"Nothing called {args.ref!r}. Try: python mesh_library.py search {args.ref}", file=sys.stderr)
            return 1
        for m in items:
            print(f"{m.ref:<50} {_size(m.path):>9}  {m.describe(110)}")
            if one:
                print(f"  file   {m.path.relative_to(HERE).as_posix() if HERE in m.path.parents else m.path}")
                if m.clips:
                    print(f"  clips  {', '.join(m.clips)}")
                manifest = load_manifest(m.pack_dir)
                if manifest.get("license"):
                    print(f"  licence {manifest['license']}")
    elif args.command == "search":
        for score, m in search(" ".join(args.text), limit=args.limit):
            print(f"{score:5.1f}  {m.ref:<50} {m.describe(90)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
