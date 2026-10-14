#!/usr/bin/env python
"""Text -> speech with the Gemini TTS models.

Examples
--------
  python gemini_tts.py --text "Ship it on Friday." --voice Puck --style excited
  python gemini_tts.py --file examples/sample.txt --style narration -o output/story.wav
  python gemini_tts.py --file examples/dialogue.txt --speaker Joe=Puck --speaker Jane=Kore
  echo "hello there" | python gemini_tts.py --voice Sulafat

Run --list-voices / --list-styles / --list-models to see every option.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

import audio_utils
import common
import voices as catalog

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE

# Gemini TTS accepts a large prompt, but past roughly 1500 characters it starts
# giving up partway through: it reads the opening, then pads the rest of the
# response with a near-inaudible hum. Splitting on paragraph/sentence bounds and
# sending several short requests is far more reliable than one long one.
DEFAULT_CHUNK_CHARS = 1200
MAX_SPEAKERS = 2

# A chunk is treated as truncated when its dead tail is both long in absolute
# terms and a big share of what came back.
TRUNCATION_MIN_SILENCE_MS = 3000
TRUNCATION_SILENCE_RATIO = 0.20

# The other failure mode: the model reads a sentence or two, stops, and returns
# a short clip with no padded tail at all — which the silence test cannot see.
# Catch it by comparing what came back against how long the text takes to read.
TRUNCATION_MIN_SPOKEN_RATIO = 0.5
# Measured 2026-10-07 on a Hinglish short: a 400-char direction made the flash
# model read 9s of a 67s chunk; "नीचे दिया गया पूरा पाठ जस का तस पढ़िए" read it all.
LONG_INSTRUCTION_CHARS = 120

# Characters of text per second of speech. Devanagari and other abugidas pack
# more sound into fewer characters than Latin does.
CHARS_PER_SECOND = {"hi": 8.9, "mr": 8.9, "ne": 8.9, "ta": 8.0, "default": 15.0}


def expected_seconds(text: str, language: str | None) -> float:
    """Roughly how long `text` takes to read aloud, for the too-short test."""
    code = (language or "en").split("-")[0].lower()
    cps = CHARS_PER_SECOND.get(code, CHARS_PER_SECOND["default"])
    return len(re.sub(r"\s+", " ", text).strip()) / cps
CONTAINERS = ["wav", "mp3", "ogg", "flac", "m4a"]


# --------------------------------------------------------------------------
# request description
# --------------------------------------------------------------------------

@dataclass
class TtsRequest:
    text: str
    model: str = catalog.DEFAULT_MODEL
    voice: str = catalog.DEFAULT_VOICE
    speakers: dict[str, str] = field(default_factory=dict)  # speaker label -> voice
    instruction: str = ""
    language: str | None = None
    temperature: float | None = None
    seed: int | None = None

    @property
    def is_multi_speaker(self) -> bool:
        return bool(self.speakers)

    def prompt_for(self, body: str) -> str:
        """Style direction and the text, as one prompt."""
        if not self.instruction:
            return body
        return f"{self.instruction.rstrip().rstrip(':')}:\n\n{body}"

    def speech_config(self) -> types.SpeechConfig:
        if self.is_multi_speaker:
            return types.SpeechConfig(
                language_code=self.language,
                multi_speaker_voice_config=types.MultiSpeakerVoiceConfig(
                    speaker_voice_configs=[
                        types.SpeakerVoiceConfig(
                            speaker=speaker,
                            voice_config=types.VoiceConfig(
                                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
                            ),
                        )
                        for speaker, voice in self.speakers.items()
                    ]
                ),
            )
        return types.SpeechConfig(
            language_code=self.language,
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.voice)
            ),
        )

    def generate_config(self) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            temperature=self.temperature,
            seed=self.seed,
            speech_config=self.speech_config(),
        )


# --------------------------------------------------------------------------
# text splitting
# --------------------------------------------------------------------------

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def split_text(text: str, limit: int) -> list[str]:
    """Split into chunks of at most `limit` chars, preferring paragraph breaks.

    Chunks are balanced rather than filled greedily: 1550 chars with a 1200
    limit becomes ~780 + ~770, not 1200 + 350. Each chunk is its own request
    and a short leftover tends to come back in a different energy, so even
    sizes keep the voice steadier across the join.
    """
    text = text.strip()
    if limit <= 0 or len(text) <= limit:
        return [text]

    # Try the even target first; fall back to the hard limit if a boundary
    # layout makes the even split need more chunks than the greedy one.
    greedy = _pack(text, limit)
    target = -(-len(text) // len(greedy))  # ceil
    while target < limit:
        balanced = _pack(text, target)
        if len(balanced) <= len(greedy):
            return balanced
        target += max(1, limit // 20)
    return greedy


def _pack(text: str, limit: int) -> list[str]:
    """Greedy packing of paragraphs (then sentences) into chunks <= `limit`."""
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        pieces = [para] if len(para) <= limit else _split_long_paragraph(para, limit)
        for piece in pieces:
            if not current:
                current = piece
            elif len(current) + 2 + len(piece) <= limit:
                current = f"{current}\n\n{piece}"
            else:
                flush()
                current = piece
    flush()
    return chunks or [text]


def _halves(text: str) -> list[str]:
    """`text` cut in two at the paragraph (else sentence) break nearest its middle."""
    for pattern, sep in ((r"\n\s*\n", "\n\n"), (r"(?<=[.!?।])\s+", " ")):
        parts = [p for p in re.split(pattern, text.strip()) if p.strip()]
        if len(parts) < 2:
            continue
        cut = min(range(1, len(parts)),
                  key=lambda k: abs(len(sep.join(parts[:k])) - len(text) / 2))
        return [sep.join(parts[:cut]).strip(), sep.join(parts[cut:]).strip()]
    return []


def _split_long_paragraph(para: str, limit: int) -> list[str]:
    """Break an over-long paragraph on sentence bounds, hard-wrapping if needed."""
    out: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(para):
        while len(sentence) > limit:  # a single monstrous sentence
            if current:
                out.append(current.strip())
                current = ""
            out.append(sentence[:limit].strip())
            sentence = sentence[limit:]
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= limit:
            current = f"{current} {sentence}"
        else:
            out.append(current.strip())
            current = sentence
    if current.strip():
        out.append(current.strip())
    return out


# --------------------------------------------------------------------------
# synthesis
# --------------------------------------------------------------------------

class NoAudioError(RuntimeError):
    """The request succeeded but the response carried no audio."""


def _extract_audio(response) -> tuple[bytes, str | None]:
    reasons: list[str] = []
    for candidate in response.candidates or []:
        parts = (candidate.content.parts if candidate.content else None) or []
        for part in parts:
            blob = getattr(part, "inline_data", None)
            if blob is not None and blob.data:
                return blob.data, blob.mime_type
        finish = getattr(candidate, "finish_reason", None)
        if finish is not None:
            reasons.append(f"finish_reason={getattr(finish, 'name', finish)}")
        if getattr(candidate, "finish_message", None):
            reasons.append(f"finish_message={candidate.finish_message!r}")
        blocked = [f"{getattr(r.category, 'name', r.category)}"
                   for r in (getattr(candidate, "safety_ratings", None) or [])
                   if getattr(r, "blocked", False)]
        if blocked:
            reasons.append(f"blocked={','.join(blocked)}")
        said = " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
        if said:
            reasons.append(f"model said: {said[:200]!r}")
    feedback = getattr(response, "prompt_feedback", None)
    if feedback:
        reasons.append(f"prompt feedback: {feedback}")
    raise NoAudioError(
        "The model returned no audio"
        + (f" ({'; '.join(reasons)})." if reasons else ". Try rephrasing the style prompt.")
    )


def _vary(request: TtsRequest, attempt: int, fallback_model: str | None,
          last: bool) -> TtsRequest:
    """A different request for the retry after an empty response.

    The same prompt, config and seed tend to come back empty the same way, so
    each retry moves the seed, loosens the temperature and, on the last try,
    switches to the fallback model.
    """
    changes: dict = {"seed": (request.seed or 0) + attempt}
    if request.temperature is not None:
        changes["temperature"] = round(min(1.2, request.temperature + 0.3 * attempt), 2)
    if last and fallback_model and fallback_model != request.model:
        changes["model"] = fallback_model
    return replace(request, **changes)


# Set once GEMINI_API_KEY runs out of quota; later requests go straight to GEMINI_API_KEY2.
_fallback_client: genai.Client | None = None


def synthesize_chunk(
    client: genai.Client,
    request: TtsRequest,
    body: str,
    *,
    retries: int = 3,
    trim: bool = True,
    label: str = "",
    verbose: bool = False,
    fallback_model: str | None = None,
    gap_ms: int = 350,
    split: bool = True,
) -> tuple[bytes, audio_utils.PcmFormat]:
    """One request, with retries for both errors and truncated (half-silent) audio.

    An empty response is retried with a changed request (see `_vary`); if every
    attempt is empty, the text is read in two halves as a last resort.
    """
    global _fallback_client
    client = _fallback_client or client
    original = request
    prompt = request.prompt_for(body)
    delay = 2.0
    last_error: Exception | None = None
    best: tuple[bytes, audio_utils.PcmFormat] | None = None

    for attempt in range(1, retries + 1):
        try:
            response = client.models.generate_content(
                model=request.model,
                contents=prompt,
                config=request.generate_config(),
            )
            common.report_usage("gemini", request.model, response, "audio")
            pcm, mime = _extract_audio(response)
            fmt = audio_utils.parse_mime_type(mime)
        except Exception as exc:  # noqa: BLE001 - reported to the user below
            last_error = exc
            key2 = os.getenv("GEMINI_API_KEY2")
            if (_fallback_client is None and key2
                    and ("RESOURCE_EXHAUSTED" in str(exc) or "429" in str(exc))):
                print("  quota exhausted on GEMINI_API_KEY; switching to GEMINI_API_KEY2",
                      file=sys.stderr)
                _fallback_client = client = genai.Client(api_key=key2)
            if attempt == retries:
                break
            if isinstance(exc, NoAudioError):
                request = _vary(original, attempt, fallback_model, last=attempt + 1 == retries)
                temp = "" if request.temperature is None else f", temperature {request.temperature}"
                print(f"warning:{label} {exc}\n         Retrying ({attempt + 1}/{retries}) with "
                      f"seed {request.seed}{temp}, model {request.model}...", file=sys.stderr)
            if verbose:
                print(f"  attempt {attempt} failed ({exc}); retrying in {delay:.0f}s",
                      file=sys.stderr)
            time.sleep(delay)
            delay *= 2
            continue

        raw_ms = audio_utils.duration_seconds(pcm, fmt) * 1000
        silence_ms = audio_utils.trailing_silence_ms(pcm, fmt)
        padded = (
            silence_ms >= TRUNCATION_MIN_SILENCE_MS
            and raw_ms > 0
            and silence_ms / raw_ms >= TRUNCATION_SILENCE_RATIO
        )
        spoken_ms = max(0.0, raw_ms - silence_ms)
        expected_ms = expected_seconds(body, request.language) * 1000
        too_short = (
            expected_ms > 0
            and spoken_ms < expected_ms * TRUNCATION_MIN_SPOKEN_RATIO
        )
        truncated = padded or too_short

        if trim:
            pcm, _ = audio_utils.trim_trailing_silence(pcm, fmt)

        # Keep whichever attempt spoke the longest.
        if best is None or len(pcm) > len(best[0]):
            best = (pcm, fmt)

        if not truncated:
            return best

        spoken = audio_utils.duration_seconds(pcm, fmt)
        if too_short:
            print(f"warning:{label} the model stopped reading early "
                  f"({spoken:.0f}s of speech for {len(body)} chars, which should "
                  f"take about {expected_ms / 1000:.0f}s).", file=sys.stderr)
        else:
            print(f"warning:{label} the model stopped reading early "
                  f"({spoken:.0f}s of speech, then {silence_ms / 1000:.0f}s of silence).",
                  file=sys.stderr)
        if attempt == retries:
            print("         Keeping the best attempt. Re-run with a smaller "
                  "--chunk-chars (try 800) to get the whole text.", file=sys.stderr)
            if too_short:
                # Reading almost nothing is usually the model answering the text
                # rather than performing it, not a length problem.
                print("         A chunk this short usually means the model "
                      "treated the text as something to reply to. Tell it to "
                      "read: -i \"...नीचे दिया गया पूरा पाठ जस का तस पढ़िए\".",
                      file=sys.stderr)
            if len(original.instruction or "") > LONG_INSTRUCTION_CHARS:
                print(f"         The delivery direction is {len(original.instruction)} chars. "
                      "A long or detailed direction makes the flash TTS model read a line or "
                      "two and then go silent; keep -i to one short 'read this as written' "
                      "sentence, or use the pro model.", file=sys.stderr)
            return best
        # The same seed reads the same way, so move it; the temperature stays,
        # to keep the voice close to the other chunks.
        request = replace(original, seed=(original.seed or 0) + attempt)
        print(f"         Retrying ({attempt + 1}/{retries}) with seed {request.seed}...",
              file=sys.stderr)
        time.sleep(delay)
        delay *= 2

    if best is not None:
        return best
    halves = _halves(body) if split else []
    if isinstance(last_error, NoAudioError) and len(halves) == 2:
        print(f"warning:{label} no audio after {retries} attempt(s); reading the text in "
              f"two halves instead.", file=sys.stderr)
        pieces: list[bytes] = []
        fmt = audio_utils.PcmFormat()
        for i, half in enumerate(halves, start=1):
            try:
                pcm, fmt = synthesize_chunk(
                    client, _vary(original, retries + i, fallback_model, last=True), half,
                    retries=1, trim=trim, label=f"{label} half {i}/2",
                    verbose=verbose, split=False)
            except RuntimeError as exc:
                raise RuntimeError(f"Synthesis failed after {retries} attempt(s) and a "
                                   f"retry in halves: {last_error}") from exc
            if pieces and gap_ms:
                pieces.append(audio_utils.silence(gap_ms, fmt))
            pieces.append(pcm)
        return b"".join(pieces), fmt
    raise RuntimeError(f"Synthesis failed after {retries} attempt(s): {last_error}")


def synthesize(
    client: genai.Client,
    request: TtsRequest,
    *,
    chunk_chars: int = DEFAULT_CHUNK_CHARS,
    gap_ms: int = 350,
    retries: int = 3,
    trim: bool = True,
    verbose: bool = False,
    fallback_model: str | None = None,
) -> tuple[bytes, audio_utils.PcmFormat]:
    chunks = split_text(request.text, chunk_chars)
    fmt = audio_utils.PcmFormat()
    pieces: list[bytes] = []
    reference_rms = 0.0

    for i, chunk in enumerate(chunks, start=1):
        label = f" [{i}/{len(chunks)}]" if len(chunks) > 1 else ""
        if verbose or len(chunks) > 1:
            print(f"[{i}/{len(chunks)}] synthesizing {len(chunk)} chars...", file=sys.stderr)
        pcm, fmt = synthesize_chunk(client, request, chunk, retries=retries,
                                    trim=trim, label=label, verbose=verbose,
                                    fallback_model=fallback_model, gap_ms=gap_ms)
        if len(chunks) > 1:
            pcm, reference_rms = _match_loudness(pcm, fmt, reference_rms, label)
        if pieces and gap_ms:
            pieces.append(audio_utils.silence(gap_ms, fmt))
        pieces.append(pcm)

    return b"".join(pieces), fmt


# Each chunk is a separate request and can come back louder or quieter than
# the one before it; level every chunk to the first so the join is not a jump.
# Clamped so a whispered passage is not blown up to shouting.
MAX_CHUNK_GAIN_DB = 6.0


def _match_loudness(pcm: bytes, fmt: audio_utils.PcmFormat, reference_rms: float,
                    label: str) -> tuple[bytes, float]:
    """Scale `pcm` to `reference_rms`; the first chunk sets the reference."""
    rms = audio_utils.speech_rms(pcm, fmt)
    if rms <= 0:
        return pcm, reference_rms
    if reference_rms <= 0:
        print(f"  {label.strip()} speech level {rms:.0f} rms (reference)", file=sys.stderr)
        return pcm, rms
    limit = 10 ** (MAX_CHUNK_GAIN_DB / 20)
    gain = max(1 / limit, min(limit, reference_rms / rms))
    print(f"  {label.strip()} speech level {rms:.0f} rms -> gain x{gain:.2f}", file=sys.stderr)
    return audio_utils.apply_gain(pcm, fmt, gain), reference_rms


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def parse_speaker(value: str) -> tuple[str, str]:
    if "=" not in value and ":" not in value:
        raise argparse.ArgumentTypeError(
            f"--speaker expects NAME=VOICE (got {value!r}), e.g. --speaker Jane=Kore"
        )
    sep = "=" if "=" in value else ":"
    name, _, voice = value.partition(sep)
    name = name.strip()
    if not name:
        raise argparse.ArgumentTypeError(f"--speaker is missing a name in {value!r}")
    try:
        return name, catalog.resolve_voice(voice)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gemini_tts",
        description="Generate speech from text with the Gemini TTS models.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    src = p.add_argument_group("input (pick one; falls back to stdin)")
    src.add_argument("--text", "-t", help="Text to speak, inline.")
    src.add_argument("--file", "-f", type=Path, help="Read the text from a file.")

    voice = p.add_argument_group("voice")
    voice.add_argument("--voice", "-v", default=catalog.DEFAULT_VOICE,
                       help=f"Prebuilt voice name (default: {catalog.DEFAULT_VOICE}).")
    voice.add_argument("--speaker", action="append", type=parse_speaker, default=[],
                       metavar="NAME=VOICE",
                       help="Multi-speaker mode: map a speaker label in the text to a voice. "
                            f"Repeatable, up to {MAX_SPEAKERS}. Overrides --voice.")
    voice.add_argument("--language", "-l", default="hi-IN", metavar="BCP47",
                       help="Nudge the output language, e.g. en-US, hi-IN. Auto-detected if unset.")

    style = p.add_argument_group("style and generation")
    style.add_argument("--style", "-s", default=catalog.DEFAULT_STYLE,
                       help=f"Style preset (default: {catalog.DEFAULT_STYLE}). See --list-styles.")
    style.add_argument("--instruct", "-i", default=None, metavar="TEXT",
                       help="Free-form delivery direction; replaces --style entirely.")
    style.add_argument("--temperature", type=float, default=None, metavar="0.0-2.0",
                       help="Delivery variability. Lower is steadier, higher is more expressive.")
    style.add_argument("--seed", type=int, default=None,
                       help="Seed for repeatable-ish output.")
    style.add_argument("--model", "-m", default=catalog.DEFAULT_MODEL,
                       help=f"TTS model (default: {catalog.DEFAULT_MODEL}). See --list-models.")
    style.add_argument("--fallback-model", default=None, metavar="MODEL",
                       help="Model for the last retry when a chunk comes back with no audio.")

    out = p.add_argument_group("output")
    out.add_argument("--out", "-o", type=Path, default=None,
                     help="Output path (default: output/tts-<timestamp>.<format>).")
    out.add_argument("--format", dest="container", default=None, choices=CONTAINERS,
                     help="Container. Anything but wav needs ffmpeg on PATH. "
                          "Inferred from --out's extension when possible.")
    out.add_argument("--chunk-chars", type=int, default=DEFAULT_CHUNK_CHARS, metavar="N",
                     help=f"Split text longer than N chars into several calls "
                          f"(default: {DEFAULT_CHUNK_CHARS}; 0 disables).")
    out.add_argument("--gap-ms", type=int, default=350, metavar="MS",
                     help="Silence inserted between chunks (default: 350).")
    out.add_argument("--keep-silence", action="store_true",
                     help="Do not trim the near-silent tail the model sometimes appends.")

    misc = p.add_argument_group("misc")
    misc.add_argument("--api-key", default=None,
                      help="Overrides GEMINI_API_KEY / GOOGLE_API_KEY from the environment or .env.")
    misc.add_argument("--retries", type=int, default=3, help="Attempts per chunk (default: 3).")
    misc.add_argument("--dry-run", action="store_true",
                      help="Show the resolved request and chunking without calling the API.")
    misc.add_argument("--verbose", action="store_true", help="Chatty progress on stderr.")
    misc.add_argument("--list-voices", action="store_true", help="List the prebuilt voices and exit.")
    misc.add_argument("--list-styles", action="store_true", help="List the style presets and exit.")
    misc.add_argument("--list-models", action="store_true", help="List the TTS models and exit.")
    misc.add_argument("--list-languages", action="store_true", help="List language codes and exit.")

    return p


def _print_table(title: str, rows: dict[str, str]) -> None:
    width = max(len(k) for k in rows)
    print(title)
    for key, value in rows.items():
        print(f"  {key.ljust(width)}  {value}")


def read_input_text(args, parser: argparse.ArgumentParser) -> str:
    if args.text and args.file:
        parser.error("use --text or --file, not both")
    if args.text:
        return args.text
    if args.file:
        if not args.file.exists():
            parser.error(f"no such file: {args.file}")
        return args.file.read_text(encoding="utf-8")
    if not sys.stdin.isatty():
        piped = sys.stdin.read()
        if piped.strip():
            return piped
    parser.error("no input text: pass --text, --file, or pipe text on stdin")


def resolve_output_path(args, container: str) -> Path:
    if args.out:
        return args.out
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return HERE / "output" / f"tts-{stamp}.{container}"


def _prepare_console() -> None:
    """Windows consoles default to a legacy codepage, which mangles Devanagari,
    CJK and friends into escape sequences. Force UTF-8 on our own streams."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    _prepare_console()
    # The SDK warns about automatic function calling on every generate_content;
    # irrelevant here, since a TTS request carries no tools.
    logging.getLogger("google_genai.models").setLevel(logging.ERROR)
    load_dotenv(REPO_ROOT / ".env")
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_voices:
        _print_table(f"{len(catalog.VOICES)} prebuilt voices:", catalog.VOICES)
        return 0
    if args.list_styles:
        _print_table("Style presets (or write your own with --instruct):", catalog.STYLE_PRESETS)
        return 0
    if args.list_models:
        _print_table("TTS models:", catalog.MODELS)
        return 0
    if args.list_languages:
        _print_table("Language codes:", catalog.LANGUAGES)
        return 0

    text = read_input_text(args, parser).strip()
    if not text:
        parser.error("the input text is empty")

    speakers = dict(args.speaker)
    if len(speakers) > MAX_SPEAKERS:
        parser.error(f"multi-speaker mode supports at most {MAX_SPEAKERS} speakers")

    try:
        voice = catalog.resolve_voice(args.voice)
    except ValueError as exc:
        parser.error(str(exc))

    if args.model not in catalog.MODELS:
        print(f"warning: {args.model} is not in the known-model list; passing it through anyway.",
              file=sys.stderr)

    if args.instruct is not None:
        instruction = args.instruct
    elif args.style in catalog.STYLE_PRESETS:
        instruction = catalog.STYLE_PRESETS[args.style]
    else:
        parser.error(f"unknown style {args.style!r}; see --list-styles, or use --instruct")

    if speakers and args.instruct is None and args.style == catalog.DEFAULT_STYLE:
        # Multi-speaker lands much better when the prompt says it is a conversation.
        instruction = f"Read the following conversation between {' and '.join(speakers)} naturally"

    container = args.container
    if container is None:
        suffix = args.out.suffix.lstrip(".").lower() if args.out and args.out.suffix else ""
        container = suffix if suffix in CONTAINERS else "wav"

    request = TtsRequest(
        text=text,
        model=args.model,
        voice=voice,
        speakers=speakers,
        instruction=instruction,
        language=args.language,
        temperature=args.temperature,
        seed=args.seed,
    )

    chunks = split_text(text, args.chunk_chars)
    out_path = resolve_output_path(args, container)

    if args.dry_run or args.verbose:
        voice_desc = ", ".join(f"{n}={v}" for n, v in speakers.items()) if speakers else voice
        temp_desc = request.temperature if request.temperature is not None else "model default"
        print(f"model      : {request.model}", file=sys.stderr)
        print(f"voice      : {voice_desc}", file=sys.stderr)
        print(f"language   : {request.language or 'auto'}", file=sys.stderr)
        print(f"style      : {instruction}", file=sys.stderr)
        print(f"temperature: {temp_desc}", file=sys.stderr)
        print(f"input      : {len(text)} chars in {len(chunks)} chunk(s)", file=sys.stderr)
        print(f"output     : {out_path} ({container})", file=sys.stderr)

    if args.dry_run:
        print("\n--- prompt for chunk 1 ---", file=sys.stderr)
        print(request.prompt_for(chunks[0]), file=sys.stderr)
        return 0

    api_key = args.api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        print("error: no API key. Set GEMINI_API_KEY in the repo-root .env, export it, "
              "or pass --api-key. Get one at https://aistudio.google.com/apikey",
              file=sys.stderr)
        return 2

    client = genai.Client(api_key=api_key)
    started = time.time()
    try:
        pcm, fmt = synthesize(
            client,
            request,
            chunk_chars=args.chunk_chars,
            gap_ms=args.gap_ms,
            retries=max(1, args.retries),
            trim=not args.keep_silence,
            verbose=args.verbose,
            fallback_model=args.fallback_model,
        )
        audio_utils.write_audio(pcm, fmt, out_path, container)
    except (RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    seconds = audio_utils.duration_seconds(pcm, fmt)
    print(f"{out_path}  ({seconds:.1f}s audio, {fmt.rate} Hz, "
          f"generated in {time.time() - started:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
