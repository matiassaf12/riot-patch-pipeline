# pipeline/sources/valorant.py
import time, json, datetime, pathlib, requests
from bs4 import BeautifulSoup, Tag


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

if __name__ == "__main__":
    import sys
    for version in sys.argv[1:]:          # the versions you type after the command
        print(f"Fetching {version}...")
        fetch(version)
    print("Done.")