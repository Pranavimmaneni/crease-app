"""W-7 on the database: an Ask model run holds a spend slot and logs its cost once. Fake model, rolled back."""
import psycopg
import pytest
from psycopg.rows import dict_row

from app import appsettings
from app.ask import pipeline
from app.config import settings
from app.llm import spend
from app.llm.base import ModelReply, Usage
from tests.conftest import needs_db

pytestmark = needs_db


@pytest.fixture
def conn():
    c = psycopg.connect(settings()["DATABASE_URL_APP"], row_factory=dict_row)
    try:
        yield c
    finally:
        c.rollback()
        c.close()


class OneTurnChat:
    def step(self):
        return ModelReply("end", "I cannot answer.", [], Usage(1000, 50), "claude-sonnet-5-5", None, None, 0.0025)

    def add_tool_results(self, results):
        pass


class FakeProvider:  # a provider from app.llm (no generate()): the Ask v1 path
    name = "fake-provider"

    def __init__(self, seen):
        self.seen = seen

    def chat(self, role, **kw):
        self.seen.append(role)
        return OneTurnChat()


def test_ask_model_run_holds_a_slot_and_logs_its_cost_once(conn, monkeypatch):
    if not appsettings.table_exists(conn, "app_agent_runs"):
        pytest.skip("app_agent_runs is not on this database")
    late = []
    monkeypatch.setattr(spend, "write_late_row", lambda *a: late.append(a))
    held = []
    real_start = spend.start_run

    def start(*a, **k):
        slot = real_start(*a, **k)
        held.append(spend.held_usd())
        return slot

    monkeypatch.setattr(spend, "start_run", start)
    user_id = conn.execute("INSERT INTO users (email, password_hash) VALUES ('w7-slot@crease.test', '!') "
                           "RETURNING user_id").fetchone()["user_id"]
    seen = []
    r = pipeline.ask(conn, "w7 slot test: strike rate of a made up batter against the moon in 2031",
                     user_id=user_id, visitor_id="v-w7", model=FakeProvider(seen), role="user", mode="stats")
    assert seen == ["stats"] and r.route == "model"
    assert held and held[0] >= spend.RESERVE_USD["ask"]  # the money was held while the run was open
    assert spend.LEDGER.open_slots() == 0 and spend.held_usd() == 0  # released at the end
    rows = conn.execute("SELECT agent, cost_usd FROM app_agent_runs WHERE query_id = %(q)s",
                        {"q": r.query_id}).fetchall()
    assert [(x["agent"], float(x["cost_usd"])) for x in rows] == [("stats", 0.0025)]
    assert late == []  # the caller logged every turn: no late row


def test_cap_refusal_takes_no_quota(conn, monkeypatch):
    def refuse(*a, **k):
        raise spend.CapRefused("cap")

    monkeypatch.setattr(spend, "start_run", refuse)
    user_id = conn.execute("INSERT INTO users (email, password_hash) VALUES ('w7-cap@crease.test', '!') "
                           "RETURNING user_id").fetchone()["user_id"]
    r = pipeline.ask(conn, "w7 cap test: dot balls of a made up bowler on the moon", user_id=user_id,
                     visitor_id="v-w7", model=FakeProvider([]), role="user", mode="stats")
    assert r.status == "cap" and pipeline.quota_used(conn, user_id) == 0
