"""Rights audit, metadata scrub and upload-copy clean-up for a finished project.

Four subcommands, each safe to rerun:

    python sanitize_media.py audit project-day40      # rights_report.json; exit 2 when blocked
    python sanitize_media.py scrub project-day40      # strip tags from video.mp4 + thumbnails
    python sanitize_media.py scrub some/file.jpg      # ...or from any file
    python sanitize_media.py text  project-day40      # tidy upload_artifacts.json, add credits
    python sanitize_media.py all   project-day40      # audit, scrub, text

audit
    Lists every asset the render actually uses (inspired_by_images photos,
    3D model files, sfx, music, narration, thumbnail source) with where it
    came from and under what licence, read from inspirations/images/
    credits.json, sfx/library.json and `<asset>.license.json` sidecars.
    Media with no known licence, or a non-commercial / no-derivatives one,
    blocks the project: Content ID matches the pixels and the audio, not
    the tags, so the only way to keep a claim off a video is to keep the
    asset out of it. CC-BY credits are collected for the description.

scrub
    Removes EXIF / XMP / PNG text chunks (GPS, camera, software, local
    paths) from images and every container / stream tag from audio and
    video (a stream copy, the picture and sound are untouched), then writes
    back only a clean title and audio language.

text
    Drops spam tags ("viral", "fyp", other platforms' names) and anything
    on the channel's blocklist, strips tracking parameters from links and
    markdown leftovers from the model, applies the channel's replacements,
    warns about placeholders, and appends the audit's credits.
    Channel rules: channels/<channel>/text_filters.json.

Deliberately NOT done: a third party's copyright or licence notice is never
removed from media that stays in the video (hiding ownership is itself an
infringement, 17 U.S.C. 1202), and AI provenance (C2PA, SynthID) is not
touched. YouTube asks for the "altered or synthetic content" flag on
realistic AI media; the audit says when that applies instead of hiding it.
Embedded coordinates do not reach an audience either: YouTube recommends by
viewer language and behaviour, so targeting lives in upload_artifacts.json
(language, publish hour, place in the copy), never in the files.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import common

PIPELINE_ROOT = Path(__file__).resolve().parent
REPORT_FILENAME = "rights_report.json"
ARTIFACT_FILENAME = "upload_artifacts.json"
CREDITS_MARKER = "Credits:"
MAX_DESCRIPTION = 5000
EXIT_BLOCKED = 2

# Statuses, in order of concern. The last two block the project.
OK, ATTRIBUTION, AUTHOR, UNKNOWN, RESTRICTED = "ok", "attribution", "author", "unknown", "restricted"
BLOCKING = (UNKNOWN, RESTRICTED)

# Licence strings that mean "ours" or "free without credit".
SELF_MADE = ("self-made", "self", "generated", "ai-generated", "original", "own", "procedural", "synth")
FREE_NO_CREDIT = ("cc0", "pd", "pdm", "public-domain", "pexels", "pixabay")
# Web searches return any image at all; no licence there means someone's photo.
SEARCH_ENGINES = ("google", "bing")

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MEDIA_SUFFIXES = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".m4a", ".mp3", ".wav", ".aac"}
# Pillow `info` keys that are rendering hints, not metadata; everything else goes.
KEEP_IMAGE_INFO = {
    "icc_profile", "dpi", "gamma", "transparency", "srgb", "aspect", "jfif", "jfif_version",
    "jfif_density", "jfif_unit", "progressive", "progression", "adobe", "adobe_transform",
}
# ISO 639-1 -> 639-2 for the audio stream's language tag.
LANGUAGE_639_2 = {
    "hi": "hin", "en": "eng", "mr": "mar", "ta": "tam", "te": "tel", "bn": "ben", "gu": "guj",
    "kn": "kan", "ml": "mal", "pa": "pan", "ur": "urd", "ja": "jpn", "es": "spa", "fr": "fra",
    "de": "deu", "pt": "por", "id": "ind",
}

# Tags that say nothing about the video, or name another platform. YouTube's
# spam policy treats them as misleading metadata, which is what actually
# costs reach; a brand tag on a video that is not about the brand is the same.
SPAM_TAGS = {
    "viral", "viralvideo", "viralshorts", "trending", "trend", "fyp", "foryou", "foryoupage",
    "explore", "explorepage", "subscribe", "like", "likeforlike", "follow", "followme",
    "tiktok", "reels", "instagram", "instareels", "youtube", "youtuber",
}
TRACKING_PARAMS = re.compile(r"^(utm_\w+|fbclid|gclid|dclid|msclkid|igshid|si|feature|ref_src)$", re.I)
URL = re.compile(r"https?://[^\s)\]>\"']+")
# Model leftovers worth a human look; they are not guessed at.
PLACEHOLDERS = (
    (re.compile(r"\[(?:insert|your|link|placeholder|add)[^\]]*\]", re.I), "placeholder in brackets"),
    (re.compile(r"\bas an ai\b|\bi am an ai\b|\blanguage model\b", re.I), "AI self-reference"),
    (re.compile(r"\b(?:TODO|TBD|lorem ipsum)\b"), "unfinished text"),
)


@dataclass
class Asset:
    path: str
    kind: str          # image | audio | model | video
    used_by: str
    status: str
    license: str
    source: str
    attribution: str = ""
    note: str = ""


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def project_folder(name: str) -> Path:
    path = Path(name)
    folder = path if path.is_dir() else PIPELINE_ROOT / name
    if not folder.is_dir():
        raise SystemExit(f"project folder not found: {name}")
    return folder.resolve()


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"warning: {path} is not valid JSON: {exc}", file=sys.stderr)
        return default


def rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return str(path)


def ffmpeg_exe(override: str | None = None) -> str:
    if override:
        return override
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError as exc:
        raise SystemExit(
            "No ffmpeg found. Either put ffmpeg on PATH or run:\n"
            "  .venv\\Scripts\\python.exe -m pip install imageio-ffmpeg"
        ) from exc
    return imageio_ffmpeg.get_ffmpeg_exe()


def classify(license_text: str, source: str = "") -> tuple[str, str]:
    """(status, note) for a licence string as the fetchers record it."""
    text = re.sub(r"[\s_]+", "-", str(license_text or "").strip().lower())
    tokens = set(re.split(r"[-/.]", text))
    if not text or text in ("unknown", "none", "?"):
        if str(source).lower() in SEARCH_ENGINES:
            return RESTRICTED, f"{source} search result with no licence: assume all rights reserved"
        return UNKNOWN, "no licence recorded; add a <file>.license.json sidecar or replace it"
    if any(text.startswith(word) for word in SELF_MADE):
        return OK, ""
    if "nc" in tokens or "nd" in tokens:
        return RESTRICTED, "non-commercial / no-derivatives licence: not usable in a monetised, edited video"
    if any(text.startswith(word) or word in tokens for word in FREE_NO_CREDIT):
        return OK, ""
    if "by" in tokens:
        note = "share-alike: credit the licence too" if "sa" in tokens else ""
        return ATTRIBUTION, note
    return UNKNOWN, f"unrecognised licence {license_text!r}: check it by hand"


def sidecar(path: Path) -> dict | None:
    """`<file>.license.json`, or license.json / LICENSE* inside a folder."""
    candidates = [path.with_name(path.name + ".license.json")]
    if path.is_dir():
        candidates += [path / "license.json", path / "credits.json"]
    for candidate in candidates:
        data = read_json(candidate)
        if isinstance(data, dict) and data.get("license"):
            return data
    if path.is_dir():
        for text_file in sorted(path.glob("LICENSE*")) + sorted(path.glob("license*.txt")):
            text = text_file.read_text(encoding="utf-8", errors="replace")[:4000]
            match = re.search(r"\bCC[\s-]*(?:0|BY(?:[\s-]*(?:NC|ND|SA))*)(?:[\s-]*\d\.\d)?", text, re.I)
            return {"license": match.group(0) if match else "unknown",
                    "attribution": text.strip().splitlines()[0][:200] if text.strip() else ""}
    return None


def asset_from(path: Path, root: Path, kind: str, used_by: str,
               record: dict | None, default_license: str = "", default_source: str = "") -> Asset:
    record = sidecar(path) or record or {}
    license_text = str(record.get("license") or default_license)
    source = str(record.get("source") or default_source)
    status, note = classify(license_text, source)
    attribution = str(record.get("attribution") or "").strip()
    if status == ATTRIBUTION and not attribution:
        creator = str(record.get("creator") or "unknown")
        title = str(record.get("title") or path.stem)
        attribution = f"\"{title}\" by {creator}, {license_text}"
        if record.get("page_url") or record.get("url"):
            attribution += f" ({record.get('page_url') or record.get('url')})"
    if not path.exists():
        note = (note + "; " if note else "") + "file missing"
    return Asset(rel(path, root), kind, used_by, status, license_text or "unknown",
                 source, attribution if status == ATTRIBUTION else "", note)


# --------------------------------------------------------------------------- #
# audit
# --------------------------------------------------------------------------- #


def frame_images(frame: dict) -> list[str]:
    raw = frame.get("images", frame.get("image", frame.get("source")))
    items = raw if isinstance(raw, list) else [raw] if raw else []
    out = []
    for item in items:
        name = item.get("file") or item.get("image") or item.get("source") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            out.append(name.replace("\\", "/"))
    return out


def collect_assets(project: Path, extra_media: list[Path]) -> tuple[list[Asset], dict]:
    """Every asset the render uses, and what the synthetic-media flag hangs on."""
    assets: list[Asset] = []
    synthetic = {"ai_voice": False, "ai_images": 0, "ai_thumbnail": False}
    plan = read_json(project / "diagrams.json", {}) or {}
    frames = plan.get("frames") or []

    image_root = project / "inspirations" / "images"
    credits = {c.get("file"): c for c in (read_json(image_root / "credits.json", {}) or {}).get("images") or []
               if isinstance(c, dict)}
    for frame in frames:
        kind = frame.get("type")
        label = f"frame {frame.get('id')}"
        if kind == "inspired_by_images":
            for name in frame_images(frame):
                record = credits.get(name) or credits.get(Path(name).name)
                assets.append(asset_from(image_root / name, project, "image", label, record))
        elif kind == "ai_generated_images":
            synthetic["ai_images"] += 1
        elif kind == "3d_models" and not frame.get("procedural") and frame.get("model"):
            folder = project / "inspirations" / "3d_models" / str(frame["model"])
            assets.append(asset_from(folder, project, "model", label, None))

    cues = (read_json(project / "sfx_cues.json", {}) or {}).get("cues") or []
    library = (read_json(PIPELINE_ROOT / "sfx" / "library.json", {}) or {}).get("files") or {}
    seen: set[str] = set()
    for cue in cues:
        key = f"{cue.get('kind')}/{cue.get('file')}"
        if not cue.get("file") or key in seen:
            continue
        seen.add(key)
        assets.append(asset_from(PIPELINE_ROOT / "sfx" / key, PIPELINE_ROOT, "audio",
                                 f"sfx {cue.get('kind')}", library.get(key)))

    takes = [p for p in (project / "takes").glob("*") if p.suffix.lower() in MEDIA_SUFFIXES
             and p.name != "take_normalised.mp4"] if (project / "takes").is_dir() else []
    for take in takes:
        assets.append(Asset(rel(take, project), "video", "talking head take", AUTHOR,
                            "author's own recording", "author"))
    if not takes and (project / "audio_output.wav").is_file():
        synthetic["ai_voice"] = True
        assets.append(Asset("audio_output.wav", "audio", "narration", OK, "ai-generated", "Gemini TTS"))
    if (project / "background_music.wav").is_file():
        assets.append(Asset("background_music.wav", "audio", "music", OK, "self-made",
                            "make_background_music.py (rule-based synthesis)"))
    for path in extra_media:
        assets.append(asset_from(path, project, "audio", "extra media", None))

    artifacts = read_json(project / ARTIFACT_FILENAME, {}) or {}
    thumbnail = artifacts.get("thumbnail") or {}
    strategy = thumbnail.get("strategy")
    if strategy == "ai_generated" or any(
            (alt or {}).get("strategy") == "ai_generated" for alt in thumbnail.get("alternates") or []):
        synthetic["ai_thumbnail"] = True
    if strategy == "inspiration_image":
        for path in sorted((project / "inspirations" / "thumbnail").glob("*")):
            if path.suffix.lower() in IMAGE_SUFFIXES:
                record = sidecar(path)
                asset = asset_from(path, project, "image", "thumbnail", record)
                if record is None:
                    asset.status, asset.license = AUTHOR, "author-supplied"
                    asset.note = "put there by hand; make sure you own it or add a .license.json"
                assets.append(asset)
    return assets, synthetic


def synthetic_advice(synthetic: dict, flagged: bool) -> str:
    realistic = synthetic["ai_images"] or synthetic["ai_thumbnail"]
    if realistic and not flagged:
        return ("AI images are in this video or its thumbnail. If any look like a real person, place or event, tick "
                "YouTube's 'altered or synthetic content' box (upload.altered_or_synthetic_content); "
                "stylised art does not need it.")
    if synthetic["ai_voice"] and not realistic:
        return ("AI narration over animated frames: YouTube does not ask for the flag unless the voice "
                "imitates a real person.")
    return ""


def audit(project: Path, extra_media: list[Path], allow_unlicensed: bool) -> dict:
    assets, synthetic = collect_assets(project, extra_media)
    artifacts = read_json(project / ARTIFACT_FILENAME, {}) or {}
    flagged = bool((artifacts.get("upload") or {}).get("altered_or_synthetic_content"))
    blocking = [a for a in assets if a.status in BLOCKING]
    report = {
        "project": project.name,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "blocked": bool(blocking) and not allow_unlicensed,
        "counts": {s: sum(a.status == s for a in assets) for s in (OK, ATTRIBUTION, AUTHOR, UNKNOWN, RESTRICTED)},
        "attributions": sorted({a.attribution for a in assets if a.attribution}),
        "synthetic": {**synthetic, "flagged": flagged, "advice": synthetic_advice(synthetic, flagged)},
        "assets": [asdict(a) for a in assets],
    }
    (project / REPORT_FILENAME).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")

    print(f"audit       {len(assets)} asset(s): " + ", ".join(f"{n} {s}" for s, n in report["counts"].items() if n))
    for asset in assets:
        if asset.status != OK:
            print(f"  {asset.status:11s} {asset.path}  [{asset.used_by}] {asset.license}"
                  + (f" - {asset.note}" if asset.note else ""))
    if report["synthetic"]["advice"]:
        print(f"  synthetic  {report['synthetic']['advice']}")
    if blocking:
        verdict = "reported only (--allow-unlicensed)" if allow_unlicensed else "BLOCKED"
        print(f"audit       {verdict}: replace or license the {len(blocking)} asset(s) above. "
              f"Content ID matches the media itself, stripping its tags does not help.")
    print(f"report      {project / REPORT_FILENAME}")
    return report


# --------------------------------------------------------------------------- #
# scrub
# --------------------------------------------------------------------------- #


def scrub_image(path: Path) -> str:
    from PIL import Image

    with Image.open(path) as image:
        image.load()
        dirty = sorted(k for k in image.info if k not in KEEP_IMAGE_INFO)
        exif = image.getexif()
        if not dirty and not len(exif):
            return "clean"
        fmt = image.format
        keep = {k: image.info[k] for k in ("icc_profile", "dpi", "transparency") if k in image.info}
        tmp = path.with_name(path.stem + ".scrub" + path.suffix)
        if fmt == "JPEG":
            # "keep" reuses the original quantisation, so nothing is re-degraded.
            image.save(tmp, "JPEG", quality="keep", subsampling="keep", **keep)
        elif fmt == "WEBP":
            image.save(tmp, "WEBP", lossless=True, **keep)
        else:
            image.save(tmp, fmt or "PNG", **keep)
    os.replace(tmp, path)
    return "removed " + ", ".join(dirty + (["exif"] if len(exif) and "exif" not in dirty else []))


def scrub_media(path: Path, ffmpeg: str, title: str | None, language: str | None,
                verbose: bool = False) -> str:
    tmp = path.with_name(path.stem + ".scrub" + path.suffix)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
           "-map", "0", "-c", "copy", "-map_metadata", "-1", "-map_chapters", "-1",
           "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    if title:
        cmd += ["-metadata", f"title={title}"]
    code = LANGUAGE_639_2.get((language or "").split("-")[0].lower())
    if code:
        cmd += ["-metadata:s:a", f"language={code}"]
    if path.suffix.lower() in (".mp4", ".m4v", ".mov", ".m4a"):
        cmd += ["-movflags", "+faststart"]
    cmd.append(str(tmp))
    if verbose:
        print("    " + " ".join(cmd))
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed on {path.name}: {result.stderr.strip()[-400:]}")
    os.replace(tmp, path)
    return "tags cleared" + (f", title set, audio language {code}" if title and code else "")


def scrub(targets: list[Path], ffmpeg: str, title: str | None, language: str | None,
          verbose: bool = False) -> None:
    for path in targets:
        if not path.is_file():
            print(f"  skip       {path.name} (not there yet)")
            continue
        suffix = path.suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            result = scrub_image(path)
        elif suffix in MEDIA_SUFFIXES:
            result = scrub_media(path, ffmpeg, title, language, verbose)
        else:
            result = "skipped (unknown type)"
        print(f"  scrub      {path.name}: {result}")


def project_targets(project: Path, video_name: str) -> list[Path]:
    """What gets published: the video and every thumbnail variant."""
    return [project / video_name] + sorted(project.glob("thumbnail*.png")) + sorted(project.glob("thumbnail*.jpg"))


# --------------------------------------------------------------------------- #
# text
# --------------------------------------------------------------------------- #


def load_filters(channel: str | None) -> dict:
    filters = {"block_terms": [], "replace": {}, "spam_tags": sorted(SPAM_TAGS)}
    if channel:
        custom = read_json(PIPELINE_ROOT / "channels" / channel / "text_filters.json", {}) or {}
        filters["block_terms"] = [str(t) for t in custom.get("block_terms") or [] if str(t).strip()]
        filters["replace"] = {str(k): str(v) for k, v in (custom.get("replace") or {}).items() if str(k).strip()}
        filters["spam_tags"] += [str(t) for t in custom.get("spam_tags") or []]
        allow = {str(t).casefold() for t in custom.get("allow_tags") or []}
        filters["spam_tags"] = [t for t in filters["spam_tags"] if t.casefold() not in allow]
    return filters


def tag_key(tag: str) -> str:
    return re.sub(r"[\W_]+", "", tag.lstrip("#").casefold())


def strip_tracking(url: str) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)]
    return urlunsplit(parts._replace(query=urlencode(query)))


def replace_terms(text: str, replace: dict[str, str]) -> str:
    for old, new in replace.items():
        text = re.sub(re.escape(old), new, text, flags=re.I)
    return text


def clean_prose(text: str, replace: dict[str, str]) -> str:
    text = URL.sub(lambda m: strip_tracking(m.group(0)), text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = replace_terms(text, replace)
    return re.sub(r"[ \t]{2,}", " ", text)


def clean_tag_list(tags: list, filters: dict, dropped: list[str]) -> list[str]:
    spam = {tag_key(t) for t in filters["spam_tags"]}
    blocked = [tag_key(t) for t in filters["block_terms"]]
    out, seen = [], set()
    for tag in tags if isinstance(tags, list) else []:
        text = replace_terms(str(tag), filters["replace"]).strip()
        key = tag_key(text)
        if not key or key in seen:
            continue
        if key in spam or any(b and b in key for b in blocked):
            dropped.append(str(tag))
            continue
        seen.add(key)
        out.append(text)
    return out


def with_credits(description: str, attributions: list[str]) -> str:
    body = description.split("\n\n" + CREDITS_MARKER)[0].rstrip()
    if not attributions:
        return body
    section = CREDITS_MARKER + "\n" + "\n".join(f"- {a}" for a in attributions)
    room = MAX_DESCRIPTION - len(section) - 2
    return body[:room].rstrip() + "\n\n" + section


def clean_text(project: Path, channel: str | None, report: dict | None, dry_run: bool) -> None:
    path = project / ARTIFACT_FILENAME
    artifacts = read_json(path)
    if not isinstance(artifacts, dict):
        print(f"  skip       {path.name} (not there yet)")
        return
    before = json.dumps(artifacts, ensure_ascii=False, indent=2)
    filters = load_filters(channel or (artifacts.get("meta") or {}).get("channel") or os.environ.get("CHANNEL_NAME"))

    for key in ("title", "pinned_comment"):
        if isinstance(artifacts.get(key), str):
            artifacts[key] = clean_prose(artifacts[key], filters["replace"])
    for option in artifacts.get("title_options") or []:
        if isinstance(option, dict) and isinstance(option.get("title"), str):
            option["title"] = clean_prose(option["title"], filters["replace"])
    description = clean_prose(str(artifacts.get("description") or ""), filters["replace"])
    dropped: list[str] = []
    artifacts["hashtags"] = ["#" + t.lstrip("#") for t in clean_tag_list(artifacts.get("hashtags"), filters, dropped)]
    artifacts["tags"] = clean_tag_list(artifacts.get("tags"), filters, dropped)

    if report is not None:
        description = with_credits(description, report.get("attributions") or [])
        artifacts["rights"] = {
            "report": REPORT_FILENAME,
            "blocked": report.get("blocked"),
            "attributions": report.get("attributions") or [],
            "synthetic_advice": (report.get("synthetic") or {}).get("advice") or None,
        }
    artifacts["description"] = description

    warnings = []
    copy = "\n".join(str(artifacts.get(k) or "") for k in ("title", "description", "pinned_comment"))
    for pattern, label in PLACEHOLDERS:
        for match in pattern.finditer(copy):
            warnings.append(f"{label}: {match.group(0)!r}")
    for term in filters["block_terms"]:
        if re.search(re.escape(term), copy, re.I):
            warnings.append(f"blocked term in the copy (edit by hand, or add a replacement): {term!r}")

    after = json.dumps(artifacts, ensure_ascii=False, indent=2)
    for tag in dropped:
        print(f"  tag        dropped {tag!r}")
    for warning in warnings:
        print(f"  warning    {warning}")
    if before == after:
        print(f"  text       {path.name} already clean")
        return
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(), "before", "after", lineterm="", n=0)
    print("\n".join("    " + line for line in diff))
    if dry_run:
        print("  text       dry run, nothing written")
        return
    path.with_suffix(".json.bak").write_text(before + "\n", encoding="utf-8")
    path.write_text(after + "\n", encoding="utf-8")
    print(f"  text       wrote {path.name} (previous copy in {path.name}.bak)")


# --------------------------------------------------------------------------- #
# cli
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("audit", "scrub", "text", "all"))
    parser.add_argument("target", help="Project folder (or, for scrub, any image/audio/video file).")
    parser.add_argument("--video", default="video.mp4", help="Final video's name inside the project folder.")
    parser.add_argument("--extra-media", action="append", default=[], metavar="PATH",
                        help="Another file the render uses (e.g. talking-head music); audited too.")
    parser.add_argument("--allow-unlicensed", action="store_true",
                        help="Report unlicensed assets without failing.")
    parser.add_argument("--channel", help="Channel for text_filters.json. Default: upload_artifacts meta.")
    parser.add_argument("--dry-run", action="store_true", help="text: show the diff, write nothing.")
    parser.add_argument("--ffmpeg", help="Path to an ffmpeg binary. Default: PATH, then imageio-ffmpeg.")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    args = build_parser().parse_args(argv)

    target = Path(args.target)
    if args.command == "scrub" and target.is_file():
        scrub([target.resolve()], ffmpeg_exe(args.ffmpeg), None, None, args.verbose)
        return 0
    project = project_folder(args.target)
    print(f"project     {project}")
    extra = [Path(p) if Path(p).is_absolute() else PIPELINE_ROOT / p for p in args.extra_media]

    report = None
    if args.command in ("audit", "all"):
        report = audit(project, extra, args.allow_unlicensed)
        if report["blocked"]:
            return EXIT_BLOCKED
    # Text before scrub: the video's title tag is copied from the cleaned title.
    if args.command in ("text", "all"):
        if report is None:
            report = read_json(project / REPORT_FILENAME)
        clean_text(project, args.channel, report, args.dry_run)
    if args.command in ("scrub", "all"):
        artifacts = read_json(project / ARTIFACT_FILENAME, {}) or {}
        language = (artifacts.get("upload") or {}).get("default_language") or (artifacts.get("meta") or {}).get("language")
        scrub(project_targets(project, args.video), ffmpeg_exe(args.ffmpeg),
              artifacts.get("title"), language, args.verbose)
    return 0


if __name__ == "__main__":
    sys.exit(main())
