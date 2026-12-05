"""Auction agent (app/analyst/auction.py): the facts, the free tools, the plan checks, a fake-model run and the
assistant endpoint. No real model: a fake provider plays a script; the Ask sub-questions are faked."""
import json

import pytest

from app.analyst import auction as aa
from app.analyst import core
from app.auction import plans as plans_mod
from app.auction import pool as pool_mod
from tests.test_stats_agent import FakeProvider
from tests.warehouse_fixture import needs_warehouse

pytestmark = needs_warehouse
HEAD, ABHISHEK = 378, 5441


@pytest.fixture(scope="module")
def pool():
    return pool_mod.derived_pool()


@pytest.fixture(scope="module")
def world(pool):
    return aa.load_world("SRH", pool)


def _tools(w):
    return {t.name: t for t in aa.fact_tools(w)}


def _checker(w, answers=None):
    return aa.Checker(w, aa.Registry(w, answers))


def _fake_answers(monkeypatch, asked):
    def fake(question, provider, as_of=None):
        asked.append(question)
        return {"status": "answered", "text": f"Answer to: {question} Strike rate 171.4 in 70 balls.",
                "columns": ["sr", "balls"], "rows": [[171.4, 70]], "source": "stats agent", "cost_usd": 0.02,
                "usage": None, "models": ["fake-stats"]}
    monkeypatch.setattr(core, "run_question", fake)


def test_two_year_facts_count_openers_and_powerplay(world):
    head = world.facts[HEAD]["bat"]
    assert head["innings"] == head["opened"] == 41 and head["pp_sr"] == 159.3  # 806 runs off 506 balls
    srh = aa.team_facts(world)
    assert srh["purse_cr"] == 40.15 and srh["open_slots"] == 7 and srh["overseas_slots"] == 3
    abhishek = next(r for r in srh["retained"] if r.get("player_id") == ABHISHEK)
    assert abhishek["bat2y"]["opened_pct"] == 100.0 and abhishek["bat2y"]["pp_sr"] > 150
    assert srh["max_single_bid_cr"] == round(40.15 - 0.3 * 6, 2)


def test_tools_list_openers_and_find_an_unavailable_player(world):
    t = _tools(world)
    out = t["list_pool"].fn(None, overseas=True, opener=True, min_innings=20, sort="pp_sr", limit=5)
    rows = out["players"]
    assert rows and all(r["overseas"] and r["bat2y"]["opened_pct"] >= 50 and r["bat2y"]["innings"] >= 20 for r in rows)
    assert [r["bat2y"]["pp_sr"] for r in rows] == sorted((r["bat2y"]["pp_sr"] for r in rows), reverse=True)
    assert all(r["source_id"] == f"P{r['id']}" for r in rows)
    hits = t["find_player"].fn(None, name="Travis Head")["players"]
    assert hits == [{"source_id": f"W{HEAD}", "name": "Travis Head", "in_pool": False,
                     "status": "not available for IPL 2027"}]
    head = t["get_players"].fn(None, ids=[f"W{HEAD}", "P999999999"])["players"]
    assert head[0]["bat2y"]["pp_sr"] == 159.3 and "error" in head[1]
    m = t["get_role_market"].fn(None, role="batter", overseas=True)
    assert m["source_id"] == "MKT:batter:overseas" and m["players_in_pool"] > 0


def _openers(w, n=3):
    return _tools(w)["list_pool"].fn(None, overseas=True, opener=True, min_innings=20, sort="pp_sr", limit=n)["players"]


def _pick(r, bid=None, text=None, ids=None):
    bat = r["bat2y"]
    return {"player_id": r["id"], "max_bid_cr": bid if bid is not None else max(r["base_cr"], r["price_band_cr"][1]),
            "reason": text or f"Opened in {bat['opened_pct']:g}% of {bat['innings']} innings with a powerplay strike "
                              f"rate of {bat['pp_sr']}.",
            "evidence_ids": ids or [r["source_id"]]}


def _plan(w, extra_need=None):
    a, b, c = _openers(w)
    head = w.facts[HEAD]["bat"]
    needs = [{"need": "aggressive overseas opener", "priority": "high", "overseas": True,
              "first_choice": _pick(a), "backups": [_pick(b), _pick(c)]}]
    if extra_need:
        needs.append(extra_need)
    return {"summary": {"text": f"Travis Head is out; his powerplay strike rate was {head['pp_sr']}. "
                                f"{a['name']} is the first choice at {a['bat2y']['pp_sr']}.",
                        "evidence_ids": [f"W{HEAD}", a["source_id"]]},
            "needs": needs,
            "risks": [{"text": f"The price may pass the P90 of {a['price_band_cr'][2]} cr.",
                       "evidence_ids": [a["source_id"]]}]}


def test_a_good_plan_passes_and_keeps_the_budget(world):
    r = aa.review_plan(_plan(world), world, _checker(world))
    assert r.clean, r.problems
    need = r.plan["needs"][0]
    assert need["first_choice"]["overseas"] and len(need["backups"]) == 2
    assert need["first_choice"]["evidence"][0]["id"] == f"P{need['first_choice']['player_id']}"
    b = r.plan["budget"]
    assert b["reserve_other_slots_cr"] == round(0.3 * 6, 2)
    assert b["left_after_cr"] == round(40.15 - b["first_choice_total_cr"] - b["reserve_other_slots_cr"], 2)


def test_checks_drop_bad_picks_and_reject_a_broken_budget(world):
    a, b, c = _openers(world)
    ck = _checker(world)
    # an unavailable player, an invented number, an Indian player for an overseas need, a bid under base price
    indian = next(p for p in world.players.values() if not p["overseas"] and p["base_cr"] >= 0.5)
    bad = _plan(world)
    bad["needs"] = [
        {"need": "opener", "priority": "high", "overseas": True,
         "first_choice": {"player_id": HEAD, "max_bid_cr": 10, "reason": "Proven opener.", "evidence_ids": []}},
        {"need": "opener 2", "priority": "high", "overseas": True,
         "first_choice": _pick(a, text="Strike rate 999.9 in the powerplay.")},
        {"need": "overseas finisher", "priority": "medium", "overseas": True,
         "first_choice": {"player_id": indian["id"], "max_bid_cr": indian["base_cr"], "reason": "Fits.",
                          "evidence_ids": []}},
        {"need": "opener 3", "priority": "low", "overseas": True, "first_choice": _pick(b, bid=0.05)},
        {"need": "opener 4", "priority": "low", "overseas": True, "first_choice": _pick(c)},
    ]
    r = aa.review_plan(bad, world, ck)
    text = " | ".join(r.problems)
    assert "Travis Head: not available for IPL 2027" in text
    assert "the number 999.9 is not in the cited sources" in text
    assert f"{indian['name']} is an Indian player" in text
    assert "at least the base price" in text
    assert [n["first_choice"]["player_id"] for n in r.plan["needs"]] == [c["id"]] and not r.clean
    # budget: two first choices at the team limit do not fit the purse
    over = _plan(world)
    over["needs"][0]["first_choice"]["max_bid_cr"] = world.cap_cr
    over["needs"].append({"need": "second opener", "priority": "high", "overseas": True,
                          "first_choice": _pick(b, bid=world.cap_cr), "backups": []})
    over["needs"][0]["backups"] = [_pick(c)]
    r = aa.review_plan(over, world, ck)
    assert not r.usable and any("more than the purse" in p for p in r.problems)


def test_a_backup_must_fit_when_its_first_choice_is_lost(world):
    a, b, c = _openers(world)
    plan = _plan(world)
    plan["needs"][0] = {"need": "opener", "priority": "high", "overseas": True, "first_choice": _pick(a, bid=30),
                        "backups": []}
    plan["needs"].append({"need": "second opener", "priority": "medium", "overseas": True,
                          "first_choice": _pick(b, bid=5), "backups": [_pick(c, bid=9)]})
    r = aa.review_plan(plan, world, _checker(world))
    room = round(40.15 - 30 - 0.3 * 5, 2)
    assert not r.usable and any(f"more than the {room} cr left" in p for p in r.problems)


def test_fake_model_run_asks_compares_and_writes_engine_targets(monkeypatch, pool):
    asked, events = [], []
    _fake_answers(monkeypatch, asked)
    q = "Powerplay strike rate of the overseas openers in the pool in the IPL since 2024"
    w = aa.load_world("SRH", pool)

    def submit(results):
        rows = results["list_pool"][-1]["players"]
        plan = _plan(w)
        plan["needs"][0]["first_choice"] = _pick(rows[0], text=f"Best powerplay numbers; strike rate 171.4 in the IPL.",
                                                 ids=["A1", rows[0]["source_id"]])
        return [("submit_auction_plan", plan)]

    script = [[("find_player", {"name": "Head"}), ("list_pool", {"overseas": True, "opener": True, "min_innings": 20,
                                                                 "sort": "pp_sr", "limit": 5})],
              [("get_players", {"ids": [f"W{HEAD}", f"W{ABHISHEK}"]}), ("ask", {"questions": [q]})],
              submit]
    p = FakeProvider(script)
    r = aa.make_auction_plan("SRH", pool, p, brief="We need an overseas opener now that Head is out.",
                             emit=events.append, deadline_s=30)
    assert r.status == "ok", r.problems
    assert asked == [q] and r.questions[0]["id"] == "A1"
    plan = r.plan
    assert plan["source"] == "model" and plan["rules_targets"] and plan["gaps"] and plan["modifiers"]
    tiers = [t["tier"] for t in plan["targets"]]
    assert tiers == [1, 2, 2] and all(t["basis"] == "AI auction agent" for t in plan["targets"])
    first = plan["agent"]["needs"][0]["first_choice"]
    assert first["evidence"][1]["question"] == q
    assert plan["agent"]["brief"].startswith("We need")
    assert p.chats[0]["role"] == "auction_plan"
    assert [t["name"] for t in p.chats[0]["tools"]] == ["list_pool", "get_players", "find_player", "get_role_market",
                                                          "ask", "submit_auction_plan"]
    assert "Brief from the user" in p.chats[0]["user"] and '"purse_cr":40.15' in p.chats[0]["user"]
    assert r.cost_usd >= 0.02 and "fake-stats" in r.models
    assert [e["stage"] for e in events] == ["ask", "answer", "checking"]


def test_fix_turn_then_rules_when_the_plan_stays_broken(pool):
    w = aa.load_world("SRH", pool)
    bad = _plan(w)
    bad["needs"][0]["first_choice"]["reason"] = "Strike rate 999.9."
    good = _plan(w)
    r = aa.make_auction_plan("SRH", pool, FakeProvider([[("submit_auction_plan", bad)],
                                                        [("submit_auction_plan", good)]]), deadline_s=30)
    assert r.status == "ok" and r.submits == 2
    r = aa.make_auction_plan("SRH", pool, FakeProvider([[("submit_auction_plan", bad)],
                                                        [("submit_auction_plan", bad)]]), deadline_s=30)
    assert r.status == "rejected" and r.plan["source"] == "rules" and r.submits == 2


def test_switch_off_gives_the_engine_the_rules_targets():
    plan = {"source": "model", "targets": [{"player_id": 1}], "rules_targets": [{"player_id": 2}]}
    assert plans_mod.live_targets(plan, True)["targets"] == [{"player_id": 1}]
    off = plans_mod.live_targets(plan, False)
    assert off["targets"] == [{"player_id": 2}] and off["source"] == "rules"
    rules = {"source": "rules", "targets": [{"player_id": 3}]}
    assert plans_mod.live_targets(rules, False) is rules


# ---------------------------------------------------------------- the endpoint

@pytest.fixture
def assistant_api(monkeypatch):
    import contextlib

    from fastapi.testclient import TestClient

    from app import accounts
    from app.ask import pipeline
    from app.db import get_conn
    from app.main import app
    from app.routers import auction as route
    from tests.test_gameplan import DuckConn

    conn, runs, switches = DuckConn(), [], {"agent_auction_assistant": True}
    monkeypatch.setattr(route.llm, "configured", lambda: True)
    monkeypatch.setattr(route.appsettings, "cap_reached", lambda *a, **k: False)
    monkeypatch.setattr(route.appsettings, "get", lambda c, k: switches.get(k, False))
    monkeypatch.setattr(route.pool_mod, "active_pool", lambda c: pool_mod.derived_pool())
    monkeypatch.setattr(route.pipeline, "_question_text_id", lambda *a, **k: 1)
    monkeypatch.setattr(route, "set_mode", lambda *a, **k: None)
    monkeypatch.setattr(route.pipeline, "reserve",
                        lambda c, user_id, *a, **k: (conn.add("failed", "in progress", user=user_id), 1))
    monkeypatch.setattr(route, "connection", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(route, "log_agent_run", lambda c, q, agent, model, usage, cost, calls, stop, ms:
                        runs.append({"agent": agent, "model": model, "calls": calls, "stop": stop}))
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[accounts.require_user] = lambda: accounts.User(7, "planner@crease.test", "user")
    client = TestClient(app)
    client.conn, client.runs, client.route, client.pipeline, client.switches = conn, runs, route, pipeline, switches
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_conn, None)
        app.dependency_overrides.pop(accounts.require_user, None)


def _post(api, body):
    r = api.post("/api/auction/assistant", json=body, headers={"X-Requested-With": "crease"})
    return r, [json.loads(line) for line in r.text.splitlines() if line.strip()] if r.status_code == 200 else []


def test_assistant_endpoint_streams_the_work_and_counts_a_good_plan(assistant_api, monkeypatch):
    api = assistant_api
    asked = []
    _fake_answers(monkeypatch, asked)
    w = aa.load_world("SRH", pool_mod.derived_pool())
    script = [[("ask", {"questions": ["Openers' powerplay strike rate in the IPL since 2024"]})],
              [("submit_auction_plan", _plan(w))]]
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider(script))
    r, events = _post(api, {"team": "srh", "brief": "overseas opener"})
    assert r.status_code == 200
    assert [e["stage"] for e in events] == ["inputs", "ask", "answer", "checking", "plan"], events
    assert events[0]["team"] == "SRH" and events[0]["purse_cr"] == 40.15 and events[0]["model"] is True
    plan = events[-1]
    assert plan["model_used"] and plan["counted"] and plan["plan"]["agent"]["needs"]
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 1
    assert api.runs[0]["agent"] == "auction_plan" and api.runs[0]["calls"][0]["record"] == "auction_plan_run"


def test_assistant_endpoint_off_and_failed_runs_are_not_counted(assistant_api, monkeypatch):
    api = assistant_api
    assert len(api.get("/api/auction/assistant").json()["teams"]) == 10
    api.switches["agent_auction_assistant"] = False
    assert api.get("/api/auction/assistant").json() == {"on": False, "teams": [], "deadline_s": aa.DEADLINE_S}
    r, _ = _post(api, {"team": "SRH"})
    assert r.status_code == 404
    api.switches["agent_auction_assistant"] = True
    r, _ = _post(api, {"team": "XYZ"})
    assert r.status_code == 400
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([]))  # ends with no submit
    r, events = _post(api, {"team": "SRH"})
    plan = events[-1]
    assert plan["stage"] == "plan" and not plan["counted"] and plan["reason"] == "no_submit"
    assert plan["plan"]["source"] == "rules" and "data-only plan" in plan["message"]
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 0
