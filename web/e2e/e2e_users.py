"""Test accounts for the Playwright tests. Run by e2e/global-setup.ts and e2e/global-teardown.ts.

    api/.venv/Scripts/python.exe web/e2e/e2e_users.py setup     make the e2e admin and user with new random passwords,
                                                                one failed "e2e review:" question to review, and
                                                                one invite code for the sign-up test (W-24b)
    api/.venv/Scripts/python.exe web/e2e/e2e_users.py cleanup   remove every e2e-*@crease.test account

Setup also writes a session for each account straight into the database, so most tests skip the
sign-in form and its limit of 10 tries per 15 minutes. Passwords and session tokens go only into
web/e2e/.users.json (gitignored). Cleanup removes only what the tests made:
the e2e accounts with their sessions, log rows, agent runs and approved examples, the "e2e review:" questions with
their saved answers, and the invite codes named "e2e ..." or made or used by an e2e account. It connects as the owner (DATABASE_URL_ADMIN).
"""
import json
import os
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "api" / "scripts"))

from app.config import settings  # noqa: E402
from app import accounts  # noqa: E402
from app.ask.pipeline import body_hash  # noqa: E402
from create_admin import set_password  # noqa: E402

USERS_FILE = Path(__file__).with_name(".users.json")
ADMIN_EMAIL = "e2e-admin@crease.test"
USER_EMAIL = "e2e-user@crease.test"
PATTERN = "e2e-%@crease.test"
INVITE_NAME = "e2e sign-up test"
REVIEW_QUESTION = "e2e review: how many sixes has Andre Russell hit in T20s?"


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def admin_url() -> str:
    """G37 (9 Dec): the tests write accounts, so they run only on a local database. .env points to Neon, so a run
    without the 3 local DATABASE_URL_* variables wrote e2e users to Neon main twice. Now it stops instead."""
    from urllib.parse import urlsplit
    url = settings()["DATABASE_URL_ADMIN"]
    host = urlsplit(url).hostname or ""
    if host not in LOCAL_HOSTS and os.environ.get("E2E_ALLOW_REMOTE_DB") != "yes":
        sys.exit(f"e2e_users: DATABASE_URL_ADMIN is not a local database (host {host}). Set the local "
                 "DATABASE_URL_ADMIN, _APP and _ASK first (README, Playwright). Nothing was changed.")
    return url


def setup() -> None:
    password, user_password = secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    with psycopg.connect(admin_url()) as conn:
        set_password(conn, ADMIN_EMAIL, password, make_admin=True)
        with conn.transaction():
            conn.execute(
                "INSERT INTO users (email, password_hash) VALUES (%(e)s, %(h)s) "
                "ON CONFLICT (email) DO UPDATE SET password_hash = EXCLUDED.password_hash",
                {"e": USER_EMAIL, "h": accounts.hash_password(user_password)},
            )
            admin_id = conn.execute("SELECT user_id FROM users WHERE email = %(e)s", {"e": ADMIN_EMAIL}).fetchone()[0]
            qt = conn.execute(
                "INSERT INTO question_texts (body, body_hash) VALUES (%(b)s, %(h)s) "
                "ON CONFLICT (body_hash) DO UPDATE SET body = EXCLUDED.body RETURNING question_text_id",
                {"b": REVIEW_QUESTION, "h": body_hash(REVIEW_QUESTION)},
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO query_log (question_text_id, visitor_hash, user_id, route, sql_text, status, error_text, "
                "created_at) VALUES (%(qt)s, 'e2e', %(u)s, 'model', 'SELECT SUM(sixes) FROM player_sixes', 'failed', "
                "'relation \"player_sixes\" does not exist', now() - interval '5 minutes')",
                {"qt": qt, "u": admin_id},
            )
        tokens = {}
        with conn.transaction():
            for role, email in (("admin", ADMIN_EMAIL), ("user", USER_EMAIL)):
                tokens[role] = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO sessions (token_hash, user_id) SELECT %(h)s, user_id FROM users WHERE email = %(e)s",
                    {"h": accounts._token_hash(tokens[role]), "e": email},
                )
        invite = ""
        if conn.execute("SELECT to_regclass('invite_codes') IS NOT NULL").fetchone()[0]:
            conn.row_factory = dict_row  # accounts.make_invite reads rows by column name
            _, invite = accounts.make_invite(conn, INVITE_NAME, admin_id)
    USERS_FILE.write_text(json.dumps({
        "admin": {"email": ADMIN_EMAIL, "password": password, "session": tokens["admin"]},
        "user": {"email": USER_EMAIL, "password": user_password, "session": tokens["user"]},
        "invite_code": invite,
    }), encoding="utf-8")


def cleanup() -> None:
    with psycopg.connect(admin_url()) as conn, conn.transaction():
        ids = [r[0] for r in conn.execute("SELECT user_id FROM users WHERE email LIKE %(p)s", {"p": PATTERN})]
        if conn.execute("SELECT to_regclass('invite_codes') IS NOT NULL").fetchone()[0]:
            conn.execute("DELETE FROM invite_codes WHERE name LIKE 'e2e %%' OR created_by = ANY(%(ids)s) "
                         "OR used_by = ANY(%(ids)s) OR revoked_by = ANY(%(ids)s)", {"ids": ids})
        if ids:
            conn.execute("DELETE FROM nl_sql_examples WHERE approved_by = ANY(%(ids)s)", {"ids": ids})
            conn.execute("UPDATE query_log SET reviewed_by = NULL WHERE reviewed_by = ANY(%(ids)s)", {"ids": ids})
            mine = "SELECT query_id FROM query_log WHERE user_id = ANY(%(ids)s)"
            conn.execute(f"DELETE FROM nl_sql_examples WHERE source_query_id IN ({mine})", {"ids": ids})
            if conn.execute("SELECT to_regclass('app_agent_runs') IS NOT NULL").fetchone()[0]:  # game plan, auction runs
                conn.execute(f"DELETE FROM app_agent_runs WHERE query_id IN ({mine})", {"ids": ids})
            conn.execute("DELETE FROM query_log WHERE user_id = ANY(%(ids)s)", {"ids": ids})
            # Rows an e2e admin changed stay; only the name of who changed them goes (7 Dec: a local setting
            # changed by the e2e admin stopped the cleanup with a foreign-key error).
            for table, col in (("app_settings", "updated_by"), ("auction_pools", "created_by"),
                               ("auction_team_plans", "reviewed_by"), ("pipeline_runs", "started_by")):
                if conn.execute("SELECT to_regclass(%(t)s) IS NOT NULL", {"t": table}).fetchone()[0]:
                    conn.execute(f"UPDATE {table} SET {col} = NULL WHERE {col} = ANY(%(ids)s)", {"ids": ids})
            conn.execute("DELETE FROM users WHERE user_id = ANY(%(ids)s)", {"ids": ids})  # sessions cascade
        conn.execute("DELETE FROM ask_cache WHERE body_hash IN "
                     "(SELECT body_hash FROM question_texts WHERE body LIKE 'e2e review:%%')")
        conn.execute("DELETE FROM question_texts t WHERE body LIKE 'e2e review:%%' "
                     "AND NOT EXISTS (SELECT 1 FROM query_log q WHERE q.question_text_id = t.question_text_id)")
    USERS_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    {"setup": setup, "cleanup": cleanup}[sys.argv[1]]()
