"""W-34 API parts of the fantasy page: start time, venue note, the "Last 10 matches" panel. No model.

The numbers are checked against separate SQL on the raw tables (matches, core_player_match), not against the code
under test.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.fantasy import pool as fp
from app.fantasy.points import history_points
from app.fantasy.rules import COMPONENTS, POINT_PARTS
from app.routers import fantasy as fantasy_router
from tests.warehouse_fixture import has_warehouse, warehouse


def _has_squads() -> bool:
    try:
        from app.fantasy.squads import squad_file
        return squad_file().exists()
    except Exception:
        return False


needs_data = pytest.mark.skipif(not (has_warehouse() and _has_squads()),
                                reason="needs the DuckDB snapshot and squads_upcoming_mapped.csv")
OPENER = 75


# ---------------------------------------------------------------- start time (no data needed)

def test_start_time_in_ground_time_zone():
    fx = {"local_start_time": "14:40", "match_date": "2026-12-12", "venue_city": "Chennai", "venue_country": "India"}
    assert fp.start_time(fx) == {"ground_time": "14:40", "ground_tz": "Asia/Kolkata", "utc": "2026-12-12T09:10:00Z"}
    # Sydney is on daylight time (UTC+11) in December; Perth has none (UTC+8).
    fx = {"local_start_time": "19:15", "match_date": "2026-12-22", "venue_city": "Sydney", "venue_country": "Australia"}
    assert fp.start_time(fx)["utc"] == "2026-12-22T08:15:00Z"
    fx = {"local_start_time": "18:15", "match_date": "2026-12-20", "venue_city": "Perth", "venue_country": "Australia"}
    assert fp.start_time(fx)["utc"] == "2026-12-20T10:15:00Z"


def test_start_time_unknown_zone_or_time_gives_no_utc():
    assert fp.start_time({"local_start_time": "14:40", "match_date": "2026-12-12", "venue_city": "X",
                          "venue_country": "Nowhere"})["utc"] is None
    assert fp.start_time({"local_start_time": None, "match_date": "2026-12-12", "venue_city": "Chennai",
                          "venue_country": "India"})["utc"] is None
    assert fp.start_time({"local_start_time": "TBC", "match_date": "2026-12-12", "venue_city": "Chennai",
                          "venue_country": "India"})["utc"] is None


def test_role_rule_text_uses_the_rule_values():
    from app.fantasy.rules import load_rules
    rules = load_rules()
    text = fp.role_rule_text(rules)
    r = rules["roles"]
    for value in (r["window_matches"], r["bowl_min_balls_per_match"], r["ar_min_balls_per_match"],
                  r["low_order_avg_position_from"]):
        assert str(value) in text


# ---------------------------------------------------------------- with data

@needs_data
def test_opener_start_and_venue_note():
    d = fp.default_teams(OPENER)
    assert d["start"] == {"ground_time": "14:40", "ground_tz": "Asia/Kolkata", "utc": "2026-12-12T09:10:00Z"}
    v = d["venue"]
    wh = warehouse()
    raw = dict(wh.query("""SELECT c.competition_id, COUNT(*) FROM matches m JOIN competitions c
        ON c.competition_id = m.competition_id WHERE m.venue_id = 49 AND m.match_date < '2026-12-12'
        GROUP BY c.competition_id""").rows)
    assert 4 not in raw  # no BBL match at Chepauk before
    assert {r["competition"]: r["matches"] for r in v["matches_before"]} == {
        fp.COMP_SHORT[k]: n for k, n in raw.items()}
    assert v["note"] == ("No BBL match was played at Chepauk before. Venue numbers are from "
                         + " and ".join(sorted((fp.COMP_SHORT[k] for k in raw), key=lambda c: (c != "IPL", c)))
                         + " matches.")
    assert d["texts"]["credits"] == "No credit budget. Your app's credits can force 1-3 swaps. Use Swap."
    assert "not betting advice" in d["texts"]["disclaimer"]


@needs_data
def test_last10_panel_matches_sql_before_the_match():
    d = fp.default_teams(OPENER)
    wh = warehouse()
    with_data = [p for p in d["players"] if p["projection"] is not None]
    for p in with_data[:5]:
        panel = fp.player_last10(OPENER, p["player_id"])
        ms = panel["matches"]
        assert 1 <= len(ms) <= 10 and panel["n_shown"] == len(ms)
        assert all(m["match_date"] < "2026-12-12" for m in ms)
        assert [m["match_date"] for m in ms] == sorted((m["match_date"] for m in ms), reverse=True)
        # the panel totals are the numbers behind the projection and the last 5
        totals = [m["total"] for m in ms]
        assert p["projection"] == round(sum(totals) / len(totals), 1) and p["last5"] == totals[:5]
        for m in ms:
            assert m["total"] == sum(m[k] for k in POINT_PARTS)
            assert all(k in m for k in COMPONENTS)
        # the last 10 matches of the player, by separate SQL on core_player_match
        raw = wh.query("""SELECT match_id FROM core_player_match WHERE player_id = :p AND match_date < :d
            ORDER BY match_date DESC, match_id DESC LIMIT 10""", {"p": p["player_id"], "d": "2026-12-12"}).rows
        assert [m["match_id"] for m in ms] == [r[0] for r in raw]
        # opponent and competition from the matches table
        m0 = ms[0]
        t1, t2, comp = wh.query("""SELECT t1.name, t2.name, m.competition_id FROM matches m
            JOIN teams t1 ON t1.team_id = m.team1_id JOIN teams t2 ON t2.team_id = m.team2_id
            WHERE m.match_id = :m""", {"m": m0["match_id"]}).rows[0]
        assert {m0["team"], m0["opponent"]} == {t1, t2} and m0["competition"] == fp.COMP_SHORT[comp]
        side_opp = d["fixture"]["team2_name"] if p["side"] == "team1" else d["fixture"]["team1_name"]
        assert panel["opponent"] == side_opp


@needs_data
def test_last10_counts_equal_history_points():
    d = fp.default_teams(OPENER)
    pid = d["h2h"]["captain"]
    panel = fp.player_last10(OPENER, pid)
    hist = history_points([pid], "2026-12-12", 10, wh=warehouse())
    assert [(h["match_id"], h["total"], h["bat_runs"], h["wkts"]) for h in hist] == [
        (m["match_id"], m["total"], m["bat_runs"], m["wkts"]) for m in panel["matches"]]


@needs_data
def test_last10_route_for_guest_and_bad_player():
    app = FastAPI()
    app.include_router(fantasy_router.router)
    c = TestClient(app)
    d = c.get("/api/fantasy/default", params={"fixture_id": OPENER}).json()
    pid = d["h2h"]["player_ids"][0]
    r = c.get(f"/api/fantasy/player/{pid}", params={"fixture_id": OPENER})
    assert r.status_code == 200 and r.json()["player"]["player_id"] == pid
    assert c.get("/api/fantasy/player/1", params={"fixture_id": OPENER}).status_code == 404
    no_data = next(p for p in d["players"] if p["player_id"] is not None and p["projection"] is None)
    r = c.get(f"/api/fantasy/player/{no_data['player_id']}", params={"fixture_id": OPENER}).json()
    assert r["note"] and r["note"].startswith("no data")
