-- Changes written once in the notes but applying to several abilities at once
-- (11.08's Nearsight and Stim unification, 5.12's damage-to-utility pass).
-- Joins the shared rows back to the abilities table to confirm every target exists today.
SELECT c.patch, c.shared_group, c.attribute, c.old_value, c.new_value, c.unit,
       count(*)                                         AS abilities_affected,
       count(a.ability)                                 AS still_in_game,
       string_agg(c.entity || ' ' || c.sub_entity, ', ' ORDER BY c.entity) AS targets
FROM changes c
LEFT JOIN abilities a ON a.game = c.game AND a.agent = c.entity AND a.ability = c.sub_entity
WHERE c.shared_group IS NOT NULL AND c.change_type IN ('numeric', 'new_value')
GROUP BY ALL
ORDER BY abilities_affected DESC, c.patch
LIMIT 8;
