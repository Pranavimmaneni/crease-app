"""Plan chat (plan v4 X-5; app/auction/plan_chat.py and POST /api/auction/plan/{id}/chat). No real model: a fake
provider plays a script. The chat tables live in DuckDB, made from plan_chat.TABLES_SQL (so the DDL is checked too).

Done-proof: a change makes version 2; a plan that breaks the purse is refused and the user sees why; the diff lists
changed targets and bids; a guest has no chat."""
import copy
import json
import re

import pytest

from app.analyst import auction as aa
from app.auction import plan_chat
from app.auction import pool as pool_mod
from tests.test_auction_agent import _openers, _pick, _plan, _post, assistant_api  # noqa: F401 - a fixture
from tests.test_stats_agent import FakeProvider
from tests.warehouse_fixture import needs_warehouse

pytestmark = needs_warehouse
HEADERS = {"X-Requested-With": "crease"}


def duck_ddl(sql: str) -> str:
    """TABLES_SQL for DuckDB: no users table, no roles, JSON for jsonb."""
    sql = re.sub(r"\s+REFERENCES users \(user_id\) ON DELETE CASCADE", "", sql)
    sql = "\n".join(line for line in sql.splitlines() if not line.startswith("GRANT"))
    return sql.replace("jsonb", "JSON").replace("timestamptz", "TIMESTAMPTZ")


@pytest.fixture
def chat_api(assistant_api):  # noqa: F811
    api = assistant_api
    api.conn.db.execute(duck_ddl(plan_chat.TABLES_SQL))
    return api


def _make_plan(api, monkeypatch):
    """The assistant makes an AI plan for SRH: version 1."""
    w = aa.load_world("SRH", pool_mod.derived_pool())
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([[("submit_auction_plan", _plan(w))]]))
    r, events = _post(api, {"team": "SRH", "brief": "x5 test " + str(id(api))})
    plan = events[-1]
    assert plan["stage"] == "plan" and plan["counted"] and plan["version"] == 1, plan
    return w, plan


def _chat(api, plan_id, message):
    r = api.post(f"/api/auction/plan/{plan_id}/chat", json={"message": message}, headers=HEADERS)
    return r, [json.loads(line) for line in r.text.splitlines() if line.strip()] if r.status_code == 200 else []


def _script(monkeypatch, api, steps):
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider(steps))


def test_body_round_trip_passes_the_same_checks(pool=None):
    pool = pool_mod.derived_pool()
    w = aa.load_world("SRH", pool)
    r = aa.review_plan(_plan(w), w, aa.Checker(w, aa.Registry(w, None)))
    assert r.clean, r.problems
    again = aa.review_plan(plan_chat.to_body(r.plan), w, aa.Checker(w, aa.Registry(w, None)))
    assert again.clean, again.problems
    assert again.plan["needs"] == r.plan["needs"] and again.plan["budget"] == r.plan["budget"]


def test_a_change_makes_version_2_and_the_diff_lists_targets_and_bids(chat_api, monkeypatch):
    api = chat_api
    w, first = _make_plan(api, monkeypatch)
    agent = first["plan"]["agent"]
    a, b, c = _openers(w)
    body = plan_chat.to_body(agent)
    old_bid = body["needs"][0]["first_choice"]["max_bid_cr"]
    new_bid = round(min(old_bid + 1, w.cap_cr - 1), 2)
    body["needs"][0]["first_choice"]["max_bid_cr"] = new_bid  # a bid changes
    body["needs"][0]["backups"] = body["needs"][0]["backups"][:1]  # backup 2 is dropped
    _script(monkeypatch, api, [[("change_plan", body)]])
    r, events = _chat(api, first["plan_id"], f"Bid up to {new_bid} cr for {a['name']} and drop the last backup.")
    assert r.status_code == 200
    turn = events[-1]
    assert [e["stage"] for e in events] == ["inputs", "checking", "turn"], events
    assert turn["status"] == "change" and turn["version"] == 2 and turn["parent"] == 1 and turn["counted"]
    d = turn["diff"]
    assert d["bids"] == [{"player_id": a["id"], "name": a["name"], "from_cr": old_bid, "to_cr": new_bid}]
    assert [x["player_id"] for x in d["dropped"]] == [c["id"]] and d["added"] == [] and d["changed"]
    assert d["budget"]["first_choice_total_cr"] == {"from": old_bid, "to": new_bid}
    assert turn["plan"]["targets"][0]["max_bid_cr"] == new_bid  # the engine reads the new bids
    assert turn["chat"] == {"used": 1, "limit": 10, "left": 9}
    view = api.get(f"/api/auction/plan/{first['plan_id']}").json()
    assert view["version"] == 2 and [v["version"] for v in view["versions"]] == [1, 2]
    assert [v["parent"] for v in view["versions"]] == [None, 1] and [v["source"] for v in view["versions"]] == [
        "assistant", "chat"]
    assert view["turns"][0]["status"] == "change" and view["turns"][0]["version"] == 2
    assert api.runs[-1]["agent"] == "auction_chat" and api.slots[-1].released and api.slots[-1].kind == "auction_chat"


def test_a_plan_that_breaks_the_purse_is_refused_and_the_user_sees_why(chat_api, monkeypatch):
    api = chat_api
    w, first = _make_plan(api, monkeypatch)
    a, b, c = _openers(w)
    body = plan_chat.to_body(first["plan"]["agent"])
    body["needs"][0]["first_choice"]["max_bid_cr"] = w.cap_cr
    body["needs"][0]["backups"] = []
    body["needs"].append({"need": "second opener", "priority": "high", "overseas": True,
                          "first_choice": _pick(b, bid=w.cap_cr), "backups": []})
    _script(monkeypatch, api, [[("change_plan", body)]])
    r, events = _chat(api, first["plan_id"], f"Bid the most we can for both {a['name']} and {b['name']}.")
    turn = events[-1]
    assert turn["status"] == "refused" and turn["version"] is None and turn["counted"]
    assert turn["message"] == plan_chat.REFUSED_HEAD
    assert any("more than the purse 40.15 cr" in p for p in turn["problems"]), turn["problems"]
    view = api.get(f"/api/auction/plan/{first['plan_id']}").json()
    assert view["version"] == 1 and len(view["versions"]) == 1  # no new version
    assert view["turns"][0]["status"] == "refused"


def test_an_answer_is_checked_cached_and_a_bad_one_is_not_counted(chat_api, monkeypatch):
    api = chat_api
    w, first = _make_plan(api, monkeypatch)
    a = _openers(w)[0]
    good = {"text": f"{a['name']} has a powerplay strike rate of {a['bat2y']['pp_sr']}.",
            "evidence_ids": [a["source_id"]]}
    _script(monkeypatch, api, [[("answer_about_plan", good)]])
    r, events = _chat(api, first["plan_id"], f"Why is {a['name']} the first choice?")
    turn = events[-1]
    assert turn["status"] == "answer" and turn["answer"]["text"] == good["text"] and turn["counted"]
    assert turn["answer"]["evidence"][0]["id"] == a["source_id"] and turn["chat"]["used"] == 1
    # the same message on the same plan: the saved answer, no model, not counted
    monkeypatch.setattr(api.route, "LazyProvider", lambda: (_ for _ in ()).throw(AssertionError("no model")))
    slots = len(api.slots)
    r, events = _chat(api, first["plan_id"], f"why is {a['name']}  the first choice?")
    again = events[-1]
    assert again["cached"] and not again["counted"] and again["answer"] == turn["answer"]
    assert again["chat"]["used"] == 1 and len(api.slots) == slots
    # an invented number, twice: no answer shown, not counted
    bad = {"text": f"{a['name']} has a strike rate of 999.9.", "evidence_ids": [a["source_id"]]}
    _script(monkeypatch, api, [[("answer_about_plan", bad)], [("answer_about_plan", bad)]])
    r, events = _chat(api, first["plan_id"], "And his strike rate?")
    turn = events[-1]
    assert turn["status"] == "failed" and turn["reason"] == "rejected" and not turn["counted"]
    assert turn["answer"] is None
    assert "not counted" in turn["message"] and turn["chat"]["used"] == 1


def test_a_guest_has_no_chat_and_another_user_sees_no_plan(chat_api, monkeypatch):
    from app import accounts
    from app.main import app

    api = chat_api
    w, first = _make_plan(api, monkeypatch)
    url = f"/api/auction/plan/{first['plan_id']}"
    app.dependency_overrides[accounts.require_user] = lambda: accounts.User(8, "other@crease.test", "user")
    assert api.get(url).status_code == 404
    assert api.post(url + "/chat", json={"message": "Why him?"}, headers=HEADERS).status_code == 404
    app.dependency_overrides.pop(accounts.require_user)
    assert api.get(url).status_code == 401
    assert api.post(url + "/chat", json={"message": "Why him?"}, headers=HEADERS).status_code == 401


def test_ten_turns_a_day_then_429_but_a_saved_answer_still_works(chat_api, monkeypatch):
    api = chat_api
    w, first = _make_plan(api, monkeypatch)
    a = _openers(w)[0]
    good = {"text": f"{a['name']} has a powerplay strike rate of {a['bat2y']['pp_sr']}.",
            "evidence_ids": [a["source_id"]]}
    _script(monkeypatch, api, [[("answer_about_plan", good)]])
    _chat(api, first["plan_id"], "Why him first?")
    for k in range(9):  # 9 more counted turns today on another plan of the same user
        api.conn.execute("INSERT INTO auction_plan_chat (plan_id, turn, user_id, message, status, cached) VALUES "
                         "('other', %(t)s, 7, 'q', 'answer', false)", {"t": k + 1})
    _script(monkeypatch, api, [[("answer_about_plan", good)]])
    r, _ = _chat(api, first["plan_id"], "One more question?")
    assert r.status_code == 429 and "10 plan chat turns" in r.json()["detail"]
    r, events = _chat(api, first["plan_id"], "Why him first?")
    assert r.status_code == 200 and events[-1]["cached"] and events[-1]["chat"]["left"] == 0


def test_a_rules_plan_has_no_chat_and_no_plan_id(chat_api, monkeypatch):
    api = chat_api
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([]))  # no submit: the data-only plan
    r, events = _post(api, {"team": "SRH", "brief": "rules only"})
    assert events[-1]["plan"]["source"] == "rules" and "plan_id" not in events[-1]


def test_plan_diff_moves_and_adds():
    def pick(pid, bid, name=None):
        return {"player_id": pid, "name": name or f"P{pid}", "max_bid_cr": bid}

    budget = {"first_choice_total_cr": 5.0, "reserve_other_slots_cr": 1.5, "left_after_cr": 3.5}
    old = {"summary": {"text": "s"}, "budget": budget,
           "needs": [{"need": "opener", "first_choice": pick(1, 5.0), "backups": [pick(2, 3.0)]}]}
    new = copy.deepcopy(old)
    new["needs"][0]["first_choice"], new["needs"][0]["backups"] = pick(2, 3.0), [pick(3, 2.0)]
    d = plan_chat.plan_diff(old, new)
    assert [x["player_id"] for x in d["added"]] == [3] and [x["player_id"] for x in d["dropped"]] == [1]
    assert d["moved"][0]["player_id"] == 2 and d["moved"][0]["from"] == "backup 1 for opener"
    assert d["moved"][0]["to"] == "first choice for opener" and d["bids"] == [] and d["budget"] == {}
