"""Data access for the Studio UI: the channel databases and the project folders.

Every function opens its own short-lived connection, so the UI never holds a
lock that would block run_video_pipeline.py or make_script.py writing to the
same file while they run.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PIPELINE_ROOT))
import channel_db  # noqa: E402  (reuses the pipeline's paths and naming)

PYTHON = r".venv\Scripts\python.exe"   # as typed from ReelForge/ in PowerShell

# Columns of <channel>_Content the pipeline writes itself; everything else is the brief.
BOOKKEEPING = (
    "id", "script_title", "thumbnail_text", "hook_used", "folder_name", "final_script",
    "pipeline_status", "pipeline_error", "pipeline_updated_at", "created_at",
    "completed_at", "Completed", "pipeline_settings",
)
PIPELINE_STATUSES = ("pending", "running", "paused", "failed", "done")
STAGES = ("audio", "music", "diagrams", "talking_head", "video", "upload_artifacts", "sanitize")


# --------------------------------------------------------------------------- #
# channels and tables
# --------------------------------------------------------------------------- #


def channels() -> list[str]:
    return sorted(p.stem for p in channel_db.DB_DIR.glob("*.sqlite3"))


def connect(channel: str) -> sqlite3.Connection:
    conn = sqlite3.connect(channel_db.db_path(channel), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def content_table(channel: str) -> str:
    return channel_db.content_table(channel)


def tables(channel: str) -> list[str]:
    with connect(channel) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    return [r["name"] for r in rows]


def columns(channel: str, table: str) -> list[dict[str, Any]]:
    with connect(channel) as conn:
        return [dict(r) for r in conn.execute(f"PRAGMA table_info({channel_db.quote(table)})")]


def read_table(channel: str, table: str, where: str = "", params: tuple = ()) -> pd.DataFrame:
    """The table with its rowid as `_rowid` (the handle every save uses)."""
    q = channel_db.quote(table)
    with connect(channel) as conn:
        try:
            cur = conn.execute(f"SELECT rowid AS _rowid, * FROM {q} {where}", params)
        except sqlite3.OperationalError:          # WITHOUT ROWID table: read-only here
            cur = conn.execute(f"SELECT * FROM {q} {where}", params)
        names = [d[0] for d in cur.description]
        return pd.DataFrame([tuple(r) for r in cur.fetchall()], columns=names)


def _plain(value: Any) -> Any:
    """A data_editor / pandas value as something sqlite3 can bind."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):                    # numpy scalars
        value = value.item()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, pd.Timestamp):
        return value.isoformat(timespec="seconds")
    return value


def update_row(channel: str, table: str, rowid: int, values: dict[str, Any]) -> None:
    if not values:
        return
    sets = ", ".join(f"{channel_db.quote(k)} = ?" for k in values)
    with connect(channel) as conn:
        conn.execute(f"UPDATE {channel_db.quote(table)} SET {sets} WHERE rowid = ?",
                     (*[_plain(v) for v in values.values()], int(rowid)))


def insert_row(channel: str, table: str, values: dict[str, Any]) -> int:
    values = {k: _plain(v) for k, v in values.items() if _plain(v) is not None}
    q = channel_db.quote(table)
    with connect(channel) as conn:
        if values:
            cols = ", ".join(channel_db.quote(k) for k in values)
            marks = ", ".join("?" for _ in values)
            cur = conn.execute(f"INSERT INTO {q} ({cols}) VALUES ({marks})", tuple(values.values()))
        else:
            cur = conn.execute(f"INSERT INTO {q} DEFAULT VALUES")
        return cur.lastrowid


def delete_rows(channel: str, table: str, rowids: list[int]) -> None:
    with connect(channel) as conn:
        conn.executemany(f"DELETE FROM {channel_db.quote(table)} WHERE rowid = ?",
                         [(int(r),) for r in rowids])


def apply_editor_changes(channel: str, table: str, df: pd.DataFrame,
                         changes: dict[str, Any]) -> tuple[int, int, int]:
    """Persist st.data_editor's change set. Row positions refer to `df`, which
    must still carry `_rowid`. Returns (updated, inserted, deleted)."""
    edited = changes.get("edited_rows", {})
    added = changes.get("added_rows", [])
    deleted = changes.get("deleted_rows", [])
    for pos, values in edited.items():
        update_row(channel, table, df.iloc[int(pos)]["_rowid"], values)
    for values in added:
        insert_row(channel, table, {k: v for k, v in values.items() if k != "_rowid"})
    if deleted:
        delete_rows(channel, table, [df.iloc[int(p)]["_rowid"] for p in deleted])
    return len(edited), len(added), len(deleted)


# --------------------------------------------------------------------------- #
# ideas (<channel>_Content)
# --------------------------------------------------------------------------- #


def status_label(completed: Any, pipeline_status: Any) -> str:
    if not completed or str(completed) == "0":
        return "Queued"
    return {
        "pending": "Scripted", "running": "Running", "paused": "Paused",
        "failed": "Failed", "done": "Done",
    }.get(str(pipeline_status or "pending"), str(pipeline_status).title())


STATUS_ICON = {"Queued": "⚪", "Scripted": "🔵", "Running": "🟣", "Paused": "🟠",
               "Failed": "🔴", "Done": "🟢"}
STATUS_COLOR = {"Queued": "gray", "Scripted": "blue", "Running": "violet", "Paused": "orange",
                "Failed": "red", "Done": "green"}


def ideas(channel: str) -> pd.DataFrame:
    table = content_table(channel)
    if table not in tables(channel):
        return pd.DataFrame()
    df = read_table(channel, table)
    df["folder_name"] = df["folder_name"].fillna("").astype(str) if "folder_name" in df else ""
    df["status"] = [status_label(c, s) for c, s in zip(df.get("Completed"), df.get("pipeline_status"))]
    for col in ("created_at", "completed_at", "pipeline_updated_at"):
        if col in df:
            df[col + "_dt"] = pd.to_datetime(df[col], errors="coerce")
    df["display_title"] = [
        next((str(v) for v in (r.get("script_title"), r.get("title"), r.get("topic")) if text(v)), "")
        for r in df.to_dict("records")
    ]
    return df


def text(value: Any) -> str:
    """A cell as text, with None / NaN as ''."""
    if value is None or (isinstance(value, float) and value != value):
        return ""
    return str(value).strip()


def idea(channel: str, idea_id: int) -> dict[str, Any] | None:
    with connect(channel) as conn:
        row = conn.execute(f"SELECT * FROM {channel_db.quote(content_table(channel))} WHERE id = ?",
                           (int(idea_id),)).fetchone()
    return dict(row) if row else None


def now() -> str:
    return channel_db.now()


# --------------------------------------------------------------------------- #
# project folders
# --------------------------------------------------------------------------- #


def project_folders() -> list[str]:
    return sorted(p.name for p in PIPELINE_ROOT.glob("project-*") if p.is_dir())


def folder_path(name: str) -> Path:
    return PIPELINE_ROOT / name


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path: Path, data: Any) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def wav_seconds(path: Path) -> float | None:
    try:
        with wave.open(str(path)) as w:
            return w.getnframes() / float(w.getframerate())
    except (OSError, wave.Error, EOFError):
        return None


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def frames(folder: Path) -> list[dict[str, Any]]:
    plan = read_json(folder / "diagrams.json")
    return list(plan.get("frames") or []) if isinstance(plan, dict) else []


def frame_media(folder: Path, frame_id: str) -> dict[str, Path]:
    """The rendered files for one frame: `still` (png/jpg) and `clip` (mp4)."""
    out: dict[str, Path] = {}
    base = folder / "diagrams"
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        if (base / f"{frame_id}{ext}").is_file():
            out["still"] = base / f"{frame_id}{ext}"
            break
    if (base / f"{frame_id}.mp4").is_file():
        out["clip"] = base / f"{frame_id}.mp4"
    return out


@dataclass
class Stage:
    name: str
    state: str            # done | partial | todo | skip
    detail: str = ""


@dataclass
class Progress:
    stages: list[Stage] = field(default_factory=list)

    @property
    def ratio(self) -> float:
        counted = [s for s in self.stages if s.state != "skip"]
        if not counted:
            return 0.0
        score = sum(1 if s.state == "done" else 0.5 if s.state == "partial" else 0 for s in counted)
        return score / len(counted)

    def next_stage(self) -> Stage | None:
        return next((s for s in self.stages if s.state in ("todo", "partial")), None)


def progress(folder: Path | None) -> Progress:
    """What exists on disk, stage by stage, in pipeline order."""
    if folder is None or not folder.is_dir():
        return Progress([Stage("Script", "todo", "not written yet")])
    p = Progress()
    script = folder / "script.txt"
    words = len(read_text(script).split()) if script.is_file() else 0
    p.stages.append(Stage("Script", "done" if words else "todo", f"{words} words" if words else ""))

    takes = folder / "takes"
    take_mode = takes.is_dir() and any(f.suffix.lower() in (".webm", ".mp4", ".mkv", ".mov", ".m4v")
                                       for f in takes.iterdir())
    audio = folder / "audio_output.wav"
    if take_mode:
        p.stages.append(Stage("Narration", "skip", "talking-head take"))
    else:
        secs = wav_seconds(audio) if audio.is_file() else None
        p.stages.append(Stage("Narration", "done" if audio.is_file() else "todo",
                              f"{secs:.0f}s" if secs else ""))
        music, mix = folder / "background_music.wav", folder / "narration_with_music.wav"
        state = "done" if mix.is_file() else "partial" if music.is_file() else "todo"
        p.stages.append(Stage("Music", state, "mixed" if mix.is_file() else "composed" if music.is_file() else ""))

    planned = frames(folder)
    if planned:
        rendered = sum(1 for f in planned if frame_media(folder, str(f.get("id"))))
        pending_3d = [f["id"] for f in planned
                      if f.get("type") == "3d_models" and "clip" not in frame_media(folder, str(f["id"]))]
        state = "done" if rendered == len(planned) and not pending_3d else "partial"
        detail = f"{rendered}/{len(planned)} rendered" + (f", 3D pending: {', '.join(pending_3d)}" if pending_3d else "")
        p.stages.append(Stage("Frames", state, detail))
    else:
        p.stages.append(Stage("Frames", "todo", "no plan yet"))

    if take_mode:
        p.stages.append(Stage("Talking head", "done" if (folder / "video.mp4").is_file() else "todo", "take found"))
    video = folder / "video.mp4"
    p.stages.append(Stage("Video", "done" if video.is_file() else "todo",
                          human_size(video.stat().st_size) if video.is_file() else ""))
    upload, thumb = folder / "upload_artifacts.json", folder / "thumbnail.png"
    state = "done" if upload.is_file() and thumb.is_file() else "partial" if upload.is_file() or thumb.is_file() else "todo"
    p.stages.append(Stage("Upload pack", state, ""))
    p.stages.append(Stage("Rights check", "done" if (folder / "rights_report.json").is_file() else "todo", ""))
    return p


def pending_3d_frames(folder: Path) -> list[str]:
    return [str(f["id"]) for f in frames(folder)
            if f.get("type") == "3d_models" and "clip" not in frame_media(folder, str(f["id"]))]


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #


@dataclass
class Command:
    label: str
    cmd: str
    hint: str = ""


def _py(script: str, *args: str) -> str:
    return " ".join([PYTHON, script, *[a for a in args if a]])


def channel_commands(channel: str) -> list[Command]:
    ch = f"--channel {channel}"
    return [
        Command("Show the idea queue", _py("make_script.py", ch, "--list")),
        Command("Write the next idea's script", _py("make_script.py", ch),
                "Highest priority pending idea → new project folder."),
        Command("Write every pending idea", _py("make_script.py", ch, "--all", "--continue-on-error")),
        Command("Run the pipeline for every unfinished project", _py("run_video_pipeline.py", ch)),
        Command("…including failed ones", _py("run_video_pipeline.py", ch, "--retry-failed")),
        Command("Preview the pipeline commands only", _py("run_video_pipeline.py", ch, "--dry-run")),
        Command("Re-create the schema / show tables", _py("setup_db.py", ch, "--show")),
        Command("Reload settings, prompt, hooks, constraints and examples from seeds",
                _py("setup_db.py", ch, "--reseed"), "Overwrites edits made here to those tables."),
    ]


def project_commands(channel: str, row: dict[str, Any] | None, folder: str | None,
                     prog: Progress) -> tuple[Command | None, list[Command]]:
    """(the suggested next step, every other useful command)."""
    ch = f"--channel {channel}"
    if row is not None and not folder:
        tid = f"--topic-id {int(row['id'])}"
        nxt = Command("Write this idea's script", _py("make_script.py", ch, tid),
                      "Creates the project folder and marks the idea Completed.")
        return nxt, [
            Command("Preview the prompt without spending a call", _py("make_script.py", ch, tid, "--dry-run")),
            nxt,
        ]
    if not folder:
        return None, []
    path = folder_path(folder)
    run = lambda *a: _py("run_video_pipeline.py", ch, folder, *a)  # noqa: E731
    pending_3d = pending_3d_frames(path)
    stage = prog.next_stage()

    nxt: Command | None = None
    if pending_3d:
        nxt = Command(f"Publish 3D clip(s) {', '.join(pending_3d)}, then cut the video",
                      _py("make_3d_video.py", folder, "--publish", pending_3d[0]),
                      f"Build {folder}/3d_threejs/<id>/ from its plan.md first; after publishing every id run: "
                      + run("--from", "video"))
    elif stage is not None:
        start = {"Narration": "audio", "Music": "music", "Frames": "diagrams", "Talking head": "talking_head",
                 "Video": "video", "Upload pack": "upload_artifacts", "Rights check": "sanitize"}.get(stage.name)
        nxt = Command(f"Continue from {stage.name.lower()}",
                      run("--from", start) if start and start != "audio" else run(),
                      "Stages already on disk are reused." if start else "")

    others = [
        Command("Run every stage (reuses what exists)", run()),
        Command("Preview the commands only", run("--dry-run")),
        *[Command(f"Only the {s.replace('_', ' ')} stage", run("--stages", s)) for s in STAGES],
        Command("Redraw frames from the edited diagrams.json",
                _py("make_diagrams.py", folder, "--render-only", "--only", "01,02"),
                "Change the ids; then re-cut with: " + run("--from", "video")),
        Command("Ask the planner for a fresh frame plan", _py("make_diagrams.py", folder, "--replan")),
        Command("Regenerate title, description and thumbnails",
                _py("make_upload_artifacts.py", folder, ch, "--overwrite")),
    ]
    return nxt, others
