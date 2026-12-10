"""Game plan: inputs with no future data (PRD v2 4.4 leakage test on 10 backtest matches), shrinkage, likely XI and
batting order, the rule-based plan and its number check, the model-written plan and its checks, quota and run log (fake models)."""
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
        # the XI comes from earlier matches only (a squad player with no appearance yet has no date)
        assert p["last_played"] is None or p["last_played"] < date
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
    win = x["venue"]["window"]
    assert x["venue"]["first_innings"]["innings"] == win["innings"] == wh.query(
        "SELECT COUNT(*) FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id WHERE m.venue_id = :v "
        "AND s.innings_no = 1 AND NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result' AND m.match_date < :d "
        "AND m.match_date >= :s", {"v": venue, "d": date, "s": win["from"]}).scalar()
    # venue window: 5 seasons, widened only while under 20 innings (or until no older innings exist)
    assert win["seasons"] >= 5 and (win["innings"] >= 20 or win["innings"] == win["all_innings_before"])
    if win["seasons"] > 5:  # widened: one season less had under 20 innings
        assert gi._window(date, win["seasons"] - 1) > win["from"]
        assert wh.query("SELECT COUNT(*) FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id "
                        "WHERE m.venue_id = :v AND s.innings_no = 1 AND NOT s.is_super_over AND m.result IS DISTINCT "
                        "FROM 'no result' AND m.match_date < :d AND m.match_date >= :s",
                        {"v": venue, "d": date, "s": gi._window(date, win["seasons"] - 1)}).scalar() < 20
    for b in x["batters"]:
        if b.get("form"):
            assert b["form"]["evidence_id"] == f"form:{b['player_id']}" and b["form"]["as_of"] < date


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


# ---------------------------------------------------------------- likely XI and batting order (fix plan, Day 2 item 7)

def test_rcb_april_2026_xi_comes_from_the_squad_and_this_season():
    """RCB before 10 Apr 2026: Livingstone and Mayank Agarwal are not in the 2026 squad; Yash Dayal is in it but
    played none of RCB's 2026 matches before the date (8 of the last 10 were in 2025)."""
    xi = gi.get_likely_xi(39, "2026-04-10", wh=warehouse())
    ids = {p["player_id"] for p in xi["players"]}
    assert len(ids) == 11 and not ids & {1784, 25, 2519}  # Livingstone, MA Agarwal, Yash Dayal
    assert {"LS Livingstone", "MA Agarwal"} <= set(xi["not_in_squad"])
    assert xi["squad_source"].startswith("stg_ipl_squads") and not xi["retained_only"]
    assert {4196, 1330, 4491} <= ids  # Kohli, Salt, Patidar


def test_batting_order_is_from_the_first_ball_and_non_batters_go_last():
    wh = warehouse()
    xi = gi.get_likely_xi(39, "2026-04-10", wh=wh)
    order = xi["players"]
    top7 = order[:7]
    assert all(p["batting_innings"] > 0 for p in top7)
    did_not_bat = [p for p in order if not p["batting_innings"]]
    assert did_not_bat and order[-len(did_not_bat):] == did_not_bat  # e.g. Suyash Sharma: last, not top 7
    assert 3322 not in {p["player_id"] for p in top7}  # Suyash Sharma (a bowler who did not bat)
    positions = [p["usual_position"] for p in order if p["usual_position"] is not None]
    assert positions == sorted(positions)
    # The opener on strike at ball 1 of RCB's innings on 5 Apr 2026 is position 1 in that innings.
    tl, tp = gi._in("tm", gi.team_ids(wh, 39))
    first = wh.query("SELECT b.batter_id FROM core_ball b WHERE b.match_id = 5584 AND b.batting_team_id = 39 "
                     "ORDER BY b.over_no, b.ball_seq LIMIT 1").scalar()
    pos = gi.batting_positions(wh, tl, tp, "2026-04-10", n=1)
    assert pos[first] == [1]


def test_2027_squad_is_retained_players_only():
    xi = gi.get_likely_xi(32, "2027-03-24", wh=warehouse())
    assert xi["retained_only"] and "auction buys unknown" in xi["label"]
    squad = {r[0] for r in warehouse().query("SELECT player_id FROM stg_ipl_squads WHERE team_id = 32 AND "
                                             "season = 2027").rows}
    assert {p["player_id"] for p in xi["players"] + xi["bench"]} <= squad


def test_own_team_bowlers_are_read_by_kind_and_phase():
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", own_team_id=32, wh=warehouse())
    own = x["own"]
    assert own["team_id"] == 32 and own["bowlers"]
    for w in own["bowlers"]:
        assert w["evidence_id"] == f"own:bowl:{w['player_id']}"
        assert all(p["evidence_id"] == f"own:bowl:{w['player_id']}:{p['phase']}" and p["kind"] for p in w["by_phase"])
    ids = gi.evidence_ids(x)
    assert len(ids) == len(set(ids))


# ---------------------------------------------------------------- rule-based plan (fix plan, Day 2 item 6)

from app.gameplan import agent as ga  # noqa: E402
from app.gameplan import rules_plan as rp  # noqa: E402
from tests.test_stats_agent import FakeProvider  # noqa: E402

FIXTURES = [(32, 70, "2027-03-24", 22), (22, 70, "2026-05-01", 32), (39, 61, "2026-04-10", 30)]


def _inputs():
    m = backtest_matches(1)[0]
    return m, gi.get_gameplan_inputs(m[3], m[4], m[1], wh=warehouse())


@pytest.mark.parametrize("fx", FIXTURES + [None])
def test_every_plan_item_cites_evidence_that_exists_and_its_own_numbers(fx):
    if fx is None:
        _, x = _inputs()
    else:
        x = gi.get_gameplan_inputs(fx[0], fx[1], fx[2], own_team_id=fx[3], wh=warehouse())
    plan = rp.build_rules_plan(x)
    index = gi.evidence_index(x)
    types = {it["type"] for it in plan["items"]}
    assert {"weakness", "phase", "toss", "conditions"} <= types
    assert len({it["id"] for it in plan["items"]}) == len(plan["items"])
    for it in plan["items"]:
        assert it["text_source"] == "rules" and it["evidence"], it["id"]
        for e in it["evidence"]:
            assert e["cell_id"] in index, (it["id"], e["cell_id"])
            cell = index[e["cell_id"]]
            for k, v in e["numbers"].items():
                assert cell[k] == v, (it["id"], k)  # the numbers are the cell's own values
        assert rp.text_problems(it["text"], it) == [], (it["id"], it["text"])
    top = {b["player_id"] for b in x["batters"][:rp.TOP_ORDER]}
    for pid in top:  # every top-order batter has weakness items, or one "no clear weakness" item
        mine = [it for it in plan["items"] if it["type"] == "weakness" and it["player_id"] == pid]
        assert 1 <= len(mine) <= rp.MAX_WEAK


def test_weakness_and_threat_items_meet_the_thresholds():
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    plan = rp.build_rules_plan(x)
    index = gi.evidence_index(x)
    for it in plan["items"]:
        c = index[it["evidence"][0]["cell_id"]]
        if it["type"] == "weakness" and not it.get("no_clear_weakness"):
            assert c["balls"] >= 30
            assert c["delta"] <= -8 or c["outs_per_100_shrunk"] >= c["expected_outs_per_100"] + 1.5
        if it["type"] == "threat":
            assert c["balls"] >= 60 and c["delta"] <= -0.75
    for b in x["batters"][:rp.TOP_ORDER]:  # IPL-only cell preferred when both pass for the same kind and phase
        ipl = {(c["kind"], c["phase"]) for c in b["ipl_vs_kind_phase"] if any(rp.weak_reason(c))}
        for c in rp.weaknesses(b):
            assert (c["kind"], c["phase"]) not in ipl or c["scope"] == "ipl"
    toss = next(it for it in plan["items"] if it["type"] == "toss")
    t = x["venue"]["toss_chase"]
    d = x["venue"]["dew_night"]
    want = "bowl" if (t["results"] >= 15 and t["chase_win_pct"] >= 55) or (d["dew_likely_share"] or 0) >= 0.5 \
        else "bat"
    assert toss["call"] == want


def _plan_for(x, text=None, summary="Bowl first and attack their top order with the kinds below."):
    """A model submission made from the rules plan: every item cites its rules cells (always accepted)."""
    items = []
    for it in rp.build_rules_plan(x)["items"]:
        d = {"type": it["type"], "text": text or it["text"], "evidence_ids": [e["cell_id"] for e in it["evidence"]]}
        d.update({k: it[k] for k in ("player_id", "phase", "call") if it.get(k) is not None})
        if it.get("kinds"):
            d["kinds"] = it["kinds"]
        items.append(d)
    return {"summary": {"text": summary, "evidence_ids": ["venue:toss"]}, "items": items}


def test_a_model_item_with_an_id_or_an_uncited_number_is_dropped():
    x = gi.get_gameplan_inputs(39, 61, "2026-04-10", wh=warehouse())
    rules = rp.build_rules_plan(x)
    body = _plan_for(x)
    weak = next(i for i in body["items"] if i["type"] == "weakness" and "no clear weakness" not in i["text"])
    cell = gi.evidence_index(x)[weak["evidence_ids"][0]]
    name = next(b["name"] for b in x["batters"] if b["player_id"] == weak["player_id"])
    weak["text"] = f"{name} struggles here: adjusted strike rate {cell['sr_shrunk']} against {cell['expected_sr']}."
    toss = next(i for i in body["items"] if i["type"] == "toss")
    toss["text"] = "Bowl first at venue 61."  # the venue ID
    cond = next(i for i in body["items"] if i["type"] == "conditions")
    cond["text"] = f"Par is {cell['sr_shrunk']} runs."  # a number from a cell it does not cite
    r = ga.review_plan(body, x, rules)
    why = {k["id"]: " ".join(k["problems"]) for k in r.rejected}
    assert any("61 is an ID" in v for k, v in why.items() if "toss" in k)
    assert any("not in the cited cells" in v for k, v in why.items() if "conditions" in k)
    by_type = {}
    for it in r.plan["items"]:
        by_type.setdefault(it["type"], []).append(it)
    assert any(it["text"] == weak["text"] and it["text_source"] == "model" for it in by_type["weakness"])
    # the dropped toss and conditions items are filled from the rules plan, marked as code text
    assert [it["text_source"] for it in by_type["toss"]] == ["rules"] and r.plan["source"] == "mixed"
    assert r.plan["summary"]["text"].startswith("Bowl first") and r.plan["writer"] == "model"
    checker = ga.Checker(x)
    bad = [
        {**weak, "evidence_ids": ["venue:toss"]},  # a batter item must cite his own cell first
        {**weak, "text": weak["text"].replace(name.split()[-1], "Someone")},  # the player is not named
        {**weak, "text": weak["text"] + " On 2026-04-10."},  # a date
        {**weak, "evidence_ids": ["bat:999999:off-spin:2"]},  # an evidence ID that does not exist
        {**toss, "text": "Bowl first in 2026.", "evidence_ids": ["venue:toss"]},  # a year
        {**toss, "text": "Bowl first: their quicks bowl at 145 kph.", "evidence_ids": ["venue:toss"]},
    ]
    for raw in bad:
        assert checker.item(raw, 1)[0] is None, raw


def test_a_weakness_or_threat_must_cite_a_cell_that_shows_it():
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    checker = ga.Checker(x)
    b, c = next((b, c) for b in x["batters"] for c in b["weakest_vs_kind_phase"]
                if c["delta"] > 0 and c["outs_per_100_shrunk"] <= c["expected_outs_per_100"])
    text = f"{b['name']} is slow against {c['kind']}: adjusted strike rate {c['sr_shrunk']}."
    raw = {"type": "weakness", "player_id": b["player_id"], "evidence_ids": [c["evidence_id"]], "text": text}
    card, problems = checker.item(raw, 1)
    assert card is None and "below expected" in problems[0]
    raw["text"] = f"{b['name']}: no clear weakness; his adjusted strike rate is {c['sr_shrunk']} here."
    card, _ = checker.item(raw, 1)
    assert card is not None and card["no_clear_weakness"]
    w, ph = next((w, p) for w in x["bowlers"] for p in w["by_phase"] if p["delta"] > 0)
    raw = {"type": "threat", "player_id": w["player_id"], "evidence_ids": [ph["evidence_id"]],
           "text": f"{w['name']} has economy {ph['economy']} here."}
    assert checker.item(raw, 1)[0] is None
    raw = {"type": "phase", "phase": 2, "kinds": ["underarm"], "evidence_ids": [c["evidence_id"]], "text": "Bowl it."}
    assert "kinds must be" in checker.item(raw, 1)[1][0]


def test_too_few_items_that_pass_gives_no_plan():
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    body = _plan_for(x)
    body["items"] = body["items"][:ga.MIN_ITEMS - 1]
    r = ga.review_plan(body, x, rp.build_rules_plan(x))
    assert r.plan is None and not r.usable


def test_make_plan_with_fake_model_fixes_its_plan_once():
    m, x = _inputs()
    good = _plan_for(x)
    first = {**good, "items": [dict(i) for i in good["items"]]}
    first["items"][0]["text"] += " He made 99999 runs."
    p = FakeProvider([[("submit_plan", first)], [("submit_plan", good)]])
    r = ga.make_plan(m[3], m[4], m[1], p, inputs=x, labels={"opponent": "Them"})
    assert r.status == "ok" and r.submits == 2 and not r.rejected
    assert all(it["text_source"] == "model" for it in r.plan["items"]) and r.plan["summary"]
    assert p.chats[0]["tools"][0]["name"] == "submit_plan" and len(p.chats[0]["tools"]) == 1
    user = p.chats[0]["user"]
    assert "venue:toss" in user and '"opponent":"Them"' in user  # the model sees every cell with its ID
    assert m[1] not in user  # but not the match date
    fix = next(c for c in r.tool_calls if c.get("problems"))
    assert "99999" in fix["problems"][0]


def test_the_first_checked_plan_is_used_when_the_fix_turn_fails():
    m, x = _inputs()
    first = _plan_for(x)
    first["items"][0]["text"] += " He made 99999 runs."

    class Provider:
        name = "FAKE"

        def chat(self, role, **kw):
            inner = FakeProvider([[("submit_plan", first)]]).chat(role, **kw)

            class Chat:
                def step(self):
                    if inner.i >= 1:
                        raise ModelError("busy", kind="server", retryable=True)
                    return inner.step()

                def add_tool_results(self, results):
                    inner.add_tool_results(results)
            return Chat()

    r = ga.make_plan(m[3], m[4], m[1], Provider(), inputs=x, deadline_s=10)
    assert r.status == "ok" and r.error_kind is None and len(r.rejected) == 1
    assert "the first checked plan is used" in r.problems[-1]


def test_no_provider_gives_the_rules_plan():
    m, x = _inputs()
    r = ga.make_plan(m[3], m[4], m[1], None, inputs=x)
    assert r.status == "rules" and r.plan == r.rules_plan and r.turns == 0
    assert all(it["text_source"] == "rules" for it in r.plan["items"])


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
    monkeypatch.setattr(route, "LazyProvider", lambda: FakeProvider([[("submit_plan", _plan_for(x))]]))
    monkeypatch.setattr(route.llm, "configured", lambda: True)
    # analyst mode off, whatever the database says (L's item 6: the demo DB has it on, which adds a stage)
    real_get = route.appsettings.get
    monkeypatch.setattr(route.appsettings, "get",
                        lambda conn, key: False if key == "agent_gameplan_analyst" else real_get(conn, key))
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
    assert events[1]["model_used"] and events[1]["plan"]["items"]
    assert finished == ["ok"]


def test_gameplan_without_a_model_streams_the_rules_plan_and_keeps_the_quota(tx_client, monkeypatch):
    import json as _json

    from app.routers import gameplan as route
    from tests.conftest import make_user

    monkeypatch.setattr(route.llm, "configured", lambda: False)
    monkeypatch.setattr(route, "_finish", lambda *a, **k: None)
    make_user(tx_client.conn, "planner2@crease.test")
    h = {"X-Requested-With": "crease"}
    tx_client.post("/api/auth/signin", json={"email": "planner2@crease.test", "password": "test-password-1"}, headers=h)
    r = tx_client.post("/api/gameplan", json={"opponent": "CSK", "venue": "Wankhede", "date": "2026-05-01"}, headers=h)
    events = [_json.loads(line) for line in r.text.splitlines() if line.strip()]
    assert [e["stage"] for e in events] == ["inputs", "plan"]
    data = events[0]["data"]
    assert data["batters"] and data["bowlers"] and data["venue"]["first_innings"]["innings"] > 0
    assert all(len(b["weakest"]) <= 3 for b in data["batters"])
    assert not events[1]["model_used"] and "data-only" in events[1]["message"]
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

    def add(self, status, error, mode="game_plan", user=7, route="model"):
        return self.execute("INSERT INTO query_log (user_id, visitor_hash, route, mode, status, error_text) VALUES "
                            "(%(u)s, 'v', %(r)s, %(m)s, %(s)s, %(e)s) RETURNING query_id",
                            {"u": user, "r": route, "m": mode, "s": status, "e": error}).fetchone()["query_id"]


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
def fake_plan_api(monkeypatch, tmp_path):
    """POST /api/gameplan with no database and no model: query_log in DuckDB, a fake signed-in user, runs captured.
    Spend slots come from a private ledger (client.slots); the run cache is empty and in tmp_path."""
    import contextlib

    from fastapi.testclient import TestClient

    from app import accounts, runcache
    from app.ask import pipeline
    from app.config import settings
    from app.db import get_conn
    from app.llm import spend
    from app.main import app
    from app.routers import gameplan as route

    conn, runs, slots, late = DuckConn(), [], [], []
    ledger = spend.Ledger()

    def start_run(c, kind, tz, *, user_id=None, writer=None):
        slot = spend.RunSlot(ledger, kind, spend.RESERVE_USD[kind], lambda *a: late.append(a), user_id)
        ledger._slots.add(slot)
        slots.append(slot)
        return slot

    monkeypatch.setitem(settings(), "RUNCACHE_DIR", str(tmp_path))
    monkeypatch.delitem(settings(), "RUNCACHE", raising=False)
    runcache.clear_memory()
    monkeypatch.setattr(route.llm, "configured", lambda: True)
    monkeypatch.setattr(route.spend, "start_run", start_run)
    monkeypatch.setattr(route.pipeline, "_question_text_id", lambda *a, **k: 1)
    monkeypatch.setattr(route, "set_mode", lambda *a, **k: None)
    monkeypatch.setattr(route.pipeline, "reserve",
                        lambda c, user_id, *a, **k: (conn.add("failed", "in progress", user=user_id), 1))
    monkeypatch.setattr(route.pipeline, "_log", lambda c, qt, v, user_id, route_, status, **k:
                        conn.add(status, k.get("error"), user=user_id, route=route_))
    monkeypatch.setattr(route, "connection", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(route, "log_agent_run", lambda c, q, agent, model, usage, cost, calls, stop, ms:
                        runs.append({"query_id": q, "agent": agent, "model": model, "calls": calls, "stop": stop}))
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[accounts.require_user] = lambda: accounts.User(7, "planner@crease.test", "user")
    client = TestClient(app)
    client.conn, client.runs, client.route, client.pipeline = conn, runs, route, pipeline
    client.slots, client.ledger, client.late = slots, ledger, late
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_conn, None)
        app.dependency_overrides.pop(accounts.require_user, None)
        runcache.clear_memory()


def _post(api):
    import json as _json

    r = api.post("/api/gameplan", json={"opponent": "22", "venue": "70", "date": "2026-05-01"},
                 headers={"X-Requested-With": "crease"})
    return [_json.loads(line) for line in r.text.splitlines() if line.strip()]


def _assert_rules_plan_not_counted_and_saved(api, events, reason):
    import json as _json

    assert [e["stage"] for e in events] == ["inputs", "plan"], events
    plan = events[-1]
    assert plan["reason"] == reason and plan["counted"] is False and plan["model_used"] is False
    assert plan["plan"]["items"] and all(it["text_source"] == "rules" for it in plan["plan"]["items"])
    assert "data-only" in plan["message"]
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 0  # the plan was not counted
    assert len(api.runs) == 1
    head = api.runs[0]["calls"][0]
    assert head["record"] == "game_plan_run" and head["counted"] is False and head["reason"] == reason
    assert head["plan"]["items"] and len(head["inputs_digest"]) == 64 and head["evidence_ids"] > 20
    _json.dumps(api.runs[0]["calls"])  # the run log is whole JSON
    return head


@pytest.mark.parametrize("kind,retryable,said", [("server", True, "server error"),
                                                 ("daily_quota", False, "daily limit")])
def test_model_error_gives_the_rules_plan_without_quota_and_the_run_is_saved(fake_plan_api, monkeypatch, kind,
                                                                             retryable, said):
    api = fake_plan_api
    provider = RaisingProvider(kind, retryable)
    monkeypatch.setattr(api.route, "LazyProvider", lambda: provider)
    events = _post(api)
    head = _assert_rules_plan_not_counted_and_saved(api, events, kind)
    assert said in events[-1]["message"] and "not counted" in events[-1]["message"]
    assert "try again" not in events[-1]["message"].lower()
    # A server error on the first turn may use the fallback role (a new chat, nothing to restart); a quota error not.
    assert provider.roles == (["gameplan", "gameplan_fallback"] if retryable else ["gameplan"])
    run = api.runs[0]
    assert run["model"] == "none" and run["stop"] == f"model_error:{kind}" and head["error"]


def test_a_model_timeout_gives_the_rules_plan_without_quota(fake_plan_api, monkeypatch):
    api = fake_plan_api
    monkeypatch.setattr(api.route, "LazyProvider", lambda: SlowProvider())
    monkeypatch.setattr(api.route, "MODEL_DEADLINE_S", 0.3)
    events = _post(api)
    _assert_rules_plan_not_counted_and_saved(api, events, "timeout")
    assert api.runs[0]["stop"] == "model_error:timeout"


def test_no_model_key_gives_the_rules_plan_without_quota_and_the_run_is_saved(fake_plan_api, monkeypatch):
    api = fake_plan_api
    monkeypatch.setattr(api.route.llm, "configured", lambda: False)
    monkeypatch.setattr(api.route, "LazyProvider", lambda: pytest.fail("no model call without a key"))
    events = _post(api)
    _assert_rules_plan_not_counted_and_saved(api, events, "no_model")
    assert api.runs[0]["stop"] == "rules"
    row = api.conn.db.execute("SELECT route, status FROM query_log").fetchall()
    assert row == [("template", "ok")]  # logged, but never a model row


def test_a_rejected_model_plan_gives_the_rules_plan_without_quota(fake_plan_api, monkeypatch):
    api = fake_plan_api
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    bad = _plan_for(x, text="Team 22 at venue 70.")
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([[("submit_plan", bad)], [("submit_plan", bad)]]))
    events = _post(api)
    head = _assert_rules_plan_not_counted_and_saved(api, events, "rejected")
    assert head["rejected"] and not head["accepted"]


def test_a_checked_plan_counts_and_is_saved(fake_plan_api, monkeypatch):
    api = fake_plan_api
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([[("submit_plan", _plan_for(x))]]))
    events = _post(api)
    assert [e["stage"] for e in events] == ["inputs", "plan"], events
    assert events[0]["model"] is True  # the page shows the "Writing the plan" step with a counter
    assert all(c["below_expected"] for b in events[0]["data"]["batters"] for c in b["weakest"])
    assert events[1]["model_used"] and events[1]["counted"] and events[1]["message"] is None
    assert all(it["text_source"] == "model" for it in events[1]["plan"]["items"])
    assert events[1]["plan"]["writer"] == "model" and events[1]["plan"]["summary"]["text"]
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 1
    head = api.runs[0]["calls"][0]
    assert api.runs[0]["stop"] == "ok" and head["counted"] is True and head["plan"]["items"]


class SlowChat:
    def step(self):
        import time as _time

        _time.sleep(2)
        return ModelReply("end", "late", model="slow")

    def add_tool_results(self, results):
        pass


class SlowProvider:
    name = "SLOW"

    def chat(self, role, **kw):
        return SlowChat()


def test_a_slow_provider_is_cut_at_the_deadline():
    import time as _time

    m, x = _inputs()
    started = _time.monotonic()
    r = ga.make_plan(m[3], m[4], m[1], SlowProvider(), inputs=x, deadline_s=0.4)
    assert _time.monotonic() - started < 1.5
    assert r.status == "model_error" and r.error_kind == "timeout" and "0.4 s" in r.error
    assert r.plan == r.rules_plan and r.plan["items"]


def test_a_fallback_never_starts_the_conversation_again():
    """A server error after the first turn ends the run with a clear error; no second chat from the question."""
    m, x = _inputs()

    class Provider:
        name = "FAKE"

        def __init__(self):
            self.roles = []

        def chat(self, role, **kw):
            self.roles.append(role)
            inner = FakeProvider([[("search_evidence", {"query": "x"})]]).chat(role, **kw)  # not a plan tool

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
    assert r.turns == 1 and r.plan == r.rules_plan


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


# ---------------------------------------------------------------- Day 3: the page's helpers and the best-cell fix

def _cell(kind, phase, balls, delta, ipl=False):
    return {"evidence_id": gi.bat_cell_id(9, kind, phase, ipl), "scope": "ipl" if ipl else "all", "kind": kind,
            "phase": phase, "balls": balls, "runs": balls, "outs": 1, "sr": 120.0, "sr_shrunk": 130.0 + delta,
            "expected_sr": 130.0, "delta": delta, "below_expected": delta < 0, "outs_per_100_shrunk": 3.0,
            "expected_outs_per_100": 4.0, "low_sample": balls < 30}


def test_no_clear_weakness_cites_a_best_cell_with_30_balls():
    """Day 2 finding: a "no clear weakness" item cited a best match-up from 12 balls. The best cell now needs
    30 balls; with none, it is the cell with the most balls."""
    small = _cell("leg-spin", 2, 12, 40.0)  # the highest delta, but only 12 balls
    big = _cell("right-arm pace", 1, 45, 5.0)
    bigger_low = _cell("off-spin", 2, 80, 2.0)
    b = {"player_id": 9, "name": "A Batter", "evidence_id": "bat:9", "balls": 137,
         "weakest_vs_kind_phase": [small, big, bigger_low], "ipl_vs_kind_phase": []}
    [it] = rp.batter_items(b)
    assert it.get("no_clear_weakness") and it["evidence"][0]["cell_id"] == big["evidence_id"]
    assert "45 balls" in it["text"] and rp.text_problems(it["text"], it) == []
    b["weakest_vs_kind_phase"] = [small, _cell("off-spin", 3, 20, 1.0)]  # no cell has 30 balls: the most balls
    [it] = rp.batter_items(b)
    assert it["evidence"][0]["cell_id"] == gi.bat_cell_id(9, "off-spin", 3) and it["low_sample"]


def test_picker_options_list_ipl_teams_and_grounds():
    from app.routers import gameplan as route

    o = route.picker_options(warehouse())
    teams = {t["team_id"]: t["name"] for t in o["teams"] if t["group"] == "IPL"}  # W-16 adds national teams
    assert len(teams) == 10 and teams[22] == "Chennai Super Kings"
    assert teams[39] == "Royal Challengers Bengaluru" and 38 not in teams  # one row per franchise, latest name
    venues = {v["venue_id"]: v for v in o["venues"]}
    assert venues[70]["name"] == "Wankhede Stadium" and venues[70]["ipl_matches"] > 0
    assert [v["name"] for v in o["venues"]] == sorted(v["name"] for v in o["venues"])
    squads = {s["season"]: s["retained_only"] for s in o["squads"]}
    assert squads[2027] is True and squads[2026] is False


def test_an_id_from_the_picker_resolves_to_its_name():
    from fastapi import HTTPException

    from app.routers import gameplan as route

    assert route._resolve("22", "team") == (22, "Chennai Super Kings")
    assert route._resolve("70", "venue") == (70, "Wankhede Stadium")
    with pytest.raises(HTTPException) as e:
        route._resolve("9999999", "team")
    assert e.value.status_code == 400


def test_data_only_gives_the_rules_plan_without_quota_or_a_model_call(fake_plan_api, monkeypatch):
    import json as _json

    api = fake_plan_api
    monkeypatch.setattr(api.route, "LazyProvider", lambda: pytest.fail("no model call for a data-only plan"))
    r = api.post("/api/gameplan", json={"opponent": "22", "venue": "70", "date": "2026-05-01", "data_only": True},
                 headers={"X-Requested-With": "crease"})
    events = [_json.loads(line) for line in r.text.splitlines() if line.strip()]
    assert events[0]["model"] is False and events[0]["opponent"] == "Chennai Super Kings"
    _assert_rules_plan_not_counted_and_saved(api, events, "data_only")
    assert "asked for the data-only version" in events[-1]["message"]


def test_page_ids_match_players_on_cricsheet_key():
    from fastapi.testclient import TestClient

    from app.main import app
    from app.stats.duck import get_pages_conn

    key = warehouse().query("SELECT cricsheet_key FROM core_player WHERE player_id = 4196", {}).scalar()

    class PagesConn:  # the stat pages' players table: the same player under another ID
        def execute(self, sql, params):
            assert "%(k0)s" in sql and key in params.values()

            class R:
                def fetchall(self):
                    return [{"player_id": 3374, "cricsheet_key": key}]
            return R()

    app.dependency_overrides[get_pages_conn] = lambda: PagesConn()
    try:
        c = TestClient(app)
        assert c.get("/api/gameplan/page-ids?ids=4196").json() == {"ids": {"4196": 3374}}
        assert c.get("/api/gameplan/page-ids?ids=4196;DROP").status_code == 400
    finally:
        app.dependency_overrides.pop(get_pages_conn, None)


def _phase_cell(pid, kind, phase, balls, delta):
    return {"evidence_id": f"bat:{pid}:{kind}:{phase}", "kind": kind, "phase": phase, "balls": balls, "delta": delta,
            "sr_shrunk": 130.0 + delta, "expected_sr": 130.0, "low_sample": balls < 30}


def test_phase_plan_needs_60_balls_and_names_only_bowlers_who_beat_expected():
    from app.gameplan.rules_plan import phase_items
    batters = [{"player_id": 1, "name": "A Batter", "weakest_vs_kind_phase": [
        _phase_cell(1, "off-spin", 3, 14, -16.0), _phase_cell(1, "right-arm pace", 1, 90, -12.0)]}]
    own = {"bowlers": [
        {"name": "G Good", "by_phase": [{"evidence_id": "own:bowl:7:1", "phase": 1, "kind": "right-arm pace",
                                         "balls": 300, "economy": 7.0, "expected_economy": 8.0, "wickets": 9}]},
        {"name": "P Poor", "by_phase": [{"evidence_id": "own:bowl:8:1", "phase": 1, "kind": "right-arm pace",
                                         "balls": 400, "economy": 9.4, "expected_economy": 8.0, "wickets": 9}]}]}
    items = {i["id"]: i for i in phase_items(batters, own)}
    death = items["phase:3"]
    assert "no pick from the data" in death["text"] and death["low_sample"] and death["kinds"] == []
    pp = items["phase:1"]
    assert "G Good" in pp["text"] and "P Poor" not in pp["text"]
    own["bowlers"] = own["bowlers"][1:]
    pp = {i["id"]: i for i in phase_items(batters, own)}["phase:1"]
    assert "None of your right-arm pace bowlers beats the expected economy" in pp["text"]


# ---------------------------------------------------------------- analyst mode (Pranav, 5 Dec 2026): the model asks

def _fake_answers(monkeypatch, asked):
    from app.analyst import core

    def fake(question, provider, as_of=None):
        asked.append((question, as_of))
        return {"status": "answered", "text": f"Answer to: {question} Strike rate 101.5 in 40 balls.",
                "columns": ["sr", "balls"], "rows": [[101.5, 40]], "source": "stats agent", "cost_usd": 0.02,
                "usage": None, "models": ["fake-stats"]}
    monkeypatch.setattr(core, "run_question", fake)


def _analyst_script(x):
    b = next(b for b in x["batters"] if b.get("name"))
    q = f"How does {b['name']} do against leg-spin in the middle overs in the IPL since 2024?"
    good = _plan_for(x)
    good["items"].insert(0, {"type": "weakness", "player_id": b["player_id"], "evidence_ids": ["A1"],
                             "text": f"{b['name']} scores slowly against leg-spin: strike rate 101.5 in 40 balls."})
    return b, q, [[("ask", {"questions": [q, "Which bowlers took the most death-over wickets here?"]})],
                  [("submit_plan", good)]]


def test_analyst_mode_asks_its_own_questions_and_cites_the_answers(monkeypatch):
    m, x = _inputs()
    asked, events = [], []
    _fake_answers(monkeypatch, asked)
    b, q, script = _analyst_script(x)
    p = FakeProvider(script)
    r = ga.make_plan(m[3], m[4], m[1], p, inputs=x, analyst_mode=True, emit=events.append, deadline_s=20)
    assert r.status == "ok", r.problems
    assert [a[0] for a in asked] == [q, "Which bowlers took the most death-over wickets here?"]
    assert all(a[1] == m[1] for a in asked)  # a past match: the questions use only matches before its date
    first = r.plan["items"][0]
    assert first["text_source"] == "model" and first["evidence"][0]["question"] == q
    assert [s["id"] for s in r.questions] == ["A1", "A2"] and r.plan["questions"][0]["question"] == q
    assert r.cost_usd >= 0.04 and "fake-stats" in r.models  # the sub-questions are counted in the cost
    assert [e["stage"] for e in events][:4] == ["ask", "ask", "answer", "answer"] and events[-1]["stage"] == "checking"
    assert [t["name"] for t in p.chats[0]["tools"]] == ["ask", "submit_plan"]
    assert "ask" in " ".join(p.chats[0]["system"])


def test_analyst_answer_must_be_about_the_player_and_the_budget_stops_questions(monkeypatch):
    m, x = _inputs()
    _fake_answers(monkeypatch, [])
    from app.analyst import core

    sources, budget = core.Sources(), core.Budget(max_questions=1)
    tool = core.ask_tool(None, sources, budget)
    out = tool.fn(None, questions=["How many sixes at this ground?", "Second question"])
    assert len(out["answers"]) == 1 and out["not_asked"] == ["Second question"]
    assert "no questions left" in tool.fn(None, questions=["Third"])["error"]
    b = next(b for b in x["batters"] if b.get("name"))
    raw = {"type": "weakness", "player_id": b["player_id"], "evidence_ids": ["A1"],
           "text": f"{b['name']} scores at 101.5 against leg-spin."}
    card, problems = ga.Checker(x, sources).item(raw, 1)
    assert card is None and "must be about" in problems[0]  # A1 asked about sixes, not this batter
    assert ga.Checker(x, sources).evidence(["A9"])[1]  # an answer that does not exist


def test_the_analyst_switch_streams_questions_before_the_plan(fake_plan_api, monkeypatch):
    api = fake_plan_api
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    _fake_answers(monkeypatch, [])
    _, _, script = _analyst_script(x)
    real_get = api.route.appsettings.get
    monkeypatch.setattr(api.route.appsettings, "get",
                        lambda c, k: True if k == "agent_gameplan_analyst" else real_get(c, k))
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider(script))
    events = _post(api)
    stages = [e["stage"] for e in events]
    assert stages[0] == "inputs" and events[0]["analyst"] is True and stages[-1] == "plan"
    assert "ask" in stages and "answer" in stages and stages.index("answer") < stages.index("plan")
    assert events[-1]["model_used"] and len(events[-1]["questions"]) == 2
    head = api.runs[0]["calls"][0]
    assert head["counted"] is True and len(head["questions"]) == 2


def test_units_and_method_limits_are_not_data_numbers():
    """5 Dec smoke test: 'per 100 balls' and 'the 30-ball line' (30 is also KKR's team ID) cost a fix turn."""
    item = {"evidence": [{"numbers": {"outs_per_100_shrunk": 11.1, "balls": 36, "outs": 4}}]}
    ok = "4 dismissals in 36 balls, 11.1 outs per 100 balls; above the 30-ball line and at least 60 balls overall."
    assert rp.text_problems(ok, item, banned={30.0}) == []
    assert rp.text_problems("He faced 30 balls.", item, banned={30.0}) == ["30 is an ID or a date part"]
    assert rp.text_problems("Strike rate 100 in 36 balls.", item) == ["100 is not in this item's evidence"]
