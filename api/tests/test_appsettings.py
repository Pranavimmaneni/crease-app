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


# ---------------------------------------------------------------- W-23: failed runs, assistant quota, repeats

def _user(conn, email):
    return conn.execute("INSERT INTO users (email, password_hash) VALUES (%(e)s, '!') RETURNING user_id",
                        {"e": email}).fetchone()["user_id"]


def _model_row(conn, user_id, mode, status, error):
    qt = pipeline._question_text_id(conn, f"w23 row {mode} {status} {error}")
    conn.execute("INSERT INTO query_log (question_text_id, visitor_hash, user_id, route, mode, status, error_text) "
                 "VALUES (%(qt)s, 'v-w23', %(u)s, 'model', %(m)s, %(s)s, %(e)s)",
                 {"qt": qt, "u": user_id, "m": mode, "s": status, "e": error})


def test_fourth_failed_run_of_the_day_counts(conn):
    if not appsettings.migrated(conn):
        pytest.skip("phase3_app.sql is not on this database")
    uid = _user(conn, "w23-failed@crease.test")
    for _ in range(3):
        _model_row(conn, uid, "game_plan", "failed", pipeline.NOT_COUNTED + "timeout: x")
    assert pipeline.quota_used(conn, uid, kind="game_plan") == 0  # 3 failed runs are free
    _model_row(conn, uid, "game_plan", "failed", pipeline.NOT_COUNTED + "timeout: x")
    assert pipeline.quota_used(conn, uid, kind="game_plan") == 1  # the 4th counts
    _model_row(conn, uid, "stats", "failed", pipeline.NOT_COUNTED + "model: server")
    assert pipeline.quota_used(conn, uid, kind="ask") == 1  # the free 3 are shared by all kinds
    _model_row(conn, uid, "stats", "ok", None)
    assert pipeline.quota_used(conn, uid, kind="ask") == 2
    assert pipeline.quota_used(conn, uid, kind="auction_assistant") == 0


def test_second_assistant_run_is_refused(conn):
    if not appsettings.migrated(conn):
        pytest.skip("phase3_app.sql is not on this database")
    uid = _user(conn, "w23-assistant@crease.test")
    qt = pipeline._question_text_id(conn, "Auction plan for RR")
    first, left = pipeline.reserve(conn, uid, qt, "v-w23", role="user", kind="auction_assistant")
    assert first is not None and left == 0
    assert conn.execute("SELECT mode FROM query_log WHERE query_id = %(q)s", {"q": first}).fetchone()["mode"] == \
        "auction"
    second, _ = pipeline.reserve(conn, uid, qt, "v-w23", role="user", kind="auction_assistant")
    assert second is None
    # the assistant run does not use an Ask question or a game plan
    assert pipeline.quota_used(conn, uid, kind="ask") == 0 and pipeline.quota_used(conn, uid, kind="game_plan") == 0
    assert pipeline.quota(conn, uid, "user", kind="auction_assistant") == {"used": 1, "limit": 1, "left": 0}


def test_repeat_text_answer_is_free_and_takes_no_quota(conn, monkeypatch, tmp_path):
    from app import runcache

    monkeypatch.setitem(settings(), "RUNCACHE_DIR", str(tmp_path))
    runcache.clear_memory()
    question = "w23 repeat: what does a free hit mean in T20?"
    runcache.put("ask_text", question, {"sentence": "A free hit follows a no-ball.",
                                        "citations": [{"label": "Law 21", "url": "https://example.test/law21"}]})
    uid = _user(conn, "w23-repeat@crease.test")

    class NoModel:
        name = "none"

        def chat(self, *a, **k):
            raise AssertionError("the model was called for a saved answer")

        structured = chat

    r = pipeline.ask(conn, question, user_id=uid, visitor_id="v-w23", model=NoModel(), role="user")
    assert (r.route, r.status, r.mode, r.sentence) == ("saved", "ok", "text", "A free hit follows a no-ball.")
    assert pipeline.quota_used(conn, uid) == 0 and spend.LEDGER.open_slots() == 0
    g = pipeline.ask(conn, question, user_id=None, visitor_id="v-guest", model=NoModel(), role="guest")
    assert (g.route, g.status) == ("saved", "ok")  # guests get saved answers too
    runcache.clear_memory()


def test_assistant_quota_setting_is_validated():
    assert appsettings.validate("quota_auction_assistant", {"user": 1, "analyst": 2, "admin": None}) == \
        {"user": 1, "analyst": 2, "admin": None}
    with pytest.raises(ValueError):
        appsettings.validate("quota_auction_assistant", {"guest": 1})
