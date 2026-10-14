# The channel database

One SQLite file per YouTube channel drives the pipeline: the ideas queue, the
script prompt, the hooks a script may open with, the house rules, and the
state of every episode's video. Nothing in it is required for the older
folder-by-folder commands; with it, the whole run is

```powershell
cd ReelForge
.venv\Scripts\python.exe setup_db.py --show        # once per channel (and after editing the seeds)
.venv\Scripts\python.exe make_script.py            # next idea -> project-<random>/script.txt, row marked Completed
.venv\Scripts\python.exe run_video_pipeline.py     # every folder whose video is not done yet
```

The channel is `CHANNEL_NAME` in the root `.env` (`--channel` overrides it on
every command); the file is `db/<channel>.sqlite3` at the repo root, created
on first use.

## Tables

| Table | What it holds | Read by |
|---|---|---|
| `channel_settings` | key/value: `series`, `description`, `audience`, `language`, `script_language`, `script_style`, `closing_line`, `video_type`, `word_limit_shorts`, `word_limit_full_length`, `brand`, `folder_prefix`, `temperature`, `previous_scripts_in_prompt`, `diagram_prompt`; for upload copy `one_line_label`, `upload_hashtags`, `upload_description_footer`, `upload_category`, `upload_altered_content`, `thumbnail_eyebrow`, `thumbnail_accent` (`#rrggbb`), `thumbnail_style`, `thumbnail_variant` (fixes the layout), `audience_peak_time` (`HH:MM`), `timezone`, `publish_lead_hours`; for the render `pipeline_settings` (see below). A value that parses as JSON comes back parsed. | make_script.py, run_video_pipeline.py (`brand`, `pipeline_settings`), make_upload_artifacts.py |
| `script_system_prompt` | the system prompt (`active = 1`, newest wins). **Table missing or empty → the built-in prompt in make_script.py is used.** | make_script.py |
| `allowed_hooks` | `name`, `pattern`, `example`, `best_for`, `weight`, `active` — the openings a script may use; the writer names the one it used in `hook_used` | make_script.py |
| `script_constraints` | `kind` (`rule` / `avoid` / `style`), `text`, `active` | make_script.py |
| `script_examples` | house-style scripts (`title`, `script`, `active`); newest active one is the example in the prompt | make_script.py |
| `<channel>_Content` | one row per idea — see below | make_script.py, run_video_pipeline.py |
| `pipeline_runs` | one line per pipeline run per folder (`status`, `message`, times) | — (audit) |
| `technique_usage` | per (`category`, `name`): `use_count`, `last_used_at`, `last_folder` - hooks, content classes, script structures, title formulas, thumbnail creatives/devices/layouts, description openings, 3D subjects and assets | make_script.py, make_upload_artifacts.py, make_diagrams.py (via playbook.py) |
| `technique_log` | one row per use, in order; the rotation never repeats what the last episodes used. Created and seeded from past episodes on first use | same |

### `<channel>_Content`

Every non-empty column that is **not** bookkeeping is handed to the writer as
the brief, so add your own columns freely (`ALTER TABLE buddha_lastmile_Content
ADD COLUMN mood TEXT`, or a new key in `content.json`) and they reach the prompt
with no code change.

| Column | Meaning |
|---|---|
| `topic` (required) | the idea in one line; rows are de-duplicated on it |
| `title`, `audience_pain`, `teaching`, `core_message`, `takeaway_action`, `story_anchor`, `hook_type`, `tone`, `extra_notes` | the brief |
| `video_type`, `language`, `word_limit` | blank = the channel setting |
| `avoid` | newline / `;` list |
| `verified_facts` | the only source of real names, dates, titles; written to the project's `notes.txt` |
| `priority` | higher runs first |
| `pipeline_settings` | JSON merged over `run_video_pipeline.py` DEFAULTS for this folder, e.g. `{"diagrams": {"theme": "slate"}, "video": {"fps": 15}}`; `{"sfx": {"enabled": false}}` turns sound effects off, `{"sfx": {"gain": 0.4, "ambient": false}}` quietens them |
| `script_title`, `thumbnail_text`, `hook_used` | written back by the model |
| `folder_name` | the project folder make_script.py created |
| `final_script` | the script text |
| `pipeline_status`, `pipeline_error`, `pipeline_updated_at` | `pending` → `running` → `done` / `paused` / `failed`, written by run_video_pipeline.py |
| `created_at`, `completed_at` | timestamps |
| `Completed` | last column; `0` = still to write, `1` = script written |

Missing columns are appended by `setup_db.py` (and by `make_script.py` on
start), so a table created by hand only needs `topic`.

## What make_script.py does per idea

1. Takes the pending rows (`Completed = 0`), highest `priority` first; `--count N`, `--all`, `--topic-id N`; `--list` shows the queue; `--dry-run` prints the prompt for the next idea and marks nothing.
2. Builds the prompt: the channel summary, the row as JSON, `verified_facts`, the allowed hooks, the constraints, the house-style example, and **every already-Completed script** (the last 3 in full, the rest by title and opening) so the new one is different.
3. Writes a fresh folder laid out like `project-day-S`:

   ```
   project-<random>/script.txt
   project-<random>/input.json          series, language, video_type, topic_details (title, thumbnail_text) — the later stages read these
   project-<random>/notes.txt           verified_facts, when any
   project-<random>/diagram_prompt.txt  channel_settings.diagram_prompt, when set — make_diagrams.py folds it into its plan
   project-<random>/inspirations/3d_models/  images/  thumbnail/
   ```

4. Stores the script in `final_script`, the folder in `folder_name`, sets `Completed = 1`, leaves `pipeline_status = pending`.

If every row is Completed it stops with a message; queue more with
`setup_db.py --add-topic "..."`, by appending to `channels/<channel>/content.json`
and rerunning `setup_db.py`, or by setting a row's `Completed` back to `0`.
An idea whose generation fails (model 503, word window not met after the
retries) stays pending; `--continue-on-error` moves on to the next.

## The channel's render settings: `channel_settings.pipeline_settings`

`run_video_pipeline.py` DEFAULTS are channel-neutral. A channel's voice,
language, delivery and look live in its `pipeline_settings` setting, a JSON
object shaped like DEFAULTS (`channels/<channel>/settings.json`):

```json
"pipeline_settings": {
  "audio": {"voice": "Gacrux", "language": "hi-IN", "instruct": "..."},
  "diagrams": {"theme": "paper"}
}
```

Layering, later wins: **DEFAULTS < channel `pipeline_settings` (+ `brand` as the
diagram footer) < the folder's PROJECTS entry < the row's `pipeline_settings`**.
`--source projects` runs still get the channel layer when the channel has a
database. The Studio settings editor shows the same baseline.

## Adding another channel

1. Copy `channels/buddha_lastmile/` to `channels/<new>/` and rewrite every file
   (settings incl. `pipeline_settings`, `folder_prefix` and `cast`; prompt, hooks,
   constraints, examples, text_filters, content).
2. `setup_db.py --channel <new> --show`
3. `make_script.py --channel <new>`, then `run_video_pipeline.py --channel <new>`
   (keep `CHANNEL_NAME` in `.env` for the main channel; pass `--channel` for the other).
4. Schedule it: `.\schedule_video_pipeline.ps1 -Channel <new> -At 22:30` registers
   `VideoPipeline-<new>`; logs go to `logs/pipeline_<new>_*.log`. Stagger the
   times: channels share the GPU, the browser and the Gemini TTS daily quota.

## What run_video_pipeline.py does with it

With no folders on the command line it takes every row with `Completed = 1`,
a `folder_name`, and `pipeline_status` not `done` (`--retry-failed` includes
`failed` rows; `--source projects` ignores the database and uses the PROJECTS
list). Per folder it merges the row's `pipeline_settings` over DEFAULTS, layers
`channel_settings.pipeline_settings` and `brand` under it (see above), and afterwards writes
`done` (video.mp4 exists after a full run), `paused` (waiting for a 3D clip),
`failed` (with the error) or `pending` (a partial `--stages` run) back to the
row, plus a line in `pipeline_runs`.

## Seeds: `channels/<channel>/`

`setup_db.py` creates the schema, then loads these into **empty** tables
(`--reseed` reloads settings, prompt, hooks, constraints and examples; content
rows are always matched on `topic`, so nothing already queued or Completed is
touched):

| File | Table |
|---|---|
| `settings.json` | `channel_settings` |
| `system_prompt.md` | `script_system_prompt` |
| `hooks.json` | `allowed_hooks` |
| `constraints.json` | `script_constraints` |
| `examples.json` | `script_examples` |
| `content.json` | `<channel>_Content` (a row may carry `Completed: 1`, `folder_name`, `final_script` to record an episode made before the database existed) |

`channels/buddha_lastmile/` is the worked example: the prompt applies the
retention rules from [YT_ALGO_OPT.md](YT_ALGO_OPT.md) (a two-second hook,
one idea, a re-hook every 40–60 words, an ending that loops, packaging that
matches the payoff), seven hook patterns, sixteen rules, and five queued
ideas plus the already-published project-day35 episode.

## Viewer-satisfaction guidance for the frames

`make_diagrams.py` always gives its planner a fixed set of frame rules drawn
from the same document (hook frame, one idea per frame, a change every 5–7 s,
a re-hook every ~30 s, captions for muted viewers, a loop-closing last frame,
consistent identity). A project can add its own with
`<project>/diagram_prompt.txt` (or `--diagram-prompt FILE`); make_script.py
writes that file from `channel_settings.diagram_prompt`. A `3d_models` frame's
`plan.md` now also carries a GSAP text-overlay section: which animation each of
kicker / title / subtitle / caption gets, when it lands relative to the scene's
phases, a beat on every phase change, and the same in the machine-readable
spec under `text_motion`.
