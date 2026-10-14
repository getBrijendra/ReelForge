#!/usr/bin/env python
"""Expressive text -> speech on top of gemini_tts.py: per-section direction, inline cues.

The script format is a superset of the plain text gemini_tts.py reads, so a file
with no markers produces the same audio as `gemini_tts.py` would.

    ## style: narration            section directive, one `## key: value` per line
    ## voice: Gacrux               keys: style instruct voice temperature model pause
    10 अगस्त 1979। श्रीहरिकोटा। ...

    ## style: sarcastic
    ## pause: 700                  milliseconds of silence before this section
    दुनिया हँसी। [laughs] "भारत? अंतरिक्ष?"

    ## instruct: बुद्ध के संवाद को कोमलता से बोलिए
    बुद्ध कहते थे — [very slow] "..." [long pause] असफलता अंत नहीं... सीढ़ी है।

Inline cues sit in [square brackets]. Pause cues ([pause], [short pause],
[medium pause], [long pause], [pause 800]) are cut out and rendered as real
silence, so the model never sees them. Every other cue ([laughs], [excited],
[whispers], [very slow] ...) is a performance direction the model carries out.
Gemini has no SSML; bracket tags are the documented way to direct it.

Examples
--------
  python gemini_tts_expressive.py -f examples/expressive_sample.txt --dry-run
  python gemini_tts_expressive.py -f project-day23/script.txt -v Gacrux -o out.wav
  python gemini_tts_expressive.py --list-cues
"""

from __future__ import annotations

import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from google import genai

import audio_utils
import gemini_tts as base
import voices as catalog

# Bracket audio tags are documented for this model; the 2.5 previews follow them
# most of the time but nothing guarantees it.
TAG_MODEL = "gemini-3.1-flash-tts-preview"
MODELS = {
    **catalog.MODELS,
    TAG_MODEL: "Documented support for [audio tags]; best choice for expressive scripts.",
}

# Told to the model before every request. English because it is direction, not
# content; a Hindi line is added for hi-* scripts so the rule is unambiguous in
# the language being read.
DIRECTOR_NOTE_EN = (
    "Director's note: text inside [square brackets] is a stage direction for how to "
    "perform the words that follow it. Never say the bracketed words aloud. Read every "
    "other word exactly as written, in order, without adding, skipping or answering anything."
)
DIRECTOR_NOTE_HI = (
    "निर्देश: [कोष्ठक] में लिखा पाठ केवल अभिनय का संकेत है — उसे कभी बोलना नहीं है। "
    "बाकी सारा पाठ जस का तस, क्रम से पढ़िए।"
)

# Cues the model is known to follow (Gemini speech-generation docs) plus the
# plain-English synonyms people reach for. Lower-case, single-spaced.
KNOWN_CUES = {
    # non-verbal
    "laughs", "laughing", "giggles", "chuckles", "sighs", "sigh", "gasp", "gasps",
    "cough", "coughs", "clears throat", "uhm", "hmm",
    # emotion / attitude
    "amazed", "crying", "curious", "excited", "excitedly", "mischievously", "panicked",
    "sarcastic", "sarcastically", "serious", "seriously", "shouting", "tired", "trembling",
    "angry", "happy", "sad", "calm", "calmly", "gently", "softly", "warmly", "dramatic",
    "dramatically", "cheerful", "cheerfully", "nervous", "nervously", "confident",
    "confidently", "playful", "playfully", "whispers", "whispering",
    # pace
    "very fast", "fast", "very slow", "slow", "slowly",
}

# Hindi spellings, normalised to the documented English tag before sending.
CUE_ALIASES = {
    "हँसते हुए": "laughs", "हंसते हुए": "laughs", "हँसी": "laughs",
    "फुसफुसाते हुए": "whispers", "धीमे स्वर में": "whispers",
    "उत्साह से": "excited", "जोश में": "excited",
    "गंभीर": "serious", "गंभीरता से": "serious",
    "व्यंग्य": "sarcastic", "व्यंग्य से": "sarcastic",
    "आह": "sighs", "ठंडी साँस": "sighs",
    "चिल्लाते हुए": "shouting", "रोते हुए": "crying",
    "धीरे": "very slow", "धीरे-धीरे": "very slow", "तेज़": "very fast", "तेज": "very fast",
    "शांति से": "calmly", "कोमलता से": "gently",
}
PAUSE_ALIASES = {
    "विराम": "pause", "रुकें": "pause", "रुकिए": "pause",
    "छोटा विराम": "short pause", "लंबा विराम": "long pause",
}

DEFAULT_PAUSE_MS = {"short": 350, "medium": 700, "long": 1200}
DIRECTIVE_KEYS = ("style", "instruct", "voice", "temperature", "model", "pause")

_CUE = re.compile(r"\[([^\[\]\n]{1,60})\]")
_DIRECTIVE = re.compile(r"^##\s*([A-Za-z_]+)\s*[:=]\s*(.*?)\s*$")
_PAUSE = re.compile(r"^(?:(short|medium|long)\s+pause|pause(?:\s+(\d{2,5}))?)$")

# Audio this much longer than the cue-free text should take is suspicious.
# Generous because [very slow] and dramatic styles legitimately stretch delivery.
SPOKEN_CUE_RATIO = 1.35


# --------------------------------------------------------------------------
# script model
# --------------------------------------------------------------------------

@dataclass
class Problem:
    level: str  # "error" | "warning"
    message: str


@dataclass
class Segment:
    text: str
    pause_after_ms: int = 0


@dataclass
class Section:
    index: int
    line_no: int
    text: str = ""
    directives: dict[str, str] = field(default_factory=dict)
    pause_before_ms: int = 0
    # resolved by resolve_sections()
    instruction: str = ""
    voice: str = ""
    temperature: float | None = None
    model: str = ""
    # filled by prepare_section()
    segments: list[Segment] = field(default_factory=list)
    lead_ms: int = 0
    performance_cues: list[str] = field(default_factory=list)

    def requests(self, chunk_chars: int) -> int:
        return sum(len(base.split_text(s.text, chunk_chars)) for s in self.segments)


@dataclass
class ExpressiveRequest(base.TtsRequest):
    director_note: str = ""

    def prompt_for(self, body: str) -> str:
        prompt = super().prompt_for(body)
        return f"{self.director_note}\n\n{prompt}" if self.director_note else prompt


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def parse_script(text: str) -> tuple[list[Section], list[Problem]]:
    """Split on `## key: value` lines. Directives carry forward until overridden."""
    sections: list[Section] = []
    problems: list[Problem] = []
    running: dict[str, str] = {}
    pending_pause = 0
    current: Section | None = None
    body: list[str] = []

    def close() -> None:
        nonlocal current, body
        if current is not None:
            current.text = "\n".join(body).strip()
            current.index = len(sections) + 1
            sections.append(current)
        current, body = None, []

    for no, line in enumerate(text.lstrip("\ufeff").splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("##"):
            if current is not None:
                close()
            m = _DIRECTIVE.match(stripped)
            if not m:
                problems.append(Problem("warning", f"line {no}: dropped {stripped!r}; a '##' line "
                                        "must be '## key: value' (it is never read aloud)"))
                continue
            key, value = m.group(1).lower(), m.group(2)
            if key not in DIRECTIVE_KEYS:
                problems.append(Problem("warning", f"line {no}: unknown directive '{key}' dropped; "
                                        f"known keys: {', '.join(DIRECTIVE_KEYS)}"))
            elif key == "pause":
                if value.isdigit():
                    pending_pause = int(value)
                else:
                    problems.append(Problem("error", f"line {no}: '## pause' wants milliseconds, got {value!r}"))
            elif key == "style":
                running["style"] = value
                running.pop("instruct", None)
            elif key == "instruct":
                running["instruct"] = value
                running.pop("style", None)
            else:
                running[key] = value
            continue

        if current is None:
            if not stripped:
                continue
            current = Section(index=0, line_no=no, directives=dict(running),
                              pause_before_ms=pending_pause)
            pending_pause = 0
        body.append(line)
    close()

    if pending_pause or (running and not sections):
        problems.append(Problem("warning", "directives at the end of the file have no text after them"))
    return sections, problems


def resolve_sections(sections: list[Section], *, default_instruction: str, default_voice: str,
                     default_temperature: float | None, default_model: str,
                     multi_speaker: bool) -> list[Problem]:
    problems: list[Problem] = []
    for s in sections:
        d = s.directives
        where = f"section {s.index} (line {s.line_no})"

        if "instruct" in d:
            s.instruction = d["instruct"]
        elif "style" in d:
            preset = catalog.STYLE_PRESETS.get(d["style"])
            if preset is None:
                problems.append(Problem("error", f"{where}: unknown style {d['style']!r}; see --list-styles"))
            s.instruction = preset or default_instruction
        else:
            s.instruction = default_instruction

        s.voice = default_voice
        if "voice" in d:
            if multi_speaker:
                problems.append(Problem("warning", f"{where}: '## voice' ignored in multi-speaker mode"))
            else:
                try:
                    s.voice = catalog.resolve_voice(d["voice"])
                except ValueError as exc:
                    problems.append(Problem("error", f"{where}: {exc}"))

        s.temperature = default_temperature
        if "temperature" in d:
            try:
                s.temperature = float(d["temperature"])
                if not 0.0 <= s.temperature <= 2.0:
                    raise ValueError
            except ValueError:
                problems.append(Problem("error", f"{where}: temperature must be 0.0-2.0, got {d['temperature']!r}"))

        s.model = d.get("model", default_model)
        if s.model not in MODELS:
            problems.append(Problem("warning", f"{where}: {s.model} is not a known model; passing it through"))
    return problems


# --------------------------------------------------------------------------
# cues
# --------------------------------------------------------------------------

def _norm(cue: str) -> str:
    return re.sub(r"\s+", " ", cue.strip()).lower()


def classify_cue(raw: str, pause_ms: dict[str, int]) -> tuple[str, str | int]:
    """('pause', ms) | ('known', canonical tag) | ('unknown', normalised text)."""
    cue = PAUSE_ALIASES.get(_norm(raw), _norm(raw))
    m = _PAUSE.match(cue)
    if m:
        if m.group(2):
            return "pause", int(m.group(2))
        return "pause", pause_ms[m.group(1) or "medium"]
    cue = CUE_ALIASES.get(cue, cue)
    return ("known" if cue in KNOWN_CUES else "unknown"), cue


def strip_cues(text: str) -> str:
    return re.sub(r"[ \t]{2,}", " ", _CUE.sub("", text)).strip()


def prepare_section(s: Section, pause_ms: dict[str, int], soft_pauses: bool) -> list[Problem]:
    """Cut pause cues into real silence, normalise the rest, and lint what is left."""
    problems: list[Problem] = []
    where = f"section {s.index} (line {s.line_no})"

    for offset, line in enumerate(s.text.splitlines()):
        if line.count("[") != line.count("]"):
            problems.append(Problem("warning", f"line {s.line_no + offset}: unbalanced [ ] — a stray "
                                    "bracket will be read aloud"))

    segments: list[Segment] = []
    buf: list[str] = []
    pos = 0

    def flush(pause: int) -> None:
        piece = "".join(buf).strip()
        buf.clear()
        if piece:
            segments.append(Segment(piece, pause))
        elif segments:
            segments[-1].pause_after_ms += pause
        else:
            s.lead_ms += pause

    for m in _CUE.finditer(s.text):
        buf.append(s.text[pos:m.start()])
        pos = m.end()
        kind, value = classify_cue(m.group(1), pause_ms)
        if kind == "pause":
            if soft_pauses:
                buf.append("…" if value < pause_ms["medium"] else "…\n\n")
                pos += len(s.text[pos:]) - len(s.text[pos:].lstrip())
            else:
                flush(int(value))
        elif kind == "known":
            s.performance_cues.append(str(value))
            buf.append(f"[{value}]")
        else:
            s.performance_cues.append(str(value))
            buf.append(f"[{m.group(1).strip()}]")
            problems.append(Problem("warning", f"{where}: unknown cue [{m.group(1).strip()}] — the model "
                                    "may read it aloud; see --list-cues"))
    buf.append(s.text[pos:])
    flush(0)
    s.segments = segments

    if not segments:
        problems.append(Problem("error", f"{where}: nothing to read once the cues are removed"))
    elif segments[-1].text.endswith("]"):
        problems.append(Problem("warning", f"{where}: ends with a cue that has no words after it "
                                "to apply to; the model may say it"))
    return problems


# --------------------------------------------------------------------------
# synthesis
# --------------------------------------------------------------------------

@dataclass
class Piece:
    pcm: bytes = b""
    silence_ms: int = 0

    def duration_ms(self, fmt: audio_utils.PcmFormat) -> float:
        return audio_utils.duration_seconds(self.pcm, fmt) * 1000 if self.pcm else self.silence_ms


def _clock(ms: float) -> str:
    return f"{int(ms // 60000):02d}:{int(ms // 1000) % 60:02d}"


def synthesize_sections(
    client: genai.Client,
    sections: list[Section],
    *,
    speakers: dict[str, str],
    language: str | None,
    seed: int | None,
    director_note: str,
    chunk_chars: int,
    gap_ms: int,
    retries: int,
    trim: bool,
    verbose: bool,
    out_name: str,
) -> tuple[bytes, audio_utils.PcmFormat]:
    total = sum(s.requests(chunk_chars) for s in sections)
    done = 0
    pieces: list[Piece] = []
    fmt = audio_utils.PcmFormat()

    def elapsed_ms() -> float:
        return sum(p.duration_ms(fmt) for p in pieces)

    for s in sections:
        request = ExpressiveRequest(
            text=s.text, model=s.model, voice=s.voice, speakers=speakers,
            instruction=s.instruction, language=language, temperature=s.temperature,
            seed=seed, director_note=director_note,
        )
        if pieces:
            pieces.append(Piece(silence_ms=s.pause_before_ms or gap_ms))
        if s.lead_ms:
            pieces.append(Piece(silence_ms=s.lead_ms))
        started_at = elapsed_ms()
        spoken_ms = 0.0

        for seg in s.segments:
            for k, chunk in enumerate(base.split_text(seg.text, chunk_chars)):
                done += 1
                label = f" [section {s.index}, request {done}/{total}]"
                print(f"[{done}/{total}] section {s.index}: synthesizing {len(chunk)} chars...",
                      file=sys.stderr)
                pcm, fmt = base.synthesize_chunk(client, request, chunk, retries=retries,
                                                 trim=trim, label=label, verbose=verbose)
                if k and gap_ms:
                    pieces.append(Piece(silence_ms=gap_ms))
                pieces.append(Piece(pcm=pcm))
                spoken_ms += audio_utils.duration_seconds(pcm, fmt) * 1000
            if seg.pause_after_ms:
                pieces.append(Piece(silence_ms=seg.pause_after_ms))

        # A cue that got narrated shows up as audio longer than the words justify.
        if s.performance_cues:
            plain = strip_cues(s.text)
            expected_ms = base.expected_seconds(plain, language) * 1000
            cue_share = (len(s.text) - len(plain)) / max(1, len(plain))
            if expected_ms and spoken_ms > expected_ms * (SPOKEN_CUE_RATIO + cue_share):
                print(f"warning: section {s.index} runs {spoken_ms / 1000:.0f}s for text that should "
                      f"take about {expected_ms / 1000:.0f}s — a cue may have been read aloud "
                      f"(slow-delivery cues also do this); listen to {out_name} at "
                      f"{_clock(started_at)}.", file=sys.stderr)

    return b"".join(p.pcm or audio_utils.silence(p.silence_ms, fmt) for p in pieces), fmt


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser():
    p = base.build_parser()
    p.prog = "gemini_tts_expressive"
    p.description = "Generate expressive speech from a script with section directives and [cues]."
    p.epilog = __doc__

    x = p.add_argument_group("expressive script")
    x.add_argument("--soft-pauses", action="store_true",
                   help="Turn pause cues into '…' in the text instead of cutting the request "
                        "there (no extra API calls; the model decides the pause length).")
    x.add_argument("--no-director-note", action="store_true",
                   help="Do not prepend the note telling the model never to read [cues] aloud.")
    x.add_argument("--strict", action="store_true",
                   help="Treat lint warnings (unknown cues, stray brackets...) as errors.")
    for name in ("short", "medium", "long"):
        x.add_argument(f"--pause-{name}", type=int, default=DEFAULT_PAUSE_MS[name], metavar="MS",
                       help=f"Silence for [{name} pause] (default: {DEFAULT_PAUSE_MS[name]}).")
    x.add_argument("--list-cues", action="store_true", help="List the known cues and exit.")
    return p


def _report(problems: list[Problem]) -> tuple[int, int]:
    errors = warnings = 0
    for pr in problems:
        print(f"{pr.level}: {pr.message}", file=sys.stderr)
        if pr.level == "error":
            errors += 1
        else:
            warnings += 1
    return errors, warnings


def _dry_run_report(sections: list[Section], chunk_chars: int, director_note: str,
                    speakers: dict[str, str], language: str | None, seed: int | None) -> None:
    for s in sections:
        request = ExpressiveRequest(
            text=s.text, model=s.model, voice=s.voice, speakers=speakers,
            instruction=s.instruction, language=language, temperature=s.temperature,
            seed=seed, director_note=director_note,
        )
        temp = s.temperature if s.temperature is not None else "model default"
        cues = ", ".join(f"[{c}]" for c in s.performance_cues) or "none"
        pauses = [seg.pause_after_ms for seg in s.segments if seg.pause_after_ms]
        print(f"\n--- section {s.index} (line {s.line_no}) ---", file=sys.stderr)
        print(f"instruction : {s.instruction}", file=sys.stderr)
        print(f"voice       : {s.voice}   temperature: {temp}   model: {s.model}", file=sys.stderr)
        print(f"pause before: {s.pause_before_ms} ms   inline pauses: {pauses or 'none'}", file=sys.stderr)
        print(f"requests    : {s.requests(chunk_chars)}   cues sent: {cues}", file=sys.stderr)
        print("prompt (first request of this section):", file=sys.stderr)
        first = base.split_text(s.segments[0].text, chunk_chars)[0]
        print(request.prompt_for(first), file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    base._prepare_console()
    logging.getLogger("google_genai.models").setLevel(logging.ERROR)
    load_dotenv(base.REPO_ROOT / ".env")
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_voices:
        base._print_table(f"{len(catalog.VOICES)} prebuilt voices:", catalog.VOICES)
        return 0
    if args.list_styles:
        base._print_table("Style presets (or write your own with --instruct / '## instruct:'):",
                          catalog.STYLE_PRESETS)
        return 0
    if args.list_models:
        base._print_table("TTS models:", MODELS)
        return 0
    if args.list_languages:
        base._print_table("Language codes:", catalog.LANGUAGES)
        return 0
    if args.list_cues:
        print("Pause cues (rendered as silence, never sent to the model):")
        print("  [pause] [short pause] [medium pause] [long pause] [pause <ms>]  "
              + " ".join(f"[{k}]" for k in PAUSE_ALIASES))
        print("Performance cues (sent to the model):")
        print("  " + " ".join(f"[{c}]" for c in sorted(KNOWN_CUES)))
        print("Hindi aliases:")
        for k, v in CUE_ALIASES.items():
            print(f"  [{k}] -> [{v}]")
        return 0

    text = base.read_input_text(args, parser).strip()
    if not text:
        parser.error("the input text is empty")

    speakers = dict(args.speaker)
    if len(speakers) > base.MAX_SPEAKERS:
        parser.error(f"multi-speaker mode supports at most {base.MAX_SPEAKERS} speakers")
    try:
        default_voice = catalog.resolve_voice(args.voice)
    except ValueError as exc:
        parser.error(str(exc))

    if args.instruct is not None:
        default_instruction = args.instruct
    elif args.style in catalog.STYLE_PRESETS:
        default_instruction = catalog.STYLE_PRESETS[args.style]
    else:
        parser.error(f"unknown style {args.style!r}; see --list-styles, or use --instruct")
    if speakers and args.instruct is None and args.style == catalog.DEFAULT_STYLE:
        default_instruction = f"Read the following conversation between {' and '.join(speakers)} naturally"

    sections, problems = parse_script(text)
    if not sections:
        parser.error("the script has no text to read, only directives")
    problems += resolve_sections(
        sections, default_instruction=default_instruction, default_voice=default_voice,
        default_temperature=args.temperature, default_model=args.model, multi_speaker=bool(speakers),
    )
    pause_ms = {"short": args.pause_short, "medium": args.pause_medium, "long": args.pause_long}
    for s in sections:
        problems += prepare_section(s, pause_ms, args.soft_pauses)

    errors, warnings = _report(problems)
    cued_25 = {s.model for s in sections if s.performance_cues and s.model != TAG_MODEL}
    if cued_25:
        print(f"note: [cues] are documented for {TAG_MODEL}; on {', '.join(sorted(cued_25))} they "
              f"usually work but may be spoken. Pass -m {TAG_MODEL} for reliable tags.",
              file=sys.stderr)
    if errors:
        print(f"error: {errors} problem(s) above must be fixed first.", file=sys.stderr)
        return 2
    if warnings and args.strict:
        print(f"error: --strict and {warnings} warning(s) above.", file=sys.stderr)
        return 2

    language = args.language
    director_note = ""
    if not args.no_director_note:
        director_note = DIRECTOR_NOTE_EN
        if (language or "").lower().startswith("hi"):
            director_note += " " + DIRECTOR_NOTE_HI

    container = args.container
    if container is None:
        suffix = args.out.suffix.lstrip(".").lower() if args.out and args.out.suffix else ""
        container = suffix if suffix in base.CONTAINERS else "wav"
    out_path = base.resolve_output_path(args, container)
    total = sum(s.requests(args.chunk_chars) for s in sections)

    if args.dry_run or args.verbose:
        voice_desc = ", ".join(f"{n}={v}" for n, v in speakers.items()) if speakers else default_voice
        print(f"default voice: {voice_desc}   language: {language or 'auto'}   model: {args.model}",
              file=sys.stderr)
        print(f"director note: {'on' if director_note else 'off'}   pauses: "
              f"{'soft' if args.soft_pauses else 'silence'}", file=sys.stderr)
        print(f"input        : {len(text)} chars, {len(sections)} section(s), {total} request(s)",
              file=sys.stderr)
        print(f"output       : {out_path} ({container})", file=sys.stderr)
    if args.dry_run:
        _dry_run_report(sections, args.chunk_chars, director_note, speakers, language, args.seed)
        return 0

    api_key = args.api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        print("error: no API key. Set GEMINI_API_KEY in the repo-root .env, export it, "
              "or pass --api-key. Get one at https://aistudio.google.com/apikey", file=sys.stderr)
        return 2

    client = genai.Client(api_key=api_key)
    started = time.time()
    try:
        pcm, fmt = synthesize_sections(
            client, sections, speakers=speakers, language=language, seed=args.seed,
            director_note=director_note, chunk_chars=args.chunk_chars, gap_ms=args.gap_ms,
            retries=max(1, args.retries), trim=not args.keep_silence, verbose=args.verbose,
            out_name=out_path.name,
        )
        audio_utils.write_audio(pcm, fmt, out_path, container)
    except (RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    seconds = audio_utils.duration_seconds(pcm, fmt)
    print(f"{out_path}  ({seconds:.1f}s audio, {fmt.rate} Hz, {len(sections)} section(s), "
          f"{total} request(s), generated in {time.time() - started:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
