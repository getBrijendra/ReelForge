"""Sound effects: a self-building sample library, a cue renderer and a mixer.

    python sfx.py --preview sfx_preview.wav    # every kind back to back
    python sfx.py --build-library              # synthesize whatever is missing
    python sfx.py --build-library --rebuild    # regenerate the synth_* files

The library lives in sfx/<kind>/. A kind whose folder holds a file of your own
(anything not named synth_*) plays only your files; a kind with nothing in it
is synthesized once, saved as synth_01..04.wav, and loaded from disk after
that - so every project draws from the same sounds, and a downloaded whoosh
dropped into sfx/whoosh/ replaces the synthetic ones without deleting them.
sfx/library.json records where each file came from.

A cue is {"at": seconds, "kind": ..., "gain": ..., "align": "start"|"peak",
"seconds": bed length (ambient only), "source": ...}. "peak" lands the loudest
moment of the sound on `at` - a whoosh should crest on the cut, not start there.

Like make_background_music.py this needs no API key and no network; the synth
recipes are numpy, and ffmpeg (from the imageio-ffmpeg wheel) decodes whatever
format a library file happens to be in.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DEFAULT_DIR = HERE / "sfx"
MANIFEST_NAME = "library.json"
RATE = 48_000
SYNTH_PREFIX = "synth_"
SYNTH_VERSION = 1
VARIANTS = 4
BED_VARIANTS = 2
# Synth files are stored at half rate: nothing they hold is above 12 kHz, and
# it halves what the committed library weighs. decode() brings them back up.
STORE_RATE = 24_000
AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".flac", ".m4a"}

# Level of each kind after peak normalisation, before the run's --sfx-gain.
# Short transients can peak high because they are over before they mask a
# word; a bed is noise with a peak four times its RMS, and sits far below.
BASE_GAIN = {
    "whoosh": 0.50, "swish": 0.40, "pop": 0.45, "click": 0.30, "impact": 0.55,
    "shimmer": 0.30, "sparkle": 0.28, "riser": 0.40,
    "ambient_rain": 0.16, "ambient_wind": 0.16, "ambient_room": 0.10,
    "ambient_sparkle": 0.14,
    # Things in the picture, rather than punctuation: a beat on a door, a
    # clock, a heart or a laptop sounds like it (see OBJECT_SOUNDS), and a
    # storm's lightning brings its thunder.
    "thunder": 0.60, "door": 0.50, "tick": 0.35, "heartbeat": 0.55, "typing": 0.30,
    "ambient_storm": 0.18,
}
# mix() pins the loudest kind at full gain (an impact on a beat) level with
# the narration's speech peaks; every other cue sits below it by its own
# gains. Effects are short and, with TTS narration, almost always land on top
# of a word, so anything much quieter than the voice is simply not heard.
SFX_HEADROOM_DB = 0.0
# ...but no one-shot further than this below that loudest level: the gentlest
# transition shimmer still has to be audible over continuous speech. Ambient
# beds are exempt; they are meant to sit underneath.
ONE_SHOT_FLOOR_DB = -10.0
KINDS = tuple(BASE_GAIN)
AMBIENT_KINDS = tuple(kind for kind in KINDS if kind.startswith("ambient_"))
# When two cues crowd each other, the higher one survives.
PRIORITY = {"transition": 4, "beat": 3, "overlay": 3, "cutaway": 4, "entrance": 2,
            "title": 1}

# --- what the video vocabulary sounds like ----------------------------------

_SOFT_TRANSITIONS = {"fade", "fadefast", "fadeslow", "dissolve", "blurdissolve",
                     "fadegrays", "distance", "hblur"}
_SWISH_MARKERS = ("circle", "radial", "zoom", "rect", "squeeze", "horz", "vert",
                  "diag", "pixelize", "morph", "swirl", "ripple", "polkadots")
BEAT_KIND = {
    "pop": ("pop", 1.0), "bounce": ("pop", 0.8), "shake": ("impact", 0.6),
    "quake": ("impact", 0.9), "zoom-punch": ("impact", 0.8), "flash": ("swish", 0.8),
    "wiggle": ("click", 0.8), "nudge": ("click", 0.7), "blink": ("click", 0.6),
    "pulse": ("shimmer", 0.6), "glow": ("shimmer", 0.6), "highlight": ("shimmer", 0.7),
    "spin": ("swish", 0.6), "confetti": ("sparkle", 1.0), "stars": ("sparkle", 1.0),
    "sparks": ("sparkle", 0.9), "coins": ("sparkle", 0.9), "hearts": ("pop", 0.6),
    "bubbles": ("pop", 0.6),
}
AMBIENT_KIND = {"rain": "ambient_rain", "snow": "ambient_wind", "leaves": "ambient_wind",
                "dust": "ambient_wind", "sparkles": "ambient_sparkle",
                "bubbles": "ambient_room", "storm": "ambient_storm"}
# Where a storm's lightning strikes, as fractions of the frame. Keep in step
# with STORM_FLASHES in render/doodle_motion.js: the flash is drawn there and
# its thunder is laid here, so the two must agree on when.
STORM_FLASHES = (0.28, 0.7)

# What a beat on a prop sounds like when the prop makes a sound of its own:
# prop name -> (sound kind, gain, the beat effects that trigger it; None = any).
# A door slams on any beat; a cloud only thunders when it is shaken or flashed,
# and otherwise gets the beat's ordinary sound.
OBJECT_SOUNDS = {
    "door": ("door", 1.0, None),
    "clock": ("tick", 1.0, None),
    "stopwatch": ("tick", 1.0, None),
    "hourglass": ("tick", 0.8, None),
    "heart": ("heartbeat", 1.0, ("pulse", "pop", "bounce", "glow", "shake")),
    "laptop": ("typing", 1.0, None),
    "monitor": ("typing", 0.9, None),
    "code": ("typing", 0.9, None),
    "cloud": ("thunder", 0.9, ("shake", "quake", "flash", "zoom-punch")),
    "rain": ("thunder", 0.9, ("shake", "quake", "flash", "zoom-punch")),
}


def object_kind(name: str | None, effect: str) -> tuple[str, float] | None:
    """The prop's own sound for this beat, or None for the beat's usual one."""
    entry = OBJECT_SOUNDS.get(str(name or ""))
    if not entry:
        return None
    kind, gain, effects = entry
    return (kind, gain) if effects is None or effect in effects else None


def transition_kind(name: str | None) -> tuple[str, float]:
    """The sound a cut makes. None is a hard cut."""
    if not name:
        return "swish", 0.6
    if name in _SOFT_TRANSITIONS:
        return "shimmer", 0.45
    if name in ("fadeblack", "fadewhite"):
        return "swish", 0.7
    if name == "flash":
        return "impact", 0.6
    if name == "glitch":
        return "click", 0.9
    if any(marker in name for marker in _SWISH_MARKERS):
        return "swish", 0.9
    return "whoosh", 1.0


def overlay_kind(anim: str | None) -> tuple[str, float]:
    """The sound a talking-head caption arrives with, by its entrance."""
    anim = str(anim or "")
    if anim == "typewriter":
        return "click", 0.8
    if "pop" in anim or anim in ("rise", "words-rise", "chars-wave"):
        return "pop", 0.8
    if any(word in anim for word in ("wipe", "slide", "mask", "sweep", "tracking")):
        return "swish", 0.7
    return "pop", 0.7


# --- synthesis ---------------------------------------------------------------

def _t(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * RATE)) / RATE


def _svf_bandpass(signal: np.ndarray, centre: np.ndarray, q: float) -> np.ndarray:
    """A Chamberlin state-variable band-pass whose centre can move per sample."""
    coeff = 2.0 * np.sin(np.pi * np.clip(centre, 20.0, RATE / 7) / RATE)
    damp = 1.0 / q
    low = band = 0.0
    out = np.empty_like(signal)
    for index in range(len(signal)):
        high = signal[index] - low - damp * band
        band += coeff[index] * high
        low += coeff[index] * band
        out[index] = band
    return out


def _shaped_noise(rng: np.random.Generator, frames: int, slope: float,
                  low: float = 20.0, high: float = RATE / 2) -> np.ndarray:
    """Noise with a 1/f^slope spectrum, band-limited. Built in the frequency
    domain, so it is periodic: a bed made of it loops without a seam."""
    spectrum = np.fft.rfft(rng.standard_normal(frames))
    freqs = np.fft.rfftfreq(frames, 1.0 / RATE)
    shape = np.where((freqs >= low) & (freqs <= high), 1.0, 0.0)
    shape[1:] /= freqs[1:] ** (slope / 2)
    shape[0] = 0.0
    return np.fft.irfft(spectrum * shape, frames)


def _sweep(t: np.ndarray, start: float, peak: float, end: float, at: float) -> np.ndarray:
    """A log-frequency path start -> peak (at fraction `at`) -> end."""
    pos = t / t[-1]
    rise = np.exp(np.log(start) + (np.log(peak) - np.log(start)) * np.clip(pos / at, 0, 1))
    fall = np.exp(np.log(peak) + (np.log(end) - np.log(peak))
                  * np.clip((pos - at) / (1 - at), 0, 1))
    return np.where(pos < at, rise, fall)


def _swell(t: np.ndarray, at: float, sharp: float = 2.0) -> np.ndarray:
    """An envelope that builds to 1 at fraction `at`, then dies away."""
    pos = t / t[-1]
    return np.where(pos < at, (pos / at) ** sharp,
                    np.exp(-(pos - at) / max(1e-3, (1 - at)) * 4.0))


def _loop(signal: np.ndarray, cross: int) -> np.ndarray:
    """Fold the tail over the head so the clip repeats without a click."""
    body = signal[:-cross].copy()
    ramp = np.linspace(0.0, 1.0, cross)
    body[:cross] = body[:cross] * ramp + signal[-cross:] * (1.0 - ramp)
    return body


def _pings(rng, t, count: int, low: float, high: float, decay: float) -> np.ndarray:
    out = np.zeros_like(t)
    for _ in range(count):
        start = rng.uniform(0, t[-1] * 0.85)
        freq = rng.uniform(low, high)
        local = t - start
        mask = local >= 0
        out[mask] += (np.sin(2 * np.pi * freq * local[mask])
                      * np.exp(-local[mask] / decay) * rng.uniform(0.4, 1.0))
    return out


def synth(kind: str, variant: int) -> np.ndarray:
    """One mono variant of `kind`. Deterministic per (kind, variant)."""
    seed = sum(ord(c) for c in kind) * 101 + variant * 7919 + SYNTH_VERSION
    rng = np.random.default_rng(seed)
    jitter = lambda spread: 1.0 + rng.uniform(-spread, spread)  # noqa: E731

    if kind in ("whoosh", "swish"):
        long = kind == "whoosh"
        t = _t((0.85 if long else 0.42) * jitter(0.15))
        at = rng.uniform(0.5, 0.65)
        lo, hi = (280, 2400) if long else (1200, 5200)
        centre = _sweep(t, lo * jitter(0.2), hi * jitter(0.2), lo * 1.6, at)
        out = _svf_bandpass(rng.standard_normal(len(t)), centre, 1.4 if long else 1.1)
        out *= _swell(t, at, 2.2)
    elif kind == "pop":
        t = _t(0.14)
        base = rng.uniform(520, 1000)
        freq = base * 0.35 + base * 0.65 * np.exp(-t / 0.018)
        out = np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-t / 0.032)
        out[: int(0.002 * RATE)] += rng.standard_normal(int(0.002 * RATE)) * 0.3
    elif kind == "click":
        t = _t(0.035)
        noise = np.diff(rng.standard_normal(len(t) + 1))  # a crude high-pass
        tone = np.sin(2 * np.pi * rng.uniform(1600, 3200) * t)
        out = (noise * 0.6 + tone * 0.5) * np.exp(-t / 0.005)
    elif kind == "impact":
        t = _t(0.9)
        freq = rng.uniform(46, 62) * (1 + 0.8 * np.exp(-t / 0.04))
        body = np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-t / 0.28)
        crack = _shaped_noise(rng, len(t), 1.0, 60, 3000) * np.exp(-t / 0.035)
        crack /= np.max(np.abs(crack)) or 1.0
        out = np.tanh(1.8 * (body + crack * 0.7))
    elif kind in ("shimmer", "sparkle"):
        t = _t(1.2 if kind == "shimmer" else 0.7)
        if kind == "shimmer":
            out = np.zeros_like(t)
            root = rng.choice([1046.5, 1174.7, 1318.5, 1568.0])
            for ratio in (1.0, 1.5, 2.0, 2.5, 3.0):
                onset = rng.uniform(0.0, 0.22)
                local = np.clip(t - onset, 0, None)
                partial = (np.sin(2 * np.pi * root * ratio * (1 + rng.uniform(-0.004, 0.004)) * local)
                           * np.exp(-local / 0.45) * (t >= onset))
                out += partial / ratio
            out *= 1 + 0.25 * np.sin(2 * np.pi * 7 * t)
        else:
            out = _pings(rng, t, int(rng.integers(7, 12)), 2200, 6000, 0.03)
    elif kind == "riser":
        t = _t(1.5 * jitter(0.1))
        centre = np.exp(np.linspace(np.log(220), np.log(4200), len(t)))
        noise = _svf_bandpass(rng.standard_normal(len(t)), centre, 2.0)
        tone = np.sin(2 * np.pi * np.cumsum(centre * 0.25) / RATE) * 0.3
        env = (t / t[-1]) ** 2.5
        env[-int(0.03 * RATE):] *= np.linspace(1, 0, int(0.03 * RATE))
        out = (noise + tone) * env
    elif kind == "thunder":
        # A crack, then a rumble that rolls two or three times as it dies.
        t = _t(3.2 * jitter(0.12))
        crack = _shaped_noise(rng, len(t), 0.7, 80, 7000) * np.exp(-t / 0.07)
        crack /= np.max(np.abs(crack)) or 1.0
        rumble = _shaped_noise(rng, len(t), 2.2, 18, 420)
        rumble /= np.max(np.abs(rumble)) or 1.0
        rolls = np.zeros_like(t)
        for centre in sorted(rng.uniform(0.15, 1.9, int(rng.integers(2, 4)))):
            width = rng.uniform(0.18, 0.45)
            rolls += np.exp(-((t - centre) / width) ** 2) * rng.uniform(0.5, 1.0)
        rolls = np.maximum(rolls, 0.35 * np.exp(-t / 0.9)) * np.exp(-t / 1.6)
        out = np.tanh(1.6 * (crack * 0.55 + rumble * rolls))
    elif kind == "door":
        # A low thud with the latch catching a moment after it.
        t = _t(0.7)
        freq = rng.uniform(70, 95) * (1 + 0.6 * np.exp(-t / 0.025))
        thud = np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-t / 0.09)
        body = _shaped_noise(rng, len(t), 1.8, 40, 900) * np.exp(-t / 0.05)
        body /= np.max(np.abs(body)) or 1.0
        latch = np.zeros_like(t)
        at = int(rng.uniform(0.025, 0.06) * RATE)
        n = int(0.02 * RATE)
        latch[at:at + n] = (np.diff(rng.standard_normal(n + 1))
                            * np.exp(-np.arange(n) / (0.003 * RATE)))
        room = _shaped_noise(rng, len(t), 1.4, 100, 3000) * np.exp(-t / 0.16)
        room /= np.max(np.abs(room)) or 1.0
        out = np.tanh(1.5 * (thud + body * 0.5)) + latch * 0.45 + room * 0.06
    elif kind == "tick":
        # Tick, then tock half a second later: a clock, not a metronome.
        t = _t(1.0)
        out = np.zeros_like(t)
        for onset, pitch in ((0.0, rng.uniform(2600, 3200)), (0.5, rng.uniform(1900, 2300))):
            local = np.clip(t - onset, 0, None)
            gate = t >= onset
            out += gate * (np.sin(2 * np.pi * pitch * local) * np.exp(-local / 0.006)
                           + np.sin(2 * np.pi * pitch * 0.5 * local) * np.exp(-local / 0.012) * 0.5)
        out[: int(0.002 * RATE)] += rng.standard_normal(int(0.002 * RATE)) * 0.2
    elif kind == "heartbeat":
        # Lub-dub: two soft low thumps, the second a touch higher and quieter.
        t = _t(1.0)
        out = np.zeros_like(t)
        gap = rng.uniform(0.24, 0.32)
        for onset, pitch, level in ((0.0, 52, 1.0), (gap, 64, 0.75)):
            local = np.clip(t - onset, 0, None)
            gate = t >= onset
            shape = (local / 0.012) * np.exp(1 - local / 0.012)  # a soft attack
            out += gate * np.sin(2 * np.pi * pitch * jitter(0.08) * local) * shape \
                * np.exp(-local / 0.09) * level
    elif kind == "typing":
        # A short burst of keys at an uneven pace.
        t = _t(1.4 * jitter(0.1))
        out = np.zeros_like(t)
        at = rng.uniform(0.0, 0.05)
        while at < t[-1] - 0.05:
            start = int(at * RATE)
            n = int(0.03 * RATE)
            local = np.arange(n) / RATE
            key = (np.diff(rng.standard_normal(n + 1)) * np.exp(-local / 0.004) * 0.6
                   + np.sin(2 * np.pi * rng.uniform(170, 230) * local) * np.exp(-local / 0.01))
            out[start:start + n] += key[: len(out) - start] * rng.uniform(0.5, 1.0)
            at += rng.uniform(0.06, 0.17) * (2.2 if rng.random() < 0.12 else 1.0)
    elif kind in AMBIENT_KINDS:
        seconds, cross = 8.0, int(0.5 * RATE)
        frames = int(seconds * RATE) + cross
        t = np.arange(frames) / RATE
        if kind == "ambient_rain":
            hiss = _shaped_noise(rng, frames, 0.6, 400, 9000)
            hiss /= np.max(np.abs(hiss))
            drops = np.zeros(frames)
            for start in rng.integers(0, frames - 800, int(38 * seconds)):
                length = int(rng.integers(120, 500))
                drops[start:start + length] += (np.diff(rng.standard_normal(length + 1))
                                                * np.exp(-np.arange(length) / (length / 5))
                                                * rng.uniform(0.2, 1.0))
            out = hiss * 0.6 + drops * 0.25
        elif kind == "ambient_wind":
            lfo = 0.5 + 0.5 * np.sin(2 * np.pi * rng.uniform(0.08, 0.16) * t + rng.uniform(0, 6))
            out = _svf_bandpass(_shaped_noise(rng, frames, 1.0, 60, 4000),
                                250 + 650 * lfo, 1.8)
            out *= 0.35 + 0.65 * lfo
        elif kind == "ambient_room":
            out = _shaped_noise(rng, frames, 1.6, 30, 1500)
        elif kind == "ambient_storm":
            # Heavy rain over a distant rumble that swells and fades.
            hiss = _shaped_noise(rng, frames, 0.5, 300, 10000)
            hiss /= np.max(np.abs(hiss))
            rumble = _shaped_noise(rng, frames, 2.3, 18, 300)
            rumble /= np.max(np.abs(rumble))
            swell = 0.25 + 0.75 * (0.5 + 0.5 * np.sin(2 * np.pi * t / seconds * 2
                                                        + rng.uniform(0, 6))) ** 2
            out = hiss * 0.55 + rumble * swell * 0.7
        else:  # ambient_sparkle
            air = _shaped_noise(rng, frames, 0.3, 3000, 12000)
            air /= np.max(np.abs(air))
            out = air * 0.15 + _pings(rng, t, int(2 * seconds), 2000, 5000, 0.12)
        out = _loop(out, cross)
    else:
        raise ValueError(f"No synth recipe for {kind!r}")

    edge = min(len(out) // 4, int(0.004 * RATE))  # no click at either end
    if edge and kind not in AMBIENT_KINDS:
        out[-edge:] *= np.linspace(1, 0, edge)
    peak = np.max(np.abs(out)) or 1.0
    return (out / peak * 0.95).astype(np.float32)


# --- files ---------------------------------------------------------------------

def ffmpeg_exe() -> str:
    from make_video import ffmpeg_exe as find  # lazy: make_video imports this module
    return find()


def write_wav(path: Path, samples: np.ndarray, rate: int = RATE) -> None:
    """Mono (1-D) or stereo (frames x 2) float -> 16-bit PCM."""
    data = np.clip(samples, -1.0, 1.0)
    channels = 1 if data.ndim == 1 else data.shape[1]
    pcm = np.round(data * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm.tobytes())


def decode(path: Path, channels: int = 1, rate: int = RATE) -> np.ndarray:
    """Any audio file -> float32 at `rate`, (frames,) or (frames, channels)."""
    process = subprocess.run(
        [ffmpeg_exe(), "-v", "error", "-i", str(path), "-ac", str(channels),
         "-ar", str(rate), "-f", "f32le", "-"],
        capture_output=True,
    )
    if process.returncode:
        raise SystemExit(f"Could not decode {path}: "
                         f"{process.stderr.decode(errors='replace')[-400:]}")
    data = np.frombuffer(process.stdout, dtype="<f4").astype(np.float32)
    return data if channels == 1 else data.reshape(-1, channels)


def _downsample(clip: np.ndarray) -> np.ndarray:
    """RATE -> STORE_RATE, band-limited first so nothing aliases."""
    spectrum = np.fft.rfft(clip)
    spectrum[np.fft.rfftfreq(len(clip), 1.0 / RATE) > STORE_RATE * 0.46] = 0
    return np.fft.irfft(spectrum, len(clip))[:: RATE // STORE_RATE]


def peak_offset(clip: np.ndarray) -> float:
    """Seconds from the start of a clip to its loudest 10 ms."""
    window = max(1, RATE // 100)
    usable = len(clip) // window * window
    if not usable:
        return 0.0
    energy = (clip[:usable].reshape(-1, window) ** 2).mean(axis=1)
    return float(np.argmax(energy) * window / RATE)


class Library:
    """sfx/<kind>/ folders, filled by synthesis on first use."""

    def __init__(self, root: Path | None = None, seed: str = "", verbose: bool = False):
        self.root = Path(root) if root else DEFAULT_DIR
        self.seed = seed
        self.verbose = verbose
        self._clips: dict[Path, tuple[np.ndarray, float]] = {}
        self._manifest_path = self.root / MANIFEST_NAME
        try:
            self.manifest = json.loads(self._manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.manifest = {}
        self.manifest.setdefault("files", {})
        self._dirty = False

    def files(self, kind: str) -> list[Path]:
        """Your samples if the folder has any, otherwise the synthetic set -
        built now if it is not on disk yet."""
        if kind not in BASE_GAIN:
            raise SystemExit(f"Unknown sfx kind {kind!r}; one of: {', '.join(KINDS)}")
        found = self.on_disk(kind)
        own = [p for p in found if not p.name.startswith(SYNTH_PREFIX)]
        for path in own:
            self._record(path, kind, None)
        if own:
            return own
        synthetic = [p for p in found if p.name.startswith(SYNTH_PREFIX)]
        return synthetic or self.build(kind)

    def on_disk(self, kind: str) -> list[Path]:
        folder = self.root / kind
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.glob("*") if p.suffix.lower() in AUDIO_EXTENSIONS)

    def build(self, kind: str) -> list[Path]:
        paths = []
        count = BED_VARIANTS if kind in AMBIENT_KINDS else VARIANTS
        for variant in range(1, count + 1):
            path = self.root / kind / f"{SYNTH_PREFIX}{variant:02d}.wav"
            clip = synth(kind, variant)
            write_wav(path, _downsample(clip), STORE_RATE)
            self._record(path, kind, clip, source=f"synth v{SYNTH_VERSION}")
            paths.append(path)
        if self.verbose:
            print(f"    sfx: synthesized {len(paths)} {kind} variants into {self.root / kind}")
        self.save()
        return paths

    def _record(self, path: Path, kind: str, clip: np.ndarray | None,
                source: str | None = None) -> None:
        key = path.relative_to(self.root).as_posix()
        entry = self.manifest["files"].get(key)
        if entry and source is None:
            return  # a user file already listed: keep whatever they wrote into it
        if clip is None:
            clip, _ = self.clip(path)
        self.manifest["files"][key] = {
            "kind": kind,
            "source": source if source is not None else (entry or {}).get("source", ""),
            "license": "self-made" if source else (entry or {}).get("license", ""),
            "seconds": round(len(clip) / RATE, 3),
            "peak_at": round(peak_offset(clip), 3),
        }
        self._dirty = True

    def save(self) -> None:
        files = self.manifest["files"]
        gone = [key for key in files if not (self.root / key).is_file()]
        if not (self._dirty or gone):
            return
        self.manifest["synth_version"] = SYNTH_VERSION
        self.manifest["files"] = dict(sorted(
            (key, entry) for key, entry in files.items() if key not in gone))
        self.root.mkdir(parents=True, exist_ok=True)
        self._manifest_path.write_text(json.dumps(self.manifest, indent=2) + "\n",
                                       encoding="utf-8")
        self._dirty = False

    def clip(self, path: Path) -> tuple[np.ndarray, float]:
        """Decoded, peak-normalised mono clip and its peak offset."""
        if path not in self._clips:
            data = decode(path)
            peak = np.max(np.abs(data)) if len(data) else 0.0
            if peak:
                data = data / peak * 0.95
            self._clips[path] = (data.astype(np.float32), peak_offset(data))
        return self._clips[path]

    def pick(self, kind: str, key: str, wanted: str | None = None) -> Path:
        """A file for `kind`: the one a locked cue list names if it still
        exists, else a seeded choice so re-renders sound the same."""
        options = self.files(kind)
        if wanted:
            for path in options:
                if path.name == wanted:
                    return path
        return random.Random(f"{self.seed}:{key}").choice(options)


# --- cues -> stem -> mix -------------------------------------------------------

def thin(cues: list[dict], min_gap: float = 0.35, per_frame: int = 3) -> list[dict]:
    """Drop cues that would pile on top of each other.

    Beds are always kept. Among the rest a stronger source (a transition over
    an entrance) wins a crowded moment, and no frame gets more than
    `per_frame` in-frame sounds on top of its cut - dense beats read as noise.
    """
    beds = [c for c in cues if c["kind"] in AMBIENT_KINDS]
    hits = sorted((c for c in cues if c["kind"] not in AMBIENT_KINDS),
                  key=lambda c: (-PRIORITY.get(c.get("source", ""), 0), c["at"]))
    kept: list[dict] = []
    per: dict[str, int] = {}
    for cue in hits:
        if any(abs(cue["at"] - other["at"]) < min_gap for other in kept):
            continue
        frame = str(cue.get("frame", ""))
        if cue.get("source") not in ("transition", "cutaway") and frame:
            if per.get(frame, 0) >= per_frame:
                continue
            per[frame] = per.get(frame, 0) + 1
        kept.append(cue)
    return sorted(beds + kept, key=lambda c: c["at"])


# How much a sound is worth keeping when there are too many, by where it came
# from and what it is. A beat's impact or a win's sparkle is a moment; a
# routine title pop is decoration.
IMPORTANCE = {
    ("beat", "impact"): 1.0, ("beat", "sparkle"): 0.95, ("transition", "whoosh"): 0.8,
    ("transition", "impact"): 0.8, ("beat", "pop"): 0.75, ("transition", "swish"): 0.65,
    ("beat", "swish"): 0.6, ("transition", "click"): 0.55, ("title", "pop"): 0.45,
    ("beat", "shimmer"): 0.4, ("beat", "click"): 0.35, ("entrance", "swish"): 0.3,
    # A thing making its own sound is the most concrete sound there is.
    ("beat", "thunder"): 1.0, ("weather", "thunder"): 1.0, ("beat", "door"): 0.95,
    ("beat", "heartbeat"): 0.9, ("beat", "tick"): 0.8, ("beat", "typing"): 0.75,
}
# Sounds that mark a win: a frame holding one may keep a second sound.
WIN_KINDS = {"sparkle"}


def importance(cue: dict) -> float:
    return IMPORTANCE.get((cue.get("source", ""), cue["kind"]), 0.3) * \
        (0.75 + 0.25 * min(1.0, float(cue.get("gain", 1.0))))


def select(cues: list[dict], seconds: float, *, density: float = 4.0,
           min_gap: float = 0.35, per_frame: int = 1, repeat_gap: float = 6.0,
           hook: float = 3.0) -> list[dict]:
    """Keep the sounds that mark a moment, and only as many as a viewer can
    take in: about one every `density` seconds of video.

    thin() only stops sounds landing on top of each other; a deck with a beat
    on every frame and a sound on every cut still gets one every two seconds,
    and that reads as noise. Here, in order of importance:
      - the hook (the first `hook` seconds) and the video's last sound are
        always kept - the open and the payoff are where a sound earns its place
      - a frame gets `per_frame` sounds of its own (two if it holds a win),
        its first beat counting for a little more than the rest
      - the same kind of sound does not come back within `repeat_gap` seconds
      - nothing closer than `min_gap` to a kept sound
      - and the whole video gets at most seconds / density of them.
    Beds (ambient) are kept and do not count; they are not events.
    `density` 0 falls back to thin()."""
    if density <= 0:
        return thin(cues, min_gap)
    beds = [c for c in cues if c["kind"] in AMBIENT_KINDS]
    hits = [dict(c) for c in cues if c["kind"] not in AMBIENT_KINDS]
    if not hits:
        return beds
    first_beat: dict[str, float] = {}
    for cue in hits:
        if cue.get("source") == "beat":
            frame = str(cue.get("frame", ""))
            first_beat[frame] = min(first_beat.get(frame, cue["at"]), cue["at"])
    last = max(hits, key=lambda c: c["at"])
    wins = {str(c.get("frame", "")) for c in hits if c["kind"] in WIN_KINDS}

    def score(cue: dict) -> float:
        value = importance(cue)
        if cue.get("source") == "beat" and first_beat.get(str(cue.get("frame", ""))) == cue["at"]:
            value += 0.15
        return value

    def protected(cue: dict) -> bool:
        return cue["at"] < hook or cue is last

    budget = max(1, int(round(seconds / density)))
    order = sorted(hits, key=lambda c: (not protected(c), -score(c), c["at"]))
    kept: list[dict] = []
    per: dict[str, int] = {}
    for cue in order:
        if len(kept) >= budget and not protected(cue):
            break
        if any(abs(cue["at"] - other["at"]) < min_gap for other in kept):
            continue
        # A storm's thunder answers a flash on screen; like a cut it is tied to
        # the picture, so neither the repeat rule nor the frame's quota applies.
        tied = cue.get("source") in ("transition", "weather")
        if not protected(cue):
            if cue.get("source") != "weather" and any(
                    other["kind"] == cue["kind"] and abs(cue["at"] - other["at"]) < repeat_gap
                    for other in kept):
                continue
            frame = str(cue.get("frame", ""))
            if not tied and frame:
                allowed = per_frame + (1 if frame in wins else 0)
                if per.get(frame, 0) >= allowed:
                    continue
        frame = str(cue.get("frame", ""))
        if not tied and frame:
            per[frame] = per.get(frame, 0) + 1
        kept.append(cue)
    return sorted(beds + kept, key=lambda c: c["at"])


def quiet_transition(name: str | None) -> bool:
    """A cut that should make no sound: a hard cut or a gentle fade. The eye
    barely registers them, and a sound on each one is most of the clutter."""
    return not name or name in _SOFT_TRANSITIONS


def render_stem(cues: list[dict], seconds: float, library: Library,
                gain: float = 1.0, floor_db: float | None = None) -> np.ndarray:
    """The SFX-only track, mono, `seconds` long. Fills cue["file"].

    `floor_db` lifts every one-shot to at least that far below the loudest
    kind at full gain (ONE_SHOT_FLOOR_DB is what make_video.py uses)."""
    floor = (max(BASE_GAIN.values()) * 10.0 ** (floor_db / 20.0) * gain
             if floor_db is not None else 0.0)
    total = max(1, int(round(seconds * RATE)))
    stem = np.zeros(total, dtype=np.float32)
    for index, cue in enumerate(cues):
        kind = cue["kind"]
        path = library.pick(kind, f"{kind}:{index}:{cue['at']:.2f}", cue.get("file"))
        cue["file"] = path.name
        clip, peak_at = library.clip(path)
        level = BASE_GAIN[kind] * float(cue.get("gain", 1.0)) * gain
        if kind not in AMBIENT_KINDS:
            level = max(level, floor)
        if kind in AMBIENT_KINDS:
            length = int(max(0.5, float(cue.get("seconds") or 0)) * RATE)
            reps = int(math.ceil(length / max(1, len(clip))))
            clip = np.tile(clip, reps)[:length].copy()
            fade = min(length // 2, int(0.6 * RATE))
            clip[:fade] *= np.linspace(0, 1, fade)
            clip[-fade:] *= np.linspace(1, 0, fade)
            start = int(cue["at"] * RATE)
        else:
            lead = peak_at if cue.get("align") == "peak" else 0.0
            start = int(round((cue["at"] - lead) * RATE))
        if start < 0:  # a sound that would start before 0:00 loses its head
            clip, start = clip[-start:], 0
        end = min(total, start + len(clip))
        if end > start:
            stem[start:end] += clip[: end - start] * level
    library.save()
    return stem


def soft_clip(values: np.ndarray, knee: float = 0.9) -> np.ndarray:
    """make_background_music.soft_clip, over a whole array at once."""
    magnitude = np.abs(values)
    limited = knee + (1.0 - knee) * np.tanh((magnitude - knee) / (1.0 - knee))
    return np.where(magnitude <= knee, values, np.sign(values) * limited)


def speech_gain(voice: np.ndarray, duck_db: float, threshold: float = 0.025) -> np.ndarray:
    """Per-sample gain for the SFX: 1 in gaps, down `duck_db` under speech.
    The same 50 ms RMS blocks and 40/350 ms attack/release the music mix uses."""
    block = RATE // 20
    blocks = max(1, int(math.ceil(len(voice) / block)))
    padded = np.zeros(blocks * block, dtype=np.float32)
    padded[: len(voice)] = voice
    level = np.sqrt((padded.reshape(blocks, block) ** 2).mean(axis=1))
    ducked = 10.0 ** (-max(0.0, duck_db) / 20.0)
    attack = 1.0 - math.exp(-block / (0.040 * RATE))
    release = 1.0 - math.exp(-block / (0.350 * RATE))
    gains = np.empty(blocks, dtype=np.float32)
    current = 1.0
    for index, rms in enumerate(level):
        target = ducked if rms > threshold else 1.0
        current += (target - current) * (attack if target < current else release)
        gains[index] = current
    centres = (np.arange(blocks) + 0.5) * block
    return np.interp(np.arange(len(voice)), centres, gains).astype(np.float32)


def speech_peak(track: np.ndarray, speech: np.ndarray, threshold: float = 0.025) -> float:
    """How loud the narration is where it speaks: the 90th percentile of the
    50 ms block peaks of `track` in the blocks where `speech` is talking.

    Measured on the finished track rather than the bare voice, because the
    music mix may have moved the voice up or down on its way in; the bare
    voice only says WHEN someone is talking. A percentile, not the maximum,
    so one plosive does not set the level for the whole video."""
    block = RATE // 20
    blocks = len(track) // block
    if blocks == 0:
        return float(np.max(np.abs(track))) if len(track) else 0.0
    peaks = np.abs(track[: blocks * block]).reshape(blocks, block).max(axis=1)
    level = np.sqrt((speech[: blocks * block].reshape(blocks, block) ** 2).mean(axis=1))
    active = peaks[level > threshold]
    if len(active) < 10:
        active = peaks
    return float(np.percentile(active, 90))


def fit_to_speech(stem: np.ndarray, track: np.ndarray, speech: np.ndarray) -> np.ndarray:
    """Scale the stem so its levels mean the same thing on every narration.

    render_stem builds levels as sample peak x BASE_GAIN x cue gain x --sfx-gain,
    which only has a meaning next to a voice of known loudness. Here the loudest
    kind at full gain (an impact on a beat, at --sfx-gain 1) is pinned to peak
    SFX_HEADROOM_DB under the voice's own peaks, and everything else keeps its
    level relative to that - so a quiet take and a hot, limited one both get
    effects you can hear without them shouting over the words."""
    voice_peak = speech_peak(track, speech)
    if voice_peak <= 1e-4:
        return stem
    nominal = 0.95 * max(BASE_GAIN.values())
    return stem * (voice_peak * 10.0 ** (SFX_HEADROOM_DB / 20.0) / nominal)


def mix(base: Path, stem: np.ndarray, out: Path, *, voice: Path | None = None,
        duck_db: float = 2.0) -> None:
    """Lay the stem under `base` (the finished narration or narration+music),
    sized against the narration's loudness, ducked while `voice` speaks, and
    write a 48 kHz stereo WAV."""
    track = decode(base, channels=2)
    frames = len(track)
    speech = decode(voice) if voice else track.mean(axis=1)
    speech = np.pad(speech, (0, max(0, frames - len(speech))))[:frames]
    layer = np.pad(stem, (0, max(0, frames - len(stem))))[:frames]
    layer = fit_to_speech(layer, track.mean(axis=1), speech)
    layer = layer * speech_gain(speech, duck_db)
    total = track + layer[:, None]
    # A narration mastered near 0 dBFS leaves no room on top, and soft_clip
    # would flatten every effect back into it. Make the room instead: bring
    # the whole mix down just far enough that its loud moments reach the knee
    # rather than the ceiling. A 99.9th percentile, so a lone spike still
    # goes to the clipper instead of turning the whole video down.
    loud = float(np.percentile(np.abs(total), 99.9)) if total.size else 0.0
    if loud > 0.9:
        total *= 0.9 / loud
    write_wav(out, soft_clip(total))


# --- cli -------------------------------------------------------------------------

def preview(library: Library, out: Path) -> None:
    """Every kind, one variant after another, with a gap between."""
    cues, clock = [], 0.3
    for kind in KINDS:
        for variant in (0, 1):
            length = 3.0 if kind in AMBIENT_KINDS else None
            cues.append({"at": clock, "kind": kind, "seconds": length, "gain": 1.0,
                         "source": "preview"})
            path = library.pick(kind, f"preview:{kind}:{variant}")
            clock += (length or len(library.clip(path)[0]) / RATE) + 0.45
            if kind in AMBIENT_KINDS:
                break
    stem = render_stem(cues, clock + 0.5, library, gain=1.0 / max(BASE_GAIN.values()))
    write_wav(out, soft_clip(stem))
    for cue in cues:
        print(f"  {cue['at']:6.2f}s  {cue['kind']:<16} {cue['file']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", help=f"Library folder. Default: {DEFAULT_DIR}.")
    parser.add_argument("--preview", metavar="OUT.wav", help="Audition every kind.")
    parser.add_argument("--build-library", action="store_true",
                        help="Synthesize every kind that has no files yet.")
    parser.add_argument("--rebuild", action="store_true",
                        help="With --build-library: regenerate the synth_* files "
                             "(your own samples are never touched).")
    args = parser.parse_args(argv)
    library = Library(Path(args.dir).resolve() if args.dir else None, verbose=True)

    if args.build_library:
        for kind in KINDS:
            own = [p for p in library.on_disk(kind) if not p.name.startswith(SYNTH_PREFIX)]
            if args.rebuild and not own:
                library.build(kind)
            else:
                library.files(kind)
            print(f"  {kind:<16} " + (f"{len(own)} of your own" if own else "synthetic"))
        library.save()
    if args.preview:
        preview(library, Path(args.preview).resolve())
        print(f"wrote {Path(args.preview).resolve()}")
    if not (args.build_library or args.preview):
        parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
