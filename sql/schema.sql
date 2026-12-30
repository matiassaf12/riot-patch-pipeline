-- sql/schema.sql
-- The database the pipeline builds. Safe to run on every start: IF NOT EXISTS
-- only creates what's missing. Rebuild from scratch by deleting data/patches.duckdb.
--
--   patches ─┬─< changes    one patch has many changes
--            └─< events     ...and many lifecycle events
--   entities, abilities     official names (from valorant-api.com), used to check
--                           that changes point at things that actually exist

-- One row per patch that has been loaded.
CREATE TABLE IF NOT EXISTS patches (
    game         TEXT      NOT NULL,             -- 'valorant'
    patch        TEXT      NOT NULL,             -- as in the URL: '11-08'
    patch_order  TEXT      NOT NULL,             -- sorts correctly as text: '01.00' < '11.07' < '11.07b'
    url          TEXT,                           -- where the raw page came from
    fetched_at   TIMESTAMP,                      -- when it was downloaded (from manifest.jsonl)
    loaded_at    TIMESTAMP NOT NULL DEFAULT current_timestamp,
    PRIMARY KEY (game, patch)
);

-- Official names. Rebuilt from the reference files on every load.
CREATE TABLE IF NOT EXISTS entities (
    game         TEXT NOT NULL,
    entity_type  TEXT NOT NULL,                  -- 'agent' | 'weapon' | 'map'
    entity       TEXT NOT NULL,                  -- official spelling: 'KAY/O'
    PRIMARY KEY (game, entity_type, entity)
);

CREATE TABLE IF NOT EXISTS abilities (
    game         TEXT NOT NULL,
    agent        TEXT NOT NULL,
    ability      TEXT NOT NULL,
    PRIMARY KEY (game, agent, ability)
);

-- Buff/nerf rules, loaded from data/reference/stat_effects.csv on every load.
-- For each stat, whether a higher number makes the agent or weapon stronger.
-- The first matching rule (lowest priority number) decides. Edit the CSV, not this file.
CREATE TABLE IF NOT EXISTS stat_effects (
    game         TEXT    NOT NULL,
    priority     INTEGER NOT NULL,
    pattern      TEXT    NOT NULL,                -- regular expression, matched on changes.attribute
    higher_is    TEXT    NOT NULL CHECK (higher_is IN ('better', 'worse')),
    note         TEXT,
    PRIMARY KEY (game, priority)
);

-- Grain: one row = one parsed statement about one thing, from one bullet of one patch.
-- A shared change ("Nearsight radius 5 >>> 7m" for Fade, Omen, Reyna and Skye) is
-- four rows, so "all changes to Fade" is a simple filter. shared_group says they
-- came from one bullet.
--
-- Key: (game, patch, line_no, seq). line_no is the bullet's position on the saved page
-- and seq numbers the rows one bullet produced (0 for most, 0..3 for the example above).
-- Raw pages never change, so the same input always gives the same keys.
CREATE TABLE IF NOT EXISTS changes (
    game             TEXT    NOT NULL,
    patch            TEXT    NOT NULL,
    line_no          INTEGER NOT NULL,
    seq              INTEGER NOT NULL,
    platform         TEXT    NOT NULL,           -- 'all' | 'pc' | 'console'
    topic            TEXT,                       -- 'agents', 'weapons', 'bug_fixes', ... (from headings)
    entity_type      TEXT,                       -- 'agent' | 'weapon' | 'map' | NULL if not recognised
    entity           TEXT,                       -- 'Breach'
    sub_entity       TEXT,                       -- ability for agents ('Fault Line'), area for maps ('B-Site').
                                                 -- Abilities use today's official spelling ('Flashpoint'),
    sub_entity_raw   TEXT,                       -- ...and this keeps what the page said ('Flash Point').
    sub_entity_note  TEXT,                       -- keybind 'C'/'Q'/'E'/'X', or 'new' for a new ability
    shared_group     TEXT,                       -- 'Nearsights' when copied from a shared change
    change_type      TEXT    NOT NULL,           -- 'numeric', 'new_value', 'relative', 'bug_fix', 'added', ...
    attribute        TEXT,                       -- one spelling per stat, lower case: 'ultimate points'
    attribute_raw    TEXT,                       -- what the bullet said: 'Ult points'
    old_value        DOUBLE,                     -- 40     NULL when the notes don't say
    new_value        DOUBLE,                     -- 60
    amount           DOUBLE,                     -- 57.5   for "decreased by 57.5%"
    unit             TEXT,                       -- 's', 'm', '%', 'credits'
    old_text         TEXT,                       -- non-numeric values, e.g. 'unlimited'
    new_text         TEXT,                       -- e.g. a list item, or 'in'/'out' for map pool rows
    direction        TEXT,                       -- the wording: 'increased' | 'decreased' | 'reduced'
    category         TEXT,                       -- raw sub-heading, kept for tracing
    raw_text         TEXT    NOT NULL,           -- the original bullet text: every row can be checked
    PRIMARY KEY (game, patch, line_no, seq),
    FOREIGN KEY (game, patch) REFERENCES patches (game, patch)
);

-- Databases built before sub_entity_raw existed get the column added (a tiny migration).
ALTER TABLE changes ADD COLUMN IF NOT EXISTS sub_entity_raw TEXT;
ALTER TABLE changes ADD COLUMN IF NOT EXISTS attribute_raw TEXT;

-- Lifecycle facts, separate from stat changes: introduced, reworked, map pool in/out,
-- disabled / re-enabled. source is 'patch_notes' or the URL of a curated entry.
CREATE TABLE IF NOT EXISTS events (
    event_id     TEXT NOT NULL PRIMARY KEY,      -- 'valorant:11-10:agent:Harbor:reworked:'
    game         TEXT NOT NULL,
    patch        TEXT NOT NULL,
    entity_type  TEXT NOT NULL,                  -- 'agent' | 'weapon' | 'map' | 'ability'
    entity       TEXT NOT NULL,
    event        TEXT NOT NULL,
    detail       TEXT,                           -- e.g. which queues, for map pool events
    source       TEXT NOT NULL,
    raw_text     TEXT,
    FOREIGN KEY (game, patch) REFERENCES patches (game, patch)
);

-- ---------------------------------------------------------------------------
-- Views: saved queries for analysis. They hold no data, so they never go stale.
-- ---------------------------------------------------------------------------

-- The stat changes most questions are about: real numbers, about a known thing.
-- Two directions, kept apart on purpose:
--   direction       what Riot wrote ('increased' / 'decreased' / 'reduced')
--   moved           what the numbers say ('up' / 'down' / 'same'), when both numbers exist
-- Buff or nerf is a third, separate judgment (a higher cooldown is a nerf).
CREATE OR REPLACE VIEW stat_changes AS
SELECT
    c.*,
    p.patch_order,
    c.new_value - c.old_value AS delta,
    CASE
        WHEN c.old_value IS NULL OR c.new_value IS NULL THEN NULL
        WHEN c.new_value > c.old_value THEN 'up'
        WHEN c.new_value < c.old_value THEN 'down'
        ELSE 'same'
    END AS moved,
    CASE c.direction WHEN 'increased' THEN 'up' WHEN 'decreased' THEN 'down' WHEN 'reduced' THEN 'down' END
        AS worded,
    -- Is a higher number good for this stat? The first matching rule in stat_effects decides.
    (SELECT e.higher_is FROM stat_effects e
     WHERE e.game = c.game AND regexp_matches(c.attribute, e.pattern, 'i')
     ORDER BY e.priority LIMIT 1) AS higher_is
FROM changes c
JOIN patches p USING (game, patch)
WHERE c.change_type IN ('numeric', 'relative', 'new_value')
  AND c.entity_type IS NOT NULL
  -- A copy from a shared group ("Concuss: duration decreased to 2.5s" for Breach, Gekko, ...)
  -- is hidden when the agent's own section states the same stat in the same patch
  -- ("Fault Line: Concuss duration 3.5s -> 2.5s"), which says more. The copy stays in `changes`.
  AND NOT (c.shared_group IS NOT NULL AND EXISTS (
        SELECT 1 FROM changes o
        WHERE o.game = c.game AND o.patch = c.patch AND o.platform = c.platform
          AND o.entity = c.entity AND o.sub_entity IS NOT DISTINCT FROM c.sub_entity
          AND o.attribute = c.attribute AND o.shared_group IS NULL
          AND o.change_type IN ('numeric', 'relative', 'new_value')));

-- Buff or nerf: the judgment, from which way the stat moved (numbers first, else Riot's
-- wording) and whether higher is better for it. NULL when either is unknown.
CREATE OR REPLACE VIEW stat_effects_applied AS
SELECT
    s.*,
    coalesce(s.moved, s.worded) AS went,
    CASE
        WHEN s.moved = 'same' THEN 'neutral'
        WHEN s.higher_is IS NULL OR coalesce(s.moved, s.worded) IS NULL THEN NULL
        WHEN (coalesce(s.moved, s.worded) = 'up') = (s.higher_is = 'better') THEN 'buff'
        ELSE 'nerf'
    END AS effect
FROM stat_changes s;

-- How much of each patch the parser understood. Commentary, known issues and the TL;DR
-- summary at the top of recent patches aren't changes (the summary repeats the details).
CREATE OR REPLACE VIEW parse_coverage AS
SELECT
    game,
    patch,
    count(*) FILTER (WHERE change_type NOT IN ('commentary', 'known_issue', 'summary', 'qualitative')) AS n_structured,
    count(*) FILTER (WHERE change_type NOT IN ('commentary', 'known_issue', 'summary'))                AS n_changes,
    round(n_structured / nullif(n_changes, 0), 3)                                            AS coverage
FROM changes
GROUP BY game, patch;

-- ---------------------------------------------------------------------------
-- Data-quality checks: each view lists rows that need a look. Empty is good.
-- ---------------------------------------------------------------------------

-- Riot's wording and the numbers point different ways. Usually a parser mistake
-- (the direction word came from another clause), occasionally a typo in the notes.
CREATE OR REPLACE VIEW dq_direction_mismatch AS
SELECT game, patch, line_no, entity, sub_entity, attribute, direction, old_value, new_value, raw_text
FROM stat_changes
WHERE moved IN ('up', 'down') AND worded IS NOT NULL AND moved <> worded;

-- Agent rows whose ability isn't in today's official list. Expected for abilities
-- removed in a rework (Harbor's Cascade); otherwise a label or a parsing slip.
CREATE OR REPLACE VIEW dq_unknown_abilities AS
SELECT c.game, c.entity AS agent, c.sub_entity AS ability, count(*) AS n_rows,
       min(c.patch) AS example_patch, any_value(c.raw_text) AS example_text
FROM changes c
LEFT JOIN abilities a ON a.game = c.game AND a.agent = c.entity AND a.ability = c.sub_entity
WHERE c.entity_type = 'agent' AND c.sub_entity IS NOT NULL AND a.ability IS NULL
  AND c.change_type NOT IN ('commentary', 'known_issue', 'summary')
GROUP BY ALL;

-- Each stat's history in patch order, with the previous change to the same stat beside it.
-- "Consecutive" means the next patch number in the same season (11.07 -> 11.08, or a hotfix
-- 11.07 -> 11.07b). Across a gap (11.00 -> 11.06) a patch in between may have changed the
-- stat, so those pairs can't be checked.
CREATE OR REPLACE VIEW stat_history AS
WITH ordered AS (
    SELECT
        s.*,
        CAST(split_part(s.patch_order, '.', 1) AS INTEGER)                            AS season,
        CAST(regexp_extract(split_part(s.patch_order, '.', 2), '^[0-9]+') AS INTEGER) AS minor,
        lag(s.patch_order) OVER w AS prev_patch_order,
        lag(s.new_value)   OVER w AS prev_new_value,
        lag(s.unit)        OVER w AS prev_unit
    FROM stat_changes s
    WINDOW w AS (PARTITION BY s.game, s.platform, s.entity, s.sub_entity, s.attribute
                 ORDER BY s.patch_order, s.line_no)
)
SELECT
    o.*,
    CASE
        WHEN o.prev_patch_order IS NULL THEN 'first seen'
        WHEN o.prev_patch_order = o.patch_order THEN 'same patch'
        WHEN o.season = CAST(split_part(o.prev_patch_order, '.', 1) AS INTEGER)
         AND o.minor - CAST(regexp_extract(split_part(o.prev_patch_order, '.', 2), '^[0-9]+') AS INTEGER) IN (0, 1)
            THEN 'consecutive'
        ELSE 'gap'
    END AS pair
FROM ordered o;

-- The value a change starts from should be the value the previous patch left it at.
-- Only checked for consecutive patches with both numbers known and the same unit.
CREATE OR REPLACE VIEW dq_continuity AS
SELECT game, patch, prev_patch_order, entity, sub_entity, attribute,
       prev_new_value AS previous_patch_left_it_at, old_value AS this_patch_says_it_was, unit, raw_text
FROM stat_history
WHERE pair = 'consecutive'
  AND old_value IS NOT NULL AND prev_new_value IS NOT NULL
  AND old_value <> prev_new_value
  AND (unit IS NOT DISTINCT FROM prev_unit OR unit IS NULL OR prev_unit IS NULL);

-- Stat changes no buff/nerf rule covers yet: add a line to data/reference/stat_effects.csv.
CREATE OR REPLACE VIEW dq_unclassified_effects AS
SELECT game, attribute, count(*) AS n_rows, any_value(raw_text) AS example_text
FROM stat_effects_applied
WHERE effect IS NULL AND went IS NOT NULL
GROUP BY ALL;

-- The same question across gaps: when a stat changes again after patches in between, does
-- it start from the value it was last left at? A mismatch here isn't necessarily an error
-- (a patch in between may have changed it, or Riot changed units), so it's a report to look
-- at, not a failing check. Across the full history most pairs do chain.
CREATE OR REPLACE VIEW dq_continuity_across_gaps AS
SELECT game, prev_patch_order AS last_seen_in, patch_order AS changed_again_in, entity, sub_entity, attribute,
       prev_new_value AS last_left_at, prev_unit AS last_unit, old_value AS now_says_it_was, unit, raw_text
FROM stat_history
WHERE pair = 'gap'
  AND old_value IS NOT NULL AND prev_new_value IS NOT NULL
  AND old_value <> prev_new_value;
