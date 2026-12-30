from pipeline.sources.valorant import (
    parse_line, heading_info, patch_order, split_marker, resolve, reference_from_api,
    ability_prefix, events, name_key, official_ability, canonical, display_name,
    canonical_attribute, split_ability, parse_applies_to, finish, slug_candidates,
    parse_target_items, is_target_list, official_agent, target_entity, clean_path,
    named_prefix)

# A tiny stand-in for the official name lists, so tests never need the internet.
REF = reference_from_api(
    agents={"data": [{"displayName": n, "abilities": []} for n in ["Chamber", "Harbor"]]
                    + [{"displayName": "Breach", "abilities": [{"displayName": "Flashpoint"}, {"displayName": "Fault Line"}]},
                       {"displayName": "Skye", "abilities": [{"displayName": "Seekers"}]},
                       {"displayName": "Clove", "abilities": [{"displayName": "Pick-Me-Up"}]},
                       {"displayName": "KAY/O", "abilities": [{"displayName": "FRAG/ment"}, {"displayName": "NULL/cmd"}]},
                       {"displayName": "Deadlock", "abilities": [{"displayName": "Gravnet"}, {"displayName": "Barrier Mesh"}]},
                       {"displayName": "Phoenix", "abilities": [{"displayName": "Hot Hands"}]}]
                    + [{"displayName": "Sage", "abilities": [{"displayName": "Healing Orb"}, {"displayName": "Slow Orb"}]},
                       {"displayName": "Viper", "abilities": [{"displayName": "Slow Orb"}]}]},
    weapons={"data": [{"displayName": n} for n in ["Spectre", "Vandal", "Bucky", "Judge", "Shorty"]]},
    maps={"data": [{"displayName": n} for n in ["Pearl", "Split", "Ascent"]]},
)


def line(text, path=(), has_children=False, category="AGENT UPDATES", section=None):
    """Build an input like the ones extract() produces."""
    return {"patch": "11-08", "line_no": 0, "section": section, "category": category,
            "path": list(path), "line": text, "has_children": has_children}


def only(rows):
    """Most lines produce exactly one row; fail loudly if not."""
    assert len(rows) == 1, rows
    return rows[0]


# --- numeric changes --------------------------------------------------------

def test_arrow_unicode_with_units():
    r = only(parse_line(line("Cooldown increased from 40s → 60s", ["Breach", "Fault Line"])))
    assert (r["attribute"], r["old"], r["new"], r["unit"], r["direction"]) == \
           ("Cooldown", 40, 60, "s", "increased")


def test_arrow_triple_gt():
    r = only(parse_line(line("Nearsight radius increased from 5 >>> 7m", ["Nearsights"])))
    assert (r["old"], r["new"], r["unit"]) == (5, 7, "m")


def test_arrow_typo_increased_up_from():
    r = only(parse_line(line("Flash duration increased up from 2s → 2.25s")))
    assert (r["attribute"], r["old"], r["new"]) == ("Flash duration", 2, 2.25)


def test_arrow_direction_at_start_of_line():
    r = only(parse_line(line("Increased weapon equip time after teleporting 0.4s >>> 0.7s")))
    assert (r["old"], r["new"], r["direction"]) == (0.4, 0.7, "increased")


def test_by_amount():
    r = only(parse_line(line("Fire rate decreased by 57.5%")))
    assert (r["change_type"], r["attribute"], r["amount"], r["unit"], r["direction"]) == \
           ("relative", "Fire rate", 57.5, "%", "decreased")
    assert r["old"] is None and r["new"] is None


def test_to_value_has_no_old():
    r = only(parse_line(line("Concuss duration decreased to 2.5s")))
    assert (r["old"], r["new"], r["unit"]) == (None, 2.5, "s")


def test_set_value():
    r = only(parse_line(line("Reload time modifier: 0.9", ["Stim Unification"])))
    assert (r["change_type"], r["attribute"], r["new"]) == ("new_value", "Reload time modifier", 0.9)


def test_value_first():
    r = only(parse_line(line("30s cooldown on recall", ["Trademark (C)"])))
    assert (r["change_type"], r["attribute"], r["new"], r["unit"]) == \
           ("new_value", "cooldown on recall", 30, "s")


# --- action words -------------------------------------------------------------

def test_bug_fix():
    r = only(parse_line(line("Fixed a bug where Veto's Crosscut could sometimes be shot through walls")))
    assert r["change_type"] == "bug_fix"


def test_added():
    r = only(parse_line(line("Added new 3s assist tail", ["Suppression"])))
    assert (r["change_type"], r["attribute"]) == ("added", "new 3s assist tail")


def test_now_has_after_short_subject():
    r = only(parse_line(line("Trademark now has a range limit")))
    assert (r["change_type"], r["attribute"]) == ("added", "range limit")


# --- groups and structure -----------------------------------------------------

def test_target_list_inside_group():
    r = only(parse_line(line("Fade's Prowler, Omen's Paranoia", ["Nearsights"])))
    assert r["change_type"] == "applies_to"
    assert r["targets"] == [("Fade", "Prowler"), ("Omen", "Paranoia")]


def test_sentence_with_apostrophe_is_not_a_target_list():
    r = only(parse_line(line("Audio now plays from Yoru's location when Yoru teleports",
                             ["Yoru", "Gatecrash"])))
    assert r["change_type"] != "applies_to"


def test_lead_in_list_item():
    r = only(parse_line(line("Killjoy Nanoswarm", ["Incendiary now damages:"])))
    assert (r["change_type"], r["attribute"], r["new_text"]) == \
           ("list_item", "Incendiary now damages", "Killjoy Nanoswarm")


def test_label_with_children_is_skipped():
    assert parse_line(line("Breach", has_children=True)) == []


def test_stray_colon_removed_from_path():
    r = only(parse_line(line("Fixed a bug where enemy positions were revealed", ["Agents", "Cypher :"])))
    assert r["path"] == ["Agents", "Cypher"]


def test_commentary():
    text = ("These changes are focused on striking a healthy balance between gunplay "
            "and the abilities that make the game its own unique flavor of tactical shooter.")
    assert only(parse_line(line(text)))["change_type"] == "commentary"


def test_updated():
    r = only(parse_line(line("Updated Spike visuals in the inventory")))
    assert (r["change_type"], r["attribute"]) == ("updated", "Spike visuals in the inventory")


def test_cost_in_credits():
    r = only(parse_line(line("Cost 300 credits", ["Harbor", "High Tide"])))
    assert (r["change_type"], r["attribute"], r["new"], r["unit"]) == ("new_value", "Cost", 300, "credits")


def test_map_pool_one_row_per_map():
    rows = parse_line(line("PEARL and SPLIT are IN the COMPETITIVE and DEATHMATCH queues.",
                           ["MAP POOL UPDATES"], category="MAP UPDATES"))
    assert [(r["path"], r["new_text"], r["attribute"]) for r in rows] == [
        (["Pearl"], "in", "competitive and deathmatch"),
        (["Split"], "in", "competitive and deathmatch")]


# --- headings, platform, topic ----------------------------------------------------

def test_known_issue_is_not_a_change():
    r = only(parse_line(line("Fixed a bug where the Vandal floats", category="KNOWN ISSUES",
                             section="ALL PLATFORMS")))
    assert r["change_type"] == "known_issue"


def test_platform_and_topic_newer_layout():
    assert heading_info("PC ONLY", "AGENT UPDATES") == ("pc", "agents")


def test_platform_defaults_to_all_and_topic_from_section():
    # older layout: the section is the topic, the category is an agent name
    assert heading_info("AGENT UPDATES", "Chamber") == ("all", "agents")


def test_bug_fixes_topic_wins_over_agent_word():
    assert heading_info("BUG FIXES: IN-GAME", None) == ("all", "bug_fixes")


def test_patch_order_sorts_as_text():
    orders = [patch_order(v) for v in ["11-07b", "1-0", "11-07", "5-12"]]
    assert orders == ["11.07b", "01.00", "11.07", "05.12"]
    assert sorted(orders) == ["01.00", "05.12", "11.07", "11.07b"]


# --- entities ------------------------------------------------------------------

def test_split_marker():
    assert split_marker("Trademark (C)") == ("Trademark", "C")
    assert split_marker("Storm Surge (New)") == ("Storm Surge", "new")
    assert split_marker("Fault Line") == ("Fault Line", None)


def test_resolve_agent_in_bullet():          # 11-08 style
    assert resolve("AGENT UPDATES", ["Breach", "Fault Line"], REF) == {
        "entity_type": "agent", "entity": "Breach", "sub_entity": "Fault Line", "sub_entity_note": None}


def test_resolve_agent_in_heading():         # 5-12 style
    assert resolve("Chamber", ["Trademark (C)"], REF) == {
        "entity_type": "agent", "entity": "Chamber", "sub_entity": "Trademark", "sub_entity_note": "C"}


def test_resolve_weapon_and_case_insensitive_map():
    assert resolve("Spectre", [], REF)["entity_type"] == "weapon"
    assert resolve("MAP UPDATES", ["PEARL", "B-Site"], REF)["entity"] == "Pearl"


def test_resolve_unknown_keeps_the_name():
    r = resolve("Assist Tail Tuning", ["Suppression"], REF)
    assert (r["entity_type"], r["entity"]) == (None, "Suppression")


def test_arrow_with_unit_word_and_leading_direction():
    r = only(parse_line(line("Reduced duration 6 >>> 4 seconds")))
    assert (r["attribute"], r["old"], r["new"], r["unit"], r["direction"]) == \
           ("duration", 6, 4, "s", "reduced")                            # "seconds" stored as "s"


def test_ability_prefix_finds_agent():          # 1.0 never names the agent
    assert ability_prefix("Healing Orb cooldown increased 35 >>> 45 seconds", REF) == ("Sage", "Healing Orb")


def test_ability_shared_by_two_agents_is_not_guessed():
    assert ability_prefix("Slow Orb duration reduced", REF) is None


# --- events ----------------------------------------------------------------------

def ev_row(raw, entity_type="agent", entity="Harbor", sub=None, change_type="commentary", **kw):
    base = {"entity_type": entity_type, "entity": entity, "sub_entity": sub, "sub_entity_note": None,
            "change_type": change_type, "category": None, "raw_text": raw, "new_text": None, "attribute": None}
    return {**base, **kw}


def test_agent_level_rework_is_an_event():
    evs = events("11-10", [ev_row("The Harbor Rework is finally here!")])
    assert [(e["entity"], e["event"]) for e in evs] == [("Harbor", "reworked")]


def test_ability_level_rework_is_not_an_agent_event():
    evs = events("11-08", [ev_row("Wall Trap trigger logic has been reworked", entity="Vyse", sub="Wall Trap")])
    assert evs == []


def test_new_ability_marker_is_an_event():
    evs = events("11-10", [ev_row("EQUIP Storm Surge...", sub="Storm Surge", change_type="qualitative",
                                  sub_entity_note="new")])
    assert [(e["entity"], e["event"]) for e in evs] == [("Harbor: Storm Surge", "introduced")]


def test_map_pool_events():
    evs = events("11-08", [ev_row("LOTUS and ASCENT are OUT ...", entity_type="map", entity="Lotus",
                                  change_type="map_pool", new_text="out", attribute="competitive")])
    assert [(e["entity"], e["event"], e["detail"]) for e in evs] == [("Lotus", "removed_from_pool", "competitive")]


def test_bug_fix_mentioning_disabled_is_not_an_event():
    evs = events("1-0", [ev_row("Fixed an issue where blood was disabled", change_type="bug_fix")])
    assert evs == []


def test_excluded_april_fools_patch():
    assert events("2004", []) == []


# --- direction from the right clause ------------------------------------------

def test_numbers_belong_to_the_last_clause():
    r = only(parse_line(line("Battery drain reduced, increasing sprint time with full battery from 12s → 16s")))
    assert (r["attribute"], r["direction"], r["old"], r["new"]) == \
           ("sprint time with full battery", "increased", 12, 16)


# --- official spellings ------------------------------------------------------------

def test_name_key_ignores_spelling_differences():
    assert name_key("Flash Point") == name_key("Flashpoint")
    assert name_key("Seeker") == name_key("Seekers")
    assert name_key("Viper’s Pit") == name_key("Viper's Pit")
    assert name_key("Pick Me Up") == name_key("Pick-Me-Up")
    assert name_key("Thrash <") == name_key("Thrash")


def test_official_ability_spelling():
    assert official_ability("Breach", "Flash Point", REF) == "Flashpoint"
    assert official_ability("Skye", "Seeker", REF) == "Seekers"
    assert official_ability("Clove", "Pick Me Up", REF) == "Pick-Me-Up"        # via display_name


def test_removed_ability_keeps_its_name_and_the_raw_text():
    ent = canonical({"entity_type": "agent", "entity": "Harbor", "sub_entity": "Cascade",
                     "sub_entity_note": None}, REF)
    assert (ent["sub_entity"], ent["sub_entity_raw"]) == ("Cascade", "Cascade")


def test_canonical_keeps_what_the_page_said():
    ent = canonical({"entity_type": "agent", "entity": "Breach", "sub_entity": "Flash Point",
                     "sub_entity_note": None}, REF)
    assert (ent["sub_entity"], ent["sub_entity_raw"]) == ("Flashpoint", "Flash Point")


def test_display_name_fixes_api_capitalisation():
    assert display_name("ZERO/point") == "ZERO/POINT"
    assert display_name("ALARMBOT") == "Alarmbot"
    assert display_name("DIMENSIONAL DRIFT") == "Dimensional Drift"
    assert display_name("Pick-me-up") == "Pick-Me-Up"
    assert display_name("Viper's Pit") == "Viper's Pit"          # already normal: untouched
    assert display_name("Tour De Force") == "Tour De Force"


# --- words after the numbers, ability inside the attribute ----------------------

def test_arrow_keeps_words_after_the_numbers():
    r = only(parse_line(line("Aftershock now deals 250% >>> 100% damage to non-players", category="Breach")))
    assert (r["attribute"], r["old"], r["new"], r["unit"]) == \
           ("Aftershock now deals damage to non-players", 250, 100, "%")


def test_split_ability_out_of_attribute():
    assert split_ability("KAY/O", "Fragment now deals damage to non-players", REF) == \
           ("FRAG/MENT", "now deals damage to non-players")
    assert split_ability("Breach", "Concuss duration", REF) == (None, "Concuss duration")


def test_finish_moves_ability_and_cleans_attribute():
    [r] = finish({"entity_type": "agent", "entity": "KAY/O", "sub_entity": None,
                  "attribute": "Fragment now deals damage to non-players"}, REF)
    assert (r["sub_entity"], r["attribute"]) == ("FRAG/MENT", "damage to non-players")


# --- attribute names -------------------------------------------------------------

def test_canonical_attribute():
    assert canonical_attribute("Ult points") == "ultimate points"
    assert canonical_attribute("Ultimate Points") == "ultimate points"
    assert canonical_attribute("Firing rate modifier") == "fire rate modifier"
    assert canonical_attribute("Cooldown") == "cooldown"
    assert canonical_attribute("fire rate increase") == "fire rate increase"     # a % bonus: kept distinct


# --- "This applies to both ..." --------------------------------------------------

def test_applies_to_both_abilities_of_one_agent():
    assert parse_applies_to("This applies to both Trademark and Tour De Force") == \
           [(None, "Trademark"), (None, "Tour De Force")]
    r = only(parse_line(line("This applies to both Trademark and Tour De Force", ["Slow"], category="Chamber")))
    assert r["change_type"] == "applies_to"


def test_applies_to_above_the_change_is_inherited():
    r = only(parse_line(line("Reduced duration 6s >>> 4s",
                             ["Slow", "This applies to both Trademark and Tour De Force"], category="Chamber")))
    assert r["path"] == ["Slow"]
    assert r["inherited_targets"] == [(None, "Trademark"), (None, "Tour De Force")]


def test_slug_candidates_cover_both_spellings():
    assert slug_candidates("4-4") == ["4-04", "4-4"]
    assert slug_candidates("4.04") == ["4-04", "4-4"]
    assert slug_candidates("11-08") == ["11-08", "11-8"]
    assert slug_candidates("1-0") == ["1-00", "1-0"]
    assert slug_candidates("7-04b") == ["7-04b", "7-4b"]


# --- more arrow styles -----------------------------------------------------------

def test_two_character_arrow():
    r = only(parse_line(line("Reclaim timer increased 15s >> 20s", ["Gekko", "Globule"])))
    assert (r["attribute"], r["old"], r["new"], r["unit"]) == ("Reclaim timer", 15, 20, "s")


def test_from_to_without_arrow():
    r = only(parse_line(line("Missile speed increased from 7000 to 10000", ["Gekko", "Dizzy"])))
    assert (r["change_type"], r["attribute"], r["old"], r["new"], r["direction"]) == \
           ("numeric", "Missile speed", 7000, 10000, "increased")


# --- target lists ----------------------------------------------------------------------

def test_target_items_carry_the_owner_and_tidy_up():
    text = "Clove's Meddle , Deadlock's Gravnet and Barrier Mesh , Pheonix's Hot Hands , and Viper's Poison Cloud ."
    assert parse_target_items(text) == [("Clove", "Meddle"), ("Deadlock", "Gravnet"), ("Deadlock", "Barrier Mesh"),
                                        ("Pheonix", "Hot Hands"), ("Viper", "Poison Cloud")]


def test_curly_apostrophe_single_target():
    assert is_target_list("Gekko’s Wingman")
    assert not is_target_list("Fixed a bug where Cypher’s tracers stayed visible after death")


def test_agent_typo_in_the_notes():
    assert official_agent("Pheonix", REF) == "Phoenix"
    assert official_agent("Sentinels", REF) is None


def test_target_without_owner_found_by_ability():
    assert target_entity(None, "Barrier Mesh", "BUG FIXES", ("Agents",), REF)["entity"] == "Deadlock"


def test_target_without_owner_never_becomes_a_fake_agent():
    ent = target_entity(None, "Mystery Thing", "BUG FIXES", ("Agents",), REF)
    assert (ent["entity_type"], ent["entity"]) == (None, None)


# --- paths, labels, summary ------------------------------------------------------------

def test_path_drops_prose_and_change_lines():
    path = ["Phoenix", "Following up from our updates to Duelist in 8.11, we are taking an opportunity to let Phoenix shine",
            "Time to get a kill: 12s >>> 10s"]
    assert clean_path(path) == ["Phoenix"]


def test_generic_label_is_not_an_ability():
    ent = canonical({"entity_type": "agent", "entity": "Breach", "sub_entity": "VFX Improvements",
                     "sub_entity_note": None}, REF)
    assert (ent["sub_entity"], ent["sub_entity_raw"]) == (None, "VFX Improvements")


def test_passive_marker():
    assert split_marker("Drift (Passive)") == ("Drift", "passive")


def test_tldr_before_first_section_is_summary():
    l = {**line("Harbor ability adjustments", category=None), "before_first_section": True}
    assert only(parse_line(l))["change_type"] == "summary"


def test_long_parent_with_target_children_is_kept():
    r = only(parse_line(line("Certain Agent ability deployables can now be concussed.", has_children=True)))
    assert r["change_type"] == "qualitative"
    assert parse_line(line("Breach", has_children=True)) == []


def test_footer_heading_does_not_make_everything_a_summary(tmp_path, monkeypatch):
    import pipeline.sources.valorant as v
    html = ('<div data-testid="rich-text-html"><ul><li>Cooldown increased from 40s → 60s</li></ul></div>'
            '<footer><h2>More news</h2></footer>')
    (tmp_path / "9-99.html").write_text(html, encoding="utf-8")
    monkeypatch.setattr(v, "RAW", tmp_path)
    assert [l["before_first_section"] for l in v.extract("9-99")] == [False]


def test_bullets_before_the_first_article_heading_are_summary(tmp_path, monkeypatch):
    import pipeline.sources.valorant as v
    html = ('<div data-testid="rich-text-html"><ul><li>Harbor ability adjustments</li></ul>'
            '<h2>AGENT UPDATES</h2><ul><li>Cove cooldown decreased 40s >> 30s</li></ul></div>')
    (tmp_path / "9-98.html").write_text(html, encoding="utf-8")
    monkeypatch.setattr(v, "RAW", tmp_path)
    assert [l["before_first_section"] for l in v.extract("9-98")] == [True, False]


def test_statement_in_the_path_is_not_a_name():
    assert clean_path(["Phoenix", "Curveball", "Changed to the signature ability slot"]) == ["Phoenix", "Curveball"]


def test_platform_value_under_a_stat_bullet():
    rows = [only(parse_line(line(t, ["Cypher", "Trapwire", "Windup decreased"])))
            for t in ("PC: 1.5s → 0.9s", "Console: 2.5 → 1.9s")]
    assert [(r["platform"], r["attribute"], r["old"], r["new"], r["direction"]) for r in rows] == [
        ("pc", "Windup", 1.5, 0.9, "decreased"), ("console", "Windup", 2.5, 1.9, "decreased")]


def test_attribute_loses_trailing_amount_and_verb():
    assert canonical_attribute("Projectile speed increased 20%") == "projectile speed"
    assert canonical_attribute("Cooldown when destroyed is") == "cooldown when destroyed"


# --- a weapon named before a colon --------------------------------------------------

def test_named_prefix_weapons():
    assert named_prefix("Judge/Shorty: crouch accuracy modifier", REF) == \
           ([("weapon", "Judge"), ("weapon", "Shorty")], "crouch accuracy modifier")
    assert named_prefix("Bronze: 700", REF) == (None, "Bronze: 700")           # a rank, not a weapon


def test_finish_splits_one_row_per_weapon():
    rows = finish({"entity_type": None, "entity": "All shotguns are now less accurate when moving",
                   "sub_entity": None, "sub_entity_note": None,
                   "attribute": "Judge/Shorty: crouch accuracy modifier"}, REF)
    assert [(r["entity_type"], r["entity"], r["attribute"]) for r in rows] == [
        ("weapon", "Judge", "crouch accuracy modifier"), ("weapon", "Shorty", "crouch accuracy modifier")]


def test_bracketed_qualifier_after_numbers_is_kept():
    r = only(parse_line(line("Smoke duration 14s >> 6s (when casted while dead)", ["Clove", "Ruse"])))
    assert r["attribute"] == "Smoke duration (when casted while dead)"


def test_bold_paragraph_labels_the_list_below_it(tmp_path, monkeypatch):
    import pipeline.sources.valorant as v
    html = ('<div data-testid="rich-text-html"><h2>AGENT UPDATES</h2><h3>SAGE</h3>'
            '<p><strong>Slow Orb (Q)</strong></p><ul><li>Cost increased 100 >>> 200</li></ul>'
            '<p>Some prose about <strong>Barrier Orb</strong> that is not a label.</p>'
            '<ul><li>Health increased 800 >>> 1000</li></ul></div>')
    (tmp_path / "9-97.html").write_text(html, encoding="utf-8")
    monkeypatch.setattr(v, "RAW", tmp_path)
    assert [l["path"] for l in v.extract("9-97")] == [["Slow Orb (Q)"], []]


def test_sentence_in_the_path_is_not_a_name():
    assert clean_path(["Iso", "Iso goes live!"]) == ["Iso"]
    assert clean_path(["Reyna", "Reyna’s Leer is relatively weaker than we expected over time."]) == ["Reyna"]


def test_numbers_belong_to_the_last_sentence():
    r = only(parse_line(line("Level 3: Added a 25s recharge. Ammo decreased from 2 → 1", ["Chamber", "Headhunter"])))
    assert (r["attribute"], r["old"], r["new"], r["direction"]) == ("Ammo (level 3)", 2, 1, "decreased")
