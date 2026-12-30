# pipeline/__main__.py
"""Command line entry point.

    uv run python -m pipeline fetch 11-08 11-10    download patch pages
    uv run python -m pipeline reference            download official agent/weapon/map names
    uv run python -m pipeline load                 parse every downloaded patch into the database
    uv run python -m pipeline load 11-08           ...or just some
    uv run python -m pipeline coverage             how much of each patch was understood
    uv run python -m pipeline check                data-quality reports (empty is good)
"""
import argparse
import json
import pathlib
import sys

from pipeline.core import load as db
from pipeline.sources import valorant


def manifest() -> dict:
    """version -> its latest fetch record (url, fetched_at)."""
    path = valorant.RAW / "manifest.jsonl"
    if not path.exists():
        return {}
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {r["version"]: r for r in records}          # later lines win


def downloaded_versions() -> list[str]:
    versions = [p.stem for p in valorant.RAW.glob("*.html") if p.stem not in valorant.EXCLUDED_PATCHES]
    return sorted(versions, key=lambda v: valorant.patch_order(v) or v)


def cmd_load(versions: list[str]) -> None:
    versions = versions or downloaded_versions()
    con = db.connect()
    ref = valorant.load_reference()
    db.load_entities(con, "valorant", *valorant.reference_entities(ref))
    db.load_stat_effects(con, "valorant", STAT_EFFECTS)
    seen = manifest()
    for v in versions:
        if v in valorant.EXCLUDED_PATCHES:
            print(f"{v}: skipped ({valorant.EXCLUDED_PATCHES[v]})")
            continue
        changes = valorant.parse(v, ref)
        events = valorant.events(v, changes, ref)
        info = seen.get(v, {})
        db.load_patch(con, "valorant", v, valorant.patch_order(v), changes, events,
                      url=info.get("url"), fetched_at=info.get("fetched_at"))
        print(f"{v}: {len(changes)} change rows, {len(events)} events")
    cmd_coverage(con)


def cmd_coverage(con=None) -> None:
    con = con or db.connect()
    rows = con.execute("""
        SELECT c.patch, c.n_structured, c.n_changes, c.coverage
        FROM parse_coverage c JOIN patches p USING (game, patch)
        ORDER BY p.patch_order
    """).fetchall()
    print(f"\n{'patch':>7} {'structured':>10} {'changes':>8} {'coverage':>9}")
    for patch, structured, changes, coverage in rows:
        shown = f"{coverage:.0%}" if coverage is not None else "-"     # a patch with no changes at all
        print(f"{patch:>7} {structured:>10} {changes:>8} {shown:>9}")


STAT_EFFECTS = pathlib.Path("data/reference/stat_effects.csv")

# view name -> (what a row in it means, does a row fail the build?)
CHECKS = {
    "dq_direction_mismatch": ("Riot's wording and the numbers disagree", True),
    "dq_continuity": ("a change starts from a value the previous patch didn't leave", True),
    "dq_continuity_across_gaps": ("a change after a gap doesn't start where the stat was last left "
                                  "(a missing change, or a unit change)", False),
    "dq_unknown_abilities": ("ability not in today's official list (removed in a rework, or a label)", False),
    "dq_unclassified_effects": ("no buff/nerf rule yet: add one to data/reference/stat_effects.csv", False),
}

def cmd_check(con=None, strict: bool = False) -> int:
    """Print every data-quality report. With strict, return 1 if a failing check has rows,
    so CI stops; the informational ones never fail."""
    con = con or db.connect()
    failed = []
    for view, (meaning, fails) in CHECKS.items():
        cur = con.execute(f"SELECT * FROM {view}")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        tag = "FAIL" if fails and rows else ("ok" if fails else "info")
        print(f"\n[{tag}] {view}: {len(rows)} row(s) -- {meaning}")
        for r in rows[:25]:
            print("   " + " | ".join(f"{c}={v}" for c, v in zip(cols, r) if v is not None and c != "game"))
        if len(rows) > 25:
            print(f"   ... and {len(rows) - 25} more")
        if fails and rows:
            failed.append(view)
    pairs = dict(con.execute("SELECT pair, count(*) FROM stat_history GROUP BY pair").fetchall())
    comparable, chained = con.execute("""
        SELECT count(*), count(*) FILTER (WHERE old_value = prev_new_value) FROM stat_history
        WHERE pair = 'gap' AND old_value IS NOT NULL AND prev_new_value IS NOT NULL""").fetchone()
    print(f"\ncontinuity: {pairs.get('consecutive', 0)} pairs in consecutive patches; "
          f"across gaps, {chained} of {comparable} comparable pairs start where the stat was last left; "
          f"{pairs.get('first seen', 0)} first sightings")
    return 1 if strict and failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m pipeline", description="VALORANT patch-notes pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    p_fetch = sub.add_parser("fetch", help="download patch pages")
    p_fetch.add_argument("versions", nargs="+", help="versions like 11-08 or 4.04")
    p_fetch.add_argument("--refetch", action="store_true", help="download again even if already saved")
    sub.add_parser("reference", help="download official agent, weapon and map names")
    p_load = sub.add_parser("load", help="parse downloaded patches into the database")
    p_load.add_argument("versions", nargs="*", help="default: every downloaded patch")
    sub.add_parser("coverage", help="show how much of each patch was parsed")
    p_check = sub.add_parser("check", help="run the data-quality checks")
    p_check.add_argument("--strict", action="store_true", help="exit with an error if a failing check has rows (for CI)")
    args = parser.parse_args()

    if args.command == "fetch":
        r = valorant.fetch_many(args.versions, skip_existing=not args.refetch)
        print(f"\nfetched {len(r['fetched'])}, already had {len(r['existing'])}, "
              f"not found {len(r['missing'])}, failed {len(r['failed'])}")
        for v in r["missing"]:
            print(f"   not found: {v}  (no page under any spelling: probably not a real patch number)")
        for f in r["failed"]:
            print(f"   failed:    {f}")
    elif args.command == "reference":
        valorant.fetch_reference()
    elif args.command == "load":
        cmd_load(args.versions)
    elif args.command == "coverage":
        cmd_coverage()
    elif args.command == "check":
        sys.exit(cmd_check(strict=args.strict))


if __name__ == "__main__":
    main()
