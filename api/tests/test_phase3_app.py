"""db/phase3_app.sql and the features that need it: Analyst role, no model for guests, settings, spend cap,
CSV export, saved auction runs, plan review.

The migration runs inside one transaction as the owner (DATABASE_URL_ADMIN) and is rolled back at the end, so
the shared database does not change.
"""
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.config import settings
from app.main import app
from tests.conftest import make_user

MIGRATION = Path(__file__).resolve().parents[2] / "db" / "phase3_app.sql"
H = {"X-Requested-With": "crease"}
pytestmark = pytest.mark.skipif(not settings().get("DATABASE_URL_ADMIN"), reason="DATABASE_URL_ADMIN is not set")


@pytest.fixture
def mig():
    """A client on an owner connection with the migration applied in a transaction that is rolled back."""
    from app import accounts
    from app.db import get_conn

    conn = psycopg.connect(settings()["DATABASE_URL_ADMIN"], row_factory=dict_row)
    conn.execute(MIGRATION.read_text(encoding="utf-8"))

    def same():
        yield conn

    for limit in (accounts.SIGN_UP_LIMIT, accounts.SIGN_IN_LIMIT, accounts.GUEST_ASK_LIMIT):
        limit.reset()
    app.dependency_overrides[get_conn] = same
    c = TestClient(app)
    c.conn = conn
    try:
        yield c
    finally:
        app.dependency_overrides.pop(get_conn, None)
        conn.rollback()
        conn.close()


def sign_in(c, email, role="user"):
    uid = make_user(c.conn, email, role=role)
    assert c.post("/api/auth/signin", json={"email": email, "password": "test-password-1"}, headers=H).status_code == 200
    return uid


def test_migration_runs_twice(mig):
    mig.conn.execute(MIGRATION.read_text(encoding="utf-8"))  # every step can run again
    assert mig.conn.execute("SELECT to_regclass('auction_runs') IS NOT NULL AS ok").fetchone()["ok"]


def test_admin_upgrades_a_user_to_analyst_and_quotas_follow(mig):
    uid = make_user(mig.conn, "someone@crease.test")
    sign_in(mig, "boss@crease.test", role="admin")
    r = mig.post(f"/api/admin/users/{uid}/role", json={"role": "analyst"}, headers=H)
    assert r.status_code == 200 and r.json()["role"] == "analyst"
    assert mig.get("/api/auth/me").json()["quota"] == {"used": 0, "limit": None, "left": None}  # admin: no quota
    mig.post("/api/auth/signout", headers=H)
    mig.post("/api/auth/signin", json={"email": "someone@crease.test", "password": "test-password-1"}, headers=H)
    me = mig.get("/api/auth/me").json()
    assert me["user"]["role"] == "analyst" and me["quota"]["limit"] == 50 and me["game_plans"]["limit"] == 10


def test_settings_change_quotas_and_bad_values_are_refused(mig):
    sign_in(mig, "boss2@crease.test", role="admin")
    r = mig.post("/api/admin/settings", json={"key": "quota_ask", "value": {"user": 12, "analyst": 40,
                                                                              "admin": None}}, headers=H)
    assert r.status_code == 200 and r.json()["values"]["quota_ask"]["user"] == 12
    assert mig.post("/api/admin/settings", json={"key": "daily_cap_usd", "value": -1}, headers=H).status_code == 422
    guest = mig.post("/api/admin/settings", json={"key": "quota_ask", "value": {"guest": 5, "user": 10}}, headers=H)
    assert guest.status_code == 422 and "Guests cannot use the model" in guest.json()["detail"]
    assert mig.post("/api/admin/settings", json={"key": "nope", "value": 1}, headers=H).status_code == 422
    make_user(mig.conn, "u12@crease.test")
    mig.post("/api/auth/signout", headers=H)
    mig.post("/api/auth/signin", json={"email": "u12@crease.test", "password": "test-password-1"}, headers=H)
    assert mig.get("/api/auth/me").json()["quota"]["limit"] == 12


def test_guests_never_reach_the_model_even_after_the_migration(mig):
    from app.ask import pipeline

    class Spy:  # a provider (no generate()): it must never be called for a guest
        name = "spy"

        def chat(self, *a, **k):
            raise AssertionError("the model was called for a guest")

    r = pipeline.ask(mig.conn, "a brand new guest question that no template knows about at all",
                     user_id=None, visitor_id="guest-browser-1", model=Spy(), role="guest")
    assert r.status == "sign_in"
    qt = pipeline._question_text_id(mig.conn, "another guest question")
    assert pipeline.reserve(mig.conn, None, qt, pipeline.visitor_hash("guest-browser-1"), role="guest") == (None, 0)
    assert pipeline.quota_limit(mig.conn, "guest") == 0
    assert mig.conn.execute("SELECT COUNT(*) AS n FROM query_log WHERE user_id IS NULL AND route = 'model' "
                            "AND created_at > now() - interval '1 minute'").fetchone()["n"] == 0


def test_spend_cap_stops_model_questions(mig):
    from app.ask import pipeline

    mig.conn.execute("INSERT INTO app_agent_runs (agent, model, cost_usd) VALUES ('stats', 'test-model', 10.5)")
    uid = sign_in(mig, "capped@crease.test")

    class NoModel:  # never called: the cap stops the question first
        name = "none"

        def chat(self, *a, **k):
            raise AssertionError("the model was called after the cap")

    r = pipeline.ask(mig.conn, "how many dot balls did a made up bowler bowl in 2031 at the moon",
                     user_id=uid, visitor_id="v-cap", model=NoModel(), role="user")
    assert r.status == "cap" and "Try a suggested question" in r.message


def test_csv_export_is_for_analysts(mig):
    uid = sign_in(mig, "plainuser@crease.test")
    r = mig.post("/api/ask", json={"question": "Who scored the most runs in BBL 2023?"}, headers=H).json()
    assert r["status"] == "ok" and r["can_export"] is False and r["balls_sql"] is None
    assert mig.get(f"/api/ask/{r['query_id']}/export.csv").status_code == 403
    mig.conn.execute("UPDATE users SET role = 'analyst' WHERE user_id = %(u)s", {"u": uid})
    r = mig.post("/api/ask", json={"question": "Who scored the most runs in BBL 2023?"}, headers=H).json()
    assert r["can_export"] is True and r["balls_sql"]
    csv = mig.get(f"/api/ask/{r['query_id']}/export.csv")
    assert csv.status_code == 200 and csv.text.splitlines()[0].startswith("player,value")


def test_auction_runs_and_plan_review(mig):
    sign_in(mig, "bidder@crease.test")
    body = {"pool_version": 1, "team": "MI", "seed": 7, "summary": {"sold": 50, "teams": []}}
    assert mig.post("/api/auction/runs", json=body, headers=H).status_code == 200
    assert len(mig.get("/api/auction/runs").json()["runs"]) == 1
    assert mig.post("/api/auction/runs", json={**body, "team": "XYZ"}, headers=H).status_code == 422
    # A summary with no list of teams once stopped the /auction page for its owner (saved-runs list)
    for bad in ({"sold": 1}, {"teams": None}, {"teams": "MI"}, {"teams": [1, 2]}):
        assert mig.post("/api/auction/runs", json={**body, "summary": bad}, headers=H).status_code == 422
    assert len(mig.get("/api/auction/runs").json()["runs"]) == 1
    mig.post("/api/auth/signout", headers=H)
    sign_in(mig, "reviewer@crease.test", role="admin")
    assert mig.post("/api/admin/auction/plans/generate", headers=H).json()["stored"] == 10
    assert mig.post("/api/admin/auction/plans/MI/review", json={"approve": True}, headers=H).status_code == 200
    state = mig.get("/api/auction/state").json()
    live = {t["team"]: t for t in state["teams"]}
    assert state["plans_live"] == 1 and live["MI"]["plan"]["targets"] and live["CSK"]["plan"] is None
    view = mig.get("/api/admin/auction").json()
    assert next(p for p in view["plans"] if p["team"] == "MI")["reviewed_by"] == "reviewer@crease.test"
