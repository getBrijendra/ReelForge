"""The reusable 3D asset library behind ``3d_models`` frames.

Every procedural subject built for a 3D frame (a laptop, a mug, a temple, a
rocket) used to live only in that frame's ``app.js`` inside a ``project-*``
folder, and those folders are gitignored and cleaned out.  This library keeps
them: each asset is one ES module under ``generated-assets/3d/`` with a
``meta`` block, and ``manifest.json`` indexes them so the planner, the build
plans and the next frame can find and reuse them.  Scenes are assets that
import other assets, so the library grows from props into whole sets.

    python asset_library.py list
    python asset_library.py search "morning chai at the desk"
    python asset_library.py show laptop
    python asset_library.py add project-x/3d_threejs/01/assets/oil-lamp.js --project project-x --frame 01
    python asset_library.py harvest project-x               # every 3d_threejs/*/assets/*.js + usage
    python asset_library.py sync                            # rebuild manifest.json from the modules
    python asset_library.py thumbs                          # preview.png for assets that lack one

Module contract (see generated-assets/3d/README.md): the file exports
``meta`` - a strict-JSON object literal with at least ``id``, ``name``,
``kind`` - and ``build(opts) -> {object, parts, framed, anchors, materials, ...}``.
"""

from __future__ import annotations

import argparse
import filecmp
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, Iterable

HERE = Path(__file__).resolve().parent
LIBRARY_DIR = HERE / "generated-assets" / "3d"
MANIFEST = LIBRARY_DIR / "manifest.json"
THUMB_SCRIPT = HERE / "render" / "asset_thumbnail.mjs"
PREVIEW_NAME = "preview.png"
KIND_DIRS = {"model": "models", "scene": "scenes", "effect": "effects"}
UNITS_PER_METRE = 40
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
# Library-owned bookkeeping: survives a sync, never read from a module's meta.
BOOKKEEPING = ("source", "added", "updated", "used_in", "preview")
META_RE = re.compile(r"export\s+const\s+meta\s*=\s*")
IMPORT_RE = re.compile(r"""@assets/(models|scenes|effects)/([a-z0-9-]+)/""")
STOPWORDS = {
    "a", "an", "and", "the", "of", "on", "in", "at", "to", "with", "for", "from",
    "is", "it", "its", "that", "this", "by", "as", "or", "be", "one", "two", "three",
    "into", "over", "under", "up", "out", "what", "moves", "parts", "colour", "colours",
    "color", "colors", "proportions", "small", "big", "large", "very", "each", "their",
}


class LibraryError(ValueError):
    pass


# ---------------------------------------------------------------------------
# reading modules and the manifest
# ---------------------------------------------------------------------------

def extract_meta(text: str, source: str = "module") -> dict[str, Any]:
    """Parse the ``export const meta = {...}`` object literal (strict JSON)."""
    match = META_RE.search(text)
    if not match:
        raise LibraryError(f"{source}: no `export const meta = {{...}}` block")
    start = text.find("{", match.end() - 1)
    depth, in_string, escape = 0, False, False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                literal = text[start:index + 1]
                break
    else:
        raise LibraryError(f"{source}: unbalanced braces in meta")
    try:
        meta = json.loads(literal)
    except json.JSONDecodeError as error:
        raise LibraryError(
            f"{source}: meta must be strict JSON (double-quoted keys, no trailing commas, "
            f"no comments): {error}"
        ) from error
    if not isinstance(meta, dict):
        raise LibraryError(f"{source}: meta is not an object")
    asset_id = str(meta.get("id") or "")
    if not ID_RE.match(asset_id):
        raise LibraryError(f"{source}: meta.id {asset_id!r} must be kebab-case a-z0-9, max 48 chars")
    if not meta.get("name"):
        raise LibraryError(f"{source}: meta.name is required")
    if meta.get("kind", "model") not in KIND_DIRS:
        raise LibraryError(f"{source}: meta.kind must be one of {', '.join(KIND_DIRS)}")
    if not re.search(r"export\s+(async\s+)?function\s+build\b|export\s+const\s+build\b", text):
        raise LibraryError(f"{source}: no exported build() function")
    return meta


def load_manifest() -> dict[str, Any]:
    if MANIFEST.is_file():
        try:
            data = json.loads(MANIFEST.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("assets"), list):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {"version": 1, "units_per_metre": UNITS_PER_METRE, "assets": []}


def save_manifest(manifest: dict[str, Any]) -> None:
    manifest["assets"].sort(key=lambda entry: (list(KIND_DIRS).index(entry.get("kind", "model")), entry["id"]))
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def assets() -> list[dict[str, Any]]:
    return load_manifest()["assets"]


def get(asset_id: str) -> dict[str, Any] | None:
    return next((entry for entry in assets() if entry["id"] == asset_id), None)


def module_files() -> list[Path]:
    """``<kind dir>/<id>/<id>.js`` for every kind; other .js files in an asset
    folder are helpers of that asset and are not indexed on their own."""
    found = []
    for kind_dir in KIND_DIRS.values():
        root = LIBRARY_DIR / kind_dir
        if root.is_dir():
            found += [folder / f"{folder.name}.js" for folder in sorted(root.iterdir())
                      if (folder / f"{folder.name}.js").is_file()]
    return found


def _entry_from_meta(meta: dict[str, Any], module: Path) -> dict[str, Any]:
    size = meta.get("size")
    entry = {
        "id": meta["id"],
        "name": meta["name"],
        "kind": meta.get("kind", "model"),
        "version": int(meta.get("version") or 1),
        "description": str(meta.get("description") or ""),
        "tags": [str(tag).lower() for tag in meta.get("tags") or []],
        "module": module.relative_to(LIBRARY_DIR).as_posix(),
        "size": size if isinstance(size, list) else None,
        "size_m": [round(float(v) / UNITS_PER_METRE, 3) for v in size] if isinstance(size, list) else None,
        "parts": list(meta.get("parts") or []),
        "anchors": list(meta.get("anchors") or []),
        "params": meta.get("params") or {},
        "api": list(meta.get("api") or []),
        "uses": list(meta.get("uses") or []),
    }
    preview = module.parent / PREVIEW_NAME
    if preview.is_file():
        entry["preview"] = preview.relative_to(LIBRARY_DIR).as_posix()
    return entry


def validate(manifest: dict[str, Any]) -> list[str]:
    """Missing modules, dangling ``uses`` and dependency cycles."""
    problems = []
    by_id = {entry["id"]: entry for entry in manifest["assets"]}
    for entry in manifest["assets"]:
        if not (LIBRARY_DIR / entry["module"]).is_file():
            problems.append(f"{entry['id']}: module {entry['module']} is missing")
        for dep in entry.get("uses") or []:
            if dep not in by_id:
                problems.append(f"{entry['id']}: uses unknown asset {dep!r}")

    def visit(asset_id: str, trail: tuple[str, ...]) -> None:
        if asset_id in trail:
            problems.append("dependency cycle: " + " -> ".join(trail + (asset_id,)))
            return
        for dep in (by_id.get(asset_id) or {}).get("uses") or []:
            visit(dep, trail + (asset_id,))

    for asset_id in by_id:
        visit(asset_id, ())
    return sorted(set(problems))


def sync() -> tuple[dict[str, Any], list[str]]:
    """Rebuild manifest entries from the modules on disk, keeping bookkeeping."""
    old = {entry["id"]: entry for entry in load_manifest()["assets"]}
    manifest = load_manifest()
    manifest["assets"] = []
    problems = []
    for module in module_files():
        try:
            meta = extract_meta(module.read_text(encoding="utf-8"), module.relative_to(LIBRARY_DIR).as_posix())
        except LibraryError as error:
            problems.append(str(error))
            continue
        if meta["id"] != module.stem:
            problems.append(f"{module.relative_to(LIBRARY_DIR).as_posix()}: meta.id {meta['id']!r} must match the file name")
            continue
        entry = _entry_from_meta(meta, module)
        for key in BOOKKEEPING:
            if key in old.get(entry["id"], {}) and key not in entry:
                entry[key] = old[entry["id"]][key]
        entry.setdefault("added", str(date.today()))
        entry.setdefault("used_in", [])
        manifest["assets"].append(entry)
    manifest["units_per_metre"] = UNITS_PER_METRE
    problems += validate(manifest)
    save_manifest(manifest)
    return manifest, problems


# ---------------------------------------------------------------------------
# adding: one module, or everything a project's frames contributed
# ---------------------------------------------------------------------------

def add(module: Path, *, project: str | None = None, frame: str | None = None,
        replace: bool = False) -> tuple[str, str]:
    """Copy a module (and the files its meta lists) into the library.

    Returns ``(id, status)`` where status is added / updated / unchanged.
    An existing asset is only overwritten when meta.version is higher or
    ``replace`` is set; the previous file is kept under ``history/``.
    """
    module = module.resolve()
    text = module.read_text(encoding="utf-8")
    meta = extract_meta(text, str(module))
    kind_dir = KIND_DIRS[meta.get("kind", "model")]
    target_dir = LIBRARY_DIR / kind_dir / meta["id"]
    target = target_dir / f"{meta['id']}.js"
    existing = get(meta["id"])
    if existing and (LIBRARY_DIR / existing["module"]).resolve() != target.resolve():
        raise LibraryError(f"{meta['id']}: already in the library as a {existing['kind']} ({existing['module']})")
    status = "added"
    if target.is_file():
        if filecmp.cmp(module, target, shallow=False):
            status = "unchanged"
        else:
            current = extract_meta(target.read_text(encoding="utf-8"), str(target))
            if int(meta.get("version") or 1) <= int(current.get("version") or 1) and not replace:
                raise LibraryError(
                    f"{meta['id']}: library already has version {current.get('version', 1)}; "
                    "bump meta.version in the new module or pass --replace"
                )
            history = target_dir / "history"
            history.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, history / f"{meta['id']}.v{current.get('version', 1)}.js")
            status = "updated"
    if status != "unchanged":
        target_dir.mkdir(parents=True, exist_ok=True)
        if module != target.resolve():
            shutil.copy2(module, target)
        for extra in meta.get("files") or []:
            source = (module.parent / extra).resolve()
            if not source.is_file():
                raise LibraryError(f"{meta['id']}: meta.files entry {extra!r} not found beside the module")
            destination = (target_dir / extra).resolve()
            if target_dir.resolve() not in destination.parents:
                raise LibraryError(f"{meta['id']}: meta.files entry {extra!r} leaves the asset folder")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

    manifest, _ = sync()
    entry = next(entry for entry in manifest["assets"] if entry["id"] == meta["id"])
    if project and status == "added":
        entry["source"] = {"project": project, "frame": frame, "date": str(date.today())}
    if status == "updated":
        entry["updated"] = str(date.today())
    if project:
        _record_use(entry, project, frame)
    save_manifest(manifest)
    return meta["id"], status


def _record_use(entry: dict[str, Any], project: str, frame: str | None) -> bool:
    uses = entry.setdefault("used_in", [])
    if any(use.get("project") == project and use.get("frame") == frame for use in uses):
        return False
    uses.append({"project": project, "frame": frame, "date": str(date.today())})
    return True


def imported_ids(files: Iterable[Path]) -> set[str]:
    """Asset ids a frame's page imports through the ``@assets/`` map."""
    found = set()
    for path in files:
        try:
            found.update(match.group(2) for match in IMPORT_RE.finditer(path.read_text(encoding="utf-8")))
        except OSError:
            continue
    return found


def harvest(project: Path, frame_ids: Iterable[str] | None = None, *, replace: bool = False,
            quiet: bool = False) -> dict[str, list]:
    """Pull every ``3d_threejs/<id>/assets/*.js`` of a project into the library
    and record which library assets each frame's page imports."""
    project = project.resolve()
    plans = project / "3d_threejs"
    wanted = set(frame_ids) if frame_ids else None
    report: dict[str, list] = {"added": [], "updated": [], "unchanged": [], "used": [], "errors": []}
    if not plans.is_dir():
        return report
    for frame_dir in sorted(path for path in plans.iterdir() if path.is_dir()):
        if wanted and frame_dir.name not in wanted:
            continue
        contributed = sorted((frame_dir / "assets").glob("*.js")) if (frame_dir / "assets").is_dir() else []
        for module in contributed:
            if not META_RE.search(module.read_text(encoding="utf-8")):
                continue   # a plain helper module of the frame, not an asset
            try:
                asset_id, status = add(module, project=project.name, frame=frame_dir.name, replace=replace)
                report[status].append(asset_id)
            except LibraryError as error:
                report["errors"].append(str(error))
        manifest = load_manifest()
        by_id = {entry["id"]: entry for entry in manifest["assets"]}
        pages = [path for path in frame_dir.rglob("*.js")]
        changed = False
        for asset_id in sorted(imported_ids(pages)):
            if asset_id in by_id and _record_use(by_id[asset_id], project.name, frame_dir.name):
                report["used"].append(f"{asset_id}@{frame_dir.name}")
                changed = True
        if changed:
            save_manifest(manifest)
    if not quiet:
        for key in ("added", "updated", "used"):
            if report[key]:
                print(f"library {key:<9} {', '.join(report[key])}")
        for error in report["errors"]:
            print(f"library error     {error}", file=sys.stderr)
    return report


# ---------------------------------------------------------------------------
# finding: what the planner and plan.md see
# ---------------------------------------------------------------------------

def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    out = []
    for word in words:
        if word in STOPWORDS or len(word) < 3:
            continue
        out.append(word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word)
    return out


def search(text: str, *, limit: int = 5, kinds: Iterable[str] | None = None) -> list[tuple[float, dict[str, Any]]]:
    """Rank assets by overlap with free text (subject, brief, title)."""
    query = set(_tokens(text))
    lowered = " " + " ".join(re.findall(r"[a-z0-9]+", text.lower())) + " "
    if not query:
        return []
    ranked = []
    for entry in assets():
        if kinds and entry.get("kind") not in kinds:
            continue
        score = 0.0
        score += 3.0 * len(query & set(_tokens(entry["id"].replace("-", " ") + " " + entry["name"])))
        for tag in entry.get("tags") or []:
            tag_words = _tokens(tag)
            if not tag_words:
                continue
            if len(tag_words) > 1 and f" {' '.join(re.findall(r'[a-z0-9]+', tag))} " in lowered:
                score += 3.0
            elif query & set(tag_words):
                score += 2.0
        score += 0.5 * len(query & set(_tokens(entry.get("description") or "")))
        if entry.get("kind") == "scene" and score:
            score += 0.5 * sum(1 for dep in entry.get("uses") or [] if dep in query)
        if score > 0:
            ranked.append((score, entry))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return ranked[:limit]


def clip(text: str, limit: int) -> str:
    """Shorten at a word boundary."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def catalog_lines(limit: int = 40) -> list[str]:
    """One line per asset for a planner prompt."""
    lines = []
    for entry in assets()[:limit]:
        uses = f" (uses {', '.join(entry['uses'])})" if entry.get("uses") else ""
        lines.append(f"  - \"{entry['id']}\" [{entry['kind']}] {entry['name']}: {clip(entry['description'], 160)}{uses}")
    return lines


# ---------------------------------------------------------------------------
# thumbnails
# ---------------------------------------------------------------------------

def thumbs(ids: Iterable[str] | None = None, *, force: bool = False, browser: str | None = None) -> int:
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is not on PATH.")
    wanted = set(ids or [])
    jobs = []
    for entry in assets():
        if wanted and entry["id"] not in wanted:
            continue
        out = (LIBRARY_DIR / entry["module"]).parent / PREVIEW_NAME
        if out.is_file() and not force and not wanted:
            continue
        jobs.append(f"{entry['id']}={out}")
    if not jobs:
        print("every asset already has a preview (pass ids or --force to redo)")
        return 0
    command = [node, str(THUMB_SCRIPT), str(LIBRARY_DIR), *jobs] + (["--browser", browser] if browser else [])
    code = subprocess.run(command).returncode
    sync()
    return code


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_entry(entry: dict[str, Any]) -> None:
    print(f"{entry['id']}  ({entry['kind']} v{entry.get('version', 1)})  {entry['name']}")
    print(f"  {entry.get('description', '')}")
    print(f"  module   generated-assets/3d/{entry['module']}")
    print(f"  import   import {{ build }} from '@assets/{entry['module']}';")
    if entry.get("size"):
        print(f"  size     {entry['size']} units  ({entry.get('size_m')} m at {UNITS_PER_METRE} units/m)")
    for key in ("tags", "parts", "anchors", "api", "uses"):
        if entry.get(key):
            print(f"  {key:<8} {', '.join(entry[key])}")
    for name, spec in (entry.get("params") or {}).items():
        print(f"  param    {name} = {json.dumps(spec.get('default'))}  {spec.get('doc', '')}")
    if entry.get("source"):
        print(f"  source   {entry['source'].get('project')} frame {entry['source'].get('frame')} ({entry['source'].get('date')})")
    if entry.get("used_in"):
        print(f"  used in  " + ", ".join(f"{u['project']}/{u.get('frame')}" for u in entry["used_in"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reusable Three.js asset library for 3d_models frames.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="Every asset, one line each.")
    show = sub.add_parser("show", help="Full entry of one asset.")
    show.add_argument("id")
    find = sub.add_parser("search", help="Rank assets against free text.")
    find.add_argument("text", nargs="+")
    find.add_argument("--limit", type=int, default=8)
    adding = sub.add_parser("add", help="Copy one module into the library.")
    adding.add_argument("module")
    adding.add_argument("--project")
    adding.add_argument("--frame")
    adding.add_argument("--replace", action="store_true", help="Overwrite even without a version bump (old file kept in history/).")
    reap = sub.add_parser("harvest", help="Add a project's 3d_threejs/*/assets/*.js and record which assets its frames import.")
    reap.add_argument("project")
    reap.add_argument("--only", help="Comma-separated frame ids.")
    reap.add_argument("--replace", action="store_true")
    sub.add_parser("sync", help="Rebuild manifest.json from the modules on disk.")
    sub.add_parser("validate", help="Check modules, uses and cycles.")
    shots = sub.add_parser("thumbs", help="Render preview.png via headless Chrome/Edge.")
    shots.add_argument("ids", nargs="*")
    shots.add_argument("--force", action="store_true")
    shots.add_argument("--browser")
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            for entry in assets():
                uses = f"  <- {', '.join(entry['uses'])}" if entry.get("uses") else ""
                used = len(entry.get("used_in") or [])
                print(f"{entry['id']:<24} {entry['kind']:<7} v{entry.get('version', 1):<3} used {used:<3} {entry['name']}{uses}")
            print(f"\n{len(assets())} assets in {LIBRARY_DIR}")
        elif args.command == "show":
            entry = get(args.id)
            if not entry:
                raise SystemExit(f"No asset {args.id!r}. Try: python asset_library.py search {args.id}")
            _print_entry(entry)
        elif args.command == "search":
            for score, entry in search(" ".join(args.text), limit=args.limit):
                print(f"{score:5.1f}  {entry['id']:<24} {entry['kind']:<7} {entry['name']}")
        elif args.command == "add":
            asset_id, status = add(Path(args.module), project=args.project, frame=args.frame, replace=args.replace)
            print(f"{asset_id}: {status}")
        elif args.command == "harvest":
            frames = [value.strip() for value in args.only.split(",")] if args.only else None
            report = harvest(Path(args.project), frames, replace=args.replace)
            if not any(report.values()):
                print("nothing to harvest (no 3d_threejs/*/assets/*.js with a meta block, no @assets/ imports)")
            return 1 if report["errors"] else 0
        elif args.command == "sync":
            manifest, problems = sync()
            print(f"{len(manifest['assets'])} assets -> {MANIFEST}")
            for problem in problems:
                print(f"  ! {problem}", file=sys.stderr)
            return 1 if problems else 0
        elif args.command == "validate":
            problems = validate(load_manifest())
            for problem in problems:
                print(f"  ! {problem}", file=sys.stderr)
            print("ok" if not problems else f"{len(problems)} problem(s)")
            return 1 if problems else 0
        elif args.command == "thumbs":
            return thumbs(args.ids, force=args.force, browser=args.browser)
    except LibraryError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
