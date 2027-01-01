# riot-patch-pipeline

Turns VALORANT patch notes into a tested, queryable dataset of balance changes.

Riot publishes every balance change as a web page of nested bullet points written for players,
such as `Fault Line > Cooldown increased from 40s → 60s`. This project downloads those pages,
parses each bullet into structured rows (agent, ability, stat, old value, new value, unit),
checks the data, and loads it into DuckDB, where questions like *"which agents were nerfed most?"*
become a single query.

As a computer science and linguistics student and a VALORANT player,
I wanted to try creating queryable data out of information presented in natural human language:
in this case, VALORANT's patch notes. Since the notes span 6 years, multiple authors, and different
presentation styles, I saw potential to standardize the patch information and look at historical
update patterns for the game's agents, maps, and weapons.

## Quick start

```
uv sync                                   # install the locked dependencies
uv run python -m pipeline reference       # official agent/weapon/map names (valorant-api.com)
uv run python -m pipeline fetch 11-08 12-00   # download patch pages (missing ones are skipped)
uv run python -m pipeline load            # parse every downloaded patch into data/patches.duckdb
uv run python -m pipeline check           # data-quality reports
uv run python -m pipeline coverage        # how much of each patch was understood
uv run pytest                             # 103 tests
```

The raw pages are committed under `data/raw/`, so `load` rebuilds the whole database offline.
With Docker: `docker build -t riot-patch-pipeline .` then `docker run --rm riot-patch-pipeline`.

## How it works

```mermaid
flowchart LR
    A[playvalorant.com<br>patch pages] -->|fetch| B[data/raw/*.html<br>never edited]
    R[valorant-api.com<br>official names] -->|reference| B
    B -->|extract| C[bullets with<br>headings + path]
    C -->|parse_line: rules| D[rows: stat, old, new,<br>unit, direction]
    D -->|parse: resolve names,<br>expand shared changes| E[change rows]
    E -->|load: one transaction<br>per patch| F[(DuckDB)]
    F --> G[views: stat changes,<br>buff/nerf, data quality]
```

| Step | Code | What it does |
|---|---|---|
| Fetch | `sources/valorant.py: fetch_many` | Saves each page untouched, with a manifest of URL and time. Tries both URL spellings (`4-0` and `4-04`) and skips patches that don't exist. |
| Extract | `extract` | Walks the article's bullet tree. Each bullet keeps its section, heading, and the bullets above it (its *path*), so `Cooldown increased…` knows it belongs to *Breach → Fault Line*. |
| Parse | `parse_line`, `RULES` | A list of (pattern, builder) rules for each way Riot writes a change: `40s → 60s`, `5 >>> 7m`, `15s >> 20s`, `from 7000 to 10000`, `decreased by 57.5%`, `decreased to 2.5s`, `Cost: 300`, `Fixed a bug…`. A new phrasing is a new rule or a new vocabulary entry, plus a test. |
| Resolve | `parse`, `resolve`, `canonical` | Matches agents, weapons and maps against the official lists. It handles four page layouts across six years, names written in several spellings, and changes written once for several abilities. |
| Load | `core/load.py` | Replaces one patch's rows in a single transaction. Running it twice gives the same database, and a failed load leaves the previous version intact. |
| Check | `sql/schema.sql` (`dq_*` views) | Data-quality reports. CI fails if a blocking one finds anything. |

## Data model

| Table / view | One row is | Notes |
|---|---|---|
| `patches` | a loaded patch | `patch_order` sorts correctly as text: `01.00 < 11.07 < 11.07b` |
| `changes` | one statement about one thing, from one bullet | Key `(game, patch, line_no, seq)`. A change written once for four agents is four rows, linked by `shared_group`. Keeps `raw_text`, `sub_entity_raw` and `attribute_raw`, so every value traces back to the page. |
| `events` | a lifecycle fact | introduced, reworked, added to / removed from the map pool, disabled |
| `entities`, `abilities` | an official name | From valorant-api.com; used to validate names |
| `stat_effects` | a buff/nerf rule | Loaded from `data/reference/stat_effects.csv` |
| `stat_changes` (view) | a numeric stat change about a known thing | Adds `delta`, `moved` (what the numbers say) and `worded` (what Riot wrote) |
| `stat_effects_applied` (view) | the same, judged | Adds `effect`: buff / nerf / neutral |

## Data quality

| Check | Blocks CI | Current result |
|---|---|---|
| `dq_direction_mismatch`: Riot's wording disagrees with the numbers | yes | 0 rows |
| `dq_continuity`: a change starts from a value the previous patch didn't leave | yes | 0 rows. In 144 patches no stat changed in two consecutive patches, so this has no pair to compare (see "What the data shows"). |
| `dq_continuity_across_gaps`: the same question when patches sit in between | no | 3 of 25 pairs don't chain: one unit switch (Fault Line width 750 in 3.0, 7.5m later) and two changes the dataset doesn't have (Guardian price, Yoru's Dimensional Drift) |
| `dq_unknown_abilities`: an ability that isn't in today's official list | no | 14, mostly old or removed names (Harbor's Cascade, Astra's Stars) and mechanics (Viper's Fuel) |
| `dq_unclassified_effects`: a stat with no buff/nerf rule | no | 9 stats, such as horizontal recoil switching, where "higher" is neither clearly better nor worse |

**Coverage:** across all 144 patches from 1.0 (2020) to 13.11, 64% of change bullets parse into
structured rows (2,528 of 3,966). The rest are kept as `qualitative` with their raw text, not
dropped. Most of them are game modes, esports news and UI changes, where there's no stat to extract.
Patch 11.01 has no changes at all: Riot skipped it to prepare for the Unreal Engine 5 upgrade.

## What the data shows

520 numeric stat changes across 28 agents and 18 weapons: 292 nerfs, 192 buffs, 36 unclassified.

- **11.08 was the biggest balance patch.** It has 100 stat changes, 59 nerfs against 18 buffs,
  matching its stated goal of toning down utility. Next are 3.0 (62) and 5.12 (42).
- **Most-nerfed agents:** Raze (20 nerfs), Chamber (18) and Astra (17). **Most-buffed:** Breach and
  Yoru (15 each) and Harbor (12 buffs, 0 nerfs). (`sql/queries/01_buffs_and_nerfs_by_agent.sql`)
- **Riot never changes the same stat in back-to-back patches.** Across all 144 patches, no stat
  changed in two consecutive patches. When a stat did change again later, it started from the
  value it was last left at in 22 of 25 cases; the 3 exceptions are listed under Data quality.
- **The biggest relative changes aren't balance swings.** Several deployables went from 1 to 20
  health in 5.12 (+1900%), so they now survive a single bullet.
  (`sql/queries/03_biggest_relative_changes.sql`)

Counts come from parsed text, and 36% of change bullets stay qualitative, so treat totals as lower bounds.

## Design decisions

- **Raw data is never edited.** Pages are saved as downloaded, and everything after that can be
  re-run from them, so a parser fix only needs `load`, not a new download.
- **Use the page's structure, not guesses.** The HTML nesting already says which agent and ability
  a bullet belongs to. Riot uses four layouts over the years (agent as a heading, as a bullet,
  not named at all, or an ability as a bold label above its list), and the parser handles each
  one with the same path-based logic.
- **Rules and vocabulary are data.** Change patterns, action words, attribute aliases and
  buff/nerf judgments live in small tables. That keeps every judgment visible and easy to argue
  with: "nearsight radius up" is a *nerf*, because nearsighted enemies see further.
- **Never invent a value.** "Cooldown decreased to 2.5s" stores `old_value = NULL`, not a guess.
  `NULL` means the notes didn't say. Non-numeric values like "unlimited" go in text columns.
- **Keep what the page said.** Names are stored in today's official spelling, so "Flash Point"
  becomes Flashpoint and "Seeker" becomes Seekers. The original text stays alongside for tracing.
- **Fail loudly.** If a page has no article body, `extract` raises an error instead of quietly
  parsing the site menu. A failed load rolls back.
- **Why not an LLM to read the notes?** Its output isn't deterministic, it's hard to test, and it
  costs money per run. A pipeline needs to give the same answer every time and show why.
- **Why DuckDB?** It's an embedded, columnar analytics database: no server, fast aggregations,
  and CI can rebuild it from scratch. With many concurrent users, the same schema would move to
  Postgres or a warehouse.

## Limitations and next steps

- Coverage is lowest on patches that are mostly modes and esports news (11.07, 12.03).
- A handful of version numbers have no page under either URL spelling (1.13, 8.06, 13.09, ...).
  They are probably skipped or differently named; the two missing changes found by the
  continuity check may live there.
- New patches are fetched by version number. Discovering them from the patch-notes index page
  would let CI pick up new patches on a schedule.
- The per-game code lives in `pipeline/sources/`, so a second game (for example a Terraria
  adapter reading wiki changelogs) would plug into the same `core/` load and checks.

## How I built this

I worked on this over the course of about 2 weeks, with the help of Claude as a pair programmer.
I directed the project's ideas, design, and execution, and thoroughly checked the output
for errors and for consistency across naming and properties.
For example, I queried agents one by one to make sure all abilities landed in the right columns, and made the needed fixes.
My main takeaways from this project were learning to understand HTML and SQL, as well as learning how to work closely
with AI without giving up creative control and direction.

## Sources

- Patch notes: [playvalorant.com](https://playvalorant.com), the official site, fetched slowly (one page every 2 s).
- Names: [valorant-api.com](https://valorant-api.com), a community API.
- Not affiliated with or endorsed by Riot Games.
