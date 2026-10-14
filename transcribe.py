#!/usr/bin/env python
"""A take's words, with the second each one was said on.

    python transcribe.py project-day40                  # -> <project>/words.json
    python transcribe.py project-day40 --provider local # faster-whisper, offline
    python transcribe.py --media clip.mp4 --out words.json

Everything downstream of a recording needs to know when things were said, not
just what was said: a caption that lands 150ms after the word reads as broken.
So this writes word-level timings, not a transcript.

Two providers:

  openai  the Whisper API, which returns word timestamps directly. Needs no
          install - the `openai` package is already a dependency of this repo -
          and is the default for that reason.
  local   faster-whisper, if it happens to be installed. Nothing here depends
          on it; it is offered because a long back catalogue is cheaper to
          transcribe on your own CPU than to upload.

When the project already has a `script.txt` - and it usually will, because
make_script.py wrote the thing the person then read to camera - it is passed to
the model as a prompt. Whisper uses it to bias its own decoding, so names,
jargon and spellings come back the way the script spells them rather than the
way they sounded. That is most of the value of having the script first.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import common

HERE = Path(__file__).resolve().parent
WORDS_FILENAME = "words.json"
TAKES_DIRNAME = "takes"
NORMALISED_NAME = "take_normalised.mp4"
RECORDING_EXTENSIONS = {".webm", ".mp4", ".mkv", ".mov", ".m4v", ".avi",
                        ".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"}
PROVIDERS = ("openai", "local")
# Whisper reports a language by its English name; everything else in this repo
# keys off an ISO 639-1 code - common.CHARS_PER_SECOND, the renderer's <html
# lang>. Guessing from the first two letters gets "marathi" wrong, so the ones
# this repo actually ships for are mapped and anything else is left as it came.
LANGUAGE_CODES = {
    "english": "en", "hindi": "hi", "marathi": "mr", "tamil": "ta",
    "telugu": "te", "bengali": "bn", "gujarati": "gu", "kannada": "kn",
    "malayalam": "ml", "punjabi": "pa", "urdu": "ur", "spanish": "es",
    "french": "fr", "german": "de", "portuguese": "pt", "japanese": "ja",
    "korean": "ko", "chinese": "zh", "arabic": "ar", "russian": "ru",
}
DEFAULT_MODELS = {"openai": "whisper-1", "local": "small"}
# The API's own ceiling. 16kHz mono at 32kbps is about 14MB an hour, so this is
# not a limit a talking head is going to meet, but a two-hour seminar would.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# Whisper's prompt field is capped at 224 tokens; the tail of the script is
# more useful than the head, because that is where the unusual words pile up.
PROMPT_CHARS = 850
# Alignment that has come apart, in numbers. Speech is two to four words a
# second; a word held for this long was not spoken slowly, it was mis-aligned.
LONG_WORD_SECONDS = 3.0
# A run of words sharing one timestamp is the other failure: Whisper gives up
# on aligning a stretch and stamps the lot with the second it gave up on.
COLLAPSED_RUN = 4



def language_code(name: str | None) -> str:
    """An ISO code for a language Whisper named in English."""
    key = str(name or "").strip().lower()
    return LANGUAGE_CODES.get(key, key or "en")


def clean(text: str) -> str:
    """Drop U+FFFD.

    Whisper can hand back a replacement character when a take ends mid-word or
    a token splits a grapheme - it comes out of the API that way, not out of
    our decoding. On screen it is a black diamond, so it goes here rather than
    in front of a viewer.
    """
    return str(text or "").replace("\ufffd", "").strip()


def timing_health(words: list[dict]) -> list[str]:
    """Everything suspect about the clock, in plain sentences.

    Word timings are the whole product here, and they are not always sound -
    a re-encoded take, a noisy room or a language the model is weaker in can
    all leave the text perfect and the timings useless. Better to say so now
    than to let a caption be placed against a second that was never measured.
    """
    notes: list[str] = []
    if not words:
        return ["no word timings at all"]

    long_words = [w for w in words if (w["end"] - w["start"]) > LONG_WORD_SECONDS]
    if long_words:
        worst = max(long_words, key=lambda w: w["end"] - w["start"])
        notes.append(
            f"{len(long_words)} word(s) held longer than {LONG_WORD_SECONDS:g}s "
            f"(worst: {worst['word']!r} for {worst['end'] - worst['start']:.1f}s)"
        )

    runs, run, longest = 0, 1, 1
    for earlier, later in zip(words, words[1:]):
        if later["start"] == earlier["start"] and later["end"] == earlier["end"]:
            run += 1
        else:
            if run >= COLLAPSED_RUN:
                runs += 1
                longest = max(longest, run)
            run = 1
    if run >= COLLAPSED_RUN:
        runs += 1
        longest = max(longest, run)
    if runs:
        notes.append(f"{runs} run(s) of words share one timestamp "
                     f"(longest: {longest} words)")

    gaps = [(later["start"] - earlier["end"], earlier["end"])
            for earlier, later in zip(words, words[1:])]
    big = [g for g in gaps if g[0] > 5.0]
    if big:
        worst = max(big)
        notes.append(f"{len(big)} silent gap(s) over 5s "
                     f"(longest: {worst[0]:.1f}s at {worst[1]:.1f}s)")
    return notes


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


def find_media(project: Path, override: str | None = None) -> Path | None:
    """What to listen to: an explicit file, the normalised take, else the
    newest thing in takes/.

    The normalised take is preferred over the raw one because it is the file
    the edit is actually timed against - if ingest trimmed or padded anything,
    the words have to agree with what ends up on screen, not with the original.
    """
    if override:
        path = Path(override).resolve()
        if not path.is_file():
            raise SystemExit(f"No such media file: {path}")
        return path
    normalised = project / TAKES_DIRNAME / NORMALISED_NAME
    if normalised.is_file():
        return normalised
    folder = project / TAKES_DIRNAME
    if not folder.is_dir():
        return None
    takes = [
        path for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in RECORDING_EXTENSIONS
    ]
    return max(takes, key=lambda path: path.stat().st_mtime) if takes else None


def extract_audio(ffmpeg: str, media: Path, out: Path, *, verbose: bool = False) -> None:
    """Speech, as small as it can be without losing any of it.

    16kHz mono is what every Whisper model resamples to anyway, so sending
    anything richer just makes the upload slower.
    """
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(media),
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k",
        str(out),
    ]
    if verbose:
        print("  $ " + " ".join(command))
    process = subprocess.run(command, capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
    if process.returncode or not out.is_file():
        print((process.stderr or "").strip()[-2000:], file=sys.stderr)
        raise SystemExit("ffmpeg could not extract audio from the take.")


def script_prompt(project: Path) -> str | None:
    """The tail of script.txt, to bias decoding toward the words as written."""
    path = project / "script.txt"
    if not path.is_file():
        return None
    text = " ".join(path.read_text(encoding="utf-8").split())
    return text[-PROMPT_CHARS:] if text else None


def transcribe_openai(audio: Path, *, api_key: str, model: str,
                      language: str | None, prompt: str | None,
                      verbose: bool = False) -> dict:
    size = audio.stat().st_size
    if size > MAX_UPLOAD_BYTES:
        raise SystemExit(
            f"{audio.name} is {size / 1e6:.1f}MB; the API accepts 25MB. "
            f"Transcribe it in parts, or use --provider local."
        )
    from openai import OpenAI

    client = OpenAI(api_key=api_key)
    kwargs: dict = {
        "model": model,
        "response_format": "verbose_json",
        # Word granularity is the whole point; segments come along for free and
        # are what a subtitle file would be cut from later.
        "timestamp_granularities": ["word", "segment"],
    }
    if language:
        kwargs["language"] = language
    if prompt:
        kwargs["prompt"] = prompt
    if verbose:
        print(f"  uploading {size / 1e6:.2f}MB to {model}")
    with audio.open("rb") as handle:
        response = client.audio.transcriptions.create(file=handle, **kwargs)

    data = response.model_dump() if hasattr(response, "model_dump") else dict(response)
    words = [
        word for word in (
            {"word": clean(w.get("word")),
             "start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3)}
            for w in (data.get("words") or [])
            if w.get("start") is not None and w.get("end") is not None
        )
        # A word that was nothing but a replacement character carries no text
        # to put on screen, only a timing nothing will ever be matched to.
        if word["word"]
    ]
    segments = [
        {"start": round(float(s["start"]), 3), "end": round(float(s["end"]), 3),
         "text": clean(s.get("text"))}
        for s in (data.get("segments") or [])
        if s.get("start") is not None
    ]
    return {
        "language": language_code(data.get("language") or language),
        "duration": float(data.get("duration") or 0.0),
        "text": clean(data.get("text")),
        "words": words, "segments": segments,
    }


def transcribe_local(audio: Path, *, model: str, language: str | None,
                     prompt: str | None, verbose: bool = False) -> dict:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise SystemExit(
            "--provider local needs faster-whisper:\n"
            "  .venv\\Scripts\\python.exe -m pip install faster-whisper\n"
            "Or use the default --provider openai, which needs no install."
        ) from exc

    if verbose:
        print(f"  loading faster-whisper {model} (int8, cpu)")
    engine = WhisperModel(model, device="cpu", compute_type="int8")
    segments, info = engine.transcribe(
        str(audio), language=language, initial_prompt=prompt,
        word_timestamps=True, vad_filter=True,
    )
    words: list[dict] = []
    rows: list[dict] = []
    for segment in segments:
        rows.append({"start": round(segment.start, 3), "end": round(segment.end, 3),
                     "text": clean(segment.text)})
        for word in (segment.words or []):
            text = clean(word.word)
            if text:
                words.append({"word": text, "start": round(word.start, 3),
                              "end": round(word.end, 3)})
    return {
        "language": language_code(info.language or language),
        "duration": float(getattr(info, "duration", 0.0) or 0.0),
        "text": " ".join(row["text"] for row in rows).strip(),
        "words": words, "segments": rows,
    }


def transcribe(media: Path, *, provider: str, model: str, api_key: str | None,
               language: str | None, prompt: str | None, ffmpeg: str,
               verbose: bool = False) -> dict:
    with tempfile.TemporaryDirectory() as temporary:
        audio = Path(temporary) / "speech.mp3"
        extract_audio(ffmpeg, media, audio, verbose=verbose)
        if provider == "openai":
            result = transcribe_openai(audio, api_key=api_key, model=model,
                                       language=language, prompt=prompt,
                                       verbose=verbose)
        else:
            result = transcribe_local(audio, model=model, language=language,
                                      prompt=prompt, verbose=verbose)
    result["provider"] = provider
    result["model"] = model
    result["source"] = media.name
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transcribe a take to word-level timings.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__,
    )
    parser.add_argument("project", nargs="?", help="Project folder, e.g. project-day40.")
    parser.add_argument("--media", help="Transcribe this file instead of the project's take.")
    parser.add_argument("--out", help=f"Default: <project>/{WORDS_FILENAME}.")
    parser.add_argument("--provider", choices=PROVIDERS, default="openai")
    parser.add_argument("--model", help="Default: whisper-1 (openai) or small (local).")
    parser.add_argument("--language", help="ISO code, e.g. en, hi, mr. Default: detect.")
    parser.add_argument("--api-key", help="Override the provider key from .env.")
    parser.add_argument("--no-prompt", action="store_true",
                        help="Do not bias decoding with script.txt.")
    parser.add_argument("--write-script", action="store_true",
                        help="Write the transcript to script.txt when there is none.")
    parser.add_argument("--ffmpeg", help="Path to ffmpeg.")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    common.load_env()
    args = build_parser().parse_args(argv)

    if not args.project and not args.media:
        raise SystemExit("Give a project folder, or --media pointing at a file.")
    project = (HERE / args.project).resolve() if args.project else None
    if project is not None and not project.is_dir():
        raise SystemExit(f"Project folder not found: {project}")

    media = find_media(project, args.media) if project else Path(args.media).resolve()
    if media is None:
        raise SystemExit(
            f"No take to transcribe. Drop a recording into "
            f"{project / TAKES_DIRNAME}\\, or pass --media."
        )
    out = Path(args.out).resolve() if args.out else (project / WORDS_FILENAME)

    model = args.model or DEFAULT_MODELS[args.provider]
    # Whisper is not on OpenRouter, so this needs a real OpenAI key.
    api_key = (common.api_key_for("openai", args.api_key or os.environ.get("OPENAI_API_KEY"))
               if args.provider == "openai" else None)
    prompt = None if (args.no_prompt or project is None) else script_prompt(project)

    print(f"==> Transcribing {media.name} with {args.provider}:{model}")
    if prompt:
        print(f"    biasing with the last {len(prompt)} characters of script.txt")
    result = transcribe(media, provider=args.provider, model=model, api_key=api_key,
                        language=args.language, prompt=prompt,
                        ffmpeg=ffmpeg_exe(args.ffmpeg), verbose=args.verbose)

    if not result["words"]:
        raise SystemExit(
            "The transcript came back with no word timings. With --provider "
            "openai this usually means a model that does not support them; "
            "whisper-1 does."
        )
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    words = result["words"]
    print(f"    {len(words)} words, {len(result['segments'])} segments, "
          f"{result['language']}, {common.timecode(result['duration'])}")
    print(f"    first: {words[0]['word']!r} at {words[0]['start']:.2f}s   "
          f"last: {words[-1]['word']!r} at {words[-1]['end']:.2f}s")
    notes = timing_health(words)
    for note in notes:
        print(f"    warning: {note}", file=sys.stderr)
    if notes:
        print("    the text is probably fine; the clock is not. Captions drawn\n"
              "    from this will be dropped where the timings cannot be\n"
              "    trusted - see TALKING_HEAD.md.", file=sys.stderr)
    print(f"\nCompleted: {out}")

    if args.write_script and project is not None:
        script = project / "script.txt"
        if script.is_file():
            print(f"    {script.name} already exists; left alone")
        else:
            script.write_text(result["text"] + "\n", encoding="utf-8")
            print(f"    wrote {script.name} from the transcript")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
