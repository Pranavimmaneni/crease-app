"""Shared test setup. The page tests run against the real database (DATABASE_URL_APP in .env).

Tests never call a real model: MODEL_PROVIDER is set to OFF before the app reads its settings, so a key in .env
is not used (tests swap in fakes). Set TEST_MODEL_PROVIDER=GEMINI (or ANTHROPIC) to run a live model test.
"""
import os

os.environ["MODEL_PROVIDER"] = os.environ.get("TEST_MODEL_PROVIDER", "OFF")
# Sign-up needs an invite code in the app (W-24b). Most tests sign up freely; test_invites.py turns the rule on.
os.environ.setdefault("INVITE_REQUIRED", "off")
# The older page tests use the player IDs of the midterm copy on Postgres. test_pages_duck.py tests the warehouse path.
os.environ.setdefault("PAGES_BACKEND", "postgres")
# Tests sign up with addresses at crease.test and must not use DNS. test_emailcheck.py tests the domain check.
os.environ.setdefault("EMAIL_DOMAIN_CHECK", "off")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import connection  # noqa: E402
from app.main import app  # noqa: E402

IPL_2021_24 = {"comp": "IPL", "from": 2021, "to": 2024}

needs_db = pytest.mark.skipif(not settings().get("DATABASE_URL_APP"), reason="DATABASE_URL_APP is not set")


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def db():
    """A raw connection for independent checks. Same login role as the API."""
    with connection() as conn:
        yield conn


def one(db, sql, params=None):
    """First column of the first row."""
    row = db.execute(sql, params or {}).fetchone()
    return None if row is None else next(iter(row.values()))


@pytest.fixture
def tx_client():
    """A client whose API writes all happen in one transaction that is rolled back at the end.

    Users, sessions, logs and approvals made by the test never stay in the database. The rate limits are
    reset first, so tests do not trip each other. The connection is on `tx_client.conn`.
    """
    import psycopg
    from psycopg.rows import dict_row

    from app import accounts
    from app.db import get_conn

    conn = psycopg.connect(settings()["DATABASE_URL_APP"], row_factory=dict_row)
    conn.execute("SELECT 1")  # open the outer transaction now, so the API's own transactions become savepoints

    def same_connection():
        yield conn

    for limit in (accounts.SIGN_UP_LIMIT, accounts.SIGN_IN_LIMIT, accounts.GUEST_ASK_LIMIT):
        limit.reset()
    app.dependency_overrides[get_conn] = same_connection
    c = TestClient(app)
    c.conn = conn
    try:
        yield c
    finally:
        app.dependency_overrides.pop(get_conn, None)
        conn.rollback()
        conn.close()


def make_user(conn, email, password="test-password-1", role="user"):
    from app import accounts

    return conn.execute(
        "INSERT INTO users (email, password_hash, role) VALUES (%(e)s, %(h)s, %(r)s) RETURNING user_id",
        {"e": email, "h": accounts.hash_password(password), "r": role},
    ).fetchone()["user_id"]
