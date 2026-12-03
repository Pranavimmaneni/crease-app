from fastapi.testclient import TestClient

from app.main import app


def test_health():
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_names_the_parts_and_no_error_text():
    response = TestClient(app).get("/api/ready")
    assert response.status_code in (200, 503) and set(response.json()) == {"database", "warehouse"}
    assert (response.status_code == 200) == all(response.json().values())
