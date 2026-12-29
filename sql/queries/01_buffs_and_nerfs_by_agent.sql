-- Which agents were buffed or nerfed most, across every loaded patch?
-- Each stat change counts once; buff/nerf comes from data/reference/stat_effects.csv.
SELECT
    entity                                   AS agent,
    count(*) FILTER (WHERE effect = 'buff')  AS buffs,
    count(*) FILTER (WHERE effect = 'nerf')  AS nerfs,
    buffs - nerfs                            AS net,
    count(DISTINCT patch)                    AS patches_touched
FROM stat_effects_applied
WHERE entity_type = 'agent' AND effect IS NOT NULL
GROUP BY entity
ORDER BY nerfs DESC, buffs DESC
LIMIT 10;
