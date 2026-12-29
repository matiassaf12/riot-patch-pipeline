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


# view name -> what a row in it means
CHECKS = {
    "dq_direction_mismatch": "Riot's wording and the numbers disagree",
    "dq_unknown_abilities": "ability not in today's official list (removed in a rework, or a label)",
}

def cmd_check(con=None) -> None:
    con = con or db.connect()
    for view, meaning in CHECKS.items():
        cur = con.execute(f"SELECT * FROM {view}")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        print(f"\n{view}: {len(rows)} row(s) -- {meaning}")
        for r in rows:
            print("   " + " | ".join(f"{c}={v}" for c, v in zip(cols, r) if v is not None and c != "game"))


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
    sub.add_parser("check", help="run the data-quality checks")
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
        cmd_check()


if __name__ == "__main__":
    main()
