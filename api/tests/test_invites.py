"""Invite wiring (plan v3 W-24b): sign-up needs a single-use code; admins make, list and revoke codes.
The code functions are in app/accounts.py (P, W-24; tests in test_limits.py). Every write is rolled back."""
import pytest

from app import accounts
from app.routers import auth
from conftest import make_user, needs_db

pytestmark = needs_db
HEADERS = {"X-Requested-With": "crease"}
PASSWORD = "test-password-1"


@pytest.fixture
def invite_on(monkeypatch):
    monkeypatch.setenv("INVITE_REQUIRED", "on")


def _sign_up(client, email, code=None):
    body = {"email": email, "password": PASSWORD}
    if code is not None:
        body["invite_code"] = code
    return client.post("/api/auth/signup", json=body, headers=HEADERS)


def _admin(client):
    make_user(client.conn, "w24b-admin@crease.test", PASSWORD, role="admin")
    r = client.post("/api/auth/signin", json={"email": "w24b-admin@crease.test", "password": PASSWORD}, headers=HEADERS)
    assert r.status_code == 200


def _users(conn, email):
    return conn.execute("SELECT COUNT(*) AS n FROM users WHERE email = %(e)s", {"e": email}).fetchone()["n"]


def test_invite_rule_is_on_by_default(monkeypatch):
    monkeypatch.delenv("INVITE_REQUIRED", raising=False)
    monkeypatch.setattr(auth, "settings", lambda: {})
    assert auth.invite_required() is True
    for off in ("off", "0", "false", "No"):
        monkeypatch.setenv("INVITE_REQUIRED", off)
        assert auth.invite_required() is False


def test_sign_up_without_a_code_is_refused(tx_client, invite_on):
    for code in (None, "", "ZZZZ-ZZZZ-ZZZZ"):
        r = _sign_up(tx_client, "w24b-nocode@crease.test", code)
        assert r.status_code == 400, r.text
        assert "invite code" in r.json()["detail"]
    assert _users(tx_client.conn, "w24b-nocode@crease.test") == 0
    assert "set-cookie" not in r.headers


def test_a_code_works_once(tx_client, invite_on):
    _, code = accounts.make_invite(tx_client.conn, "W24b Friend", None)
    r = _sign_up(tx_client, "w24b-first@crease.test", code.lower())  # typed in lower case: still fine
    assert r.status_code == 200, r.text
    assert r.json()["user"] == {"email": "w24b-first@crease.test", "role": "user"}
    used = tx_client.conn.execute("SELECT used_by IS NOT NULL AS used FROM invite_codes WHERE name = 'W24b Friend'")
    assert used.fetchone()["used"] is True
    r = _sign_up(tx_client, "w24b-second@crease.test", code)
    assert r.status_code == 400 and r.json()["detail"] == "This invite code was already used."
    assert _users(tx_client.conn, "w24b-second@crease.test") == 0


def test_an_existing_email_does_not_use_up_the_code(tx_client, invite_on):
    make_user(tx_client.conn, "w24b-taken@crease.test")
    _, code = accounts.make_invite(tx_client.conn, "W24b Taken", None)
    assert _sign_up(tx_client, "w24b-taken@crease.test", code).status_code == 409
    assert accounts.check_invite(tx_client.conn, code)  # still open


def test_admin_makes_lists_and_revokes(tx_client, invite_on):
    _admin(tx_client)
    r = tx_client.post("/api/admin/invites", json={"name": "W24b Guest"}, headers=HEADERS)
    assert r.status_code == 200, r.text
    invite_id, code = r.json()["invite_id"], r.json()["code"]
    assert len(accounts.normalize_code(code)) == 12
    assert tx_client.post("/api/admin/invites", json={"name": "w24b guest"}, headers=HEADERS).status_code == 422
    rows = {i["invite_id"]: i for i in tx_client.get("/api/admin/invites").json()["invites"]}
    assert rows[invite_id]["state"] == "open" and rows[invite_id]["name"] == "W24b Guest"
    assert all("code" not in k for i in rows.values() for k in i)  # never the code or its hash
    r = tx_client.post(f"/api/admin/invites/{invite_id}/revoke", headers=HEADERS)
    assert r.status_code == 200 and r.json()["revoked"] is True
    assert tx_client.post(f"/api/admin/invites/{invite_id}/revoke", headers=HEADERS).status_code == 404
    tx_client.cookies.clear()
    r = _sign_up(tx_client, "w24b-revoked@crease.test", code)
    assert r.status_code == 400 and r.json()["detail"] == "This invite code was withdrawn."


def test_non_admin_cannot_touch_invites(tx_client):
    assert tx_client.get("/api/admin/invites").status_code in (401, 403)
    make_user(tx_client.conn, "w24b-user@crease.test", PASSWORD)
    tx_client.post("/api/auth/signin", json={"email": "w24b-user@crease.test", "password": PASSWORD}, headers=HEADERS)
    assert tx_client.get("/api/admin/invites").status_code == 403
    assert tx_client.post("/api/admin/invites", json={"name": "X"}, headers=HEADERS).status_code == 403


def test_sign_up_closed_without_the_table(tx_client, invite_on, monkeypatch):
    monkeypatch.setattr(auth, "_invite_table", lambda conn: False)
    r = _sign_up(tx_client, "w24b-closed@crease.test", "ABCD-EFGH-JKLM")
    assert r.status_code == 503
    assert _users(tx_client.conn, "w24b-closed@crease.test") == 0

