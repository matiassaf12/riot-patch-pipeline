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


# The patch notes live in these blocks. Everything else on the page (menus,
# the "related articles" carousel at the bottom) is site chrome, not data.
ARTICLE_BODY = '[data-testid="rich-text-html"]'

def extract(version: str) -> list[dict]:
    html = (RAW / f"{version}.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    bodies = soup.select(ARTICLE_BODY)
    if not bodies:
        # Fail loudly: a silent fallback would mix site chrome into the data.
        raise ValueError(f"{version}: no article body found; the page layout may have changed")
    out = []
    for li in (li for body in bodies for li in body.find_all("li")):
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

def is_lead_in(text: str) -> bool:
    """A bullet that introduces a list, e.g. "Incendiary now damages:".
    A bare label with a stray colon ("Cypher :") is not one."""
    return text.endswith(":") and len(text.rstrip(" :").split()) >= 2

def clean_path(path: list[str]) -> list[str]:
    """Drop commentary and list lead-ins from the path, and stray colons ("Cypher :" -> "Cypher")."""
    return [p.rstrip(" :") for p in path if not is_commentary(p) and not is_lead_in(p)]

def find_direction(text: str):
    """First direction word anywhere in the text, for lines that start with it
    ("Increased weapon equip time ... 0.4s >>> 0.7s")."""
    m = re.search(rf"\b({DIR})\b", text, re.I)
    return m[1] if m else None

# One "Agent's Ability" item: a short name, 's, then a 1-3 word ability name.
# Kept strict so ordinary sentences like "Fixed a bug where Cypher's tracers..." don't match.
TARGET = re.compile(r"[\w/.-]+(?: [\w/.-]+)?'s [\w/.-]+(?: [\w/.-]+){0,2}")

def is_target_list(text: str) -> bool:
    """True for lines like "Fade's Prowler, Omen's Paranoia, Reyna's Leer"."""
    return all(TARGET.fullmatch(part.strip()) for part in text.split(","))

def parse_targets(text: str) -> list[tuple[str, str]]:
    """"Fade's Prowler, Omen's Paranoia" -> [("Fade", "Prowler"), ("Omen", "Paranoia")]"""
    return [tuple(part.strip().split("'s ", 1)) for part in text.split(",")]

def row(line: dict, change_type: str, attribute=None, old=None, new=None, amount=None,
        unit=None, direction=None, old_text=None, new_text=None) -> dict:
    """One output row in the common shape. Every rule builds rows through this.
    old/new are values before and after; amount is a change "by" some value."""
    return {
        "game": "valorant",
        "patch": line["patch"],
        "category": line["category"],
        "path": clean_path(line["path"]),     # resolved into agent/ability in parse()
        "attribute": attribute.strip() if attribute else None,
        "old": old, "new": new, "amount": amount, "unit": unit or None,
        "old_text": old_text, "new_text": new_text,
        "direction": direction.lower() if direction else None,
        "change_type": change_type,
        "raw_text": line["line"],
    }

# --- rules: (pattern, builder), tried in order ----------------------------

def arrow_rule(m, line):
    # "Cooldown increased from 40s → 60s", "Nearsight radius increased from 5 >>> 7m"
    return [row(line, "numeric", m["attr"], old=float(m["old"]), new=float(m["new"]),
                unit=m["new_unit"] or m["old_unit"],
                direction=m["dir"] or find_direction(m["attr"]))]

def by_amount_rule(m, line):
    # "Fire rate decreased by 57.5%": the size of the change, not the values
    return [row(line, "relative", m["attr"], amount=float(m["amount"]),
                unit=m["unit"], direction=m["dir"])]

def to_value_rule(m, line):
    # "Concuss duration decreased to 2.5s": no old value on the page
    return [row(line, "numeric", m["attr"], new=float(m["new"]), unit=m["unit"], direction=m["dir"])]

def set_value_rule(m, line):
    # "Reload time modifier: 0.9": a stat's new value, not a change
    return [row(line, "new_value", m["attr"], new=float(m["new"]), unit=m["unit"])]

def value_first_rule(m, line):
    # "30s cooldown on recall": number first, then what it is
    return [row(line, "new_value", m["attr"], new=float(m["new"]), unit=m["unit"])]

# Action words -> change_type. A new phrasing is usually a new entry here, not a new rule.
# Longer phrases are tried first, so "no longer has" wins over a shorter overlap.
ACTIONS = {
    "fixed": "bug_fix",
    "updated": "updated",
    "added": "added",
    "now has": "added",
    "removed": "removed",
    "no longer has": "removed",
}
ACTION_RE = "|".join(sorted(map(re.escape, ACTIONS), key=len, reverse=True))

def action_rule(m, line):
    # "Fixed a bug where ...", "Added new 3s assist tail", "Trademark now has a range limit"
    return [row(line, ACTIONS[m["action"].lower()], m["attr"])]

RULES = [
    (re.compile(rf"(?P<attr>.+?)(?:\s+(?P<dir>{DIR}))?(?:\s+up)?(?:\s+from)?\s+"
                rf"(?P<old>{NUM})(?P<old_unit>{UNIT})\s*(?:>>>|→)\s*"
                rf"(?P<new>{NUM})(?P<new_unit>{UNIT})", re.I), arrow_rule),
    (re.compile(rf"(?P<attr>.+?)\s+(?P<dir>{DIR})\s+by\s+(?P<amount>{NUM})(?P<unit>{UNIT})(?!\w)", re.I),
     by_amount_rule),
    (re.compile(rf"(?P<attr>.+?)\s+(?P<dir>{DIR})\s+to\s+(?P<new>{NUM})(?P<unit>{UNIT})(?!\w)", re.I),
     to_value_rule),
    (re.compile(rf"^(?P<attr>[^:]+):\s*(?P<new>{NUM})(?P<unit>{UNIT})$", re.I), set_value_rule),
    (re.compile(rf"^(?P<new>{NUM})(?P<unit>{UNIT})\s+(?P<attr>[a-z][\w\s/-]*)$", re.I), value_first_rule),
    # the action word may follow a short subject ("Trademark now has ..."), at most 4 words
    (re.compile(rf"^(?:\S+\s+){{0,4}}?(?P<action>{ACTION_RE})\b\s+(?:an?\s+|the\s+)?(?P<attr>.+?)\s*$", re.I),
     action_rule),
]

# --- one line -> rows -------------------------------------------------------

def parse_line(line: dict) -> list[dict]:
    text = line["line"]

    for pattern, build in RULES:                 # 1. a real change, at any depth
        m = pattern.search(text)
        if m:
            return build(m, line)

    if line["path"] and is_target_list(text):    # 2. "who this group applies to" (only inside a group)
        r = row(line, "applies_to")
        r["targets"] = parse_targets(text)
        return [r]

    if line["path"] and is_lead_in(line["path"][-1]) and not line["has_children"]:
        # 2b. an item of a lead-in list: "Incendiary now damages:" > "Killjoy Nanoswarm"
        return [row(line, "list_item", line["path"][-1].rstrip(" :"), new_text=text)]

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