"""End-to-end checks on real saved patch pages.

The other tests feed the parser small made-up lines. These run the whole parser on pages in
data/raw and check facts a person verified by reading the patch notes, so a change to one rule
can't silently break real data. They check facts, not row counts: counts are expected to move
as the parser improves.
"""
import pytest

from pipeline.sources import valorant


@pytest.fixture(scope="module")
def ref():
    return valorant.load_reference()


@pytest.fixture(scope="module")
def parsed(ref):
    cache = {}
    def get(version):
        if version not in cache:
            cache[version] = valorant.parse(version, ref)
        return cache[version]
    return get


def find(rows, **want):
    """Rows whose fields equal every value given."""
    return [r for r in rows if all(r.get(k) == v for k, v in want.items())]


def test_extract_reads_only_the_article(ref):
    lines = valorant.extract("11-08")
    assert lines, "no bullets found"
    assert not any("Game Updates" in l["line"] and "Patch Notes" in l["line"] for l in lines), \
        "the related-articles carousel leaked in"


def test_agent_in_a_bullet_11_08(parsed):
    [r] = find(parsed("11-08"), entity="Breach", sub_entity="Fault Line", attribute="cooldown")
    assert (r["old"], r["new"], r["unit"], r["direction"]) == (40, 60, "s", "increased")


def test_shared_change_beside_the_targets_11_08(parsed):
    rows = find(parsed("11-08"), attribute="nearsight radius", shared_group="Nearsights")
    assert sorted((r["entity"], r["sub_entity"]) for r in rows) == [
        ("Fade", "Prowler"), ("Omen", "Paranoia"), ("Reyna", "Leer"), ("Skye", "Seekers")]
    assert {(r["old"], r["new"], r["unit"]) for r in rows} == {(5, 7, "m")}


def test_platform_specific_values_11_08(parsed):
    rows = find(parsed("11-08"), entity="Cypher", sub_entity="Trapwire", attribute="windup")
    assert sorted((r["platform"], r["old"], r["new"]) for r in rows) == [
        ("console", 2.5, 1.9), ("pc", 1.5, 0.9)]


def test_agent_in_a_heading_5_12(parsed):
    rows = find(parsed("5-12"), entity="Chamber", attribute="duration", shared_group="Slow")
    assert sorted(r["sub_entity"] for r in rows) == ["Tour De Force", "Trademark"]
    assert {(r["old"], r["new"]) for r in rows} == {(6, 4)}


def test_ability_named_inside_the_line_5_12(parsed):
    [r] = find(parsed("5-12"), entity="Breach", sub_entity="Aftershock", attribute="damage to non-players")
    assert (r["old"], r["new"], r["unit"]) == (250, 100, "%")


def test_agent_never_named_1_0(parsed):
    rows = find(parsed("1-0"), entity="Sage", sub_entity="Healing Orb")
    assert rows, "1.0 names abilities without their agent; Sage's Healing Orb should be found"


def test_targets_below_the_change_12_02(parsed):
    rows = [r for r in parsed("12-02") if r["raw_text"].startswith("Certain Agent ability deployables")]
    assert {r["entity"] for r in rows} >= {"Gekko", "Skye", "Raze"}


def test_weapons_named_before_a_colon_12_09(parsed):
    rows = find(parsed("12-09"), attribute="crouch accuracy modifier")
    assert sorted((r["entity"], r["old"], r["new"]) for r in rows) == [
        ("Bucky", 10, 15), ("Judge", 25, 15), ("Shorty", 25, 15)]


def test_no_fake_agents(parsed, ref):
    """Every row typed as an agent must be a real agent."""
    real = set(ref["agent"].values())
    for v in ["1-0", "5-12", "11-08", "12-00", "12-02"]:
        bad = {r["entity"] for r in parsed(v) if r["entity_type"] == "agent"} - real
        assert not bad, f"{v}: not real agents: {bad}"


def test_events_11_10(ref):
    evs = {(e["entity"], e["event"]) for e in valorant.events("11-10", ref=ref)}
    assert ("Harbor", "reworked") in evs
