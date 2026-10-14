"""Cut a project's diagram frames into a video, in sync with its narration.

    python make_video.py project-day6                    # frames + audio -> mp4
    python make_video.py project-day6 --no-fade          # hard cuts
    python make_video.py project-day6 --motion           # slow ken-burns push
    python make_video.py project-day6 --transition random # a different one each cut
    python make_video.py project-day6 --transition whip   # one named cut throughout
    python make_video.py project-day6 --transition gl     # the per-pixel set, slowly
    python make_video.py project-day6 --transition list   # every name there is
    python make_video.py project-day6 --dry-run          # show the plan only

Frames come from <project>/diagrams/ in filename order, their on-screen time
from the "seconds" that make_diagrams.py wrote into diagrams.json. When a
narration track is present the whole sequence is stretched to its exact length,
so the last frame lands on the last word.

ffmpeg comes from the imageio-ffmpeg wheel, so there is nothing to install by
hand:  .venv\\Scripts\\python.exe -m pip install imageio-ffmpeg
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import common
import sfx
import transitions as tr

DIAGRAMS_DIRNAME = "diagrams"
PLAN_FILENAME = "diagrams.json"
SFX_CUES_FILENAME = "sfx_cues.json"
SFX_SOUNDTRACK_NAME = "soundtrack_sfx.wav"
SFX_GROUPS = ("transitions", "beats", "entrances", "ambient")
BACKGROUND_AUDIO_NAME = "narration_with_music.wav"
NARRATION_AUDIO_NAMES = ("audio_output.wav", "audio.wav", "narration.wav", "audio_output.mp3")
AUDIO_NAMES = (BACKGROUND_AUDIO_NAME, *NARRATION_AUDIO_NAMES)
DEFAULT_FPS = 30
DEFAULT_FADE = 0.4
MIN_FRAME_SECONDS = 1.2
CLIP_SUFFIX = ".mp4"
STAGED_FRAME_COUNT = 5

# The transition vocabulary lives in transitions.py: ffmpeg's 58 named xfades,
# plus a "gl" set written as xfade expressions and a "cinematic" set that ramps
# a blur across a named cut. --transition takes any single name or any pool.
TRANSITION_POOLS = tr.TRANSITION_POOLS
TRANSITION_NAMES = tr.TRANSITION_NAMES
DEFAULT_TRANSITION = tr.DEFAULT_TRANSITION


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
        print("  $ " + " ".join(cmd))
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def media_seconds(ffmpeg: str, path: Path) -> float | None:
    """Length of an audio or video file, read out of ffmpeg's own banner."""
    process = run([ffmpeg, "-hide_banner", "-i", str(path)])
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", process.stderr or "")
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def ffmpeg_major(ffmpeg: str) -> int:
    """Major version, which decides how a filter graph file is handed over.

    7.0 renamed -filter_complex_script to the -/filter_complex form and started
    warning about the old spelling; older builds only know the old one.
    """
    process = run([ffmpeg, "-version"])
    match = re.search(r"ffmpeg version n?(\d+)", process.stdout or "")
    return int(match.group(1)) if match else 0


def find_audio(
    folder: Path, override: str | None, background_music: bool = True
) -> Path | None:
    """Pick explicit audio first, then the requested automatic soundtrack."""
    if override:
        path = Path(override).resolve()
        if not path.is_file():
            raise SystemExit(f"No such audio file: {path}")
        return path
    names = AUDIO_NAMES if background_music else NARRATION_AUDIO_NAMES
    for name in names:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def frame_files(folder: Path) -> list[Path]:
    """The deck, in filename order, one entry per frame.

    An `animated` frame writes both `NN.mp4` and a poster `NN.png`; the clip is
    the frame and the poster is only there to preview and to fall back on, so a
    pair collapses to the clip.
    """
    by_stem: dict[str, Path] = {}
    for path in sorted(folder.glob("*.png")):
        if not path.stem.endswith("_thumbnail"):
            by_stem[path.stem] = path
    for path in sorted(folder.glob(f"*{CLIP_SUFFIX}")):
        by_stem[path.stem] = path
    return [by_stem[stem] for stem in sorted(by_stem)]


def plan_file_for(folder: Path) -> Path:
    """Return the established plan filename."""
    return folder / PLAN_FILENAME


def is_clip(path: Path) -> bool:
    return path.suffix.lower() == CLIP_SUFFIX


def durations_for(files: list[Path], plan: dict, total: float | None,
                  fallback: float) -> list[float]:
    """Seconds per frame: what the plan asked for, stretched onto the narration."""
    by_id = {str(f.get("id")): f for f in (plan.get("frames") or [])}
    seconds = [
        float(by_id.get(path.stem, {}).get("seconds") or fallback) for path in files
    ]
    seconds = [max(MIN_FRAME_SECONDS, value) for value in seconds]
    if total and sum(seconds) > 0:
        scale = total / sum(seconds)
        seconds = [round(value * scale, 3) for value in seconds]
    return seconds


def effective_fade(seconds: list[float], fade: float) -> float:
    """The crossfade filter_command() actually uses: never more than half the
    shortest frame, and none at all for a single frame."""
    return min(fade, min(seconds) / 2) if fade > 0 and len(seconds) > 1 else 0.0


def frame_starts(seconds: list[float], fade: float) -> list[float]:
    """When each frame first appears on screen. With crossfades frame i
    starts fading in at the xfade offset, fade seconds before frame i-1's
    hold would have ended - the same arithmetic as the graph builders."""
    fade = effective_fade(seconds, fade)
    starts, clock = [], 0.0
    for hold in seconds:
        starts.append(round(clock, 3))
        clock += hold - fade
    return starts


def sfx_cues(plan: dict, files: list[Path], seconds: list[float],
             transitions: list[str], fade: float,
             groups: tuple[str, ...] = SFX_GROUPS,
             clip_seconds: dict[str, float] | None = None) -> list[dict]:
    """Where the deck makes a sound, from the same timings the picture uses.

    A cut crests in the middle of its crossfade; a beat lands at its fraction
    of the frame; an animated doodle's entrance gets a soft swish once the
    cut has cleared; a still frame's title a pop; weather a bed for the frame.

    A beat sounds when its movement is on screen. In a clip that movement
    happens at its fraction of the CLIP's length, which is only the slot's
    length when the clip was drawn to fit it; `clip_seconds` (stem -> the
    clip's real length) places it where the picture has it, and a beat the
    slot cuts off makes no sound at all.
    """
    by_id = {str(f.get("id")): f for f in (plan.get("frames") or [])}
    fade = effective_fade(seconds, fade)
    starts = frame_starts(seconds, fade)
    cues: list[dict] = []

    def add(at: float, kind: str, gain: float, source: str, frame: str, **extra):
        cues.append({"at": round(at, 3), "kind": kind, "gain": gain,
                     "source": source, "frame": frame, **extra})

    for index, (path, start, hold) in enumerate(zip(files, starts, seconds)):
        frame = by_id.get(path.stem, {})
        ident = path.stem
        settled = start + fade  # the cut in is over; the frame is alone on screen
        if index and "transitions" in groups:
            name = transitions[index - 1] if transitions else None
            if not sfx.quiet_transition(name):
                kind, gain = sfx.transition_kind(name)
                add(start + fade / 2, kind, gain, "transition", ident, align="peak",
                    transition=name)
            elif frame.get("type") == "card":
                # A gentle cut is silent, except into a card: that is a new
                # section - a question, a re-hook, the takeaway - and gets a
                # soft whoosh to mark the turn.
                add(start + fade / 2, "whoosh", 0.7, "transition", ident, align="peak",
                    transition=name or "cut", section=True)
        length = (clip_seconds or {}).get(ident) if is_clip(path) else None
        items = frame.get("doodle") if isinstance(frame.get("doodle"), list) else []
        if "beats" in groups:
            for beat in frame.get("beats") or []:
                effect = str(beat.get("effect") or "")
                if effect not in sfx.BEAT_KIND:
                    continue
                kind, gain = sfx.BEAT_KIND[effect]
                # A beat on a prop that makes a sound of its own sounds like
                # it: the door slams, the clock ticks, the heart beats.
                target = beat.get("item")
                thing = items[target] if isinstance(target, int) and 0 <= target < len(items) else {}
                own = sfx.object_kind(thing.get("name"), effect) if thing.get("kind") == "prop" else None
                if own:
                    kind, gain = own
                share = max(0.0, min(1.0, float(beat.get("at") or 0)))
                moment = share * (length or hold)
                if moment >= hold - 0.05:
                    continue  # the slot ends before the picture gets there
                add(start + moment, kind, gain, "beat", ident, effect=effect,
                    **({"object": thing.get("name")} if own else {}))
        if "entrances" in groups:
            kind_of_frame = frame.get("type")
            if kind_of_frame == "animated" and frame.get("entrance"):
                add(settled + 0.15, "swish", 0.5, "entrance", ident)
            elif kind_of_frame == "3d_models" and frame.get("title"):
                # make_3d_video.text_motion() lands the title 0.3s in.
                add(start + 0.3, "pop", 0.6, "title", ident)
            elif frame.get("title_animation") not in (None, "", "none"):
                add(settled + 0.2, "pop", 0.5, "title", ident)
        ambient = str(frame.get("ambient") or "none")
        if "ambient" in groups and ambient != "none":
            kind = sfx.AMBIENT_KIND.get(ambient, "ambient_room")
            add(start, kind, 1.0, "ambient", ident, seconds=round(hold, 3),
                ambient=ambient)
            if ambient == "storm":
                # Thunder on each lightning flash the renderer draws.
                for share in sfx.STORM_FLASHES:
                    moment = share * (length or hold)
                    if moment < hold - 0.3:
                        add(start + moment, "thunder", 1.0, "weather", ident,
                            ambient=ambient)
    return cues


def load_locked_cues(path: Path) -> list[dict] | None:
    """A hand-edited sfx_cues.json marked "locked": true is used as it is."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return data.get("cues") if isinstance(data, dict) and data.get("locked") else None


def concat_command(ffmpeg: str, files: list[Path], seconds: list[float],
                   listing: Path, audio: Path | None, out: Path,
                   fps: int, crf: int, preset: str = "medium") -> list[str]:
    """Hard cuts: the concat demuxer, which is the cheapest path by far."""
    lines = []
    for path, hold in zip(files, seconds):
        lines.append(f"file '{path.as_posix()}'")
        lines.append(f"duration {hold:.3f}")
    # The demuxer drops the last entry's duration unless the file is repeated;
    # the repeat then overruns, so -t below trims back to the planned length.
    lines.append(f"file '{files[-1].as_posix()}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "concat", "-safe", "0", "-i", str(listing)]
    if audio:
        cmd += ["-i", str(audio)]
    cmd += ["-vf", f"fps={fps},format=yuv420p", "-c:v", "libx264",
            "-preset", preset, "-crf", str(crf)]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    cmd += ["-t", f"{sum(seconds):.3f}", "-movflags", "+faststart", str(out)]
    return cmd


def transition_plan(junctions: int, choice: str, seed: int | None,
                    project: str) -> list[str]:
    """One xfade transition per cut. A plain name repeats; a pool name shuffles.

    The default seed is the project name, so re-encoding the same folder gives
    the same cut every time - a random video you cannot reproduce is a video you
    cannot fix one frame of. Pass --seed to go looking for a different roll.
    """
    if junctions <= 0:
        return []
    if choice in TRANSITION_NAMES:
        return [choice] * junctions
    pool = TRANSITION_POOLS.get(choice)
    if not pool:
        raise SystemExit(
            f"Unknown transition {choice!r}. Use a pool "
            f"({', '.join(sorted(TRANSITION_POOLS))}), one of the "
            f"{len(TRANSITION_NAMES)} xfade names, or --transition list."
        )

    rng = random.Random(project if seed is None else seed)
    picks: list[str] = []
    for _ in range(junctions):
        # Avoid the last few, not just the last one: barring a repeat alone
        # still lets the pool settle into an A-B-A-B alternation, which reads as
        # a pattern rather than as variety.
        recent = set(picks[-3:])
        options = [name for name in pool if name not in recent]
        picks.append(rng.choice(options or list(pool)))
    return picks


def filter_command(ffmpeg: str, files: list[Path], seconds: list[float],
                   audio: Path | None, out: Path, *, fade: float, motion: bool,
                   transitions: list[str], graph_file: Path,
                   width: int, height: int, fps: int, crf: int,
                   major: int, preset: str = "medium") -> list[str]:
    """Crossfades and/or a slow push, which need every frame as its own input."""
    fade = min(fade, min(seconds) / 2) if len(files) > 1 else 0.0
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for path in files:
        # A still must enter the graph once.  Holding it with -loop 1 makes
        # every xfade input queue duplicate decoded frames until its turn.
        # -framerate is an image demuxer option and does not belong on a clip.
        if is_clip(path):
            cmd += ["-i", str(path)]
        else:
            cmd += ["-framerate", str(fps), "-i", str(path)]
    if audio:
        cmd += ["-i", str(audio)]

    # A gl transition samples a plane by X and Y, and on yuv420p the chroma
    # planes are half the size of the luma one - the colour tears off the
    # picture. Carry the whole graph in gbrp when one is in the cut list, and
    # convert back once at the end.
    rgb = tr.needs_rgb(transitions)
    working = "gbrp" if rgb else "yuv420p"

    steps = []
    for index, hold in enumerate(seconds):
        chain = []
        if is_clip(files[index]):
            # A clip carries its own movement, so no ken-burns is applied over
            # the top of it.  It is fitted to its slot instead: trimmed if the
            # narration shortened the slot, its last frame frozen if the slot
            # grew.  Both can happen, which is why the trim is on both sides.
            chain += [
                f"scale={width}:{height}:force_original_aspect_ratio=decrease",
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
                "setsar=1",
                f"format={working}",
                f"trim=duration={hold:.3f}", "setpts=PTS-STARTPTS",
                f"tpad=stop_mode=clone:stop_duration={hold:.3f}",
                f"trim=duration={hold:.3f}", "setpts=PTS-STARTPTS",
                f"fps={fps}",
            ]
        elif motion:
            # Each input is now exactly one frame, so zoompan alone generates
            # the hold.  Do not reintroduce -loop 1: it would make zoompan
            # expand every duplicate and let later xfade inputs queue in RAM.
            frames = max(2, int(hold * fps))
            step = 0.06 / frames
            # It also steps the zoom once per output frame, so feed it something
            # larger than the output or the push visibly crawls.
            chain += [
                f"scale={round(1.4 * width)}:-2:force_original_aspect_ratio=decrease",
                f"format={working}",
                f"zoompan=z='min(zoom+{step:.6f},1.06)':d={frames}"
                f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                f":s={width}x{height}:fps={fps}",
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
                "setsar=1",
            ]
        else:
            chain += [
                f"scale={width}:{height}:force_original_aspect_ratio=decrease",
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
                "setsar=1",
                f"format={working}",
                f"tpad=stop_mode=clone:stop_duration={hold - 1 / fps:.3f}",
                f"fps={fps}",
            ]
        steps.append(f"[{index}:v]" + ",".join(chain) + f"[v{index}]")

    last = "v0"
    if fade > 0:
        offset = seconds[0]
        blurs: list[tuple[int, int, float, float]] = []
        for index in range(1, len(files)):
            label = f"x{index}"
            kind = transitions[index - 1] if index - 1 < len(transitions) else "fade"
            nodes, wanted = tr.build(kind, last, f"v{index}", label,
                                     fade, max(0.0, offset - fade))
            steps += nodes
            blurs += wanted
            offset += seconds[index] - fade
            last = label
        # The blurred cuts share one set of filter instances laid over the
        # finished chain rather than each carrying its own; see blur_steps().
        blur_nodes, last = tr.blur_steps(blurs, last)
        steps += blur_nodes
    elif len(files) > 1:
        steps.append(
            "".join(f"[v{i}]" for i in range(len(files)))
            + f"concat=n={len(files)}:v=1:a=0[vout]"
        )
        last = "vout"

    if rgb:
        steps.append(f"[{last}]format=yuv420p[vout420]")
        last = "vout420"

    # The graph goes in a file, not on the command line: one gl transition is a
    # couple of thousand characters of expression, and a deck of frames would
    # otherwise blow past what Windows will accept as a single argument.
    graph_file.write_text(";".join(steps), encoding="utf-8")
    graph_flag = "-/filter_complex" if major >= 7 else "-filter_complex_script"
    cmd += [graph_flag, str(graph_file), "-map", f"[{last}]"]
    if audio:
        cmd += ["-map", f"{len(files)}:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-r", str(fps), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    return cmd


def video_xfade_command(ffmpeg: str, clips: list[Path], seconds: list[float],
                        audio: Path | None, out: Path, *, fade: float,
                        transitions: list[str], graph_file: Path, fps: int,
                        crf: int, major: int, preset: str = "medium") -> list[str]:
    """Crossfade a small set of already-rendered clips.

    This is the second pass of the memory-safe encoder.  Unlike a still, an
    intermediate clip is decoded sequentially, and there are only a few of
    them, so the graph's live working set is bounded by one short group.
    """
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for path in clips:
        cmd += ["-i", str(path)]
    if audio:
        cmd += ["-i", str(audio)]

    rgb = tr.needs_rgb(transitions)
    working = "gbrp" if rgb else "yuv420p"
    steps = [
        f"[{index}:v]fps={fps},setsar=1,format={working}[v{index}]"
        for index in range(len(clips))
    ]

    last = "v0"
    offset = seconds[0]
    blurs: list[tuple[int, int, float, float]] = []
    for index in range(1, len(clips)):
        label = f"x{index}"
        kind = transitions[index - 1]
        nodes, wanted = tr.build(kind, last, f"v{index}", label,
                                 fade, max(0.0, offset - fade))
        steps += nodes
        blurs += wanted
        offset += seconds[index] - fade
        last = label
    blur_nodes, last = tr.blur_steps(blurs, last)
    steps += blur_nodes

    if rgb:
        steps.append(f"[{last}]format=yuv420p[vout420]")
        last = "vout420"

    graph_file.write_text(";".join(steps), encoding="utf-8")
    graph_flag = "-/filter_complex" if major >= 7 else "-filter_complex_script"
    cmd += [graph_flag, str(graph_file), "-map", f"[{last}]"]
    if audio:
        cmd += ["-map", f"{len(clips)}:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-r", str(fps), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    return cmd


def staged_filter_encode(ffmpeg: str, files: list[Path], seconds: list[float],
                         audio: Path | None, out: Path, *, fade: float,
                         motion: bool, transitions: list[str], workspace: Path,
                         width: int, height: int, fps: int, crf: int,
                         major: int, verbose: bool) -> subprocess.CompletedProcess:
    """Render short runs before joining them, keeping xfade queues bounded."""
    starts = list(range(0, len(files), STAGED_FRAME_COUNT))
    clips: list[Path] = []
    clip_seconds: list[float] = []

    for part, start in enumerate(starts):
        end = min(start + STAGED_FRAME_COUNT, len(files))
        part_files = files[start:end]
        part_seconds = seconds[start:end]
        part_transitions = transitions[start:end - 1] if fade else []
        clip = workspace / f"part-{part:02d}.mp4"
        command = filter_command(
            ffmpeg, part_files, part_seconds, None, clip,
            fade=fade, motion=motion, transitions=part_transitions,
            graph_file=workspace / f"part-{part:02d}-graph.txt",
            width=width, height=height, fps=fps, crf=12, major=major,
            preset="ultrafast",
        )
        process = run(command, verbose=verbose)
        if process.returncode != 0:
            return process
        clips.append(clip)
        clip_seconds.append(sum(part_seconds) - fade * (len(part_files) - 1))

    # Joining all runs at once brings back the same queueing problem.  Reduce
    # them in pairs so no filter graph has more than two video inputs.
    segments = list(zip(clips, clip_seconds, starts))
    level = 0
    while len(segments) > 1:
        next_segments = []
        for pair in range(0, len(segments), 2):
            left = segments[pair]
            if pair + 1 == len(segments):
                next_segments.append(left)
                continue
            right = segments[pair + 1]
            final = len(segments) == 2
            joined = out if final else workspace / f"stitch-{level}-{pair // 2:02d}.mp4"
            joined_audio = audio if final else None
            joined_crf = crf if final else 12
            joined_preset = "medium" if final else "ultrafast"
            if fade:
                command = video_xfade_command(
                    ffmpeg, [left[0], right[0]], [left[1], right[1]],
                    joined_audio, joined, fade=fade,
                    transitions=[transitions[right[2] - 1]],
                    graph_file=workspace / f"stitch-{level}-{pair // 2:02d}-graph.txt",
                    fps=fps, crf=joined_crf, major=major, preset=joined_preset,
                )
                joined_seconds = left[1] + right[1] - fade
            else:
                command = concat_command(
                    ffmpeg, [left[0], right[0]], [left[1], right[1]],
                    workspace / f"stitch-{level}-{pair // 2:02d}.txt",
                    joined_audio, joined, fps, joined_crf, joined_preset,
                )
                joined_seconds = left[1] + right[1]
            process = run(command, verbose=verbose)
            if process.returncode != 0:
                return process
            next_segments.append((joined, joined_seconds, left[2]))
        segments = next_segments
        level += 1

    # The caller only reaches staging for a deck longer than one frame, so the
    # loop always performs a final join and writes `out`.
    return process


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Assemble a project's diagram frames into an mp4.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    # Optional only so `--transition list` works on its own; every other path
    # below still requires it.
    parser.add_argument(
        "project", nargs="?", help="Folder holding diagrams/ and script.txt."
    )
    parser.add_argument("--frames-dir", help=f"Default: <project>/{DIAGRAMS_DIRNAME}/.")
    parser.add_argument(
        "--audio", help="Explicit soundtrack; overrides automatic audio selection."
    )
    parser.add_argument(
        "--background-music", action=argparse.BooleanOptionalAction, default=True,
        help=f"Prefer {BACKGROUND_AUDIO_NAME}. Use --no-background-music to "
             f"select the first narration-only file ({', '.join(NARRATION_AUDIO_NAMES)}).",
    )
    parser.add_argument("--no-audio", action="store_true", help="Silent video.")
    parser.add_argument("--out", help="Default: <project>/video.mp4.")
    parser.add_argument(
        "--seconds", type=float, default=4.0, metavar="S",
        help="Screen time for a frame the plan says nothing about.",
    )
    parser.add_argument(
        "--fade", type=float, default=DEFAULT_FADE, metavar="S",
        help="Crossfade length between frames.",
    )
    parser.add_argument("--no-fade", action="store_true", help="Hard cuts instead.")
    parser.add_argument(
        "--transition", default=DEFAULT_TRANSITION, metavar="NAME",
        help="The cut used at every junction, or a pool to shuffle between "
             f"({', '.join(sorted(TRANSITION_POOLS))}). 'random' shuffles the "
             "'cinematic' pool; ask for 'calm' by name for a quieter cut. The "
             "'gl' pool looks the best and encodes far slower, because each of "
             "its transitions is an expression run on every pixel. 'list' "
             "prints every name and exits.",
    )
    parser.add_argument(
        "--seed", type=int, metavar="N",
        help="Seed for a shuffled --transition. Default: the project name, so "
             "the same folder always cuts the same way.",
    )
    parser.add_argument(
        "--motion", action="store_true",
        help="Slow zoom into each frame. Slower to encode, looks less like a slideshow.",
    )
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    parser.add_argument("--crf", type=int, default=20, help="Quality, lower is bigger.")
    parser.add_argument("--ffmpeg", help="Path to an ffmpeg binary to use instead.")
    parser.add_argument(
        "--sfx", action=argparse.BooleanOptionalAction, default=True,
        help="Lay sound effects under the soundtrack: a whoosh on each cut, "
             "pops on beats, a bed under weather. Writes "
             f"<project>/{SFX_CUES_FILENAME} and {SFX_SOUNDTRACK_NAME}; mark the "
             'cue file "locked": true to keep hand edits.',
    )
    parser.add_argument("--sfx-gain", type=float, default=1.0, metavar="0..2",
                        help="Overall level of the effects, relative to the narration: "
                             "at 1 a beat's impact peaks level with the voice's peaks.")
    parser.add_argument("--sfx-dir", help=f"Sample library. Default: {sfx.DEFAULT_DIR}.")
    parser.add_argument(
        "--sfx-only", default=",".join(SFX_GROUPS), metavar="GROUP,...",
        help=f"Which effects to lay: any of {', '.join(SFX_GROUPS)}.",
    )
    parser.add_argument("--no-ambient", action="store_true",
                        help="Shorthand for leaving 'ambient' out of --sfx-only.")
    parser.add_argument("--sfx-density", type=float, default=4.0, metavar="S",
                        help="About one sound per this many seconds: when the plan asks for "
                             "more, the biggest moments are kept. 0 = a sound on every event.")
    parser.add_argument("--sfx-min-gap", type=float, default=0.8, metavar="S",
                        help="Closer effects than this are thinned to the strongest.")
    parser.add_argument("--sfx-duck", type=float, default=2.0, metavar="DB",
                        help="How far the effects drop while the voice speaks.")
    parser.add_argument(
        "--dry-run", action="store_true", help="Print the cut list and stop."
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    args = build_parser().parse_args(argv)

    if args.transition == "list":
        for name, pool in TRANSITION_POOLS.items():
            if name == "random":
                continue
            print(f"{name} ({len(pool)})")
            print("  " + "\n  ".join(
                ", ".join(pool[i:i + 6]) for i in range(0, len(pool), 6)
            ))
        return 0

    if not args.project:
        raise SystemExit("Which project? e.g. python make_video.py project-day6")
    folder = Path(args.project).resolve()
    if not folder.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    frames_dir = Path(args.frames_dir).resolve() if args.frames_dir else folder / DIAGRAMS_DIRNAME
    files = frame_files(frames_dir)
    if not files:
        raise SystemExit(
            f"No frames in {frames_dir}. Run:\n  python make_diagrams.py {args.project}"
        )

    ffmpeg = ffmpeg_exe(args.ffmpeg)
    plan_file = plan_file_for(folder)
    plan = json.loads(plan_file.read_text(encoding="utf-8")) if plan_file.is_file() else {}
    audio = None if args.no_audio else find_audio(
        folder, args.audio, args.background_music
    )
    audio_seconds = media_seconds(ffmpeg, audio) if audio else None
    seconds = durations_for(files, plan, audio_seconds, args.seconds)

    first = files[0]
    size = frame_size(ffmpeg, first)
    out = Path(args.out).resolve() if args.out else folder / "video.mp4"
    fade = 0.0 if args.no_fade else max(0.0, args.fade)

    # Every crossfade overlaps two frames, so a deck of N frames finishes
    # (N-1) * fade earlier than the sum of its holds. Left uncorrected the
    # picture runs out before the narration does and -shortest clips the last
    # words off. Hand those seconds back to the frames.
    overlap = 0.0
    if fade > 0 and len(files) > 1:
        overlap = min(fade, min(seconds) / 2) * (len(files) - 1)
        if audio_seconds:
            seconds = durations_for(
                files, plan, audio_seconds + overlap, args.seconds
            )
    runtime = sum(seconds) - overlap

    transitions = (
        transition_plan(len(files) - 1, args.transition, args.seed, folder.name)
        if fade > 0 else []
    )
    shuffled = args.transition in TRANSITION_POOLS

    animated = sum(1 for path in files if is_clip(path))
    print(f"frames      {len(files)} from {frames_dir}"
          + (f"  ({animated} animated)" if animated else ""))
    print(f"size        {size[0]}x{size[1]} @ {args.fps} fps")
    print(f"audio       {audio if audio else 'none'}"
          + (f"  ({common.timecode(audio_seconds)})" if audio_seconds else ""))
    print(f"length      {common.timecode(runtime)}")
    if not fade:
        style = "hard cuts"
    elif shuffled:
        seed = folder.name if args.seed is None else args.seed
        style = f"{fade:g}s, shuffled from '{args.transition}' (seed {seed})"
    else:
        style = f"{fade:g}s {args.transition}"
    print(f"transition  {style}" + (", slow zoom" if args.motion else ""))
    print(f"out         {out}")

    # A gl transition is an expression ffmpeg runs on every pixel of every
    # plane, which is roughly half a minute a cut at 1080x1920 against a second
    # or two for anything else. Worth saying before it looks like a hang.
    costly = tr.slow(transitions)
    if costly:
        cuts = sum(1 for name in transitions if name in tr.SLOW_TRANSITIONS)
        print(f"            {cuts} of {len(transitions)} cuts use a per-pixel "
              f"transition ({', '.join(costly)}); expect minutes, not seconds")

    cues: list[dict] = []
    locked = False
    cue_file = folder / SFX_CUES_FILENAME
    if args.sfx and audio:
        groups = tuple(g.strip() for g in args.sfx_only.split(",") if g.strip())
        unknown = set(groups) - set(SFX_GROUPS)
        if unknown:
            raise SystemExit(f"--sfx-only: unknown {', '.join(sorted(unknown))}; "
                             f"use {', '.join(SFX_GROUPS)}")
        if args.no_ambient:
            groups = tuple(g for g in groups if g != "ambient")
        cues = load_locked_cues(cue_file) or []
        locked = bool(cues)
        if not locked:
            clip_seconds = {
                path.stem: media_seconds(ffmpeg, path) or 0.0
                for path in files if is_clip(path)
            }
            cues = sfx.select(sfx_cues(plan, files, seconds, transitions, fade, groups,
                                       clip_seconds),
                              runtime, density=args.sfx_density, min_gap=args.sfx_min_gap)
        counts: dict[str, int] = {}
        for cue in cues:
            counts[cue.get("source", "?")] = counts.get(cue.get("source", "?"), 0) + 1
        print(f"sfx         {len(cues)} cues"
              + (f" ({', '.join(f'{n} {k}' for k, n in sorted(counts.items()))})"
                 if counts else "")
              + (f", locked in {cue_file.name}" if locked else ""))
    else:
        print("sfx         off" if not args.sfx else "sfx         off (no audio)")

    if args.dry_run or args.verbose:
        print()
        starts = frame_starts(seconds, fade)
        for index, (path, hold, start) in enumerate(zip(files, seconds, starts)):
            cut = f"  -> {transitions[index - 1]}" if index and transitions else ""
            print(f"  {common.timecode(start)}  {path.name}  {hold:5.2f}s{cut}")
            for cue in cues:
                if cue.get("frame") == path.stem:
                    detail = cue.get("effect") or cue.get("transition") or cue.get("ambient") or ""
                    print(f"      {cue['at']:7.2f}s  {cue['kind']:<15} "
                          f"{cue.get('source', ''):<10} {detail}")
    if args.dry_run:
        return 0

    if cues:
        library = sfx.Library(Path(args.sfx_dir).resolve() if args.sfx_dir else None,
                              seed=folder.name, verbose=True)
        stem = sfx.render_stem(cues, audio_seconds or runtime, library, gain=args.sfx_gain,
                                floor_db=sfx.ONE_SHOT_FLOOR_DB)
        soundtrack = folder / SFX_SOUNDTRACK_NAME
        # Duck against the bare narration when there is one: the music under
        # it would otherwise read as speech and hold the effects down throughout.
        voice = find_audio(folder, None, background_music=False)
        sfx.mix(audio, stem, soundtrack, voice=voice, duck_db=args.sfx_duck)
        cue_file.write_text(json.dumps(
            {"locked": locked, "gain": args.sfx_gain, "cues": cues},
            indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"            mixed into {soundtrack.name}")
        audio = soundtrack

    print("\nencoding ...")
    with tempfile.TemporaryDirectory() as workspace:
        listing = Path(workspace) / "frames.txt"
        # The concat demuxer cannot join stills to clips, so a deck holding
        # any animated frame always goes through the filter graph.
        graphed = fade > 0 or args.motion or animated > 0
        if graphed and len(files) > STAGED_FRAME_COUNT:
            print(f"encoding in groups of {STAGED_FRAME_COUNT} frames ...")
            process = staged_filter_encode(
                ffmpeg, files, seconds, audio, out,
                fade=fade, motion=args.motion, transitions=transitions,
                workspace=Path(workspace), width=size[0], height=size[1],
                fps=args.fps, crf=args.crf, major=ffmpeg_major(ffmpeg),
                verbose=args.verbose,
            )
        else:
            if graphed:
                cmd = filter_command(
                    ffmpeg, files, seconds, audio, out,
                    fade=fade, motion=args.motion, transitions=transitions,
                    graph_file=Path(workspace) / "graph.txt",
                    width=size[0], height=size[1], fps=args.fps, crf=args.crf,
                    major=ffmpeg_major(ffmpeg),
                )
            else:
                cmd = concat_command(
                    ffmpeg, files, seconds, listing, audio, out, args.fps, args.crf
                )
            graph = Path(workspace) / "graph.txt"
            if args.verbose and graph.is_file():
                # The graph is no longer on the command line, so print it too or
                # --verbose shows a filename where the interesting part used to be.
                # Not split on ';' - a gl transition's expression is full of them.
                print("\n" + graph.read_text(encoding="utf-8"))
            process = run(cmd, verbose=args.verbose)

    if process.returncode != 0:
        print(process.stderr.strip()[-2000:], file=sys.stderr)
        if "Cannot allocate memory" in (process.stderr or ""):
            print(
                "ffmpeg ran out of memory. Try --no-fade without --motion "
                "to use the streaming concat path.",
                file=sys.stderr,
            )
        raise SystemExit("ffmpeg failed.")

    written = media_seconds(ffmpeg, out) or 0.0
    print(f"\nwrote {out}  ({out.stat().st_size / 1_048_576:.1f} MB, "
          f"{common.timecode(written)})")
    return 0


def frame_size(ffmpeg: str, path: Path) -> tuple[int, int]:
    """The pixel size of the first frame, so the video matches it exactly."""
    process = run([ffmpeg, "-hide_banner", "-i", str(path)])
    match = re.search(r",\s(\d{2,5})x(\d{2,5})[\s,]", process.stderr or "")
    if not match:
        return 1080, 1920
    width, height = int(match.group(1)), int(match.group(2))
    # x264 needs even dimensions.
    return width - width % 2, height - height % 2


if __name__ == "__main__":
    raise SystemExit(main())
