"""W-23: saved run results keyed on the request and the data version. No database, no model."""
import pytest

from app import runcache
from app.config import settings


@pytest.fixture(autouse=True)
def rc_dir(tmp_path, monkeypatch):
    monkeypatch.setitem(settings(), "RUNCACHE_DIR", str(tmp_path))
    monkeypatch.delitem(settings(), "RUNCACHE", raising=False)
    runcache.clear_memory()
    yield tmp_path
    runcache.clear_memory()


PLAN_REQ = {"opponent": 5, "venue": 12, "date": "2026-12-22", "own_team": None}


def test_put_then_get_same_version():
    assert runcache.get("game_plan", PLAN_REQ, version="v2") is None
    runcache.put("game_plan", PLAN_REQ, {"plan": {"summary": "x"}, "cost_usd": 0.21}, version="v2")
    assert runcache.get("game_plan", PLAN_REQ, version="v2") == {"plan": {"summary": "x"}, "cost_usd": 0.21}


def test_new_data_version_is_a_miss():
    runcache.put("game_plan", PLAN_REQ, {"plan": 1}, version="v2")
    assert runcache.get("game_plan", PLAN_REQ, version="v3") is None


def test_file_survives_a_restart(rc_dir):
    runcache.put("auction_assistant", {"team": "RR", "brief": None, "pool": 7}, {"plan": 2}, version="v2")
    runcache.clear_memory()  # a new process
    assert runcache.get("auction_assistant", {"team": "RR", "brief": None, "pool": 7}, version="v2") == {"plan": 2}
    assert len(list(rc_dir.glob("auction_assistant-*.json"))) == 1


def test_text_question_is_normalized():
    runcache.put("ask_text", "What is  a Free Hit?", {"sentence": "s"}, version="v2")
    assert runcache.get("ask_text", "what is a free hit?", version="v2") == {"sentence": "s"}
    assert runcache.get("ask_text", "what is a no ball?", version="v2") is None


def test_kinds_are_separate_and_unknown_kind_fails():
    runcache.put("game_plan", PLAN_REQ, {"plan": 1}, version="v2")
    assert runcache.get("player_plan", PLAN_REQ, version="v2") is None
    with pytest.raises(ValueError):
        runcache.key("nonsense", PLAN_REQ, "v2")


def test_off_switch(monkeypatch):
    monkeypatch.setitem(settings(), "RUNCACHE", "off")
    runcache.put("game_plan", PLAN_REQ, {"plan": 1}, version="v2")
    assert runcache.get("game_plan", PLAN_REQ, version="v2") is None


def test_bad_file_is_ignored(rc_dir):
    k = runcache.key("game_plan", PLAN_REQ, "v2")
    (rc_dir / f"{k}.json").write_text("{not json", encoding="utf-8")
    assert runcache.get("game_plan", PLAN_REQ, version="v2") is None


def test_default_key_uses_the_data_version(monkeypatch):
    from app.data import version

    version.data_version.cache_clear()
    monkeypatch.setitem(settings(), "DATA_VERSION", "v9")
    try:
        assert version.data_version() == "v9"
        assert runcache.key("game_plan", PLAN_REQ) == runcache.key("game_plan", PLAN_REQ, "v9")
    finally:
        version.data_version.cache_clear()


def test_data_version_from_file_name(monkeypatch, tmp_path):
    from app.data import version

    f = tmp_path / "crease_v3.duckdb"
    f.write_bytes(b"x")
    monkeypatch.delitem(settings(), "DATA_VERSION", raising=False)
    monkeypatch.setitem(settings(), "WAREHOUSE_BACKEND", "duckdb")
    monkeypatch.setitem(settings(), "WAREHOUSE_DUCKDB", str(f))
    version.data_version.cache_clear()
    try:
        assert version.data_version() == "v3"
        g = tmp_path / "crease.duckdb"
        g.write_bytes(b"y")
        monkeypatch.setitem(settings(), "WAREHOUSE_DUCKDB", str(g))
        version.data_version.cache_clear()
        assert version.data_version().startswith("f-")
    finally:
        version.data_version.cache_clear()
