"""Write script.txt - the narration the rest of the pipeline is built on.

Two ways to run it:

    python make_script.py                      # DB mode: next pending idea of the channel
    python make_script.py --count 3            # the next three, one after another
    python make_script.py --all                # every pending idea
    python make_script.py --topic-id 4         # one specific row
    python make_script.py --list               # show the queue, write nothing
    python make_script.py --dry-run            # print the prompt for the next idea, costs nothing

    python make_script.py project-day3         # folder mode: <project>/input.json -> script.txt

DB mode reads db/<CHANNEL_NAME>.sqlite3 (created by setup_db.py, or on first
run): the system prompt from `script_system_prompt` (built-in prompt when the
table is missing or empty), the queue from `<channel>_Content` (rows not
marked Completed, highest priority first), the opening patterns from
`allowed_hooks`, rules from `script_constraints`, the house style from
`script_examples` and everything else from `channel_settings`. Every non-empty
column of the row that is not bookkeeping goes into the brief, and every
already-Completed script is shown to the writer so the new one differs.

For each idea it writes a fresh project folder (random name, recorded in the
row's `folder_name`) laid out like project-day-S:

    <folder>/script.txt                the narration
    <folder>/input.json                the brief, for the later stages
    <folder>/notes.txt                 verified facts, when the row has any
    <folder>/diagram_prompt.txt        viewer-satisfaction guidance for make_diagrams.py
    <folder>/inspirations/3d_models/   (empty, ready for models)
    <folder>/inspirations/images/
    <folder>/inspirations/thumbnail/

then stores the script in `final_script`, marks the row Completed = 1 and
leaves `pipeline_status` = pending for run_video_pipeline.py.

Real names, titles and dates come from notes.txt / the row's verified_facts,
not from the model. Without them a "based_on_real_event" brief is written
without them, on purpose: a script that invents a film title is worse than one
that omits it.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import re
import sys
from pathlib import Path

import channel_db as cdb
import common
import playbook

DEFAULT_TEMPERATURE = 0.9
NOTES_FILENAME = "notes.txt"
EXAMPLE_FILENAME = "script_example.txt"
DIAGRAM_PROMPT_FILENAME = "diagram_prompt.txt"
INSPIRATION_DIRS = ("inspirations/3d_models", "inspirations/images", "inspirations/thumbnail")

# Word count tolerance before the response is rejected and re-rolled.
WORD_TOLERANCE = 0.25

# Longest a video_type is expected to run before the mismatch is worth saying
# out loud. A "shorts" brief asking for 1000 words is not refused, only flagged.
SANE_WORDS = {"shorts": 400}

# Average characters per word, for turning a word target into a spoken estimate.
# Devanagari words are shorter on the page than Latin ones.
CHARS_PER_WORD = {"hi": 5.5, "mr": 5.5, "ta": 6.5, "default": 6.0}

# How many earlier scripts are quoted in full; every earlier one is listed by
# title and opening only. Overridden by channel_settings.previous_scripts_in_prompt.
PREVIOUS_IN_FULL = 3
PREVIOUS_LISTED = 8

SYSTEM = """You are the writer for a short documentary-style narration series.
You are given the brief for one episode and you return the finished narration —
the words a single voice reads aloud, nothing else.

Rules:
- Write in the language named by "output.script_language", and obey
  "output.script_style" exactly.
- Narration only. No headings, no timestamps, no speaker labels, no stage
  directions, no bracketed cues, no markdown, no scene numbers. Nothing that
  would be read aloud by mistake or have to be deleted by hand.
- One paragraph per spoken beat. Short paragraphs; a single sentence is fine.
  The paragraph breaks are load-bearing — the shot list is cut against them.
- Obey every entry in "constraints" and stay away from everything in
  "theme_details.avoid".
- "theme_details.open_style" governs how the episode opens.
- The last paragraph is exactly "output.closing_line", word for word.
- Facts: for any real person, film, place, organisation, date or event, use only
  what the "Verified facts" section gives you. Never invent a title, a name, a
  number or a date, and never reach for one you merely remember. If a fact you
  want is not there, tell the story without it — an unnamed captain, an unnamed
  film — rather than guessing.
- If an "Allowed hooks" section is given, open with one of those patterns and
  name it in "hook_type". If "Episodes already published" are given, make this
  one different from every one of them in hook, scene and punchline.

Return a single JSON object:

{"title": "<the episode title, in the script's language>",
 "thumbnail_text": "<2-4 words for the thumbnail that do not repeat the title>",
 "hook_type": "<the allowed hook used, or an empty string>",
 "paragraphs": ["<paragraph>", "<paragraph>", ...]}

Return only the JSON object. No commentary, no markdown fence."""

NO_NOTES_RULE = """This brief is marked "based_on_real_event" but no verified facts were
supplied. Write the story without naming anything real: no film title, no
person's name, no organisation, no date, no place name, no statistic. Refer to
people by their role. The teaching still has to land — carry it on the scene
itself, not on a name."""


def read_notes(folder: Path, override: str | None) -> tuple[Path | None, str]:
    """The verified-facts file. The default path is allowed to be absent; one
    named explicitly on the command line is not."""
    if override:
        path = Path(override).resolve()
        if not path.is_file():
            raise SystemExit(f"No such notes file: {path}")
    else:
        path = folder / NOTES_FILENAME
        if not path.is_file():
            return None, ""
    text = path.read_text(encoding="utf-8").strip()
    return path, text


def resolve_words(brief: dict, override: int | None) -> int:
    """The word target. The preset for this video_type wins; the top-level
    word_limit is only used when that preset is blank."""
    if override:
        return override
    video_type = str(brief.get("video_type") or "shorts")
    presets = brief.get("video_type_presets") or {}
    preset = presets.get(video_type) or {}
    for value in (preset.get("word_limit"), brief.get("word_limit")):
        try:
            words = int(str(value).strip())
        except (TypeError, ValueError):
            continue
        if words > 0:
            return words
    return common.WORD_LIMITS.get(video_type, common.WORD_LIMITS["shorts"])


def chars_per_word(language: str) -> float:
    return CHARS_PER_WORD.get(language, CHARS_PER_WORD["default"])


def estimated_seconds(words: int, language: str) -> float:
    cps = common.CHARS_PER_SECOND.get(language, common.CHARS_PER_SECOND["default"])
    return words * chars_per_word(language) / cps


def hooks_section(hooks: list[dict]) -> str:
    lines = ["## Allowed hooks", "",
             "Open with exactly one of these patterns and return its name in \"hook_type\". "
             "Heavier weight = use more often across the series; if the brief names a "
             "\"hook_type\", use that one.", ""]
    for hook in hooks:
        lines.append(f"- **{hook['name']}** (weight {hook.get('weight', 1)}): {hook['pattern']}")
        if hook.get("example"):
            lines.append(f"  example: {hook['example']}")
        if hook.get("best_for"):
            lines.append(f"  best for: {hook['best_for']}")
    return "\n".join(lines)


def constraints_section(rules: list[dict]) -> str:
    groups: dict[str, list[str]] = {}
    for rule in rules:
        groups.setdefault(str(rule.get("kind") or "rule"), []).append(str(rule["text"]))
    titles = {"rule": "Constraints", "avoid": "Avoid", "style": "Style"}
    parts = []
    for kind, texts in groups.items():
        parts.append(f"## {titles.get(kind, kind.title())}\n\n" + "\n".join(f"- {t}" for t in texts))
    return "\n\n".join(parts)


def previous_section(previous: list[dict], *, in_full: int, listed: int) -> str:
    """Earlier episodes, newest first: the last few in full, the rest as a
    title and opening, so the writer can steer clear of them."""
    if not previous:
        return ""
    lines = ["## Episodes already published", "",
             "This episode must differ from all of these in its hook, its opening image, "
             "its scene, its teaching (unless the brief repeats one on purpose) and its "
             "punchline. Reuse the voice, never the material.", ""]
    for index, row in enumerate(previous[:listed]):
        title = str(row.get("script_title") or row.get("title") or row.get("topic") or "").strip()
        script = str(row.get(cdb.SCRIPT_COLUMN) or "").strip()
        hook = str(row.get("hook_used") or "").strip()
        head = f"### {title}" + (f"  (hook: {hook})" if hook else "")
        lines.append(head)
        if index < in_full and script:
            lines.append("")
            lines.append(script)
        else:
            opening = " ".join(script.split())[:220]
            lines.append(f"topic: {row.get('topic', '')}")
            if opening:
                lines.append(f"opens: {opening}…")
        lines.append("")
    rest = previous[listed:]
    if rest:
        lines.append("Also published (titles only): " + "; ".join(
            str(r.get("script_title") or r.get("title") or r.get("topic") or "") for r in rest
        ))
    return "\n".join(lines).rstrip()


def build_prompt(
    brief: dict,
    *,
    words: int,
    duration: float,
    notes: str,
    example: str,
    based_on_real_event: bool,
    hooks: list[dict] | None = None,
    rules: list[dict] | None = None,
    previous: list[dict] | None = None,
    channel: dict | None = None,
    previous_in_full: int = PREVIOUS_IN_FULL,
    previous_listed: int = PREVIOUS_LISTED,
    shape: dict | None = None,
) -> str:
    parts = []
    if channel:
        parts.append("## The channel\n\n" + "\n".join(
            f"- {key}: {value}" for key, value in channel.items() if value
        ))
    parts.append(
        "## The brief for this episode\n\n```json\n"
        + json.dumps(brief, ensure_ascii=False, indent=2)
        + "\n```"
    )

    if notes:
        parts.append(
            "## Verified facts\n\nEverything real in the script must come from "
            "here. Nothing else is verified.\n\n" + notes
        )
    elif based_on_real_event:
        parts.append("## Verified facts\n\nNone supplied.\n\n" + NO_NOTES_RULE)

    if hooks:
        parts.append(hooks_section(hooks))
    if shape:
        parts.append(playbook.script_section(shape))
    if rules:
        parts.append(constraints_section(rules))

    if example:
        # Say how long the example is. Without this the model matches its
        # length instead of the target and comes back short every time.
        note = ""
        example_words = word_count(example)
        if example_words and abs(example_words - words) > words * 0.15:
            longer = "shorter" if example_words < words else "longer"
            note = (
                f" It is {example_words} words, {longer} than this episode's "
                f"{words}-word target — match its voice, not its length."
            )
        parts.append(
            "## House style\n\nA previous episode of this series. Match its "
            "voice, its rhythm, its paragraph length and how it turns from the "
            "story to the teaching. Do not reuse its content, its subject or "
            f"its sentences.{note}\n\n" + example
        )

    if previous:
        parts.append(previous_section(previous, in_full=previous_in_full, listed=previous_listed))

    closing = str((brief.get("output") or {}).get("closing_line") or "").strip()
    low, high = word_window(words)
    episode = [
        "## This episode",
        "",
        f"- {words} words, which is roughly {common.timecode(duration)} of "
        f"narration. Anything under {low} words or over {high} is rejected, so "
        f"count as you go and give the story the room it needs to reach "
        f"{words}.",
        f"- Roughly {max(4, round(words / 22))} paragraphs, one spoken beat "
        f"each, in the order they are read.",
    ]
    if closing:
        episode.append(f'- The final paragraph is exactly: "{closing}"')
    parts.append("\n".join(episode))

    return "\n\n".join(parts) + "\n"


# Things "no headings, no timestamps, narration only" rules out. A response
# carrying any of them is re-rolled rather than cleaned up.
BANNED = (
    (re.compile(r"^\s*#"), "a markdown heading"),
    (re.compile(r"^\s*[-*]\s"), "a bullet"),
    # Only a cue: "[00:12]" or "00:12 - ..." at the start. "1:10 AM। ..." and
    # "रात 11:40।" are times of day this channel's hooks open with.
    (re.compile(r"^\s*(?:\[\d{1,2}:\d{2}(?::\d{2})?\]|\d{1,2}:\d{2}(?::\d{2})?\s*[-–—:]\s)"), "a timecode"),
    (re.compile(r"^\s*\[.*\]\s*$"), "a bracketed direction"),
    # All-caps or a named narrator only: an ordinary sentence may open with a
    # capitalised word and a colon, and that is not a speaker label.
    (
        re.compile(r"^\s*(?:[A-Z][A-Z0-9 ]{1,20}|Narrator|Voice(?:over)?|Speaker\s*\d*)\s*:"),
        "a speaker label",
    ),
)


def normalise(data: dict, brief: dict, *, words: int) -> dict:
    """Validate the response into {title, thumbnail_text, hook_type,
    paragraphs}. Raises ValueError so common.with_retries re-rolls rather than
    writing a broken script."""
    raw = data.get("paragraphs")
    if isinstance(raw, str):  # a model that ignored the list
        raw = [p for p in raw.split("\n") if p.strip()]
    if not isinstance(raw, list) or not raw:
        raise ValueError("the response has no 'paragraphs' list")

    paragraphs: list[str] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, str):
            raise ValueError(f"paragraph {index} is not a string")
        text = re.sub(r"\s+", " ", item).strip()
        if not text:
            continue
        for pattern, what in BANNED:
            if pattern.search(text):
                raise ValueError(f"paragraph {index} contains {what}: {text[:60]!r}")
        paragraphs.append(text)

    if not paragraphs:
        raise ValueError("every paragraph in the response was empty")

    count = word_count(" ".join(paragraphs))
    low, high = word_window(words)
    if not low <= count <= high:
        raise WordCountMiss(
            f"the script is {count} words, outside the {low}-{high} window "
            f"around the {words}-word target",
            data=data, paragraphs=paragraphs, count=count,
        )

    # The sign-off may carry a tail — day-2 ends "बुद्ध लास्टमाइल। मिलते हैं अगले
    # मोड़ पर।" — so containing the line counts; only a missing one is appended.
    closing = str((brief.get("output") or {}).get("closing_line") or "").strip()
    if closing and closing not in paragraphs[-1]:
        paragraphs.append(closing)

    return {
        "title": str(data.get("title") or "").strip(),
        "thumbnail_text": str(data.get("thumbnail_text") or "").strip(),
        "hook_type": str(data.get("hook_type") or "").strip(),
        "paragraphs": paragraphs,
    }


class WordCountMiss(ValueError):
    """A usable script of the wrong length. Carries the draft so the next
    attempt can revise it to length instead of re-rolling blind."""

    def __init__(self, message: str, *, data: dict, paragraphs: list[str], count: int):
        super().__init__(message)
        self.data = data
        self.paragraphs = paragraphs
        self.count = count


def revision_prompt(prompt: str, miss: WordCountMiss, *, words: int) -> str:
    """The original prompt plus the missed draft and how far off it was."""
    low, high = word_window(words)
    if miss.count > high:
        change = (
            f"It is {miss.count - words} words too long. Cut it: drop repeated "
            f"points, merge beats that say the same thing, shorten the story "
            f"setup. Keep the hook, the teaching, the takeaway and the closing line."
        )
    else:
        change = (
            f"It is {words - miss.count} words too short. Give the story more "
            f"room: a concrete detail in the scene, one more beat in the turn to "
            f"the teaching. Do not pad with repetition."
        )
    draft = json.dumps(
        {**miss.data, "paragraphs": miss.paragraphs}, ensure_ascii=False, indent=2
    )
    return (
        f"{prompt}\n## Revise your previous draft\n\n"
        f"Your previous draft was {miss.count} words; the accepted window is "
        f"{low}-{high} and the target is {words}. {change} Return the full "
        f"revised script in the same JSON shape.\n\n{draft}\n"
    )


def word_count(text: str) -> int:
    return len([w for w in re.split(r"\s+", text.strip()) if w])


def word_window(words: int) -> tuple[int, int]:
    return round(words * (1 - WORD_TOLERANCE)), round(words * (1 + WORD_TOLERANCE))


def write_script(paragraphs: list[str], out: Path) -> str:
    script = "\n\n".join(paragraphs) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(script, encoding="utf-8")
    return script


def report_written(out: Path, script: str, paragraphs: list[str], language: str,
                   result: dict) -> None:
    chars = len(re.sub(r"\s+", " ", script).strip())
    cps = common.CHARS_PER_SECOND.get(language, common.CHARS_PER_SECOND["default"])
    if result.get("title"):
        print(f"\ntitle       {result['title']}")
    if result.get("thumbnail_text"):
        print(f"thumbnail   {result['thumbnail_text']}")
    if result.get("hook_type"):
        print(f"hook        {result['hook_type']}")
    print(
        f"\n{out}  ({len(paragraphs)} paragraphs, {word_count(script)} words, "
        f"{chars} chars, ~{common.timecode(chars / cps)} spoken)"
    )


def generate(args, system: str, prompt: str, brief: dict, *, words: int, key: str) -> dict | None:
    """One script from the model, or None after the retries are spent."""
    model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]

    # The last wrong-length draft: the next attempt revises it rather than
    # re-rolling the same prompt, which tends to miss by the same amount.
    last_miss: list[WordCountMiss] = []

    def attempt() -> dict:
        text = revision_prompt(prompt, last_miss[-1], words=words) if last_miss else prompt
        raw = common.complete_json(
            args.provider, model, system, text, key,
            temperature=args.temperature,
            max_output_tokens=args.max_output_tokens,
        )
        try:
            return normalise(common.extract_json(raw), brief, words=words)
        except WordCountMiss as miss:
            last_miss.append(miss)
            print(f"  draft       {miss.count} words; revising toward {words}", flush=True)
            raise

    print("\nwriting the script...", flush=True)
    try:
        return common.with_retries(attempt, retries=args.retries, verbose=args.verbose)
    except common.FatalApiError as exc:
        # A key or billing problem fails every idea the same way: stop now.
        raise SystemExit(f"\n{args.provider} refused the request: {exc}") from exc
    except ValueError as exc:
        # Every attempt came back unusable. This is a brief the model cannot
        # satisfy, not a transient failure, so say what to change.
        low, high = word_window(words)
        print(f"\nGave up after {args.retries} attempts: {exc}", file=sys.stderr)
        if isinstance(exc, WordCountMiss):
            fit = "shorter" if exc.count < low else "longer"
            print(
                f"The brief asks for {words} words ({low}-{high} accepted). If "
                f"the script keeps coming back {'short' if fit == 'shorter' else 'long'}, "
                f"the story wants to be {fit} than the target: rerun with --words "
                f"closer to what it returned, or change word_limit on the row.",
                file=sys.stderr,
            )
        return None
    except Exception as exc:  # 503s, timeouts: transient, the idea stays pending
        print(f"\nGave up after {args.retries} attempts: {str(exc)[:300]}", file=sys.stderr)
        print("The idea stays pending; rerun later or pass --provider openai.", file=sys.stderr)
        return None


# --------------------------------------------------------------------------- #
# folder mode: <project>/input.json -> script.txt
# --------------------------------------------------------------------------- #


def run_folder_mode(args, system: str, system_from: str) -> int:
    folder, brief = common.load_brief(args.project)
    if not brief:
        raise SystemExit(f"No input.json in {folder}. There is nothing to write from.")

    language = str(brief.get("language") or "en").lower()
    video_type = str(brief.get("video_type") or "shorts")
    based_on_real_event = bool((brief.get("theme_details") or {}).get("based_on_real_event"))

    words = resolve_words(brief, args.words)
    duration = estimated_seconds(words, language)

    notes_path, notes = read_notes(folder, args.notes)
    example_path = (
        None if args.no_example
        else common.find_example(folder, EXAMPLE_FILENAME, args.example)
    )
    example = example_path.read_text(encoding="utf-8").strip() if example_path else ""

    prompt = build_prompt(
        brief,
        words=words, duration=duration, notes=notes, example=example,
        based_on_real_event=based_on_real_event,
    )

    out = Path(args.out) if args.out else folder / "script.txt"
    model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]

    print(f"project     {folder}")
    print(f"brief       {video_type}, {language}, {words} words (~{common.timecode(duration)})")
    print(f"system      {system_from}")
    print(f"notes       {notes_path if notes_path else 'none'}")
    print(f"example     {example_path if example_path else 'none'}")
    print(f"model       {args.provider}:{model}")
    print(f"out         {out}")

    sane = SANE_WORDS.get(video_type)
    if sane and words > sane:
        print(
            f"\nwarning: video_type is \"{video_type}\" but the brief asks for "
            f"{words} words (~{common.timecode(duration)}). Writing it as asked; "
            f"pass --words to override.",
            file=sys.stderr,
        )
    if based_on_real_event and not notes:
        print(
            f"\nwarning: this brief is based on a real event and there is no "
            f"{NOTES_FILENAME} in {folder}. The script will be written without "
            f"real names, titles or dates rather than inventing them. Add "
            f"{NOTES_FILENAME} and rerun with --force to include them.",
            file=sys.stderr,
        )

    if args.dry_run:
        print("\n--- system ---\n" + system)
        print("\n--- user ---\n" + prompt)
        return 0

    if out.exists() and not args.force:
        print(f"\n{out} already exists. Pass --force to overwrite.", file=sys.stderr)
        return 1

    key = common.api_key_for(args.provider, args.api_key)
    if args.verbose:
        print(f"key         {common.mask(key)}")

    result = generate(args, system, prompt, brief, words=words, key=key)
    if result is None:
        return 1
    script = write_script(result["paragraphs"], out)
    report_written(out, script, result["paragraphs"], language, result)
    return 0


# --------------------------------------------------------------------------- #
# DB mode: <channel>_Content -> a new project folder per idea
# --------------------------------------------------------------------------- #


def db_brief(row: dict, settings: dict) -> tuple[dict, dict]:
    """(brief for the prompt, input.json for the folder) from a content row
    and the channel settings. Every non-bookkeeping column of the row is the
    topic; the channel supplies series, language, style and closing line."""
    fields = cdb.brief_fields(row)
    video_type = str(fields.pop("video_type", None) or settings.get("video_type") or "shorts")
    language = str(fields.pop("language", None) or settings.get("language") or "hi").lower()
    limit = fields.pop("word_limit", None) or settings.get(f"word_limit_{video_type}") \
        or common.WORD_LIMITS.get(video_type, common.WORD_LIMITS["shorts"])
    avoid = fields.pop("avoid", None)
    fields.pop("verified_facts", None)   # goes into the "Verified facts" section, not the JSON
    avoid_list = [a.strip() for a in re.split(r"[\n;]+|,\s", str(avoid or "")) if a.strip()]

    brief = {
        "series": settings.get("series") or "",
        "language": language,
        "video_type": video_type,
        "word_limit": int(limit),
        "topic_details": fields,
        "theme_details": {
            "tone": fields.get("tone", ""),
            "based_on_real_event": False,
            "avoid": avoid_list,
        },
        "output": {
            "format": "narration_only",
            "script_language": settings.get("script_language") or language,
            "script_style": settings.get("script_style") or "",
            "closing_line": settings.get("closing_line") or "",
        },
    }
    input_json = dict(brief)
    input_json["channel"] = settings.get("_channel", "")
    input_json["content_id"] = row.get("id")
    input_json["video_type_presets"] = {
        "shorts": {"word_limit": int(settings.get("word_limit_shorts") or common.WORD_LIMITS["shorts"])},
        "full_length": {"word_limit": int(settings.get("word_limit_full_length") or common.WORD_LIMITS["full_length"])},
    }
    return brief, input_json


def channel_summary(settings: dict) -> dict:
    keys = ("series", "description", "audience", "one_line_label")
    return {key: settings[key] for key in keys if settings.get(key)}


def create_project_folder(root: Path, name: str, *, script: str, input_json: dict,
                          notes: str, diagram_prompt: str) -> Path:
    """The project-day-S layout: script.txt beside the empty inspiration folders."""
    folder = root / name
    folder.mkdir(parents=True, exist_ok=False)
    for sub in INSPIRATION_DIRS:
        (folder / sub).mkdir(parents=True, exist_ok=True)
    (folder / "script.txt").write_text(script, encoding="utf-8")
    (folder / "input.json").write_text(
        json.dumps(input_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if notes:
        (folder / NOTES_FILENAME).write_text(notes.strip() + "\n", encoding="utf-8")
    if diagram_prompt:
        (folder / DIAGRAM_PROMPT_FILENAME).write_text(diagram_prompt.strip() + "\n", encoding="utf-8")
    return folder


def list_queue(conn, channel: str) -> None:
    total, done = cdb.count_topics(conn, channel)
    print(f"\n{cdb.content_table(channel)}: {total} rows, {done} completed, {total - done} pending\n")
    for row in cdb.pending_topics(conn, channel):
        print(f"  #{row['id']:<3} p{row.get('priority') or 0}  {row['topic']}")
    for row in cdb.completed_topics(conn, channel):
        print(f"  #{row['id']:<3} done  {row['topic'][:60]}  -> {row.get(cdb.FOLDER_COLUMN)}  [{row.get('pipeline_status')}]")


def run_db_mode(args, conn, channel: str, system: str, system_from: str) -> int:
    table = cdb.content_table(channel)
    settings = cdb.settings(conn)
    settings["_channel"] = channel

    if args.list:
        list_queue(conn, channel)
        return 0

    if args.all:
        limit = None
    else:
        limit = args.count if args.topic_id is None else 1
    pending = cdb.pending_topics(conn, channel, limit=limit, topic_id=args.topic_id)
    if not pending:
        total, done = cdb.count_topics(conn, channel)
        if args.topic_id is not None:
            raise SystemExit(
                f"No pending row with id {args.topic_id} in {table} "
                f"(it is either Completed or does not exist). Run --list to see the queue."
            )
        raise SystemExit(
            f"Nothing left to write: every row in {table} is marked {cdb.COMPLETED_COLUMN} = 1 "
            f"({done} of {total}). Add ideas with:\n"
            f"    python setup_db.py --add-topic \"...\"\n"
            f"or append them to channels/{channel}/content.json and run setup_db.py, "
            f"or set {cdb.COMPLETED_COLUMN} = 0 on a row to write it again."
        )

    hooks = cdb.hooks(conn)
    rules = cdb.constraints(conn)
    db_examples = cdb.examples(conn)
    if args.no_example:
        example, example_from = "", "none (--no-example)"
    elif args.example:
        path = Path(args.example).resolve()
        if not path.is_file():
            raise SystemExit(f"No such file: {path}")
        example, example_from = path.read_text(encoding="utf-8").strip(), str(path)
    elif db_examples:
        example, example_from = str(db_examples[0]["script"]).strip(), f"{cdb.EXAMPLES_TABLE} #{db_examples[0]['id']}"
    else:
        path = common.find_example(common.HERE / "sample_project", EXAMPLE_FILENAME)
        example = path.read_text(encoding="utf-8").strip() if path else ""
        example_from = str(path) if path else "none"

    listed = int(settings.get("previous_scripts_in_prompt") or PREVIOUS_LISTED)
    temperature = args.temperature
    if temperature is None:
        temperature = float(settings.get("temperature") or DEFAULT_TEMPERATURE)
    args.temperature = temperature
    model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]
    prefix = str(settings.get("folder_prefix") or "project-")
    diagram_prompt = str(settings.get("diagram_prompt") or "")

    print(f"channel     {channel}  ({cdb.db_path(channel)})")
    print(f"queue       {len(pending)} of {cdb.count_topics(conn, channel)[0]} row(s) to write from {table}")
    print(f"system      {system_from}")
    print(f"hooks       {len(hooks)} allowed; rules {len(rules)}")
    print(f"example     {example_from}")
    print(f"model       {args.provider}:{model}  temperature {temperature}")

    key = None if args.dry_run else common.api_key_for(args.provider, args.api_key)
    if key and args.verbose:
        print(f"key         {common.mask(key)}")

    # Content class, structure and hook are rotated from the channel's usage
    # log, so consecutive scripts never share a shape; see playbook.py.
    playbook.prepare(conn, channel)
    rng = random.Random()

    failures = 0
    for number, row in enumerate(pending, start=1):
        brief, input_json = db_brief(row, settings)
        shape = playbook.choose_script_shape(
            conn, rng, settings, hooks, hook=str(row.get("hook_type") or "").strip() or None,
        )
        if shape["hook"]:
            brief["topic_details"]["hook_type"] = shape["hook"]
        language = brief["language"]
        words = args.words or int(brief["word_limit"])
        duration = estimated_seconds(words, language)
        notes = str(row.get("verified_facts") or "").strip()
        previous = cdb.completed_topics(conn, channel)   # re-read: grows as we go

        prompt = build_prompt(
            brief, words=words, duration=duration, notes=notes, example=example,
            based_on_real_event=False, hooks=hooks, rules=rules, previous=previous,
            channel=channel_summary(settings),
            previous_in_full=PREVIOUS_IN_FULL, previous_listed=listed, shape=shape,
        )

        print(f"\n{'-' * 70}\n[{number}/{len(pending)}] #{row['id']}  {row['topic']}")
        print(f"brief       {brief['video_type']}, {language}, {words} words (~{common.timecode(duration)})")
        print(f"previous    {len(previous)} published episode(s) shown to the writer")
        print(f"facts       {'from verified_facts' if notes else 'none'}")
        print(f"shape       {shape['content_class']} / {shape['script_structure']}"
              + (f" / hook {shape['hook']}" if shape['hook'] else ""))

        if args.dry_run:
            print("\n--- system ---\n" + system)
            print("\n--- user ---\n" + prompt)
            print("\n--dry-run: nothing written, nothing marked.")
            return 0

        result = generate(args, system, prompt, brief, words=words, key=key)
        if result is None:
            failures += 1
            if not args.continue_on_error:
                return 1
            continue

        name = cdb.unused_folder_name(common.HERE, prefix)
        if result["title"]:
            input_json["topic_details"] = {**input_json["topic_details"], "title": result["title"]}
        if result["thumbnail_text"]:
            input_json["topic_details"]["thumbnail_text"] = result["thumbnail_text"]
        # upload_artifacts packages the video in the class the script was written in.
        input_json["packaging"] = {
            "content_class": shape["content_class"], "script_structure": shape["script_structure"],
        }
        script = "\n\n".join(result["paragraphs"]) + "\n"
        folder = create_project_folder(
            common.HERE, name, script=script, input_json=input_json,
            notes=notes, diagram_prompt=diagram_prompt,
        )
        cdb.mark_completed(
            conn, channel, int(row["id"]), script=script.strip(), folder=name,
            title=result["title"], hook=result["hook_type"],
            thumbnail_text=result["thumbnail_text"],
        )
        playbook.record(conn, name, {**shape, "hook": result["hook_type"] or shape["hook"]})
        report_written(folder / "script.txt", script, result["paragraphs"], language, result)
        print(f"db          #{row['id']} marked {cdb.COMPLETED_COLUMN} = 1, folder_name = {name}")

    if failures:
        print(f"\n{failures} of {len(pending)} idea(s) could not be written; they stay pending.",
              file=sys.stderr)
        return 1
    print(f"\nNext: python run_video_pipeline.py    (picks the new folder(s) up from the DB)")
    return 0


# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write script.txt from the channel database, or from a project's input.json.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("project", nargs="?",
                        help="Folder holding input.json (folder mode). Omit for DB mode.")
    parser.add_argument("--channel", help="Channel name. Default: CHANNEL_NAME from .env.")
    parser.add_argument("--count", type=int, default=1, help="DB mode: how many pending ideas to write.")
    parser.add_argument("--all", action="store_true", help="DB mode: write every pending idea.")
    parser.add_argument("--topic-id", type=int, help="DB mode: write this row only.")
    parser.add_argument("--list", action="store_true", help="DB mode: show the queue and exit.")
    parser.add_argument("--continue-on-error", action="store_true",
                        help="DB mode: keep going when one idea fails.")

    parser.add_argument(
        "--provider", choices=common.PROVIDERS, default="openai",
        help="Which LLM writes the script.",
    )
    parser.add_argument("--model", help="Override the provider's default text model.")
    parser.add_argument("--api-key", help="Override the key from .env.")

    parser.add_argument(
        "--words", type=int,
        help="Word target. Default: from the row / channel settings, or input.json's presets.",
    )
    parser.add_argument(
        "--notes",
        help=f"Folder mode: verified facts to write from. Default: <project>/{NOTES_FILENAME}.",
    )
    parser.add_argument(
        "--example", help=f"A previous script to match in style. Default: the DB's "
        f"script_examples, then sample_project/{EXAMPLE_FILENAME}.",
    )
    parser.add_argument(
        "--no-example", action="store_true",
        help="Write without a house-style example.",
    )

    parser.add_argument("--out", help="Folder mode: output path. Default: <project>/script.txt.")
    parser.add_argument(
        "--temperature", type=float, default=None,
        help=f"Sampling temperature. Default: channel_settings.temperature, else {DEFAULT_TEMPERATURE}.",
    )
    parser.add_argument("--max-output-tokens", type=int, help="Response length cap.")
    parser.add_argument("--retries", type=int, default=3, help="Attempts before giving up.")
    parser.add_argument(
        "--force", action="store_true", help="Folder mode: overwrite an existing script.txt."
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

    # The database is the one place the system prompt is looked for, in both
    # modes. A channel without one (no CHANNEL_NAME) still runs folder mode
    # on the built-in prompt.
    conn = None
    system, system_from = SYSTEM, "built-in prompt"
    try:
        channel = cdb.channel_name(args.channel)
    except SystemExit:
        if not args.project:
            raise
        channel = ""
    if channel:
        conn = cdb.connect(channel, create=True)
        cdb.ensure_schema(conn, channel)
        found, where = cdb.system_prompt(conn)
        if found:
            system, system_from = found, where
        else:
            system_from = f"built-in prompt ({where})"

    if args.temperature is None and args.project:
        args.temperature = DEFAULT_TEMPERATURE

    try:
        if args.project:
            return run_folder_mode(args, system, system_from)
        return run_db_mode(args, conn, channel, system, system_from)
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
