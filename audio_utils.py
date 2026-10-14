"""PCM/WAV helpers for the Gemini TTS output.

Gemini returns raw little-endian PCM (typically 24 kHz, 16-bit, mono) with the
format described in the part's mime type, e.g.
``audio/L16;codec=pcm;rate=24000``. Everything here works on those raw bytes.
"""

from __future__ import annotations

import array
import io
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

DEFAULT_RATE = 24000
DEFAULT_SAMPLE_WIDTH = 2  # bytes, i.e. 16-bit
DEFAULT_CHANNELS = 1


@dataclass(frozen=True)
class PcmFormat:
    rate: int = DEFAULT_RATE
    sample_width: int = DEFAULT_SAMPLE_WIDTH
    channels: int = DEFAULT_CHANNELS

    @property
    def bytes_per_second(self) -> int:
        return self.rate * self.sample_width * self.channels


def parse_mime_type(mime_type: str | None) -> PcmFormat:
    """Pull rate/bit-depth out of a mime type like ``audio/L16;codec=pcm;rate=24000``."""
    fmt = PcmFormat()
    if not mime_type:
        return fmt

    rate = fmt.rate
    sample_width = fmt.sample_width
    for chunk in mime_type.split(";"):
        chunk = chunk.strip().lower()
        if chunk.startswith("rate="):
            try:
                rate = int(chunk.split("=", 1)[1])
            except ValueError:
                pass
        elif chunk.startswith("audio/l"):
            try:
                sample_width = max(1, int(chunk.split("/l", 1)[1]) // 8)
            except ValueError:
                pass
    return PcmFormat(rate=rate, sample_width=sample_width, channels=fmt.channels)


def silence(duration_ms: int, fmt: PcmFormat) -> bytes:
    """A run of digital silence, byte-aligned to a whole number of frames."""
    if duration_ms <= 0:
        return b""
    frames = int(fmt.rate * duration_ms / 1000)
    return b"\x00" * (frames * fmt.sample_width * fmt.channels)


def duration_seconds(pcm: bytes, fmt: PcmFormat) -> float:
    return len(pcm) / fmt.bytes_per_second if fmt.bytes_per_second else 0.0


SILENCE_THRESHOLD = 0.02   # window level, as a fraction of the clip's peak
SILENCE_WINDOW_MS = 200


def _samples(pcm: bytes, fmt: PcmFormat) -> array.array | None:
    """Signed 16-bit view of the PCM, or None if we cannot interpret it cheaply."""
    if fmt.sample_width != 2 or len(pcm) < 2:
        return None
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    return a or None


def trailing_silence_ms(pcm: bytes, fmt: PcmFormat,
                        threshold: float = SILENCE_THRESHOLD) -> int:
    """How much near-silence sits at the end of the clip, in milliseconds.

    Gemini TTS sometimes stops reading partway through a long prompt and pads
    the rest of the response with a near-inaudible hum. The result is a file of
    the right length that goes quiet halfway. This finds that tail.

    Scans backwards a window at a time and stops at the first window above the
    threshold, so well-formed audio costs one window of work.
    """
    a = _samples(pcm, fmt)
    if a is None:
        return 0

    peak = max(max(a), -min(a))
    if peak == 0:
        return int(duration_seconds(pcm, fmt) * 1000)

    limit = threshold * peak
    window = max(1, int(fmt.rate * SILENCE_WINDOW_MS / 1000)) * fmt.channels
    end = len(a)
    while end > 0:
        start = max(0, end - window)
        seg = a[start:end]
        if sum(map(abs, seg)) / len(seg) > limit:
            break
        end = start

    silent_samples = len(a) - end
    return int(silent_samples / fmt.channels / fmt.rate * 1000)


def trim_trailing_silence(pcm: bytes, fmt: PcmFormat, keep_ms: int = 300,
                          threshold: float = SILENCE_THRESHOLD) -> tuple[bytes, int]:
    """Drop a trailing near-silent run, leaving `keep_ms` of it as breathing room.

    Returns the trimmed PCM and how many milliseconds were removed.
    """
    silence_ms = trailing_silence_ms(pcm, fmt, threshold)
    if silence_ms <= keep_ms:
        return pcm, 0
    cut_ms = silence_ms - keep_ms
    frame = fmt.sample_width * fmt.channels
    cut_bytes = int(fmt.rate * cut_ms / 1000) * frame
    cut_bytes = min(cut_bytes, len(pcm) - (len(pcm) % frame))
    return pcm[: len(pcm) - cut_bytes], cut_ms


def speech_rms(pcm: bytes, fmt: PcmFormat, threshold: float = SILENCE_THRESHOLD) -> float:
    """RMS level of the spoken part of the clip (windows above `threshold` of
    peak), so pauses between sentences do not drag the figure down. 0.0 when
    the PCM cannot be read."""
    a = _samples(pcm, fmt)
    if a is None:
        return 0.0
    peak = max(max(a), -min(a))
    if peak == 0:
        return 0.0
    limit = threshold * peak
    window = max(1, int(fmt.rate * SILENCE_WINDOW_MS / 1000)) * fmt.channels
    total = count = 0
    for start in range(0, len(a), window):
        seg = a[start:start + window]
        if sum(map(abs, seg)) / len(seg) > limit:
            total += sum(s * s for s in seg)
            count += len(seg)
    return (total / count) ** 0.5 if count else 0.0


def apply_gain(pcm: bytes, fmt: PcmFormat, gain: float) -> bytes:
    """Scale 16-bit PCM by `gain`, clipping to the sample range."""
    a = _samples(pcm, fmt)
    if a is None or gain == 1.0:
        return pcm
    out = array.array("h", (max(-32768, min(32767, int(s * gain))) for s in a))
    return out.tobytes() + pcm[len(a) * 2:]


def pcm_to_wav(pcm: bytes, fmt: PcmFormat) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(fmt.channels)
        wav.setsampwidth(fmt.sample_width)
        wav.setframerate(fmt.rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def write_audio(pcm: bytes, fmt: PcmFormat, path: Path, container: str = "wav") -> Path:
    """Write PCM to ``path``. Non-wav containers are transcoded through ffmpeg."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wav_bytes = pcm_to_wav(pcm, fmt)

    if container == "wav":
        path.write_bytes(wav_bytes)
        return path

    if not ffmpeg_available():
        raise RuntimeError(
            f"--format {container} needs ffmpeg on PATH. Install it, or use --format wav."
        )

    proc = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", "pipe:0", str(path)],
        input=wav_bytes,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.decode(errors='replace').strip()}")
    return path
