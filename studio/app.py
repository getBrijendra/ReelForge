"""Video Studio - a local UI over the channel databases and project folders.

    cd ReelForge
    ..\\.venv\\Scripts\\python.exe -m streamlit run studio\\app.py      (or double-click studio.bat)

Pages: Ideas (the queue, filters, quick edits), Project (brief, script, frames,
media, upload copy, files, runs and the commands to move it forward), Channel
(settings, hooks, rules, prompt, examples, any other table) and Activity
(pipeline runs, technique rotation). Every edit is written straight back to
the channel's SQLite file or to the project folder.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data  # noqa: E402
import pipeline_form  # noqa: E402

st.set_page_config(page_title="Video Studio", page_icon="🎬", layout="wide")
st.markdown(
    "<style>.block-container{padding-top:2.2rem;padding-bottom:3rem}"
    "[data-testid='stCaptionContainer']{line-height:1.4}</style>",
    unsafe_allow_html=True,
)

ss = st.session_state
STATE_BADGE = {"done": ("green", "✓"), "partial": ("orange", "◐"), "todo": ("gray", "○"), "skip": ("gray", "–")}
SHORT_FIELDS = {"title", "hook_type", "tone", "video_type", "language", "script_title",
                "thumbnail_text", "hook_used", "folder_name"}


# --------------------------------------------------------------------------- #
# shared pieces
# --------------------------------------------------------------------------- #


def channel() -> str:
    return ss["channel"]


def badge(text: str, color: str) -> str:
    return f":{color}-badge[{text.replace(']', ')')}]"


def fmt_dt(value) -> str:
    ts = pd.to_datetime(value, errors="coerce")
    return "" if pd.isna(ts) else ts.strftime("%d %b %Y, %H:%M")


def section_switch(options: list[str], key: str, counts: dict[str, int] | None = None) -> str:
    """Tabs that only render the open section (st.tabs renders all of them)."""
    if ss.get(key) not in options:
        ss[key] = options[0]
    counts = counts or {}
    return st.segmented_control(
        "Section", options, key=key, label_visibility="collapsed",
        format_func=lambda o: f"{o} · {counts[o]}" if counts.get(o) else o,
    ) or options[0]


def show_command(cmd: data.Command, primary: bool = False) -> None:
    st.markdown(f"**{cmd.label}**" if primary else cmd.label)
    st.code(cmd.cmd, language="powershell", wrap_lines=True)
    if cmd.hint:
        st.caption(cmd.hint)


def table_editor(table: str, key: str, *, column_config: dict | None = None,
                 column_order: list[str] | None = None, bool_cols: tuple[str, ...] = ("active",),
                 height: int | str = "auto", df: pd.DataFrame | None = None) -> None:
    """Editable grid over one table; changes are saved with one click."""
    df = data.read_table(channel(), table) if df is None else df.reset_index(drop=True)
    if "_rowid" not in df:
        st.dataframe(df, hide_index=True, width="stretch")
        st.caption("This table has no rowid, so it is shown read-only.")
        return
    for col in bool_cols:
        if col in df:
            df[col] = df[col].fillna(0).astype(int).astype(bool)
    order = column_order or [c for c in df.columns if c != "_rowid"]
    editor_key = f"{key}_{ss.get(key + '_v', 0)}"
    st.data_editor(df, key=editor_key, hide_index=True, width="stretch", num_rows="dynamic",
                   column_order=order, column_config=column_config or {}, height=height)
    changes = ss.get(editor_key, {})
    dirty = any(changes.get(k) for k in ("edited_rows", "added_rows", "deleted_rows"))
    c1, c2, c3 = st.columns([1, 1, 6])
    if c1.button("Save", key=f"{key}_save", type="primary", disabled=not dirty, icon=":material/save:"):
        try:
            up, ins, dele = data.apply_editor_changes(channel(), table, df, changes)
        except Exception as exc:  # constraint errors etc. are shown, not raised
            st.error(f"Not saved: {exc}")
        else:
            ss[key + "_v"] = ss.get(key + "_v", 0) + 1
            st.toast(f"Saved {table}: {up} updated, {ins} added, {dele} deleted", icon="✅")
            st.rerun()
    if c2.button("Discard", key=f"{key}_discard", disabled=not dirty):
        ss[key + "_v"] = ss.get(key + "_v", 0) + 1
        st.rerun()
    c3.caption("Unsaved changes" if dirty else "Edit cells directly · add rows at the bottom · select rows to delete")


def open_project(key: str) -> None:
    ss["project_key"] = key
    st.query_params["p"] = ss["_linked"] = key
    st.switch_page(PAGES["project"])


# --------------------------------------------------------------------------- #
# Ideas
# --------------------------------------------------------------------------- #


@st.dialog("New idea", width="large")
def new_idea_dialog() -> None:
    table = data.content_table(channel())
    cols = {c["name"]: c for c in data.columns(channel(), table)}
    brief = [n for n in cols if n not in data.BOOKKEEPING and n != "topic"]
    main = [n for n in ("title", "core_message", "audience_pain", "teaching") if n in brief]
    with st.form("new_idea", border=False):
        values = {"topic": st.text_area("Topic", height=70, placeholder="The idea in one line (required)")}
        for name in main:
            values[name] = st.text_area(name.replace("_", " ").capitalize(), height=70) \
                if name != "title" else st.text_input("Title")
        with st.expander("More fields"):
            for name in brief:
                if name in main:
                    continue
                if "INT" in (cols[name]["type"] or "").upper():
                    values[name] = st.number_input(name.replace("_", " ").capitalize(), value=None, step=1)
                else:
                    values[name] = st.text_input(name.replace("_", " ").capitalize())
        submitted = st.form_submit_button("Add to queue", type="primary")
    if submitted:
        topic = values["topic"].strip()
        existing = data.ideas(channel())
        if not topic:
            st.error("A topic is required.")
        elif not existing.empty and topic in set(existing["topic"]):
            st.error("That topic is already queued.")
        else:
            row = {k: (v.strip() if isinstance(v, str) else v) for k, v in values.items()}
            row = {k: v for k, v in row.items() if v not in ("", None)}
            row.update(created_at=data.now(), Completed=0, pipeline_status="pending")
            new_id = data.insert_row(channel(), table, row)
            st.toast(f"Idea #{new_id} queued", icon="💡")
            st.rerun()


def page_ideas() -> None:
    df = data.ideas(channel())
    h1, h2, h3 = st.columns([6, 1.3, 1.3], vertical_alignment="bottom")
    h1.title("Ideas")
    if h2.button("New idea", icon=":material/add:", type="primary", width="stretch"):
        new_idea_dialog()
    with h3.popover("Commands", icon=":material/terminal:", width="stretch"):
        st.caption("Run from `ReelForge` in PowerShell.")
        for cmd in data.channel_commands(channel()):
            show_command(cmd)
    if df.empty:
        st.info(f"No ideas yet in `{data.content_table(channel())}`. Add one with **New idea**.")
        return

    order = ["Queued", "Scripted", "Running", "Paused", "Failed", "Done"]
    counts = df["status"].value_counts()
    status_opts = ["All"] + [s for s in order if counts.get(s)]
    status = st.segmented_control(
        "Status", status_opts, default="All", key="ideas_status", label_visibility="collapsed",
        format_func=lambda s: f"All · {len(df)}" if s == "All" else f"{data.STATUS_ICON[s]} {s} · {counts[s]}",
    ) or "All"

    f1, f2, f3, f4 = st.columns([3, 2, 2, 1.6])
    query = f1.text_input("Search", placeholder="topic, title, notes, folder…", icon=":material/search:")
    dates = f2.date_input("Created between", value=(), format="YYYY-MM-DD")
    folders = sorted(x for x in df["folder_name"].unique() if x)
    picked = f3.multiselect("Project", folders, placeholder="Any project id")
    sort = f4.selectbox("Sort", ["Newest", "Recently updated", "Priority", "Oldest"])

    view = df
    if status != "All":
        view = view[view["status"] == status]
    if query:
        hay = view.drop(columns=[c for c in view.columns if c.endswith("_dt")]).astype(str) \
                  .agg(" ".join, axis=1).str.lower()
        view = view[hay.str.contains(query.lower(), regex=False)]
    if len(dates) == 2:
        start, end = pd.Timestamp(dates[0]), pd.Timestamp(dates[1]) + pd.Timedelta(days=1)
        view = view[(view["created_at_dt"] >= start) & (view["created_at_dt"] < end)]
    if picked:
        view = view[view["folder_name"].isin(picked)]
    by = {"Newest": ("created_at_dt", False), "Oldest": ("created_at_dt", True),
          "Recently updated": ("pipeline_updated_at_dt", False), "Priority": ("priority", False)}[sort]
    view = view.sort_values([by[0], "id"], ascending=[by[1], False], na_position="last").reset_index(drop=True)

    if st.toggle("Quick edit", help="Reorder priorities, rename or re-queue ideas in place."):
        table_editor(
            data.content_table(channel()), "ideas_quick", df=view, bool_cols=("Completed",),
            column_order=[c for c in ("id", "priority", "topic", "title", "video_type", "Completed",
                                      "pipeline_status") if c in view],
            column_config={
                "id": st.column_config.NumberColumn("#", disabled=True, width="small"),
                "priority": st.column_config.NumberColumn("Priority", step=1, width="small"),
                "topic": st.column_config.TextColumn("Topic", width="large", required=True),
                "video_type": st.column_config.SelectboxColumn("Type", options=["shorts", "full_length"],
                                                               width="small"),
                "Completed": st.column_config.CheckboxColumn("Scripted", help="Unticked = back in the queue"),
                "pipeline_status": st.column_config.SelectboxColumn("Pipeline", options=data.PIPELINE_STATUSES),
            },
        )
        return

    show = pd.DataFrame({
        "#": view["id"],
        "Status": [f"{data.STATUS_ICON.get(s, '')} {s}" for s in view["status"]],
        "Idea": view["display_title"],
        "Type": [data.text(t) or "shorts" for t in view.get("video_type", [None] * len(view))],
        "Project": view["folder_name"],
        "Progress": [data.progress(data.folder_path(f)).ratio if f and data.folder_path(f).is_dir() else None
                     for f in view["folder_name"]],
        "Priority": view.get("priority"),
        "Created": view["created_at_dt"],
        "Updated": view.get("pipeline_updated_at_dt"),
    })
    st.caption(f"{len(view)} of {len(df)} ideas · select a row to preview")
    event = st.dataframe(
        show, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
        key="ideas_table", height=min(38 + 35 * len(show), 560),
        column_config={
            "#": st.column_config.NumberColumn(width="small"),
            "Idea": st.column_config.TextColumn(width="large"),
            "Type": st.column_config.TextColumn(width="small", help="shorts or full_length"),
            "Project": st.column_config.TextColumn(width="medium", help="Project folder (blank = no script yet)"),
            "Progress": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent", width="small",
                                                     help="Stages found on disk; empty when the folder is gone"),
            "Priority": st.column_config.NumberColumn(width="small"),
            "Created": st.column_config.DatetimeColumn(format="D MMM YYYY"),
            "Updated": st.column_config.DatetimeColumn(format="D MMM, HH:mm"),
        },
    )
    if event.selection.rows:
        row = view.iloc[event.selection.rows[0]]
        with st.container(border=True):
            a, b = st.columns([5, 1.3], vertical_alignment="top")
            a.markdown(f"#### {row['display_title']}")
            a.markdown(badge(row["status"], data.STATUS_COLOR.get(row["status"], "gray")) +
                       f"  #{row['id']} · {row['folder_name'] or 'no folder yet'} · created {fmt_dt(row['created_at'])}")
            if b.button("Open project", icon=":material/arrow_forward:", type="primary", width="stretch"):
                open_project(f"idea:{int(row['id'])}")
            for col in ("topic", "core_message", "takeaway_action"):
                if data.text(row.get(col)) and data.text(row.get(col)) != row["display_title"]:
                    a.markdown(f"**{col.replace('_', ' ').capitalize()}** — {row[col]}")


# --------------------------------------------------------------------------- #
# Project
# --------------------------------------------------------------------------- #


def project_choices(df: pd.DataFrame) -> tuple[list[str], dict[str, str]]:
    keys, labels = [], {}
    if not df.empty:
        for r in df.sort_values("id", ascending=False).to_dict("records"):
            k = f"idea:{int(r['id'])}"
            keys.append(k)
            icon = data.STATUS_ICON.get(r["status"], "")
            labels[k] = f"{icon} #{r['id']} · {r['display_title'][:80]}" + (f"  —  {r['folder_name']}" if r["folder_name"] else "")
    linked = set(df["folder_name"]) if not df.empty else set()
    for f in data.project_folders():
        if f not in linked:
            keys.append(f"folder:{f}")
            labels[f"folder:{f}"] = f"📁 {f}  (no idea row)"
    return keys, labels


def page_project() -> None:
    df = data.ideas(channel())
    keys, labels = project_choices(df)
    if not keys:
        st.info("No ideas or project folders yet.")
        return
    linked = st.query_params.get("p")          # /project?p=idea:15 is a bookmarkable link
    if linked in keys and linked != ss.get("_linked"):
        ss["project_key"] = ss["_linked"] = linked
    if ss.get("project_key") in keys:
        ss["_project_pick"] = ss["project_key"]
    key = st.selectbox("Project", keys, key="_project_pick", format_func=labels.get,
                       label_visibility="collapsed",
                       on_change=lambda: ss.update(project_key=ss["_project_pick"]))
    ss["project_key"] = key

    kind, ident = key.split(":", 1)
    row = data.idea(channel(), int(ident)) if kind == "idea" else None
    folder_name = (row or {}).get("folder_name") or (ident if kind == "folder" else None)
    folder = data.folder_path(folder_name) if folder_name else None
    if folder is not None and not folder.is_dir():
        folder = None
    prog = data.progress(folder)

    # ---- header -------------------------------------------------------------
    title = next((str(v) for v in ((row or {}).get("script_title"), (row or {}).get("title"),
                                   (row or {}).get("topic")) if v), folder_name or "")
    st.header(title)
    meta = []
    if row:
        status = data.status_label(row.get("Completed"), row.get("pipeline_status"))
        meta.append(badge(f"{data.STATUS_ICON[status]} {status}", data.STATUS_COLOR[status]))
        meta.append(f"#{row['id']}")
    meta.append(f"`{folder_name}`" if folder_name else "no folder yet")
    if row and row.get("created_at"):
        meta.append(f"created {fmt_dt(row['created_at'])}")
    if row and row.get("pipeline_updated_at"):
        meta.append(f"updated {fmt_dt(row['pipeline_updated_at'])}")
    st.markdown(" · ".join(meta))
    st.markdown(" ".join(
        badge(f"{STATE_BADGE[s.state][1]} {s.name}" + (f" · {s.detail}" if s.detail else ""), STATE_BADGE[s.state][0])
        for s in prog.stages))
    if row and row.get("pipeline_error"):
        with st.expander("Last pipeline error", icon="⚠️"):
            st.code(row["pipeline_error"], wrap_lines=True)

    nxt, others = data.project_commands(channel(), row, folder_name if folder else None, prog)
    if nxt:
        with st.container(border=True):
            show_command(nxt, primary=True)

    # ---- sections -----------------------------------------------------------
    frames = data.frames(folder) if folder else []
    sections = (["Brief", "Settings"] if row else []) + ["Script"]
    if folder:
        sections += ["Frames", "Media", "Upload", "Files"]
    sections += ["Runs", "Commands"]
    section = section_switch(sections, "project_section", {"Frames": len(frames)})
    st.write("")
    {
        "Brief": lambda: section_brief(row),
        "Settings": lambda: pipeline_form.editor(
            channel(), row, lambda text: data.update_row(channel(), data.content_table(channel()),
                                                         int(row["id"]), {"pipeline_settings": text})),
        "Script": lambda: section_script(row, folder),
        "Frames": lambda: section_frames(folder, frames, folder_name),
        "Media": lambda: section_media(folder),
        "Upload": lambda: section_upload(folder),
        "Files": lambda: section_files(folder),
        "Runs": lambda: section_runs(row, folder_name),
        "Commands": lambda: section_commands(nxt, others),
    }[section]()


def field_input(name: str, value, col_type: str, key: str):
    label = name.replace("_", " ").capitalize()
    if "INT" in (col_type or "").upper():
        v = None if value is None or pd.isna(value) else int(value)
        return st.number_input(label, value=v, step=1, key=key)
    text = "" if value is None or (not isinstance(value, str) and pd.isna(value)) else str(value)
    if name in SHORT_FIELDS:
        return st.text_input(label, text, key=key)
    return st.text_area(label, text, key=key, height=max(68, min(300, 24 * (len(text) // 70 + text.count("\n") + 1))))


def changed(old, new) -> bool:
    norm = lambda v: None if v is None or (not isinstance(v, (str, int, float)) or (isinstance(v, float) and pd.isna(v))) or v == "" else v  # noqa: E731
    return norm(old) != norm(new)


def section_brief(row: dict) -> None:
    table = data.content_table(channel())
    cols = data.columns(channel(), table)
    brief = [c for c in cols if c["name"] not in data.BOOKKEEPING]
    rid = int(row["id"])
    with st.form(f"brief_{rid}", border=False):
        values = {}
        for i in range(0, len(brief), 2):
            for col, c in zip(st.columns(2), brief[i:i + 2]):
                with col:
                    values[c["name"]] = field_input(c["name"], row.get(c["name"]), c["type"], f"b_{rid}_{c['name']}")
        saved = st.form_submit_button("Save brief", type="primary", icon=":material/save:")
    if saved:
        diff = {k: (v.strip() if isinstance(v, str) else v) for k, v in values.items() if changed(row.get(k), v)}
        if "topic" in diff and not diff["topic"]:
            st.error("The topic cannot be empty.")
        elif diff:
            data.update_row(channel(), table, rid, {k: (v if v != "" else None) for k, v in diff.items()})
            st.toast(f"Saved {len(diff)} field(s)", icon="✅")
            st.rerun()
        else:
            st.toast("Nothing changed")

    with st.expander("Status", icon=":material/flag:"):
        with st.form(f"pipe_{rid}", border=False):
            a, b, c = st.columns([1, 1, 2])
            completed = a.toggle("Script written", bool(row.get("Completed")),
                                 help="Off puts the idea back in make_script's queue.")
            cur = row.get("pipeline_status") or "pending"
            pstatus = b.selectbox("Pipeline status", data.PIPELINE_STATUSES,
                                  index=data.PIPELINE_STATUSES.index(cur) if cur in data.PIPELINE_STATUSES else 0)
            folder_name = c.text_input("Folder", row.get("folder_name") or "")
            ok = st.form_submit_button("Save", type="primary")
        st.caption("Pipeline settings (voice, frame types, theme, ...) are in the **Settings** section.")
        if ok:
            values = {"Completed": int(completed), "pipeline_status": pstatus,
                      "folder_name": folder_name.strip() or None}
            diff = {k: v for k, v in values.items() if changed(row.get(k), v)}
            if diff:
                data.update_row(channel(), table, rid, diff)
                st.toast("Saved", icon="✅")
                st.rerun()


def section_script(row: dict | None, folder: Path | None) -> None:
    file_text = data.read_text(folder / "script.txt") if folder else ""
    db_text = (row or {}).get("final_script") or ""
    if folder:
        for name, label in (("narration_with_music.wav", "Narration + music"), ("audio_output.wav", "Narration")):
            if (folder / name).is_file():
                st.caption(f"🔊 {label}")
                st.audio(str(folder / name))
                break
    if row:
        bits = [f"**{k.replace('_', ' ').capitalize()}:** {row[k]}" for k in ("script_title", "thumbnail_text", "hook_used") if row.get(k)]
        if bits:
            st.markdown(" · ".join(bits))
    if not file_text and not db_text:
        st.info("No script yet — see the next-step command above.")
        return
    source = "script.txt" if file_text else "database"
    if file_text and db_text and file_text.strip() != db_text.strip():
        st.warning("script.txt and the database copy differ. The pipeline reads script.txt.")
        source = st.radio("Show", ["script.txt", "database"], horizontal=True)
    text = file_text if source == "script.txt" else db_text
    edited = st.text_area("Script", text, height=460, label_visibility="collapsed", key=f"script_{source}_{folder}_{(row or {}).get('id')}")
    words = len(edited.split())
    targets = [t for t in ("script.txt" if folder else None, "database" if row else None) if t]
    a, b, c = st.columns([1.2, 2.5, 3], vertical_alignment="center")
    a.caption(f"{words} words · ~{words / 2.5:.0f}s spoken")
    if b.button(f"Save to {' + '.join(targets)}", type="primary", disabled=edited == text and file_text.strip() == db_text.strip() or not targets, icon=":material/save:"):
        if folder:
            data.write_text(folder / "script.txt", edited.rstrip() + "\n")
        if row:
            data.update_row(channel(), data.content_table(channel()), int(row["id"]), {"final_script": edited.rstrip()})
        st.toast("Script saved", icon="✅")
        st.rerun()
    audio = folder / "audio_output.wav" if folder else None
    if audio and audio.is_file():
        if c.button("Re-record narration on next run", icon=":material/mic:",
                    help="The audio stage reuses audio_output.wav while it exists. This renames it to "
                         "audio_output.prev.wav (and the mix to *.prev.wav) so the next run records afresh."):
            for name in ("audio_output.wav", "narration_with_music.wav"):
                p = folder / name
                if p.is_file():
                    p.replace(p.with_name(p.stem + ".prev.wav"))
            st.toast("Old narration moved aside; run the pipeline to re-record.", icon="🎙️")
            st.rerun()


@st.dialog("Frame", width="large")
def frame_dialog(folder: Path, index: int, folder_name: str) -> None:
    plan = data.read_json(folder / "diagrams.json")
    frame = plan["frames"][index]
    fid = str(frame.get("id"))
    media = data.frame_media(folder, fid)
    st.markdown(f"### {fid} · {frame.get('title') or ''}")
    st.caption(" · ".join(str(x) for x in (frame.get("type"), f"{frame.get('seconds', '?')}s",
                                          frame.get("motion"), frame.get("entrance")) if x))
    left, right = st.columns([1, 1.4])
    with left:
        if "clip" in media:
            st.video(str(media["clip"]), loop=True, autoplay=True, muted=True)
        elif "still" in media:
            st.image(str(media["still"]))
        else:
            st.info("Not rendered yet.")
    with right:
        with st.form(f"frame_{fid}", border=False):
            edits = {}
            for k in ("kicker", "title", "subtitle", "caption"):
                if k in frame:
                    edits[k] = st.text_input(k.capitalize(), frame.get(k) or "")
            edits["narration"] = st.text_area("Narration", frame.get("narration") or "", height=130)
            with st.expander("Full frame JSON"):
                raw = st.text_area("JSON", json.dumps(frame, ensure_ascii=False, indent=2), height=260,
                                   label_visibility="collapsed")
            saved = st.form_submit_button("Save to diagrams.json", type="primary")
    if saved:
        try:
            new = json.loads(raw)
        except ValueError as exc:
            st.error(f"Invalid JSON: {exc}")
            return
        new.update({k: v for k, v in edits.items() if v != (frame.get(k) or "")})
        plan["frames"][index] = new
        data.write_json(folder / "diagrams.json", plan)
        st.success("Saved. Redraw this frame, then re-cut the video:")
        st.code(f"{data.PYTHON} make_diagrams.py {folder_name} --render-only --only {fid}\n"
                f"{data.PYTHON} run_video_pipeline.py --channel {channel()} {folder_name} --from video",
                language="powershell")


def section_frames(folder: Path, frames: list[dict], folder_name: str) -> None:
    if not frames:
        st.info("No frame plan yet (diagrams.json). It is written by the diagrams stage.")
        return
    types = pd.Series([f.get("type", "?") for f in frames]).value_counts()
    a, b = st.columns([4, 1.4], vertical_alignment="center")
    chosen = a.pills("Type", list(types.index), selection_mode="multi", label_visibility="collapsed",
                     format_func=lambda t: f"{t} · {types[t]}", key=f"ftypes_{folder_name}")
    only_missing = b.toggle("Only unrendered")
    total = sum(float(f.get("seconds") or 0) for f in frames)
    st.caption(f"{len(frames)} frames · {total:.0f}s planned · open a frame to play its clip or edit its text")
    shown = [(i, f) for i, f in enumerate(frames)
             if (not chosen or f.get("type") in chosen)
             and (not only_missing or not data.frame_media(folder, str(f.get("id"))))]
    per_row = 5
    for start in range(0, len(shown), per_row):
        cols = st.columns(per_row)
        for col, (i, f) in zip(cols, shown[start:start + per_row]):
            fid = str(f.get("id"))
            media = data.frame_media(folder, fid)
            with col.container(border=True):
                if "still" in media:
                    st.image(str(media["still"]), width="stretch")
                else:
                    st.markdown(badge("not rendered", "orange"))
                st.markdown(f"**{fid}** · {f.get('type')} · {float(f.get('seconds') or 0):.1f}s"
                            + (" · 🎞" if "clip" in media else ""))
                st.caption((f.get("title") or f.get("caption") or "")[:70])
                if st.button("Open", key=f"open_{fid}", width="stretch"):
                    frame_dialog(folder, i, folder_name)


def section_media(folder: Path) -> None:
    video = folder / "video.mp4"
    left, right = st.columns([1, 1.6], gap="large")
    with left:
        st.subheader("Final video")
        if video.is_file():
            st.video(str(video))
            st.caption(f"{data.human_size(video.stat().st_size)} · {fmt_dt(datetime.fromtimestamp(video.stat().st_mtime))}")
        else:
            st.info("Not cut yet.")
    with right:
        st.subheader("Sound")
        audio_names = {"audio_output.wav": "Narration", "background_music.wav": "Music bed",
                       "narration_with_music.wav": "Narration + music", "soundtrack_sfx.wav": "Sound effects"}
        files = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".wav", ".mp3", ".m4a", ".ogg"))
        if not files:
            st.info("No audio yet.")
        for p in files:
            secs = data.wav_seconds(p) if p.suffix.lower() == ".wav" else None
            st.caption(f"**{audio_names.get(p.name, p.name)}** · {p.name}" + (f" · {secs:.1f}s" if secs else ""))
            st.audio(str(p))
        extra = [p for p in folder.glob("*.mp4") if p.name != "video.mp4"]
        if extra:
            st.subheader("Other clips")
            for p in extra:
                with st.expander(p.name):
                    st.video(str(p))
    inspo = sorted(p for p in (folder / "inspirations").rglob("*")
                   if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")) if (folder / "inspirations").is_dir() else []
    if inspo:
        st.subheader("Inspirations")
        cols = st.columns(6)
        for i, p in enumerate(inspo):
            cols[i % 6].image(str(p), caption=f"{p.parent.name}/{p.name}", width="stretch")


def section_upload(folder: Path) -> None:
    path = folder / "upload_artifacts.json"
    thumbs = sorted(folder.glob("thumbnail*.png"))
    art = data.read_json(path)
    side, main = st.columns([1, 2.4], gap="large")
    with side:
        st.caption("Thumbnails (A/B test)")
        if not thumbs:
            st.info("None yet.")
        cols = st.columns(2)
        for i, p in enumerate(thumbs):
            cols[i % 2].image(str(p), caption=p.name, width="stretch")
    if not isinstance(art, dict):
        main.info("No upload_artifacts.json yet — it is written by the upload_artifacts stage.")
        return
    with main:
        upload_form(path, art)


def upload_form(path: Path, art: dict) -> None:
    as_list = lambda v: ", ".join(v) if isinstance(v, list) else (v or "")  # noqa: E731
    with st.form("upload_copy", border=False):
        title = st.text_input("Title", art.get("title") or "", max_chars=100)
        options = [o.get("title") if isinstance(o, dict) else str(o) for o in art.get("title_options") or []]
        if options:
            st.caption("Alternatives: " + "  ·  ".join(f"“{o}”" for o in options if o != title))
        description = st.text_area("Description", art.get("description") or "", height=220)
        pinned = st.text_area("Pinned comment", art.get("pinned_comment") or "", height=70)
        a, b = st.columns(2)
        hashtags = a.text_area("Hashtags (comma separated)", as_list(art.get("hashtags")), height=80)
        tags = b.text_area("Tags (comma separated)", as_list(art.get("tags")), height=80)
        saved = st.form_submit_button("Save upload copy", type="primary", icon=":material/save:")
    if saved:
        split = lambda s: [x.strip() for x in s.split(",") if x.strip()]  # noqa: E731
        art.update(title=title.strip(), description=description, pinned_comment=pinned,
                   hashtags=split(hashtags), tags=split(tags))
        data.write_json(path, art)
        st.toast("upload_artifacts.json saved", icon="✅")
        st.rerun()
    tag_chars = len(",".join(art.get("tags") or []))
    st.caption(f"Title {len(art.get('title') or '')}/100 · tags {tag_chars}/500 characters")
    for k in ("upload", "related_video", "thumbnail", "meta"):
        if art.get(k):
            with st.expander(k.replace("_", " ").capitalize()):
                st.json(art[k], expanded=2)


def section_files(folder: Path) -> None:
    files = [p for p in folder.rglob("*") if p.is_file()]
    editable = sorted(p for p in files if p.parent == folder and p.suffix.lower() in (".txt", ".json", ".md")
                      and p.name != "script.txt" and p.stat().st_size < 1_000_000)
    if editable:
        pick = st.selectbox("Edit a file", editable, format_func=lambda p: p.name)
        text = data.read_text(pick)
        new = st.text_area(pick.name, text, height=360, key=f"file_{pick}", label_visibility="collapsed")
        if st.button("Save file", type="primary", disabled=new == text, icon=":material/save:"):
            if pick.suffix.lower() == ".json":
                try:
                    json.loads(new)
                except ValueError as exc:
                    st.error(f"Not saved, invalid JSON: {exc}")
                    return
            data.write_text(pick, new)
            st.toast(f"{pick.name} saved", icon="✅")
            st.rerun()
    with st.expander(f"All files · {len(files)}"):
        st.dataframe(pd.DataFrame([{
            "File": str(p.relative_to(folder)).replace("\\", "/"),
            "Size": data.human_size(p.stat().st_size),
            "Modified": datetime.fromtimestamp(p.stat().st_mtime),
        } for p in sorted(files)]), hide_index=True, width="stretch",
            column_config={"Modified": st.column_config.DatetimeColumn(format="D MMM, HH:mm")})


def section_runs(row: dict | None, folder_name: str | None) -> None:
    if "pipeline_runs" not in data.tables(channel()):
        st.info("No pipeline_runs table in this database.")
        return
    runs = data.read_table(channel(), "pipeline_runs", "WHERE content_id = ? OR folder_name = ? ORDER BY id DESC",
                           ((row or {}).get("id"), folder_name))
    if runs.empty:
        st.info("The pipeline has not run for this project yet.")
        return
    st.dataframe(runs.drop(columns=["_rowid"]), hide_index=True, width="stretch")


def section_commands(nxt: data.Command | None, others: list[data.Command]) -> None:
    st.caption("Run from `ReelForge` in PowerShell. Every command reuses what is already on disk unless it says otherwise.")
    for cmd in others:
        show_command(cmd)


# --------------------------------------------------------------------------- #
# Channel
# --------------------------------------------------------------------------- #


def long_text_editor(table: str, text_col: str, title_col: str) -> None:
    """For tables whose rows are documents (prompt, examples): pick, edit, save."""
    df = data.read_table(channel(), table, "ORDER BY id DESC")
    if df.empty:
        st.info(f"`{table}` is empty.")
    options = [None] + list(df["_rowid"])
    label = lambda rid: "＋ New" if rid is None else (  # noqa: E731
        f"{'🟢' if df.set_index('_rowid').loc[rid].get('active') else '⚪'} "
        f"#{rid} · {df.set_index('_rowid').loc[rid].get(title_col) or '(untitled)'}")
    rid = st.selectbox("Entry", options, index=1 if len(options) > 1 else 0, format_func=label, key=f"pick_{table}")
    cur = {} if rid is None else df.set_index("_rowid").loc[rid].to_dict()
    with st.form(f"doc_{table}_{rid}", border=False):
        a, b = st.columns([4, 1], vertical_alignment="bottom")
        name = a.text_input(title_col.capitalize(), cur.get(title_col) or "")
        active = b.toggle("Active", bool(cur.get("active", 1)))
        body = st.text_area(text_col.capitalize(), cur.get(text_col) or "", height=420)
        notes = st.text_input("Notes", cur.get("notes") or "") if "notes" in df.columns or not cur else None
        saved = st.form_submit_button("Save" if rid is not None else "Add", type="primary")
    if saved:
        if not body.strip():
            st.error(f"{text_col} cannot be empty.")
            return
        values = {title_col: name.strip() or None, text_col: body, "active": int(active)}
        if notes is not None:
            values["notes"] = notes or None
        if "created_at" in df.columns and rid is None:
            values["created_at"] = data.now()
        if rid is None:
            data.insert_row(channel(), table, values)
        else:
            data.update_row(channel(), table, rid, values)
        st.toast("Saved", icon="✅")
        st.rerun()
    if table == "script_system_prompt":
        st.caption("The newest active prompt is used; an empty table falls back to the built-in prompt in make_script.py.")
    else:
        st.caption("The newest active example goes into the script prompt as the house style.")


def page_channel() -> None:
    st.title("Channel")
    have = set(data.tables(channel()))
    sections = [s for s, t in (("Settings", "channel_settings"), ("Hooks", "allowed_hooks"),
                               ("Rules", "script_constraints"), ("System prompt", "script_system_prompt"),
                               ("Examples", "script_examples")) if t in have] + ["All tables"]
    section = section_switch(sections, "channel_section")
    if section == "Settings":
        table_editor("channel_settings", "t_settings", bool_cols=(), column_config={
            "key": st.column_config.TextColumn("Key", required=True),
            "value": st.column_config.TextColumn("Value", width="large"),
            "notes": st.column_config.TextColumn("Notes"),
        }, height=640)
    elif section == "Hooks":
        table_editor("allowed_hooks", "t_hooks", column_config={
            "id": st.column_config.NumberColumn("#", disabled=True, width="small"),
            "pattern": st.column_config.TextColumn(width="large"),
            "example": st.column_config.TextColumn(width="large"),
            "weight": st.column_config.NumberColumn(step=1, width="small"),
            "active": st.column_config.CheckboxColumn(width="small"),
        })
        st.caption("The script writer may only open with an active hook; weight biases the rotation.")
    elif section == "Rules":
        table_editor("script_constraints", "t_rules", column_config={
            "id": st.column_config.NumberColumn("#", disabled=True, width="small"),
            "kind": st.column_config.SelectboxColumn(options=["rule", "avoid", "style"], width="small"),
            "text": st.column_config.TextColumn(width="large", required=True),
            "active": st.column_config.CheckboxColumn(width="small"),
        }, height=600)
    elif section == "System prompt":
        long_text_editor("script_system_prompt", "prompt", "name")
    elif section == "Examples":
        long_text_editor("script_examples", "script", "title")
    else:
        table = st.selectbox("Table", sorted(have))
        if table == data.content_table(channel()):
            st.caption("Tip: the Ideas and Project pages are friendlier for this table.")
        elif table in ("pipeline_runs", "technique_log", "technique_usage"):
            st.caption("Written by the pipeline — edit only to correct mistakes.")
        table_editor(table, f"t_any_{table}", height=560)
    with st.expander("Seed & schema commands", icon=":material/terminal:"):
        for cmd in data.channel_commands(channel())[-2:]:
            show_command(cmd)


# --------------------------------------------------------------------------- #
# Activity
# --------------------------------------------------------------------------- #


def page_activity() -> None:
    st.title("Activity")
    have = set(data.tables(channel()))
    section = section_switch(["Pipeline runs", "Technique rotation"], "activity_section")
    if section == "Pipeline runs":
        if "pipeline_runs" not in have:
            st.info("No pipeline_runs table yet.")
            return
        runs = data.read_table(channel(), "pipeline_runs", "ORDER BY id DESC").drop(columns=["_rowid"])
        runs["started"] = pd.to_datetime(runs["started_at"], errors="coerce")
        a, b, c = st.columns(3)
        folders = a.multiselect("Project", sorted(runs["folder_name"].dropna().unique()), placeholder="Any")
        statuses = b.multiselect("Status", sorted(runs["status"].dropna().unique()), placeholder="Any")
        dates = c.date_input("Started between", value=(), format="YYYY-MM-DD")
        if folders:
            runs = runs[runs["folder_name"].isin(folders)]
        if statuses:
            runs = runs[runs["status"].isin(statuses)]
        if len(dates) == 2:
            runs = runs[(runs["started"] >= pd.Timestamp(dates[0])) &
                        (runs["started"] < pd.Timestamp(dates[1]) + pd.Timedelta(days=1))]
        st.dataframe(runs.drop(columns=["started"]), hide_index=True, width="stretch", height=560)
    else:
        if "technique_usage" not in have:
            st.info("No technique_usage table yet — it is created on the first script.")
            return
        usage = data.read_table(channel(), "technique_usage").drop(columns=["_rowid"])
        cats = sorted(usage["category"].unique())
        cat = st.pills("Category", cats, default=cats[0] if cats else None, label_visibility="collapsed")
        left, right = st.columns([1.3, 1])
        with left:
            st.caption("Usage — the rotation avoids what the last episodes used")
            st.dataframe(usage[usage["category"] == cat].drop(columns=["category"])
                         .sort_values("last_used_at", ascending=False), hide_index=True, width="stretch")
        with right:
            if "technique_log" in have:
                st.caption("Recent picks")
                log = data.read_table(channel(), "technique_log", "WHERE category = ? ORDER BY id DESC LIMIT 30", (cat,))
                st.dataframe(log[["name", "folder_name", "used_at"]], hide_index=True, width="stretch")


# --------------------------------------------------------------------------- #
# app
# --------------------------------------------------------------------------- #

PAGES = {
    "ideas": st.Page(page_ideas, title="Ideas", icon=":material/lightbulb:", url_path="ideas", default=True),
    "project": st.Page(page_project, title="Project", icon=":material/movie:", url_path="project"),
    "channel": st.Page(page_channel, title="Channel", icon=":material/tune:", url_path="channel"),
    "activity": st.Page(page_activity, title="Activity", icon=":material/history:", url_path="activity"),
}

nav = st.navigation(list(PAGES.values()))
with st.sidebar:
    chans = data.channels()
    if not chans:
        st.error("No channel database in ReelForge/db/. Create one with setup_db.py.")
        st.stop()
    if ss.get("channel") not in chans:
        ss["channel"] = chans[0]
    st.selectbox("Channel", chans, key="channel", on_change=lambda: ss.pop("project_key", None))
    st.caption(f"`db/{channel()}.sqlite3`")
    if st.button("Reload from disk", icon=":material/refresh:", width="stretch",
                 help="Pick up changes the pipeline made while this page was open."):
        st.rerun()
nav.run()
