"""Create upload metadata and a thumbnail for a finished video project.

    python make_upload_artifacts.py project-day22
    python make_upload_artifacts.py project-day22 --thumbnail-strategy frame_composite
    python make_upload_artifacts.py project-day22 --overwrite

The publishing copy is saved as upload_artifacts.json in the project. A matching
thumbnail.png is built either from a new AI image or from a rendered diagram
frame, with the heading composed locally so image models never have to spell it.
thumbnail_b.png / thumbnail_c.png carry the alternative headlines, ready for
YouTube's thumbnail A/B test. AI art is preferred: most covers are generated,
and when the main one is not, thumbnail_b.png gets its own generated picture,
so at least one of the three always is.

Packaging is rotated per episode from playbook.py - content class, the three
title formulas, the triggers they stack, the thumbnail creative and device,
the description opening and the thumbnail layout - never what the channel's
last episodes used (counted in the channel database's technique_usage).

When the project came from the channel database (input.json names `channel`
and `content_id`), the copy is written from the channel's identity and the
idea's row - audience pain, teaching, core message, takeaway, avoid-list and
verified facts - and from the titles of the channel's other episodes, so it
stays in the channel's niche without repeating an earlier title. The packaging
rules follow YT_ALGO_OPT.md sections 3, 4, 8 and 10.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

import common
import make_images as image_generator
import make_video
import playbook


HERE = Path(__file__).resolve().parent
RENDER_DIR = HERE / "render"
THUMBNAIL_RENDERER = RENDER_DIR / "render_thumbnail.mjs"
ARTIFACT_FILENAME = "upload_artifacts.json"
THUMBNAIL_FILENAME = "thumbnail.png"
THUMBNAIL_VARIANTS = (
    "left-panel", "right-panel", "top-ribbon", "bottom-ribbon", "diagonal-panel",
)
THUMBNAIL_STRATEGIES = ("random", "ai_generated", "frame_composite", "inspiration_image")
# An image the author drops here is the thumbnail source, ahead of any frame
# or generated art: it is the one picture they chose for the cover.
THUMBNAIL_INSPIRATION_DIR = Path("inspirations") / "thumbnail"
THUMBNAIL_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
# A rendered diagram frame devotes roughly its top sixth to the kicker, title,
# subtitle and rule, and its bottom sixteenth to the footer and brand. Those
# are the bands a thumbnail must not inherit, since it writes its own headline.
FRAME_SOURCE_CROP = {"top": 0.15, "bottom": 0.075}

# YouTube's own limits: a 100-character title, a 5000-character description
# (the channel footer is appended after the body) and 500 characters of tags,
# which counts the separators. Only the first three hashtags show above the
# title, and a long tail of them reads as spam, so five is plenty.
MAX_TITLE = 100
MAX_DESCRIPTION_BODY = 4200
MAX_DESCRIPTION = 5000
MAX_HASHTAGS = 5
# Share of "random" covers that get generated art; the rest use a frame.
AI_THUMBNAIL_SHARE = 0.7
# YouTube only shows chapters when the first is 00:00, there are at least
# three, and each is at least ten seconds long.
MIN_CHAPTERS = 3
MIN_CHAPTER_SECONDS = 10
CHAPTERS_HEADING = "⏱️ Chapters"
MAX_TAG_CHARS = 450
# The stretch of narration a title has to be paid off in: the click is judged
# on whether the first 30 seconds deliver what the packaging promised.
OPENING_SECONDS = 30
SIBLINGS_IN_PROMPT = 12
# Tags that fit every video tell neither the viewer nor the micro-niche
# clustering what this one is about.
GENERIC_HASHTAGS = frozenset({
    "viral", "trending", "mustwatch", "explained", "watchnow", "youtube", "story",
    "fyp", "foryou", "foryoupage", "learnonyoutube", "youtubeshorts", "shortsvideo",
})
BLAND_TITLE_PHRASES = (
    "explained", "a deep dive", "deep dive into", "everything you need to know",
    "in this video", "the importance of",
)
PACKAGING_ANGLES = (
    "curiosity_gap", "stakes", "transformation", "contrarian", "confession", "awe", "outrage",
)

SYSTEM = """You are a sharp YouTube packaging editor who has titled thousands of
videos that won the click and kept the viewer satisfied afterwards. You write
copy that opens a curiosity gap in the first three words, names the specific
people and stakes the video is really about, and says nothing the narration
cannot back up - a click the video does not pay off is now punished harder
than a weak thumbnail. You keep every episode inside the channel's one niche.
Reply with exactly one JSON object and nothing else."""


def video_type(project: common.Project) -> str:
    value = str(project.brief.get("video_type") or "").strip().lower()
    if value:
        return value
    return "shorts" if video_aspect(project) == "9:16" else "full_length"


def video_aspect(project: common.Project) -> str:
    return project.default_aspect() if project.brief else "9:16"


def inspiration_thumbnail(project: common.Project) -> Path | None:
    """The author's own cover image, if one sits in inspirations/thumbnail/."""
    folder = project.folder / THUMBNAIL_INSPIRATION_DIR
    if not folder.is_dir():
        return None
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.lower() in THUMBNAIL_IMAGE_SUFFIXES:
            return path
    return None


def frame_options(project: common.Project) -> dict[str, dict]:
    """Return only rendered frames that can honestly become a thumbnail source."""
    plan_file = project.folder / "diagrams.json"
    plan: dict[str, Any] = {}
    if plan_file.is_file():
        try:
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    available: dict[str, Path] = {}
    diagrams = project.folder / "diagrams"
    if diagrams.is_dir():
        for path in sorted(diagrams.glob("*.mp4")):
            available[path.stem] = path
        # Prefer a poster when a clip also exists. It is cheaper and stable.
        for path in sorted(diagrams.glob("*.png")):
            if not path.stem.endswith("_thumbnail"):
                available[path.stem] = path
    result: dict[str, dict] = {}
    for frame in plan.get("frames") or []:
        if not isinstance(frame, dict):
            continue
        frame_id = str(frame.get("id") or "").strip()
        if frame_id and frame_id in available:
            result[frame_id] = {
                "id": frame_id,
                "type": str(frame.get("type") or "frame"),
                "title": str(frame.get("title") or ""),
                "path": available[frame_id],
            }
    for frame_id, path in available.items():
        result.setdefault(
            frame_id, {"id": frame_id, "type": "frame", "title": "", "path": path}
        )
    return result


# --------------------------------------------------------------------------- #
# channel database context
# --------------------------------------------------------------------------- #


def published_title(folder: Path) -> str:
    """The title an episode went out with, when its upload copy exists."""
    path = folder / ARTIFACT_FILENAME
    if not path.is_file():
        return ""
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("title") or "").strip()
    except (json.JSONDecodeError, AttributeError):
        return ""


def channel_context(project: common.Project, override: str | None = None) -> dict:
    """What the channel database knows about this episode, or {} without one.

    input.json names the channel and the content row make_script.py wrote the
    script from; a folder made before that is matched on folder_name. The
    other written episodes come back as siblings: titles not to repeat and
    candidates for the related-video link.
    """
    import channel_db as cdb   # beside this file; imported late so no DB is needed

    name = override or project.brief.get("channel") or os.environ.get("CHANNEL_NAME")
    if not name:
        return {}
    channel = cdb.normalise_channel(str(name))
    if not cdb.db_path(channel).is_file():
        return {}
    try:
        conn = cdb.connect(channel, create=False)
        try:
            settings = cdb.settings(conn)
            table = cdb.content_table(channel)
            rows = cdb.completed_topics(conn, channel) if cdb.table_exists(conn, table) else []
        finally:
            conn.close()
    except (sqlite3.Error, SystemExit) as exc:
        print(f"channel     database unreadable, writing without it: {exc}")
        return {}

    content_id = project.brief.get("content_id")
    row = next((r for r in rows if content_id is not None and str(r.get("id")) == str(content_id)), None)
    if row is None:
        row = next((r for r in rows if r.get(cdb.FOLDER_COLUMN) == project.folder.name), None) or {}

    siblings: list[dict] = []
    for other in sorted(rows, key=lambda r: str(r.get("completed_at") or ""), reverse=True):
        folder = str(other.get(cdb.FOLDER_COLUMN) or "").strip()
        if other is row or not folder or folder == project.folder.name:
            continue
        siblings.append({
            "folder": folder,
            "title": published_title(project.folder.parent / folder)
            or str(other.get("script_title") or other.get("title") or other.get("topic") or ""),
            "topic": str(other.get("topic") or ""),
            "status": str(other.get("pipeline_status") or ""),
        })
    return {
        "channel": channel,
        "content_id": row.get("id"),
        "settings": settings,
        "idea": cdb.brief_fields(row) if row else {},
        "draft": {
            key: row.get(key) for key in ("script_title", "thumbnail_text", "hook_used")
            if row and str(row.get(key) or "").strip() not in ("", "None")
        },
        "siblings": siblings[:SIBLINGS_IN_PROMPT],
    }


def recording_location(settings: dict) -> dict | None:
    """{"description", "latitude", "longitude"} from the channel's
    recording_location setting (an object, or just a place name)."""
    value = settings.get("recording_location")
    if isinstance(value, str) and value.strip():
        return {"description": value.strip()}
    if not isinstance(value, dict):
        return None
    out: dict = {}
    if str(value.get("description") or "").strip():
        out["description"] = str(value["description"]).strip()
    try:
        lat, lng = float(value["latitude"]), float(value["longitude"])
        if -90 <= lat <= 90 and -180 <= lng <= 180:
            out.update({"latitude": lat, "longitude": lng})
    except (KeyError, TypeError, ValueError):
        pass
    return out or None


def publish_window(settings: dict) -> dict | None:
    """Publish a few hours before the audience's peak so the first test wave
    meets a warm audience (YT_ALGO_OPT section 8)."""
    peak = str(settings.get("audience_peak_time") or "").strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", peak)
    if not match:
        return None
    try:
        lead = float(settings.get("publish_lead_hours") or 3)
    except (TypeError, ValueError):
        lead = 3.0
    minutes = (int(match[1]) * 60 + int(match[2]) - round(lead * 60)) % (24 * 60)
    return {
        "recommended_local_time": f"{minutes // 60:02d}:{minutes % 60:02d}",
        "timezone": str(settings.get("timezone") or "local"),
        "audience_peak_time": peak,
        "reason": f"{lead:g}h before the audience's peak, so the first test wave meets a warm audience",
    }


# --------------------------------------------------------------------------- #
# prompt
# --------------------------------------------------------------------------- #


def opening(project: common.Project) -> str:
    """The narration's first ~30 seconds: what the title has to be paid off by."""
    budget = int(project.chars_per_second * OPENING_SECONDS)
    lines: list[str] = []
    used = 0
    for line in project.script.splitlines():
        if used >= budget:
            break
        if line.strip():
            lines.append(line.strip())
            used += len(line.strip())
    return "\n".join(lines)


def chapter_timeline(project: common.Project) -> list[tuple[float, str]]:
    """(start second, frame title) for every frame of the cut, from the
    plan's timings. Empty when the plan has none yet."""
    plan_file = project.folder / "diagrams.json"
    try:
        frames = json.loads(plan_file.read_text(encoding="utf-8")).get("frames") or []
    except (OSError, json.JSONDecodeError, AttributeError):
        return []
    timeline, at = [], 0.0
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        label = short_text(frame.get("title") or frame.get("kicker") or frame.get("caption"), 80)
        timeline.append((at, label))
        try:
            at += float(frame.get("seconds") or 0)
        except (TypeError, ValueError):
            pass
    return timeline if at > 0 else []


def clock(seconds: float) -> str:
    minutes, second = divmod(int(seconds), 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02d}:{second:02d}" if hours else f"{minute:02d}:{second:02d}"


def parse_clock(value: object) -> float | None:
    parts = str(value or "").strip().split(":")
    try:
        numbers = [int(p) for p in parts]
    except ValueError:
        return None
    if not 2 <= len(numbers) <= 3:
        return None
    total = 0
    for number in numbers:
        total = total * 60 + number
    return float(total)


def clean_chapters(value: object) -> list[dict]:
    """Chapters YouTube will actually show, or none at all."""
    items = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        at, line = parse_clock(item.get("at")), short_text(item.get("line"), 70)
        if at is not None and line:
            items.append((at, line))
    items.sort()
    chapters: list[tuple[float, str]] = []
    for at, line in items:
        if not chapters:
            chapters.append((0.0, line))
        elif at - chapters[-1][0] >= MIN_CHAPTER_SECONDS:
            chapters.append((at, line))
    if len(chapters) < MIN_CHAPTERS:
        return []
    return [{"at": clock(at), "line": line} for at, line in chapters]


def with_chapters(body: str, chapters: list[dict]) -> str:
    if not chapters or CHAPTERS_HEADING in body:
        return body
    block = "\n".join(f"{c['at']} {c['line']}" for c in chapters)
    return f"{body.rstrip()}\n\n{CHAPTERS_HEADING}\n{block}"


def verified_notes(project: common.Project) -> str:
    notes = project.folder / "notes.txt"
    return notes.read_text(encoding="utf-8").strip() if notes.is_file() else ""


def channel_section(context: dict) -> str:
    settings = context.get("settings") or {}
    keys = (
        ("series", "Series"), ("one_line_label", "Niche in one line"),
        ("description", "Channel promise"), ("audience", "Audience"),
        ("script_language", "Language and register"), ("thumbnail_style", "Thumbnail style"),
        ("audience_place", "Where the audience lives (name it in the copy only where the story is set there)"),
    )
    lines = [f"{label}: {settings[key]}" for key, label in keys if settings.get(key)]
    return "\n".join(lines) or "No channel database for this project."


def idea_section(project: common.Project, context: dict) -> str:
    idea = context.get("idea")
    if idea:
        text = json.dumps(idea, ensure_ascii=False, indent=2)
        if context.get("draft"):
            text += (
                "\n\nTHE SCRIPT WRITER'S OWN PACKAGING DRAFT (beat it or keep it; never just copy it)\n"
                + json.dumps(context["draft"], ensure_ascii=False, indent=2)
            )
        return text
    brief = json.dumps(project.brief, ensure_ascii=False, indent=2) if project.brief else "{}"
    notes = verified_notes(project)
    return brief + (f"\n\nVERIFIED FACTS (the only facts you may use)\n{notes}" if notes else "")


def siblings_section(context: dict) -> str:
    siblings = context.get("siblings") or []
    return "\n".join(
        f'  - "{item["folder"]}" [{item["status"] or "?"}]: {item["title"]}  (topic: {item["topic"]})'
        for item in siblings
    ) or "  - none yet"


def build_prompt(project: common.Project, frames: dict[str, dict], context: dict) -> str:
    available = "\n".join(
        f'  - "{frame_id}" ({item["type"]}): {item["title"] or "no title"}'
        for frame_id, item in frames.items()
    ) or "  - none: use ai_generated"
    packaging = (playbook.packaging_section(context["packaging"]) if context.get("packaging")
                 else "none: choose the strongest angle yourself")
    timeline = chapter_timeline(project) if video_type(project) != "shorts" else []
    chapters_section = chapters_shape = ""
    if timeline:
        chapters_section = (
            "\nTIMELINE OF THE CUT (when each frame starts; chapters must start at one of these)\n"
            "----------------------------------------------------------------------------------\n"
            + "\n".join(f"  {clock(at)}  {title or '(untitled frame)'}" for at, title in timeline)
            + "\nWrite 3-7 chapters. The first is at 00:00, each lasts at least 10 seconds, and every\n"
              "line is a curiosity line in the script language (\"02:30 The lie everyone believes\"),\n"
              "never a label (\"02:30 Introduction\").\n"
        )
        chapters_shape = '\n  "chapters": [{"at": "00:00", "line": "curiosity line"}, "..."],'
    footer = (context.get("settings") or {}).get("upload_description_footer")
    subscribe_rule = (
        "" if footer else
        ". Just before that question, one line giving a reason to subscribe that is "
        "specific to this channel's promise, never a bare \"subscribe\""
    )
    title_rules = playbook.TITLE_RULES
    description_rules = playbook.DESCRIPTION_RULES
    thumbnail_rules = playbook.THUMBNAIL_RULES
    return f"""CHANNEL
-------
{channel_section(context)}

THIS EPISODE'S IDEA
-------------------
{idea_section(project, context)}

VIDEO TYPE: {video_type(project)}
DISPLAY ASPECT: {video_aspect(project)}
SCRIPT LANGUAGE: {project.language or "auto-detect from script"}

THE OPENING (first ~{OPENING_SECONDS} seconds - what the title and thumbnail must be paid off by)
----------------------------------------------------------------------------------------------
{opening(project)}

FULL NARRATION
--------------
{project.script}

THE CHANNEL'S OTHER EPISODES (folder [pipeline status]: title)
--------------------------------------------------------------
{siblings_section(context)}

RENDERED FRAMES AVAILABLE FOR A FRAME-DERIVED THUMBNAIL
--------------------------------------------------------
{available}

PACKAGING PLAN (rotated per episode so the channel never repeats one template)
------------------------------------------------------------------------------
{packaging}
{chapters_section}
Return this exact shape:
{{
  "packaging_angle": one of {", ".join(PACKAGING_ANGLES)},
  "title_options": [
    {{"title": "...", "angle": "the emotional angle this option uses"}},
    {{"title": "...", "angle": "..."}},
    {{"title": "...", "angle": "..."}}
  ],
  "title": "the strongest of the three, copied exactly",
  "description": "the upload description in the script language",
  "pinned_comment": "a first comment for the creator to pin, in the script language",
  "hashtags": ["#MostSpecific", "#Second", "#Third", "..."],
  "tags": ["search phrase", "..."],{chapters_shape}
  "related_folder": "the folder of the other episode this viewer should watch next, or null",
  "thumbnail": {{
    "strategy": "ai_generated" or "frame_composite",
    "source_frame_id": "an available id only when strategy is frame_composite",
    "best_frame_id": "the available id that makes the strongest frame thumbnail, or null",
    "image_prompt": "detailed English prompt for a text-free thumbnail image",
    "headline_options": ["1-3 words", "1-3 words", "1-3 words"],
    "headline": "the strongest of the three, copied exactly",
    "subheadline": "optional 0-10 words in the script language"
  }}
}}

Packaging rules:
- One niche. The channel is labelled by its one-line niche above; the title
  and the description's first line must make it obvious which cluster this
  video belongs to (the audience's world and problem), because Browse groups
  viewers by micro-niche and topic drift loses that audience.
- Emotion is the multiplier: choose ONE packaging_angle that the narration
  genuinely carries - a curiosity gap, the stakes, a transformation, a
  contrarian take, a confession, awe - and build title and thumbnail on it.
- The title's job is the click. Lead with the sharpest thing the narration
  actually contains: a named person, company, country or place; a hard number;
  a contradiction ("everyone believes X, the truth is Y"); a stake ("what this
  costs you"); or an open question the video answers. Tension is good.
  Invented facts are not.
- Write three title_options, option i built on title formula i of the
  PACKAGING PLAN (adapted to the script's language and its real facts, never a
  literal fill-in), then pick the strongest as "title". None may reuse the
  wording or the sentence pattern of the channel's other episodes' titles.
  Good clickbait opens a curiosity gap the video actually closes: if the
  content does not deliver, CTR spikes and then the views die.
{title_rules}
- No mismatch. The OPENING must visibly deliver what the title and thumbnail
  promise; a title about something the video only reaches in its last lines,
  or never, is wrong. Click satisfaction is measured separately now.
- The idea's "avoid" list overrides every other rule, including naming names.
  Facts, names, numbers and sources come only from the narration and the
  verified facts; nothing else.
- Name names that the narration names (a person, brand, film, team or
  institution) when they are what people recognise. But never build the hook
  on the channel's recurring framing device - the spiritual or philosophical
  lens it applies to every episode (for example Buddha, Buddhism, dharma, a
  sign-off phrase) is the general theme, not this story. Use it in the body.
- Ban the bland. No "explained", "a deep dive into", "everything you need to
  know", "in this video", "the importance of". If a title would fit fifty other
  videos, it is wrong.
- At most one emoji, and only when it adds heat; never over 100 characters.
- Write in the narration's own language and register, including its natural
  English-word mixing, rather than translating it into formal prose.
{description_rules}
- The description: lines 1-2 follow the DESCRIPTION OPENING of the packaging
  plan, under 100 characters each (it is what search and the collapsed view
  show). Then 2-4 short
  sentences of payoff in the words this audience would actually search with -
  natural sentences, since search matches meaning, never a keyword list -
  including the one concrete thing the viewer can do afterwards, because a
  viewer who leaves with something useful is a satisfied viewer. Then, when
  the idea names a teaching or source, one line naming it exactly as the
  verified facts give it. Close with one line that asks a question to answer
  in the comments. No hashtags, no links, no chapters (they are added from
  "chapters"){subscribe_rule}.
- pinned_comment: one or two lines asking something the viewer can answer in a
  sentence from their own life, tied to this episode's takeaway. Not "like and
  subscribe".
- Hashtags: 3-5, most specific first - only the first three show above the
  title. The names and the problem of this video first, then the niche. Never
  generic ones (#viral, #trending, #mustwatch, #explained, #fyp). Each begins
  with # and has no spaces. The channel's own tags are added separately.
- tags: 6-15 phrases the audience would type into search for this problem,
  including the English, Hindi and romanised Hinglish forms when the script
  mixes languages. Short phrases, no # signs.
- related_folder: the other episode (from the list above, preferring status
  "done") whose problem this viewer most likely also has - it becomes the
  related-video / end-screen link that pushes the viewer into the next video.
  null when none fits.
- Thumbnail: build it on the THUMBNAIL CREATIVE and DEVICE of the packaging
  plan. One idea, read at 120px wide on a phone. At most three elements:
  a subject, an object or context, and the 1-3 headline words added later.
{thumbnail_rules}
  When the story is about a person, show a face with a clear, exaggerated,
  readable emotion. Saturated colour blocks and rim light that separate the
  subject; never a white- or black-dominant background. Follow the channel's
  thumbnail style when one is given, so episodes are recognisable in the feed.
- Both thumbnail strategies need a vivid English image_prompt; it is the
  fallback and describes a bold, text-free image: one strong subject, framing,
  light, colours, and emotion.
- A frame composite may only name one available frame id. Select best_frame_id
  even when you choose AI art so a later creative route can still use the best
  rendered frame. Use a frame only when it tells the story at a glance: prefer
  one with a face, a real photograph, or a single bold shape over a busy
  diagram, because the thumbnail crops it and shows it small.
- Heading text is composed after generation. Never ask the image model to draw
  words. The thumbnail shows, the title frames: the headline must not repeat
  the title's words - it lands the punch the title sets up, and together they
  make one open loop. Give three headline_options (3 words at most, 20
  characters at the outside, each a different punch; they become the A/B test
  variants) and
  pick the strongest. The subheadline is optional support of 3-6 words; leave
  it blank if it weakens the punch.
"""


# --------------------------------------------------------------------------- #
# normalising the model's answer
# --------------------------------------------------------------------------- #


def short_text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].strip()


def paragraph_text(value: object, limit: int) -> str:
    """Like short_text, but keeps the line breaks a description is built from."""
    lines = [" ".join(line.split()) for line in str(value or "").replace("\r", "").split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text[:limit].strip()


def hashtag_word(item: object) -> str:
    return "".join(
        char for char in str(item).strip().lstrip("#")
        if char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")
    )


def clean_hashtags(value: object, kind: str, channel_tags: object = None, series: str = "") -> list[str]:
    """The model's specific tags first (only three show above the title), then
    the channel's own, never a generic tag that fits every video."""
    source = list(value) if isinstance(value, list) else []
    extra = channel_tags if isinstance(channel_tags, list) else (
        [channel_tags] if isinstance(channel_tags, str) and channel_tags.strip() else []
    )
    tags: list[str] = []
    seen: set[str] = set()
    for item in source + extra:
        word = hashtag_word(item)
        if not word or word.casefold() in seen or word.casefold() in GENERIC_HASHTAGS:
            continue
        tags.append("#" + word)
        seen.add(word.casefold())
    # Channel tags are appended after the model's, so trim the model's tail
    # rather than dropping the channel's identity tags off the end.
    keep = [hashtag_word(t).casefold() for t in extra]
    while len(tags) > MAX_HASHTAGS:
        removable = [i for i, t in enumerate(tags) if hashtag_word(t).casefold() not in keep]
        tags.pop(removable[-1] if removable else -1)
    defaults = [hashtag_word(series)] if series else []
    defaults += ["Shorts"] if kind == "shorts" else []
    for word in defaults:
        if len(tags) >= 3:
            break
        if word and word.casefold() not in seen:
            tags.append("#" + word)
            seen.add(word.casefold())
    return tags


def clean_tags(value: object, series: str = "") -> list[str]:
    source = [str(v) for v in value] if isinstance(value, list) else []
    if series:
        source.append(series)
    tags: list[str] = []
    seen: set[str] = set()
    used = 0
    for item in source:
        tag = short_text(item.replace("#", "").replace(",", " "), 60)
        if not tag or tag.casefold() in seen:
            continue
        cost = len(tag) + 1 + (2 if " " in tag else 0)   # comma, and quotes around a spaced tag
        if used + cost > MAX_TAG_CHARS:
            break
        tags.append(tag)
        seen.add(tag.casefold())
        used += cost
    return tags


def is_bland(title: str) -> bool:
    lowered = title.casefold()
    return any(phrase in lowered for phrase in BLAND_TITLE_PHRASES)


def title_options(raw: dict) -> list[dict]:
    options: list[dict] = []
    for item in raw.get("title_options") or []:
        text = short_text(item.get("title") if isinstance(item, dict) else item, MAX_TITLE)
        angle = short_text(item.get("angle"), 80) if isinstance(item, dict) else ""
        if text and text.casefold() not in {o["title"].casefold() for o in options}:
            options.append({"title": text, "angle": angle})
    return options[:3]


def repeats_title(headline: str, title: str) -> bool:
    """A headline that only restates the title wastes the thumbnail."""
    head = re.sub(r"\W+", " ", headline.casefold()).strip()
    return bool(head) and head in re.sub(r"\W+", " ", title.casefold())


def with_footer(description: str, footer: object) -> str:
    text = "\n".join(str(v) for v in footer) if isinstance(footer, list) else str(footer or "")
    text = text.strip()
    if not text or text in description:
        return description
    return (description.rstrip() + "\n\n" + text)[:MAX_DESCRIPTION]


def normalise_artifacts(
    raw: dict, project: common.Project, frames: dict[str, dict], context: dict | None = None,
) -> dict:
    """Keep the persisted plan safe to use on later no-cost pipeline runs.

    Accepts both the model's answer and an already-written upload_artifacts
    .json, so re-running without --overwrite keeps the copy stable."""
    context = context or {}
    settings = context.get("settings") or {}
    series = str(settings.get("series") or project.brief.get("series") or "")
    kind = video_type(project)

    options = title_options(raw)
    title = short_text(raw.get("title"), MAX_TITLE)
    if not title or is_bland(title):
        title = next((o["title"] for o in options if not is_bland(o["title"])), title)
    if not title:
        details = project.brief.get("topic_details") or {}
        title = short_text(details.get("title"), MAX_TITLE) or short_text(project.script.split("\n")[0], MAX_TITLE)
    # The chosen title leads; a bland option is no option at all.
    chosen = next((o for o in options if o["title"].casefold() == title.casefold()), None)
    options = [o for o in options if o is not chosen and not is_bland(o["title"])]
    if title:
        options.insert(0, chosen or {"title": title, "angle": short_text(raw.get("packaging_angle"), 80)})

    body = paragraph_text(raw.get("description"), MAX_DESCRIPTION_BODY) or short_text(project.script, 700)
    chapters = clean_chapters(raw.get("chapters")) if kind != "shorts" else []
    description = with_footer(with_chapters(body, chapters), settings.get("upload_description_footer"))

    source = raw.get("thumbnail") if isinstance(raw.get("thumbnail"), dict) else {}
    strategy = str(source.get("strategy") or "ai_generated").strip().lower()
    if strategy not in {"ai_generated", "frame_composite", "inspiration_image"}:
        strategy = "ai_generated"
    if strategy == "inspiration_image" and inspiration_thumbnail(project) is None:
        strategy = "ai_generated"
    frame_id = str(source.get("source_frame_id") or "").strip()
    best_frame_id = str(source.get("best_frame_id") or "").strip()
    if strategy == "frame_composite" and frame_id not in frames:
        strategy, frame_id = "ai_generated", ""
    if best_frame_id not in frames:
        best_frame_id = frame_id if frame_id in frames else ""
    prompt = short_text(source.get("image_prompt"), 1400)
    if not prompt:
        prompt = f"A striking cinematic text-free thumbnail about {title}, one bold central subject, dramatic light"

    # The headline and its A/B alternatives: never one that restates the title.
    drafts = [short_text(source.get("headline"), 80)]
    drafts += [short_text(h, 80) for h in source.get("headline_options") or []]
    drafts.append(short_text((context.get("draft") or {}).get("thumbnail_text"), 80))
    headlines: list[str] = []
    for text in drafts:
        if (text and not repeats_title(text, title) and not is_bland(text)
                and text.casefold() not in {h.casefold() for h in headlines}):
            headlines.append(text)
    headline = headlines[0] if headlines else short_text(source.get("headline"), 80)

    related = raw.get("related_video") if isinstance(raw.get("related_video"), dict) else {}
    related_folder = str(raw.get("related_folder") or related.get("folder") or "").strip()
    sibling = next((s for s in context.get("siblings") or [] if s["folder"] == related_folder), None)

    angle = short_text(raw.get("packaging_angle") or (raw.get("meta") or {}).get("packaging_angle"), 40)
    meta = {
        "project": project.folder.name,
        "language": project.language or "en",
        "video_type": kind,
        "aspect": video_aspect(project),
        "packaging_angle": angle.lower().replace(" ", "_") or None,
    }
    packaging = (raw.get("meta") or {}).get("packaging") or context.get("packaging")
    if packaging:
        meta["packaging"] = packaging
    if context.get("channel"):
        meta.update({
            "channel": context["channel"],
            "content_id": context.get("content_id"),
            "hook_used": (context.get("draft") or {}).get("hook_used"),
        })
    # What the uploader types into Studio's other fields.
    language = str(settings.get("language") or project.language or "en")
    upload = {
        "default_language": language,
        "default_audio_language": language,
        "category": settings.get("upload_category") or None,
        "altered_or_synthetic_content": bool(settings.get("upload_altered_content") or False),
    }
    window = publish_window(settings)
    if window:
        upload["publish"] = window
    # Studio's optional "video location". It is a label on the upload, never
    # written into the files: YouTube recommends by the viewer's language and
    # behaviour, so the audience's place goes into the copy (see the prompt).
    location = recording_location(settings)
    if location:
        upload["recording_location"] = location

    return {
        "meta": meta,
        "title": title,
        "title_options": options[:3],
        "description": description,
        "pinned_comment": paragraph_text(raw.get("pinned_comment"), 500),
        "hashtags": clean_hashtags(raw.get("hashtags"), kind, settings.get("upload_hashtags"), series),
        "tags": clean_tags(raw.get("tags"), series),
        **({"chapters": chapters} if chapters else {}),
        "related_video": {"folder": sibling["folder"], "title": sibling["title"]} if sibling else None,
        "upload": upload,
        # Written by sanitize_media.py; kept so a rerun does not lose the credits.
        **({"rights": raw["rights"]} if isinstance(raw.get("rights"), dict) else {}),
        "thumbnail": {
            "path": THUMBNAIL_FILENAME,
            "strategy": strategy,
            "source_frame_id": frame_id or None,
            "best_frame_id": best_frame_id or None,
            "image_prompt": prompt,
            "headline": headline,
            "headline_options": headlines[:3],
            "subheadline": short_text(source.get("subheadline"), 140),
            "eyebrow": short_text(settings.get("thumbnail_eyebrow") or series or source.get("eyebrow"), 40),
        },
    }


# --------------------------------------------------------------------------- #
# thumbnail
# --------------------------------------------------------------------------- #


def channel_variant(context: dict | None) -> str | None:
    """A channel that fixes its layout keeps every cover recognisable."""
    value = str(((context or {}).get("settings") or {}).get("thumbnail_variant") or "").strip()
    return value if value in THUMBNAIL_VARIANTS else None


def choose_thumbnail(
    artifacts: dict, frames: dict[str, dict], choice: str, rng: random.Random,
    project: common.Project | None = None, context: dict | None = None,
) -> None:
    """Choose and record a strategy/layout; seeded runs are reproducible.

    An image in inspirations/thumbnail/ wins whenever one exists: the author
    put it there to be the cover.  Only an explicit non-random --thumbnail-
    strategy overrides that.
    """
    thumbnail = artifacts["thumbnail"]
    own = inspiration_thumbnail(project) if project else None
    strategy = (
        "inspiration_image" if own and choice in ("random", "inspiration_image")
        else rng.choices(("ai_generated", "frame_composite"),
                         weights=(AI_THUMBNAIL_SHARE, 1 - AI_THUMBNAIL_SHARE))[0]
        if choice == "random" and frames
        else "ai_generated" if choice == "random"
        else choice
    )
    if strategy == "frame_composite" and not frames:
        strategy = "ai_generated"
    if strategy == "inspiration_image" and not own:
        strategy = "frame_composite" if frames else "ai_generated"
    if strategy == "frame_composite":
        frame_id = str(thumbnail.get("source_frame_id") or "")
        best_frame_id = str(thumbnail.get("best_frame_id") or "")
        thumbnail["source_frame_id"] = (
            frame_id if frame_id in frames
            else best_frame_id if best_frame_id in frames
            else next(iter(frames))
        )
    else:
        thumbnail["source_frame_id"] = None
    thumbnail["strategy"] = strategy
    layout = ((context or {}).get("packaging") or {}).get("layout")
    thumbnail["variant"] = (channel_variant(context)
                            or (layout if layout in THUMBNAIL_VARIANTS else None)
                            or rng.choice(THUMBNAIL_VARIANTS))


def plan_alternates(artifacts: dict, target: Path, count: int) -> None:
    """thumbnail_b.png, thumbnail_c.png ...: the same layout with the other
    headlines. When the main cover is not AI art, thumbnail_b gets its own
    generated picture, so at least one of the set always is."""
    thumbnail = artifacts["thumbnail"]
    others = [h for h in thumbnail.get("headline_options") or [] if h != thumbnail.get("headline")]
    alternates = [
        {"path": target.with_name(f"{target.stem}_{chr(ord('b') + i)}{target.suffix}").name, "headline": text}
        for i, text in enumerate(others[:max(0, count - 1)])
    ]
    if alternates and thumbnail.get("strategy") != "ai_generated":
        alternates[0]["strategy"] = "ai_generated"
    thumbnail["alternates"] = alternates


def mime(path: Path) -> str:
    return {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
        ".gif": "image/gif", ".avif": "image/avif",
    }.get(path.suffix.lower(), "image/png")


def clip_poster(source: Path, temporary: Path) -> Path:
    """Extract a representative early frame only when a clip lacks a poster."""
    poster = temporary / "source.png"
    ffmpeg = make_video.ffmpeg_exe(None)
    process = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-ss", "1", "-i", str(source),
         "-frames:v", "1", str(poster)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if process.returncode != 0 or not poster.is_file():
        message = (process.stderr or process.stdout or "ffmpeg did not create a poster").strip()
        raise RuntimeError(f"Could not extract a thumbnail source from {source.name}: {message[-300:]}")
    return poster


def data_url(source: Path) -> str:
    return f"data:{mime(source)};base64," + base64.b64encode(source.read_bytes()).decode("ascii")


def render_thumbnail(manifest: dict, browser: str | None, verbose: bool) -> None:
    """Compose Unicode-safe thumbnail text with the existing Chromium stack."""
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node is not on PATH. Install Node 18+ to render thumbnails.")
    if not THUMBNAIL_RENDERER.is_file() or not (RENDER_DIR / "node_modules").is_dir():
        raise RuntimeError(f"Thumbnail renderer dependencies are missing. Run:\n  cd {RENDER_DIR} && npm install")
    manifest = dict(manifest)
    manifest["browser"] = browser
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False)
        manifest_file = Path(handle.name)
    try:
        process = subprocess.run(
            [node, str(THUMBNAIL_RENDERER), str(manifest_file)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    finally:
        manifest_file.unlink(missing_ok=True)
    if verbose and process.stdout.strip():
        print(process.stdout.rstrip())
    if process.returncode != 0 or not Path(manifest["out"]).is_file():
        message = (process.stderr or process.stdout or "thumbnail renderer failed").strip()
        raise RuntimeError(message[-600:])


def create_thumbnail(
    artifacts: dict,
    project: common.Project,
    frames: dict[str, dict],
    *,
    image_provider: str,
    image_model: str | None,
    image_quality: str,
    image_api_key: str | None,
    retries: int,
    browser: str | None,
    verbose: bool,
    accent: str | None = None,
) -> list[Path]:
    """Render thumbnail.png and its A/B alternates; returns every file written."""
    thumbnail = artifacts["thumbnail"]
    aspect = str((artifacts.get("meta") or {}).get("aspect") or video_aspect(project))
    width, height = common.ASPECTS[aspect]
    target = Path(thumbnail["path"])
    if not target.is_absolute():
        target = project.folder / target

    with tempfile.TemporaryDirectory(prefix="upload-thumbnail-") as temp_name:
        temporary = Path(temp_name)
        sources: dict[str, Path] = {}

        def source_for(strategy: str) -> Path:
            if strategy not in sources:
                sources[strategy] = thumbnail_source(
                    strategy, thumbnail, project, frames, temporary, aspect,
                    image_provider=image_provider, image_model=image_model,
                    image_quality=image_quality, image_api_key=image_api_key,
                    retries=retries, verbose=verbose,
                )
            return sources[strategy]

        def base_for(strategy: str) -> dict:
            return {
                "width": width,
                "height": height,
                "language": project.language or "en",
                "source_data_url": data_url(source_for(strategy)),
                "subheadline": thumbnail.get("subheadline") or "",
                "variant": thumbnail.get("variant") or "right-panel",
                # The channel's name in the eyebrow slot, not a generic "watch
                # this": the same mark on every cover is what feed viewers learn.
                # None keeps the renderer's default for a project with no series.
                "eyebrow": thumbnail.get("eyebrow") or None,
                "accent": accent or "",
                # A rendered frame arrives with its own heading block and brand
                # footer. Trimming those two bands leaves the artwork and lets the
                # thumbnail's own headline be the only headline on the image.
                "crop": FRAME_SOURCE_CROP if strategy == "frame_composite" else {},
                # The author's own cover image is usually landscape. Cropping it
                # to a 9:16 picture area would cut off the very thing they chose
                # it for, so a shorts cover shows the whole image instead.
                "fit": "contain" if strategy == "inspiration_image" and aspect == "9:16" else "cover",
            }

        main = thumbnail["strategy"]
        outputs = [(target, thumbnail.get("headline") or artifacts.get("title") or "", main)]
        outputs += [(target.with_name(alt["path"]), alt["headline"], alt.get("strategy") or main)
                    for alt in thumbnail.get("alternates") or []]
        for out, headline, strategy in outputs:
            render_thumbnail({**base_for(strategy), "out": str(out), "headline": headline}, browser, verbose)
    return [out for out, _, _ in outputs]


def thumbnail_source(
    strategy: str, thumbnail: dict, project: common.Project, frames: dict[str, dict],
    temporary: Path, aspect: str, *, image_provider: str, image_model: str | None,
    image_quality: str, image_api_key: str | None, retries: int, verbose: bool,
) -> Path:
    """The picture under one cover: the author's image, a frame, or new AI art."""
    if strategy == "inspiration_image":
        source = inspiration_thumbnail(project)
        if source is None:
            raise RuntimeError(f"No image in {THUMBNAIL_INSPIRATION_DIR.as_posix()}/ for the thumbnail.")
        print(f"source      {source.relative_to(project.folder).as_posix()}")
    elif strategy == "frame_composite":
        source = frames[str(thumbnail["source_frame_id"])]["path"]
        if source.suffix.lower() == ".mp4":
            source = clip_poster(source, temporary)
    else:
        source = temporary / "generated-source.png"
        model, _ = image_generator.image_model(image_provider, image_quality, image_model)
        prompt = (
            f"{thumbnail['image_prompt'].rstrip('.')}. "
            "Create a premium high-contrast YouTube thumbnail source image that reads at "
            "120 pixels wide: one clear subject separated by rim light, saturated colour "
            "blocks, no white- or black-dominant background. "
            "Leave visual breathing room for a headline overlay. Absolutely no text, "
            "letters, captions, logos, watermarks, flags, or typography."
        )
        key = common.api_key_for(image_provider, image_api_key)
        print(f"generating  thumbnail source with {image_provider}:{model} ({image_quality}) ...")
        written, failures = image_generator.generate_jobs(
            [image_generator.Job("thumbnail", prompt, source, aspect)],
            provider=image_provider, model=model, quality=image_quality, api_key=key,
            retries=retries, verbose=verbose, force_png=True,
        )
        if failures or not written:
            raise RuntimeError(
                "Thumbnail image generation failed: "
                + (failures[0][1] if failures else "image model did not write a source image")
            )
        source = written[0]
    return source


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("project", help="Folder holding script.txt and rendered diagrams/.")
    parser.add_argument("--out", help=f"Default: <project>/{ARTIFACT_FILENAME}.")
    parser.add_argument("--thumbnail", help=f"Default: <project>/{THUMBNAIL_FILENAME}.")
    parser.add_argument("--channel", help="Channel database to read. Default: input.json's channel, "
                                          "then CHANNEL_NAME from .env.")
    parser.add_argument("--no-channel-db", action="store_true",
                        help="Write from input.json and script.txt only.")
    parser.add_argument("--provider", choices=common.PROVIDERS, default="openai",
                        help="Text provider for title, description and hashtags.")
    parser.add_argument("--model", help="Override the text model.")
    parser.add_argument("--api-key", help="Override the text provider key from .env.")
    parser.add_argument("--image-provider", choices=common.PROVIDERS, default="openai",
                        help="Image provider when the thumbnail uses AI source art.")
    parser.add_argument("--image-model", help="Override the image model.")
    parser.add_argument("--image-api-key", help="Override the image provider key from .env.")
    parser.add_argument("--image-quality", choices=("low", "medium", "high"), default="medium")
    parser.add_argument("--thumbnail-strategy", choices=THUMBNAIL_STRATEGIES, default="random")
    parser.add_argument("--ab-thumbnails", type=int, default=3,
                        help="Thumbnails to render for YouTube's A/B test (1 = just thumbnail.png). "
                             "The alternates reuse the picture, except that when the main cover "
                             "is not AI art thumbnail_b gets its own (one image call).")
    parser.add_argument("--seed", type=int, help="Seed the thumbnail strategy and layout choice.")
    parser.add_argument("--browser", help="Path to Chrome or Edge for typography composition.")
    parser.add_argument("--retries", type=int, default=3, help="Attempts for each model request.")
    parser.add_argument("--overwrite", action="store_true", help="Generate new metadata and thumbnail.")
    parser.add_argument("--overwrite-thumbnail", action="store_true",
                        help="Keep metadata but replace an existing thumbnail.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show work and print the prompt without model calls.")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    common.load_env()
    args = build_parser().parse_args(argv)
    project = common.load_project(args.project)
    out = Path(args.out).resolve() if args.out else project.folder / ARTIFACT_FILENAME
    thumbnail_path = Path(args.thumbnail).resolve() if args.thumbnail else project.folder / THUMBNAIL_FILENAME
    frames = frame_options(project)
    context = {} if args.no_channel_db else channel_context(project, args.channel)
    print(f"project     {project.folder}")
    print(f"out         {out}")
    print(f"thumbnail   {thumbnail_path}  ({args.thumbnail_strategy})")
    print(f"frames      {len(frames)} usable rendered frame(s)")
    if context:
        print(f"channel     {context['channel']}  row #{context.get('content_id') or '?'}"
              f"  ({len(context.get('siblings') or [])} other episode(s))")
    else:
        print("channel     none (writing from input.json and script.txt)")

    existing: dict | None = None
    if out.is_file() and not args.overwrite:
        try:
            existing = json.loads(out.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{out} is not valid JSON; pass --overwrite to replace it: {exc}") from exc

    rng = random.Random(args.seed)
    # Fresh copy only: the packaging is rotated against the channel's history
    # and recorded once the copy exists. A reused copy keeps its own.
    rotation = None
    if existing is None:
        rotation = None if args.no_channel_db else playbook.open_channel(context.get("channel"))
        context["packaging"] = playbook.choose_packaging(
            rotation, rng, context.get("settings"),
            content_class=(project.brief.get("packaging") or {}).get("content_class"),
            layouts=() if channel_variant(context) else THUMBNAIL_VARIANTS,
        )
        packaging = context["packaging"]
        print(f"packaging   {packaging['content_class']} / titles {', '.join(packaging['title_techniques'])}"
              f" / {packaging['creative']} + {packaging['device']}")

    if args.dry_run:
        if existing:
            print("metadata    reuse existing upload_artifacts.json")
        else:
            print(f"metadata    would ask {args.provider}:{args.model or common.DEFAULT_TEXT_MODEL[args.provider]}")
            print("\n----- prompt -----\n" + build_prompt(project, frames, context))
        print("thumbnail   would compose a text-safe layout after choosing its source")
        return 0

    if existing is None:
        model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]
        key = common.api_key_for(args.provider, args.api_key)
        print(f"writing metadata with {args.provider}:{model} ...")
        raw = common.with_retries(
            lambda: common.complete_json(
                args.provider, model, SYSTEM, build_prompt(project, frames, context), key,
                temperature=0.9, max_output_tokens=4000,
            ),
            retries=args.retries, label="metadata: ", verbose=args.verbose,
        )
        artifacts = normalise_artifacts(common.extract_json(raw), project, frames, context)
        choose_thumbnail(artifacts, frames, args.thumbnail_strategy, rng, project, context)
    else:
        artifacts = normalise_artifacts(existing, project, frames, context)
        old = existing.get("thumbnail") if isinstance(existing.get("thumbnail"), dict) else {}
        if old.get("variant"):
            artifacts["thumbnail"]["variant"] = old["variant"]
        # An author's cover image added after the metadata was written still
        # takes over; the recorded strategy is only kept when nothing beats it.
        if args.thumbnail_strategy != "random" or (
            inspiration_thumbnail(project) and artifacts["thumbnail"]["strategy"] != "inspiration_image"
        ):
            choose_thumbnail(artifacts, frames, args.thumbnail_strategy, rng, project, context)
            if not artifacts["thumbnail"].get("variant"):
                artifacts["thumbnail"]["variant"] = old.get("variant") or rng.choice(THUMBNAIL_VARIANTS)

    artifacts["thumbnail"]["path"] = (
        thumbnail_path.name if thumbnail_path.parent == project.folder else str(thumbnail_path)
    )
    plan_alternates(artifacts, thumbnail_path, args.ab_thumbnails)
    reuse = thumbnail_path.is_file() and not (args.overwrite or args.overwrite_thumbnail)
    if reuse:
        # Only list the alternates that a previous run actually rendered.
        artifacts["thumbnail"]["alternates"] = [
            alt for alt in artifacts["thumbnail"]["alternates"]
            if (thumbnail_path.parent / alt["path"]).is_file()
        ]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifacts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"metadata    wrote {out.name}")
    if rotation is not None:
        playbook.record(rotation, project.folder.name,
                        {**context["packaging"], "layout": artifacts["thumbnail"].get("variant")})
        rotation.close()
    print(f"title       {artifacts['title']}")
    if reuse:
        print(f"thumbnail   reusing {thumbnail_path.name} (pass --overwrite-thumbnail to replace)")
        return 0
    print(f"thumbnail   {artifacts['thumbnail']['strategy']} / {artifacts['thumbnail'].get('variant')}")
    accent = str((context.get("settings") or {}).get("thumbnail_accent") or "").strip() or None
    written = create_thumbnail(
        artifacts, project, frames,
        image_provider=args.image_provider, image_model=args.image_model,
        image_quality=args.image_quality, image_api_key=args.image_api_key,
        retries=args.retries, browser=args.browser, verbose=args.verbose, accent=accent,
    )
    for path in written:
        print(f"thumbnail   wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
