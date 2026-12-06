"""W-24 and W-60: runs at once, per-user POST limit, client_ip, invite codes, spend alert. No model call."""
import asyncio
import threading
import time
from types import SimpleNamespace as NS

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg.rows import dict_row

from app import accounts, appsettings, limits
from app.config import settings
from app.llm import anthropic_provider as ap
from app.llm import replay, spend
from app.llm.base import ModelReply, Usage

H = {"X-Requested-With": "crease"}


class FakeConn:
    def execute(self, sql, params=None):
        if "to_regclass" in sql:
            return NS(fetchone=lambda: {"ok": True})
        if "FROM app_settings" in sql:
            return NS(fetchall=lambda: [])
        if "FROM app_agent_runs" in sql:
            return NS(fetchone=lambda: {"usd": 0.0})
        raise AssertionError(sql)


class OneTurn:
    def __init__(self, gate=None):
        self.gate = gate

    def step(self):
        if self.gate is not None:
            self.gate.wait(10)
        return ModelReply("end", "plan", [], Usage(100, 10), "claude-sonnet-5-5", None, None, 0.01)

    def add_tool_results(self, results):
        pass


class FakeProvider:
    name = "fake"

    def __init__(self, chat):
        self._chat = chat

    def chat(self, role, **kw):
        return self._chat

    def role(self, role):
        return ap.AnthropicProvider(client=object()).role(role)


@pytest.fixture
def clean(monkeypatch, tmp_path):
    monkeypatch.setitem(appsettings.DEFAULTS, "daily_cap_usd", 20.0)
    monkeypatch.setitem(settings(), "LLM_REPLAY_DIR", str(tmp_path))
    monkeypatch.setattr(limits, "GATE", limits.Gate())
    monkeypatch.setattr(spend, "LEDGER", spend.Ledger())
    limits.USER_POST_LIMIT.reset()
    yield
    limits.USER_POST_LIMIT.reset()


def plan_app(provider_for_request, *, background=False):
    """A small app with the real middleware. POST /api/gameplan takes a run slot and runs one model turn."""
    app = FastAPI()

    @app.post("/api/gameplan")
    def plan():
        slot = spend.LEDGER.start(FakeConn(), "game_plan", "America/New_York", writer=lambda *a: None)
        chat = slot.wrap(provider_for_request()).chat("gameplan", system=["s"], tools=[], user="plan v SL")
        if background:  # the request ends at its deadline; the model thread goes on
            threading.Thread(target=lambda: (chat.step(), slot.release()), daemon=True).start()
            return {"status": "timeout"}
        reply = chat.step()
        slot.logged(reply.cost_usd)
        slot.release()
        return {"status": "ok", "text": reply.text}

    @app.post("/api/ask")
    def ask():
        return {"status": "ok"}

    @app.post("/api/auth/signout")
    def other():
        return {"ok": True}

    return limits.LimitsMiddleware(app)


async def _post_many(app, path, n, cookies=None):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", cookies=cookies) as c:
        return await asyncio.gather(*[c.post(path, headers=H) for _ in range(n)])


# ---------------------------------------------------------------- runs at once

def test_15_parallel_replay_runs_3_run_12_get_429(clean, monkeypatch):
    # record one plan turn, then replay it with a 5 s delay
    rec = replay.ReplayProvider("record", FakeProvider(OneTurn()))
    rec.chat("gameplan", system=["s"], tools=[], user="plan v SL").step()
    monkeypatch.setitem(settings(), "REPLAY_DELAY_S", "5")
    replayer = replay.ReplayProvider("replay", roles=ap.AnthropicProvider(client=object()))
    app = plan_app(lambda: replayer)
    t0 = time.monotonic()
    responses = asyncio.run(_post_many(app, "/api/gameplan", 15))
    took = time.monotonic() - t0
    codes = sorted(r.status_code for r in responses)
    assert codes == [200] * 3 + [429] * 12, codes
    assert all(r.json()["text"] == "plan" for r in responses if r.status_code == 200)
    assert all(int(r.headers["retry-after"]) > 0 for r in responses if r.status_code == 429)
    assert 4.5 <= took < 15  # the 3 runs waited for the replay delay, in parallel
    assert limits.GATE.active == {"plan": 0, "ask": 0} and spend.LEDGER.open_slots() == 0


def test_run_keeps_its_ticket_until_the_model_thread_ends(clean, monkeypatch):
    monkeypatch.setattr(limits, "GATE", limits.Gate({"plan": 1, "ask": 6}))
    gate = threading.Event()
    app = plan_app(lambda: FakeProvider(OneTurn(gate)), background=True)
    first = asyncio.run(_post_many(app, "/api/gameplan", 1))[0]
    assert first.status_code == 200 and first.json()["status"] == "timeout"
    assert limits.GATE.active["plan"] == 1  # the response is sent, but the model thread still runs
    assert asyncio.run(_post_many(app, "/api/gameplan", 1))[0].status_code == 429
    gate.set()
    for _ in range(100):
        if limits.GATE.active["plan"] == 0:
            break
        time.sleep(0.02)
    assert limits.GATE.active["plan"] == 0 and spend.LEDGER.open_slots() == 0
    assert asyncio.run(_post_many(app, "/api/gameplan", 1))[0].status_code == 200


def test_request_without_a_model_run_frees_its_ticket(clean):
    app = plan_app(lambda: None)
    assert [r.status_code for r in asyncio.run(_post_many(app, "/api/ask", 6))] == [200] * 6
    assert [r.status_code for r in asyncio.run(_post_many(app, "/api/ask", 6))] == [200] * 6  # all freed
    assert limits.GATE.active["ask"] == 0


def test_seventh_ask_at_once_gets_429():
    gate = limits.Gate()
    tickets = [gate.admit("ask") for _ in range(6)]
    assert all(tickets) and gate.admit("ask") is None
    tickets[0].request_done()
    assert gate.admit("ask") is not None


def test_paths_and_methods():
    assert limits.group_for("POST", "/api/gameplan") == "plan"
    assert limits.group_for("POST", "/api/auction/assistant") == "plan"
    assert limits.group_for("POST", "/api/gameplan/player") == "plan"
    assert limits.group_for("POST", "/api/ask") == "ask"
    assert limits.group_for("POST", "/api/auction/question") == "ask"  # X's W-20 box: one Ask-size run
    assert limits.group_for("POST", "/api/ask/5/flag") is None
    assert limits.group_for("GET", "/api/gameplan") is None


# ---------------------------------------------------------------- per-user POST limit

def test_per_user_post_limit(clean):
    app = plan_app(lambda: None)
    codes = [r.status_code for r in asyncio.run(_post_many(app, "/api/auth/signout", 31,
                                                           cookies={accounts.SESSION_COOKIE: "tok-a"}))]
    assert codes.count(200) == 30 and codes.count(429) == 1
    other = asyncio.run(_post_many(app, "/api/auth/signout", 1, cookies={accounts.SESSION_COOKIE: "tok-b"}))
    assert other[0].status_code == 200  # another user is not blocked
    guest = asyncio.run(_post_many(app, "/api/auth/signout", 40))
    assert all(r.status_code == 200 for r in guest)  # no cookie: per-IP limits are in the routes, not here


# ---------------------------------------------------------------- client_ip

def test_client_ip_forged_header_is_ignored(monkeypatch):
    monkeypatch.setitem(settings(), "ORIGIN_SECRET", "s3cret-for-test")
    monkeypatch.delitem(settings(), "CLIENT_IP_HEADER", raising=False)
    forged = {"x-real-ip": "1.2.3.4", "x-forwarded-for": "5.6.7.8"}
    assert accounts.ip_from(forged, "203.0.113.9") == "203.0.113.9"  # no secret: the connection's address
    assert accounts.ip_from({**forged, "x-origin-secret": "wrong"}, "203.0.113.9") == "203.0.113.9"
    assert accounts.ip_from({**forged, "x-origin-secret": "s3cret-for-test"}, "203.0.113.9") == "1.2.3.4"
    bad = {"x-real-ip": "not-an-ip", "x-origin-secret": "s3cret-for-test"}
    assert accounts.ip_from(bad, "203.0.113.9") == "203.0.113.9"
    listed = {"x-real-ip": "198.51.100.7, 10.0.0.1", "x-origin-secret": "s3cret-for-test"}
    assert accounts.ip_from(listed, None) == "198.51.100.7"
    monkeypatch.setitem(settings(), "ORIGIN_SECRET", "")
    assert accounts.ip_from({**forged, "x-origin-secret": ""}, "203.0.113.9") == "203.0.113.9"  # no secret set


def test_client_ip_on_a_request(monkeypatch):
    monkeypatch.setitem(settings(), "ORIGIN_SECRET", "s3cret-for-test")
    req = NS(headers={"X-Real-IP": "192.0.2.44", "X-Origin-Secret": "s3cret-for-test"}, client=NS(host="10.1.1.1"))
    assert limits.client_ip(req) == accounts.client_ip(req) == "192.0.2.44"


# ---------------------------------------------------------------- W-60 spend alert

def test_spend_alert_at_half_the_cap(caplog, monkeypatch):
    monkeypatch.setattr(spend, "_alerted", set())
    assert spend.check_alert(1.49, 3.0, "America/New_York") is False
    with caplog.at_level("WARNING", logger="crease.llm.spend"):
        assert spend.check_alert(1.50, 3.0, "America/New_York") is True
        assert spend.check_alert(2.00, 3.0, "America/New_York") is True
    assert sum("SPEND ALERT" in r.message for r in caplog.records) == 1  # one line a day


def test_spend_status_flag(monkeypatch):
    monkeypatch.setattr(spend, "_alerted", set())
    monkeypatch.setitem(appsettings.DEFAULTS, "daily_cap_usd", 3.0)

    class Spent(FakeConn):
        def __init__(self, usd, table=True):
            self.usd, self.table = usd, table

        def execute(self, sql, params=None):
            if "to_regclass" in sql:
                return NS(fetchone=lambda: {"ok": self.table})
            if "FROM app_agent_runs" in sql:
                return NS(fetchone=lambda: {"usd": self.usd})
            return super().execute(sql, params)

    assert spend.spend_status(Spent(1.0), "America/New_York")["alert"] is False
    s = spend.spend_status(Spent(1.6), "America/New_York")
    assert s["alert"] is True and s["share"] == pytest.approx(1.6 / 3.0, abs=1e-3)
    assert spend.spend_status(Spent(0.0, table=False), "America/New_York")["alert"] is True


# ---------------------------------------------------------------- invite codes (database, rolled back)

INVITES_DDL = """
CREATE TABLE IF NOT EXISTS invite_codes (
    invite_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code_hash   text NOT NULL UNIQUE,
    name        text NOT NULL,
    created_by  integer REFERENCES users (user_id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    used_by     integer REFERENCES users (user_id),
    used_at     timestamptz,
    revoked_at  timestamptz,
    revoked_by  integer REFERENCES users (user_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_invite_codes_open_name ON invite_codes (lower(name)) WHERE revoked_at IS NULL;
"""


@pytest.fixture
def owner_conn():
    url = settings().get("DATABASE_URL_ADMIN")
    if not url:
        pytest.skip("DATABASE_URL_ADMIN is not set")
    c = psycopg.connect(url, row_factory=dict_row)
    c.execute(INVITES_DDL)
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def _user(conn, email):
    return conn.execute("INSERT INTO users (email, password_hash) VALUES (%(e)s, '!') RETURNING user_id",
                        {"e": email}).fetchone()["user_id"]


def test_invite_single_use(owner_conn):
    invite_id, code = accounts.make_invite(owner_conn, "Parth Test", None)
    assert len(accounts.normalize_code(code)) == 12
    assert accounts.check_invite(owner_conn, code.lower().replace("-", " ")) == invite_id  # typed loosely: fine
    uid = _user(owner_conn, "w24-first@crease.test")
    assert accounts.use_invite(owner_conn, code, uid) == invite_id
    uid2 = _user(owner_conn, "w24-second@crease.test")
    with pytest.raises(accounts.InviteError) as e:
        accounts.use_invite(owner_conn, code, uid2)
    assert e.value.reason == "used"
    stored = owner_conn.execute("SELECT code_hash FROM invite_codes WHERE invite_id = %(i)s",
                                {"i": invite_id}).fetchone()["code_hash"]
    assert accounts.normalize_code(code) not in stored  # only the hash is kept


def test_invite_revoked_unknown_missing_and_one_per_person(owner_conn):
    invite_id, code = accounts.make_invite(owner_conn, "Kaitlyn Test", None)
    with pytest.raises(ValueError):
        accounts.make_invite(owner_conn, "kaitlyn  test", None)  # one open code per person
    assert accounts.revoke_invite(owner_conn, invite_id, None) is True
    uid = _user(owner_conn, "w24-revoked@crease.test")
    with pytest.raises(accounts.InviteError) as e:
        accounts.use_invite(owner_conn, code, uid)
    assert e.value.reason == "revoked"
    for bad, reason in (("ZZZZ-ZZZZ-ZZZZ", "unknown"), ("", "missing"), (None, "missing")):
        with pytest.raises(accounts.InviteError) as e:
            accounts.check_invite(owner_conn, bad)
        assert e.value.reason == reason
    _, new_code = accounts.make_invite(owner_conn, "Kaitlyn Test", None)  # a new code after the withdrawal
    states = {r["name"]: r["state"] for r in accounts.list_invites(owner_conn) if "Test" in r["name"]}
    assert states["Kaitlyn Test"] in ("open", "revoked")
    assert all("code" not in k for r in accounts.list_invites(owner_conn) for k in r)
