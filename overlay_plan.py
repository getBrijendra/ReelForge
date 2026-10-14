#!/usr/bin/env python
"""Draft an overlay.json from a take's transcript.

    python overlay_plan.py project-day40                 # words.json -> overlay.json
    python overlay_plan.py project-day40 --beats 8
    python overlay_plan.py project-day40 --dry-run

The model is never asked what second anything happens on. It is asked which
words are worth putting on screen, and it answers by quoting them; the seconds
come from words.json, where they were measured. A language model asked for a
timecode will produce a plausible one, and a plausible timecode is exactly the
kind of wrong that survives review and shows up in the finished video.

So the contract is: the model returns a `quote` - the words as spoken - and
this file finds that run of words in the transcript and reads the timing off
it. A quote that cannot be found is dropped, loudly, rather than guessed at.

The result is a draft. Captions are a matter of pacing and taste, and the
point of writing it to a file is that you then edit it: see TALKING_HEAD.md.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import common

HERE = Path(__file__).resolve().parent
RENDER_SCRIPT = HERE / "render" / "render_overlay.mjs"
WORDS_FILENAME = "words.json"
OVERLAY_FILENAME = "overlay.json"

# One caption per this many seconds of speech, give or take. Denser than this
# and the screen never rests; sparser and it stops feeling edited.
SECONDS_PER_BEAT = 16.0
MIN_BEATS, MAX_BEATS = 3, 14
# A caption has to be readable even when the phrase it quotes is two words
# long, and on-screen text is read at roughly a dozen characters a second.
MIN_BEAT_SECONDS = 1.4
READ_CHARS_PER_SECOND = 12.0
# And an upper bound. The model sometimes quotes a whole multi-clause sentence,
# which would park four words on screen for ten seconds - long after they have
# been read, and long after the speaker has moved on to something else.
MAX_BEAT_SECONDS = 6.0
# Text lands just before the phrase rather than on it: arriving with the word
# reads as late, because the entrance is still running while the word is said.
LEAD_SECONDS = 0.15
TAIL_SECONDS = 0.6
# Two captions on screen at once is a mistake, not a style; when the model
# quotes overlapping phrases the earlier one is cut short instead.
MIN_GAP_SECONDS = 0.25
# How much of a quote has to be found before it counts. A model asked to quote
# verbatim mostly does, but it tidies spellings as it goes - and in a language
# the transcript spelled phonetically, a tidied word is a different word.
MATCH_THRESHOLD = 0.6
# Whisper's word alignment is not always sound. On a re-encoded or noisy take
# it can collapse a whole clause onto one timestamp, or stretch a single word
# across half a minute. Speech runs at roughly two to four words a second, so a
# located run averaging worse than this is not a slow speaker - it is alignment
# that has come apart, and a caption timed to it would land nowhere near the
# words it quotes.
MAX_SECONDS_PER_WORD = 1.2
# Alternating high and low keeps consecutive captions off each other, and off
# the middle of the frame where the speaker's face is.
POSITIONS = (0.22, 0.78)

SYSTEM = """\
You pick the words that go on screen in a short video of one person talking.

You are given the transcript of what they said. Choose the few phrases that
carry the point, and for each one return the words EXACTLY as they appear in
the transcript, in the "quote" field. Timing is measured elsewhere from those
words, so quote them verbatim - do not paraphrase, reorder or correct them.

The "text" field is what actually appears on screen. It is NOT the quote. On
screen text is read at a glance, so it is shorter than speech: turn "it comes
out roughly forty percent cheaper" into "40% cheaper". Use digits, drop filler,
drop articles where they cost nothing. Four words is usually plenty; eight is
too many.

Choose phrases that are worth interrupting the viewer for: a number, a claim, a
name, a promise, the turn in the argument. Do not caption the whole video and
do not caption pleasantries, throat-clearing or the sign-off.

Return JSON: {"beats": [{"quote": "...", "text": "...", "anim": "...",
"exit": "...", "emphasis": "high"|"normal"}]}

"anim" is how the text arrives and "exit" is how it leaves; pick from the lists
you are given and vary them, but keep the loudest ones for the strongest
moments. "emphasis" is "high" for the one or two lines that matter most.\
"""


def renderer_vocabulary(node: str) -> dict:
    """What the renderer will accept, read from the renderer itself."""
    process = subprocess.run([node, str(RENDER_SCRIPT), "--vocab"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace")
    if process.returncode or not (process.stdout or "").strip():
        raise SystemExit(
            "Could not read the overlay vocabulary from render_overlay.mjs.\n"
            f"{(process.stderr or '').strip()[-1500:]}"
        )
    return json.loads(process.stdout)


def node_exe(override: str | None = None) -> str:
    if override:
        return override
    found = shutil.which("node")
    if not found:
        raise SystemExit("node is not on PATH; the overlay vocabulary lives in it.")
    return found


# ---------------------------------------------------------------------------
# finding a quote in the word stream
# ---------------------------------------------------------------------------

def tokens_of(text: str) -> list[str]:
    r"""Comparable words: case and punctuation carry no timing.

    Split by Unicode category rather than with `\w`, which does not match
    combining marks - so `\w` cuts Devanagari at every matra and turns
    "मैं" into "म". This repo's channels are Hindi, Marathi and Tamil, where
    that is not an edge case but every other word. Letters, numbers and marks
    stay together; anything else is a boundary.
    """
    tokens: list[str] = []
    current: list[str] = []
    for char in str(text):
        if unicodedata.category(char)[0] in ("L", "N", "M"):
            current.append(char)
        elif current:
            tokens.append("".join(current).lower())
            current = []
    if current:
        tokens.append("".join(current).lower())
    return tokens


def locate(words: list[dict], quote: str) -> tuple[int, int] | None:
    """Where a quoted phrase sits in the transcript, as word indices.

    A sliding window rather than a string search: the model quotes what it read,
    but a transcript has its own punctuation and casing, and one dropped word in
    the middle should not lose the whole phrase. The best-scoring window wins,
    and anything under MATCH_THRESHOLD is reported as not found rather than
    quietly timed against the nearest thing that vaguely rhymed with it.
    """
    needle = tokens_of(quote)
    if not needle:
        return None
    # One flat stream of tokens, each remembering which transcript word it came
    # from. A transcript "word" is not always one token - "don't", "3.5", a
    # clitic - so the window slides over tokens and is mapped back to words at
    # the end, rather than assuming the two line up.
    stream: list[str] = []
    owner: list[int] = []
    for index, word in enumerate(words):
        for token in tokens_of(word["word"]):
            stream.append(token)
            owner.append(index)
    if not stream:
        return None

    span = len(needle)
    best: tuple[float, int, int] | None = None
    # Let the window stretch, for filler the model left out of its quote. A
    # long quote earns more slack than a short one.
    for width in range(span, span + max(2, span // 4) + 1):
        if width > len(stream):
            continue
        for start in range(0, len(stream) - width + 1):
            window = stream[start:start + width]
            hits = 0
            cursor = 0
            for token in needle:
                while cursor < width and window[cursor] != token:
                    cursor += 1
                if cursor < width:
                    hits += 1
                    cursor += 1
            score = hits / span - (width - span) * 0.01
            if best is None or score > best[0]:
                best = (score, start, start + width - 1)
    if best is None or best[0] < MATCH_THRESHOLD:
        return None
    return owner[best[1]], owner[best[2]]


def timings_for(beat: dict, words: list[dict],
                duration: float) -> tuple[dict | None, str]:
    """Turn a quoted phrase into the seconds it is on screen.

    Returns the timing and, when there is none, why - so a dropped caption
    says whether the words could not be found or the clock could not be
    trusted. The two call for different fixes.
    """
    found = locate(words, beat.get("quote", ""))
    if found is None:
        return None, "not in the transcript"
    first, last = found
    said_from = float(words[first]["start"])
    said_to = float(words[last]["end"])
    spoken = max(1, last - first + 1)
    measured = said_to - said_from
    if measured > spoken * MAX_SECONDS_PER_WORD:
        return None, (f"{spoken} words spread over {measured:.1f}s - "
                      f"the transcript's timings are broken here")
    if measured <= 0 and spoken > 3:
        return None, (f"{spoken} words share one timestamp "
                      f"({said_from:.2f}s) - alignment collapsed here")
    text = str(beat.get("text") or "").strip()
    readable = max(MIN_BEAT_SECONDS, len(text) / READ_CHARS_PER_SECOND)
    at = max(0.0, said_from - LEAD_SECONDS)
    out = max(said_to + TAIL_SECONDS, at + readable)
    out = min(duration, out, at + MAX_BEAT_SECONDS)
    if out <= at:
        return None, "lands outside the take"
    return {"at": round(at, 2), "out": round(out, 2),
            "said": [round(said_from, 2), round(said_to, 2)]}, ""


def deconflict(beats: list[dict]) -> list[dict]:
    """No two captions on screen at once: the earlier one gives way."""
    beats = sorted(beats, key=lambda b: b["at"])
    for earlier, later in zip(beats, beats[1:]):
        limit = later["at"] - MIN_GAP_SECONDS
        if earlier["out"] > limit:
            earlier["out"] = round(max(earlier["at"] + 0.8, limit), 2)
    return [b for b in beats if b["out"] > b["at"]]


# ---------------------------------------------------------------------------
# the draft
# ---------------------------------------------------------------------------

def transcript_for_prompt(words: list[dict], segments: list[dict]) -> str:
    """What the model reads. Segments when there are any, else the words."""
    if segments:
        return "\n".join(segment["text"] for segment in segments if segment.get("text"))
    return " ".join(word["word"] for word in words)


def draft(transcript: str, *, wanted: int, vocab: dict, provider: str, model: str,
          api_key: str, language: str, verbose: bool = False) -> list[dict]:
    user = (
        f"Language: {language}\n"
        f"Pick about {wanted} phrases.\n\n"
        f"anim must be one of: {', '.join(vocab['TEXT'])}\n"
        f"exit must be one of: {', '.join(vocab['EXITS'])}\n\n"
        f"TRANSCRIPT\n----------\n{transcript}\n"
    )
    if verbose:
        print(f"  asking {provider}:{model} for ~{wanted} beats "
              f"over {len(transcript)} characters")
    raw = common.with_retries(
        lambda: common.complete_json(provider, model, SYSTEM, user, api_key,
                                     temperature=0.4),
        label="overlay plan", verbose=verbose,
    )
    data = common.extract_json(raw)
    beats = data.get("beats") or []
    if not isinstance(beats, list):
        raise SystemExit("The model did not return a list of beats.")
    return beats


def assemble(raw_beats: list[dict], words: list[dict], duration: float,
             vocab: dict) -> tuple[list[dict], list[str]]:
    """Measured, validated beats - and every one that had to be dropped."""
    beats: list[dict] = []
    dropped: list[str] = []
    for index, raw in enumerate(raw_beats):
        text = str(raw.get("text") or "").strip()
        quote = str(raw.get("quote") or "").strip()
        if not text or not quote:
            dropped.append(f"beat {index}: missing text or quote")
            continue
        timing, why = timings_for(raw, words, duration)
        if timing is None:
            dropped.append(f"{text!r}: {why}")
            continue
        anim = raw.get("anim") if raw.get("anim") in vocab["TEXT"] else "rise"
        exit_ = raw.get("exit") if raw.get("exit") in vocab["EXITS"] else "fade"
        high = str(raw.get("emphasis") or "").lower() == "high"
        beats.append({
            "text": text, "at": timing["at"], "out": timing["out"],
            "anim": anim, "exit": exit_,
            "y": POSITIONS[len(beats) % len(POSITIONS)],
            "size": 0.072 if high else 0.052,
            "scrim": "bar" if high else "auto",
            **({"caps": True} if high else {}),
            "_said": timing["said"],
        })
    return deconflict(beats), dropped


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Draft an overlay.json from a take's word timings.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__,
    )
    parser.add_argument("project", help="Project folder, e.g. project-day40.")
    parser.add_argument("--words", help=f"Default: <project>/{WORDS_FILENAME}.")
    parser.add_argument("--out", help=f"Default: <project>/{OVERLAY_FILENAME}.")
    parser.add_argument("--beats", type=int, help="How many captions to aim for.")
    parser.add_argument("--provider", choices=common.PROVIDERS, default="openai",
                        help="Text model provider.")
    parser.add_argument("--model", help="Override the text model.")
    parser.add_argument("--api-key", help="Override the provider key from .env.")
    parser.add_argument("--foot", help="Footer text, e.g. your handle. Adds chrome.")
    parser.add_argument("--progress", action="store_true",
                        help="Add a progress bar. Makes every frame an active frame.")
    parser.add_argument("--overwrite", action="store_true",
                        help=f"Replace an existing {OVERLAY_FILENAME}.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show the draft without writing it.")
    parser.add_argument("--node", help="Path to node.")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    common.load_env()
    args = build_parser().parse_args(argv)

    project = (HERE / args.project).resolve()
    if not project.is_dir():
        raise SystemExit(f"Project folder not found: {project}")
    words_file = Path(args.words).resolve() if args.words else project / WORDS_FILENAME
    if not words_file.is_file():
        raise SystemExit(
            f"No word timings at {words_file}. Transcribe the take first:\n"
            f"    python transcribe.py {args.project}"
        )
    out = Path(args.out).resolve() if args.out else project / OVERLAY_FILENAME
    if out.is_file() and not (args.overwrite or args.dry_run):
        raise SystemExit(
            f"{out} already exists. Pass --overwrite to replace it, or "
            f"--dry-run to see the draft without touching it."
        )

    data = json.loads(words_file.read_text(encoding="utf-8"))
    words = data.get("words") or []
    if not words:
        raise SystemExit(f"{words_file.name} has no word timings.")
    duration = float(data.get("duration") or words[-1]["end"])
    language = str(data.get("language") or "en")

    wanted = args.beats or int(max(MIN_BEATS, min(MAX_BEATS,
                                                  round(duration / SECONDS_PER_BEAT))))
    vocab = renderer_vocabulary(node_exe(args.node))
    model = args.model or common.DEFAULT_TEXT_MODEL[args.provider]
    api_key = common.api_key_for(args.provider, args.api_key)

    print(f"==> Drafting an overlay for {common.timecode(duration)} of speech "
          f"({len(words)} words, {language})")
    raw_beats = draft(transcript_for_prompt(words, data.get("segments") or []),
                      wanted=wanted, vocab=vocab, provider=args.provider,
                      model=model, api_key=api_key, language=language,
                      verbose=args.verbose)
    beats, dropped = assemble(raw_beats, words, duration, vocab)

    for note in dropped:
        print(f"    dropped {note}", file=sys.stderr)
    if not beats:
        raise SystemExit("Nothing survived: no quoted phrase could be located.")

    print(f"    {len(beats)} beats measured against the transcript")
    for beat in beats:
        said = beat.pop("_said")
        print(f"    {beat['at']:7.2f}s -> {beat['out']:7.2f}s  "
              f"{beat['anim']:<14} {beat['text'][:40]:<42} "
              f"(said {said[0]:.2f}-{said[1]:.2f}s)")

    plan = {"language": language, "beats": beats, "cutaways": []}
    chrome = {}
    if args.foot:
        chrome["foot"] = args.foot
    if args.progress:
        chrome["progress"] = True
    plan["chrome"] = chrome or None

    if args.dry_run:
        print("\nDry run: nothing written.")
        return 0
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nCompleted: {out}")
    print("    This is a draft. Read it, cut the beats that do not earn their "
          "place, and\n    nudge the timings before you spend a render on it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
