"""Origin gate (app/origin.py): with ORIGIN_ONLY=on, /api needs the Vercel origin secret; health stays open."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import origin


def _client(monkeypatch, env: dict) -> TestClient:
    monkeypatch.setattr(origin, "settings", lambda: env)
    app = FastAPI()

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/thing")
    def thing():
        return {"ok": True}

    app.add_middleware(origin.OriginGate)
    return TestClient(app)


def test_off_by_default_changes_nothing(monkeypatch):
    c = _client(monkeypatch, {})
    assert c.get("/api/thing").status_code == 200


def test_on_needs_the_secret(monkeypatch):
    c = _client(monkeypatch, {"ORIGIN_ONLY": "on", "ORIGIN_SECRET": "s3cret"})
    assert c.get("/api/thing").status_code == 403
    assert c.get("/api/thing", headers={"x-origin-secret": "wrong"}).status_code == 403
    assert c.get("/api/thing", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 403
    assert c.get("/api/thing", headers={"x-origin-secret": "s3cret"}).json() == {"ok": True}
    assert c.get("/api/health").status_code == 200


def test_on_without_a_secret_fails_closed(monkeypatch):
    c = _client(monkeypatch, {"ORIGIN_ONLY": "on"})
    assert c.get("/api/thing", headers={"x-origin-secret": ""}).status_code == 403
