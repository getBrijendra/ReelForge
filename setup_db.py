"""Create (or update) a channel's SQLite database and seed it.

    python setup_db.py                       # channel from CHANNEL_NAME in .env
    python setup_db.py --channel buddha_lastmile
    python setup_db.py --reseed              # reload prompt/hooks/settings from channels/<channel>/
    python setup_db.py --show                # print what is in the tables
    python setup_db.py --add-topic "..."     # push one idea onto the queue

The schema lives in channel_db.py; the seed content lives in
channels/<channel>/ (settings.json, system_prompt.md, hooks.json,
constraints.json, examples.json, content.json). Running this twice is safe:
tables are created only when missing, seed files are loaded only into empty
tables (or with --reseed), and content rows are matched on `topic` so an idea
is never queued twice nor a Completed one reset.
"""

from __future__ import annotations

import argparse
import json

import channel_db as cdb
import common


def show(conn, channel: str) -> None:
    table = cdb.content_table(channel)
    print(f"\n{cdb.SETTINGS_TABLE}")
    for key, value in cdb.settings(conn).items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        print(f"  {key:24s} {text[:90]}")
    prompt, where = cdb.system_prompt(conn)
    print(f"\n{cdb.SYSTEM_PROMPT_TABLE}: {where}"
          + (f", {len(prompt)} chars" if prompt else ""))
    print(f"\n{cdb.HOOKS_TABLE}")
    for hook in cdb.hooks(conn):
        print(f"  [{hook['weight']}] {hook['name']:18s} {hook['pattern'][:80]}")
    print(f"\n{cdb.CONSTRAINTS_TABLE}")
    for rule in cdb.constraints(conn):
        print(f"  ({rule['kind']}) {rule['text'][:100]}")
    print(f"\n{cdb.EXAMPLES_TABLE}: {len(cdb.examples(conn))} active")
    total, done = cdb.count_topics(conn, channel)
    print(f"\n{table}: {total} rows, {done} completed, {total - done} pending")
    print("  columns: " + ", ".join(cdb.columns(conn, table)))
    for row in conn.execute(
        f"SELECT id, priority, topic, {cdb.quote(cdb.COMPLETED_COLUMN)} AS done, "
        f"folder_name, pipeline_status FROM {cdb.quote(table)} ORDER BY id"
    ):
        state = "done" if row["done"] else "pending"
        extra = f"  {row['folder_name']}  [{row['pipeline_status']}]" if row["folder_name"] else ""
        print(f"  #{row['id']:<3} {state:8s} p{row['priority'] or 0}  {row['topic'][:70]}{extra}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create a channel's SQLite database, tables and seed rows.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--channel", help="Channel name. Default: CHANNEL_NAME from .env.")
    parser.add_argument("--seed-dir", help="Folder of seed files. Default: channels/<channel>/.")
    parser.add_argument("--no-seed", action="store_true", help="Create the schema only.")
    parser.add_argument("--reseed", action="store_true",
                        help="Reload settings, prompt, hooks, constraints and examples "
                             "from the seed files even when the tables are not empty.")
    parser.add_argument("--add-topic", metavar="TEXT", help="Queue one idea (topic column only).")
    parser.add_argument("--show", action="store_true", help="Print the tables after setup.")
    return parser


def main(argv: list[str] | None = None) -> int:
    common.prepare_console()
    common.load_env()
    args = build_parser().parse_args(argv)
    channel = cdb.channel_name(args.channel)
    path = cdb.db_path(channel)
    existed = path.is_file()

    conn = cdb.connect(channel, create=True)
    changes = cdb.ensure_schema(conn, channel)
    print(f"channel     {channel}")
    print(f"database    {path}  ({'existing' if existed else 'created'})")
    if changes["created"]:
        print(f"created     {', '.join(changes['created'])}")
    if changes["added_columns"]:
        print(f"columns     added {', '.join(changes['added_columns'])} to {cdb.content_table(channel)}")

    if not args.no_seed:
        folder = cdb.seed_dir(channel) if not args.seed_dir else cdb.Path(args.seed_dir).resolve()
        if folder.is_dir():
            loaded = cdb.seed_from_folder(conn, channel, folder, reseed=args.reseed)
            if loaded:
                print(f"seeded      from {folder}: "
                      + ", ".join(f"{table} +{n}" for table, n in loaded.items()))
            else:
                print(f"seeded      nothing (tables already filled; pass --reseed to reload {folder})")
        else:
            print(f"seed        no folder at {folder}; schema only")

    if args.add_topic:
        n = cdb.insert_topics(conn, channel, [{"topic": args.add_topic}])
        print(f"topic       {'queued' if n else 'already in the queue'}: {args.add_topic}")

    if args.show:
        show(conn, channel)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
