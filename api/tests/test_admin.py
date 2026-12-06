"""Admin (F9): who may open it, data health numbers, and the Ask review queue.

Every test uses tx_client, so the admin, the logs and the approvals it makes are rolled back.
"""
import re
import sys
from pathlib import Path

import psycopg
import pytest

from app.ask import pipeline
from app.config import settings
from tests.conftest import make_user, needs_db

pytestmark = needs_db
HEADERS = {"X-Requested-With": "crease"}
# Ask v1 (the default engine): admin SQL runs on the warehouse through the same SQL guard as the stats agent.
FIXED_SQL = ("SELECT pl.full_name AS player, SUM(CASE WHEN b.is_six THEN 1 ELSE 0 END) AS sixes FROM core_ball b "
             "JOIN core_player pl ON pl.player_id = b.batter_id WHERE b.batter_id = 4232 AND NOT b.is_super_over "
             "GROUP BY pl.full_name")


def signed_in(client, role):
    email = f"{role}-test@crease.test"
    make_user(client.conn, email, role=role)
    r = client.post("/api/auth/signin", json={"email": email, "password": "test-password-1"}, headers=HEADERS)
    assert r.status_code == 200
    return client


def open_question(conn, question, status="failed", flagged=False):
    qt = conn.execute(
        "INSERT INTO question_texts (body, body_hash) VALUES (%(b)s, %(h)s) "
        "ON CONFLICT (body_hash) DO UPDATE SET body = EXCLUDED.body RETURNING question_text_id",
        {"b": question, "h": pipeline.body_hash(question)},
    ).fetchone()["question_text_id"]
    return conn.execute(
        "INSERT INTO query_log (question_text_id, visitor_hash, route, status, flagged_wrong, created_at) "
        "VALUES (%(qt)s, 'v', 'template', %(s)s, %(f)s, now() - interval '5 minutes') RETURNING query_id",
        {"qt": qt, "s": status, "f": flagged},
    ).fetchone()["query_id"]


@pytest.mark.parametrize("path", ["/api/admin/health", "/api/admin/review"])
def test_guests_and_users_cannot_open_admin(tx_client, path):
    assert tx_client.get(path).status_code == 401
    signed_in(tx_client, "user")
    assert tx_client.get(path).status_code == 403


def test_data_health(tx_client):
    body = signed_in(tx_client, "admin").get("/api/admin/health").json()
    assert body["total"]["balls"] == 1_222_887
    assert body["total"]["matches"] == 5_282
    assert body["total"]["with_location"] == 665_796
    assert body["competitions"] == 6
    assert len(body["checks"]) == 13 and all(c["result"] == "PASS" for c in body["checks"])
    assert body["last_run"]["status"] == "pass"
    smat = next(c for c in body["by_competition"] if c["comp"] == "SMAT")
    assert smat["with_location"] == 0
    assert "with_commentary" not in body["total"] and all("with_commentary" not in c for c in body["by_competition"])


class _NoCommentaryTable:
    """The real connection, but any SQL that names `commentary` fails as if the table did not exist."""

    def __init__(self, conn):
        self._conn = conn
        self.statements = []

    def execute(self, sql, *args, **kwargs):
        self.statements.append(sql)
        if re.search(r"commentary", sql, re.IGNORECASE):
            raise psycopg.errors.UndefinedTable('relation "commentary" does not exist')
        return self._conn.execute(sql, *args, **kwargs)


def test_data_health_works_with_no_commentary_table(tx_client):
    """W-12a: the table is dropped on the app branch (crease-v2); the data-health counts must not need it."""
    from app.routers import admin

    conn = _NoCommentaryTable(tx_client.conn)
    counts = admin._data_counts(conn)
    assert conn.statements and counts["competitions"] == 6
    assert counts["total"]["balls"] == 1_222_887
    assert set(counts["total"]) == {"matches", "balls", "with_location"}


def test_review_queue_lists_failed_and_flagged(tx_client):
    signed_in(tx_client, "admin")
    failed = open_question(tx_client.conn, "review test: a failed question")
    flagged = open_question(tx_client.conn, "review test: a flagged answer", status="ok", flagged=True)
    ok = open_question(tx_client.conn, "review test: a good answer", status="ok")
    all_ids = [i["query_id"] for i in tx_client.get("/api/admin/review").json()["items"]]
    assert failed in all_ids and flagged in all_ids and ok not in all_ids
    only_flagged = tx_client.get("/api/admin/review?kind=flagged").json()
    assert [i["query_id"] for i in only_flagged["items"]].count(flagged) == 1
    assert failed not in [i["query_id"] for i in only_flagged["items"]]


def test_admin_sql_passes_the_same_check(tx_client):
    signed_in(tx_client, "admin")
    query_id = open_question(tx_client.conn, "review test: sql check")
    for bad in ("DELETE FROM core_player WHERE player_id = 1", "SELECT * FROM users",
                "SELECT pg_sleep(10) FROM core_player"):
        r = tx_client.post(f"/api/admin/review/{query_id}/test", json={"sql": bad}, headers=HEADERS)
        assert r.status_code == 422, bad
    good = tx_client.post(f"/api/admin/review/{query_id}/test", json={"sql": FIXED_SQL}, headers=HEADERS).json()
    assert good["columns"] == ["player", "sixes"] and good["sql"].endswith("LIMIT 1001")
    assert good["rows"][0][0] == "Andre Russell" and good["rows"][0][1] > 0


def test_approve_saves_example_and_answer(tx_client):
    signed_in(tx_client, "admin")
    question = "review test: how many sixes has Andre Russell hit in T20s?"
    first = open_question(tx_client.conn, question)
    second = open_question(tx_client.conn, question, status="no_rows")
    bad = tx_client.post(f"/api/admin/review/{first}/approve", headers=HEADERS,
                         json={"sql": FIXED_SQL, "answer_template": "{player} hit {fours} fours."})
    assert bad.status_code == 422
    r = tx_client.post(f"/api/admin/review/{first}/approve", headers=HEADERS,
                       json={"sql": FIXED_SQL, "answer_template": "{player} has hit {sixes} sixes.",
                             "big_number": "sixes", "unit": "sixes"})
    assert r.status_code == 200
    body = r.json()
    assert sorted(body["fixed"]) == sorted([first, second])
    assert body["sentence"].startswith("Andre Russell has hit ")
    example = tx_client.conn.execute("SELECT * FROM nl_sql_examples WHERE example_id = %(id)s",
                                     {"id": body["example_id"]}).fetchone()
    assert example["question"] == question and example["source_query_id"] == first
    # The same question is now a free saved answer that uses the fixed SQL.
    again = tx_client.post("/api/ask", json={"question": question}, headers=HEADERS).json()
    assert again["route"] == "saved" and again["sentence"] == body["sentence"] and again["checked"]
    assert "core_ball" in again["sql"]


def test_dismiss(tx_client):
    signed_in(tx_client, "admin")
    query_id = open_question(tx_client.conn, "review test: dismiss me")
    assert tx_client.post(f"/api/admin/review/{query_id}/dismiss", headers=HEADERS).json() == {"dismissed": query_id}
    assert tx_client.post(f"/api/admin/review/{query_id}/dismiss", headers=HEADERS).status_code == 404


def test_create_admin_script():
    """create_admin makes or promotes an admin and ends old sessions. Run as the owner, then rolled back."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from create_admin import set_password

    with psycopg.connect(settings()["DATABASE_URL_ADMIN"]) as conn:
        conn.execute("SELECT 1")  # outer transaction: the script's own transaction becomes a savepoint
        try:
            assert set_password(conn, "script-test@crease.test", "test-password-1", make_admin=False) == "missing"
            assert set_password(conn, "script-test@crease.test", "test-password-1", make_admin=True) == "created"
            user_id, role = conn.execute("SELECT user_id, role FROM users "
                                         "WHERE email = 'script-test@crease.test'").fetchone()
            assert role == "admin"
            conn.execute("INSERT INTO sessions (token_hash, user_id) VALUES ('script-test', %(id)s)", {"id": user_id})
            assert set_password(conn, "script-test@crease.test", "test-password-2", make_admin=False) == "updated"
            assert conn.execute("SELECT COUNT(*) FROM sessions WHERE user_id = %(id)s",
                                {"id": user_id}).fetchone()[0] == 0
        finally:
            conn.rollback()
