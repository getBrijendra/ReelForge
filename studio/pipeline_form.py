"""Chip-and-toggle editor for an idea's pipeline_settings.

The pipeline reads a row's pipeline_settings JSON as an override on top of
run_video_pipeline DEFAULTS (+ the channel's pipeline_settings and brand + that
folder's PROJECTS entry). This form shows every setting with its current effective value, and
saves only what differs from that base, so the stored JSON stays small and a
later change to DEFAULTS still reaches projects that never touched the field.

The field list below says how each setting is edited; the option lists come
from the pipeline modules themselves (voices, themes, frame types, ...) and the
help text is the comment next to the key in run_video_pipeline.DEFAULTS.
"""

from __future__ import annotations

import ast
import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import streamlit as st

import data

ROOT = data.PIPELINE_ROOT
ss = st.session_state
AUTO = "∅auto"          # stands for None in a chip/select list


def _const(module: str, name: str, fallback):
    """A literal constant from a pipeline module, read without importing it
    (make_diagrams etc. take most of a second to import)."""
    try:
        tree = ast.parse((ROOT / f"{module}.py").read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return fallback
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, ast.AnnAssign) else [])
        if getattr(node, "value", None) is not None and any(isinstance(t, ast.Name) and t.id == name for t in targets):
            try:
                return ast.literal_eval(node.value)
            except ValueError:
                return fallback
    return fallback


@st.cache_resource
def _sources() -> dict[str, Any]:
    import run_video_pipeline as rvp
    import themes
    import transitions
    import voices
    return {
        "rvp": rvp,
        "voices": voices.VOICES,
        "languages": voices.LANGUAGES,
        "styles": list(voices.STYLE_PRESETS),
        "themes": list(themes.THEMES),
        "backgrounds": list(themes.TEXTURES),
        "pools": sorted(transitions.TRANSITION_POOLS),
        "transitions": sorted(transitions.TRANSITION_NAMES),
        "frame_types": list(_const("make_diagrams", "FRAME_TYPES", ())),
        "moods": list(_const("make_background_music", "PUBLIC_MOODS", ("auto",))),
        "instruments": list(_const("make_background_music", "INSTRUMENTS", ())),
        "strategies": list(_const("make_upload_artifacts", "THUMBNAIL_STRATEGIES", ("random",))),
        "help": _default_comments(),
    }


def _default_comments() -> dict[tuple[str, str], str]:
    """{(stage, key): comment} from the DEFAULTS block of run_video_pipeline.py."""
    try:
        lines = (ROOT / "run_video_pipeline.py").read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out: dict[tuple[str, str], str] = {}
    stage = last = None
    inside = False
    for line in lines:
        if line.startswith("DEFAULTS = {"):
            inside = True
            continue
        if not inside:
            continue
        if line.startswith("}"):
            break
        if m := re.match(r'^ {4}"(\w+)": \{', line):
            stage, last = m.group(1), None
        elif stage and (m := re.match(r'^ {8}"(\w+)":[^#]*?(?:#\s?(.*))?$', line)):
            last = (stage, m.group(1))
            out[last] = (m.group(2) or "").strip()
        elif last and (m := re.match(r"^\s{20,}#\s?(.*)$", line)):
            out[last] = (out[last] + " " + m.group(1).strip()).strip()
        else:
            last = None
    return out


# --------------------------------------------------------------------------- #
# what each setting looks like
# --------------------------------------------------------------------------- #


@dataclass
class Field:
    key: str
    kind: str                      # toggle chips multi select number text arc instruments
    label: str = ""
    options: Any = ()              # list, or the name of a _sources() list
    nullable: bool = False
    auto: str = "Auto"             # how None is shown
    fmt: Callable[[Any], str] | None = None
    integer: bool = False
    lo: float | None = None
    hi: float | None = None
    step: float | None = None
    extra: dict = field(default_factory=dict)


def _num(key, label="", *, integer=False, lo=None, hi=None, step=None, nullable=False, auto="auto"):
    return Field(key, "number", label, nullable=nullable, auto=auto, integer=integer, lo=lo, hi=hi,
                 step=step if step is not None else (1 if integer else 0.05))


PROVIDERS = ["openai", "gemini"]
QUALITY = ["low", "medium", "high"]
ASPECTS = ["9:16", "16:9", "1:1", "4:5", "3:4"]

SCHEMA: dict[str, list[Field]] = {
    "audio": [
        Field("voice", "select", options="voices"),
        Field("language", "select", options="languages", nullable=True, auto="Auto-detect"),
        Field("style", "chips", "Style preset", options="styles", nullable=True, auto="None (use instruct)"),
        Field("instruct", "text", "Delivery direction (replaces style)", nullable=True, extra={"area": True}),
        Field("model", "chips", options=["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"],
              nullable=True, auto="Default"),
        Field("fallback_model", "chips", "Fallback model (last retry after an empty answer)",
              options=["gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts",
                       "gemini-2.5-pro-preview-tts"],
              nullable=True, auto="Same model"),
        _num("temperature", lo=0.0, hi=2.0, step=0.1, nullable=True, auto="model default"),
        _num("seed", integer=True, nullable=True, auto="random"),
        _num("chunk_chars", "Chunk chars", integer=True, lo=0, step=100),
        _num("gap_ms", "Gap between chunks (ms)", integer=True, lo=0, step=50),
        _num("retries", integer=True, lo=1, hi=10),
        Field("skip_if_exists", "toggle", "Reuse existing narration"),
        Field("keep_silence", "toggle", "Keep silent tail"),
    ],
    "music": [
        Field("energy", "chips", options=["energetic", "calm"]),
        Field("mood", "chips", options="moods"),
        Field("emotion_arc", "arc", "Emotion arc (in order, overrides mood)", options="moods"),
        Field("instruments", "instruments", options="instruments"),
        _num("volume", lo=0.0, hi=1.0, nullable=True, auto="0.35"),
        _num("duck_db", "Duck under speech (dB)", lo=0.0, hi=30.0, step=1.0, nullable=True, auto="6"),
        _num("tempo", "Tempo (BPM)", integer=True, lo=40, hi=180, nullable=True, auto="preset"),
        _num("intensity", lo=0.0, hi=1.0, nullable=True, auto="preset"),
        _num("seed", integer=True, nullable=True, auto="random"),
        _num("duration", "Duration (s)", lo=1.0, step=1.0, nullable=True, auto="narration length"),
        Field("sample_rate", "chips", options=[24000], nullable=True, auto="Narration rate"),
        Field("skip_if_exists", "toggle", "Reuse existing music"),
        Field("mix", "toggle", "Mix under narration"),
    ],
    "diagrams": [
        Field("types", "multi", "Frame types", options="frame_types"),
        Field("theme", "chips", options="themes"),
        Field("background", "chips", options="backgrounds", nullable=True, auto="Theme default"),
        Field("aspect", "chips", options=ASPECTS, nullable=True, auto="Auto"),
        Field("transcribe", "chips", "Word timing", options=["local", "openai"], nullable=True, auto="Off"),
        Field("provider", "chips", "Plan provider", options=PROVIDERS),
        Field("image_provider", "chips", options=PROVIDERS),
        Field("image_quality", "chips", options=QUALITY),
        _num("frames", integer=True, lo=1, hi=80, nullable=True, auto="auto (~1 per 7s)"),
        _num("animated_share", "Moving share", lo=0.0, hi=1.0, nullable=True, auto="more than half"),
        _num("image_parallel", integer=True, lo=1, hi=4),
        _num("clip_parallel", integer=True, lo=1, hi=4),
        _num("scale", "Pixel scale", lo=1.0, hi=2.0, step=0.25),
        _num("retries", integer=True, lo=1, hi=10),
        Field("brand", "text", "Brand mark (empty = none)"),
        Field("model", "text", "Plan model", nullable=True),
        Field("image_model", "text", nullable=True),
        Field("browser", "text", "Browser path", nullable=True),
        Field("replan", "toggle", "Re-plan (redraws all)"),
        Field("redraw", "toggle", "Redraw every frame"),
        Field("render_only", "toggle", "Render only (no model)"),
        Field("no_clips", "toggle", "Stills only (no clips)"),
        Field("overwrite_ai_images", "toggle", "Overwrite AI images"),
    ],
    "sfx": [
        _num("gain", lo=0.0, hi=2.0, step=0.1, nullable=True, auto="per video"),
        _num("density", "One effect per (s)", lo=0.0, step=0.5),
        _num("min_gap", "Min gap (s)", lo=0.0, step=0.1),
        _num("duck_db", "Duck under speech (dB)", lo=0.0, step=0.5),
        Field("dir", "text", "Library folder", nullable=True),
        Field("transitions", "toggle"),
        Field("beats", "toggle"),
        Field("entrances", "toggle"),
        Field("ambient", "toggle"),
        Field("overlays", "toggle"),
    ],
    "video": [
        Field("transition", "select", options="transition_choices"),
        _num("fade", "Crossfade (s)", lo=0.0, hi=3.0, step=0.1),
        _num("seconds", "Default frame (s)", lo=0.5, step=0.5),
        _num("fps", "FPS", integer=True, lo=1, hi=60),
        _num("crf", "CRF (18 great .. 28 small)", integer=True, lo=0, hi=51),
        _num("seed", "Transition seed", integer=True, nullable=True, auto="from project"),
        Field("output", "text", "Output file"),
        Field("audio", "text", "Soundtrack path", nullable=True),
        Field("ffmpeg", "text", "ffmpeg path", nullable=True),
        Field("motion", "toggle", "Slow zoom"),
        Field("no_fade", "toggle", "Hard cuts"),
        Field("no_audio", "toggle", "Silent"),
        Field("require_3d_published", "toggle", "Wait for 3D clips"),
    ],
    "talking_head": [
        Field("theme", "chips", options="themes"),
        Field("aspect", "chips", options=ASPECTS),
        Field("asr_provider", "chips", "Transcription", options=["openai", "local"]),
        Field("plan_provider", "chips", "Captions by", options=PROVIDERS),
        _num("fps", "FPS", integer=True, lo=1, hi=60),
        _num("crf", "CRF", integer=True, lo=0, hi=51),
        _num("beats", "Captions", integer=True, lo=1, nullable=True, auto="~1 per 16s"),
        _num("seed", integer=True, nullable=True, auto="random"),
        Field("take", "text", "Take file", nullable=True),
        Field("language", "text", "Language (ISO)", nullable=True),
        Field("foot", "text", "Footer text", nullable=True),
        Field("music", "text", "Music bed", nullable=True),
        Field("output", "text", "Output file"),
        Field("cutaways", "toggle", "Make cutaway frames"),
        Field("draft", "toggle", "Draft (fast proof)"),
        Field("hwaccel", "toggle", "Hardware encode"),
        Field("progress", "toggle", "Progress bar"),
        Field("replan", "toggle", "Re-plan (drops edits)"),
    ],
    "upload_artifacts": [
        Field("thumbnail_strategy", "chips", "Thumbnail", options="strategies"),
        Field("provider", "chips", "Text provider", options=PROVIDERS),
        Field("image_provider", "chips", options=PROVIDERS),
        Field("image_quality", "chips", options=QUALITY),
        _num("ab_thumbnails", "A/B thumbnails", integer=True, lo=1, hi=3),
        _num("seed", integer=True, nullable=True, auto="random"),
        _num("retries", integer=True, lo=1, hi=10),
        Field("model", "text", nullable=True),
        Field("image_model", "text", nullable=True),
        Field("skip_if_exists", "toggle", "Reuse existing"),
        Field("overwrite", "toggle", "Overwrite"),
    ],
    "sanitize": [
        Field("channel", "text", "text_filters channel", nullable=True),
        Field("audit", "toggle", "Rights audit"),
        Field("allow_unlicensed", "toggle", "Allow unlicensed"),
        Field("scrub", "toggle", "Scrub metadata"),
        Field("text", "toggle", "Clean text"),
    ],
}
STAGE_LABELS = {"audio": "Narration", "music": "Music", "diagrams": "Frames", "sfx": "Sound FX",
                "video": "Video", "talking_head": "Talking head", "upload_artifacts": "Upload",
                "sanitize": "Sanitize"}


def _options(f: Field) -> list:
    src = _sources()
    if f.options == "transition_choices":
        return src["pools"] + src["transitions"]
    return list(src[f.options]) if isinstance(f.options, str) else list(f.options)


def _label(f: Field) -> str:
    return f.label or f.key.replace("_", " ").capitalize()


def _fmt(f: Field) -> Callable[[Any], str]:
    src = _sources()
    def fmt(v):
        if v == AUTO or v is None:
            return f.auto
        if f.options == "voices":
            return f"{v} · {src['voices'].get(v, '')}"
        if f.options == "languages":
            return f"{v} · {src['languages'].get(v, '')}"
        if f.options == "transition_choices" and v in src["pools"]:
            return f"{v} (pool)"
        return str(v).replace("_", " ")
    return fmt


# --------------------------------------------------------------------------- #
# value <-> widget
# --------------------------------------------------------------------------- #


def _instrument_list(value) -> list[str]:
    if not value or value == "auto":
        return []
    names = [v.strip() for v in str(value).split(",") if v.strip()]
    if "drums" in names:
        names += ["kick", "snare", "hi-hat"]
    return [n for n in _sources()["instruments"] if n in names]


def _widget(f: Field, value, key: str, on_change, args) -> None:
    label, help_ = _label(f), _sources()["help"].get((ss["_pf_stage"], f.key)) or None
    common = {"key": key, "help": help_, "on_change": on_change, "args": args}
    chips = {"wrap": True}
    if f.kind == "toggle":
        st.toggle(label, bool(value), **common)
    elif f.kind in ("chips", "select"):
        opts = _options(f)
        if value is not None and value not in opts:
            opts.append(value)                       # keep a hand-typed value selectable
        if f.nullable:
            opts = [AUTO] + opts
        current = AUTO if value is None else value
        if f.kind == "chips":
            st.pills(label, opts, default=current, required=True, format_func=_fmt(f), **chips, **common)
        else:
            st.selectbox(label, opts, index=opts.index(current) if current in opts else 0,
                         format_func=_fmt(f), **common)
    elif f.kind == "multi":
        opts = _options(f)
        chosen = opts if value == "all" else [v for v in (value or []) if v in opts]
        st.pills(label, opts, selection_mode="multi", default=chosen, format_func=_fmt(f), **chips, **common)
    elif f.kind == "instruments":
        st.pills(label + " (none = auto)", _options(f), selection_mode="multi",
                 default=_instrument_list(value), **chips, **common)
    elif f.kind == "arc":
        opts = [o for o in _options(f) if o != "auto"]
        chosen = [v.strip() for v in str(value or "").split(",") if v.strip() in opts]
        st.multiselect(label, opts, default=chosen, placeholder="Off", **common)
    elif f.kind == "number":
        cast = int if f.integer else float
        v = None if value is None else cast(value)
        st.number_input(label, value=v, min_value=None if f.lo is None else cast(f.lo),
                        max_value=None if f.hi is None else cast(f.hi), step=cast(f.step),
                        placeholder=f.auto if f.nullable else None,
                        format=None if f.integer else "%g", **common)
    else:
        text = "" if value is None else str(value)
        if f.extra.get("area"):
            st.text_area(label, text, height=80, placeholder=f.auto if f.nullable else None, **common)
        else:
            st.text_input(label, text, placeholder=f.auto if f.nullable else None, **common)


def _from_widget(f: Field, raw):
    """Widget state -> the value the pipeline expects."""
    if f.kind == "toggle":
        return bool(raw)
    if f.kind in ("chips", "select"):
        return None if raw in (AUTO, None) else raw
    if f.kind == "multi":
        order = _options(f)
        return [o for o in order if o in (raw or [])]
    if f.kind == "instruments":
        return ",".join(o for o in _options(f) if o in (raw or [])) or "auto"
    if f.kind == "arc":
        return ",".join(raw) if raw else None
    if f.kind == "number":
        return raw
    text = (raw or "").strip()
    return None if (f.nullable and not text) else text


# --------------------------------------------------------------------------- #
# overrides bookkeeping
# --------------------------------------------------------------------------- #


def base_settings(channel: str, folder: str | None) -> dict:
    """What the pipeline would use for this folder with no row override."""
    rvp = _sources()["rvp"]
    try:
        with data.connect(channel) as conn:
            channel_settings = data.channel_db.settings(conn)
    except Exception:  # noqa: BLE001 - a missing table just means no channel layer
        channel_settings = {}
    return rvp.settings_for(folder or "", None, rvp.channel_layer(channel_settings))


def _set(pending: dict, base: dict, stage: str, key: str, value) -> None:
    if value == base.get(stage, {}).get(key):
        pending.get(stage, {}).pop(key, None)
        if stage in pending and not pending[stage]:
            pending.pop(stage)
    else:
        pending.setdefault(stage, {})[key] = value


def _changed_keys(pending: dict, stage: str) -> list[str]:
    part = pending.get(stage)
    return list(part) if isinstance(part, dict) else []


def _parse(raw) -> dict:
    try:
        value = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# --------------------------------------------------------------------------- #
# the editor
# --------------------------------------------------------------------------- #


def editor(channel: str, row: dict, save: Callable[[str | None], None]) -> None:
    """Render the settings editor for one idea row; `save` writes the JSON
    (or None) back to the row's pipeline_settings."""
    rid = int(row["id"])
    raw = row.get("pipeline_settings") or None
    stored = _parse(raw)
    pk, sk, gk = f"_pf_pending_{rid}", f"_pf_src_{rid}", f"_pf_gen_{rid}"
    if pk not in ss or (ss.get(sk) != raw and ss[pk] == _parse(ss.get(sk))):
        ss[pk], ss[sk] = copy.deepcopy(stored), raw     # fresh, or saved elsewhere with no local edits
        ss[gk] = ss.get(gk, 0) + 1
    pending: dict = ss[pk]
    base = base_settings(channel, row.get("folder_name"))
    rvp = _sources()["rvp"]
    effective = rvp.merge(base, pending)
    dirty = pending != stored
    if raw and not stored:
        st.warning("The stored pipeline_settings is not valid JSON; saving here replaces it.")

    stages = list(SCHEMA)
    counts = {s: len(_changed_keys(pending, s)) for s in stages}
    if ss.get("_pf_stage") not in stages:
        ss["_pf_stage"] = "diagrams"

    def stage_label(s: str) -> str:
        off = "" if effective.get(s, {}).get("enabled", True) else " ⊘"
        return f"{STAGE_LABELS[s]}{off}" + (f" · {counts[s]}" if counts[s] else "")

    stage = st.segmented_control("Stage", stages, key="_pf_stage", format_func=stage_label,
                                 label_visibility="collapsed") or "diagrams"
    gen = ss[gk]

    def on_change(f: Field, wkey: str) -> None:
        _set(ss[pk], base, stage, f.key, _from_widget(f, ss[wkey]))

    def wkey(name: str) -> str:
        return f"_pf_{rid}_{gen}_{stage}_{name}"

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1], vertical_alignment="center")
        cfg = effective.get(stage, {})
        if "enabled" in cfg:
            ek = wkey("enabled")
            top_l.toggle(f"Run the {STAGE_LABELS[stage].lower()} stage", bool(cfg["enabled"]), key=ek,
                         on_change=lambda: _set(ss[pk], base, stage, "enabled", bool(ss[ek])))
        changed = _changed_keys(pending, stage)
        if changed and top_r.button("Reset stage", icon=":material/restart_alt:", key=f"_pf_rs_{rid}",
                                    width="stretch"):
            ss[pk].pop(stage, None)
            ss[gk] += 1
            st.rerun()

        fields = SCHEMA[stage]
        groups = [
            [f for f in fields if f.kind in ("chips", "multi", "instruments")],
            [f for f in fields if f.kind in ("select", "arc", "number")],
            [f for f in fields if f.kind == "text"],
            [f for f in fields if f.kind == "toggle"],
        ]
        for i, group in enumerate(groups):
            if not group:
                continue
            per_row = 1 if i == 0 else (3 if i in (1, 3) else 2)
            for j in range(0, len(group), per_row):
                cols = st.columns(per_row)
                for col, f in zip(cols, group[j:j + per_row]):
                    with col:
                        k = wkey(f.key)
                        _widget(f, cfg.get(f.key), k, on_change, (f, k))
        if stage == "diagrams" and not cfg.get("types"):
            st.warning("Pick at least one frame type; with none the default list is used.")
        if stage == "audio" and cfg.get("speakers"):
            st.caption(f"Multi-speaker voices (edit in JSON below): {cfg['speakers']}")
        extra = sorted(set(cfg) - {f.key for f in fields} - {"enabled", "speakers"})
        if extra:
            st.caption("Not in this form (edit in JSON below): " + ", ".join(extra))

    # ---- summary + save -------------------------------------------------------
    summary = [f"{STAGE_LABELS.get(s, s)}: " + ", ".join(f"`{k}`" for k in _changed_keys(pending, s))
               for s in pending if _changed_keys(pending, s)]
    left, mid, right = st.columns([4, 1, 1], vertical_alignment="center")
    left.caption(("Overrides: " + " · ".join(summary)) if summary
                 else "No overrides: this project uses the pipeline defaults.")
    if mid.button("Discard", disabled=not dirty, width="stretch", key=f"_pf_discard_{rid}"):
        ss[pk] = copy.deepcopy(stored)
        ss[gk] += 1
        st.rerun()
    if right.button("Save", type="primary", disabled=not dirty, icon=":material/save:",
                    width="stretch", key=f"_pf_save_{rid}"):
        text = json.dumps(pending, ensure_ascii=False) if pending else None
        save(text)
        ss[sk] = text
        st.toast("Pipeline settings saved", icon="✅")
        st.rerun()

    with st.expander("JSON", icon=":material/data_object:"):
        st.caption("What will be stored (only the overrides). Edit it directly for keys the form does not cover.")
        jk = f"_pf_json_{rid}_{gen}"
        text = st.text_area("Overrides JSON", json.dumps(pending, ensure_ascii=False, indent=2),
                            height=160, key=jk, label_visibility="collapsed")
        a, b = st.columns([1, 3])
        if a.button("Apply JSON", key=f"_pf_apply_{rid}"):
            try:
                value = json.loads(text) if text.strip() else {}
                if not isinstance(value, dict):
                    raise ValueError("expected a JSON object")
            except ValueError as exc:
                st.error(f"Not valid: {exc}")
            else:
                ss[pk] = value
                ss[gk] += 1
                st.rerun()
        b.caption("Apply loads it into the form; then Save.")
        st.caption(f"Effective {STAGE_LABELS[stage].lower()} settings")
        st.json(effective.get(stage, {}), expanded=False)
