-- Every stat change to one agent, in patch order, with the value it moved from and to.
-- Change the name on the WHERE line to look at another agent.
SELECT patch_order AS patch, sub_entity AS ability, attribute,
       old_value, new_value, unit, effect, platform
FROM stat_effects_applied
WHERE entity = 'Breach'
ORDER BY patch_order, ability, attribute;
