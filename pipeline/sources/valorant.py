# pipeline/sources/valorant.py
import time, json, datetime, pathlib, requests
from bs4 import BeautifulSoup, Tag
import re


RAW = pathlib.Path("data/raw/valorant")
BASE = "https://playvalorant.com/en-us/news/game-updates/valorant-patch-notes-{}"

def own_text(li: Tag) -> str:
    """Text of this bullet only, skipping any list nested inside it."""
    parts = []
    for child in li.children:
        if isinstance(child, Tag):
            if child.name in ("ul", "ol"):
                continue
            parts.append(child.get_text(" ", strip=True))
        else:
            parts.append(str(child).strip())
    return " ".join(p for p in parts if p)

def fetch(version: str) -> None:          # version like "11-08"
    url = BASE.format(version)
    resp = requests.get(url, timeout=30, headers={"User-Agent": "riot-patch-pipeline (student project)"})
    resp.raise_for_status()                # stop on 404s or errors
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / f"{version}.html").write_text(resp.text, encoding="utf-8")
    with open(RAW / "manifest.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"version": version, "url": url,
                            "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}) + "\n")
    time.sleep(2)                          # be polite to the server


def extract(version: str) -> list[dict]:
    html = (RAW / f"{version}.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for li in soup.find_all("li"):
        h2 = li.find_previous("h2")
        h3 = li.find_previous("h3")
        out.append({
            "patch": version,
            "section": h2.get_text(" ", strip=True) if h2 else None,
            "category": h3.get_text(" ", strip=True) if h3 else None,
            "path": [own_text(p) for p in reversed(li.find_parents("li"))],
            "line": own_text(li),
            "has_children": li.find(["ul", "ol"]) is not None,
        })
    return out


NUM = r"\d+(?:\.\d+)?"          # 40, 1.2, 2.25
UNIT = r"[a-z%]*"               # s, m, x, %, or nothing
DIR = r"increased|decreased|reduced"

# --- helpers ---------------------------------------------------------------

def is_commentary(text: str) -> bool:
    """Long designer prose with no numbers, not an actual change."""
    return len(text.split()) > 12 and not re.search(r"\d", text)

def clean_path(path: list[str]) -> list[str]:
    """Drop commentary paragraphs that ended up as parents in the path."""
    return [p for p in path if not is_commentary(p)]

AFFECTED = re.compile(r"^[^,]+'s [^,]+(?:,\s*[^,]+'s [^,]+)*$")

def parse_targets(text: str) -> list[tuple[str, str]]:
    """"Fade's Prowler, Omen's Paranoia" -> [("Fade", "Prowler"), ("Omen", "Paranoia")]"""
    return [tuple(part.strip().split("'s ", 1)) for part in text.split(",")]

def row(line: dict, change_type: str, attribute=None, old=None, new=None,
        unit=None, direction=None, old_text=None, new_text=None) -> dict:
    """One output row in the common shape. Every rule builds rows through this."""
    return {
        "game": "valorant",
        "patch": line["patch"],
        "category": line["category"],
        "path": clean_path(line["path"]),     # resolved into agent/ability in parse()
        "attribute": attribute.strip() if attribute else None,
        "old": old, "new": new, "unit": unit or None,
         "old_text": old_text, "new_text": new_text,
        "direction": direction.lower() if direction else None,
        "change_type": change_type,
        "raw_text": line["line"],
    }

# --- rules: (pattern, builder), tried in order ----------------------------

def arrow_rule(m, line):
    # "Cooldown increased from 40s → 60s", "Nearsight radius increased from 5 >>> 7m"
    return [row(line, "numeric", m["attr"], float(m["old"]), float(m["new"]),
                m["new_unit"] or m["old_unit"], m["dir"])]

def to_value_rule(m, line):
    # "Concuss duration decreased to 2.5s": no old value on the page
    return [row(line, "numeric", m["attr"], None, float(m["new"]), m["unit"], m["dir"])]

def set_value_rule(m, line):
    # "Reload time modifier: 0.9": a stat's new value, not a change
    return [row(line, "new_value", m["attr"], None, float(m["new"]), m["unit"])]

RULES = [
    (re.compile(rf"(?P<attr>.+?)(?:\s+(?P<dir>{DIR}))?(?:\s+up)?(?:\s+from)?\s+"
                rf"(?P<old>{NUM})(?P<old_unit>{UNIT})\s*(?:>>>|→)\s*"
                rf"(?P<new>{NUM})(?P<new_unit>{UNIT})", re.I), arrow_rule),
    (re.compile(rf"(?P<attr>.+?)\s+(?P<dir>{DIR})\s+to\s+(?P<new>{NUM})(?P<unit>{UNIT})\b", re.I),
     to_value_rule),
    (re.compile(rf"^(?P<attr>[^:]+):\s*(?P<new>{NUM})(?P<unit>{UNIT})$", re.I), set_value_rule),
]

# --- one line -> rows -------------------------------------------------------

def parse_line(line: dict) -> list[dict]:
    text = line["line"]

    for pattern, build in RULES:                 # 1. a real change, at any depth
        m = pattern.search(text)
        if m:
            return build(m, line)

    if AFFECTED.match(text):                     # 2. "who this group applies to"
        r = row(line, "applies_to")
        r["targets"] = parse_targets(text)
        return [r]

    if is_commentary(text):                      # 3. designer prose
        return [row(line, "commentary")]

    if line["has_children"]:                     # 4. a label like "Breach" or "Nearsights"
        return []

    return [row(line, "qualitative")]            # 5. a change in words, e.g. "now reveals enemies"

# --- whole patch -------------------------------------------------------------

def parse(version: str) -> list[dict]:
    rows = [r for line in extract(version) for r in parse_line(line)]

    # Pass 1: find shared groups and who they apply to
    targets = {tuple(r["path"]): r["targets"] for r in rows if r["change_type"] == "applies_to"}

    # Pass 2: turn each path into agent/ability, copying shared changes to every target
    out = []
    for r in rows:
        if r["change_type"] == "applies_to":
            continue
        path = tuple(r.pop("path"))
        if path in targets:                      # shared effect, e.g. Nearsights
            for agent, ability in targets[path]:
                out.append({**r, "agent": agent, "ability": ability, "shared_group": path[-1]})
        else:                                    # normal agent change, e.g. Breach > Fault Line
            out.append({**r, "agent": path[0] if path else None,
                        "ability": path[1] if len(path) > 1 else None, "shared_group": None})
    return out


if __name__ == "__main__":
    import sys
    for version in sys.argv[1:]:          # the versions you type after the command
        print(f"Fetching {version}...")
        fetch(version)
    print("Done.")