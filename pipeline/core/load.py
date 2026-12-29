# pipeline/core/load.py
"""Write parsed rows into DuckDB. Game-agnostic: any source that produces change and
event rows in the common shape can be loaded with these functions.

The load is idempotent: loading a patch replaces everything stored for that patch,
inside one transaction, so running it twice gives the same database as running it once,
and a crash halfway leaves the previous version intact.
"""
import csv
import pathlib
from itertools import groupby

import duckdb

SCHEMA = pathlib.Path("sql/schema.sql")
DB = pathlib.Path("data/patches.duckdb")

# Row key (from the parser) -> table column, in insert order.
CHANGE_COLUMNS = {
    "game": "game", "patch": "patch", "line_no": "line_no", "seq": "seq",
    "platform": "platform", "topic": "topic",
    "entity_type": "entity_type", "entity": "entity",
    "sub_entity": "sub_entity", "sub_entity_raw": "sub_entity_raw",
    "sub_entity_note": "sub_entity_note", "shared_group": "shared_group",
    "change_type": "change_type", "attribute": "attribute", "attribute_raw": "attribute_raw",
    "old": "old_value", "new": "new_value", "amount": "amount", "unit": "unit",
    "old_text": "old_text", "new_text": "new_text", "direction": "direction",
    "category": "category", "raw_text": "raw_text",
}
EVENT_COLUMNS = ["event_id", "game", "patch", "entity_type", "entity", "event", "detail", "source", "raw_text"]


def connect(path: pathlib.Path | str = DB) -> duckdb.DuckDBPyConnection:
    """Open (or create) the database and make sure every table and view exists.
    Pass ":memory:" for a throwaway database, e.g. in tests."""
    if str(path) != ":memory:":
        pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    con.execute(SCHEMA.read_text(encoding="utf-8"))
    return con


def with_seq(changes: list[dict]) -> list[dict]:
    """Number the rows each bullet produced: (line_no, seq) becomes unique per patch."""
    out = []
    for _, group in groupby(changes, key=lambda r: r["line_no"]):
        out.extend({**r, "seq": i} for i, r in enumerate(group))
    return out


def event_id(e: dict) -> str:
    return ":".join(str(e.get(k) or "") for k in ("game", "patch", "entity_type", "entity", "event", "detail"))


def load_patch(con, game: str, patch: str, patch_order: str, changes: list[dict], events: list[dict],
               url: str | None = None, fetched_at: str | None = None) -> None:
    """Replace everything stored for one patch with these rows, all or nothing."""
    change_rows = [tuple(r.get(k) for k in CHANGE_COLUMNS) for r in with_seq(changes)]
    event_rows = [(event_id(e), *(e.get(k) for k in EVENT_COLUMNS[1:])) for e in events]

    con.execute("BEGIN TRANSACTION")
    try:
        # The patch row is updated in place, not deleted: DuckDB refuses to delete a parent
        # row in the same transaction that deleted its children (a documented limitation).
        con.execute("""
            INSERT INTO patches (game, patch, patch_order, url, fetched_at) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (game, patch) DO UPDATE SET
                patch_order = excluded.patch_order, url = excluded.url,
                fetched_at = excluded.fetched_at, loaded_at = now()
        """, [game, patch, patch_order, url, fetched_at])
        for table in ("changes", "events"):
            con.execute(f"DELETE FROM {table} WHERE game = ? AND patch = ?", [game, patch])
        if change_rows:
            cols = ", ".join(CHANGE_COLUMNS.values())
            marks = ", ".join("?" * len(CHANGE_COLUMNS))
            con.executemany(f"INSERT INTO changes ({cols}) VALUES ({marks})", change_rows)
        if event_rows:
            con.executemany(f"INSERT INTO events ({', '.join(EVENT_COLUMNS)}) "
                            f"VALUES ({', '.join('?' * len(EVENT_COLUMNS))})", event_rows)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")                # leave the previous version of this patch untouched
        raise


def load_entities(con, game: str, entities: list[tuple], abilities: list[tuple]) -> None:
    """Replace the official name lists for one game."""
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute("DELETE FROM entities WHERE game = ?", [game])
        con.execute("DELETE FROM abilities WHERE game = ?", [game])
        if entities:
            con.executemany("INSERT INTO entities VALUES (?, ?, ?)", [(game, t, n) for t, n in entities])
        if abilities:
            con.executemany("INSERT INTO abilities VALUES (?, ?, ?)", [(game, a, ab) for a, ab in abilities])
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def load_stat_effects(con, game: str, path: pathlib.Path | str) -> int:
    """Replace the buff/nerf rules for one game with the rows of a CSV
    (priority, pattern, higher_is, note). Returns how many rules were loaded."""
    with open(path, encoding="utf-8", newline="") as f:
        rules = [(game, int(r["priority"]), r["pattern"], r["higher_is"], r.get("note"))
                 for r in csv.DictReader(f)]
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute("DELETE FROM stat_effects WHERE game = ?", [game])
        if rules:
            con.executemany("INSERT INTO stat_effects VALUES (?, ?, ?, ?, ?)", rules)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(rules)
