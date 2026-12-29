from pipeline.sources.valorant import parse_line


def line(text, path=(), has_children=False, category="AGENT UPDATES"):
    """Build an input like the ones extract() produces."""
    return {"patch": "test", "section": None, "category": category,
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
