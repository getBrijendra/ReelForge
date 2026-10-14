"""One SQLite database per YouTube channel: the topic queue, the script prompt
and everything else a channel wants to control without editing Python.

    db/<channel>.sqlite3            (beside this file; created on first use)

    channel_settings                key/value: series, language, closing line,
                                    word limits, brand, diagram_prompt, ...
    script_system_prompt            the system prompt make_script.py writes
                                    with (active row; table absent = default)
    allowed_hooks                   the opening patterns a script may use
    script_constraints              rules / avoid-list / style notes
    script_examples                 house-style scripts to match
    <channel>_Content               one row per idea; make_script.py takes the
                                    rows not marked Completed, writes the script
                                    into final_script and the project folder
                                    into folder_name; run_video_pipeline.py then
                                    takes the rows whose pipeline_status is not
                                    "done"
    pipeline_runs                   a log line per pipeline stage
    technique_usage                 per (category, name): use_count, last_used_at,
                                    last_folder - how often a hook, content
                                    class, title technique, thumbnail creative
                                    or 3D subject has been used
    technique_log                   one row per use, in order; pick_technique()
                                    reads it so nothing repeats back to back

The channel comes from CHANNEL_NAME in .env (``--channel`` overrides it).
``setup_db.py`` creates the schema and seeds it from ``channels/<channel>/``.

Every column of the content table that is not bookkeeping (see BOOKKEEPING)
is handed to the writer as part of the brief, so a channel can add its own
columns - ``ALTER TABLE ... ADD COLUMN mood TEXT`` - and they reach the prompt
with no code change.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

HERE = Path(__file__).resolve().parent
DB_DIR = HERE / "db"
CHANNELS_DIR = HERE / "channels"

CONTENT_SUFFIX = "_Content"
SETTINGS_TABLE = "channel_settings"
SYSTEM_PROMPT_TABLE = "script_system_prompt"
HOOKS_TABLE = "allowed_hooks"
CONSTRAINTS_TABLE = "script_constraints"
EXAMPLES_TABLE = "script_examples"
RUNS_TABLE = "pipeline_runs"
USAGE_TABLE = "technique_usage"
USAGE_LOG_TABLE = "technique_log"

COMPLETED_COLUMN = "Completed"
SCRIPT_COLUMN = "final_script"
FOLDER_COLUMN = "folder_name"

PIPELINE_STATUSES = ("pending", "running", "paused", "failed", "done")

# Content columns that steer the tools rather than describe the idea. They are
# never shown to the writer; everything else in the row is.
BOOKKEEPING = frozenset({
    "id", "priority", "pipeline_settings", "script_title", "thumbnail_text", "hook_used",
    FOLDER_COLUMN, SCRIPT_COLUMN, "pipeline_status", "pipeline_error",
    "pipeline_updated_at", "created_at", "completed_at", COMPLETED_COLUMN,
})

# The content table as setup_db.py creates it. Order matters: this is the
# column order of a fresh table and the order missing columns are appended in,
# which is what keeps `Completed` last.
CONTENT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    ("topic", "TEXT NOT NULL"),                 # the idea in one line
    ("title", "TEXT"),                          # working title (the model may improve it)
    ("audience_pain", "TEXT"),                  # the engineer's problem this episode solves
    ("teaching", "TEXT"),                       # the Buddha teaching, named
    ("core_message", "TEXT"),                   # the one sentence the viewer should keep
    ("takeaway_action", "TEXT"),                # what to do tomorrow at work
    ("story_anchor", "TEXT"),                   # the scene / story the teaching lands on
    ("hook_type", "TEXT"),                      # a name from allowed_hooks, or blank = writer's choice
    ("tone", "TEXT"),
    ("video_type", "TEXT DEFAULT 'shorts'"),    # shorts | full_length
    ("language", "TEXT"),                       # blank = channel_settings.language
    ("word_limit", "INTEGER"),                  # blank = channel_settings.word_limit_<video_type>
    ("avoid", "TEXT"),                          # newline / comma list
    ("verified_facts", "TEXT"),                 # real names, dates, titles; the only source of facts
    ("extra_notes", "TEXT"),
    ("priority", "INTEGER DEFAULT 0"),          # higher first
    ("pipeline_settings", "TEXT"),              # JSON overriding run_video_pipeline DEFAULTS
    ("script_title", "TEXT"),
    ("thumbnail_text", "TEXT"),
    ("hook_used", "TEXT"),
    (FOLDER_COLUMN, "TEXT"),
    (SCRIPT_COLUMN, "TEXT"),
    ("pipeline_status", "TEXT DEFAULT 'pending'"),
    ("pipeline_error", "TEXT"),
    ("pipeline_updated_at", "TEXT"),
    ("created_at", "TEXT"),
    ("completed_at", "TEXT"),
    (COMPLETED_COLUMN, "INTEGER DEFAULT 0"),
)

SCHEMA = {
    SETTINGS_TABLE: (
        "key TEXT PRIMARY KEY, "
        "value TEXT, "
        "notes TEXT"
    ),
    SYSTEM_PROMPT_TABLE: (
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT NOT NULL, "
        "prompt TEXT NOT NULL, "
        "active INTEGER DEFAULT 1, "
        "notes TEXT, "
        "created_at TEXT"
    ),
    HOOKS_TABLE: (
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT NOT NULL UNIQUE, "
        "pattern TEXT NOT NULL, "     # how the opening is built
        "example TEXT, "              # one example line, in the script's language
        "best_for TEXT, "             # when to reach for it
        "weight INTEGER DEFAULT 1, "  # how often it should come up
        "active INTEGER DEFAULT 1"
    ),
    CONSTRAINTS_TABLE: (
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "kind TEXT NOT NULL DEFAULT 'rule', "   # rule | avoid | style
        "text TEXT NOT NULL, "
        "active INTEGER DEFAULT 1"
    ),
    EXAMPLES_TABLE: (
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "title TEXT, "
        "script TEXT NOT NULL, "
        "notes TEXT, "
        "active INTEGER DEFAULT 1"
    ),
    RUNS_TABLE: (
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "content_id INTEGER, "
        "folder_name TEXT, "
        "stage TEXT, "
        "status TEXT, "
        "message TEXT, "
        "started_at TEXT, "
        "finished_at TEXT"
    ),
    USAGE_TABLE: (
        "category TEXT NOT NULL, "     # hook | content_class | title_technique | 3d_subject ...
        "name TEXT NOT NULL, "
        "use_count INTEGER DEFAULT 0, "
        "last_used_at TEXT, "
        "last_folder TEXT, "
        "PRIMARY KEY (category, name)"
    ),
    USAGE_LOG_TABLE: (
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "category TEXT NOT NULL, "
        "name TEXT NOT NULL, "
        "folder_name TEXT, "
        "used_at TEXT"
    ),
}


# --------------------------------------------------------------------------- #
# names and paths
# --------------------------------------------------------------------------- #


def normalise_channel(name: str) -> str:
    """`Buddha Lastmile` -> `buddha_lastmile`: a name safe as a file name and
    as an SQL identifier prefix."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    if not slug:
        raise SystemExit("CHANNEL_NAME is empty. Set it in .env or pass --channel.")
    if slug[0].isdigit():
        slug = "c_" + slug
    return slug


def channel_name(override: str | None = None) -> str:
    return normalise_channel(override or os.environ.get("CHANNEL_NAME", ""))


def db_path(channel: str) -> Path:
    return DB_DIR / f"{channel}.sqlite3"


def content_table(channel: str) -> str:
    return f"{channel}{CONTENT_SUFFIX}"


def seed_dir(channel: str) -> Path:
    return CHANNELS_DIR / channel


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# connection and schema
# --------------------------------------------------------------------------- #


def connect(channel: str, *, create: bool = True) -> sqlite3.Connection:
    """Open the channel's database, creating the file (and its folder) when
    `create` is set. Rows come back as sqlite3.Row so columns read by name."""
    path = db_path(channel)
    if not path.is_file():
        if not create:
            raise SystemExit(
                f"No database for channel {channel!r}: {path}\n"
                f"Create it with:  python setup_db.py --channel {channel}"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return row is not None


def columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({quote(table)})")]


def ensure_columns(conn: sqlite3.Connection, table: str,
                   wanted: Iterable[tuple[str, str]]) -> list[str]:
    """Append every column of `wanted` that the table lacks, in order. SQLite
    can only append, which is exactly what keeps `Completed` the last column
    of a table that was created by hand."""
    have = set(columns(conn, table))
    added: list[str] = []
    for name, decl in wanted:
        if name in have:
            continue
        # A PRIMARY KEY / NOT NULL column cannot be added after the fact.
        decl = re.sub(r"\bPRIMARY KEY\b.*", "", decl, flags=re.I)
        decl = re.sub(r"\bNOT NULL\b", "", decl, flags=re.I).strip() or "TEXT"
        conn.execute(f"ALTER TABLE {quote(table)} ADD COLUMN {quote(name)} {decl}")
        added.append(name)
    conn.commit()
    return added


def ensure_content_table(conn: sqlite3.Connection, channel: str) -> list[str]:
    """Create <channel>_Content, or bring an existing one up to date. Returns
    the columns that had to be added."""
    table = content_table(channel)
    if not table_exists(conn, table):
        body = ", ".join(f"{quote(n)} {d}" for n, d in CONTENT_COLUMNS)
        conn.execute(f"CREATE TABLE {quote(table)} ({body})")
        conn.commit()
        return []
    # Bookkeeping columns first, then Completed, so an old table ends the same
    # way as a new one.
    ordered = [c for c in CONTENT_COLUMNS if c[0] != COMPLETED_COLUMN]
    ordered.append(next(c for c in CONTENT_COLUMNS if c[0] == COMPLETED_COLUMN))
    return ensure_columns(conn, table, ordered)


def ensure_schema(conn: sqlite3.Connection, channel: str) -> dict[str, list[str]]:
    """Every table the tools read, created if missing. Returns what changed."""
    created: list[str] = []
    for table, body in SCHEMA.items():
        if not table_exists(conn, table):
            conn.execute(f"CREATE TABLE {quote(table)} ({body})")
            created.append(table)
    table = content_table(channel)
    existed = table_exists(conn, table)
    added = ensure_content_table(conn, channel)
    if not existed:
        created.append(table)
    conn.commit()
    return {"created": created, "added_columns": added}


# --------------------------------------------------------------------------- #
# reading the control tables
# --------------------------------------------------------------------------- #


def settings(conn: sqlite3.Connection) -> dict[str, Any]:
    """channel_settings as a dict. A value that parses as JSON is returned
    parsed, so lists and numbers can be stored without a second column."""
    if not table_exists(conn, SETTINGS_TABLE):
        return {}
    out: dict[str, Any] = {}
    for row in conn.execute(f"SELECT key, value FROM {SETTINGS_TABLE}"):
        raw = row["value"]
        if raw is None:
            continue
        text = str(raw).strip()
        if text[:1] in "[{" or text in ("true", "false", "null") or re.fullmatch(r"-?\d+(\.\d+)?", text):
            try:
                out[row["key"]] = json.loads(text)
                continue
            except json.JSONDecodeError:
                pass
        out[row["key"]] = text
    return out


def set_setting(conn: sqlite3.Connection, key: str, value: Any, notes: str | None = None) -> None:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    conn.execute(
        f"INSERT INTO {SETTINGS_TABLE} (key, value, notes) VALUES (?, ?, ?) "
        f"ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
        f"notes = COALESCE(excluded.notes, {SETTINGS_TABLE}.notes)",
        (key, text, notes),
    )
    conn.commit()


def system_prompt(conn: sqlite3.Connection) -> tuple[str | None, str]:
    """(prompt, where it came from). None when the table is missing or has no
    active row - the caller falls back to its built-in prompt."""
    if not table_exists(conn, SYSTEM_PROMPT_TABLE):
        return None, f"table {SYSTEM_PROMPT_TABLE} does not exist"
    row = conn.execute(
        f"SELECT id, name, prompt FROM {SYSTEM_PROMPT_TABLE} "
        f"WHERE active = 1 AND TRIM(prompt) <> '' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None, f"table {SYSTEM_PROMPT_TABLE} has no active row"
    return str(row["prompt"]), f"{SYSTEM_PROMPT_TABLE} #{row['id']} ({row['name']})"


def _active_rows(conn: sqlite3.Connection, table: str, order: str = "id") -> list[dict[str, Any]]:
    if not table_exists(conn, table):
        return []
    rows = conn.execute(f"SELECT * FROM {quote(table)} WHERE active = 1 ORDER BY {order}")
    return [dict(r) for r in rows]


def hooks(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return _active_rows(conn, HOOKS_TABLE, "weight DESC, id")


def constraints(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return _active_rows(conn, CONSTRAINTS_TABLE)


def examples(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return _active_rows(conn, EXAMPLES_TABLE, "id DESC")


# --------------------------------------------------------------------------- #
# technique rotation
# --------------------------------------------------------------------------- #


def ensure_usage_tables(conn: sqlite3.Connection) -> None:
    """The rotation tables, created on first use so an older database needs
    no setup_db.py run."""
    for table in (USAGE_TABLE, USAGE_LOG_TABLE):
        if not table_exists(conn, table):
            conn.execute(f"CREATE TABLE {quote(table)} ({SCHEMA[table]})")
    conn.commit()


def recent_techniques(conn: sqlite3.Connection, category: str, limit: int = 3) -> list[str]:
    """The last `limit` distinct names used in a category, newest first."""
    ensure_usage_tables(conn)
    out: list[str] = []
    for row in conn.execute(
        f"SELECT name FROM {USAGE_LOG_TABLE} WHERE category = ? ORDER BY id DESC LIMIT ?",
        (category, max(limit, 1) * 6),
    ):
        if row["name"] not in out:
            out.append(row["name"])
        if len(out) >= limit:
            break
    return out


def technique_counts(conn: sqlite3.Connection, category: str) -> dict[str, int]:
    ensure_usage_tables(conn)
    return {r["name"]: int(r["use_count"] or 0) for r in conn.execute(
        f"SELECT name, use_count FROM {USAGE_TABLE} WHERE category = ?", (category,))}


def pick_technique(conn: sqlite3.Connection | None, category: str, options: dict[str, float],
                   rng, *, avoid_last: int = 2, exclude: Iterable[str] = (),
                   strict: bool = False) -> str | None:
    """A weighted random choice from `options` ({name: weight}) that skips the
    names used in the last `avoid_last` episodes and leans toward the ones used
    least, so the order changes every time and nothing repeats in a row.
    `strict` returns None rather than repeat the last one used, so a caller
    can widen its options instead. Without a database it is a plain weighted
    choice."""
    excluded = set(exclude)
    pool = {n: float(w) for n, w in options.items() if float(w) > 0 and n not in excluded}
    if not pool:
        return None
    counts: dict[str, int] = {}
    if conn is not None:
        counts = technique_counts(conn, category)
        # With few options a long window would leave exactly one candidate
        # and turn the rotation into a fixed cycle; keep about half open.
        window = min(avoid_last, max(1, (len(pool) - 1) // 2))
        recent = recent_techniques(conn, category, window)
        # Loosen the window until something is left; the very last one stays
        # out whenever there is any alternative at all.
        for window in range(len(recent), -1, -1):
            fresh = {n: w for n, w in pool.items() if n not in recent[:window]}
            if fresh and (window or not strict or not recent):
                pool = fresh
                break
        else:
            return None
    floor = min((counts.get(n, 0) for n in pool), default=0)
    names = list(pool)
    weights = [pool[n] * (2.0 if n not in counts else 1.0) / (1 + counts.get(n, 0) - floor)
               for n in names]
    return rng.choices(names, weights=weights, k=1)[0]


def record_technique(conn: sqlite3.Connection, category: str, name: str,
                     folder: str | None = None) -> None:
    """Count one use. A rerun for the same folder replaces that folder's
    earlier choice in the category instead of counting twice."""
    if not name:
        return
    ensure_usage_tables(conn)
    stamp = now()
    if folder:
        old = conn.execute(
            f"SELECT id, name FROM {USAGE_LOG_TABLE} WHERE category = ? AND folder_name = ? "
            f"ORDER BY id DESC LIMIT 1", (category, folder),
        ).fetchone()
        if old is not None and old["name"] == name:
            return
        if old is not None:
            conn.execute(f"DELETE FROM {USAGE_LOG_TABLE} WHERE id = ?", (old["id"],))
            conn.execute(
                f"UPDATE {USAGE_TABLE} SET use_count = MAX(use_count - 1, 0) "
                f"WHERE category = ? AND name = ?", (category, old["name"]),
            )
    conn.execute(
        f"INSERT INTO {USAGE_LOG_TABLE} (category, name, folder_name, used_at) VALUES (?, ?, ?, ?)",
        (category, name, folder, stamp),
    )
    conn.execute(
        f"INSERT INTO {USAGE_TABLE} (category, name, use_count, last_used_at, last_folder) "
        f"VALUES (?, ?, 1, ?, ?) ON CONFLICT(category, name) DO UPDATE SET "
        f"use_count = use_count + 1, last_used_at = excluded.last_used_at, "
        f"last_folder = excluded.last_folder",
        (category, name, stamp, folder),
    )
    conn.commit()


def record_technique_set(conn: sqlite3.Connection, category: str, names: Iterable[str],
                         folder: str) -> None:
    """Record several names for one folder (the 3D subjects of one episode),
    replacing whatever that folder recorded in the category before."""
    ensure_usage_tables(conn)
    wanted = list(dict.fromkeys(n for n in names if n))
    old = [r["name"] for r in conn.execute(
        f"SELECT name FROM {USAGE_LOG_TABLE} WHERE category = ? AND folder_name = ?", (category, folder))]
    if sorted(old) == sorted(wanted):
        return
    for name in old:
        conn.execute(f"UPDATE {USAGE_TABLE} SET use_count = MAX(use_count - 1, 0) "
                     f"WHERE category = ? AND name = ?", (category, name))
    conn.execute(f"DELETE FROM {USAGE_LOG_TABLE} WHERE category = ? AND folder_name = ?", (category, folder))
    conn.commit()
    stamp = now()
    for name in wanted:
        conn.execute(
            f"INSERT INTO {USAGE_LOG_TABLE} (category, name, folder_name, used_at) VALUES (?, ?, ?, ?)",
            (category, name, folder, stamp),
        )
        conn.execute(
            f"INSERT INTO {USAGE_TABLE} (category, name, use_count, last_used_at, last_folder) "
            f"VALUES (?, ?, 1, ?, ?) ON CONFLICT(category, name) DO UPDATE SET "
            f"use_count = use_count + 1, last_used_at = excluded.last_used_at, "
            f"last_folder = excluded.last_folder",
            (category, name, stamp, folder),
        )
    conn.commit()


def recent_by_folder(conn: sqlite3.Connection, category: str, folders: int = 3,
                     skip_folder: str | None = None) -> list[str]:
    """Every name used by the last `folders` episodes in a category."""
    ensure_usage_tables(conn)
    seen_folders: list[str] = []
    names: list[str] = []
    for row in conn.execute(
        f"SELECT name, folder_name FROM {USAGE_LOG_TABLE} WHERE category = ? ORDER BY id DESC",
        (category,),
    ):
        folder = row["folder_name"] or f"#{row['name']}"
        if folder == skip_folder:
            continue
        if folder not in seen_folders:
            if len(seen_folders) >= folders:
                break
            seen_folders.append(folder)
        if row["name"] not in names:
            names.append(row["name"])
    return names


# --------------------------------------------------------------------------- #
# the content queue
# --------------------------------------------------------------------------- #


def pending_topics(conn: sqlite3.Connection, channel: str, *, limit: int | None = None,
                   topic_id: int | None = None) -> list[dict[str, Any]]:
    """Rows not yet marked Completed, highest priority first, oldest first."""
    table = content_table(channel)
    sql = f"SELECT * FROM {quote(table)} WHERE COALESCE({quote(COMPLETED_COLUMN)}, 0) = 0"
    params: list[Any] = []
    if topic_id is not None:
        sql += " AND id = ?"
        params.append(topic_id)
    sql += " ORDER BY COALESCE(priority, 0) DESC, id"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return [dict(r) for r in conn.execute(sql, params)]


def completed_topics(conn: sqlite3.Connection, channel: str) -> list[dict[str, Any]]:
    """Rows already written, newest first: what the next script must not repeat."""
    table = content_table(channel)
    rows = conn.execute(
        f"SELECT * FROM {quote(table)} WHERE COALESCE({quote(COMPLETED_COLUMN)}, 0) = 1 "
        f"ORDER BY COALESCE(completed_at, ''), id DESC"
    )
    return [dict(r) for r in rows]


def count_topics(conn: sqlite3.Connection, channel: str) -> tuple[int, int]:
    table = content_table(channel)
    row = conn.execute(
        f"SELECT COUNT(*) AS total, "
        f"SUM(CASE WHEN COALESCE({quote(COMPLETED_COLUMN)}, 0) = 1 THEN 1 ELSE 0 END) AS done "
        f"FROM {quote(table)}"
    ).fetchone()
    return int(row["total"] or 0), int(row["done"] or 0)


def brief_fields(row: dict[str, Any]) -> dict[str, Any]:
    """The part of a content row the writer sees: every non-empty column that
    is not bookkeeping, in table order."""
    out: dict[str, Any] = {}
    for key, value in row.items():
        if key in BOOKKEEPING or value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        out[key] = value
    return out


def random_folder_name(prefix: str = "project-", *, length: int = 8) -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o/1/l/i look-alikes
    return prefix + "".join(secrets.choice(alphabet) for _ in range(length))


def unused_folder_name(root: Path, prefix: str = "project-") -> str:
    for _ in range(50):
        name = random_folder_name(prefix)
        if not (root / name).exists():
            return name
    raise RuntimeError(f"could not find an unused folder name under {root}")


def mark_completed(conn: sqlite3.Connection, channel: str, row_id: int, *,
                   script: str, folder: str, title: str = "", hook: str = "",
                   thumbnail_text: str = "") -> None:
    table = content_table(channel)
    conn.execute(
        f"UPDATE {quote(table)} SET {quote(SCRIPT_COLUMN)} = ?, {quote(FOLDER_COLUMN)} = ?, "
        f"script_title = ?, thumbnail_text = ?, hook_used = ?, completed_at = ?, "
        f"{quote(COMPLETED_COLUMN)} = 1, "
        f"pipeline_status = COALESCE(NULLIF(pipeline_status, ''), 'pending') WHERE id = ?",
        (script, folder, title or None, thumbnail_text or None, hook or None, now(), row_id),
    )
    conn.commit()


def pipeline_candidates(conn: sqlite3.Connection, channel: str,
                        *, include_failed: bool = True) -> list[dict[str, Any]]:
    """Rows with a script and a folder whose video pipeline is not finished."""
    table = content_table(channel)
    skip = ("done",) if include_failed else ("done", "failed")
    marks = ", ".join("?" for _ in skip)
    rows = conn.execute(
        f"SELECT * FROM {quote(table)} WHERE COALESCE({quote(COMPLETED_COLUMN)}, 0) = 1 "
        f"AND COALESCE({quote(FOLDER_COLUMN)}, '') <> '' "
        f"AND COALESCE(pipeline_status, 'pending') NOT IN ({marks}) "
        f"ORDER BY COALESCE(priority, 0) DESC, id",
        skip,
    )
    return [dict(r) for r in rows]


def pipeline_overrides(row: dict[str, Any]) -> dict[str, Any]:
    """The row's pipeline_settings JSON, or {} when blank or broken."""
    raw = row.get("pipeline_settings")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def update_pipeline(conn: sqlite3.Connection, channel: str, row_id: int,
                    status: str, error: str | None = None) -> None:
    if status not in PIPELINE_STATUSES:
        raise ValueError(f"unknown pipeline status {status!r}")
    table = content_table(channel)
    conn.execute(
        f"UPDATE {quote(table)} SET pipeline_status = ?, pipeline_error = ?, "
        f"pipeline_updated_at = ? WHERE id = ?",
        (status, error, now(), row_id),
    )
    conn.commit()


def log_run(conn: sqlite3.Connection, *, content_id: int | None, folder: str, stage: str,
            status: str, message: str = "", started_at: str | None = None) -> None:
    if not table_exists(conn, RUNS_TABLE):
        return
    conn.execute(
        f"INSERT INTO {RUNS_TABLE} (content_id, folder_name, stage, status, message, started_at, finished_at) "
        f"VALUES (?, ?, ?, ?, ?, ?, ?)",
        (content_id, folder, stage, status, message[:2000], started_at or now(), now()),
    )
    conn.commit()


# --------------------------------------------------------------------------- #
# seeding from channels/<channel>/
# --------------------------------------------------------------------------- #


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} is not valid JSON: {exc}") from exc


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {quote(table)}").fetchone()[0])


def seed_from_folder(conn: sqlite3.Connection, channel: str, folder: Path | None = None,
                     *, reseed: bool = False) -> dict[str, int]:
    """Load the channel's seed files. Each table is only filled when it is
    empty, unless `reseed` is set - a live queue is never overwritten.

        settings.json       {"key": value, ...}
        system_prompt.md    the system prompt (one active row)
        hooks.json          [{"name", "pattern", "example", "best_for", "weight"}]
        constraints.json    [{"kind", "text"}]  or  ["text", ...]
        examples.json       [{"title", "script"}]   (optional)
        content.json        [{"topic", ...columns...}]

    Content rows are matched on `topic`: a topic already in the table is left
    alone even with `reseed`, so re-running setup never duplicates ideas or
    resets a Completed one.
    """
    folder = folder or seed_dir(channel)
    loaded: dict[str, int] = {}
    if not folder.is_dir():
        return loaded

    path = folder / "settings.json"
    if path.is_file() and (reseed or _count(conn, SETTINGS_TABLE) == 0):
        data = _read_json(path)
        if not isinstance(data, dict):
            raise SystemExit(f"{path} must hold an object of key: value")
        for key, value in data.items():
            set_setting(conn, key, value)
        loaded[SETTINGS_TABLE] = len(data)

    path = folder / "system_prompt.md"
    if path.is_file() and (reseed or _count(conn, SYSTEM_PROMPT_TABLE) == 0):
        text = path.read_text(encoding="utf-8").strip()
        if reseed:
            conn.execute(f"UPDATE {SYSTEM_PROMPT_TABLE} SET active = 0")
        conn.execute(
            f"INSERT INTO {SYSTEM_PROMPT_TABLE} (name, prompt, active, notes, created_at) "
            f"VALUES (?, ?, 1, ?, ?)",
            (f"{channel} default", text, f"seeded from {path.name}", now()),
        )
        loaded[SYSTEM_PROMPT_TABLE] = 1

    path = folder / "hooks.json"
    if path.is_file() and (reseed or _count(conn, HOOKS_TABLE) == 0):
        rows = _read_json(path)
        n = 0
        for item in rows:
            conn.execute(
                f"INSERT INTO {HOOKS_TABLE} (name, pattern, example, best_for, weight, active) "
                f"VALUES (?, ?, ?, ?, ?, 1) ON CONFLICT(name) DO UPDATE SET pattern = excluded.pattern, "
                f"example = excluded.example, best_for = excluded.best_for, weight = excluded.weight",
                (item["name"], item["pattern"], item.get("example"), item.get("best_for"),
                 int(item.get("weight", 1))),
            )
            n += 1
        loaded[HOOKS_TABLE] = n

    path = folder / "constraints.json"
    if path.is_file() and (reseed or _count(conn, CONSTRAINTS_TABLE) == 0):
        rows = _read_json(path)
        if reseed:
            conn.execute(f"DELETE FROM {CONSTRAINTS_TABLE}")
        n = 0
        for item in rows:
            kind, text = ("rule", item) if isinstance(item, str) else (item.get("kind", "rule"), item["text"])
            conn.execute(f"INSERT INTO {CONSTRAINTS_TABLE} (kind, text, active) VALUES (?, ?, 1)", (kind, text))
            n += 1
        loaded[CONSTRAINTS_TABLE] = n

    path = folder / "examples.json"
    if path.is_file() and (reseed or _count(conn, EXAMPLES_TABLE) == 0):
        rows = _read_json(path)
        if reseed:
            conn.execute(f"DELETE FROM {EXAMPLES_TABLE}")
        n = 0
        for item in rows:
            conn.execute(
                f"INSERT INTO {EXAMPLES_TABLE} (title, script, notes, active) VALUES (?, ?, ?, 1)",
                (item.get("title"), item["script"], item.get("notes")),
            )
            n += 1
        loaded[EXAMPLES_TABLE] = n

    path = folder / "content.json"
    if path.is_file():
        inserted = insert_topics(conn, channel, _read_json(path))
        if inserted:
            loaded[content_table(channel)] = inserted

    conn.commit()
    return loaded


def insert_topics(conn: sqlite3.Connection, channel: str, rows: list[dict[str, Any]]) -> int:
    """Add ideas that are not already in the queue (matched on `topic`). A key
    the table does not have becomes a new TEXT column so a seed file can carry
    whatever the writer should see."""
    table = content_table(channel)
    have = set(columns(conn, table))
    inserted = 0
    for item in rows:
        if not isinstance(item, dict) or not str(item.get("topic") or "").strip():
            raise SystemExit(f"every content row needs a non-empty 'topic': {item!r}")
        exists = conn.execute(
            f"SELECT 1 FROM {quote(table)} WHERE topic = ?", (item["topic"].strip(),)
        ).fetchone()
        if exists:
            continue
        row = dict(item)
        for key, value in row.items():
            if key not in have:
                ensure_columns(conn, table, [(key, "TEXT")])
                have.add(key)
            if isinstance(value, (list, dict)):
                row[key] = json.dumps(value, ensure_ascii=False) if isinstance(value, dict) \
                    else "\n".join(str(v) for v in value)
        row.setdefault("created_at", now())
        keys = list(row)
        conn.execute(
            f"INSERT INTO {quote(table)} ({', '.join(quote(k) for k in keys)}) "
            f"VALUES ({', '.join('?' for _ in keys)})",
            [row[k] for k in keys],
        )
        inserted += 1
    conn.commit()
    return inserted
