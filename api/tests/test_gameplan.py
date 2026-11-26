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


# ---------------------------------------------------------------- agent and plan check (fake model)

from app.gameplan import agent as ga  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402
from tests.test_stats_agent import FakeProvider  # noqa: E402


def _inputs():
    m = backtest_matches(1)[0]
    return m, gi.get_gameplan_inputs(m[3], m[4], m[1], wh=warehouse())


def good_plan(x):
    b = next(b for b in x["batters"] if b.get("weakest_vs_kind_phase"))
    c = b["weakest_vs_kind_phase"][0]
    v = x["venue"]
    bowler = x["bowlers"][0]
    return {
        "summary": f"Attack {b['name']} with {c['kind']}.",
        "batters": [{"player_id": b["player_id"], "name": b["name"], "plan": "Use this matchup early.",
                     "weaknesses": [{"finding": f"Strike rate {c['sr_shrunk']} (shrunk) against {c['kind']} vs league "
                                                f"{c['league_sr']}, {c['balls']} balls.", "kind": c["kind"],
                                     "phase": c["phase"], "balls": c["balls"], "sr_shrunk": c["sr_shrunk"],
                                     "league_sr": c["league_sr"], "low_sample": c["low_sample"]}]}],
        "bowler_threats": [{"player_id": bowler["player_id"], "name": bowler["name"],
                            "finding": f"Economy {bowler['economy']} in {bowler['balls']} balls."}],
        "bowling_plan": [{"phase": 1, "plan": "New-ball pace."}],
        "toss": {"call": "bowl", "reason": f"Chasing sides won {v['toss_chase']['chase_wins']} of "
                                           f"{v['toss_chase']['results']} here."},
        "conditions": f"Average first innings {v['first_innings']['avg_first_innings']}.",
        "caveats": ["Likely XI from recent matches; no availability data."],
    }


def test_good_plan_passes_and_bad_plans_are_sent_back():
    m, x = _inputs()
    ctx = ToolContext(allowed=frozenset())
    ctx.calls.append(ga.ToolCall("get_gameplan_inputs", {}, x, False, 1))
    plan = good_plan(x)
    assert ga.check_plan(plan, x, ctx) == []
    import copy
    bad = copy.deepcopy(plan)
    bad["batters"][0]["weaknesses"][0]["balls"] += 7
    assert any("balls" in p for p in ga.check_plan(bad, x, ctx))
    bad = copy.deepcopy(plan)
    bad["batters"][0]["weaknesses"][0]["low_sample"] = not plan["batters"][0]["weaknesses"][0]["low_sample"]
    assert any("low_sample" in p for p in ga.check_plan(bad, x, ctx))
    bad = copy.deepcopy(plan)
    bad["batters"][0]["player_id"] = 999999
    assert any("likely XI" in p for p in ga.check_plan(bad, x, ctx))
    bad = copy.deepcopy(plan)
    bad["summary"] = "He bowls at 145 kph and averages 37.77 runs."
    probs = ga.check_plan(bad, x, ctx)
    assert any("speeds" in p for p in probs) and any("numbers" in p for p in probs)
    bad = copy.deepcopy(plan)
    bad["conditions"] = "Measured dew at the ground will help the chase."
    assert any("reanalysis" in p for p in ga.check_plan(bad, x, ctx))


def test_make_plan_with_fake_model_and_future_text_is_dropped():
    m, x = _inputs()
    plan = good_plan(x)

    def search(res):
        return [("search_evidence", {"query": "match report preview", "doc_types": ["story"], "k": 5})]

    def submit(res):
        hits = res["search_evidence"][-1]["hits"]
        assert all(str(h["meta"].get("date") or "")[:10] < m[1] for h in hits)
        return [("submit_plan", plan)]
    r = ga.make_plan(m[3], m[4], m[1], FakeProvider([search, submit]), inputs=x)
    assert r.status == "ok" and r.plan["batters"][0]["weaknesses"], r.problems


def test_gameplan_endpoint_needs_sign_in():
    from fastapi.testclient import TestClient

    from app.main import app

    r = TestClient(app).post("/api/gameplan", json={"opponent": "CSK", "venue": "Wankhede", "date": "2026-05-01"},
                             headers={"X-Requested-With": "crease"})
    assert r.status_code == 401


def test_gameplan_endpoint_streams_inputs_then_a_checked_plan(tx_client, monkeypatch):
    import json as _json

    from app.routers import gameplan as route
    from tests.conftest import make_user

    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())  # CSK at Wankhede
    plan = good_plan(x)
    monkeypatch.setattr(route, "LazyProvider", lambda: FakeProvider([[("submit_plan", plan)]]))
    monkeypatch.setattr(route.llm, "configured", lambda: True)
    finished = []  # the stream logs on its own pooled connection, which cannot see this test's rows
    monkeypatch.setattr(route, "_finish", lambda *a, **k: finished.append(a[1]))
    make_user(tx_client.conn, "planner@crease.test")
    h = {"X-Requested-With": "crease"}
    assert tx_client.post("/api/auth/signin", json={"email": "planner@crease.test", "password": "test-password-1"},
                          headers=h).status_code == 200
    r = tx_client.post("/api/gameplan", json={"opponent": "CSK", "venue": "Wankhede", "date": "2026-05-01"}, headers=h)
    events = [_json.loads(line) for line in r.text.splitlines() if line.strip()]
    assert [e["stage"] for e in events] == ["inputs", "plan"], events
    assert events[0]["opponent"] == "Chennai Super Kings" and len(events[0]["likely_xi"]) == 11
    assert events[1]["plan"]["batters"][0]["weaknesses"]
    assert finished == ["ok"]


def test_gameplan_without_a_model_streams_the_data_and_keeps_the_quota(tx_client, monkeypatch):
    import json as _json

    from app.routers import gameplan as route
    from tests.conftest import make_user

    monkeypatch.setattr(route.llm, "configured", lambda: False)
    make_user(tx_client.conn, "planner2@crease.test")
    h = {"X-Requested-With": "crease"}
    tx_client.post("/api/auth/signin", json={"email": "planner2@crease.test", "password": "test-password-1"}, headers=h)
    r = tx_client.post("/api/gameplan", json={"opponent": "CSK", "venue": "Wankhede", "date": "2026-05-01"}, headers=h)
    events = [_json.loads(line) for line in r.text.splitlines() if line.strip()]
    assert [e["stage"] for e in events] == ["inputs", "no_model"]
    data = events[0]["data"]
    assert data["batters"] and data["bowlers"] and data["venue"]["first_innings"]["innings"] > 0
    assert all(len(b["weakest"]) <= 3 for b in data["batters"])
    assert tx_client.get("/api/auth/me").json()["game_plans"]["used"] == 0