"""Player plan data pack (plan v3, W-9). Counts equal hand SQL; no row on or after as_of; rates hidden under 30
balls; the unknown-kind row is shown; T20I balls v Associates are marked; the squad file keeps every row."""
import re

import pytest

from app.gameplan import player_plan as pp
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse

TARGET, SRI_LANKA, RAJKOT, AS_OF = 1566, 168, 77, "2026-12-22"  # Vaibhav Suryavanshi, 1st T20I v SL
EARLY = "2026-05-01"  # a past date inside his IPL 2026 season, for the leakage check
DATED = re.compile(r"\b(core_ball|core_innings_summary|core_match_context|mart_dew_match|matches|"
                   r"stg_icc_pitch_ratings|stg_pitch_report_facts)\b")


class Recorder:
    def __init__(self, wh):
        self.wh, self.sql = wh, []
        self.backend = wh.backend

    def query(self, sql, params=None, **kw):
        self.sql.append(sql)
        return self.wh.query(sql, params, **kw)


def sl_squad():
    """A stand-in squad until the mapped squad file exists: the 3 Sri Lanka bowlers with the most T20I balls in
    2026 (from SQL), plus one row with no player_id."""
    rows = warehouse().query("""
SELECT b.bowler_id FROM core_ball b WHERE b.bowling_team_id = :t AND b.competition_id = 1
  AND b.match_date >= '2026-01-01' AND b.match_date < :d
GROUP BY b.bowler_id ORDER BY COUNT(*) DESC, b.bowler_id LIMIT 3""", {"t": SRI_LANKA, "d": AS_OF}).rows
    squad = [{"player": f"P{r[0]}", "player_id": r[0], "label": None} for r in rows]
    squad.append({"player": "Unmapped Player", "player_id": None, "label": "no data in our sources"})
    return {"status": "ok", "team": "Sri Lanka", "size": len(squad), "mapped": 3, "rows": squad}


@pytest.fixture(scope="module")
def pack():
    return pp.build_player_pack(TARGET, SRI_LANKA, RAJKOT, AS_OF, squad=sl_squad())


def hand(sql, **params):
    return warehouse().query(sql, params).scalar() or 0


BASE = "FROM core_ball b WHERE b.batter_id = :p AND NOT b.is_super_over AND b.match_date < :d AND b.match_date >= :s"


def test_snapshot_counts_equal_hand_sql(pack):
    s, start = pack["sections"]["1_snapshot"], pack["window"]["from"]
    assert start == "2023-12-22"
    p = {"p": TARGET, "d": AS_OF, "s": start}
    assert s["total"]["balls"] == hand("SELECT SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) " + BASE, **p)
    assert s["total"]["runs"] == hand("SELECT SUM(b.runs_batter) " + BASE, **p)
    assert s["total"]["outs"] == hand(
        "SELECT COUNT(*) FROM core_ball b WHERE b.player_out_id = :p AND NOT b.is_super_over AND b.wicket_kind NOT IN "
        "('retired hurt', 'retired not out') AND b.match_date < :d AND b.match_date >= :s", **p)
    for c in s["by_competition"]:
        cid = hand("SELECT competition_id FROM competitions WHERE short_name = :n", n=c["competition"])
        assert c["balls"] == hand("SELECT SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) " + BASE
                                  + " AND b.competition_id = :c", **p, c=cid)
        assert c["last_match"] < AS_OF
    assert sum(ph["balls"] for ph in s["by_phase"]) == s["total"]["balls"]
    assert s["boundary_dot"]["sixes"] == hand("SELECT COUNT(*) " + BASE + " AND b.is_six", **p)
    assert s["batting_hand"] == "L" and s["usual_position"] is not None
    assert s["total"]["average"] == round(s["total"]["runs"] / s["total"]["outs"], 1)


def test_matchup_cells_equal_hand_sql_and_unknown_row_is_shown(pack):
    m, start = pack["sections"]["2_matchups"], pack["window"]["from"]
    kinds = {r["kind"]: r for r in m["rows"]}
    assert "unknown" in kinds and kinds["unknown"]["in_split"] is False
    assert kinds["unknown"]["total"]["balls"] == m["unknown_kind_balls"] == hand(
        "SELECT COUNT(*) " + BASE + " AND b.is_ball_faced AND b.bowl_kind = 'unknown'", p=TARGET, d=AS_OF, s=start)
    for r in m["rows"]:
        for ph in r["phases"]:
            for scope, comp in (("all", None), ("t20i", 1), ("ipl", 2)):
                sql = "SELECT COUNT(*) " + BASE + " AND b.is_ball_faced AND b.bowl_kind = :k AND b.phase = :ph"
                params = {"p": TARGET, "d": AS_OF, "s": start, "k": r["kind"], "ph": ph["phase"]}
                if comp:
                    sql += " AND b.competition_id = :c"
                    params["c"] = comp
                assert ph[scope]["balls"] == hand(sql, **params), (r["kind"], ph["phase"], scope)
    # every ball faced sits in exactly one kind row
    assert sum(r["total"]["balls"] for r in m["rows"]) == pack["sections"]["1_snapshot"]["total"]["balls"]


def _walk(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)


def test_no_rate_under_30_balls(pack):
    checked = 0
    for d in _walk(pack["sections"]):
        if isinstance(d.get("balls"), int) and d["balls"] < pp.LOW_SAMPLE:
            for key in ("sr", "economy", "expected_sr", "sr_shrunk", "boundary_pct", "dot_pct"):
                assert d.get(key) is None, (d.get("evidence_id"), key, d)
            checked += 1
    assert checked > 10
    # a zone's run share is a share of the pace (or spin) group's runs: the group needs 30 balls
    for group in ("pace", "spin"):
        g = pack["sections"]["4_zones"][group]
        assert g["balls"] >= pp.LOW_SAMPLE or all(z["run_share_pct"] is None for z in g["zones"])


def test_dismissals_are_counts_with_ball_numbers(pack):
    d, start = pack["sections"]["3_dismissals"], pack["window"]["from"]
    assert d["outs"] == len(d["items"]) == pack["sections"]["1_snapshot"]["total"]["outs"]
    for item in d["items"]:
        assert not any(k.endswith(("_pct", "_rate", "per_100")) for k in item)
        assert item["date"] < AS_OF and 1 <= item["over"] <= 20
    first = d["items"][0]
    out = warehouse().query(
        "SELECT b.match_id, b.innings_no, b.over_no * 1000 + b.ball_seq * 2 AS k FROM core_ball b WHERE b.player_out_id = :p "
        "AND NOT b.is_super_over AND b.wicket_kind NOT IN ('retired hurt', 'retired not out') AND b.match_date < :d "
        "AND b.match_date >= :s ORDER BY b.match_date, b.match_id, b.innings_no, k LIMIT 1",
        {"p": TARGET, "d": AS_OF, "s": start}).dicts()[0]
    assert first["ball_no_in_innings"] == hand(
        "SELECT COUNT(*) FROM core_ball b WHERE b.batter_id = :p AND b.match_id = :m AND b.innings_no = :i "
        "AND b.is_ball_faced AND b.over_no * 1000 + b.ball_seq * 2 <= :k AND NOT b.is_super_over AND b.match_date < :d",
        p=TARGET, m=out["match_id"], i=out["innings_no"], k=out["k"], d=AS_OF)
    for p in d["patterns"]:
        assert p["outs"] >= pp.PATTERN_MIN and p["of"] == d["outs"]
        assert f"{p['outs']} of {d['outs']} outs" in p["text"]


def test_zones_say_how_many_balls_have_location_data(pack):
    z = pack["sections"]["4_zones"]
    for key in ("pace", "spin", "by_length", "by_line"):
        assert re.fullmatch(r"from \d+ balls with location data", z[key]["label"])
    assert z["by_length"]["balls"] == hand(
        "SELECT COUNT(*) " + BASE.replace("WHERE", "JOIN ball_locations l ON l.delivery_id = b.delivery_id WHERE")
        + " AND b.is_ball_faced AND l.pitch_length IS NOT NULL", p=TARGET, d=AS_OF, s=pack["window"]["from"])
    assert sum(r["balls"] for r in z["by_length"]["rows"]) == z["by_length"]["balls"]
    assert pp.zone_name(1, "R") == "fine leg" and pp.zone_name(1, "L") == "third man"


def test_options_come_from_the_squad_and_keep_unmapped_rows(pack):
    o = pack["sections"]["5_options"]
    assert o["status"] == "ok" and o["no_data"] == ["Unmapped Player"]
    ids = {r["player_id"] for r in sl_squad()["rows"] if r["player_id"]}
    assert {b["player_id"] for b in o["bowlers"]} | {b["player_id"] for b in o["no_bowling"]} == ids
    for b in o["bowlers"]:
        assert b["v_target"]["balls"] == hand(
            "SELECT COUNT(*) FROM core_ball b WHERE b.batter_id = :t AND b.bowler_id = :b AND b.is_ball_faced "
            "AND NOT b.is_super_over AND b.match_date < :d", t=TARGET, b=b["player_id"], d=AS_OF)
        assert b["v_hand"] is None or b["v_hand"]["hand"] == "L"


def test_venue_section_has_labels_and_only_past_rows(pack):
    v = pack["sections"]["7_venue"]
    assert v["name"] and v["last_match_here"] < AS_OF
    assert v["past_reports"]["label"] == "past reports at this venue"
    assert all(r["date"] < AS_OF for r in v["past_reports"]["icc_ratings"])
    assert v["dew"]["label"].startswith("estimate")
    assert v["par_t20i"]["competitions"] in ({}, {"T20I": v["par_t20i"]["innings"]})
    assert v["chase"]["chase_wins"] <= v["chase"]["results"]


def test_every_dated_query_is_cut_at_as_of():
    rec = Recorder(warehouse())
    pp.build_player_pack(TARGET, SRI_LANKA, RAJKOT, EARLY, squad=sl_squad(), wh=rec)
    dated = [s for s in rec.sql if DATED.search(s)]
    assert dated and all(":before" in s for s in dated), [s[:120] for s in dated if ":before" not in s]


def test_past_as_of_returns_no_later_row():
    x = pp.build_player_pack(TARGET, SRI_LANKA, RAJKOT, EARLY, squad=sl_squad())
    s = x["sections"]
    assert x["data_to"] < EARLY and x["his_last_ball"] < EARLY
    assert all(c["last_match"] < EARLY for c in s["1_snapshot"]["by_competition"])
    assert all(d["date"] < EARLY for d in s["3_dismissals"]["items"])
    assert s["1_snapshot"]["total"]["balls"] == hand(
        "SELECT COUNT(*) FROM core_ball b WHERE b.batter_id = :p AND b.is_ball_faced AND NOT b.is_super_over "
        "AND b.match_date < :d", p=TARGET, d=EARLY)
    # his T20I debut is after EARLY, so the T20I column is empty
    assert s["1_snapshot"]["t20i_opponents"] == []
    assert all(ph["t20i"]["balls"] == 0 for r in s["2_matchups"]["rows"] for ph in r["phases"])


def test_t20i_balls_v_associates_are_marked():
    wh = warehouse()
    row = wh.query("""
SELECT b.batter_id, COUNT(*) AS n FROM core_ball b JOIN teams t ON t.team_id = b.bowling_team_id
WHERE b.competition_id = 1 AND t.member_status = 'Associate' AND b.is_ball_faced AND NOT b.is_super_over
  AND b.match_date < :d AND b.match_date >= :s
GROUP BY b.batter_id ORDER BY n DESC, b.batter_id LIMIT 1""", {"d": AS_OF, "s": "2023-12-22"}).dicts()[0]
    x = pp.build_player_pack(row["batter_id"], SRI_LANKA, RAJKOT, AS_OF,
                             squad={"status": "missing", "rows": [], "note": "test"})
    snap = x["sections"]["1_snapshot"]
    assert snap["t20i_v_full_members"]["associate_balls"] == row["n"]
    assert any(o["associate"] and o["member_status"] == "Associate" for o in snap["t20i_opponents"])
    assert x["sections"]["5_options"]["status"] == "missing"


def test_load_squad_keeps_every_row(tmp_path):
    f = tmp_path / "squads_upcoming_mapped.csv"
    f.write_text("league,team,player,player_id\n"
                 "T20I,Sri Lanka,Kusal Mendis,101\n"
                 "T20I,Sri Lanka,Kusal Mendis,101\n"  # the source repeats rows
                 "T20I,Sri Lanka,New Player,\n"
                 "BBL,Perth Scorchers,Someone,7\n", encoding="utf-8")
    sq = pp.load_squad("Sri Lanka", "T20I", f)
    assert sq["status"] == "ok" and sq["size"] == 2 and sq["mapped"] == 1
    assert sq["rows"][1] == {"player": "New Player", "player_id": None, "label": "no data in our sources"}
    assert pp.load_squad("Sri Lanka", "T20I", tmp_path / "none.csv")["status"] == "missing"


# ---------------------------------------------------------------- W-28: sample labels, 12-month column, venue windows

def test_sample_labels():
    assert [pp.sample_label(n) for n in (0, 29, 30, 59, 60, 119, 120, 600)] == [
        "counts only", "counts only", "L", "L", "M", "M", "H", "H"]


def test_every_count_line_has_its_sample_label(pack):
    lines = [d for d in _walk(pack["sections"]) if "sample" in d]
    assert len(lines) > 50
    for d in lines:
        assert d["sample"] == pp.sample_label(d["balls"]), d
        if d["sample"] == "counts only":
            assert d.get("sr") is None and d.get("economy") is None


def test_the_last_12_months_column_equals_hand_sql(pack):
    m = pack["sections"]["2_matchups"]
    y1 = "2025-12-22"
    assert m["columns"]["last_12m"].endswith(f"(from {y1})")
    for r in m["rows"]:
        sql = "SELECT COUNT(*) " + BASE + " AND b.is_ball_faced AND b.bowl_kind = :k"
        assert r["total_12m"]["balls"] == hand(sql, p=TARGET, d=AS_OF, s=y1, k=r["kind"]), r["kind"]
        for ph in r["phases"]:
            assert ph["last_12m"]["balls"] == hand(sql + " AND b.phase = :ph", p=TARGET, d=AS_OF, s=y1, k=r["kind"],
                                                   ph=ph["phase"]), (r["kind"], ph["phase"])
            assert ph["last_12m"]["balls"] <= ph["all"]["balls"]


def test_since_last_gap():
    rows = [{"match_date": d} for d in ("2013-01-01", "2017-11-04", "2019-11-07", "2022-06-17", "2025-01-28")]
    kept, dropped = pp.since_last_gap(rows)
    assert dropped == 1 and kept[0]["match_date"] == "2017-11-04"
    assert pp.since_last_gap(rows[1:]) == (rows[1:], 0)  # gaps of 3 years or less stay
    assert pp.since_last_gap([]) == ([], 0)


def test_venue_windows_do_not_cross_a_gap_and_mixed_ones_say_so(pack):
    v = pack["sections"]["7_venue"]
    for key in ("par_t20i", "par_recent"):
        par = v[key]
        assert par["innings"] == sum(par["competitions"].values())
        years = [int(y) for y in par["years"]]
        assert all(b - a <= pp.GAP_YEARS + 1 for a, b in zip(years, years[1:]))  # year-level check of the rule
        assert ("mixed competitions" in par["label"]) == (len(par["competitions"]) > 1)
        if par.get("gap_note"):
            assert "after the last gap" in par["label"]
    # Rajkot: one T20I in 2013, then none until 2017; the 2013 innings is left out
    assert v["par_t20i"]["window_from"] > "2014-01-01" and "2013" not in v["par_t20i"]["years"]
