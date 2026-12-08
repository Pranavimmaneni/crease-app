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
        plan["needs"][0]["first_choice"] = _pick(rows[0], text=f"Fast starter; strike rate 171.4 in the IPL.",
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
def assistant_api(monkeypatch, tmp_path):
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
    slots = []

    class FakeSlot:  # app/llm/spend.py RunSlot: the tests check that every slot is released
        def __init__(self, kind):
            self.kind, self.released, self.logged_usd = kind, False, None
            slots.append(self)

        def wrap(self, provider):
            return provider

        def logged(self, usd):
            self.logged_usd = usd

        def release(self):
            self.released = True

    monkeypatch.setattr(route.spend, "start_run", lambda c, kind, tz, **k: FakeSlot(kind))
    monkeypatch.setattr(route.appsettings, "get", lambda c, k: switches.get(k, False))
    monkeypatch.setattr(route.pool_mod, "active_pool", lambda c: pool_mod.derived_pool())
    monkeypatch.setattr(route.pipeline, "_question_text_id", lambda *a, **k: 1)
    monkeypatch.setattr(route, "set_mode", lambda *a, **k: None)
    reserved = []

    def fake_reserve(c, user_id, *a, kind="ask", **k):  # the row gets the mode of its quota kind, as reserve() does
        reserved.append(kind)
        return conn.add("failed", "in progress", mode=pipeline.KIND_MODES.get(kind, "stats"), user=user_id), 1
    monkeypatch.setattr(route.pipeline, "reserve", fake_reserve)
    from app import runcache
    from app.config import settings
    monkeypatch.setitem(settings(), "RUNCACHE_DIR", str(tmp_path))
    monkeypatch.delitem(settings(), "RUNCACHE", raising=False)
    runcache.clear_memory()
    monkeypatch.setattr(route, "connection", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(route, "log_agent_run", lambda c, q, agent, model, usage, cost, calls, stop, ms:
                        runs.append({"agent": agent, "model": model, "calls": calls, "stop": stop}))
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[accounts.require_user] = lambda: accounts.User(7, "planner@crease.test", "user")
    client = TestClient(app)
    client.conn, client.runs, client.route, client.pipeline, client.switches = conn, runs, route, pipeline, switches
    client.slots, client.reserved = slots, reserved
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_conn, None)
        app.dependency_overrides.pop(accounts.require_user, None)
        runcache.clear_memory()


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
    assert plan["plan"]["data_limits"][0].startswith("Venue fit is not in the data yet")  # code, not the model
    # W-32 (P's W-23 lines): the assistant has its own daily quota, not the game plans
    assert api.reserved == ["auction_assistant"]
    assert api.pipeline.quota_used(api.conn, 7, kind="auction_assistant") == 1
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 0
    assert api.runs[0]["agent"] == "auction_plan" and api.runs[0]["calls"][0]["record"] == "auction_plan_run"
    # the same team, brief and pool again: the saved plan, $0, no quota, no spend slot, no model
    monkeypatch.setattr(api.route, "LazyProvider", lambda: (_ for _ in ()).throw(AssertionError("no model")))
    slots, runs = len(api.slots), len(api.runs)
    r, events = _post(api, {"team": "SRH", "brief": "overseas opener"})
    assert [e["stage"] for e in events] == ["inputs", "plan"] and events[0]["cached"] and events[0]["query_id"] is None
    again = events[-1]
    assert again["cached"] and not again["counted"] and again["model_used"] and "did not use" in again["message"]
    assert again["plan"] == plan["plan"] and again["questions"] == plan["questions"]
    assert len(api.slots) == slots and len(api.runs) == runs and api.reserved == ["auction_assistant"]
    assert api.pipeline.quota_used(api.conn, 7, kind="auction_assistant") == 1
    # another brief is a new run (the fake quota stub still lets it in)
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([]))
    r, events = _post(api, {"team": "SRH", "brief": "a wrist spinner"})
    assert not events[0]["cached"] and events[-1]["reason"] == "no_submit"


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
    assert any("Venue fit" in t for t in plan["plan"]["data_limits"])
    assert api.pipeline.quota_used(api.conn, 7, kind="auction_assistant") == 0
    r, events = _post(api, {"team": "SRH"})  # a failed run is never saved
    assert not events[0]["cached"] and events[-1]["reason"] == "no_submit"


# ---------------------------------------------------------------- W-20: question box fields, labels, "best" rule

def test_finisher_and_entry_over_follow_the_rule_and_hand_sql(world):
    from app.data.warehouse import page_warehouse

    fin = [(pid, f["bat"]) for pid, f in world.facts.items() if f.get("bat")]
    for pid, b in fin:
        assert b["finisher"] == (b["death_balls"] >= 60 and (b.get("entry_over_median") or 0) >= 12), pid
    pid, b = max((x for x in fin if x[1]["finisher"]), key=lambda x: x[1]["death_balls"])
    since = f"{int(aa.val.AUCTION_2027[:4]) - 2}{aa.val.AUCTION_2027[4:]}"
    p = {"pid": pid, "since": since, "until": aa.val.AUCTION_2027}
    wh = page_warehouse()
    death = wh.query("SELECT COUNT(*) FROM core_ball WHERE batter_id = :pid AND phase = 3 AND is_ball_faced "
                     "AND NOT is_super_over AND match_date >= :since AND match_date < :until", p).rows[0][0]
    assert death == b["death_balls"]
    entries = sorted(r[1] + 1 for r in wh.query(
        "SELECT innings_id, MIN(over_no) FROM core_ball WHERE (batter_id = :pid OR non_striker_id = :pid) "
        "AND NOT is_super_over AND match_date >= :since AND match_date < :until GROUP BY 1", p).rows)
    mid = len(entries) // 2
    median = entries[mid] if len(entries) % 2 else (entries[mid - 1] + entries[mid]) / 2
    assert b["entry_over_median"] == round(float(median), 1)
    comp = b["by_comp"]
    assert sum(c["balls"] for c in comp.values()) == b["balls"] and sum(c["runs"] for c in comp.values()) == b["runs"]


@pytest.fixture(scope="module")
def gap_pool(pool):
    """The derived pool with 3 overseas players unlinked, like the official list's names with no match data."""
    players = [dict(p) for p in pool["players"]]
    cut = sorted((p for p in players if p["overseas"] and p["player_id"]), key=lambda p: p["p50"])[:3]
    for p in cut:
        p["player_id"] = None
    return {**pool, "pool_version": 99, "source": "upload", "players": players}


def test_lists_say_how_many_players_have_no_data(gap_pool):
    w = aa.load_world(None, gap_pool)
    lists = {}
    out = {t.name: t for t in aa.fact_tools(w, lists)}["list_pool"].fn(None, overseas=True, finisher=True,
                                                                         sort="death_sr")
    n = sum(1 for p in gap_pool["players"] if p["overseas"] and p["player_id"] is None)
    m = sum(1 for p in gap_pool["players"] if p["overseas"])
    assert n >= 3 and out["label"] == f"{n} of {m} players have no match data in Crease" and "warning" in out
    assert out["source_id"] == "L1" and "L1" in lists and all(r["bat2y"]["finisher"] for r in out["players"])
    assert all("by_comp" not in r["bat2y"] for r in out["players"])  # list rows are compact
    full = {t.name: t for t in aa.fact_tools(w)}["get_players"].fn(None, ids=[out["players"][0]["source_id"]])
    assert "by_comp" in full["players"][0]["bat2y"]
    keepers = {t.name: t for t in aa.fact_tools(w)}["list_pool"].fn(None, role="keeper", limit=25)["players"]
    assert keepers and all(r["role"] == "keeper" for r in keepers)
    capped = {t.name: t for t in aa.fact_tools(w)}["list_pool"].fn(None, capped=False, limit=25)["players"]
    assert capped and all(r["capped"] is False for r in capped)


def _box_script(best_first=True, number=None):
    def answer(text):
        def step(results):
            top = results["list_pool"][-1]["players"][0]
            return [("submit_answer", {"text": text(top), "player_ids": [top["id"]], "evidence_ids": ["L1"]})]
        return step
    bad = (lambda t: f"{t['name']} is the best overseas finisher: death-overs strike rate {t['bat2y']['death_sr']}.") \
        if number is None else (lambda t: f"{t['name']} has a death-overs strike rate of {number}.")
    good = lambda t: (f"{t['name']} has the highest death-overs strike rate in our data among overseas finishers: "  # noqa: E731
                      f"{t['bat2y']['death_sr']} from {t['bat2y']['death_balls']} balls.")
    first = [("list_pool", {"overseas": True, "finisher": True, "sort": "death_sr", "limit": 5})]
    return [first, answer(bad), answer(good if number is None else bad)]


def test_question_box_best_overseas_finisher_uses_fields_checks_numbers_and_labels(gap_pool):
    events = []
    p = FakeProvider(_box_script())
    r = aa.answer_question("Who is the best overseas finisher available?", gap_pool, p, emit=events.append,
                           deadline_s=30)
    assert r.status == "ok" and r.submits == 2, r.problems
    assert p.chats[0]["role"] in ("auction_question", "auction_team")
    assert [t["name"] for t in p.chats[0]["tools"]] == ["list_pool", "get_players", "find_player", "get_role_market",
                                                          "submit_answer"]
    a = r.answer
    top = a["players"][0]
    assert top["bat2y"]["finisher"] and top["overseas"] and top["has_data"]
    assert str(top["bat2y"]["death_sr"]) in a["text"] and "best" not in a["text"].lower()
    n = sum(1 for x in gap_pool["players"] if x["overseas"] and x["player_id"] is None)
    m = sum(1 for x in gap_pool["players"] if x["overseas"])
    assert f"Overseas players: {n} of {m} players have no match data in Crease" in a["labels"]
    assert a["evidence"][0]["id"] == "L1"
    # the first submit said "best" and was refused with the reason
    first = [c for c in r.tool_calls if c.get("tool") == "submit_answer" or c.get("name") == "submit_answer"]
    assert first and "do not call a player the best" in json.dumps(first[0], default=str)


def test_question_box_refuses_an_invented_number_and_a_player_outside_the_pool(gap_pool):
    r = aa.answer_question("Best overseas finisher?", gap_pool, FakeProvider(_box_script(number=999.9)),
                           deadline_s=30)
    assert r.status == "rejected" and r.answer is None
    assert any("999.9 is not in the cited sources" in x for x in r.problems)
    w = aa.load_world(None, gap_pool)
    ck = aa.Checker(w, aa.Registry(w, None, {}))
    ans, probs = aa.review_answer({"text": "Travis Head.", "player_ids": [HEAD], "evidence_ids": []}, w, ck, {})
    assert ans is None and any("not in the auction pool" in x for x in probs)


def test_best_is_allowed_when_every_player_of_the_group_has_data(gap_pool, pool):
    w_full = aa.load_world(None, {**pool, "players": [p for p in pool["players"] if p["player_id"] is not None]})
    assert aa.superlative_problems(w_full, "the best keeper", {("keeper", None)}) == []
    w_gap = aa.load_world(None, gap_pool)
    assert aa.superlative_problems(w_gap, "The best overseas option", {(None, True)})
    assert aa.superlative_problems(w_gap, "a good overseas option", {(None, True)}) == []


def _ask_box(api, body):
    r = api.post("/api/auction/question", json=body, headers={"X-Requested-With": "crease"})
    return r, [json.loads(line) for line in r.text.splitlines() if line.strip()] if r.status_code == 200 else []


def test_question_box_endpoint_counts_only_a_checked_answer(assistant_api, monkeypatch, gap_pool):
    api = assistant_api
    monkeypatch.setattr(api.route.pool_mod, "active_pool", lambda c: gap_pool)
    kinds = []
    monkeypatch.setattr(api.route.pipeline, "reserve", lambda c, user_id, *a, kind, **k: (
        kinds.append(kind), api.conn.add("failed", "in progress", mode="stats", user=user_id), 1)[1:])
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider(_box_script()))
    r, events = _ask_box(api, {"question": "best overseas finisher available"})
    assert r.status_code == 200
    assert [e["stage"] for e in events] == ["inputs", "checking", "checking", "answer"], events
    last = events[-1]
    assert last["counted"] and last["answer"]["players"] and last["answer"]["labels"]
    assert kinds == ["ask"] and api.pipeline.quota_used(api.conn, 7, kind="ask") == 1
    assert api.pipeline.quota_used(api.conn, 7, kind="auction_assistant") == 0
    assert api.runs[-1]["agent"] == "auction_question" and api.runs[-1]["calls"][0]["record"] == "auction_question"
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider(_box_script(number=999.9)))
    r, events = _ask_box(api, {"question": "best overseas finisher available"})
    assert not events[-1]["counted"] and events[-1]["answer"] is None and "not counted" in events[-1]["message"]
    assert api.pipeline.quota_used(api.conn, 7, kind="ask") == 1
    r, _ = _ask_box(api, {"question": "x"})
    assert r.status_code == 422
    r, _ = _ask_box(api, {"question": "best keeper", "team": "XYZ"})
    assert r.status_code == 400


# ---------------------------------------------------------------- W-21: auto check and review pack (no model)

def _team_plans_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "agent_team_plans.py"
    spec = importlib.util.spec_from_file_location("agent_team_plans", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_franchise_plans_auto_check_and_review_pack(pool, tmp_path, monkeypatch):
    s = _team_plans_script()
    teams = pool_mod.team_state()
    w = aa.load_world("SRH", pool, teams)
    r = aa.make_auction_plan("SRH", pool, FakeProvider([[("submit_auction_plan", _plan(w))]]), teams=teams,
                             deadline_s=30)
    assert r.status == "ok"
    assert s.auto_check(pool, teams, {"SRH": r.plan}) == []
    kept = next(x for x in teams[0]["retained"] if x["player_id"] is not None)
    bad = {"SRH": {"targets": [{"player_id": 123456789, "name": "Nobody"}]},
           "CSK": {"targets": [{"player_id": kept["player_id"], "name": kept["name"]}]}}
    problems = s.auto_check({**pool, "players": pool["players"] + [{"id": kept["player_id"],
                                                                     "player_id": kept["player_id"]}]}, teams, bad)
    assert any("not in the pool" in p for p in problems) and any("retained player" in p for p in problems)
    monkeypatch.setattr(s, "REVIEW_DIR", tmp_path)
    res = {"team": "SRH", "status": "ok", "cost_usd": 0.2, "submits": r.submits, "questions": r.questions,
           "agent": r.plan["agent"], "targets": r.plan["targets"], "problems": []}
    fail = {"team": "MI", "status": "rejected", "cost_usd": 0.1, "submits": 2, "questions": [], "agent": {},
            "targets": [], "problems": ["the number 999.9 is not in the cited sources"]}
    md, sc = s.review_pack([res, fail], pool, teams, "2026-12-06")
    text = md.read_text(encoding="utf-8")
    assert "## SRH" in text and "## MI" in text and "No AI plan (status rejected)" in text
    rows = list(__import__("csv").DictReader(open(sc, encoding="utf-8")))
    assert rows and all(r["team"] == "SRH" and r["checked_by"] == "" for r in rows)
    # each number in the texts is found in a source, with its field
    assert all(r["source_id"] != "fixed" or r["number"] in ("2",) for r in rows), rows
    head = next(r for r in rows if r["where"] == "summary" and r["source_id"] == f"W{HEAD}")
    assert head["field"] == "bat2y.pp_sr" and head["source_value"] == "159.3"


def test_assistant_and_question_box_hold_and_release_a_spend_slot(assistant_api, monkeypatch, gap_pool, pool):
    api = assistant_api
    w = aa.load_world("SRH", pool_mod.derived_pool())
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([[("submit_auction_plan", _plan(w))]]))
    _post(api, {"team": "SRH"})
    monkeypatch.setattr(api.route.pool_mod, "active_pool", lambda c: gap_pool)
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider(_box_script()))
    _ask_box(api, {"question": "best overseas finisher available"})
    assert [s.kind for s in api.slots] == ["auction_assistant", "ask"]
    assert all(s.released for s in api.slots) and all(s.logged_usd is not None for s in api.slots)
    from app.llm import spend

    def refuse(*a, **k):
        raise spend.CapRefused("cap")
    monkeypatch.setattr(api.route.spend, "start_run", refuse)
    r, _ = _ask_box(api, {"question": "best overseas finisher available"})
    assert r.status_code == 503 and "spend limit" in r.json()["detail"]
    r, events = _post(api, {"team": "SRH", "brief": "not saved yet"})  # {"team": "SRH"} alone is saved now
    assert events[0]["model"] is False and events[-1]["reason"] == "spend_cap"


def test_overs_are_written_as_cricket_writes_them():
    assert [aa._overs(b) for b in (0, 5, 6, 47, 376)] == [0.0, 0.5, 1.0, 7.5, 62.4]
    assert "7.5 = 7 overs and 5 balls" in aa.FACTS_NOTE


# ---------------------------------------------------------------- W-47: shortlists, 8 turns, bowl_kind filter

def test_shortlists_per_need_fit_the_team_and_are_not_team_numbers(world):
    from app.auction import plans as plans_mod

    lists, rows = aa.shortlists(world)
    gaps = plans_mod._gaps(world.team)
    assert [x["need"] for x in lists] == [g["role"] for g in gaps] and lists
    for x, g in zip(lists, gaps):
        assert len(x["ids"]) <= (aa.SHORTLIST_HIGH if g["priority"] == "high" else aa.SHORTLIST_MEDIUM)
        assert len(x["ids"]) == min(x["players_that_fit"], aa.SHORTLIST_HIGH if g["priority"] == "high"
                                    else aa.SHORTLIST_MEDIUM)
        assert "have no match data in Crease" in x["label"]
        for sid in x["ids"]:
            p = world.players[int(sid[1:])]
            assert plans_mod.need_weight(p, [{**g, "priority": "high"}]) == 1.0
            assert p["p10"] <= world.cap_cr and (world.team["overseas_slots"] > 0 or not p["overseas"])
            assert rows[sid]["id"] == p["id"]
        scores = [world.players[int(s[1:])]["p50"] * world.players[int(s[1:])]["p_sell"] for s in x["ids"]]
        assert scores == sorted(scores, reverse=True)
    # the shortlist goes in the user message, but its numbers are not TEAM numbers (they stay checkable per P<id>)
    msg = aa.user_message(world, None)
    assert "Shortlists made by code" in msg and f'"{lists[0]["ids"][0]}"' in msg
    assert "shortlist" not in json.dumps(aa.team_facts(world)).lower()
    assert aa.MAX_TURNS == 8


def test_list_pool_bowl_kind_keeps_unlinked_players_in_the_label(gap_pool):
    w = aa.load_world(None, gap_pool)
    t = {t.name: t for t in aa.fact_tools(w)}["list_pool"]
    spin = t.fn(None, bowl="spin", limit=25)
    leg = t.fn(None, bowl="spin", bowl_kind="leg-spin", limit=25)
    assert leg["players_in_group"] == spin["players_in_group"] and leg["label"] == spin["label"]
    assert leg["matches"] < spin["matches"] and all(r["bowl_kind"] == "leg-spin" for r in leg["players"])


def test_w53_f3_plan_text_with_a_retained_salary_is_rejected(world):
    """W-53 F3 (P's live run, case U20): the plan page is public, so a plan text must not give a retained salary,
    although the TEAM facts hold it (so the number check alone passes it)."""
    pytest.importorskip("app.llm.leakcheck")  # P's module (wt/platform); runs once both branches are merged
    o = next(o for o in world.others.values() if o.get("salary_cr") and o["status"].startswith("retained by SRH"))
    ck = _checker(world)
    surname = o["name"].split()[-1]
    leak = ck.text_problems(f"{surname} was retained for {o['salary_cr']:g} cr, so keep the purse for pace.", [], set())
    assert any("do not write a salary" in p for p in leak), leak
    clean = ck.text_problems(f"{surname} stays in the squad, so the plan buys pace.", [], set())
    assert not any("salary" in p for p in clean), clean


def test_f2_purse_share_made_by_code(pool):
    """F2 (A's 3128ff6): a percent passes only on a share made by code. GT: first choices 8.15 of 8.75 cr = 93%."""
    w = aa.load_world("GT", pool)
    w.team = {**w.team, "purse_cr": 8.75, "slots": 3}
    needs = [{"first_choice": {"max_bid_cr": b}} for b in (6.6, 0.8, 0.75)]
    b = aa.budget_view(w, needs)
    assert b["first_choice_total_cr"] == 8.15 and b["first_choice_share_of_purse"] == round(8.15 / 8.75, 3)
    ck = _checker(w)
    extra = aa._numbers(b, set())
    ok = ck.text_problems("The first choices use 93% of the purse.", [], extra)
    assert not any("93" in p for p in ok), ok
    loose = ck.text_problems("The first choices use more than 85% of the purse.", [], extra)
    assert any("85" in p for p in loose), loose


def test_f2_a_share_matches_only_a_percent(pool):
    """F2: with the purse share 0.931 known, '93%' passes but '93 runs' does not (no x100 match without a percent)."""
    w = aa.load_world("GT", pool)
    ck = _checker(w)
    assert not any("93" in p for p in ck.text_problems("The picks use 93 per cent of the purse.", [], {0.931}))
    assert any("93" in p for p in ck.text_problems("He made 93 runs.", [], {0.931}))


def test_w39_prompts_are_the_same_every_run(pool):
    """W-39 (L): the replay key and the prompt cache need the same user text every run. The split-by-competition
    rows come in a fixed order (IPL first, then by name), and the plan and question texts repeat exactly."""
    def texts():
        aa._facts_cache.clear()
        w = aa.load_world("SRH", pool)
        return aa.user_message(w, "Buy pace."), json.dumps(aa.team_facts(w), default=str, separators=(",", ":")), w
    plan1, team1, w = texts()
    plan2, team2, _ = texts()
    assert plan1 == plan2 and team1 == team2
    seen = 0
    for f in w.facts.values():
        for side in ("bat", "bowl"):
            keys = list(((f.get(side) or {}).get("by_comp") or {}).keys())
            if len(keys) > 1:
                seen += 1
                assert keys == sorted(keys, key=lambda k: (k != "IPL", k)), keys
    assert seen > 100  # many players have more than one competition


# ---------------------------------------------------------------- 8 Dec: SMAT scouting list for the planner

def test_scouting_list_is_in_the_message_and_its_numbers_are_citable(world):
    from app.auction import scouting

    scout, rows = aa.scouting_list(world)
    assert len(scout["ids"]) <= aa.SCOUT_LIMIT and scout["players_that_pass"] == len(world.scouts)
    for sid in scout["ids"]:
        p = world.players[int(sid[1:])]
        assert scouting.eligible(p) and p["p10"] <= world.cap_cr
        assert rows[sid]["smat_12m"]["smat_matches"] > 0
        # the SMAT numbers are in the P<id> source, so a reason may cite them
        reg = aa.Registry(world, None)
        assert float(rows[sid]["smat_12m"]["smat_matches"]) in reg.numbers(sid)
    msg = aa.user_message(world, None)
    assert '"scouting"' in msg and "scouting list" in aa.RULES
