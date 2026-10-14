"""Fill <project>/inspirations/images with free-to-use photos that fit the script.

    python fetch_inspiration_images.py project-day22 --count 12

One text-model call reads script.txt and writes a spread of English search
queries - not one subject repeated, but people, a scene, a place, an object,
a period detail, a mood - each tagged with why it fits the script.  The queries
are then searched round-robin across the free image sources below, one photo
per query per pass, until --count photos are on disk.  Every photo's licence
and attribution line goes to inspirations/images/credits.json so the frames
that use them can be credited.

Sources:

    wikipedia   the lead image of the Wikipedia article for a named person,
                place or thing - the surest way to get a photo OF a person the
                script names; no key needed
    wikimedia   Wikimedia Commons, no key needed
    openverse   CC0 / public domain / CC BY / CC BY-SA, no key needed
                (anonymous: 20 requests/min, 200/day)
    google      Google Images through the Custom Search JSON API; needs
                GOOGLE_API_KEY and GOOGLE_CSE_ID in .env (100 queries/day free)
    bing        Bing image search, no key needed (web images of any licence)
    pexels      Pexels licence; needs PEXELS_API_KEY in .env
    pixabay     Pixabay content licence; needs PIXABAY_API_KEY in .env

Licences: by default only sources and files with an explicit free-to-use
licence are kept, and the licence is written to credits.json.  An image with
no known licence would be Content-ID bait in the video, and sanitize_media.py
fails a project that uses one.  --no-licensed-only keeps every hit (licence
or "unknown") for reference boards you will not publish.

make_diagrams.py picks these up automatically for inspired_by_images frames.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

import common
from inspired_frames import IMAGE_DIRNAME, IMAGE_SUFFIXES, available_images

CREDITS_FILENAME = "credits.json"
USER_AGENT = "ReelForge-inspiration-fetch/0.1 (https://github.com; contact via .env owner)"

SOURCES = ("wikipedia", "wikimedia", "openverse", "google", "bing", "pexels", "pixabay")
KEY_NAMES = {
    "pexels": "PEXELS_API_KEY",
    "pixabay": "PIXABAY_API_KEY",
    "google": "GOOGLE_API_KEY",
}
# Sources whose every hit carries an explicit free-to-use licence; the others
# return web images of any licence and are dropped by --licensed-only.
LICENSED_SOURCES = ("openverse", "pexels", "pixabay", "wikimedia", "wikipedia")
# Sources that know named subjects (a person, a monument) rather than stock
# moods; they go first for a query about someone or something by name.
ARCHIVAL_ORDER = ("wikipedia", "wikimedia", "google", "bing", "openverse")
UNKNOWN_LICENSE = "unknown"

# Smallest photo worth handing to a 1080-wide frame.
MIN_SIDE = 640
# A portrait of the named person is worth more than its pixel count:
# Wikipedia lead images are often only 300-500 px wide.
MIN_SIDE_PERSON = 300
# Per search: how many candidates to look at before giving up on a query.
PAGE_SIZE = 8
# Wikimedia licence codes that are free to reuse with attribution at most.
WIKIMEDIA_FREE = re.compile(r"^(pd|cc0|cc-by(-sa)?(-\d(\.\d)?)?|cc-by-sa)", re.I)
# Openverse licences under license_type=commercial we still double-check.
OPENVERSE_FREE = {"cc0", "pdm", "by", "by-sa"}
OPENVERSE_LABELS = {"cc0": "CC0", "pdm": "Public domain", "by": "CC BY", "by-sa": "CC BY-SA",
                    "by-nc": "CC BY-NC", "by-nd": "CC BY-ND", "by-nc-sa": "CC BY-NC-SA", "by-nc-nd": "CC BY-NC-ND"}
# Set from --licensed-only: keep only files with an explicit free licence.
LICENSED_ONLY = False
MIME_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
# The spread of subjects we insist on, so a script about a rocket engineer
# does not come back as twelve rockets.
CATEGORIES = ("person", "people", "scene", "place", "object", "period", "mood")

DEFAULT_TEMPERATURE = 0.8

SYSTEM = """You plan photo research for a short narrated video.
You are given the narration script (any language) and must return English
search queries for free stock / archive photo libraries (Openverse, Wikimedia
Commons, Pexels, Pixabay).

Rules for the queries:
- NAMED PEOPLE FIRST. If the script names a real person (a founder, leader,
  scientist, artist, athlete, historical or religious figure, a public
  figure of any kind), the first queries are about that person: the full
  name alone in Latin script as encyclopedias spell it ("Vikram Sarabhai"),
  then the name plus a context word ("Vikram Sarabhai portrait", "Vikram
  Sarabhai ISRO"). Put the name in "person" and set "archival": true. One
  such query per named person at least; two or three for the main subject.
  Never replace a named person with a generic "scientist in lab" query.
- Cover the script broadly. Do NOT keep returning the same subject. Spread the
  remaining queries across these categories, using every category at least
  once when the count allows: person (a single human, described by role,
  age, action),
  people (a group, crowd, family, team), scene (an action happening - a launch,
  a class, a market at dawn), place (a landscape, city, building, region),
  object (a thing that carries the story - a newspaper, a rocket stage, an
  oil lamp), period (era-specific detail - 1930s street, vintage radio,
  archival launch pad), mood (abstract or atmospheric - night sky, sunrise
  over sea, hands holding soil).
- Each query is 2 to 6 plain English words a stock library would understand.
  No quotes, no boolean operators, no hashtags, no adjectives like "beautiful".
- For real public figures, historical events, named rockets, ships or places,
  write the proper noun in Latin script exactly as encyclopedias spell it, and
  set "archival": true so the archive-friendly sources are tried first.
- Prefer photographs over illustrations; mention "photo" only if the term is
  ambiguous (e.g. "kite photo" vs the bird).
- Order the queries from most to least important for the video.

Return a single JSON object:

{"theme": "<one line: what the video is about, in English>",
 "queries": [
   {"query": "<search words>",
    "category": "<person|people|scene|place|object|period|mood>",
    "why": "<which beat of the script this illustrates, one short clause>",
    "archival": false,
    "person": "<full name in Latin script when the query is about a named real person, else omit>"}
 ]}

Return exactly the number of queries asked for. Only the JSON object."""


# --------------------------------------------------------------------------- #
# planning
# --------------------------------------------------------------------------- #


def plan_prompt(project: common.Project, wanted: int) -> str:
    brief = project.brief
    lines = [f"Return exactly {wanted} queries."]
    if brief.get("topic"):
        lines.append(f"Brief topic: {brief['topic']}")
    if brief.get("video_type"):
        lines.append(f"Video type: {brief['video_type']}")
    lines.append(f"Script language: {project.language}")
    lines.append("")
    lines.append("--- script.txt ---")
    lines.append(project.script)
    return "\n".join(lines)


@dataclass
class Query:
    query: str
    category: str
    why: str = ""
    archival: bool = False
    person: str = ""    # full name when the query is about a named real person


def normalise_queries(raw: dict, wanted: int) -> tuple[str, list[Query]]:
    items = raw.get("queries")
    if not isinstance(items, list) or not items:
        raise ValueError("The model returned no queries.")
    seen: set[str] = set()
    queries: list[Query] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = re.sub(r"[\"'#]+", "", str(item.get("query") or "")).strip()
        text = re.sub(r"\s+", " ", text)
        if not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        category = str(item.get("category") or "scene").strip().lower()
        if category not in CATEGORIES:
            category = "scene"
        person = re.sub(r"\s+", " ", str(item.get("person") or "")).strip()
        queries.append(Query(
            query=text,
            category="person" if person else category,
            why=str(item.get("why") or "").strip(),
            archival=bool(item.get("archival")) or bool(person),
            person=person,
        ))
    if len(queries) < max(2, wanted // 2):
        raise ValueError(
            f"Only {len(queries)} usable queries came back (asked for {wanted})."
        )
    return str(raw.get("theme") or "").strip(), queries[:wanted]


# --------------------------------------------------------------------------- #
# sources
# --------------------------------------------------------------------------- #


@dataclass
class Candidate:
    source: str
    key: str            # source-scoped id, for de-duplication
    url: str            # direct file URL to download
    page_url: str
    title: str
    creator: str
    license: str        # short human label: "CC BY 2.0", "Public domain", "Pexels"
    license_url: str
    attribution: str
    width: int = 0
    height: int = 0
    mime: str = ""


BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def _get_json(url: str, headers: dict | None = None, timeout: float = 30) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _orientation_param(orientation: str, mapping: dict[str, str]) -> dict[str, str]:
    value = mapping.get(orientation)
    return {mapping["_key"]: value} if value else {}


def search_openverse(query: str, orientation: str, api_key: str | None) -> list[Candidate]:
    params = {
        "q": query,
        "page_size": PAGE_SIZE,
        "license_type": "commercial",
        "mature": "false",
    }
    params.update(_orientation_param(orientation, {
        "_key": "aspect_ratio", "tall": "tall", "wide": "wide", "square": "square",
    }))
    data = _get_json("https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(params))
    out: list[Candidate] = []
    for item in data.get("results") or []:
        licence = str(item.get("license") or "").lower()
        if LICENSED_ONLY and licence not in OPENVERSE_FREE:
            continue
        version = item.get("license_version") or ""
        label = f"{OPENVERSE_LABELS.get(licence, licence.upper() or UNKNOWN_LICENSE)} {version}".strip()
        out.append(Candidate(
            source="openverse",
            key=str(item.get("id")),
            url=str(item.get("url") or ""),
            page_url=str(item.get("foreign_landing_url") or ""),
            title=str(item.get("title") or ""),
            creator=str(item.get("creator") or ""),
            license=label,
            license_url=str(item.get("license_url") or ""),
            attribution=str(item.get("attribution") or ""),
            width=int(item.get("width") or 0),
            height=int(item.get("height") or 0),
            mime=str(item.get("filetype") or ""),
        ))
    return out


def _strip_tags(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def search_wikimedia(query: str, orientation: str, api_key: str | None) -> list[Candidate]:
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": 6,
        "gsrlimit": PAGE_SIZE,
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|size|mime",
        "iiurlwidth": 2000,
        "format": "json",
    }
    data = _get_json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params))
    out: list[Candidate] = []
    for page in (data.get("query") or {}).get("pages", {}).values():
        info = (page.get("imageinfo") or [None])[0]
        if not info:
            continue
        meta = info.get("extmetadata") or {}
        code = str((meta.get("License") or {}).get("value") or "").strip()
        if LICENSED_ONLY and not WIKIMEDIA_FREE.match(code):
            continue
        mime = str(info.get("mime") or "")
        if mime not in MIME_EXT:
            continue
        width, height = int(info.get("width") or 0), int(info.get("height") or 0)
        if orientation == "tall" and width > height:
            continue
        if orientation == "wide" and height > width:
            continue
        artist = _strip_tags((meta.get("Artist") or {}).get("value") or "")
        label = _strip_tags((meta.get("LicenseShortName") or {}).get("value") or code) or UNKNOWN_LICENSE
        title = str(page.get("title") or "").removeprefix("File:")
        out.append(Candidate(
            source="wikimedia",
            key=str(page.get("pageid")),
            # The scaled URL keeps a 40 MB scan from arriving whole.
            url=str(info.get("thumburl") or info.get("url") or "").split("?")[0],
            page_url=str(info.get("descriptionurl") or ""),
            title=title,
            creator=artist,
            license=label,
            license_url=str((meta.get("LicenseUrl") or {}).get("value") or ""),
            attribution=f"\"{title}\" by {artist or 'unknown'}, Wikimedia Commons, {label}",
            width=width,
            height=height,
            mime=mime,
        ))
    return out


def search_pexels(query: str, orientation: str, api_key: str | None) -> list[Candidate]:
    params = {"query": query, "per_page": PAGE_SIZE}
    params.update(_orientation_param(orientation, {
        "_key": "orientation", "tall": "portrait", "wide": "landscape", "square": "square",
    }))
    data = _get_json(
        "https://api.pexels.com/v1/search?" + urllib.parse.urlencode(params),
        headers={"Authorization": api_key or ""},
    )
    out: list[Candidate] = []
    for item in data.get("photos") or []:
        src = item.get("src") or {}
        out.append(Candidate(
            source="pexels",
            key=str(item.get("id")),
            url=str(src.get("large2x") or src.get("large") or src.get("original") or ""),
            page_url=str(item.get("url") or ""),
            title=str(item.get("alt") or ""),
            creator=str(item.get("photographer") or ""),
            license="Pexels License",
            license_url="https://www.pexels.com/license/",
            attribution=f"Photo by {item.get('photographer')} on Pexels ({item.get('url')})",
            width=int(item.get("width") or 0),
            height=int(item.get("height") or 0),
            mime="image/jpeg",
        ))
    return out


def search_pixabay(query: str, orientation: str, api_key: str | None) -> list[Candidate]:
    params = {
        "key": api_key or "",
        "q": query,
        "image_type": "photo",
        "safesearch": "true",
        "per_page": max(3, PAGE_SIZE),  # Pixabay rejects per_page < 3
    }
    params.update(_orientation_param(orientation, {
        "_key": "orientation", "tall": "vertical", "wide": "horizontal",
    }))
    data = _get_json("https://pixabay.com/api/?" + urllib.parse.urlencode(params))
    out: list[Candidate] = []
    for item in data.get("hits") or []:
        out.append(Candidate(
            source="pixabay",
            key=str(item.get("id")),
            url=str(item.get("largeImageURL") or item.get("webformatURL") or ""),
            page_url=str(item.get("pageURL") or ""),
            title=str(item.get("tags") or ""),
            creator=str(item.get("user") or ""),
            license="Pixabay Content License",
            license_url="https://pixabay.com/service/license-summary/",
            attribution=f"Image by {item.get('user')} from Pixabay ({item.get('pageURL')})",
            width=int(item.get("imageWidth") or 0),
            height=int(item.get("imageHeight") or 0),
            mime="image/jpeg",
        ))
    return out


def _commons_file_info(title: str) -> dict:
    """Licence + author of one Commons/Wikipedia file, by its File: title."""
    params = {
        "action": "query", "titles": title, "prop": "imageinfo",
        "iiprop": "url|extmetadata|size|mime", "iiurlwidth": 2000, "format": "json",
    }
    for host in ("commons.wikimedia.org", "en.wikipedia.org"):
        try:
            data = _get_json(f"https://{host}/w/api.php?" + urllib.parse.urlencode(params))
        except (urllib.error.URLError, ValueError, OSError):
            continue
        for page in (data.get("query") or {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [None])[0]
            if info:
                return info
    return {}


def search_wikipedia(query: str, orientation: str, api_key: str | None) -> list[Candidate]:
    """The lead image of the matching Wikipedia article(s): for a named person
    this is almost always a portrait of exactly that person."""
    params = {
        "action": "query", "generator": "search", "gsrsearch": query,
        "gsrnamespace": 0, "gsrlimit": 3, "prop": "pageimages|info",
        "piprop": "original|name", "inprop": "url", "format": "json",
    }
    data = _get_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params))
    out: list[Candidate] = []
    pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    for page in pages:
        original = page.get("original") or {}
        url = str(original.get("source") or "")
        file_name = str(page.get("pageimage") or "")
        if not url or not file_name:
            continue
        info = _commons_file_info(f"File:{file_name}")
        meta = info.get("extmetadata") or {}
        mime = str(info.get("mime") or "") or ("image/png" if url.lower().endswith(".png") else "image/jpeg")
        if mime not in MIME_EXT:
            continue
        code = str((meta.get("License") or {}).get("value") or "").strip()
        if LICENSED_ONLY and not WIKIMEDIA_FREE.match(code):
            continue
        label = _strip_tags((meta.get("LicenseShortName") or {}).get("value") or code) or UNKNOWN_LICENSE
        artist = _strip_tags((meta.get("Artist") or {}).get("value") or "")
        width = int(info.get("width") or original.get("width") or 0)
        height = int(info.get("height") or original.get("height") or 0)
        article = str(page.get("title") or "")
        out.append(Candidate(
            source="wikipedia",
            key=str(page.get("pageid")),
            url=str(info.get("thumburl") or url).split("?")[0],
            page_url=str(info.get("descriptionurl") or page.get("fullurl") or ""),
            title=f"{article} ({file_name})",
            creator=artist,
            license=label,
            license_url=str((meta.get("LicenseUrl") or {}).get("value") or ""),
            attribution=f'"{file_name}" by {artist or "unknown"}, via Wikipedia article "{article}", {label}',
            width=width,
            height=height,
            mime=mime,
        ))
    return out


def search_google(query: str, orientation: str, api_key: str | None) -> list[Candidate]:
    """Google Images via the Custom Search JSON API (GOOGLE_API_KEY + GOOGLE_CSE_ID)."""
    cse_id = os.environ.get("GOOGLE_CSE_ID") or ""
    if not cse_id:
        raise ValueError("GOOGLE_CSE_ID is not set in .env")
    params = {
        "key": api_key or "", "cx": cse_id, "q": query, "searchType": "image",
        "num": min(10, PAGE_SIZE), "safe": "active", "imgSize": "large",
        "imgType": "photo",
    }
    if LICENSED_ONLY:
        params["rights"] = "cc_publicdomain|cc_attribute|cc_sharealike"
    data = _get_json("https://www.googleapis.com/customsearch/v1?" + urllib.parse.urlencode(params))
    out: list[Candidate] = []
    for item in data.get("items") or []:
        image = item.get("image") or {}
        width, height = int(image.get("width") or 0), int(image.get("height") or 0)
        if orientation == "tall" and width > height * 1.2:
            continue
        if orientation == "wide" and height > width * 1.2:
            continue
        mime = str(item.get("mime") or "")
        out.append(Candidate(
            source="google",
            key=str(item.get("link") or ""),
            url=str(item.get("link") or ""),
            page_url=str(image.get("contextLink") or ""),
            title=str(item.get("title") or ""),
            creator=str(item.get("displayLink") or ""),
            license=UNKNOWN_LICENSE,
            license_url="",
            attribution=f"Image from {item.get('displayLink')} ({image.get('contextLink')}) via Google Images",
            width=width,
            height=height,
            mime=mime if mime in MIME_EXT else "image/jpeg",
        ))
    return out


def search_bing(query: str, orientation: str, api_key: str | None) -> list[Candidate]:
    """Bing image search, keyless: the results page embeds one JSON blob per
    hit (m="{...}") with the full-size image URL and the page it came from."""
    filters = "+filterui:imagesize-large+filterui:photo-photo"
    if orientation == "tall":
        filters += "+filterui:aspect-tall"
    elif orientation == "wide":
        filters += "+filterui:aspect-wide"
    elif orientation == "square":
        filters += "+filterui:aspect-square"
    params = {"q": query, "first": "1", "count": str(PAGE_SIZE * 3), "adlt": "strict", "qft": filters}
    request = urllib.request.Request(
        "https://www.bing.com/images/async?" + urllib.parse.urlencode(params),
        headers={"User-Agent": BROWSER_UA, "Accept": "text/html", "Accept-Language": "en-US,en;q=0.9",
                 "Cookie": "SRCHHPGUSR=ADLT=STRICT"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        page = response.read().decode("utf-8", "replace")
    out: list[Candidate] = []
    for blob in re.findall(r'm="(\{[^"]*\})"', page):
        try:
            item = json.loads(html.unescape(blob))
        except json.JSONDecodeError:
            continue
        url = str(item.get("murl") or "")
        if not url.lower().startswith("http"):
            continue
        out.append(Candidate(
            source="bing",
            key=str(item.get("md5") or url),
            url=url,
            page_url=str(item.get("purl") or ""),
            title=_strip_tags(str(item.get("t") or "")),
            creator=urllib.parse.urlsplit(str(item.get("purl") or "")).netloc,
            license=UNKNOWN_LICENSE,
            license_url="",
            attribution=f"Image from {item.get('purl')} via Bing Images",
            # Bing does not put the size in the blob; the download checks it.
            width=0,
            height=0,
            mime="image/jpeg",
        ))
    return out


SEARCHERS = {
    "wikipedia": search_wikipedia,
    "wikimedia": search_wikimedia,
    "openverse": search_openverse,
    "google": search_google,
    "bing": search_bing,
    "pexels": search_pexels,
    "pixabay": search_pixabay,
}


def usable_sources(requested: list[str]) -> tuple[list[str], dict[str, str | None]]:
    """The sources we can actually call, with their keys; keyed ones drop out
    silently when the key is missing unless they were named explicitly."""
    keys: dict[str, str | None] = {}
    sources: list[str] = []
    for name in requested:
        key_name = KEY_NAMES.get(name)
        key = os.environ.get(key_name) if key_name else None
        if key_name and not key:
            continue
        sources.append(name)
        keys[name] = key
    return sources, keys


# --------------------------------------------------------------------------- #
# download
# --------------------------------------------------------------------------- #


def slugify(text: str, limit: int = 40) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text[:limit].rstrip("-") or "image"


def sniff_mime(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def image_size(data: bytes, mime: str) -> tuple[int, int]:
    """Pixel size of a downloaded file, from its header (0, 0 when unreadable)."""
    if mime == "image/png" and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    try:
        import cv2
        import numpy as np
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
        if image is not None:
            return int(image.shape[1]), int(image.shape[0])
    except Exception:
        pass
    return 0, 0


def download(url: str, timeout: float = 60) -> tuple[bytes, str]:
    # Web hosts found through Google/DuckDuckGo often refuse a bot user agent.
    request = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "image/*,*/*;q=0.8"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read()
    mime = sniff_mime(data)
    if not mime:
        raise ValueError("not a JPEG/PNG/WebP file")
    return data, mime


def next_index(project: Path) -> int:
    """Continue numbering after whatever is already in the folder."""
    highest = 0
    for path in available_images(project):
        match = re.match(r"(\d+)_", path.name)
        if match:
            highest = max(highest, int(match.group(1)))
    return highest + 1


@dataclass
class Credit:
    file: str
    query: str
    category: str
    why: str
    source: str
    title: str
    creator: str
    license: str
    license_url: str
    page_url: str
    attribution: str
    width: int
    height: int
    sha256: str


def load_credits(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data.get("images") or [] if isinstance(data, dict) else []


# --------------------------------------------------------------------------- #
# main loop
# --------------------------------------------------------------------------- #


def fetch(
    project: common.Project,
    queries: list[Query],
    *,
    count: int,
    sources: list[str],
    keys: dict[str, str | None],
    orientation: str,
    verbose: bool,
) -> list[Credit]:
    folder = project.folder / IMAGE_DIRNAME
    folder.mkdir(parents=True, exist_ok=True)
    credits_file = folder / CREDITS_FILENAME
    existing = load_credits(credits_file)
    taken_pages = {c.get("page_url") for c in existing}
    taken_hashes = {c.get("sha256") for c in existing}

    index = next_index(project.folder)
    written: list[Credit] = []
    # Per query: candidates not yet tried, refilled from the next (source,
    # search text) pair in that query's own rotation so no single library
    # dominates.  A query that finds nothing anywhere is retried once with
    # its last word dropped: Commons wants every word to match, so
    # "SLV 3 rocket launch" fails where "SLV 3 rocket" hits.
    pending: dict[str, list[Candidate]] = {q.query: [] for q in queries}
    rotation: dict[str, list[tuple[str, str]]] = {}
    ever_found: dict[str, int] = {q.query: 0 for q in queries}
    relaxed: set[str] = set()
    for position, q in enumerate(queries):
        order = list(sources)
        # Archival subjects (a named rocket, a historical figure) live on
        # Commons and Openverse; stock libraries go last for those.
        if q.person or q.archival:
            rank = {name: i for i, name in enumerate(ARCHIVAL_ORDER)}
            order.sort(key=lambda s: rank.get(s, len(rank)))
        else:
            order = order[position % len(order):] + order[:position % len(order)]
        rotation[q.query] = [(source, q.query) for source in order]
        # A named person: the bare name is the surest search on the archive
        # sources, so it is tried there before the fuller query.
        if q.person and q.person.lower() != q.query.lower():
            rotation[q.query] = [
                (source, q.person) for source in order if source in ARCHIVAL_ORDER[:2]
            ] + rotation[q.query]
    exhausted: set[str] = set()
    tried_keys: set[tuple[str, str]] = set()
    dead_sources: set[str] = set()

    passes = 0
    while len(written) < count and len(exhausted) < len(queries):
        passes += 1
        for q in queries:
            if len(written) >= count:
                break
            if q.query in exhausted:
                continue
            got = False
            while not got:
                if not pending[q.query]:
                    if not rotation[q.query]:
                        words = q.query.split()
                        if ever_found[q.query] == 0 and len(words) > 2 and q.query not in relaxed:
                            relaxed.add(q.query)
                            shorter = " ".join(words[:-1])
                            rotation[q.query] = [
                                (source, shorter) for source in sources if source not in dead_sources
                            ]
                            if verbose:
                                print(f"  relaxing {q.query!r} -> {shorter!r}")
                            continue
                        exhausted.add(q.query)
                        break
                    source, text = rotation[q.query].pop(0)
                    if source in dead_sources:
                        continue
                    try:
                        found = SEARCHERS[source](text, orientation, keys.get(source))
                    except urllib.error.HTTPError as exc:
                        print(f"  {source:9s} {text!r}: HTTP {exc.code}", file=sys.stderr)
                        if exc.code in (401, 403, 429):
                            # Bad key or out of quota: drop the source entirely.
                            dead_sources.add(source)
                        continue
                    except (urllib.error.URLError, ValueError, OSError) as exc:
                        print(f"  {source:9s} {text!r}: {str(exc)[:120]}", file=sys.stderr)
                        continue
                    smallest = MIN_SIDE_PERSON if q.person else MIN_SIDE
                    fresh = [
                        c for c in found
                        if c.url and (c.source, c.key) not in tried_keys
                        and c.page_url not in taken_pages
                        and (min(c.width, c.height) >= smallest or not (c.width and c.height))
                    ]
                    ever_found[q.query] += len(fresh)
                    if verbose:
                        print(f"  {source:9s} {text!r}: {len(found)} found, {len(fresh)} usable")
                    pending[q.query].extend(fresh)
                    time.sleep(0.4)  # polite to the keyless APIs
                    continue
                candidate = pending[q.query].pop(0)
                tried_keys.add((candidate.source, candidate.key))
                try:
                    data, mime = download(candidate.url)
                except (urllib.error.URLError, ValueError, OSError) as exc:
                    if verbose:
                        print(f"  skip {candidate.url[:80]}: {str(exc)[:80]}")
                    continue
                if not (candidate.width and candidate.height):
                    candidate.width, candidate.height = image_size(data, mime)
                    if min(candidate.width, candidate.height) < (MIN_SIDE_PERSON if q.person else MIN_SIDE):
                        if verbose:
                            print(f"  skip {candidate.url[:80]}: {candidate.width}x{candidate.height} too small")
                        continue
                digest = hashlib.sha256(data).hexdigest()
                if digest in taken_hashes:
                    continue
                taken_hashes.add(digest)
                taken_pages.add(candidate.page_url)
                name = f"{index:02d}_{slugify(q.query)}{MIME_EXT[mime]}"
                (folder / name).write_bytes(data)
                index += 1
                credit = Credit(
                    file=name, query=q.query, category=q.category, why=q.why,
                    source=candidate.source, title=candidate.title,
                    creator=candidate.creator, license=candidate.license,
                    license_url=candidate.license_url, page_url=candidate.page_url,
                    attribution=candidate.attribution,
                    width=candidate.width, height=candidate.height, sha256=digest,
                )
                written.append(credit)
                print(
                    f"  {name:44s} {candidate.source:9s} {candidate.license:18s} "
                    f"{len(data) / 1024:5.0f} KB  [{q.category}] {q.query}",
                    flush=True,
                )
                got = True
                # Save credits as we go so an interrupted run still has them.
                credits_file.write_text(
                    json.dumps(
                        {"images": existing + [asdict(c) for c in written]},
                        indent=2, ensure_ascii=False,
                    ) + "\n",
                    encoding="utf-8",
                )
    return written


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    parser = argparse.ArgumentParser(
        description="Download free-to-use photos matching a project's script into inspirations/images."
    )
    parser.add_argument("project", help="Folder holding script.txt (and input.json).")
    parser.add_argument(
        "-n", "--count", type=int, default=10,
        help="How many images to download (default 10).",
    )
    parser.add_argument(
        "--queries", type=int,
        help="How many distinct search queries to plan (default: about 3/4 of --count, at least 4).",
    )
    parser.add_argument(
        "--sources", default=",".join(SOURCES),
        help=f"Comma list from {', '.join(SOURCES)}. Keyed sources are skipped when "
             f"their key is not in .env (default: all).",
    )
    parser.add_argument(
        "--orientation", choices=("any", "tall", "wide", "square", "auto"), default="auto",
        help="Filter by shape; auto follows the brief's video_type (shorts -> tall).",
    )
    parser.add_argument("--provider", choices=common.PROVIDERS, default="openai", help="Text model provider for planning the queries.")
    parser.add_argument("--model", help="Text model for planning the queries.")
    parser.add_argument("--api-key", help="Override the text-model key from .env.")
    parser.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE)
    parser.add_argument("--retries", type=int, default=3, help="Attempts for the planning call.")
    parser.add_argument(
        "--licensed-only", action=argparse.BooleanOptionalAction, default=True,
        help="Keep only files with an explicit free-to-use licence (drops google/bing and "
             "unlicensed Commons/Openverse hits). On by default: sanitize_media.py fails a project "
             "whose frames use an unlicensed image. --no-licensed-only keeps everything for reference.",
    )
    parser.add_argument(
        "--clear", action="store_true",
        help="Delete what is already in inspirations/images before fetching.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Plan the queries and show them; download nothing.",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    if args.count < 1:
        parser.error("--count must be at least 1")
    common.load_env()
    project = common.load_project(args.project)
    folder = project.folder / IMAGE_DIRNAME

    global LICENSED_ONLY
    LICENSED_ONLY = bool(args.licensed_only)
    requested = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
    if LICENSED_ONLY:
        requested = [s for s in requested if s in LICENSED_SOURCES]
    unknown = [s for s in requested if s not in SOURCES]
    if unknown:
        parser.error(f"unknown source(s): {', '.join(unknown)}")
    sources, keys = usable_sources(requested)
    skipped = [s for s in requested if s not in sources]
    if not sources:
        raise SystemExit("No usable image source: include wikipedia/wikimedia/openverse/bing or add a key to .env.")

    orientation = args.orientation
    if orientation == "auto":
        aspect = project.default_aspect()
        orientation = "tall" if aspect in ("9:16", "3:4", "4:5") else "wide" if aspect == "16:9" else "square"

    wanted_queries = args.queries or max(4, math.ceil(args.count * 0.75))
    model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]

    print(f"project     {project.folder}")
    print(f"script      {len(project.script)} chars, ~{common.timecode(project.estimated_seconds())} spoken")
    print(f"images      {args.count} wanted, {len(available_images(project.folder))} already in {IMAGE_DIRNAME.as_posix()}")
    print(f"sources     {', '.join(sources)}" + (f"  (no key: {', '.join(skipped)})" if skipped else ""))
    print(f"shape       {orientation}")
    print(f"model       {args.provider}:{model}  -> {wanted_queries} queries")

    key = common.api_key_for(args.provider, args.api_key)
    if args.verbose:
        print(f"key         {common.mask(key)}")

    print("\nplanning queries ...")
    theme, queries = common.with_retries(
        lambda: normalise_queries(
            common.extract_json(common.complete_json(
                args.provider, model, SYSTEM, plan_prompt(project, wanted_queries), key,
                temperature=args.temperature, max_output_tokens=4000,
            )),
            wanted_queries,
        ),
        retries=args.retries, label="plan: ", verbose=args.verbose,
    )
    if theme:
        print(f"theme       {theme}")
    print(f"licence     {'explicit free licences only' if LICENSED_ONLY else 'any; unknown is recorded in credits.json'}")
    for q in queries:
        flag = f"  (person: {q.person})" if q.person else "  (archival)" if q.archival else ""
        print(f"  [{q.category:6s}] {q.query}{flag}" + (f"  - {q.why}" if q.why else ""))

    if args.dry_run:
        print("\n--dry-run: nothing downloaded.")
        return 0

    if args.clear and folder.is_dir():
        removed = 0
        for path in list(folder.iterdir()):
            if path.is_file() and (path.suffix.lower() in IMAGE_SUFFIXES or path.name == CREDITS_FILENAME):
                path.unlink()
                removed += 1
        print(f"\ncleared     {removed} files from {folder}")

    print(f"\nfetching {args.count} images ...")
    written = fetch(
        project, queries,
        count=args.count, sources=sources, keys=keys,
        orientation=orientation, verbose=args.verbose,
    )
    print(f"\n{len(written)} of {args.count} images written to {folder}")
    print(f"credits     {folder / CREDITS_FILENAME}")
    if len(written) < args.count:
        print(
            "Fewer than asked: every query ran out of usable results. Try more "
            "--queries, --orientation any, or add a keyed source.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
