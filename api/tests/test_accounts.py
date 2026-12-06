"""Accounts (F8) and the Users table in docs/PRD.md: sign up, sign in, sign out, sessions, limits, quota.

Every test uses tx_client, so the users and sessions it makes are rolled back.
"""
import pytest

from app import accounts
from app.routers.ask import get_model
from app.main import app
from tests.conftest import make_user, needs_db

pytestmark = needs_db
HEADERS = {"X-Requested-With": "crease"}
PASSWORD = "test-password-1"


def without_assistant(body: dict, want) -> dict:
    """The answer without "auction_assistant" (W-23 line 7 for L: routers/auth.py adds it next to "game_plans").
    Before L adds it the key is absent; after, it must be `want`. Then L or P makes the key required."""
    body = dict(body)
    got = body.pop("auction_assistant", "absent")
    assert got in ("absent", want), got
    return body


def sign_up(client, email="new-user@crease.test", password=PASSWORD):
    return client.post("/api/auth/signup", json={"email": email, "password": password}, headers=HEADERS)


def sign_in(client, email, password=PASSWORD):
    return client.post("/api/auth/signin", json={"email": email, "password": password}, headers=HEADERS)


def test_sign_up_makes_a_user_and_a_session(tx_client):
    r = sign_up(tx_client, "New-User@Crease.test")
    assert r.status_code == 200
    assert without_assistant(r.json(), {"used": 0, "limit": 1, "left": 1}) == {
                        "user": {"email": "new-user@crease.test", "role": "user"},
                        "quota": {"used": 0, "limit": 10, "left": 10},
                        "game_plans": {"used": 0, "limit": 2, "left": 2}}
    cookie = r.headers["set-cookie"].lower()
    assert "crease_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    user = tx_client.conn.execute("SELECT * FROM users WHERE email = 'new-user@crease.test'").fetchone()
    assert user["role"] == "user" and user["password_hash"].startswith("$argon2id$")
    token = tx_client.cookies.get(accounts.SESSION_COOKIE)
    stored = tx_client.conn.execute("SELECT token_hash FROM sessions WHERE user_id = %(id)s",
                                    {"id": user["user_id"]}).fetchone()["token_hash"]
    assert stored != token and len(stored) == 64
    assert tx_client.get("/api/auth/me").json()["user"]["email"] == "new-user@crease.test"


def test_sign_up_refuses_bad_input(tx_client):
    assert sign_up(tx_client, "not-an-email").status_code == 422
    assert sign_up(tx_client, "short@crease.test", "seven77").status_code == 422
    assert sign_up(tx_client, "taken@crease.test").status_code == 200
    assert sign_up(tx_client, "TAKEN@crease.test").status_code == 409


def test_posts_need_the_csrf_header(tx_client):
    r = tx_client.post("/api/auth/signup", json={"email": "x@crease.test", "password": PASSWORD})
    assert r.status_code == 403


def test_sign_in_and_sign_out(tx_client):
    make_user(tx_client.conn, "member@crease.test")
    wrong = sign_in(tx_client, "member@crease.test", "wrong-password")
    unknown = sign_in(tx_client, "nobody@crease.test")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "Wrong email or password."}

    assert sign_in(tx_client, "MEMBER@crease.test").json()["user"]["email"] == "member@crease.test"
    token = tx_client.cookies.get(accounts.SESSION_COOKIE)
    out = tx_client.post("/api/auth/signout", headers=HEADERS).json()
    assert without_assistant(out, None) == {"user": None, "quota": None, "game_plans": None}
    assert tx_client.conn.execute("SELECT COUNT(*) AS n FROM sessions s JOIN users u USING (user_id) "
                                  "WHERE u.email = 'member@crease.test'").fetchone()["n"] == 0
    # The old token no longer works, even if a browser kept it.
    tx_client.cookies.set(accounts.SESSION_COOKIE, token)
    assert tx_client.get("/api/auth/me").json()["user"] is None


def test_expired_session_is_a_guest(tx_client):
    make_user(tx_client.conn, "expired@crease.test")
    sign_in(tx_client, "expired@crease.test")
    tx_client.conn.execute("UPDATE sessions SET expires_at = now() - interval '1 second' "
                           "WHERE user_id = (SELECT user_id FROM users WHERE email = 'expired@crease.test')")
    assert without_assistant(tx_client.get("/api/auth/me").json(), None) == {"user": None, "quota": None,
                                                                              "game_plans": None}


def test_sign_in_limit_is_10_per_15_minutes(tx_client):
    for _ in range(10):
        assert sign_in(tx_client, "nobody@crease.test", "wrong-password").status_code == 401
    assert sign_in(tx_client, "nobody@crease.test", "wrong-password").status_code == 429


def test_sign_up_limit_is_5_per_hour(tx_client):
    for n in range(5):
        assert sign_up(tx_client, f"limit{n}@crease.test").status_code == 200
    assert sign_up(tx_client, "limit5@crease.test").status_code == 429


def test_guest_ask_limit_is_30_per_minute(tx_client):
    for _ in range(30):
        accounts.GUEST_ASK_LIMIT.hit("testclient")
    r = tx_client.post("/api/ask", json={"question": "Chasing at Wankhede"}, headers=HEADERS)
    assert r.status_code == 429


class FakeModel:
    name = "fake"

    def __init__(self):
        self.calls = 0

    def generate(self, prompt):
        self.calls += 1
        return {"refuse": False, "reason": "", "answer_template": "{player} has {runs} runs.", "big_number": "runs",
                "unit": "runs", "sql": "SELECT p.full_name AS player, SUM(m.runs) AS runs FROM mv_batter_phase m "
                                       "JOIN players p ON p.player_id = m.batter_id WHERE m.batter_id = 669 "
                                       "GROUP BY p.full_name"}


@pytest.fixture
def fake_model():
    model = FakeModel()
    app.dependency_overrides[get_model] = lambda: model
    yield model
    app.dependency_overrides.pop(get_model, None)


NEW_QUESTION = "How many runs has Suryakumar Yadav made in every T20 he played, all teams together?"


def test_guest_new_question_never_reaches_the_model(tx_client, fake_model):
    body = tx_client.post("/api/ask", json={"question": NEW_QUESTION}, headers=HEADERS).json()
    assert body["status"] == "sign_in" and fake_model.calls == 0


def test_signed_in_user_reaches_the_model_and_uses_quota(tx_client, fake_model):
    sign_up(tx_client, "asker@crease.test")
    body = tx_client.post("/api/ask", json={"question": NEW_QUESTION}, headers=HEADERS).json()
    assert (body["route"], body["status"], body["quota_left"]) == ("model", "ok", 9)
    assert fake_model.calls == 1
    assert tx_client.get("/api/auth/me").json()["quota"] == {"used": 1, "limit": 10, "left": 9}
    history = tx_client.get("/api/auth/history").json()["questions"]
    assert [q["question"] for q in history] == [NEW_QUESTION]


def test_eleventh_new_question_is_blocked(tx_client, fake_model):
    user_id = sign_up(tx_client, "busy@crease.test") and tx_client.conn.execute(
        "SELECT user_id FROM users WHERE email = 'busy@crease.test'").fetchone()["user_id"]
    qt = tx_client.conn.execute("INSERT INTO question_texts (body, body_hash) VALUES ('quota test', 'quota-test') "
                                "RETURNING question_text_id").fetchone()["question_text_id"]
    for _ in range(10):
        tx_client.conn.execute("INSERT INTO query_log (question_text_id, visitor_hash, user_id, route, status) "
                               "VALUES (%(qt)s, 'v', %(u)s, 'model', 'ok')", {"qt": qt, "u": user_id})
    body = tx_client.post("/api/ask", json={"question": NEW_QUESTION}, headers=HEADERS).json()
    assert body["status"] == "quota" and fake_model.calls == 0
    assert tx_client.get("/api/auth/me").json()["quota"]["left"] == 0


def test_history_needs_sign_in(tx_client):
    assert tx_client.get("/api/auth/history").status_code == 401
