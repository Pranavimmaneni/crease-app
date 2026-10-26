"""Shared test setup. The page tests run against the real database (DATABASE_URL_APP in .env)."""
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import connection
from app.main import app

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
