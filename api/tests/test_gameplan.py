"""Game plan inputs: no future data (PRD v2 4.4 leakage test on 10 backtest matches), shrinkage, speed."""
import re

import pytest

from app.gameplan import inputs as gi
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse
DATED = re.compile(r"\b(core_ball|core_player_match|core_innings_summary|core_match_context|mart_dew_match|matches|"
                   r"core_match_weather)\b")


class Recorder:
    def __init__(self, wh):
        self.wh, self.sql = wh, []
        self.backend = wh.backend

    def query(self, sql, params=None, **kw):
        self.sql.append(sql)
        return self.wh.query(sql, params, **kw)


def backtest_matches(n=10):
    """10 IPL matches from 2025-2026 with ball data, spread over the two seasons."""
    rows = warehouse().query("""
SELECT m.match_id, m.match_date, m.team1_id, m.team2_id, m.venue_id FROM matches m
WHERE m.competition_id = 2 AND m.season_key IN ('2025', '2026') AND m.result IS DISTINCT FROM 'no result'
  AND EXISTS (SELECT 1 FROM core_ball b WHERE b.match_id = m.match_id)
ORDER BY m.match_id""").rows
    rows = rows[::max(1, len(rows) // 10)][:10]
    assert len(rows) == 10
    return rows[:n]


def test_every_dated_query_is_cut_at_the_match_date():
    rec = Recorder(warehouse())
    m = backtest_matches(1)[0]
    gi.get_gameplan_inputs(m[3], m[4], m[1], wh=rec)
    dated = [s for s in rec.sql if DATED.search(s)]
    assert dated and all(":before" in s for s in dated), [s[:120] for s in dated if ":before" not in s]


@pytest.mark.parametrize("k", range(10))
def test_backtest_match_has_no_leakage(k):
    wh = warehouse()
    match_id, date, team1, team2, venue = backtest_matches(10)[k]
    x = gi.get_gameplan_inputs(team2, venue, date, wh=wh)
    start = x["window"]["from"]
    for p in x["likely_xi"]["players"] + x["likely_xi"]["bench"]:
        assert p["last_played"] < date  # the XI comes from earlier matches only
    played_here = {r[0] for r in wh.query("SELECT DISTINCT batter_id FROM core_ball WHERE match_id = :m", {"m": match_id}).rows}
    checked = 0
    for b in x["batters"]:
        if not b["balls"]:
            continue
        before = wh.query("SELECT SUM(CASE WHEN is_ball_faced THEN 1 ELSE 0 END) FROM core_ball WHERE batter_id = :p "
                          "AND NOT is_super_over AND match_date < :d AND match_date >= :s",
                          {"p": b["player_id"], "d": date, "s": start}).scalar()
        assert b["balls"] == before, b["name"]
        if b["player_id"] in played_here:
            incl = wh.query("SELECT SUM(CASE WHEN is_ball_faced THEN 1 ELSE 0 END) FROM core_ball WHERE batter_id = :p "
                            "AND NOT is_super_over AND match_date <= :d AND match_date >= :s",
                            {"p": b["player_id"], "d": date, "s": start}).scalar()
            assert incl >= b["balls"]  # the match itself is not counted
            checked += 1
    assert x["venue"]["first_innings"]["innings"] == wh.query(
        "SELECT COUNT(*) FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id WHERE m.venue_id = :v "
        "AND s.innings_no = 1 AND NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result' AND m.match_date < :d",
        {"v": venue, "d": date}).scalar()


def test_shrinkage_low_sample_and_ranking():
    m = backtest_matches(1)[0]
    x = gi.get_gameplan_inputs(m[3], m[4], m[1], wh=warehouse())
    b = next(b for b in x["batters"] if b.get("weakest_vs_kind_phase"))
    for c in b["weakest_vs_kind_phase"]:
        base = 100.0 * b["runs"] / b["balls"]
        assert c["sr_shrunk"] == round(100.0 * (c["runs"] + 60 * base / 100) / (c["balls"] + 60), 1)
        assert c["low_sample"] == (c["balls"] < 30) and c["balls"] >= gi.MIN_CELL_BALLS
    gaps = [c["gap"] for c in b["weakest_vs_kind_phase"]]
    assert gaps == sorted(gaps)
    assert x["ms"] < 3000  # PRD: inputs under 3 s
