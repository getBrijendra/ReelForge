"""Compose a lyric-free, deterministic soundtrack from a project's script.

This is deliberately *not* an AI music generator. It uses musical rules
(mood keywords, harmony, pacing, and simple synthesis) to create an original
WAV whose duration follows the narration when narration is available.

Examples
--------
    python make_background_music.py project-day20
    python make_background_music.py project-day20 --mix
    python make_background_music.py project-day20 --reuse-music   # mix the existing background_music.wav
    python make_video.py project-day20 --audio project-day20/narration_with_music.wav

The generated music contains no samples, voices, or lyrics. It is synthesized
from sine waves at render time, so it has no API key or network dependency.
"""

from __future__ import annotations

import argparse
import math
import random
import sys
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

try:
    import common
except ImportError:  # Lets the file run when copied outside this repository.
    common = None


DEFAULT_SAMPLE_RATE = 24_000
DEFAULT_OUTPUT = "background_music.wav"
DEFAULT_NARRATION_NAMES = ("audio_output.wav", "audio.wav", "narration.wav")


@dataclass(frozen=True)
class Section:
    """A time span and the musical feeling selected for a script paragraph."""

    start: float
    end: float
    mood: str
    text: str


# The keyword sets are intentionally small and readable. They give the score
# useful starting points for Hindi and English scripts, while the fall-back is
# a calm, reflective accompaniment.
MOOD_KEYWORDS = {
    "weight": (
        "rocket", "launch", "space", "struggle", "credit", "unseen", "alone",
        "रॉकेट", "अंतरिक्ष", "मेहनत", "रात", "क्रेडिट", "श्रेय", "तारीफ",
    ),
    "growth": (
        "garden", "flower", "seed", "rain", "sun", "grow", "nature",
        "बगीचा", "फूल", "बीज", "बारिश", "सूरज", "हरा", "पानी", "मिट्टी",
    ),
    "release": (
        "peace", "calm", "accept", "letting go", "truth", "rest",
        "सुकून", "शांति", "याद रखना", "ईमानदारी", "छोड़ना", "सच",
    ),
}

# Each chord is a MIDI-note voicing. The palettes move from D minor's quiet
# tension, through a warmer garden-like F major, into an open D-add9 landing.
CHORDS = {
    "weight": (
        (50, 57, 62, 65),  # D minor add 9
        (46, 53, 57, 62),  # B-flat major add 9
        (48, 55, 60, 62),  # C suspended 2
        (50, 57, 62, 65),
    ),
    "growth": (
        (53, 57, 60, 65),  # F major add 9
        (48, 55, 60, 62),  # C suspended 2
        (50, 57, 62, 65),  # D minor add 9
        (46, 53, 58, 62),  # B-flat major add 9
    ),
    "release": (
        (50, 57, 62, 64),  # D major add 9, no third in the bass
        (43, 50, 57, 62),  # G suspended 2
        (48, 55, 60, 64),  # C major add 9
        (50, 57, 62, 64),
    ),
    "reflective": (
        (50, 57, 62, 65),
        (48, 55, 60, 62),
        (46, 53, 57, 62),
        (50, 57, 62, 65),
    ),
    "excited": (
        (50, 54, 57, 62),  # D major
        (45, 52, 57, 61),  # A major
        (47, 54, 59, 62),  # B minor
        (43, 50, 55, 59),  # G major
    ),
    "inspiring": (
        (43, 50, 55, 59),  # G major
        (50, 54, 57, 62),  # D major
        (52, 59, 64, 67),  # E minor
        (48, 55, 60, 64),  # C major
    ),
    "tense": (
        (50, 57, 62, 65),  # D minor
        (48, 55, 60, 63),  # C minor colour
        (46, 53, 58, 61),  # B-flat minor colour
        (45, 52, 57, 61),  # A major pull back to D minor
    ),
    "peaceful": (
        (50, 57, 62, 64),  # D add 9
        (43, 50, 57, 62),  # G suspended 2
        (48, 55, 60, 64),  # C major add 9
        (50, 57, 62, 64),
    ),
}

PUBLIC_MOODS = ("auto", "excited", "inspiring", "tense", "peaceful", "reflective")
INSTRUMENTS = ("bass", "pad", "kick", "snare", "hi-hat", "guitar", "flute", "chime", "pluck")
DRUM_INSTRUMENTS = frozenset(("kick", "snare", "hi-hat"))
ENERGETIC_INSTRUMENTS = frozenset((
    "bass", "pad", "kick", "snare", "hi-hat", "guitar", "flute", "chime",
))
CALM_INSTRUMENTS = frozenset(("bass", "pad", "pluck", "flute", "chime"))


def midi_hz(note: int) -> float:
    return 440.0 * (2.0 ** ((note - 69) / 12.0))


def smoothstep(value: float) -> float:
    """A zero-to-one curve with no abrupt edge, useful for note envelopes."""
    value = max(0.0, min(1.0, value))
    return value * value * (3.0 - 2.0 * value)


def find_narration(project: Path, specified: str | None) -> Path | None:
    if specified:
        path = Path(specified).resolve()
        if not path.is_file():
            raise SystemExit(f"Narration file does not exist: {path}")
        return path
    for name in DEFAULT_NARRATION_NAMES:
        candidate = project / name
        if candidate.is_file():
            return candidate
    return None


def narration_duration(path: Path) -> tuple[float, int]:
    """Return duration and sample rate of a standard PCM WAV narration file."""
    try:
        with wave.open(str(path), "rb") as source:
            if source.getcomptype() != "NONE":
                raise wave.Error("compressed WAV is not supported")
            return source.getnframes() / source.getframerate(), source.getframerate()
    except wave.Error as exc:
        raise SystemExit(
            f"{path} must be an uncompressed WAV for duration matching: {exc}"
        ) from exc


def estimate_duration(script: str) -> float:
    """Use the repository's measured Hindi rate when narration is not present."""
    spoken = "".join(character for character in script if not character.isspace())
    has_devanagari = any("\u0900" <= character <= "\u097f" for character in spoken)
    rate = 8.9 if has_devanagari else 15.0
    return max(12.0, len(spoken) / rate)


def choose_mood(text: str) -> str:
    lowered = text.casefold()
    scores = {
        mood: sum(keyword.casefold() in lowered for keyword in keywords)
        for mood, keywords in MOOD_KEYWORDS.items()
    }
    best = max(scores, key=scores.get)
    return best if scores[best] else "reflective"


def parse_instruments(value: str | None, energy: str) -> frozenset[str]:
    """Parse comma-separated instruments; ``drums`` expands to the full kit."""
    if not value or value.casefold() == "auto":
        return CALM_INSTRUMENTS if energy == "calm" else ENERGETIC_INSTRUMENTS
    requested = {item.strip().casefold() for item in value.split(",") if item.strip()}
    if "all" in requested:
        return frozenset(INSTRUMENTS)
    if "drums" in requested:
        requested.remove("drums")
        requested.update(DRUM_INSTRUMENTS)
    requested = {"hi-hat" if item in {"hihat", "hat"} else item for item in requested}
    unknown = sorted(requested.difference(INSTRUMENTS))
    if unknown:
        available = ", ".join(INSTRUMENTS)
        raise SystemExit(f"Unknown instrument(s): {', '.join(unknown)}. Available: {available}")
    if not requested:
        raise SystemExit("--instruments must select at least one instrument.")
    return frozenset(requested)


def parse_emotion_arc(value: str | None) -> tuple[str, ...]:
    """Parse moods which will be spread in order across script paragraphs."""
    if not value:
        return ()
    moods = tuple(item.strip().casefold() for item in value.split(",") if item.strip())
    allowed = set(PUBLIC_MOODS).difference({"auto"})
    unknown = sorted(set(moods).difference(allowed))
    if unknown:
        raise SystemExit(
            f"Unknown emotion(s): {', '.join(unknown)}. Available: {', '.join(sorted(allowed))}"
        )
    if not moods:
        raise SystemExit("--emotion-arc must contain at least one mood.")
    return moods


def make_sections(
    script: str,
    duration: float,
    mood: str = "auto",
    emotion_arc: tuple[str, ...] = (),
) -> list[Section]:
    """Place one musical arc per paragraph, weighted by spoken content."""
    paragraphs = [part.strip() for part in script.split("\n\n") if part.strip()]
    if not paragraphs:
        paragraphs = [""]

    # A short sign-off receives a small tail rather than a full movement.
    weights = [max(0.7, len("".join(part.split())) / 30.0) for part in paragraphs]
    total_weight = sum(weights)
    cursor = 0.0
    sections: list[Section] = []
    for index, (paragraph, weight) in enumerate(zip(paragraphs, weights)):
        end = duration if index == len(paragraphs) - 1 else cursor + duration * weight / total_weight
        if emotion_arc:
            arc_index = round(index * (len(emotion_arc) - 1) / max(1, len(paragraphs) - 1))
            section_mood = emotion_arc[arc_index]
        else:
            section_mood = choose_mood(paragraph) if mood == "auto" else mood
        sections.append(Section(cursor, end, section_mood, paragraph))
        cursor = end
    return sections


def section_at(sections: list[Section], point: float) -> Section:
    for section in sections:
        if section.start <= point < section.end:
            return section
    return sections[-1]


class ScoreRenderer:
    """A tiny stereo synthesizer built only from deterministic oscillators."""

    def __init__(self, duration: float, sample_rate: int, seed: int):
        self.duration = duration
        self.sample_rate = sample_rate
        self.frames = max(1, round(duration * sample_rate))
        self.left = array("f", [0.0]) * self.frames
        self.right = array("f", [0.0]) * self.frames
        self.random = random.Random(seed)

    def add_note(
        self,
        start: float,
        duration: float,
        midi: int,
        gain: float,
        voice: str,
        pan: float = 0.0,
    ) -> None:
        """Add one soft synth voice. ``pan`` is -1 (left) through +1 (right)."""
        start_frame = max(0, round(start * self.sample_rate))
        stop_frame = min(self.frames, round((start + duration) * self.sample_rate))
        if stop_frame <= start_frame or gain <= 0:
            return

        frequency = midi_hz(midi)
        omega = math.tau * frequency / self.sample_rate
        pan = max(-1.0, min(1.0, pan))
        left_gain = math.cos((pan + 1.0) * math.pi / 4.0)
        right_gain = math.sin((pan + 1.0) * math.pi / 4.0)
        note_frames = stop_frame - start_frame
        attack = max(1, round(min(0.18, duration * 0.18) * self.sample_rate))
        release = max(1, round(min(0.45, duration * 0.28) * self.sample_rate))

        for offset in range(note_frames):
            phase = omega * offset
            if voice == "pad":
                in_level = smoothstep(offset / attack)
                out_level = smoothstep((note_frames - offset) / release)
                envelope = in_level * out_level
                sample = math.sin(phase) + 0.15 * math.sin(phase * 2.0)
            elif voice == "flute":
                in_level = smoothstep(offset / attack)
                out_level = smoothstep((note_frames - offset) / release)
                envelope = in_level * out_level
                sample = (math.sin(phase) + 0.12 * math.sin(phase * 2.0)
                          + 0.04 * math.sin(phase * 3.0))
            elif voice == "kick":
                position = offset / note_frames
                envelope = math.exp(-7.0 * position)
                # A falling pitch gives the synthesized kick its physical thump.
                sample = math.sin(phase * (1.9 - 0.85 * position))
                sample += 0.14 * math.sin(phase * 2.0) * math.exp(-18.0 * position)
            elif voice == "snare":
                position = offset / note_frames
                envelope = math.exp(-9.0 * position)
                noise = self.random.uniform(-1.0, 1.0)
                sample = noise * 0.86 + math.sin(phase) * 0.14
            elif voice == "hat":
                position = offset / note_frames
                envelope = math.exp(-17.0 * position)
                noise = self.random.uniform(-1.0, 1.0)
                sample = noise - math.sin(phase * 6.7) * 0.18
            elif voice == "guitar":
                position = offset / note_frames
                envelope = (1.0 - math.exp(-offset / max(1, self.sample_rate // 130)))
                envelope *= math.exp(-2.8 * position)
                sample = (math.sin(phase) + 0.34 * math.sin(phase * 2.0)
                          + 0.12 * math.sin(phase * 3.0))
            else:
                # Plucks, pulses, and chimes decay naturally. Their bright
                # overtones distinguish them without needing any samples.
                position = offset / note_frames
                envelope = (1.0 - math.exp(-offset / max(1, self.sample_rate // 90)))
                decay = 3.2 if voice == "pluck" else (4.7 if voice == "pulse" else 2.1)
                envelope *= math.exp(-decay * position)
                harmonic = 0.26 if voice == "pluck" else 0.46
                sample = math.sin(phase) + harmonic * math.sin(phase * 2.0)
                if voice == "chime":
                    sample += 0.18 * math.sin(phase * 3.76)

            value = gain * envelope * sample
            frame = start_frame + offset
            self.left[frame] += value * left_gain
            self.right[frame] += value * right_gain

    def add_guitar_chord(self, start: float, duration: float, chord: tuple[int, ...], gain: float) -> None:
        """Strum a compact guitar voicing from low string to high string."""
        for string, note in enumerate(chord):
            pan = (-0.20, -0.06, 0.08, 0.22)[string]
            self.add_note(start + string * 0.014, duration, note + 12, gain, "guitar", pan)

    def add_drums(
        self,
        start: float,
        bar_seconds: float,
        gain: float,
        instruments: frozenset[str],
        intensity: float,
    ) -> None:
        """Program only the selected drum voices, without sampled drums."""
        beat = bar_seconds / 4.0
        if "kick" in instruments:
            kick_beats = (0, 2, 3.5) if intensity >= 0.8 else (0, 2)
            for beat_index in kick_beats:
                self.add_note(start + beat * beat_index, beat * 0.72, 36, gain, "kick", -0.03)
        if "snare" in instruments:
            for beat_index in (1, 3):
                self.add_note(start + beat * beat_index, beat * 0.43, 50, gain * 0.52, "snare", 0.03)
        if "hi-hat" in instruments:
            hat_steps = range(8) if intensity >= 0.45 else range(0, 8, 2)
            for eighth in hat_steps:
                hat_gain = gain * (0.23 if eighth % 2 else 0.17)
                self.add_note(start + beat * eighth / 2.0, beat * 0.25, 78, hat_gain, "hat", 0.18)

    def render_score(
        self,
        sections: list[Section],
        bpm: float,
        intensity: float,
        instruments: frozenset[str],
    ) -> None:
        """Lay down the selected emotion, tempo, intensity, and instruments."""
        # Dividing the fixed track duration into whole bars
        # leaves a clean final chord exactly at the final spoken word.
        bars = max(4, round(self.duration / (4.0 * 60.0 / bpm)))
        bar_seconds = self.duration / bars
        level = 0.55 + intensity * 0.65

        # A low, quiet D/A drone connects the story even as the chords change.
        if "bass" in instruments:
            for section in sections:
                root = max(36, CHORDS[section.mood][0][0] - 12)
                length = section.end - section.start
                self.add_note(section.start, length, root, 0.020 * level, "pad", -0.18)
                self.add_note(section.start, length, root + 7, 0.014 * level, "pad", 0.18)

        last_mood: str | None = None
        phrase_index = 0
        for bar in range(bars):
            start = bar * bar_seconds
            middle = start + bar_seconds / 2.0
            section = section_at(sections, middle)
            mood = section.mood
            if mood != last_mood:
                phrase_index = 0
                last_mood = mood
            chord = CHORDS[mood][phrase_index % len(CHORDS[mood])]
            phrase_index += 1

            if "pad" in instruments:
                pad_gain = {
                    "weight": 0.029, "growth": 0.034, "release": 0.031,
                    "reflective": 0.028, "excited": 0.030, "inspiring": 0.032,
                    "tense": 0.027, "peaceful": 0.030,
                }[mood] * level
                if instruments.intersection(DRUM_INSTRUMENTS | {"guitar"}):
                    pad_gain *= 0.72
                for note_index, note in enumerate(chord[1:]):
                    pan = (-0.42, 0.0, 0.42)[note_index]
                    self.add_note(start, bar_seconds * 1.04, note, pad_gain, "pad", pan)

            if instruments.intersection(DRUM_INSTRUMENTS):
                drum_gain = (0.055 + intensity * 0.060)
                self.add_drums(start, bar_seconds, drum_gain, instruments, intensity)

            if "guitar" in instruments:
                guitar_gain = (0.010 + intensity * 0.012)
                self.add_guitar_chord(start + bar_seconds * 0.10, bar_seconds * 0.78,
                                      chord, guitar_gain)
                if intensity >= 0.35:
                    self.add_guitar_chord(start + bar_seconds * 0.60, bar_seconds * 0.60,
                                          chord, guitar_gain * 0.78)

            if "pluck" in instruments:
                pattern = (1, 2, 3, 2) if mood == "growth" else (1, 3, 2)
                steps = len(pattern)
                for step, chord_index in enumerate(pattern):
                    when = start + bar_seconds * (0.10 + 0.76 * step / steps)
                    note = chord[chord_index] + (12 if step == steps - 1 and mood == "release" else 0)
                    pan = -0.25 if step % 2 == 0 else 0.25
                    self.add_note(when, bar_seconds * 0.48, note, 0.026 * level, "pluck", pan)

            # Bright moods get the complete lead line. Darker moods use it
            # sparsely so narration can retain its tension.
            melodic_bar = mood not in {"weight", "tense"} or bar % 2 == 0
            if "flute" in instruments and melodic_bar:
                melody_choices = (chord[2] + 12, chord[3] + 12, chord[2] + 12, chord[1] + 12)
                melody = melody_choices[bar % len(melody_choices)]
                offset = bar_seconds * (0.34 if mood in {"growth", "reflective"} else 0.20)
                self.add_note(start + offset, bar_seconds * 0.52, melody,
                              0.015 * level, "flute", 0.12)
            if "chime" in instruments and mood not in {"weight", "tense"} and bar % 2 == 0:
                shimmer_note = chord[3] + self.random.choice((12, 19))
                shimmer_pan = self.random.uniform(-0.32, -0.12)
                self.add_note(start + bar_seconds * 0.72, bar_seconds * 0.34,
                              shimmer_note, 0.009 * level, "chime", shimmer_pan)

        # Land on the final chord without a hard ending under the sign-off.
        final_start = max(0.0, self.duration - min(4.2, self.duration * 0.12))
        final_chord = CHORDS[sections[-1].mood][-1]
        if "pad" in instruments:
            for note, pan in zip(final_chord, (-0.36, -0.10, 0.12, 0.36)):
                self.add_note(final_start, self.duration - final_start,
                              note, 0.018 * level, "pad", pan)
        elif "guitar" in instruments:
            self.add_guitar_chord(final_start, self.duration - final_start,
                                  final_chord, 0.018 * level)

    def normalized(self, peak: float = 0.72) -> tuple[array, array]:
        """Return softly limited, peak-normalized stereo samples."""
        highest = max(max((abs(value) for value in self.left), default=0.0),
                      max((abs(value) for value in self.right), default=0.0))
        scale = peak / highest if highest else 1.0
        left = array("f", (math.tanh(value * scale * 1.15) / math.tanh(1.15)
                            for value in self.left))
        right = array("f", (math.tanh(value * scale * 1.15) / math.tanh(1.15)
                             for value in self.right))
        return left, right


def write_stereo_wav(path: Path, left: array, right: array, sample_rate: int) -> None:
    """Write float arrays as standard 16-bit PCM stereo WAV in bounded chunks."""
    if len(left) != len(right):
        raise ValueError("Stereo channels have different frame counts")
    with wave.open(str(path), "wb") as destination:
        destination.setnchannels(2)
        destination.setsampwidth(2)
        destination.setframerate(sample_rate)
        chunk_size = 24_000
        for start in range(0, len(left), chunk_size):
            samples = array("h")
            for l_value, r_value in zip(left[start:start + chunk_size], right[start:start + chunk_size]):
                samples.append(round(max(-1.0, min(1.0, l_value)) * 32767))
                samples.append(round(max(-1.0, min(1.0, r_value)) * 32767))
            if sys.byteorder != "little":
                samples.byteswap()
            destination.writeframesraw(samples.tobytes())


def read_pcm_channels(path: Path, what: str) -> tuple[list[array], int]:
    """Read a 16-bit PCM WAV into one float array per channel (-1..1)."""
    with wave.open(str(path), "rb") as source:
        if source.getcomptype() != "NONE" or source.getsampwidth() != 2:
            raise SystemExit(f"--mix currently needs a 16-bit PCM WAV {what} file.")
        source_rate = source.getframerate()
        channel_count = source.getnchannels()
        raw = array("h")
        raw.frombytes(source.readframes(source.getnframes()))
        if sys.byteorder != "little":
            raw.byteswap()
    channels = [array("f") for _ in range(channel_count)]
    for start in range(0, len(raw), channel_count):
        for index, channel in enumerate(channels):
            channel.append(raw[start + index] / 32768.0)
    return channels, source_rate


def resample(samples: array, source_rate: int, target_rate: int) -> array:
    """Linear resampling; good enough for narration/music duration matching."""
    if source_rate == target_rate or not samples:
        return samples
    frames = max(1, round(len(samples) * target_rate / source_rate))
    converted = array("f")
    for output_frame in range(frames):
        source_position = output_frame * source_rate / target_rate
        left_index = min(int(source_position), len(samples) - 1)
        right_index = min(left_index + 1, len(samples) - 1)
        fraction = source_position - left_index
        converted.append(samples[left_index] * (1.0 - fraction) + samples[right_index] * fraction)
    return converted


def read_mono_pcm(path: Path, target_rate: int) -> array:
    """Read PCM WAV and down-mix/resample it for the optional final mix."""
    channels, source_rate = read_pcm_channels(path, "narration")
    mono = array("f")
    for frame in range(len(channels[0])):
        mono.append(sum(channel[frame] for channel in channels) / len(channels))
    return resample(mono, source_rate, target_rate)


def read_stereo_pcm(path: Path, target_rate: int) -> tuple[array, array]:
    """Read an existing music WAV as a stereo pair, resampled to target_rate."""
    channels, source_rate = read_pcm_channels(path, "music")
    left = resample(channels[0], source_rate, target_rate)
    right = resample(channels[1] if len(channels) > 1 else channels[0], source_rate, target_rate)
    return left, right


def trim_to_length(samples: array, frames: int, sample_rate: int, fade_seconds: float = 1.5) -> array:
    """Cut a track to `frames`, fading the last `fade_seconds` out so it ends cleanly."""
    if len(samples) <= frames:
        return samples
    trimmed = array("f", samples[:frames])
    fade = min(frames, int(fade_seconds * sample_rate))
    for offset in range(fade):
        index = frames - fade + offset
        trimmed[index] *= 1.0 - offset / fade
    return trimmed


DEFAULT_MUSIC_VOLUME = 0.35   # music gain in speech gaps (0..1 of the normalized track)
DEFAULT_DUCK_DB = 6.0         # how far the music drops under speech, in dB


def soft_clip(value: float, knee: float = 0.9) -> float:
    """Keep |value| <= 1 with a smooth knee instead of a hard clip."""
    magnitude = abs(value)
    if magnitude <= knee:
        return value
    limited = knee + (1.0 - knee) * math.tanh((magnitude - knee) / (1.0 - knee))
    return limited if value > 0 else -limited


def mix_narration(
    narration: Path, music_left: array, music_right: array, sample_rate: int, output: Path,
    volume: float = DEFAULT_MUSIC_VOLUME, duck_db: float = DEFAULT_DUCK_DB,
) -> None:
    """Write a narration-led file with voice-aware music ducking.

    `volume` is the music gain while nobody speaks; under speech the music is
    lowered by `duck_db` dB. The gain change is smoothed (fast attack, slow
    release) so the music sits steadily under the voice instead of pumping
    between words.
    """
    voice = read_mono_pcm(narration, sample_rate)
    frames = max(len(voice), len(music_left))
    mixed_left = array("f", [0.0]) * frames
    mixed_right = array("f", [0.0]) * frames
    volume = max(0.0, min(1.0, volume))
    ducked = volume * (10.0 ** (-max(0.0, duck_db) / 20.0))
    block = max(1, sample_rate // 20)  # 50 ms: reacts to speech, not syllables.
    # One-pole smoothing: ~40 ms to duck, ~350 ms to come back up.
    attack = 1.0 - math.exp(-1.0 / (0.040 * sample_rate))
    release = 1.0 - math.exp(-1.0 / (0.350 * sample_rate))
    music_gain = volume
    for start in range(0, frames, block):
        end = min(frames, start + block)
        level = math.sqrt(sum(value * value for value in voice[start:end]) / max(1, end - start))
        target = ducked if level > 0.025 else volume
        coeff = attack if target < music_gain else release
        for frame in range(start, end):
            music_gain += (target - music_gain) * coeff
            spoken = voice[frame] if frame < len(voice) else 0.0
            left = music_left[frame] if frame < len(music_left) else 0.0
            right = music_right[frame] if frame < len(music_right) else 0.0
            mixed_left[frame] = soft_clip(spoken * 0.96 + left * music_gain)
            mixed_right[frame] = soft_clip(spoken * 0.96 + right * music_gain)
    write_stereo_wav(output, mixed_left, mixed_right, sample_rate)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", help="Project folder containing script.txt.")
    parser.add_argument("--script", help="Default: <project>/script.txt.")
    parser.add_argument("--narration", help="WAV whose duration the music follows.")
    parser.add_argument("--out", help=f"Default: <project>/{DEFAULT_OUTPUT}.")
    parser.add_argument("--duration", type=float, help="Override duration in seconds.")
    parser.add_argument("--sample-rate", type=int, help="Default: narration rate, else 24000.")
    parser.add_argument("--seed", type=int, default=20, help="Repeatable variation seed. Default: 20.")
    parser.add_argument(
        "--energy", choices=("energetic", "calm"), default="energetic",
        help="Preset for intensity, tempo, and auto instruments. Default: energetic.",
    )
    parser.add_argument(
        "--mood", choices=PUBLIC_MOODS, default="auto",
        help="Overall emotion, or auto to analyse each script paragraph. Default: auto.",
    )
    parser.add_argument(
        "--emotion-arc", metavar="MOOD,...",
        help="Ordered moods spread across the script, e.g. tense,inspiring,peaceful.",
    )
    parser.add_argument(
        "--intensity", type=float, metavar="0..1",
        help="Arrangement strength. Default: 0.85 energetic, 0.35 calm.",
    )
    parser.add_argument(
        "--tempo", type=float, metavar="BPM",
        help="Tempo from 40 to 180 BPM. Default: 110 energetic, 72 calm.",
    )
    parser.add_argument(
        "--instruments", metavar="NAME,...", default="auto",
        help="Comma-separated bass,pad,drums,guitar,flute,chime,pluck; "
             "drums expands to kick,snare,hi-hat. Default: auto.",
    )
    parser.add_argument(
        "--reuse-music", action="store_true",
        help="Skip composing: mix the existing music WAV (--out, default "
             f"<project>/{DEFAULT_OUTPUT}) under the narration. Implies --mix.",
    )
    parser.add_argument(
        "--mix", action="store_true",
        help="Also write narration_with_music.wav with the music kept below speech.",
    )
    parser.add_argument(
        "--music-volume", type=float, metavar="0..1", default=DEFAULT_MUSIC_VOLUME,
        help=f"Music level in speech gaps for --mix/--reuse-music (default {DEFAULT_MUSIC_VOLUME}).",
    )
    parser.add_argument(
        "--duck", type=float, metavar="DB", default=DEFAULT_DUCK_DB,
        help=f"How many dB the music drops under speech in the mix (default {DEFAULT_DUCK_DB:g}).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    if common:
        common.prepare_console()
    args = build_parser().parse_args(argv)
    project = Path(args.project).resolve()
    if not project.is_dir():
        raise SystemExit(f"Project folder does not exist: {project}")
    script_path = Path(args.script).resolve() if args.script else project / "script.txt"
    if not script_path.is_file():
        raise SystemExit(f"Script file does not exist: {script_path}")
    script = script_path.read_text(encoding="utf-8-sig")
    narration = find_narration(project, args.narration)
    output = Path(args.out).resolve() if args.out else project / DEFAULT_OUTPUT

    if args.reuse_music:
        # Reuse a previously composed (or hand-supplied) music track and only
        # redo the narration-led mix, e.g. after the narration was regenerated.
        if not output.is_file():
            raise SystemExit(f"--reuse-music: music file does not exist: {output}")
        if not narration:
            raise SystemExit("--reuse-music needs a 16-bit PCM WAV narration file.")
        narration_seconds, narration_rate = narration_duration(narration)
        sample_rate = args.sample_rate or narration_rate
        left, right = read_stereo_pcm(output, sample_rate)
        # The mix must end with the speech: cut a longer music track to the
        # narration length (with a fade-out) instead of letting it play on.
        narration_frames = round(narration_seconds * sample_rate)
        left = trim_to_length(left, narration_frames, sample_rate)
        right = trim_to_length(right, narration_frames, sample_rate)
        mixed_output = project / "narration_with_music.wav"
        mix_narration(narration, left, right, sample_rate, mixed_output,
                      volume=args.music_volume, duck_db=args.duck)
        print(f"narration   {narration}")
        print(f"music       {output} (reused, trimmed to {len(left) / sample_rate:.2f}s at {sample_rate} Hz)")
        print(f"soundtrack  {mixed_output} (voice-led mix)")
        return 0

    narration_seconds = None
    narration_rate = None
    if narration:
        narration_seconds, narration_rate = narration_duration(narration)
    duration = args.duration or narration_seconds or estimate_duration(script)
    if duration <= 0:
        raise SystemExit("--duration must be greater than zero.")
    sample_rate = args.sample_rate or narration_rate or DEFAULT_SAMPLE_RATE
    if sample_rate < 8_000:
        raise SystemExit("--sample-rate must be at least 8000 Hz.")

    intensity = args.intensity if args.intensity is not None else (0.35 if args.energy == "calm" else 0.85)
    if not 0.0 <= intensity <= 1.0:
        raise SystemExit("--intensity must be between 0 and 1.")
    tempo = args.tempo if args.tempo is not None else (72.0 if args.energy == "calm" else 110.0)
    if not 40.0 <= tempo <= 180.0:
        raise SystemExit("--tempo must be between 40 and 180 BPM.")
    instruments = parse_instruments(args.instruments, args.energy)
    emotion_arc = parse_emotion_arc(args.emotion_arc)
    sections = make_sections(script, duration, args.mood, emotion_arc)
    renderer = ScoreRenderer(duration, sample_rate, args.seed)
    renderer.render_score(sections, tempo, intensity, instruments)
    left, right = renderer.normalized()
    write_stereo_wav(output, left, right, sample_rate)

    print(f"script       {script_path}")
    print(f"narration   {narration if narration else 'not found; estimated from script'}")
    print(f"moods       {', '.join(section.mood for section in sections)}")
    print(f"arrangement {tempo:g} BPM, intensity {intensity:.2f}")
    print(f"instruments {', '.join(sorted(instruments))}")
    print(f"music       {output} ({len(left) / sample_rate:.2f}s, {sample_rate} Hz stereo)")
    if args.mix:
        if not narration:
            raise SystemExit("--mix needs a 16-bit PCM WAV narration file.")
        mixed_output = project / "narration_with_music.wav"
        mix_narration(narration, left, right, sample_rate, mixed_output,
                      volume=args.music_volume, duck_db=args.duck)
        print(f"soundtrack  {mixed_output} (voice-led mix)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
