#!/usr/bin/env python
"""Edit a recorded take: animated text over the speaker, b-roll cut away to.

    python make_talking_head.py project-day40                 # takes/ -> video.mp4
    python make_talking_head.py project-day40 --take a.mp4    # a named take
    python make_talking_head.py project-day40 --dry-run       # the plan, no render
    python make_talking_head.py project-day40 --draft         # half size, 15fps
    python make_talking_head.py project-day40 --from composite # reuse overlay PNGs

Every other video in this repo is rendered from nothing: a deck of frames, each
one a page photographed by a headless browser. Here the picture already exists -
somebody said something to a camera - and the job is to put a text layer over it
and cut away from it, without ever touching the footage's own timing.

Three stages, and they can be run from any point with --from:

  ingest     the take, normalised to the project's size and frame rate, audio
             kept.  Unlike make_3d_video.py's publish_recording() this does NOT
             fit the clip to a planned slot: on a talking head the footage sets
             the timeline, and a `tpad` clone would freeze a face mid-sentence.
  overlay    render/render_overlay.mjs draws overlay.json's beats as a
             TRANSPARENT PNG sequence - only over the spans where something is
             actually on screen.
  composite  one ffmpeg graph: the take, the overlay spans laid over it, the
             cutaways dissolved in and out, and the audio brought to -14 LUFS.

A cutaway is composited over the take rather than cut into it. That is a
deliberate choice, not a shortcut: the speaker keeps talking underneath the
b-roll, which is what an editor would do anyway, and it means the base video
and its own audio are never cut - so there is no cut for the two of them to
drift apart at.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import common
import overlay_plan
import sfx
import themes
import transcribe as transcribe_module

HERE = Path(__file__).resolve().parent
RENDER_SCRIPT = HERE / "render" / "render_overlay.mjs"
TAKES_DIRNAME = "takes"
OVERLAY_FILENAME = "overlay.json"
NORMALISED_NAME = "take_normalised.mp4"
RECORDING_EXTENSIONS = {".webm", ".mp4", ".mkv", ".mov", ".m4v", ".avi"}
STAGES = ("ingest", "transcribe", "plan", "overlay", "composite")
WORDS_FILENAME = "words.json"

DEFAULT_FPS = 30
DEFAULT_CRF = 20
DEFAULT_PRESET = "medium"
# Near-lossless for the intermediate: it is encoded once and decoded once, and
# the delivery pass is what the quality knob is for.
INGEST_CRF = 16
# How far apart two beats have to be before they are worth rendering as two
# spans. A browser seek costs nothing; starting a span does, and a gap shorter
# than this saves fewer frames than the split costs in graph inputs.
MIN_SPAN_GAP = 1.0
# Loudness target. YouTube normalises to about -14 LUFS; anything quieter is
# turned up on playback, anything louder is turned down.
LUFS_TARGET = -14.0
TRUE_PEAK = -1.5
LOUDNESS_RANGE = 11.0


# ---------------------------------------------------------------------------
# ffmpeg plumbing (the same contract make_video.py uses)
# ---------------------------------------------------------------------------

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


def run(cmd: list[str], *, verbose: bool = False) -> subprocess.CompletedProcess:
    if verbose:
        print("  $ " + " ".join(str(part) for part in cmd))
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def ffmpeg_major(ffmpeg: str) -> int:
    """Major version, which decides how a filter graph file is handed over."""
    process = run([ffmpeg, "-version"])
    match = re.search(r"ffmpeg version n?(\d+)", process.stdout or "")
    return int(match.group(1)) if match else 0


def probe(ffmpeg: str, path: Path) -> dict:
    """Duration, size and whether there is an audio track, out of the banner.

    make_video.py reads durations the same way rather than shelling out to
    ffprobe, which the bundled imageio-ffmpeg wheel does not ship.
    """
    text = run([ffmpeg, "-hide_banner", "-i", str(path)]).stderr or ""
    duration = None
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    size = None
    match = re.search(r"Video:.*?,\s*(\d+)x(\d+)", text)
    if match:
        size = (int(match.group(1)), int(match.group(2)))
    fps = None
    match = re.search(r"Video:.*?,\s*([\d.]+)\s*fps", text)
    if match:
        fps = float(match.group(1))
    return {
        "seconds": duration,
        "size": size,
        "fps": fps,
        "audio": bool(re.search(r"Stream #\d+:\d+.*: Audio:", text)),
        "banner": text,
    }


# ---------------------------------------------------------------------------
# the take
# ---------------------------------------------------------------------------

def find_take(project: Path, override: str | None = None) -> Path | None:
    """The take to edit: an explicit file, else the newest video in takes/.

    Same contract as make_3d_video.find_recording(): you drop a file in a
    folder and the newest one wins, so a second attempt is just a second file.
    """
    if override:
        path = Path(override).resolve()
        if not path.is_file():
            raise SystemExit(f"No such take: {path}")
        return path
    folder = project / TAKES_DIRNAME
    if not folder.is_dir():
        return None
    takes = [
        path for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in RECORDING_EXTENSIONS
        and path.name != NORMALISED_NAME
    ]
    if not takes:
        return None
    return max(takes, key=lambda path: path.stat().st_mtime)


def ingest(ffmpeg: str, take: Path, out: Path, *, width: int, height: int,
           fps: int, verbose: bool = False) -> None:
    """Normalise a take to the project's size and frame rate, audio kept.

    A phone or browser recording is usually variable frame rate; everything
    downstream indexes frames by time, so it is forced to CFR here and never
    thought about again.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    filters = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
        f"fps={fps},format=yuv420p"
    )
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(take),
        "-vf", filters, "-c:v", "libx264", "-preset", "veryfast",
        "-crf", str(INGEST_CRF),
        # The speaker's own voice is the soundtrack. make_3d_video.py drops it
        # with -an because a Three.js screen recording has nothing to say.
        "-c:a", "aac", "-b:a", "256k", "-ac", "2",
        "-movflags", "+faststart", str(out),
    ]
    process = run(command, verbose=verbose)
    if process.returncode:
        print((process.stderr or "").strip()[-3000:], file=sys.stderr)
        raise SystemExit("ffmpeg failed to ingest the take.")


# ---------------------------------------------------------------------------
# overlay.json
# ---------------------------------------------------------------------------

def renderer_vocabulary(node: str) -> dict:
    """What the renderer will actually accept, read out of the renderer."""
    process = run([node, str(RENDER_SCRIPT), "--vocab"])
    if process.returncode or not (process.stdout or "").strip():
        raise SystemExit(
            "Could not read the overlay vocabulary from render_overlay.mjs.\n"
            f"{(process.stderr or '').strip()[-1500:]}"
        )
    return json.loads(process.stdout)


def load_overlay(project: Path, override: str | None = None) -> dict:
    path = Path(override).resolve() if override else project / OVERLAY_FILENAME
    if not path.is_file():
        raise SystemExit(
            f"No overlay plan at {path}.\n"
            f"Write one, or start from the sample:\n"
            f"    copy examples\\overlay.sample.json {path}"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def validate(plan: dict, vocab: dict, seconds: float) -> list[str]:
    """Every problem with the plan at once, before a render is spent on it."""
    problems: list[str] = []
    beats = plan.get("beats") or []
    if not beats and not (plan.get("chrome") or {}):
        problems.append("the plan has no beats and no chrome: nothing to draw")
    for index, beat in enumerate(beats):
        where = f"beat {index}"
        if not str(beat.get("text") or "").strip():
            problems.append(f"{where}: no text")
        at = beat.get("at")
        out = beat.get("out")
        if not isinstance(at, (int, float)):
            problems.append(f"{where}: 'at' must be a number of seconds")
            continue
        if not isinstance(out, (int, float)):
            problems.append(f"{where}: 'out' must be a number of seconds")
            continue
        if out <= at:
            problems.append(f"{where}: 'out' ({out}) must be after 'at' ({at})")
        if at < 0 or at > seconds:
            problems.append(f"{where}: 'at' ({at}) is outside the take (0-{seconds:.2f}s)")
        for key, allowed in (("anim", vocab["TEXT"]), ("exit", vocab["EXITS"]),
                             ("align", vocab["ALIGN"]), ("scrim", vocab["SCRIMS"])):
            value = beat.get(key)
            if value is not None and value not in allowed:
                problems.append(
                    f"{where}: unknown {key} {value!r}. Use one of: {', '.join(allowed)}"
                )
    for index, cut in enumerate(plan.get("cutaways") or []):
        where = f"cutaway {index}"
        source = cut.get("clip")
        if not source:
            problems.append(f"{where}: no 'clip'")
        if not isinstance(cut.get("at"), (int, float)):
            problems.append(f"{where}: 'at' must be a number of seconds")
        if not isinstance(cut.get("seconds"), (int, float)):
            problems.append(f"{where}: 'seconds' must be a number")
    return problems


def spans_for(plan: dict, seconds: float, fps: int) -> list[dict]:
    """The stretches of the video where the overlay has anything to draw.

    Chrome runs the whole length, so asking for it makes the whole video one
    span; otherwise the beats are merged into as few runs as possible, with a
    little air either side for an entrance that starts early and an exit that
    finishes late.
    """
    if plan.get("chrome"):
        return [{"start": 0.0, "end": seconds}]
    windows: list[tuple[float, float]] = []
    for beat in plan.get("beats") or []:
        at = float(beat["at"])
        out = float(beat["out"])
        # The entrance is placed at `at` and the exit finishes after `out`;
        # overlay_motion.js caps both at 0.9s, so one second of air either
        # side covers every beat without having to re-derive its timing here.
        windows.append((max(0.0, at - 1.0), min(seconds, out + 1.0)))
    if not windows:
        return []
    windows.sort()
    merged: list[list[float]] = [list(windows[0])]
    for start, end in windows[1:]:
        if start - merged[-1][1] <= MIN_SPAN_GAP:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [{"start": round(s, 3), "end": round(e, 3)} for s, e in merged]


# ---------------------------------------------------------------------------
# render the overlay
# ---------------------------------------------------------------------------

def node_exe(override: str | None = None) -> str:
    if override:
        return override
    found = shutil.which("node")
    if not found:
        raise SystemExit("node is not on PATH; the overlay renderer needs it.")
    return found


def render_overlay(node: str, plan: dict, spans: list[dict], frames_root: Path, *,
                   width: int, height: int, fps: int, seconds: float,
                   theme: dict, seed: str, verbose: bool = False) -> list[dict]:
    """Draw the text layer as transparent PNG sequences, one dir per span."""
    if frames_root.exists():
        shutil.rmtree(frames_root)
    frames_root.mkdir(parents=True, exist_ok=True)

    prepared = []
    for index, span in enumerate(spans):
        count = max(1, int(round((span["end"] - span["start"]) * fps)))
        out_dir = frames_root / f"span{index:03d}"
        prepared.append({
            "id": f"{index:03d}", "start": span["start"], "frames": count,
            "outDir": str(out_dir), "end": span["start"] + count / fps,
        })

    manifest = {
        "width": width, "height": height, "fps": fps, "seconds": seconds,
        "theme": theme, "seed": seed,
        "beats": plan.get("beats") or [],
        "chrome": plan.get("chrome") or None,
        "language": plan.get("language"),
        "spans": prepared,
    }
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "overlay-render.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        process = run([node, str(RENDER_SCRIPT), str(path)], verbose=verbose)

    if process.stdout and (verbose or process.returncode):
        print(process.stdout.rstrip())
    if process.returncode:
        print((process.stderr or process.stdout or "").strip()[-3000:], file=sys.stderr)
        raise SystemExit("Overlay renderer failed.")
    for span in prepared:
        if not list(Path(span["outDir"]).glob("*.png")):
            raise SystemExit(f"Overlay renderer wrote no frames for span {span['id']}.")
    return prepared


# ---------------------------------------------------------------------------
# composite
# ---------------------------------------------------------------------------

def measure_loudness(ffmpeg: str, source: Path, *, verbose: bool = False) -> dict | None:
    """Pass one of loudnorm. Single-pass loudnorm guesses at the programme
    level from whatever it has heard so far and rides the gain to get there,
    which on speech is audible. Measuring first and handing the numbers back
    makes the second pass one flat, correct gain change."""
    command = [
        ffmpeg, "-hide_banner", "-nostats", "-i", str(source),
        "-af", (f"loudnorm=I={LUFS_TARGET}:TP={TRUE_PEAK}:LRA={LOUDNESS_RANGE}"
                f":print_format=json"),
        "-f", "null", "-",
    ]
    process = run(command, verbose=verbose)
    match = re.search(r"\{[^{}]*\"input_i\"[\s\S]*?\}", process.stderr or "")
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def overlay_sfx_cues(plan: dict, cutaways: list[dict]) -> list[dict]:
    """A sound as each caption arrives and a whoosh into each cutaway.

    Nothing on the way out: a caption leaving is the eye moving back to the
    speaker, and a sound there would pull it away again."""
    cues = []
    for number, beat in enumerate(plan.get("beats") or []):
        kind, gain = sfx.overlay_kind(beat.get("anim"))
        cues.append({"at": round(float(beat["at"]), 3), "kind": kind, "gain": gain,
                     "source": "overlay", "frame": f"beat{number}"})
    for cut in cutaways:
        fade = min(float(cut.get("fade", 0.35)), float(cut["seconds"]) / 2)
        cues.append({"at": round(float(cut["at"]) + fade, 3), "kind": "whoosh",
                     "gain": 0.8, "align": "peak", "source": "cutaway"})
    return cues


def audio_filter(measured: dict | None, music: Path | None,
                 effects: bool = False) -> str:
    """The narration brought to target, with music ducked under it if asked.

    Effects join after the ducking and before the limiter: they are not
    ducked, because a caption pop is meant to sit on the word it shows, and
    the limiter has to see the whole sum to protect it."""
    if measured:
        norm = (
            f"loudnorm=I={LUFS_TARGET}:TP={TRUE_PEAK}:LRA={LOUDNESS_RANGE}"
            f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}"
            f":measured_thresh={measured['input_thresh']}"
            f":offset={measured.get('target_offset', '0.0')}:linear=true"
        )
    else:
        norm = f"loudnorm=I={LUFS_TARGET}:TP={TRUE_PEAK}:LRA={LOUDNESS_RANGE}"
    # normalize=0: amix otherwise divides every input by the input count, and
    # adding the effects would turn the voice down.
    add_effects = ("[bed][sfx]amix=inputs=2:duration=first:dropout_transition=0"
                   ":normalize=0,alimiter=limit=0.95[aout]")
    if not music:
        if effects:
            # level=0: the limiter only catches peaks here. Its default
            # auto-level would lift the whole voice off the loudnorm target.
            return (f"[0:a]{norm},aresample=48000[bed];"
                    + add_effects.replace("limit=0.95", "limit=0.95:level=0"))
        return f"[0:a]{norm},aresample=48000[aout]"
    # Real sidechain ducking rather than make_background_music.py's hand-rolled
    # RMS detector: there the music and the voice are both numpy arrays in one
    # process, here they are two streams in one graph.
    mixed = (
        f"[0:a]{norm},aresample=48000,asplit=2[voice][key];"
        f"[music][key]sidechaincompress=threshold=0.05:ratio=9:attack=25"
        f":release=320:makeup=1[ducked];"
        f"[voice][ducked]amix=inputs=2:duration=first:dropout_transition=0"
    )
    if effects:
        return f"{mixed}[bed];{add_effects}"
    return f"{mixed},alimiter=limit=0.95[aout]"


def build_graph(spans: list[dict], cutaways: list[dict], *, width: int, height: int,
                fps: int, base_index: int = 0) -> tuple[list[str], str, int]:
    """The video half of the composite, as a list of filter nodes.

    Everything is carried in rgba rather than yuv420p and converted back once
    at the end. Text is the worst case for chroma subsampling - a hard edge
    between a bright letter and the footage behind it is exactly what the half
    resolution chroma plane cannot hold - and an overlay chain in yuv420p
    fringes every caption.

    The cutaways go on BEFORE the text, so the text ends up above them. A
    caption or a progress bar is the graphics layer and belongs over whatever
    picture is showing; b-roll that covered the chrome would read as a glitch
    rather than as an edit.
    """
    steps = [f"[{base_index}:v]format=rgba[base]"]
    last = "base"
    index = base_index + 1

    for number, cut in enumerate(cutaways):
        at = float(cut["at"])
        hold = float(cut["seconds"])
        fade = min(float(cut.get("fade", 0.35)), hold / 2)
        label = f"cut{number}"
        chain = [
            f"scale={width}:{height}:force_original_aspect_ratio=decrease",
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
            "setsar=1",
            f"fps={fps}",
            f"trim=duration={hold:.4f}",
            "setpts=PTS-STARTPTS",
            "format=rgba",
        ]
        if fade > 0:
            chain += [
                f"fade=t=in:st=0:d={fade:.4f}:alpha=1",
                f"fade=t=out:st={hold - fade:.4f}:d={fade:.4f}:alpha=1",
            ]
        chain.append(f"setpts=PTS-STARTPTS+{at:.4f}/TB")
        steps.append(f"[{index}:v]" + ",".join(chain) + f"[{label}]")
        steps.append(
            f"[{last}][{label}]overlay=0:0:eof_action=pass:"
            f"enable='between(t,{at:.4f},{at + hold:.4f})'[c{index}]"
        )
        last = f"c{index}"
        index += 1

    for span in spans:
        label = f"ov{span['id']}"
        start = float(span["start"])
        end = float(span["end"])
        steps.append(
            f"[{index}:v]format=rgba,setpts=PTS-STARTPTS+{start:.4f}/TB[{label}]"
        )
        steps.append(
            f"[{last}][{label}]overlay=0:0:eof_action=pass:"
            f"enable='between(t,{start:.4f},{end:.4f})'[b{index}]"
        )
        last = f"b{index}"
        index += 1

    steps.append(f"[{last}]format=yuv420p[vout]")
    return steps, "vout", index


def composite(ffmpeg: str, base: Path, spans: list[dict], cutaways: list[dict],
              out: Path, graph_file: Path, *, width: int, height: int, fps: int,
              seconds: float, crf: int, preset: str, major: int,
              music: Path | None, measured: dict | None, encoder: str,
              effects: Path | None = None, verbose: bool = False) -> None:
    # Input order is the order build_graph() consumes them in: the take, then
    # the cutaways, then the overlay spans on top of both.
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(base)]
    for cut in cutaways:
        command += ["-i", str(cut["clip"])]
    for span in spans:
        command += ["-framerate", str(fps), "-i",
                    str(Path(span["outDir"]) / "%06d.png")]
    if music:
        command += ["-i", str(music)]
    if effects:
        command += ["-i", str(effects)]

    steps, video_label, _ = build_graph(spans, cutaways, width=width, height=height,
                                        fps=fps)
    # The audio inputs come after every picture input, and the audio half of
    # the graph names them: music first, then the effects stem.
    audio_index = 1 + len(cutaways) + len(spans)
    if music:
        steps.append(f"[{audio_index}:a]aresample=48000[music]")
        audio_index += 1
    if effects:
        steps.append(f"[{audio_index}:a]aresample=48000,aformat=channel_layouts=stereo[sfx]")
    steps.append(audio_filter(measured, music, effects=bool(effects)))

    graph_file.write_text(";".join(steps), encoding="utf-8")
    graph_flag = "-/filter_complex" if major >= 7 else "-filter_complex_script"
    command += [graph_flag, str(graph_file),
                "-map", f"[{video_label}]", "-map", "[aout]"]
    command += ["-c:v", encoder]
    if encoder == "libx264":
        command += ["-preset", preset, "-crf", str(crf)]
    else:
        # QSV has no CRF; global_quality is its nearest equivalent.
        command += ["-global_quality", str(crf), "-look_ahead", "1"]
    command += ["-r", str(fps), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-t", f"{seconds:.3f}", "-movflags", "+faststart", str(out)]

    process = run(command, verbose=verbose)
    if process.returncode:
        print((process.stderr or "").strip()[-4000:], file=sys.stderr)
        raise SystemExit("ffmpeg failed to composite the edit.")


# ---------------------------------------------------------------------------
# cli
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Overlay animated text on a recorded take and cut away to b-roll.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("project", help="Project folder, e.g. project-day40.")
    parser.add_argument("--take", help=f"The recording. Default: newest file in {TAKES_DIRNAME}/.")
    parser.add_argument("--overlay", help=f"Default: <project>/{OVERLAY_FILENAME}.")
    parser.add_argument("--out", help="Default: <project>/video.mp4.")
    parser.add_argument("--music", help="Background music to duck under the voice.")
    parser.add_argument("--sfx", action=argparse.BooleanOptionalAction, default=True,
                        help="A pop as each caption lands, a whoosh into each cutaway.")
    parser.add_argument("--sfx-gain", type=float, default=0.6, metavar="0..2",
                        help="Overall level of the effects.")
    parser.add_argument("--sfx-dir", help=f"Sample library. Default: {sfx.DEFAULT_DIR}.")
    parser.add_argument("--theme", choices=themes.names(), default="midnight",
                        help="Palette for scrims, chrome and bar wipes.")
    parser.add_argument("--aspect", choices=sorted(common.ASPECTS), default="9:16")
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    parser.add_argument("--crf", type=int, default=DEFAULT_CRF,
                        help="Quality, lower is bigger (18 great .. 28 small).")
    parser.add_argument("--preset", default=DEFAULT_PRESET)
    parser.add_argument("--seed", help="PRNG seed. Default: the project folder name.")
    parser.add_argument("--draft", action="store_true",
                        help="Half size at 15fps for proofing. Roughly four times faster.")
    parser.add_argument("--hwaccel", action="store_true",
                        help="Encode with h264_qsv instead of libx264.")
    parser.add_argument("--asr-provider", choices=transcribe_module.PROVIDERS,
                        default="openai", help="Who transcribes the take.")
    parser.add_argument("--plan-provider", choices=common.PROVIDERS, default="openai",
                        help="Who drafts the captions.")
    parser.add_argument("--language", help="ISO code for the take. Default: detect.")
    parser.add_argument("--beats", type=int, help="How many captions to aim for.")
    parser.add_argument("--foot", help="Footer text for the draft, e.g. your handle.")
    parser.add_argument("--progress", action="store_true",
                        help="Give the draft a progress bar.")
    parser.add_argument("--retranscribe", action="store_true",
                        help=f"Transcribe again even though {WORDS_FILENAME} exists.")
    parser.add_argument("--replan", action="store_true",
                        help=f"Draft a new {OVERLAY_FILENAME}, DISCARDING any hand edits.")
    parser.add_argument("--no-transcribe", action="store_true",
                        help="Skip the transcribe stage.")
    parser.add_argument("--no-plan", action="store_true",
                        help="Skip the plan stage; use the overlay.json as it stands.")
    parser.add_argument("--from", dest="start", choices=STAGES, default="ingest",
                        help="Start from this stage, reusing what is already there.")
    parser.add_argument("--keep-frames", action="store_true",
                        help="Leave the overlay PNG sequences on disk.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the plan and the frame budget, render nothing.")
    parser.add_argument("--ffmpeg", help="Path to ffmpeg.")
    parser.add_argument("--node", help="Path to node.")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    args = build_parser().parse_args(argv)

    project = (HERE / args.project).resolve()
    if not project.is_dir():
        raise SystemExit(f"Project folder not found: {project}")

    width, height = common.ASPECTS[args.aspect]
    fps = max(1, args.fps)
    if args.draft:
        width, height, fps = width // 2, height // 2, min(fps, 15)
        # x264 wants even dimensions; every aspect here halves cleanly, but a
        # future one might not.
        width, height = width - width % 2, height - height % 2

    ffmpeg = ffmpeg_exe(args.ffmpeg)
    node = node_exe(args.node)
    theme = themes.get(args.theme)
    seed = args.seed or project.name
    out = Path(args.out).resolve() if args.out else project / "video.mp4"
    normalised = project / TAKES_DIRNAME / NORMALISED_NAME
    frames_root = project / "overlay_frames"
    stages = STAGES[STAGES.index(args.start):]

    take = find_take(project, args.take)
    if take is None and "ingest" in stages:
        raise SystemExit(
            f"No take found.\n"
            f"    Drop your recording into {project / TAKES_DIRNAME}\\ "
            f"({', '.join(sorted(RECORDING_EXTENSIONS))}),\n"
            f"    or point at one with --take. The newest file wins."
        )

    # ---- stage: ingest ----------------------------------------------------
    if "ingest" in stages:
        source = probe(ffmpeg, take)
        if not source["seconds"]:
            raise SystemExit(f"Could not read a duration from {take}.")
        if not source["audio"]:
            print(f"warning: {take.name} has no audio track; the edit will be silent.",
                  file=sys.stderr)
        shape = f"  {source['size'][0]}x{source['size'][1]}" if source["size"] else ""
        print(f"==> Take: {take.name}  {common.timecode(source['seconds'])}{shape}")
        if not args.dry_run:
            ingest(ffmpeg, take, normalised, width=width, height=height, fps=fps,
                   verbose=args.verbose)
            print(f"    normalised -> {normalised.name}  {width}x{height} @ {fps}fps")

    if not normalised.is_file() and not args.dry_run:
        raise SystemExit(
            f"No normalised take at {normalised}. Run the ingest stage first:\n"
            f"    python make_talking_head.py {args.project}"
        )

    if normalised.is_file():
        existing = probe(ffmpeg, normalised)
        seconds = existing["seconds"] or 0.0
        # Once the take has been normalised IT is the geometry, not the flags.
        # Skipping the ingest with --from while passing a different --draft or
        # --aspect would otherwise lay half-size captions on a full-size
        # picture, in the corner, and say nothing about it.
        if "ingest" not in stages and existing["size"]:
            found_fps = int(round(existing["fps"])) if existing["fps"] else fps
            if (existing["size"] != (width, height)) or found_fps != fps:
                print(f"    note: {normalised.name} is "
                      f"{existing['size'][0]}x{existing['size'][1]} @ {found_fps}fps; "
                      f"matching it instead of {width}x{height} @ {fps}fps")
                width, height = existing["size"]
                fps = found_fps
    elif take is not None:
        # A dry run before anything has been ingested still has to time the
        # plan against something, and the source take is that something.
        seconds = probe(ffmpeg, take)["seconds"] or 0.0
    else:
        raise SystemExit("No take and no normalised take: nothing to time against.")
    if not seconds:
        raise SystemExit("Could not establish the take's duration.")

    # ---- stage: transcribe ------------------------------------------------
    words_file = project / WORDS_FILENAME
    if "transcribe" in stages and not args.no_transcribe:
        if words_file.is_file() and not args.retranscribe:
            print(f"==> Transcribing: reusing {words_file.name}")
        else:
            argv = [args.project, "--provider", args.asr_provider]
            if args.language:
                argv += ["--language", args.language]
            if args.verbose:
                argv += ["--verbose"]
            transcribe_module.main(argv)

    # ---- stage: plan ------------------------------------------------------
    overlay_file = Path(args.overlay).resolve() if args.overlay else project / OVERLAY_FILENAME
    if "plan" in stages and not args.no_plan:
        if overlay_file.is_file() and not args.replan:
            # Never silently. The whole design is that the draft gets edited by
            # hand, and overwriting those edits on a rerun would be the single
            # most expensive thing this tool could do to someone.
            print(f"==> Planning: keeping {overlay_file.name} "
                  f"(pass --replan to draft a new one)")
        elif not words_file.is_file():
            raise SystemExit(
                f"No {WORDS_FILENAME} to plan from. Transcribe first, or write "
                f"{overlay_file.name} by hand:\n"
                f"    copy examples\\overlay.sample.json {overlay_file}"
            )
        else:
            argv = [args.project, "--provider", args.plan_provider, "--overwrite"]
            if args.beats:
                argv += ["--beats", str(args.beats)]
            if args.foot:
                argv += ["--foot", args.foot]
            if args.progress:
                argv += ["--progress"]
            if args.verbose:
                argv += ["--verbose"]
            overlay_plan.main(argv)

    # ---- the plan ---------------------------------------------------------
    plan = load_overlay(project, args.overlay)
    vocab = renderer_vocabulary(node)
    problems = validate(plan, vocab, seconds)
    if problems:
        print("\nThe overlay plan has problems:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        raise SystemExit(1)

    cutaways = []
    for cut in plan.get("cutaways") or []:
        clip = Path(cut["clip"])
        if not clip.is_absolute():
            clip = project / clip
        if not clip.is_file():
            raise SystemExit(f"Cutaway clip not found: {clip}")
        cutaways.append({**cut, "clip": clip})

    spans = spans_for(plan, seconds, fps)
    budget = sum(max(1, int(round((s["end"] - s["start"]) * fps))) for s in spans)
    coverage = (sum(s["end"] - s["start"] for s in spans) / seconds * 100) if seconds else 0

    print(f"==> Plan: {len(plan.get('beats') or [])} beats, "
          f"{len(cutaways)} cutaways, {len(spans)} overlay span(s)")
    print(f"    {budget} frames to render "
          f"({coverage:.0f}% of {common.timecode(seconds)} covered)")
    if plan.get("chrome"):
        print("    chrome is on, so every frame is an active frame; "
              "turn it off to render spans only")

    cues = sfx.thin(overlay_sfx_cues(plan, cutaways)) if args.sfx else []
    print(f"    {len(cues)} sound effect(s)" if args.sfx else "    sound effects off")

    if args.dry_run:
        for cue in cues:
            print(f"    {cue['at']:7.2f}s  sfx {cue['kind']:<10} {cue['source']}")
        for beat in plan.get("beats") or []:
            print(f"    {float(beat['at']):7.2f}s -> {float(beat['out']):7.2f}s  "
                  f"{beat.get('anim', 'rise'):<14} {str(beat.get('text'))[:44]}")
        for cut in cutaways:
            print(f"    {float(cut['at']):7.2f}s +{float(cut['seconds']):.2f}s  "
                  f"cutaway       {cut['clip'].name}")
        print("\nDry run: nothing rendered.")
        return 0

    # ---- stage: overlay ---------------------------------------------------
    if "overlay" in stages:
        print("==> Rendering the overlay")
        rendered = render_overlay(node, plan, spans, frames_root, width=width,
                                  height=height, fps=fps, seconds=seconds,
                                  theme=theme, seed=seed, verbose=args.verbose)
    else:
        rendered = []
        for index, span in enumerate(spans):
            out_dir = frames_root / f"span{index:03d}"
            count = len(list(out_dir.glob("*.png"))) if out_dir.is_dir() else 0
            if not count:
                raise SystemExit(
                    f"No overlay frames at {out_dir}. Re-run without --from composite."
                )
            rendered.append({"id": f"{index:03d}", "start": span["start"],
                             "frames": count, "outDir": str(out_dir),
                             "end": span["start"] + count / fps})

    # ---- stage: composite -------------------------------------------------
    print("==> Compositing")
    music = Path(args.music).resolve() if args.music else None
    if music and not music.is_file():
        raise SystemExit(f"No such music file: {music}")
    measured = measure_loudness(ffmpeg, normalised, verbose=args.verbose)
    if measured:
        print(f"    measured {float(measured['input_i']):.1f} LUFS "
              f"-> {LUFS_TARGET:.0f} LUFS")
    else:
        print("    loudness measurement failed; falling back to a single pass",
              file=sys.stderr)

    encoder = "h264_qsv" if args.hwaccel else "libx264"
    with tempfile.TemporaryDirectory() as temporary:
        effects = None
        if cues:
            library = sfx.Library(Path(args.sfx_dir).resolve() if args.sfx_dir else None,
                                  seed=str(seed), verbose=True)
            effects = Path(temporary) / "sfx.wav"
            sfx.write_wav(effects, sfx.render_stem(cues, seconds, library,
                                                   gain=args.sfx_gain))
        composite(ffmpeg, normalised, rendered, cutaways, out,
                  Path(temporary) / "graph.txt", width=width, height=height,
                  fps=fps, seconds=seconds, crf=args.crf, preset=args.preset,
                  major=ffmpeg_major(ffmpeg), music=music, measured=measured,
                  encoder=encoder, effects=effects, verbose=args.verbose)

    if not args.keep_frames and frames_root.exists():
        shutil.rmtree(frames_root, ignore_errors=True)

    print(f"\nCompleted: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
