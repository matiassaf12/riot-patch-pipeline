-- One line per patch: how many stat changes, the buff/nerf balance, and the three
-- agents it touched most (ranked with a window function).
WITH per_agent AS (
    SELECT patch, patch_order, entity, count(*) AS n,
           row_number() OVER (PARTITION BY patch ORDER BY count(*) DESC, entity) AS rank_in_patch
    FROM stat_effects_applied
    WHERE entity_type = 'agent'
    GROUP BY patch, patch_order, entity
)
SELECT
    s.patch_order                                         AS patch,
    count(*)                                              AS stat_changes,
    count(*) FILTER (WHERE s.effect = 'buff')             AS buffs,
    count(*) FILTER (WHERE s.effect = 'nerf')             AS nerfs,
    (SELECT string_agg(a.entity || ' (' || a.n || ')', ', ' ORDER BY a.rank_in_patch)
     FROM per_agent a WHERE a.patch = s.patch AND a.rank_in_patch <= 3) AS most_changed_agents
FROM stat_effects_applied s
GROUP BY s.patch, s.patch_order
ORDER BY s.patch_order;
