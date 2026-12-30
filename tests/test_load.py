import duckdb
import pytest

from pipeline.core import load as db


def change(line_no, **kw):
    base = {"game": "valorant", "patch": "11-08", "line_no": line_no, "platform": "all",
            "topic": "agents", "entity_type": "agent", "entity": "Breach", "sub_entity": "Fault Line",
            "sub_entity_note": None, "shared_group": None, "change_type": "numeric",
            "attribute": "Cooldown", "old": 40.0, "new": 60.0, "amount": None, "unit": "s",
            "old_text": None, "new_text": None, "direction": "increased", "category": "AGENT UPDATES",
            "raw_text": "Cooldown increased from 40s → 60s"}
    return {**base, **kw}


def event(**kw):
    base = {"game": "valorant", "patch": "11-08", "entity_type": "map", "entity": "Pearl",
            "event": "added_to_pool", "detail": "competitive", "source": "patch_notes", "raw_text": "..."}
    return {**base, **kw}


@pytest.fixture
def con():
    return db.connect(":memory:")


def count(con, table):
    return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_load_twice_gives_same_rows(con):
    rows = [change(0), change(1, attribute="Initial windup", old=1.2, new=1.1)]
    for _ in range(2):
        db.load_patch(con, "valorant", "11-08", "11.08", rows, [event()])
    assert (count(con, "patches"), count(con, "changes"), count(con, "events")) == (1, 2, 1)


def test_reload_removes_rows_that_disappeared(con):
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0), change(1)], [])
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0)], [])     # parser improved: one fewer row
    assert count(con, "changes") == 1


def test_one_bullet_many_rows_get_seq(con):
    shared = [change(5, entity=a, sub_entity=ab, shared_group="Nearsights")
              for a, ab in [("Fade", "Prowler"), ("Omen", "Paranoia"), ("Reyna", "Leer")]]
    db.load_patch(con, "valorant", "11-08", "11.08", shared, [])
    assert con.execute("SELECT seq FROM changes ORDER BY seq").fetchall() == [(0,), (1,), (2,)]


def test_failed_load_keeps_previous_version(con):
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0)], [])
    bad_row = {**change(1), "raw_text": None}                             # raw_text is NOT NULL: must fail...
    with pytest.raises(duckdb.Error):
        db.load_patch(con, "valorant", "11-08", "11.08", [change(0), bad_row], [])
    assert count(con, "changes") == 1                                     # ...and change nothing


def test_other_patches_untouched(con):
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0)], [])
    db.load_patch(con, "valorant", "11-10", "11.10", [change(0, patch="11-10")], [])
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0)], [])
    assert count(con, "changes") == 2


def test_views(con):
    db.load_patch(con, "valorant", "11-08", "11.08",
                  [change(0), change(1, change_type="qualitative", old=None, new=None),
                   change(2, change_type="commentary", old=None, new=None)], [])
    assert count(con, "stat_changes") == 1
    assert con.execute("SELECT n_structured, n_changes, coverage FROM parse_coverage").fetchone() == (1, 2, 0.5)


def test_load_entities_replaces(con):
    db.load_entities(con, "valorant", [("agent", "Breach"), ("map", "Pearl")], [("Breach", "Fault Line")])
    db.load_entities(con, "valorant", [("agent", "Breach")], [("Breach", "Fault Line")])
    assert count(con, "entities") == 1


def test_stat_changes_computes_delta_and_moved(con):
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0)], [])
    assert con.execute("SELECT delta, moved, worded FROM stat_changes").fetchone() == (20.0, "up", "up")


def test_direction_mismatch_is_reported(con):
    db.load_patch(con, "valorant", "11-08", "11.08",
                  [change(0), change(1, direction="reduced", old=12.0, new=16.0)], [])
    assert con.execute("SELECT line_no FROM dq_direction_mismatch").fetchall() == [(1,)]


def test_unknown_ability_is_reported(con):
    db.load_entities(con, "valorant", [("agent", "Harbor")], [("Harbor", "High Tide")])
    db.load_patch(con, "valorant", "11-08", "11.08",
                  [change(0, entity="Harbor", sub_entity="Cascade"),
                   change(1, entity="Harbor", sub_entity="High Tide")], [])
    assert con.execute("SELECT agent, ability, n_rows FROM dq_unknown_abilities").fetchall() == \
           [("Harbor", "Cascade", 1)]


def test_shared_copy_hidden_when_agent_states_it_too(con):
    own = change(0, attribute="concuss duration", old=3.5, new=2.5)
    shared = change(1, attribute="concuss duration", old=None, new=2.5, shared_group="Concuss")
    other = change(2, entity="Gekko", sub_entity="Wingman", attribute="concuss duration",
                   old=None, new=2.5, shared_group="Concuss")
    db.load_patch(con, "valorant", "11-08", "11.08", [own, shared, other], [])
    assert con.execute("SELECT entity, old_value FROM stat_changes ORDER BY line_no").fetchall() == \
           [("Breach", 3.5), ("Gekko", None)]
    assert count(con, "changes") == 3                                     # nothing deleted


RULES_CSV = "priority,pattern,higher_is,note\n40,cooldown,worse,\n60,damage|health,better,\n"


def test_effects_from_rules(con, tmp_path):
    (tmp_path / "rules.csv").write_text(RULES_CSV, encoding="utf-8")
    db.load_stat_effects(con, "valorant", tmp_path / "rules.csv")
    db.load_patch(con, "valorant", "11-08", "11.08", [
        change(0),                                                       # cooldown 40 -> 60: nerf
        change(1, attribute="health", old=80.0, new=60.0),               # health down: nerf
        change(2, attribute="damage", old=None, new=None, direction="increased", change_type="relative"),
        change(3, attribute="switch time", old=1.0, new=2.0),            # no rule: unknown
    ], [])
    got = con.execute("SELECT attribute, effect FROM stat_effects_applied ORDER BY line_no").fetchall()
    assert got == [("Cooldown", "nerf"), ("health", "nerf"), ("damage", "buff"), ("switch time", None)]
    assert con.execute("SELECT attribute FROM dq_unclassified_effects").fetchall() == [("switch time",)]


def test_continuity_catches_a_mismatch_in_consecutive_patches(con):
    db.load_patch(con, "valorant", "11-07", "11.07", [change(0, patch="11-07", old=30.0, new=40.0)], [])
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0, old=45.0, new=60.0)], [])   # starts at 45, not 40
    assert con.execute("SELECT previous_patch_left_it_at, this_patch_says_it_was FROM dq_continuity").fetchall() \
           == [(40.0, 45.0)]


def test_continuity_passes_when_values_chain(con):
    db.load_patch(con, "valorant", "11-07", "11.07", [change(0, patch="11-07", old=30.0, new=40.0)], [])
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0, old=40.0, new=60.0)], [])
    assert count(con, "dq_continuity") == 0
    assert con.execute("SELECT pair FROM stat_history WHERE patch = '11-08'").fetchall() == [("consecutive",)]


def test_continuity_skips_gaps(con):
    db.load_patch(con, "valorant", "11-00", "11.00", [change(0, patch="11-00", old=30.0, new=40.0)], [])
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0, old=45.0, new=60.0)], [])   # 11.01-11.07 missing
    assert count(con, "dq_continuity") == 0
    assert con.execute("SELECT pair FROM stat_history WHERE patch = '11-08'").fetchall() == [("gap",)]


def test_check_strict_fails_only_on_failing_checks(con, capsys):
    from pipeline.__main__ import cmd_check
    db.load_patch(con, "valorant", "11-08", "11.08", [change(0)], [])
    assert cmd_check(con, strict=True) == 0                       # clean data passes
    db.load_patch(con, "valorant", "11-08", "11.08",
                  [change(0, direction="reduced", old=12.0, new=16.0)], [])
    assert cmd_check(con, strict=True) == 1                       # a direction mismatch fails CI
    assert cmd_check(con, strict=False) == 0                      # without --strict it only reports


def test_across_gaps_mismatch_is_reported_not_failed(con):
    from pipeline.__main__ import cmd_check
    db.load_patch(con, "valorant", "4-04", "04.04", [change(0, patch="4-04", old=12.0, new=10.0, direction="reduced")], [])
    db.load_patch(con, "valorant", "10-08", "10.08", [change(0, patch="10-08", old=12.0, new=10.0, direction="reduced")], [])
    assert con.execute("SELECT last_left_at, now_says_it_was FROM dq_continuity_across_gaps").fetchall() \
           == [(10.0, 12.0)]
    assert cmd_check(con, strict=True) == 0                       # informational: never fails CI
