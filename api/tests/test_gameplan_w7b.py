"""W-7b (plan v3): the game plan route takes a spend slot for each model run and frees it; a repeat plan for the same
match on the same data comes from the run cache ($0, no quota); the analyst budget counts the slot's spend."""
import pytest

from app.analyst import core as analyst
from app.gameplan import inputs as gi
from app.llm import spend
from tests.test_gameplan import _plan_for, _post, fake_plan_api  # noqa: F401 - the fixture is used by name
from tests.test_stats_agent import FakeProvider
from tests.warehouse_fixture import needs_warehouse, warehouse

pytestmark = needs_warehouse

TURN_USD = 0.12  # a made-up cost for each fake model turn


class PricedProvider:
    """A FakeProvider whose every turn costs TURN_USD."""
    name = "FAKE"

    def __init__(self, script):
        self.inner = FakeProvider(script)

    def chat(self, role, **kw):
        inner = self.inner.chat(role, **kw)

        class Chat:
            def step(self):
                reply = inner.step()
                reply.cost_usd = TURN_USD
                return reply

            def add_tool_results(self, results):
                inner.add_tool_results(results)
        return Chat()


def _good_provider():
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    return PricedProvider([[("submit_plan", _plan_for(x))]])


def test_the_slot_is_freed_and_the_cost_is_logged(fake_plan_api, monkeypatch):
    api = fake_plan_api
    monkeypatch.setattr(api.route, "LazyProvider", _good_provider)
    events = _post(api)
    assert events[-1]["counted"] is True
    assert len(api.slots) == 1
    slot = api.slots[0]
    assert slot.kind == "game_plan" and slot.user_id == 7
    assert slot.settled and api.ledger.open_slots() == 0 and api.ledger.held() == 0
    assert slot.spent_usd == pytest.approx(TURN_USD) and slot.logged_usd == pytest.approx(TURN_USD)
    assert api.late == []  # the route logged the whole cost itself


def test_a_repeat_plan_comes_from_the_cache_with_no_cost_and_no_quota(fake_plan_api, monkeypatch):
    api = fake_plan_api
    monkeypatch.setattr(api.route, "LazyProvider", _good_provider)
    first = _post(api)[-1]
    monkeypatch.setattr(api.route, "LazyProvider", lambda: pytest.fail("a cached plan calls no model"))
    events = _post(api)
    again = events[-1]
    assert [e["stage"] for e in events] == ["inputs", "plan"]
    assert again["cached"] is True and again["counted"] is False and again["reason"] == "cached"
    assert again["model_used"] is True and "did not use your game plans" in again["message"]
    assert again["plan"] == first["plan"] and again["models"] == first["models"]
    assert len(api.slots) == 1  # the repeat took no slot
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 1
    assert api.runs[-1]["model"] == "none" and api.runs[-1]["stop"] == "cached"
    assert api.runs[-1]["calls"][0]["counted"] is False and len(api.runs[-1]["calls"][0]["inputs_digest"]) == 64


def test_a_failed_plan_is_not_cached(fake_plan_api, monkeypatch):
    api = fake_plan_api
    x = gi.get_gameplan_inputs(22, 70, "2026-05-01", wh=warehouse())
    bad = _plan_for(x, text="Team 22 at venue 70.")
    monkeypatch.setattr(api.route, "LazyProvider", lambda: FakeProvider([[("submit_plan", bad)], [("submit_plan", bad)]]))
    assert _post(api)[-1]["reason"] == "rejected"
    monkeypatch.setattr(api.route, "LazyProvider", _good_provider)
    again = _post(api)[-1]
    assert again.get("cached") is None and again["counted"] is True and len(api.slots) == 2
    assert api.ledger.open_slots() == 0


def test_the_spend_cap_gives_the_rules_plan(fake_plan_api, monkeypatch):
    api = fake_plan_api

    def refuse(*a, **k):
        raise spend.CapRefused("cap")
    monkeypatch.setattr(api.route.spend, "start_run", refuse)
    monkeypatch.setattr(api.route, "LazyProvider", lambda: pytest.fail("no model call over the cap"))
    events = _post(api)
    plan = events[-1]
    assert plan["reason"] == "spend_cap" and plan["counted"] is False and plan["model_used"] is False
    assert "spend limit" in plan["message"]
    assert api.pipeline.quota_used(api.conn, 7, kind="game_plan") == 0


def test_no_quota_left_frees_the_slot(fake_plan_api, monkeypatch):
    api = fake_plan_api
    monkeypatch.setattr(api.route.pipeline, "reserve", lambda *a, **k: (None, 0))
    r = api.post("/api/gameplan", json={"opponent": "22", "venue": "70", "date": "2026-05-01"},
                 headers={"X-Requested-With": "crease"})
    assert r.status_code == 429
    assert len(api.slots) == 1 and api.slots[0].settled and api.ledger.open_slots() == 0


def test_the_budget_counts_the_slot_spend():
    class Slot:
        spent_usd = 0.0

    slot = Slot()
    b = analyst.Budget(max_usd=1.0, slot=slot)
    assert b.take(2) == 2
    slot.spent_usd = 1.0  # the planner's own turns used the money; b.usd (sub-questions only) is still 0
    assert b.usd == 0 and b.take(2) == 0
    assert analyst.Budget(max_usd=1.0).take(1) == 1  # no slot: the old rule (sub-question cost only)
