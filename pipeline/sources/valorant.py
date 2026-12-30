# pipeline/sources/valorant.py
"""VALORANT source: fetch raw pages, extract bullet lines, parse them into rows.

    fetch(version)      download one patch page        -> data/raw/valorant/<version>.html
    fetch_reference()   download official name lists   -> data/raw/valorant_api/*.json
    extract(version)    HTML -> bullet lines with headings and path
    parse(version)      lines -> change rows (one per stat change, per agent/ability)
    events(version)     lifecycle events: introduced, reworked, map pool in/out, disabled...
"""
import csv, datetime, difflib, functools, json, pathlib, re, time

import requests
from bs4 import BeautifulSoup, Tag


RAW = pathlib.Path("data/raw/valorant")
BASE = "https://playvalorant.com/en-us/news/game-updates/valorant-patch-notes-{}"
HEADERS = {"User-Agent": "riot-patch-pipeline (student project)"}

# Patches that aren't real data. Kept in code so the exclusion is visible and documented.
EXCLUDED_PATCHES = {"2004": "April Fools joke patch: the changes are fake"}


# =============================================================================
# Fetch
# =============================================================================

def _log_fetch(folder: pathlib.Path, name: str, url: str) -> None:
    with open(folder / "manifest.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"version": name, "url": url,
                            "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}) + "\n")

def fetch(version: str) -> None:          # version like "11-08"
    url = BASE.format(version)
    resp = requests.get(url, timeout=30, headers=HEADERS)
    resp.raise_for_status()                # stop on 404s or errors
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / f"{version}.html").write_text(resp.text, encoding="utf-8", newline="")   # newline="": exact text, no CRLF on Windows
    _log_fetch(RAW, version, url)
    time.sleep(2)                          # be polite to the server


def slug_candidates(version: str) -> list[str]:
    """Riot's URLs aren't consistent about leading zeros: 1.0 is '1-0', 11.08 is '11-08',
    4.04 may be '4-04' or '4-4'. Try the spellings in that order, without duplicates."""
    m = re.fullmatch(r"(\d+)[-.](\d+)([a-z]?)", version)
    if not m:
        return [version]
    major, minor, suffix = int(m[1]), int(m[2]), m[3]
    out = []
    for cand in (f"{major}-{minor:02d}{suffix}", f"{major}-{minor}{suffix}"):
        if cand not in out:
            out.append(cand)
    return out


def fetch_many(versions: list[str], skip_existing: bool = True) -> dict:
    """Fetch several patches. A version that doesn't exist (404) is reported and skipped,
    instead of stopping the whole run. Already-downloaded pages are kept as they are:
    raw files are never re-fetched unless asked."""
    result = {"fetched": [], "existing": [], "missing": [], "failed": []}
    for version in versions:
        if version in EXCLUDED_PATCHES:
            continue
        candidates = slug_candidates(version)
        have = next((c for c in candidates if (RAW / f"{c}.html").exists()), None)
        if skip_existing and have:
            result["existing"].append(have)
            continue
        for slug in candidates:
            try:
                print(f"Fetching {slug}...")
                fetch(slug)
                result["fetched"].append(slug)
                break
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 404:
                    time.sleep(1)
                    continue                   # try the next spelling
                result["failed"].append(f"{slug}: {e}")
                break
            except requests.RequestException as e:
                result["failed"].append(f"{slug}: {e}")
                break
        else:
            result["missing"].append(version)
    return result


# Official name lists, used to recognise agents, weapons and maps in headings.
REF_RAW = pathlib.Path("data/raw/valorant_api")
REF_URLS = {
    "agents": "https://valorant-api.com/v1/agents?isPlayableCharacter=true",
    "weapons": "https://valorant-api.com/v1/weapons",
    "maps": "https://valorant-api.com/v1/maps",
}

def fetch_reference() -> None:
    """Save the raw API responses untouched, like the patch pages."""
    REF_RAW.mkdir(parents=True, exist_ok=True)
    for name, url in REF_URLS.items():
        resp = requests.get(url, timeout=30, headers=HEADERS)
        resp.raise_for_status()
        (REF_RAW / f"{name}.json").write_text(resp.text, encoding="utf-8", newline="")   # newline="": exact text, no CRLF on Windows
        _log_fetch(REF_RAW, name, url)
        time.sleep(1)


# =============================================================================
# Reference names
# =============================================================================

def norm(name: str) -> str:
    """Compare names loosely: case, curly apostrophes and extra spaces don't matter."""
    return re.sub(r"\s+", " ", name.replace("’", "'")).strip().lower()

def display_name(name: str) -> str:
    """The API's spelling is the latest, but its capitalisation is inconsistent
    ("ALARMBOT", "ZERO/point", "Pick-me-up"). Apply one rule so names read the way
    the patch notes write them: KAY/O-style slash names in capitals ("ZERO/POINT"),
    shouting or lower-case words in title case ("Alarmbot", "Pick-Me-Up"). Names that are
    already normal ("Viper's Pit", "Tour De Force") are left alone."""
    def fix(word: str) -> str:
        if "/" in word:
            return word.upper()
        parts = word.split("-")
        if word.isupper() and len(word) > 1 or any(p[:1].islower() for p in parts[1:]):
            return "-".join(p[:1].upper() + p[1:].lower() for p in parts)
        return word
    return " ".join(fix(w) for w in name.split(" "))

def reference_from_api(agents: dict, weapons: dict, maps: dict) -> dict:
    """Turn the three API responses into lookup tables: norm(name) -> official name."""
    return {
        "agent": {norm(a["displayName"]): a["displayName"] for a in agents["data"]},
        "weapon": {norm(w["displayName"]): w["displayName"] for w in weapons["data"]},
        "map": {norm(m["displayName"]): m["displayName"] for m in maps["data"]},
        # norm(ability) -> (agent, ability). An ability name shared by two agents is
        # ambiguous, so it's left out rather than guessed.
        "ability": _unique_abilities(agents["data"]),
        # agent -> all its abilities, for the abilities table
        "agent_abilities": {a["displayName"]: [display_name(ab["displayName"]) for ab in a.get("abilities", [])
                                               if ab.get("displayName")] for a in agents["data"]},
    }

def _unique_abilities(agents: list[dict]) -> dict:
    seen, out = {}, {}
    for a in agents:
        for ab in a.get("abilities", []):
            name = ab.get("displayName")
            if name:
                seen.setdefault(norm(name), set()).add((a["displayName"], display_name(name)))
    for key, owners in seen.items():
        if len(owners) == 1:
            out[key] = next(iter(owners))
    return out

@functools.lru_cache(maxsize=1)
def load_reference() -> dict:
    files = {name: REF_RAW / f"{name}.json" for name in REF_URLS}
    missing = [str(p) for p in files.values() if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"Reference data missing: {missing}. "
            "Run: uv run python -m pipeline.sources.valorant reference")
    data = {name: json.loads(p.read_text(encoding="utf-8")) for name, p in files.items()}
    return reference_from_api(data["agents"], data["weapons"], data["maps"])


def reference_entities(ref: dict | None = None) -> tuple[list[tuple], list[tuple]]:
    """(entities, abilities) for the database: [(type, name)], [(agent, ability)]."""
    ref = ref or load_reference()
    entities = [(etype, name) for etype in ("agent", "weapon", "map") for name in sorted(ref[etype].values())]
    abilities = sorted({(agent, ab) for agent, abs_ in ref["agent_abilities"].items() for ab in abs_})
    return entities, abilities


# =============================================================================
# Extract: HTML -> bullet lines
# =============================================================================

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

def list_label(lst: Tag):
    """A short, fully bold paragraph right before a list labels that list. Patch 3.0 writes
    abilities this way: <h3>SAGE</h3> <p><strong>Slow Orb (Q)</strong></p> <ul><li>Cost ...</li></ul>.
    Prose paragraphs, partly bold ones and long ones are not labels."""
    prev = lst.find_previous_sibling()
    if prev is None or prev.name != "p":
        return None
    text = prev.get_text(" ", strip=True)
    bold = " ".join(b.get_text(" ", strip=True) for b in prev.find_all(["strong", "b"]))
    if text and bold == text and len(text.split()) <= 6 and not text.endswith("."):
        return text
    return None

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
    # Only headings inside the article count: some pages have an <h2> in the footer,
    # which would make every real bullet look like it came "before the first section".
    page_has_sections = any(body.find("h2") for body in bodies)
    out = []
    for line_no, li in enumerate(li for body in bodies for li in body.find_all("li")):
        h2 = li.find_previous("h2")
        h3 = li.find_previous("h3")
        if h3 is not None and h2 is not None and h3.find_previous("h2") is not h2:
            h3 = None                      # that h3 belongs to an earlier section, not this one
        out.append({
            "patch": version,
            "line_no": line_no,            # position on the page: with patch, identifies the line
            "section": h2.get_text(" ", strip=True) if h2 else None,
            "category": h3.get_text(" ", strip=True) if h3 else None,
            # the bullets above this one, led by the bold label of its outermost list if it has one
            "path": [l for l in [list_label(li.find_parents(["ul", "ol"])[-1])] if l]
                    + [own_text(p) for p in reversed(li.find_parents("li"))],
            "line": own_text(li),
            "has_children": li.find(["ul", "ol"]) is not None,
            # Recent patches open with a TL;DR list before the first section heading.
            # It repeats the detailed notes below, so it's tagged rather than counted twice.
            "before_first_section": page_has_sections and h2 is None,
        })
    return out


# =============================================================================
# Headings -> platform and topic
# =============================================================================

PLATFORMS = {"ALL PLATFORMS": "all", "PC ONLY": "pc", "PC": "pc",
             "CONSOLE ONLY": "console", "CONSOLE": "console"}

# Tried in order; the first keyword found in a heading decides its topic.
TOPICS = [
    (r"KNOWN ISSUES?", "known_issues"),
    (r"BUG FIX(?:ES)?", "bug_fixes"),
    (r"AGENTS?", "agents"),
    (r"WEAPONS?", "weapons"),
    (r"PREMIER", "premier"),
    (r"COMPETITIVE|RANKED", "competitive"),
    (r"MAP POOL|MAPS?", "maps"),
    (r"MODES?", "modes"),
    (r"ESPORTS", "esports"),
    (r"PLAYER BEHAVIOU?R", "player_behavior"),
    (r"PERFORMANCE", "performance"),
    (r"GAMEPLAY", "gameplay"),
    (r"HUD|UI|CLIENT|QUALITY OF LIFE|SOCIAL", "client_ui"),
    (r"GENERAL", "general"),
]

def topic_of(heading):
    if not heading:
        return None
    for pattern, topic in TOPICS:
        if re.search(rf"\b(?:{pattern})\b", heading, re.I):
            return topic
    return None

def heading_info(section, category) -> tuple[str, str | None]:
    """(platform, topic) for a line. The more specific heading (category) wins for topic."""
    platform = "all"
    for h in (section, category):
        if h and h.strip().upper() in PLATFORMS:
            platform = PLATFORMS[h.strip().upper()]
    topic = topic_of(category) or topic_of(section)
    return platform, topic

def patch_order(version: str):
    """'11-07b' -> '11.07b', '1-0' -> '01.00'. Sorts correctly as plain text."""
    m = re.fullmatch(r"(\d+)-(\d+)([a-z]?)", version)
    return f"{int(m[1]):02d}.{int(m[2]):02d}{m[3]}" if m else None


# =============================================================================
# Parse helpers
# =============================================================================

NUM = r"\d+(?:\.\d+)?"          # 40, 1.2, 2.25
UNIT = r"[a-z%]*"               # s, m, x, %, or nothing
DIR = r"increased|decreased|reduced|increasing|decreasing|reducing"
# Store one spelling per direction, so "increasing sprint time" reads as "increased".
DIR_WORD = {"increasing": "increased", "decreasing": "decreased", "reducing": "reduced"}

def is_commentary(text: str) -> bool:
    """Long designer prose with no numbers, not an actual change."""
    return len(text.split()) > 12 and not re.search(r"\d", text)

def is_lead_in(text: str) -> bool:
    """A bullet that introduces a list, e.g. "Incendiary now damages:".
    A bare label with a stray colon ("Cypher :") is not one."""
    return text.endswith(":") and len(text.rstrip(" :").split()) >= 2

# A path item that starts like a sentence about a change is a statement, not a name:
# "Changed to the signature ability slot", "Now reveals enemies hit".
STATEMENT_START = re.compile(r"(?:changed|added|fixed|updated|removed|reworked|now|no longer|"
                             rf"{DIR})\b", re.I)

def is_name_like(text: str) -> bool:
    """Path items become entity and ability names, and names are short. Long prose
    ("Following up from our updates to Duelist in 8.11, ...") and change lines that have
    sub-bullets ("Time to get a kill: 12s >>> 10s") are not names."""
    return (len(text.split()) <= 12 and not re.search(r">>|→", text)
            and not STATEMENT_START.match(text)
            and not text.rstrip().endswith((".", "!", "?")))    # "Iso goes live!" is a sentence, not a name

def clean_path(path: list[str]) -> list[str]:
    """Keep only name-like items of the path, without list lead-ins or "This applies to ..."
    bullets, and without stray colons ("Cypher :" -> "Cypher")."""
    return [p.rstrip(" :") for p in path
            if is_name_like(p) and not is_commentary(p) and not is_lead_in(p) and not parse_applies_to(p)]

def find_direction(text: str):
    """The direction word closest to the numbers, i.e. the last one in the attribute text.
    "Increased weapon equip time ... 0.4s >>> 0.7s" -> increased.
    "Battery drain reduced, increasing sprint time ... 12s → 16s" -> increasing, not reduced:
    the numbers belong to the last clause."""
    found = re.findall(rf"\b({DIR})\b", text, re.I)
    return found[-1] if found else None

def split_marker(name: str) -> tuple[str, str | None]:
    """'Trademark (C)' -> ('Trademark', 'C'); 'Storm Surge (New)' -> ('Storm Surge', 'new');
    'Drift (Passive)' -> ('Drift', 'passive')."""
    m = re.fullmatch(r"(?P<name>.+?)\s*\((?P<mark>[CQEX]|New|Passive)\)", name.strip(), re.I)
    if not m:
        return name.strip(), None
    mark = m["mark"]
    return m["name"], (mark.lower() if len(mark) > 1 else mark.upper())

# One "Agent's Ability" item: a short name (1-2 words), 's, then a 1-3 word ability name.
# Kept strict so ordinary sentences like "Fixed a bug where Cypher's tracers..." don't match.
OWNER = r"[\w/.-]+(?: [\w/.-]+)?"
ABILITY = r"[\w/.-]+(?: [\w/.-]+){0,2}"

def target_items(text: str) -> list[str]:
    """Split "Clove's Meddle , Deadlock's Gravnet and Barrier Mesh, and Viper's Poison Cloud ."
    into its items. Curly apostrophes and stray spaces before commas are tidied first."""
    t = re.sub(r"\s+([,.])", r"\1", text.replace("’", "'")).strip().rstrip(".")
    return [p.strip() for p in re.split(r",\s*(?:and\s+)?|\s+and\s+", t) if p.strip()]

def parse_target_items(text: str) -> list[tuple[str | None, str]]:
    """Items -> (agent, ability). An item without an owner belongs to the last agent named:
    "Deadlock's Gravnet and Barrier Mesh" -> (Deadlock, Gravnet), (Deadlock, Barrier Mesh).
    Before any agent is named the owner is None, filled in later from the headings."""
    out, owner = [], None
    for item in target_items(text):
        if "'s " in item:
            owner, item = item.split("'s ", 1)
        out.append((owner, item.strip()))
    return out

def is_target_list(text: str) -> bool:
    """True for lines like "Fade's Prowler, Omen's Paranoia, Reyna's Leer" or "Gekko’s Wingman":
    every item is a short name, and the first one names its agent."""
    items = target_items(text)
    if not items or "'s " not in items[0]:
        return False
    return all(re.fullmatch(rf"(?:{OWNER}'s )?{ABILITY}", i) for i in items)

APPLIES_TO = re.compile(r"^(?:this|these|it)\s+(?:change\s+)?applies?\s+to\s+(?:both\s+)?(?P<list>.+?)\.?$", re.I)

def parse_applies_to(text: str):
    """"This applies to both Trademark and Tour De Force" -> [(None, "Trademark"), (None, "Tour De Force")].
    The agent is None here and filled in from the headings in parse()."""
    m = APPLIES_TO.match(text.strip())
    if not m:
        return None
    return parse_target_items(m["list"]) or None

# One spelling per unit, so "12s" and "12 seconds" compare as the same thing.
UNIT_ALIASES = {"sec": "s", "secs": "s", "second": "s", "seconds": "s",
                "meter": "m", "meters": "m", "metre": "m", "metres": "m", "credit": "credits"}

def row(line: dict, change_type: str, attribute=None, old=None, new=None, amount=None,
        unit=None, direction=None, old_text=None, new_text=None, platform=None) -> dict:
    """One output row in the common shape. Every rule builds rows through this.
    old/new are values before and after; amount is a change "by" some value."""
    heading_platform, topic = heading_info(line["section"], line["category"])
    platform = platform or heading_platform
    return {
        "game": "valorant",
        "patch": line["patch"],
        "line_no": line.get("line_no"),
        "patch_order": patch_order(line["patch"]),
        "platform": platform,
        "topic": topic,
        "section": line["section"],
        "category": line["category"],
        "path": clean_path(line["path"]),     # resolved into entity/sub_entity in parse()
        # "Slow" > "This applies to both Trademark and Tour De Force" > "Reduced duration 6s >>> 4s":
        # the targets can sit above the change, not only beside it
        "inherited_targets": next((t for t in map(parse_applies_to, line["path"]) if t), None),
        "raw_path": list(line["path"]),       # used to group rows; not stored
        "has_children": line["has_children"],
        "attribute": attribute.strip() if attribute else None,
        "old": old, "new": new, "amount": amount,
        "unit": UNIT_ALIASES.get(unit.lower(), unit) if unit else None,
        "old_text": old_text, "new_text": new_text,
        "direction": DIR_WORD.get(direction.lower(), direction.lower()) if direction else None,
        "change_type": change_type,
        "raw_text": line["line"],
    }


# =============================================================================
# Rules: (pattern, builder), tried in order
# =============================================================================

def arrow_rule(m, line):
    # "Cooldown increased from 40s → 60s", "Nearsight radius increased from 5 >>> 7m"
    # A direction word at the start ("Reduced duration 6s >>> 4s") moves out of the attribute.
    # With several clauses, the numbers belong to the last one:
    # "Battery drain reduced, increasing sprint time with full battery from 12s → 16s"
    attr = m["attr"]
    direction = m["dir"] or find_direction(attr)
    # A leading "Level 3:" scopes the value to one level of the ability: keep it, or a per-level
    # value gets compared with the ability's plain stat.
    level = re.match(r"^\s*(level\s+\d+)\s*:\s*", attr, re.I)
    # the numbers belong to the last clause or sentence: "Added a 25s recharge. Ammo decreased 2 → 1"
    attr = re.split(r",|\.\s+|;\s*", attr)[-1]
    attr = re.sub(rf"^\s*(?:{DIR})\s+", "", attr, flags=re.I)
    if m["rest"]:                          # "Aftershock now deals" + "damage to non-players"
        attr = f"{attr} {m['rest'].strip()}"
    if level and not attr.lower().startswith(level[1].lower()):
        attr = f"{attr} ({level[1].lower()})"           # "Ammo (level 3)"
    platform = None
    if attr.strip(" :").lower() in ("pc", "console") and line["path"]:
        # Cypher > Trapwire > "Windup decreased" > "PC: 1.5s → 0.9s": the stat is in the parent
        # bullet and this line is one platform's value
        platform = attr.strip(" :").lower()
        parent = line["path"][-1]
        direction = direction or find_direction(parent)
        attr = re.sub(rf"\s+(?:{DIR})$", "", parent, flags=re.I)
    return [row(line, "numeric", attr, old=float(m["old"]), new=float(m["new"]),
                unit=m["new_unit"] or m["old_unit"] or m["unit_word"], direction=direction,
                platform=platform)]

def from_to_rule(m, line):
    # "Missile speed increased from 7000 to 10000": a change written without an arrow
    return [row(line, "numeric", m["attr"], old=float(m["old"]), new=float(m["new"]),
                unit=m["new_unit"] or m["old_unit"], direction=m["dir"])]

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

def attr_value_rule(m, line):
    # "Cost 300 credits": short attribute, then the value and a unit word
    return [row(line, "new_value", m["attr"], new=float(m["new"]), unit=m["unit"])]

def map_pool_rule(m, line):
    # "PEARL and SPLIT are IN the COMPETITIVE and DEATHMATCH queues." -> one row per map
    status = m["status"].lower()                       # "in" / "out"
    rows = []
    for name in re.split(r"\s*(?:,|\band\b)\s*", m["maps"]):
        if name:
            r = row(line, "map_pool", m["queues"].strip().lower(), new_text=status)
            r["path"] = [name.title()]                 # the map is named in the text, not the path
            rows.append(r)
    return rows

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

UNIT_WORD = rf"credits?|seconds?|meters?|{UNIT}"

RULES = [
    (re.compile(rf"(?P<attr>.+?)(?:\s+(?P<dir>{DIR}))?(?:\s+up)?(?:\s+from)?\s+"
                rf"(?P<old>{NUM})(?P<old_unit>{UNIT})\s*(?:>>>|>>|→)\s*"
                rf"(?P<new>{NUM})(?P<new_unit>{UNIT})(?:\s+(?P<unit_word>seconds?|meters?|credits?)\b)?"
                rf"(?:\s+(?P<rest>[a-z(][^.;]*))?",
                re.I), arrow_rule),
    (re.compile(rf"(?P<attr>.+?)\s+(?P<dir>{DIR})\s+from\s+(?P<old>{NUM})(?P<old_unit>{UNIT})\s+to\s+"
                rf"(?P<new>{NUM})(?P<new_unit>{UNIT})(?!\w)", re.I), from_to_rule),
    (re.compile(rf"(?P<attr>.+?)\s+(?P<dir>{DIR})\s+by\s+(?P<amount>{NUM})(?P<unit>{UNIT})(?!\w)", re.I),
     by_amount_rule),
    (re.compile(rf"(?P<attr>.+?)\s+(?P<dir>{DIR})\s+to\s+(?P<new>{NUM})(?P<unit>{UNIT})(?!\w)", re.I),
     to_value_rule),
    (re.compile(rf"^(?P<attr>[^:]+):\s*(?P<new>{NUM})(?P<unit>{UNIT})$", re.I), set_value_rule),
    (re.compile(rf"^(?P<new>{NUM})(?P<unit>{UNIT})\s+(?P<attr>[a-z][\w\s/-]*)$", re.I), value_first_rule),
    (re.compile(rf"^(?P<attr>[a-z][a-z ]{{0,30}}?)\s+(?P<new>{NUM})\s*(?P<unit>{UNIT_WORD})$", re.I),
     attr_value_rule),
    (re.compile(r"^(?P<maps>.+?)\s+(?:is|are)\s+(?P<status>IN|OUT)\s+(?:of\s+)?the\s+(?P<queues>.+?)\s+queues?\b",
                re.I), map_pool_rule),
    # the action word may follow a short subject ("Trademark now has ..."), at most 4 words
    (re.compile(rf"^(?:\S+\s+){{0,4}}?(?P<action>{ACTION_RE})\b\s+(?:an?\s+|the\s+)?(?P<attr>.+?)\s*$", re.I),
     action_rule),
]


# =============================================================================
# One line -> rows
# =============================================================================

def parse_line(line: dict) -> list[dict]:
    text = line["line"]

    if heading_info(line["section"], line["category"])[1] == "known_issues":
        return [row(line, "known_issue")]       # 0. bugs still in the game: not changes

    if line.get("before_first_section"):
        return [row(line, "summary")]           # 0b. the TL;DR list: repeats the details below

    for pattern, build in RULES:                 # 1. a real change, at any depth
        m = pattern.search(text)
        if m:
            return build(m, line)

    if line["path"] and is_target_list(text):    # 2. "who this group applies to" (only inside a group)
        r = row(line, "applies_to")
        r["targets"] = parse_target_items(text)
        return [r]

    same_agent = parse_applies_to(text) if line["path"] else None
    if same_agent:                               # 2a. "This applies to both Trademark and Tour De Force"
        r = row(line, "applies_to")
        r["targets"] = same_agent
        return [r]

    if line["path"] and is_lead_in(line["path"][-1]) and not line["has_children"]:
        # 2b. an item of a lead-in list: "Incendiary now damages:" > "Killjoy Nanoswarm"
        return [row(line, "list_item", line["path"][-1].rstrip(" :"), new_text=text)]

    if is_commentary(text):                      # 3. designer prose
        return [row(line, "commentary")]

    if line["has_children"] and len(text.split()) < 4:
        return []                                # 4. a label like "Breach" or "Nearsights"
    # A longer bullet with children is a statement whose children say who it applies to:
    # "Certain Agent ability deployables can now be concussed." > "Gekko’s Wingman", ...

    return [row(line, "qualitative")]            # 5. a change in words, e.g. "now reveals enemies"


# =============================================================================
# Entities: which agent / weapon / map a row is about
# =============================================================================

def name_key(name: str) -> str:
    """A spelling-proof key: no case, spaces, punctuation or plural s.
    "Flash Point" / "Flashpoint", "Seeker" / "Seekers", "Viper’s Pit" / "Viper's Pit",
    "Pick Me Up" / "Pick-Me-Up" and "Thrash <" / "Thrash" all get the same key."""
    key = re.sub(r"[^a-z0-9]", "", norm(name))
    return key[:-1] if key.endswith("s") else key

def official_ability(agent: str, name: str | None, ref: dict):
    """The current official spelling of one of this agent's abilities, or None if the
    agent has no such ability today (removed in a rework, or not an ability at all)."""
    if not name:
        return None
    matches = [ab for ab in ref["agent_abilities"].get(agent, []) if name_key(ab) == name_key(name)]
    return matches[0] if len(matches) == 1 else None

# Group labels that sit where an ability name would: "VFX Improvements", "Quality of Life".
GENERIC_LABEL = re.compile(r"\b(?:improvements?|quality of life|general|bug fix(?:es)?|updates?|"
                           r"adjustments?|changes?|misc(?:ellaneous)?|other)\b", re.I)

def canonical(ent: dict, ref: dict) -> dict:
    """Use the current official spelling for the ability, keeping what the page said.
    A group label in the ability's place is dropped (sub_entity_raw still has it)."""
    raw = ent["sub_entity"]
    if ent["entity_type"] == "agent" and raw:
        official = official_ability(ent["entity"], raw, ref)
        if official:
            ent = {**ent, "sub_entity": official}
        elif GENERIC_LABEL.search(raw) and len(raw.split()) <= 4:
            ent = {**ent, "sub_entity": None}
        else:
            ent = {**ent, "sub_entity": raw.strip(" <>:-")}
    return {**ent, "sub_entity_raw": raw}

def official_agent(name: str | None, ref: dict):
    """Official agent name, tolerating case and small typos in the notes ("Pheonix")."""
    if not name:
        return None
    key = norm(name)
    if key in ref["agent"]:
        return ref["agent"][key]
    close = difflib.get_close_matches(key, list(ref["agent"]), n=1, cutoff=0.8)
    return ref["agent"][close[0]] if close else None

# Different spellings of the same stat -> one name. Matched on the lower-cased attribute.
# Words that change the meaning stay: "fire rate increase" (a % bonus) and
# "fire rate modifier" (a multiplier) are different measurements, so they stay different.
ATTRIBUTE_ALIASES = {
    "ult points": "ultimate points",
    "ult point cost": "ultimate points",
    "ultimate point cost": "ultimate points",
    "cd": "cooldown",
    "firing rate": "fire rate",
    "firing rate modifier": "fire rate modifier",
    "hp": "health",
}

def canonical_attribute(attr: str | None) -> str | None:
    """One spelling per stat, in lower case, so searches don't depend on capitalisation."""
    if not attr:
        return None
    a = re.sub(r"\s+", " ", attr.replace("’", "'")).strip(" :,-").lower()
    a = re.sub(r"^(?:now\s+)?(?:deals|has|does)\s+", "", a)       # "now deals damage to ..." -> "damage to ..."
    a = re.sub(rf"\s+(?:{DIR})(?:\s+by)?\s+{NUM}\s*%?$", "", a)       # "projectile speed increased 20%" -> "projectile speed"
    a = re.sub(r"\s+(?:is|are|was)$", "", a)                         # "cooldown is" -> "cooldown"
    return ATTRIBUTE_ALIASES.get(a, a) or None

def split_ability(agent: str, attr: str | None, ref: dict):
    """"Aftershock now deals damage ..." under a Breach heading -> ("Aftershock", "now deals damage ...").
    Only this agent's abilities are tried, so spelling-proof matching is safe here."""
    if not attr:
        return None, attr
    words = attr.split()
    for k in range(min(4, len(words)), 0, -1):                 # longest ability name first
        found = official_ability(agent, " ".join(words[:k]), ref)
        if found:
            return found, " ".join(words[k:]) or attr
    return None, attr

def resolve(category, path, ref) -> dict:
    """Find the first known agent, weapon or map in the headings and path.
    Newer patches put the agent in a bullet ("Breach" > "Fault Line"); older ones in a
    heading (category "Chamber", path ["Trademark (C)"]). Checking both handles either."""
    candidates = ([category] if category else []) + list(path)
    for i, cand in enumerate(candidates):
        name, _ = split_marker(cand)
        for etype in ("agent", "weapon", "map"):
            official = ref[etype].get(norm(name))
            if official:
                sub = sub_note = None
                if i + 1 < len(candidates):            # ability for agents, area for maps
                    sub, sub_note = split_marker(candidates[i + 1])
                return {"entity_type": etype, "entity": official,
                        "sub_entity": sub, "sub_entity_note": sub_note}
    # Nothing recognised (a game system like "Assist Tail Tuning", or a bug-fix group):
    # keep the first path item as the entity so nothing is lost, with no type.
    entity = split_marker(path[0])[0] if path else None
    sub, sub_note = split_marker(path[1]) if len(path) > 1 else (None, None)
    return {"entity_type": None, "entity": entity, "sub_entity": sub, "sub_entity_note": sub_note}

def ability_prefix(text: str, ref: dict):
    """Oldest patches never name the agent: "Healing Orb cooldown increased 35 >>> 45".
    If the line starts with a known ability, return (agent, ability); longest name wins."""
    t = norm(text)
    best = None
    for key, (agent, ability) in ref["ability"].items():
        if (t == key or t.startswith(key + " ")) and (best is None or len(key) > len(best[0])):
            best = (key, agent, ability)
    return best[1:] if best else None


# =============================================================================
# Whole patch
# =============================================================================

def parse(version: str, ref: dict | None = None) -> list[dict]:
    if version in EXCLUDED_PATCHES:
        return []
    ref = ref or load_reference()
    rows = [r for line in extract(version) for r in parse_line(line)]

    # Pass 1: find who each group of bullets applies to. A group is identified by its section,
    # heading and the full list of bullets above it (raw, not cleaned: two different groups
    # must never share a key). Targets can be written three ways, all handled below:
    #   beside the change:  Nearsights > [Fade's Prowler, Omen's Paranoia] + [radius 5 >>> 7m]
    #   above the change:   Slow > This applies to both Trademark and Tour De Force > [6s >>> 4s]
    #   below the change:   Certain deployables can now be concussed. > [Gekko's Wingman] [Raze's Boom Bot]
    def group_key(r, path):
        return (r["section"], r["category"], tuple(path))
    targets = {}
    for r in rows:
        if r["change_type"] == "applies_to":
            targets.setdefault(group_key(r, r["raw_path"]), []).extend(r["targets"])

    # Pass 2: resolve each row's entity, copying shared changes to every target
    out = []
    for r in rows:
        if r["change_type"] == "applies_to":
            continue
        raw_path = r.pop("raw_path")
        has_children = r.pop("has_children")
        path = tuple(r.pop("path"))
        inherited = r.pop("inherited_targets")
        r["attribute_raw"] = r["attribute"]      # what the rule read, before any clean-up
        below = targets.get(group_key(r, raw_path + [r["raw_text"]])) if has_children else None
        beside = targets.get(group_key(r, raw_path))
        group = below or beside or inherited
        if group:
            for owner, ability in group:
                ent = target_entity(owner, ability, r["category"], path, ref)
                shared = None if below else (path[-1] if path else None)   # below: this row is the statement
                out.extend(finish({**r, **canonical(ent, ref), "shared_group": shared}, ref))
        else:                                    # e.g. Breach > Fault Line, or Chamber heading
            ent = resolve(r["category"], path, ref)
            hit = None
            if ent["entity_type"] is None:       # try the line, then the bullets above it
                hit = next((h for h in (ability_prefix(t, ref) for t in (r["raw_text"], *path)) if h), None)
            if hit:                              # e.g. 1.0: "Healing Orb cooldown ..." -> Sage
                agent, ability = hit
                ent = {"entity_type": "agent", "entity": agent, "sub_entity": ability, "sub_entity_note": None}
                if r["attribute"] and norm(r["attribute"]).startswith(norm(ability)):
                    r["attribute"] = r["attribute"][len(ability):].strip() or r["attribute"]
            out.extend(finish({**r, **canonical(ent, ref), "shared_group": None}, ref))
    return out


def target_entity(owner, ability, category, path, ref) -> dict:
    """The agent a target belongs to: named in the list ("Pheonix's Hot Hands", typo and all),
    else the only agent with that ability ("Barrier Mesh" -> Deadlock), else the headings."""
    agent = official_agent(owner, ref)
    if not agent:
        hit = ref["ability"].get(norm(ability))
        agent = hit[0] if hit else None
    if not agent:
        res = resolve(category, path, ref)
        agent = res["entity"] if res["entity_type"] == "agent" else None
    return {"entity_type": "agent" if agent else None, "entity": agent,
            "sub_entity": ability, "sub_entity_note": None}


def named_prefix(attr: str | None, ref: dict):
    """"Bucky: crouch accuracy modifier" -> ([("weapon", "Bucky")], "crouch accuracy modifier").
    "Judge/Shorty: ..." names two weapons. Only used when every name before the colon is a
    known weapon or agent, so "Bronze: 700" or "Mode Details: ..." are left alone."""
    m = re.match(r"^(?P<names>[\w .'/-]{2,40}?)\s*:\s*(?P<rest>.+)$", attr or "")
    if not m:
        return None, attr
    found = []
    for name in re.split(r"\s*(?:/|,|\band\b)\s*", m["names"]):
        hit = next(((t, ref[t][norm(name)]) for t in ("weapon", "agent") if norm(name) in ref[t]), None)
        if not hit:
            return None, attr
        found.append(hit)
    return found, m["rest"]


def finish(r: dict, ref: dict) -> list[dict]:
    """Last clean-up of a resolved row, as a list because one row can become several:
    - a weapon or agent named before a colon ("Judge/Shorty: crouch accuracy modifier ...")
      gives one row per name, when the headings didn't already identify the entity;
    - an ability named at the start of the attribute moves into sub_entity;
    - the attribute gets its one canonical spelling."""
    attr = r["attribute"]
    rows = [r]
    if r["entity_type"] is None and attr:
        named, rest = named_prefix(attr, ref)
        if named:
            rows = [{**r, "entity_type": t, "entity": n, "sub_entity": None, "sub_entity_note": None}
                    for t, n in named]
            attr = rest
    out = []
    for row_ in rows:
        a = attr
        if row_["entity_type"] == "agent" and not row_["sub_entity"] and a:
            ability, rest = split_ability(row_["entity"], a, ref)
            if ability:
                row_ = {**row_, "sub_entity": ability}
                a = rest
        out.append({**row_, "attribute": canonical_attribute(a)})
    return out


# =============================================================================
# Events: lifecycle facts about an entity, not stat changes
# =============================================================================

EVENTS_CSV = pathlib.Path("data/reference/events.csv")   # hand-curated, each with a source URL
INTRO = re.compile(r"introducing (?:a )?new (?P<etype>map|agent|weapon)\s*:\s*(?P<name>.+)", re.I)
DISABLED = re.compile(r"\b(?:temporarily (?:disabled|removed)|has been disabled)\b", re.I)
ENABLED = re.compile(r"\b(?:re-?enabled|is back|has returned|returns to)\b", re.I)

def events(version: str, rows: list[dict] | None = None, ref: dict | None = None) -> list[dict]:
    if version in EXCLUDED_PATCHES:
        return []
    rows = rows if rows is not None else parse(version, ref)
    found = {}                                   # (entity, event, detail) -> event row, to dedupe

    def add(entity_type, entity, event, raw_text, detail=None):
        found.setdefault((entity, event, detail), {
            "game": "valorant", "patch": version, "patch_order": patch_order(version),
            "entity_type": entity_type, "entity": entity, "event": event,
            "detail": detail, "source": "patch_notes", "raw_text": raw_text})

    for r in rows:
        if r["change_type"] in ("bug_fix", "known_issue"):
            continue                             # "Fixed an issue where X was disabled" is no event
        etype, entity = r["entity_type"], r["entity"]
        m = INTRO.search(r["category"] or "")
        if m:
            add(m["etype"].lower(), m["name"].strip(), "introduced", r["category"])
        if r["change_type"] == "map_pool":
            add("map", entity, "added_to_pool" if r["new_text"] == "in" else "removed_from_pool",
                r["raw_text"], detail=r["attribute"])
        if etype in ("agent", "weapon"):
            # Only an agent-level line counts ("The Harbor Rework is here!"); "Wall Trap trigger
            # logic has been reworked" is an ability tweak, already captured as a change.
            if r["sub_entity"] is None and re.search(r"\brework", r["raw_text"], re.I):
                add(etype, entity, "reworked", r["raw_text"])
            if DISABLED.search(r["raw_text"]):
                add(etype, entity, "disabled", r["raw_text"])
            if ENABLED.search(r["raw_text"]):
                add(etype, entity, "re_enabled", r["raw_text"])
        if etype == "agent" and r["sub_entity_note"] == "new":
            add("ability", f"{entity}: {r['sub_entity']}", "introduced", r["raw_text"])

    return list(found.values()) + curated_events(version)

def curated_events(version: str) -> list[dict]:
    """Events the patch notes don't state (e.g. an agent disabled by a hotfix tweet)."""
    if not EVENTS_CSV.exists():
        return []
    with open(EVENTS_CSV, encoding="utf-8", newline="") as f:
        return [{"game": "valorant", "patch": e["patch"], "patch_order": patch_order(e["patch"]),
                 "entity_type": e["entity_type"], "entity": e["entity"], "event": e["event"],
                 "detail": e.get("notes") or None, "source": e["source_url"], "raw_text": None}
                for e in csv.DictReader(f) if e["patch"] == version]


if __name__ == "__main__":
    import sys
    args = sys.argv[1:]
    if args[:1] == ["reference"]:                # python -m pipeline.sources.valorant reference
        print("Fetching reference names...")
        fetch_reference()
    else:                                        # python -m pipeline.sources.valorant 11-08 11-10
        for version in args:
            print(f"Fetching {version}...")
            fetch(version)
    print("Done.")
