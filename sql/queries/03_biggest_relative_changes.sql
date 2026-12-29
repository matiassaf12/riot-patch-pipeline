-- The largest changes in relative terms (|new - old| / old), and the biggest one for each
-- kind of entity. A 1 -> 20 health change on a deployable is +1900%: these are often
-- "now survives one bullet" fixes rather than balance swings, which is worth knowing.
WITH sized AS (
    SELECT patch_order AS patch, entity_type, entity, sub_entity, attribute,
           old_value, new_value, unit, effect,
           round(100.0 * (new_value - old_value) / abs(old_value), 1) AS pct_change
    FROM stat_effects_applied
    WHERE old_value IS NOT NULL AND new_value IS NOT NULL AND old_value <> 0
)
SELECT *,
       row_number() OVER (PARTITION BY entity_type ORDER BY abs(pct_change) DESC) AS rank_in_type
FROM sized
QUALIFY rank_in_type <= 3
ORDER BY entity_type, rank_in_type;
