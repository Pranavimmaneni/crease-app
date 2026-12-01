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
        # 60-ball prior toward expected SR x the batter's own index (values in the cell are rounded to 0.1)
        assert abs(c["prior_sr"] - c["expected_sr"] * b["sr_index"]) <= 0.25
        assert abs(c["sr_shrunk"] - 100.0 * (c["runs"] + 60 * c["prior_sr"] / 100) / (c["balls"] + 60)) <= 0.06
        assert abs(c["delta"] - (c["sr_shrunk"] - c["expected_sr"])) <= 0.11
        assert c["below_expected"] == (c["delta"] < 0) and c["league_sr"] == c["expected_sr"]
        assert c["low_sample"] == (c["balls"] < 30) and c["balls"] >= gi.MIN_CELL_BALLS
    gaps = [c["delta"] for c in b["weakest_vs_kind_phase"]]
    assert gaps == sorted(gaps)
    for b in x["batters"]:
        for c in b.get("ipl_vs_kind_phase", []):
            assert c["balls"] >= gi.IPL_MIN_BALLS and c["scope"] == "ipl" and c["evidence_id"].endswith(":ipl")
    assert x["ms"] < 3000  # PRD: inputs under 3 s


# ---------------------------------------------------------------- agent and plan check (fake model)

from app.gameplan import agent as ga  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402
from tests.test_stats_agent import FakeProvider  # noqa: E402


def _inputs():
    m = backtest_matches(1)[0]
    return m, gi.get_gameplan_inputs(m[3], m[4], m[1], wh=warehouse())


def good_plan(x):
    b = next(b for b in x["batters"] if any(c["below_expected"] for c in b.get("weakest_vs_kind_phase", [])))
    c = b["weakest_vs_kind_phase"][0]
    v = x["venue"]
    bowler = x["bowlers"][0]
    return {
        "summary": f"Attack {b['name']} with {c['kind']}.",
        "batters": [{"player_id": b["player_id"], "name": b["name"], "plan": "Use this matchup early.",
                     "weaknesses": [{"finding": f"Strike rate {c['sr_shrunk']} (shrunk) against {c['kind']} vs league "
                                                f"{c['league_sr']}, {c['balls']} balls.",
                                     "evidence_id": c["evidence_id"], "kind": c["kind"],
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

# ---------------------------------------------------------------- evidence IDs and expected rates (fix plan, 1 Dec)

def test_every_input_group_has_a_unique_evidence_id():
    for m in backtest_matches(10)[::3]:
        x = gi.get_gameplan_inputs(m[3], m[4], m[1], wh=warehouse())
        ids = gi.evidence_ids(x)
        assert ids and len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1][:5]
        assert x["likely_xi"]["evidence_id"].startswith("xi:")
        for key, want in (("first_innings", "venue:first_inns"), ("toss_chase", "venue:toss"), ("dew_night", "venue:dew")):
            assert x["venue"][key]["evidence_id"] == want
        for b in x["batters"]:
            assert b["evidence_id"] == f"bat:{b['player_id']}"
            for c in b.get("weakest_vs_kind_phase", []) + b.get("ipl_vs_kind_phase", []):
                assert c["evidence_id"] == gi.bat_cell_id(b["player_id"], c["kind"], c["phase"], c["scope"] == "ipl")
                assert " " not in c["evidence_id"] and isinstance(c["below_expected"], bool)
        for w in x["bowlers"]:
            assert w["evidence_id"] == f"bowl:{w['player_id']}"
            assert [p["evidence_id"] for p in w["by_phase"]] == [f"bowl:{w['player_id']}:{p['phase']}"
                                                                 for p in w["by_phase"]]
            assert all(h["evidence_id"] == f"bowl:{w['player_id']}:hand:{h['hand']}" for h in w["vs_hand"])
        assert set(gi.evidence_index(x)) == set(ids)


class MemWarehouse:
    """A tiny in-memory DuckDB warehouse (core_ball only) that takes :name parameters like the real one."""
    backend = "duckdb"

    def __init__(self):
        import duckdb

        self.con = duckdb.connect()
        self.con.execute("""CREATE TABLE core_ball (batter_id BIGINT, bowler_id BIGINT, competition_id BIGINT,
            season_key VARCHAR, match_date VARCHAR, bowl_kind VARCHAR, phase BIGINT, runs_batter BIGINT,
            is_ball_faced BOOLEAN, is_legal BOOLEAN, bowler_runs BIGINT, bowler_wickets BIGINT, is_super_over BOOLEAN,
            player_out_id BIGINT, wicket_kind VARCHAR, batter_hand VARCHAR)""")

    def add(self, batter, comp, season, date, balls, runs, kind="right-arm pace", phase=3):
        q, rem = divmod(runs, balls)
        self.con.execute("""INSERT INTO core_ball SELECT $b, 900, $c, $s, $d, $k, $p,
            CASE WHEN i < $rem THEN $q + 1 ELSE $q END, true, true, CASE WHEN i < $rem THEN $q + 1 ELSE $q END, 0,
            false, NULL, NULL, 'R' FROM range($n) t(i)""",
                         {"b": batter, "c": comp, "s": season, "d": date, "k": kind, "p": phase, "rem": rem, "q": q,
                          "n": balls})

    def query(self, sql, params=None, **kw):
        from app.data.sqltext import to_backend_params
        from app.data.warehouse import QueryResult

        cur = self.con.cursor()
        cur.execute(to_backend_params(sql, "duckdb"), params or {})
        return QueryResult([d[0] for d in cur.description], [list(r) for r in cur.fetchall()])


def test_expected_rate_uses_the_same_competition_and_season():
    """Batter 1 faces right-arm pace at the death only in the IPL. Pooled with T20Is the league rate is 135.3 and
    he looks strong at SR 150; against the IPL rate (178.3) he is below expected. Balls after the date are out."""
    wh = MemWarehouse()
    wh.add(1, 2, "2025", "2025-04-10", 40, 60)  # the batter: IPL only
    wh.add(2, 2, "2025", "2025-04-11", 1000, 1800)  # the rest of the IPL
    wh.add(3, 1, "2025", "2025-06-01", 3000, 3600)  # T20Is
    wh.add(4, 2, "2025", "2025-04-12", 20, 30)  # batter 4: half IPL, half T20I
    wh.add(4, 1, "2025", "2025-06-02", 20, 30)
    wh.add(2, 2, "2025", "2025-07-01", 500, 2000)  # after the match date: must not count
    out = gi._batter_cells(wh, [1, 4], "2025-06-15", "2022-06-15")
    ipl = 100.0 * (60 + 1800 + 30) / (40 + 1000 + 20)
    t20i = 100.0 * (3600 + 30) / (3000 + 20)
    pooled = 100.0 * (60 + 1800 + 30 + 3600 + 30) / (40 + 1000 + 20 + 3000 + 20)
    c = out[1]["weakest_vs_kind_phase"][0]
    assert c["evidence_id"] == "bat:1:right-arm-pace:3" and c["expected_sr"] == round(ipl, 1) == 178.3
    assert round(pooled, 1) == 135.3 and c["sr"] == 150.0 > pooled
    assert c["below_expected"] and c["sr_shrunk"] == 150.0  # one cell: his own level in context is his SR
    assert c["delta"] == round(150.0 - ipl, 1)
    ipl_cell = out[1]["ipl_vs_kind_phase"][0]  # 40 IPL balls >= 30: an IPL-only cell too
    assert ipl_cell["evidence_id"] == "bat:1:right-arm-pace:3:ipl" and ipl_cell["expected_sr"] == 178.3
    c4 = out[4]["weakest_vs_kind_phase"][0]
    assert c4["expected_sr"] == round((20 * ipl + 20 * t20i) / 40, 1)  # ball-weighted over his contexts
    assert out[4]["ipl_vs_kind_phase"] == []  # 20 IPL balls < 30
    lg = gi.league_rates(wh, "2025-06-15", "2022-06-15")
    assert lg[(2, "2025", "right-arm pace", 3)]["balls"] == 1060  # the July balls are not read


def test_ipl_death_pace_expected_rate_is_the_ipl_rate():
    """Fix plan check: IPL 2024-26 right-arm pace at the death is far above the all-competition rate."""
    lg = gi.league_rates(warehouse(), "2027-03-24", "2024-03-24")
    ipl = [v for k, v in lg.items() if k[0] == gi.IPL_COMPETITION_ID and k[2] == "right-arm pace" and k[3] == 3]
    every = [v for k, v in lg.items() if k[2] == "right-arm pace" and k[3] == 3]

    def sr(rows):
        return 100.0 * sum(r["runs"] for r in rows) / sum(r["balls"] for r in rows)
    assert 165 < sr(ipl) < 180 and sr(every) < 155


def test_weakness_must_be_below_expected():
    import copy

    m, x = _inputs()
    ctx = ToolContext(allowed=frozenset())
    ctx.calls.append(ga.ToolCall("get_gameplan_inputs", {}, x, False, 1))
    plan = good_plan(x)
    above = [(b, c) for b in x["batters"] for c in b.get("weakest_vs_kind_phase", [])
             if not c["below_expected"] and c["outs_per_100_shrunk"] <= c["expected_outs_per_100"]]
    assert above
    b, c = above[0]
    bad = copy.deepcopy(plan)
    bad["batters"][0].update({"player_id": b["player_id"], "name": b["name"]})
    bad["batters"][0]["weaknesses"][0].update({k: c[k] for k in ("evidence_id", "kind", "phase", "balls",
                                                                 "sr_shrunk", "league_sr", "low_sample")})
    bad["batters"][0]["weaknesses"][0]["finding"] = "See the cell."
    assert any("not below expected" in p for p in ga.check_plan(bad, x, ctx))
    bad = copy.deepcopy(plan)
    bad["batters"][0]["weaknesses"][0]["evidence_id"] = "bat:999999:right-arm-pace:3"
    assert any("evidence_id" in p for p in ga.check_plan(bad, x, ctx))


# ---------------------------------------------------------------- quota and reliability (fake providers, no network)

from app.llm.base import ModelError, ModelReply  # noqa: E402


class RaisingProvider:
    """Every chat fails on its first turn with the given model error."""
    name = "FAKE"

    def __init__(self, kind, retryable):
        self.kind, self.retryable, self.roles = kind, retryable, []

    def chat(self, role, **kw):
        self.roles.append(role)
        provider = self

        class Chat:
            def step(self):
                raise ModelError(f"fake {provider.kind}", kind=provider.kind, retryable=provider.retryable)

            def add_tool_results(self, results):
                pass
        return Chat()


class DuckConn:
    """query_log in an in-memory DuckDB, behind the small part of the psycopg API the pipeline uses."""

    def __init__(self):
        import duckdb

        self.db = duckdb.connect()
        self.db.execute("CREATE SEQUENCE q START 1")
        self.db.execute("""CREATE TABLE query_log (query_id BIGINT DEFAULT nextval('q'), user_id INTEGER,
            visitor_hash VARCHAR, route VARCHAR, mode VARCHAR DEFAULT 'stats', status VARCHAR, error_text VARCHAR,
            sql_text VARCHAR, rows_returned INTEGER, latency_ms INTEGER, created_at TIMESTAMPTZ DEFAULT now())""")

    def execute(self, sql, params=None):
        import re as _re

        names = _re.findall(r"%\((\w+)\)s", sql)
        cur = self.db.cursor()
        cur.execute(_re.sub(r"%\((\w+)\)s", r"$\1", sql), {k: (params or {})[k] for k in set(names)})

        class Result:
            def fetchone(self):
                row = cur.fetchone()
                return None if row is None else dict(zip([d[0] for d in cur.description], row))
        return Result()

    def transaction(self):
        import contextlib

        return contextlib.nullcontext()

    def add(self, status, error, mode="game_plan", user=7):
        return self.execute("INSERT INTO query_log (user_id, visitor_hash, route, mode, status, error_text) VALUES "
                            "(%(u)s, 'v', 'model', %(m)s, %(s)s, %(e)s) RETURNING query_id",
                            {"u": user, "m": mode, "s": status, "e": error}).fetchone()["query_id"]


def test_quota_skips_game_plans_that_failed_on_our_side():
    from app.ask import pipeline

    conn = DuckConn()
    conn.add("ok", None)  # a plan the user got: counts
    conn.add("failed", "in progress")  # running now: counts, so two plans at once cannot pass the limit
    conn.add("failed", "plan check failed")  # an old row with no mark: counts
    conn.add("failed", pipeline.NOT_COUNTED + "daily_quota: Gemini call failed")  # free
    conn.add("time_limit", pipeline.NOT_COUNTED + "timeout: the plan model did not finish within 45 s")  # free
    conn.add("failed", "model: server", mode="stats")  # an Ask row: not a game plan
    assert pipeline.quota_used(conn, 7, kind="game_plan") == 3
    assert pipeline.quota_used(conn, 7, kind="ask") == 1
    assert pipeline.quota_used(conn, 8, kind="game_plan") == 0


@pytest.fixture
def fake_plan_api(monkeypatch):
    """POST /api/gameplan with no database and no model: query_log in DuckDB, a fake signed-in user, runs captured."""
    import contextlib

    from fastapi.testclient import TestClient

    from app import accounts
    from app.ask import pipeline
    from app.db import get_conn
    from app.main import app
    from app.routers import gameplan as route

    conn, runs = DuckConn(), []
    monkeypatch.setattr(route.llm, "configured", lambda: True)
    monkeypatch.setattr(route.appsettings, "cap_reached", lambda *a, **k: False)
    monkeypatch.setattr(route.pipeline, "_question_text_id", lambda *a, **k: 1)
    monkeypatch.setattr(route, "set_mode", lambda *a, **k: None)
    monkeypatch.setattr(route.pipeline, "reserve",
                        lambda c, user_id, *a, **k: (conn.add("failed", "in progress", user=user_id), 1))
    monkeypatch.setattr(route, "connection", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(route, "log_agent_run", lambda c, q, agent, model, usage, cost, calls, stop, ms:
                        runs.append({"query_id": q, "agent": agent, "model": model, "calls": calls, "stop": stop}))
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[accounts.require_user] = lambda: accounts.User(7, "planner@crease.test", "user")
    client = TestClient(app)
    client.conn, client.runs, client.route, client.pipeline = conn, runs, route, pipeline
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_conn, None)
        app.dependency_overrides.pop(accounts.require_user, None)


@pytest.mark.parametrize("kind,retryable,said", [("server", True, "server error"),
                                                 ("daily_quota", False, "daily limit")])
def test_model_error_does_not_use_the_quota_and_the_run_is_saved(fake_plan_api, monkeypatch, kind, retryable, said):
    import json as _json

    api = fake_plan_api
    provider = RaisingProvider(kind, retryable)
    monkeypatch.setattr(api.route, "LazyProvider", lambda: provider)
    r = api.post("/api/gameplan", json={"opponent": "22", "venue": "70", "date": "2026-05-01"},
                 headers={"X-Requested-With": "crease"})
    events = [_json.loads(line) for line in r.text.splitlines() if line.strip()]
    assert [e["stage"] for e in events] == ["inputs", "error"], events
    err = events[-1]
    assert err["reason"] == kind and err["counted"] is False and said in err["message"]
    assert "not counted" in err["message"] and "try again" not in err["message"].lower()
    # A server error on the first turn may use the fallback role (a new chat, nothing to restart); a quota error not.
    assert provider.roles == (["gameplan", "gameplan_fallback"] if retryable else ["gameplan"])
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 0  # the plan was not counted
    assert len(api.runs) == 1
    run = api.runs[0]
    assert run["agent"] == "game_plan" and run["model"] == "none" and run["stop"] == f"model_error:{kind}"
    head = run["calls"][0]
    assert head["record"] == "game_plan_run" and head["counted"] is False and head["reason"] == kind
    assert head["error"] and len(head["inputs_digest"]) == 64 and head["evidence_ids"] > 20
    _json.dumps(run["calls"])  # the run log is whole JSON


def test_a_checked_plan_counts_and_is_saved(fake_plan_api, monkeypatch):
    import json as _json

    api = fake_plan_api
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([[("submit_plan", good_plan(x))]]))
    r = api.post("/api/gameplan", json={"opponent": "22", "venue": "70", "date": "2026-05-01"},
                 headers={"X-Requested-With": "crease"})
    events = [_json.loads(line) for line in r.text.splitlines() if line.strip()]
    assert [e["stage"] for e in events] == ["inputs", "plan"], events
    assert all(c["below_expected"] for b in events[0]["data"]["batters"] for c in b["weakest"])
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 1
    head = api.runs[0]["calls"][0]
    assert api.runs[0]["stop"] == "ok" and head["counted"] is True and head["plan"]["batters"]


def test_a_slow_provider_is_cut_at_the_deadline():
    import time as _time

    class SlowChat:
        def step(self):
            _time.sleep(2)
            return ModelReply("end", "late", model="slow")

        def add_tool_results(self, results):
            pass

    class SlowProvider:
        name = "SLOW"

        def chat(self, role, **kw):
            return SlowChat()

    m, x = _inputs()
    started = _time.monotonic()
    r = ga.make_plan(m[3], m[4], m[1], SlowProvider(), inputs=x, deadline_s=0.4)
    assert _time.monotonic() - started < 1.5
    assert r.status == "model_error" and r.error_kind == "timeout" and "0.4 s" in r.error


def test_a_fallback_never_starts_the_conversation_again():
    """A server error after the first turn ends the run with a clear error; no second chat from the question."""
    m, x = _inputs()
    bad = good_plan(x)
    bad["summary"] = "He averages 37.77."  # fails the number check, so the model gets one more turn

    class Provider:
        name = "FAKE"

        def __init__(self):
            self.roles = []

        def chat(self, role, **kw):
            self.roles.append(role)
            inner = FakeProvider([[("submit_plan", bad)]]).chat(role, **kw)

            class Chat:
                def step(self):
                    if inner.i >= 1:
                        raise ModelError("busy", kind="server", retryable=True)
                    return inner.step()

                def add_tool_results(self, results):
                    inner.add_tool_results(results)
            return Chat()

    p = Provider()
    r = ga.make_plan(m[3], m[4], m[1], p, inputs=x, deadline_s=10)
    assert p.roles == ["gameplan"] and r.status == "model_error" and r.error_kind == "server"
    assert r.turns == 1 and r.draft == bad and any(c["tool"] == "submit_plan" for c in r.tool_calls)


def test_gemini_retries_fit_inside_the_deadline_and_a_busy_chat_does_not_restart(monkeypatch):
    from google.genai import types

    from app.config import settings
    from app.llm import gemini_provider as gp
    from app.llm.base import RoleConfig

    class Busy(Exception):
        code = 503

    class Client:
        def __init__(self):
            self.seen = []
            self.models = self

        def generate_content(self, *, model, contents, config):
            self.seen.append((model, len(contents)))
            raise Busy("high demand")

    clock, waits = [0.0], []

    def sleep(s):
        waits.append(s)
        clock[0] += s

    with pytest.raises(ModelError) as e:
        gp._call(Client(), "m", "x", None, sleep=sleep, deadline=45.0, clock=lambda: clock[0])
    assert sum(gp.RETRY_5XX) > 45 and waits == [2, 5, 10] and clock[0] <= 45  # the 30 s wait does not fit
    assert e.value.kind == "server" and "deadline" in str(e.value)
    monkeypatch.delitem(settings(), "GEMINI_FALLBACK_MODEL", raising=False)
    monkeypatch.setattr(gp, "RETRY_5XX", ())
    c = Client()
    chat = gp.GeminiChat(c, RoleConfig(gp.STRONG_MODEL, "high", 100), ["sys"], [], "question")
    chat.allow_restart = False
    chat.contents.append(types.Content(role="model", parts=[types.Part(text="a turn")]))
    with pytest.raises(ModelError) as e:
        chat.step()
    assert c.seen == [(gp.STRONG_MODEL, 2)] and "may not start again" in str(e.value)
