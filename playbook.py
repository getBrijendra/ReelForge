"""The packaging playbook as data, and the rotation that picks from it.

Good clickbait opens a curiosity gap the video actually closes. The pieces
here - content classes, title formulas, psychological triggers, thumbnail
creatives and devices, description openings, script structures - are chosen
per episode by channel_db.pick_technique(): weighted random, never what the
last episodes used, leaning toward what has been used least. Every choice is
counted in the channel database (technique_usage, technique_log), so the
order differs every time and the channel never feels like one template.

    make_script.py          content class, script structure, hook
    make_upload_artifacts   title formulas, triggers, creative, device,
                            description opening, thumbnail layout
    make_diagrams.py        3D subjects and library assets (recently used
                            ones are kept out of the planner's reach)

A channel can re-weight or switch off any name with the channel setting
`technique_weights`: {"content_class": {"villain": 0}, "creative": {...}}.
"""

from __future__ import annotations

import random
import sqlite3
from typing import Any

# --------------------------------------------------------------------------- #
# the catalogue
# --------------------------------------------------------------------------- #

TRIGGERS = {
    "curiosity_gap": "show the what, hide the how or why - the brain hates an open loop",
    "stakes": "money, time, health, status or a relationship gained or lost",
    "specificity": "an exact, odd number or name instead of 'a lot' (Rs 4,37,000 beats 'a lot of money')",
    "contrarian": "attack a belief the viewer holds",
    "negativity": "fear of loss, about twice as strong as the wish to gain ('you're doing X wrong')",
    "identity": "call out the tribe ('if you're a developer over 30...')",
    "urgency": "something is ending, changing or being taken away",
}

TITLE_TECHNIQUES = {
    "hidden_secret": ("The ___ nobody tells you about ___", "The Rule Nobody Tells You About Getting Hired"),
    "mistake_callout": ("Stop doing ___ (do this instead)", "Stop Learning Python Like This"),
    "result_timeframe": ("I did ___ for ___ days, here's what happened", "I Meditated 5 Minutes a Day for 30 Days"),
    "villain_reveal": ("Why ___ wants you to ___", "Why Your Boss Wants You Busy, Not Productive"),
    "impossible_claim": ("How I ___ with only ___", "How I Built an App With Zero Code in 48 Hours"),
    "warning": ("Don't ___ until you watch this", "Don't Quit Your Job Until You Watch This"),
    "ranking_versus": ("___ vs ___: the winner surprised me", "ChatGPT vs Claude: I Didn't Expect This"),
    "confession": ("I was wrong about ___", "I Was Wrong About Remote Work"),
    "unfinished_sentence": ("The moment I realized ___...", "The Moment I Realized Nobody Is Coming..."),
    "question_hook": ("Why does ___ happen?", "Why Do Smart People Stay Poor?"),
    "number_stack": ("___ things that ___", "7 Habits That Quietly Ruin Your Focus"),
    "before_its_gone": ("___ is ending, do this now", "Free AI Tools Won't Last. Use These Now"),
}

# What the thumbnail picture is. "Screenshot proof" is left out on purpose:
# a generated bank balance or chat is fabricated evidence, not packaging.
CREATIVES = {
    "reaction_face": "one face with a strong, exaggerated emotion plus room for big text - the workhorse",
    "before_after": "a split frame: the problem on the left, the result on the right, a divider or arrow between",
    "object_minimal": "one mysterious object alone on a plain saturated background - premium, aesthetic",
    "versus": "two people or objects facing off across the frame with a lightning-bolt gap between them",
    "text_statement": "almost no picture: a bold solid colour field with texture, built for a huge contrarian line",
    "cinematic_still": "a moody, story-like film frame with deep colour and one lit subject",
    "character": "the channel's illustrated character in a strong pose - consistent characters build recall",
}

# One attention device on top of the creative.
DEVICES = {
    "eye_direction": "the subject looks or points at the key element / the headline space",
    "exaggerated_emotion": "shock, disbelief, fear or smug confidence, pushed past natural",
    "red_circle": "a single red circle or arrow on something genuinely intriguing",
    "blur_censor": "the key element blurred or hidden, so the click is the only way to see it",
    "scale_contrast": "a tiny figure beside a huge object, or one massive number",
    "colour_clash": "two contrasting blocks - yellow/black, red/white or blue/orange",
}

DESCRIPTION_OPENINGS = {
    "second_title": "lines 1-2 restate the hook from a new angle ('Most people fail at this in week one. "
                    "Here's the exact reason, and the 3-minute fix.')",
    "open_loop_promise": "lines 1-2 promise a specific payoff inside the video ('Halfway through I show the one "
                         "mistake that cost me 2 years.')",
    "identity_callout": "lines 1-2 call out who this is for and what they are losing, then the fix",
    "question_first": "line 1 is the viewer's own question in their search words; line 2 says the video answers it",
}

SCRIPT_STRUCTURES = {
    "cold_open_scene": "open inside one concrete moment (a time, a place, a sound), let the problem surface, "
                       "then turn to the teaching",
    "myth_then_truth": "state the belief everyone holds as if it were true, then take it apart line by line",
    "countdown": "three (or five) numbered moves or signs, the strongest saved for last",
    "letter": "spoken as a letter or voice note to one specific person in the viewer's situation",
    "dialogue": "two voices - the viewer's anxious mind and a calm one - trading short lines",
    "before_after": "the same day told twice: once without the teaching, once with it",
    "question_ladder": "a chain of sharper and sharper questions, each answered in one or two lines",
    "confession": "the narrator admits a mistake they made, what it cost, and what they do now",
    "experiment_log": "'I tried X for N days' - day by day, what changed, what did not",
}

# Pick one class per video. Mystery and Transformation are the most reliable,
# so they weigh most; Villain and Warning are for spikes (overuse makes a
# channel feel negative), so they weigh least and keep their distance.
CONTENT_CLASSES: dict[str, dict[str, Any]] = {
    "mystery": {
        "weight": 3, "idea": "hide the answer",
        "example": "The One Habit Behind Every Rich Person / thumbnail: blurred object, confused face",
        "titles": ["hidden_secret", "unfinished_sentence", "question_hook", "villain_reveal"],
        "creatives": ["reaction_face", "object_minimal", "cinematic_still", "character"],
        "devices": ["blur_censor", "eye_direction", "red_circle"],
        "structures": ["cold_open_scene", "question_ladder", "myth_then_truth"],
        "triggers": ["curiosity_gap", "specificity", "identity"],
    },
    "villain": {
        "weight": 1, "idea": "expose a bad guy - a habit, company, myth or belief",
        "example": "The Lie Schools Taught You About Success / thumbnail: red X, serious face",
        "titles": ["villain_reveal", "mistake_callout", "hidden_secret", "question_hook"],
        "creatives": ["reaction_face", "text_statement", "cinematic_still"],
        "devices": ["red_circle", "exaggerated_emotion", "colour_clash"],
        "structures": ["myth_then_truth", "cold_open_scene"],
        "triggers": ["contrarian", "negativity", "identity"],
    },
    "transformation": {
        "weight": 3, "idea": "a journey from A to B",
        "example": "From Broke Fresher to Rs 30 LPA in 18 Months / thumbnail: before/after split",
        "titles": ["result_timeframe", "impossible_claim", "unfinished_sentence", "number_stack"],
        "creatives": ["before_after", "character", "cinematic_still", "reaction_face"],
        "devices": ["scale_contrast", "colour_clash", "eye_direction"],
        "structures": ["before_after", "cold_open_scene", "experiment_log"],
        "triggers": ["stakes", "specificity", "identity"],
    },
    "challenge": {
        "weight": 2, "idea": "I tried X for Y days",
        "example": "I Woke Up at 4 AM for 21 Days / thumbnail: tired face, day counter",
        "titles": ["result_timeframe", "impossible_claim", "question_hook"],
        "creatives": ["reaction_face", "before_after", "character"],
        "devices": ["exaggerated_emotion", "scale_contrast"],
        "structures": ["experiment_log", "before_after"],
        "triggers": ["specificity", "curiosity_gap", "stakes"],
    },
    "confession": {
        "weight": 2, "idea": "vulnerability and the lesson it bought",
        "example": "I Wasted 3 Years Doing This / thumbnail: regretful face, minimal text",
        "titles": ["confession", "unfinished_sentence", "result_timeframe"],
        "creatives": ["reaction_face", "cinematic_still", "text_statement"],
        "devices": ["exaggerated_emotion", "eye_direction"],
        "structures": ["confession", "letter", "cold_open_scene"],
        "triggers": ["identity", "stakes", "curiosity_gap"],
    },
    "warning": {
        "weight": 1, "idea": "protect the viewer from a loss",
        "example": "Don't Buy a Laptop Before Watching This / thumbnail: warning sign, pointing finger",
        "titles": ["warning", "mistake_callout", "before_its_gone"],
        "creatives": ["reaction_face", "text_statement", "object_minimal"],
        "devices": ["red_circle", "eye_direction", "colour_clash"],
        "structures": ["countdown", "myth_then_truth", "letter"],
        "triggers": ["negativity", "urgency", "stakes"],
    },
    "showdown": {
        "weight": 1.5, "idea": "pit A against B, honestly",
        "example": "Free vs Paid AI Tools: Honest Test / thumbnail: versus layout",
        "titles": ["ranking_versus", "question_hook", "confession"],
        "creatives": ["versus", "before_after"],
        "devices": ["scale_contrast", "colour_clash", "eye_direction"],
        "structures": ["dialogue", "before_after"],
        "triggers": ["curiosity_gap", "contrarian", "specificity"],
    },
    "countdown": {
        "weight": 2, "idea": "a ranked list",
        "example": "5 AI Skills That Will Pay the Most in 2027 / thumbnail: big number",
        "titles": ["number_stack", "mistake_callout", "hidden_secret"],
        "creatives": ["text_statement", "reaction_face", "object_minimal"],
        "devices": ["scale_contrast", "red_circle"],
        "structures": ["countdown", "question_ladder"],
        "triggers": ["specificity", "curiosity_gap", "urgency"],
    },
}
# Classes that make a channel feel negative when they come close together.
NEGATIVE_CLASSES = ("villain", "warning")
NEGATIVE_SPACING = 3

TITLE_RULES = """\
- Under 55-60 characters so it does not truncate on a phone; front-load the
  hook word, because the first three words decide the click.
- Stack two or three of the triggers named in the packaging plan.
- At most ONE word in ALL CAPS, and only a Latin-script word ("This Changed
  EVERYTHING"); never shout a Devanagari word.
- The title and the thumbnail text complement each other, never repeat: if
  the title says "I quit my job", the thumbnail says "BIGGEST MISTAKE?"."""

THUMBNAIL_RULES = """\
- One focal point - a single face or object, readable at phone size. If the
  thumbnail needs explaining, it fails. Test it at 10% size in your head.
- Three words of text at most, big and bold, words the title does not say
  ("WAIT...", "NEVER AGAIN", "Rs 0 -> Rs 1L").
- High-contrast colour pairs (yellow/black, red/white, blue/orange) that pop
  against both YouTube's white and dark UI."""

DESCRIPTION_RULES = """\
- The first two lines are a second title: only they show before "...more"
  and in search. Use the description opening named in the packaging plan.
- Load the words this audience searches with naturally into the first 150
  characters.
- A micro-CTA: a question the viewer can answer from their own life
  ("Which one are you guilty of? 👇")."""


# --------------------------------------------------------------------------- #
# picking
# --------------------------------------------------------------------------- #


def weights_for(category: str, names, settings: dict | None, base: dict[str, float] | None = None) -> dict[str, float]:
    """{name: weight} for a category, after the channel's technique_weights."""
    override = ((settings or {}).get("technique_weights") or {}).get(category) or {}
    out = {}
    for name in names:
        weight = float((base or {}).get(name, 1.0))
        if name in override:
            try:
                weight = float(override[name])
            except (TypeError, ValueError):
                pass
        out[name] = weight
    return out


def _pick(conn, category: str, names, rng: random.Random, settings: dict | None,
          *, base: dict[str, float] | None = None, avoid_last: int = 2, exclude=(),
          strict: bool = False) -> str | None:
    import channel_db as cdb
    return cdb.pick_technique(conn, category, weights_for(category, names, settings, base), rng,
                              avoid_last=avoid_last, exclude=exclude, strict=strict)


def _pick_within(conn, category: str, preferred: list[str], every: dict, rng, settings,
                 *, avoid_last: int = 2, exclude=()) -> str:
    """From the class's compatible names first; the whole catalogue when all
    of those were used too recently."""
    choice = _pick(conn, category, preferred, rng, settings, avoid_last=avoid_last, exclude=exclude,
                   strict=True)
    if choice is None:
        choice = _pick(conn, category, list(every), rng, settings, avoid_last=avoid_last, exclude=exclude)
    return choice or rng.choice(list(every))


def pick_content_class(conn, rng: random.Random, settings: dict | None = None) -> str:
    import channel_db as cdb
    exclude: list[str] = []
    if conn is not None:
        recent = cdb.recent_techniques(conn, "content_class", NEGATIVE_SPACING)
        if any(name in NEGATIVE_CLASSES for name in recent):
            exclude = list(NEGATIVE_CLASSES)
    base = {name: spec["weight"] for name, spec in CONTENT_CLASSES.items()}
    return (_pick(conn, "content_class", list(CONTENT_CLASSES), rng, settings, base=base, exclude=exclude)
            or "mystery")


def choose_script_shape(conn, rng: random.Random, settings: dict | None = None,
                        hooks: list[dict] | None = None, hook: str | None = None,
                        content_class: str | None = None) -> dict:
    """Content class, structure and opening hook for one script."""
    content_class = content_class if content_class in CONTENT_CLASSES else pick_content_class(conn, rng, settings)
    spec = CONTENT_CLASSES[content_class]
    structure = _pick_within(conn, "script_structure", spec["structures"], SCRIPT_STRUCTURES, rng, settings)
    if not hook and hooks:
        base = {h["name"]: float(h.get("weight") or 1) for h in hooks}
        hook = _pick(conn, "hook", list(base), rng, settings, base=base, avoid_last=3)
    return {"content_class": content_class, "script_structure": structure, "hook": hook or ""}


def choose_packaging(conn, rng: random.Random, settings: dict | None = None,
                     content_class: str | None = None, layouts: tuple[str, ...] = ()) -> dict:
    """Everything the upload copy and thumbnails are built on for one episode."""
    content_class = content_class if content_class in CONTENT_CLASSES else pick_content_class(conn, rng, settings)
    spec = CONTENT_CLASSES[content_class]
    lead = _pick_within(conn, "title_technique", spec["titles"], TITLE_TECHNIQUES, rng, settings)
    # The three title options each try a different formula; only the lead one
    # is rotated, the other two are the least-used compatible ones.
    compatible = [t for t in spec["titles"] if t != lead]
    rest = [t for t in TITLE_TECHNIQUES if t not in spec["titles"] and t != lead]
    rng.shuffle(compatible)
    rng.shuffle(rest)
    titles = [lead] + (compatible + rest)[:2]
    triggers = [t for t in spec["triggers"] if t in TRIGGERS]
    rng.shuffle(triggers)
    packaging = {
        "content_class": content_class,
        "title_techniques": titles,
        "triggers": triggers[:rng.choice((2, 3))],
        "creative": _pick_within(conn, "creative", spec["creatives"], CREATIVES, rng, settings),
        "device": _pick_within(conn, "device", spec["devices"], DEVICES, rng, settings),
        "description_opening": _pick(conn, "description_opening", list(DESCRIPTION_OPENINGS), rng, settings)
        or "second_title",
    }
    if layouts:
        packaging["layout"] = _pick(conn, "thumbnail_layout", list(layouts), rng, settings) or rng.choice(layouts)
    return packaging


def record(conn: sqlite3.Connection | None, folder: str, choices: dict) -> None:
    """Count every choice in `choices` against this folder."""
    if conn is None:
        return
    import channel_db as cdb
    categories = {
        "content_class": "content_class", "script_structure": "script_structure", "hook": "hook",
        "creative": "creative", "device": "device", "description_opening": "description_opening",
        "layout": "thumbnail_layout",
    }
    for key, category in categories.items():
        if choices.get(key):
            cdb.record_technique(conn, category, str(choices[key]), folder)
    titles = choices.get("title_techniques") or []
    if titles:
        cdb.record_technique(conn, "title_technique", titles[0], folder)


def open_channel(name: str | None) -> sqlite3.Connection | None:
    """The channel database with its rotation tables ready, or None when the
    project has no channel. The first open fills the log from the episodes
    already made, so rotation starts from the real history."""
    import os
    import channel_db as cdb
    name = name or os.environ.get("CHANNEL_NAME")
    if not name:
        return None
    channel = cdb.normalise_channel(str(name))
    if not cdb.db_path(channel).is_file():
        return None
    try:
        conn = cdb.connect(channel, create=False)
        prepare(conn, channel)
        return conn
    except (sqlite3.Error, SystemExit) as exc:
        print(f"rotation    channel database unreadable, choosing without history: {exc}")
        return None


def prepare(conn: sqlite3.Connection, channel: str) -> None:
    """Rotation tables in place, seeded from history on first use."""
    import channel_db as cdb
    cdb.ensure_usage_tables(conn)
    if conn.execute(f"SELECT COUNT(*) FROM {cdb.USAGE_LOG_TABLE}").fetchone()[0] == 0:
        backfill(conn, channel)


def subject_key(name: object) -> str:
    """'Oil Lamp ' and 'oil-lamp' are the same 3D subject."""
    return "-".join(str(name or "").lower().replace("_", " ").replace("-", " ").split())


def three_d_choices(frames: list[dict]) -> tuple[list[str], list[str]]:
    """(subjects, library assets) of a plan's 3d_models frames."""
    subjects, assets = [], []
    for frame in frames:
        if isinstance(frame, dict) and frame.get("type") == "3d_models":
            subjects.append(subject_key(frame.get("model")))
            assets += [str(a) for a in frame.get("assets") or [] if a]
    return [s for s in subjects if s], assets


def backfill(conn: sqlite3.Connection, channel: str) -> None:
    """Seed technique_log from the episodes written before rotation existed:
    their hooks and their 3D subjects, oldest first."""
    import json
    import channel_db as cdb
    if not cdb.table_exists(conn, cdb.content_table(channel)):
        return
    rows = sorted(cdb.completed_topics(conn, channel), key=lambda r: str(r.get("completed_at") or ""))
    for row in rows:
        folder = str(row.get(cdb.FOLDER_COLUMN) or "").strip()
        if not folder:
            continue
        hook = str(row.get("hook_used") or "").strip()
        if hook and hook != "None":
            cdb.record_technique(conn, "hook", hook, folder)
        plan = cdb.HERE / folder / "diagrams.json"
        if plan.is_file():
            try:
                frames = json.loads(plan.read_text(encoding="utf-8")).get("frames") or []
            except (json.JSONDecodeError, AttributeError):
                continue
            subjects, assets = three_d_choices(frames)
            if subjects:
                cdb.record_technique_set(conn, "3d_subject", subjects, folder)
            if assets:
                cdb.record_technique_set(conn, "3d_asset", assets, folder)


# --------------------------------------------------------------------------- #
# prompt text
# --------------------------------------------------------------------------- #


def script_section(shape: dict) -> str:
    spec = CONTENT_CLASSES.get(shape.get("content_class") or "", {})
    structure = shape.get("script_structure") or ""
    lines = ["## This episode's shape", "",
             "Chosen so this episode does not feel like the last ones. Follow it; "
             "the channel's rules and the brief still win where they conflict.", ""]
    if spec:
        lines.append(f"- Content class: **{shape['content_class']}** - {spec['idea']} "
                     f"(for example: {spec['example'].split(' / ')[0]}).")
    if structure in SCRIPT_STRUCTURES:
        lines.append(f"- Structure: **{structure}** - {SCRIPT_STRUCTURES[structure]}.")
    if shape.get("hook"):
        lines.append(f"- Opening hook: **{shape['hook']}** from the allowed hooks; return it as \"hook_type\".")
    lines.append("- The first 30 seconds must already pay off whatever the class promises: good "
                 "clickbait opens a curiosity gap the video actually closes.")
    return "\n".join(lines)


def packaging_section(packaging: dict) -> str:
    content_class = packaging.get("content_class") or ""
    spec = CONTENT_CLASSES.get(content_class, {})
    titles = packaging.get("title_techniques") or []
    lines = [
        f"CONTENT CLASS: {content_class} - {spec.get('idea', '')} "
        f"(pattern: {spec.get('example', '')})",
        "TRIGGERS TO STACK (2-3 in the title): " + "; ".join(
            f"{t} = {TRIGGERS[t]}" for t in packaging.get("triggers") or [] if t in TRIGGERS),
        "TITLE FORMULAS - title_options[i] uses formula i, adapted to the script's language and facts:",
    ]
    for i, name in enumerate(titles):
        formula, example = TITLE_TECHNIQUES.get(name, ("", ""))
        lines.append(f"  {i + 1}. {name}: \"{formula}\"  e.g. \"{example}\"")
    creative = packaging.get("creative") or ""
    device = packaging.get("device") or ""
    lines += [
        f"THUMBNAIL CREATIVE: {creative} - {CREATIVES.get(creative, '')}",
        f"THUMBNAIL DEVICE: {device} - {DEVICES.get(device, '')}",
        "  image_prompt must describe exactly this creative with this device, inside the "
        "channel's thumbnail style.",
        f"DESCRIPTION OPENING: {packaging.get('description_opening')} - "
        f"{DESCRIPTION_OPENINGS.get(packaging.get('description_opening') or '', '')}",
    ]
    return "\n".join(lines)
