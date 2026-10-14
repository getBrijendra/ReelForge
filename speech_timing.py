"""When each frame is on screen, and what is being said while it is.

A faceless video has no talking head, so nothing in it was ever filmed in
sync: the narration is a TTS take and the picture is a deck of frames cut to
it. A rigged character that talks (a `character` doodle item with
"narrator": true) needs to know, inside its own clip, when the words fall.
This module answers that from the best evidence a project has:

  1. words.json      transcribe.py's word timings for the narration. Exact.
                     Also fixes every frame's length, not just the talking
                     ones: each frame starts on the first word it narrates.
  2. the audio       no transcript, but a narration track: the mouth follows
                     its loudness, measured per video frame with ffmpeg.
  3. the text        no audio at all (a dry run, a silent render): the frame's
                     own narration spread over its seconds, with a pause at
                     every comma and full stop.

Frame start times are worked out exactly the way make_video.py cuts the deck
(plan seconds scaled onto the narration, less a crossfade per cut), so a
clip's local second 0 is where make_video.py will actually put it.

    python speech_timing.py project-day40          # print the frame timeline
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from array import array
from pathlib import Path

import make_video as mv

WORDS_FILENAME = "words.json"
# Speech is two to four words a second; a word held longer was mis-aligned.
LONG_WORD_SECONDS = 2.5
# Where the text estimate breathes.
PAUSE_COMMA = 0.18
PAUSE_STOP = 0.35
ENVELOPE_RATE = 16000


# ---------------------------------------------------------------------------
# inputs
# ---------------------------------------------------------------------------

def load_words(folder: Path) -> list[dict]:
    """transcribe.py's words, or [] when there is no usable transcript."""
    path = folder / WORDS_FILENAME
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("words") if isinstance(data, dict) else data
    words = []
    for row in rows or []:
        try:
            start, end = float(row["start"]), float(row["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end >= start and end - start <= LONG_WORD_SECONDS:
            words.append({"word": str(row.get("word") or ""), "start": start, "end": end})
    return words


def narration_audio(folder: Path) -> Path | None:
    """The voice alone when it exists: music under it would open the mouth
    on every drum hit."""
    for name in mv.NARRATION_AUDIO_NAMES:
        path = folder / name
        if path.is_file():
            return path
    return mv.find_audio(folder, None, False)


def tokens(text: str) -> list[str]:
    """Words as the aligner compares them: split on spaces, lower case, with
    punctuation stripped. Not \\w+ alone: Python's \\w does not match the
    vowel signs of Indic scripts, so it would cut "फिसल" into pieces."""
    out = []
    for part in str(text or "").lower().split():
        word = re.sub(r"[^\wऀ-෿]", "", part)
        if word:
            out.append(word)
    return out


# ---------------------------------------------------------------------------
# the timeline
# ---------------------------------------------------------------------------

def scaled_seconds(frames: list[dict], audio_seconds: float | None,
                   fade: float = mv.DEFAULT_FADE) -> list[float]:
    """make_video.py's durations_for plus its crossfade correction, on the plan."""
    seconds = [max(mv.MIN_FRAME_SECONDS, float(f.get("seconds") or 4.0)) for f in frames]
    if not audio_seconds or not seconds:
        return seconds
    overlap = min(fade, min(seconds) / 2) * (len(seconds) - 1) if fade > 0 and len(seconds) > 1 else 0.0
    scale = (audio_seconds + overlap) / sum(seconds)
    return [round(value * scale, 3) for value in seconds]


def align(frames: list[dict], words: list[dict]) -> list[int]:
    """The index into `words` where each frame's narration begins.

    Proportional by word count first - robust to a transcript that spells a
    number differently from the script - then pulled to the nearest word that
    matches the frame's first word, a few words either way."""
    counts = [max(1, len(tokens(f.get("narration") or ""))) for f in frames]
    total = sum(counts)
    heard = [tokens(w["word"]) for w in words]
    heard = [h[0] if h else "" for h in heard]
    starts, running = [], 0
    for index, frame in enumerate(frames):
        guess = min(len(words) - 1, round(running / total * len(words)))
        # The first three words, not one: a frame that opens on "the" or "और"
        # would otherwise snap to the nearest repeat of it.
        opening = tokens(frame.get("narration") or "")[:3]
        best, best_score = guess, 0
        for delta in sorted(range(-10, 11), key=abs):
            j = guess + delta
            if not 0 <= j < len(words):
                continue
            score = sum(1 for k, t in enumerate(opening) if j + k < len(heard) and heard[j + k] == t)
            if score > best_score:
                best, best_score = j, score
        if starts and best <= starts[-1]:
            best = min(len(words) - 1, starts[-1] + 1)
        starts.append(0 if index == 0 else best)
        running += counts[index]
    return starts


def word_seconds(frames: list[dict], words: list[dict], audio_seconds: float,
                 fade: float = mv.DEFAULT_FADE) -> list[float]:
    """Plan seconds that make make_video.py start each frame on its first word.

    make_video.py starts frame i at sum(holds before it) - i * fade, so a hold
    is the gap to the next frame's first word plus one fade; the last frame
    runs to the end of the take and fades into nothing."""
    starts = align(frames, words)
    times = [0.0] + [words[i]["start"] for i in starts[1:]]
    seconds = []
    for index in range(len(frames)):
        if index + 1 < len(frames):
            seconds.append(max(mv.MIN_FRAME_SECONDS, times[index + 1] - times[index] + fade))
        else:
            seconds.append(max(mv.MIN_FRAME_SECONDS, audio_seconds - times[index]))
    return [round(s, 3) for s in seconds]


def timeline(frames: list[dict], seconds: list[float],
             fade: float = mv.DEFAULT_FADE) -> list[tuple[float, float]]:
    """(start, hold) of every frame, the way make_video.py cuts them."""
    starts = mv.frame_starts(seconds, fade)
    return list(zip(starts, seconds))


# ---------------------------------------------------------------------------
# what is said inside one frame
# ---------------------------------------------------------------------------

def words_in(words: list[dict], start: float, hold: float) -> list[dict]:
    end = start + hold
    return [
        {"word": w["word"], "start": round(w["start"] - start, 3), "end": round(w["end"] - start, 3)}
        for w in words if w["start"] >= start - 0.02 and w["start"] < end
    ]


def estimate(narration: str, hold: float) -> list[dict]:
    """The frame's own words spread over its seconds by length, with pauses."""
    parts = re.findall(r"[^\s]+", str(narration or ""))
    if not parts:
        return []
    lead, tail = min(0.25, hold * 0.05), min(0.3, hold * 0.06)
    pauses = [PAUSE_STOP if re.search(r"[.!?।]$", p) else PAUSE_COMMA if re.search(r"[,;:]$", p) else 0.0
              for p in parts]
    weights = [max(1, len("".join(tokens(p)))) for p in parts]
    speaking = max(0.3, hold - lead - tail - sum(pauses[:-1]))
    per_char = speaking / sum(weights)
    out, t = [], lead
    for part, weight, pause in zip(parts, weights, pauses):
        length = weight * per_char
        out.append({"word": part, "start": round(t, 3), "end": round(t + length, 3)})
        t += length + pause
    return out


def envelope(ffmpeg: str, audio: Path, start: float, hold: float, fps: int) -> dict | None:
    """Loudness per video frame over one slice of the narration, 0..1."""
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}",
               "-t", f"{hold:.3f}", "-i", str(audio), "-ac", "1", "-ar", str(ENVELOPE_RATE),
               "-f", "s16le", "-"]
    try:
        raw = subprocess.run(command, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    samples = array("h")
    samples.frombytes(raw[: len(raw) - len(raw) % 2])
    if sys.byteorder != "little":
        samples.byteswap()
    step = ENVELOPE_RATE // fps
    levels = []
    for i in range(0, len(samples), step):
        chunk = samples[i:i + step]
        if not chunk:
            break
        levels.append((sum(s * s for s in chunk) / len(chunk)) ** 0.5)
    if not levels:
        return None
    loud = sorted(levels)[int(len(levels) * 0.95) - 1 if len(levels) > 1 else 0] or 1.0
    return {"fps": fps, "values": [round(min(1.0, v / loud), 3) for v in levels]}


def _same_word(heard: str, wanted: str) -> bool:
    """Equal, or one a clear stem of the other ("slam" / "slammed"): a
    transcript and a script rarely agree on every ending."""
    if heard == wanted:
        return True
    short, long = sorted((heard, wanted), key=len)
    return len(short) >= 3 and long.startswith(short)


def pin_words(frames: list[dict], words: list[dict],
              spans: list[tuple[float, float]]) -> int:
    """Move every beat and every character acting change that names a "word"
    onto the moment that word is spoken, as a fraction of its frame.

    Searched only inside the frame's own stretch of narration, in order, so
    a word said twice in a frame is matched by the beats in the order they
    were planned. A word the transcript does not have leaves `at` as it
    was. Returns how many moments moved."""
    moved = 0
    for frame, (start, hold) in zip(frames, spans):
        heard = [(w, (tokens(w["word"]) or [""])[0]) for w in words
                 if start - 0.05 <= w["start"] < start + hold]
        if not heard:
            continue
        groups = [frame.get("beats") or []]
        for item in frame.get("doodle") or []:
            if isinstance(item, dict) and item.get("kind") == "character":
                groups.append(item.get("acting") or [])
        for moments in groups:
            cursor = 0
            for moment in moments:
                wanted = (tokens(moment.get("word") or "") or [""])[0] if isinstance(moment, dict) else ""
                if not wanted:
                    continue
                for index in range(cursor, len(heard)):
                    if _same_word(heard[index][1], wanted):
                        at = round(min(0.95, max(0.0, (heard[index][0]["start"] - start) / hold)), 3)
                        if abs(float(moment.get("at") or 0) - at) > 0.005:
                            moment["at"] = at
                            moved += 1
                        cursor = index + 1
                        break
    return moved


def talks(frame: dict) -> bool:
    return any(
        isinstance(item, dict) and item.get("kind") == "character"
        and (item.get("talk") or item.get("narrator"))
        for item in frame.get("doodle") or []
    )


# ---------------------------------------------------------------------------
# the one call make_diagrams.py makes
# ---------------------------------------------------------------------------

def attach(frames: list[dict], folder: Path, *, fps: int, ffmpeg: str | None = None,
           fade: float = mv.DEFAULT_FADE, verbose: bool = False) -> dict:
    """Give every frame its true seconds (when there is a narration to fit), and
    every talking frame its speech.

    Mutates `frames` (the whole plan, in order). Returns a summary:
      {"source": "words|audio|text|none", "reseconded": bool, "pinned": int,
       "timeline": [(start, hold) per frame]}
    "reseconded" means the plan's seconds changed and "pinned" how many beats
    and acting changes moved onto their spoken word; either is worth saving,
    so make_video.py cuts and sounds the same moments the clips were drawn with.
    """
    words = load_words(folder)
    ffmpeg = ffmpeg or mv.ffmpeg_exe(None)
    audio = narration_audio(folder)
    audio_seconds = mv.media_seconds(ffmpeg, audio) if audio else None
    summary = {"source": "none", "reseconded": False, "pinned": 0}

    if words and audio_seconds:
        seconds = word_seconds(frames, words, audio_seconds, fade)
        summary["source"] = "words"
        summary["reseconded"] = any(
            abs(float(f.get("seconds") or 0) - s) > 0.05 for f, s in zip(frames, seconds)
        )
        # The plan now carries the exact lengths, so make_video.py's own
        # scaling comes out at 1.0 and the timeline below is the one it cuts.
        for frame, value in zip(frames, seconds):
            frame["seconds"] = value
    else:
        seconds = scaled_seconds(frames, audio_seconds, fade)
        summary["source"] = "audio" if audio else "text"

    summary["timeline"] = timeline(frames, seconds, fade)
    summary["pinned"] = (pin_words(frames, words, summary["timeline"])
                         if summary["source"] == "words" else 0)
    for frame, (start, hold) in zip(frames, summary["timeline"]):
        frame.pop("speech", None)
        frame.pop("envelope", None)
        # Every clip is drawn to the length make_video.py will hold it for.
        # Drawn to the plan's estimate instead, a clip is cut short when the
        # narration runs faster than the estimate - and every beat after the
        # cut, and the sound laid on it, lands on nothing.
        if audio_seconds:
            frame["seconds"] = round(hold, 3)
        if not talks(frame):
            continue
        if summary["source"] == "words":
            frame["speech"] = words_in(words, start, hold)
        elif audio:
            level = envelope(ffmpeg, audio, start, hold, fps)
            if level:
                frame["envelope"] = level
            else:
                frame["speech"] = estimate(frame.get("narration") or "", hold)
        else:
            frame["speech"] = estimate(frame.get("narration") or "", hold)
        if verbose:
            kind = "speech" if "speech" in frame else "envelope"
            print(f"  {frame.get('id')}  {start:7.2f}s +{hold:5.2f}s  lip-sync from {summary['source']} ({kind})")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", help="Project folder (name inside ReelForge or a path).")
    parser.add_argument("--fps", type=int, default=mv.DEFAULT_FPS)
    args = parser.parse_args(argv)
    folder = Path(args.project)
    if not folder.is_dir():
        folder = Path(__file__).resolve().parent / args.project
    plan_file = folder / mv.PLAN_FILENAME
    frames = json.loads(plan_file.read_text(encoding="utf-8")).get("frames") or []
    summary = attach(frames, folder, fps=args.fps, verbose=True)
    for frame, (start, hold) in zip(frames, summary["timeline"]):
        print(f"{frame.get('id')}  {start:7.2f}s  {hold:5.2f}s  {frame.get('type')}"
              + ("  talks" if talks(frame) else ""))
    print(f"timing from {summary['source']}" + ("  (plan seconds would change)" if summary["reseconded"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
