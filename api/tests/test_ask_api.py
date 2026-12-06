"""Ask over HTTP: CSRF header, guests, the visitor cookie and "Wrong answer? Tell us".

These requests are real, so they are logged in query_log like any other. The test marks its own
rows as dismissed so they do not fill the admin review queue.
"""
import pytest

from tests.conftest import needs_db

pytestmark = needs_db
HEADERS = {"X-Requested-With": "crease"}


@pytest.fixture
def made(db):
    ids = []
    yield ids
    if ids:
        with db.transaction():
            db.execute("UPDATE query_log SET review_status = 'dismissed' WHERE query_id = ANY(%(ids)s)", {"ids": ids})


def test_post_needs_the_csrf_header(client):
    assert client.post("/api/ask", json={"question": "Chasing at Wankhede"}).status_code == 403


def test_guest_gets_a_template_answer(client, made):
    r = client.post("/api/ask", json={"question": "Chasing at Wankhede in IPL 2021-24"}, headers=HEADERS)
    body = r.json()
    made.append(body["query_id"])
    assert (body["route"], body["status"], body["big_value"]) == ("template", "ok", "60.0")
    assert "crease_visitor" in r.cookies or client.cookies.get("crease_visitor")


def test_guest_new_question_asks_to_sign_in(client, made):
    body = client.post("/api/ask", json={"question": "Test only: which keeper has the most stumpings off wides in the Blast?"},
                       headers=HEADERS).json()
    made.append(body["query_id"])
    assert body["status"] == "sign_in" and body["route"] == "none"


def test_flag_only_your_own_answer(client, made):
    body = client.post("/api/ask", json={"question": "Who gets Kohli out?"}, headers=HEADERS).json()
    made.append(body["query_id"])
    assert client.post(f"/api/ask/{body['query_id']}/flag", headers=HEADERS).json() == {"flagged": True}
    # Another browser: its own client, so it has its own visitor cookie (a per-request cookie would be ignored,
    # because the shared client already keeps the first visitor cookie).
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as other_browser:
        other_browser.cookies.set("crease_visitor", "someone-else-entirely-0000")
        other = other_browser.post(f"/api/ask/{body['query_id']}/flag", headers=HEADERS)
    assert other.status_code == 404


def test_phase1_gemini_path_is_gone(monkeypatch):
    """W-18: ASK_ENGINE=phase1 no longer reaches the October Gemini text-to-SQL path."""
    import inspect

    from app.config import settings
    from app.llm import LazyProvider
    from app.routers import ask as ask_router

    monkeypatch.setitem(settings(), "ASK_ENGINE", "phase1")
    assert isinstance(ask_router.get_model(), LazyProvider)
    assert "Gemini" not in inspect.getsource(ask_router)
