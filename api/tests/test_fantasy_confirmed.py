"""W-51: confirmed XI admin input (rerun under 2 s, badge) and the per-IP limit on /api/fantasy/*. No model."""
from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounts import RateLimit, User, get_conn, require_admin
from app.fantasy import confirmed as cf
from app.fantasy import pool as fp
from app.routers import fantasy as fantasy_router
from tests.warehouse_fixture import has_warehouse

NAMES = {"team1": "Reds", "team2": "Blues"}
SQUADS = {"team1": set(range(1, 16)), "team2": set(range(101, 116))}


def _has_squads() -> bool:
    try:
        from app.fantasy.squads import squad_file
        return squad_file().exists()
    except Exception:
        return False


needs_data = pytest.mark.skipif(not (has_warehouse() and _has_squads()),
                                reason="needs the DuckDB snapshot and squads_upcoming_mapped.csv")
OPENER = 75


@pytest.fixture(autouse=True)
def own_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("FANTASY_CACHE_DIR", str(tmp_path))
    fantasy_router.FANTASY_LIMIT.reset()
    yield
    fantasy_router.FANTASY_LIMIT.reset()


# ---------------------------------------------------------------- rules of the XI (no data needed)

def test_check_xi_rules():
    ok1, ok2 = list(range(1, 12)), list(range(101, 112))
    cf.check_xi(SQUADS, ok1, ok2, NAMES)
    with pytest.raises(cf.ConfirmedError, match="Reds: give 11 players. You gave 10"):
        cf.check_xi(SQUADS, ok1[:10], ok2, NAMES)
    with pytest.raises(cf.ConfirmedError, match="two times"):
        cf.check_xi(SQUADS, ok1[:10] + [1], ok2, NAMES)
    with pytest.raises(cf.ConfirmedError, match="Blues: not in the Blues squad: 1"):
        cf.check_xi(SQUADS, ok1, ok2[:10] + [1], NAMES)
    # a side with 2 squad rows that have no player_id may give 9 or 10 ids
    cf.check_xi(SQUADS, ok1[:9], ok2, NAMES, unmapped={"team1": 2})
    with pytest.raises(cf.ConfirmedError, match="give 9 to 11 players"):
        cf.check_xi(SQUADS, ok1[:8], ok2, NAMES, unmapped={"team1": 2})


def test_set_get_clear(tmp_path):
    saved = cf.set_confirmed(9, list(range(1, 12)), list(range(101, 112)), SQUADS, NAMES, by="admin 1")
    assert cf.confirmed_path(9).parent == tmp_path
    assert cf.get_confirmed(9) == saved and saved["set_by"] == "admin 1" and "@" not in saved["set_by"]
    assert cf.get_confirmed(10) is None
    assert cf.clear_confirmed(9) is True and cf.get_confirmed(9) is None and cf.clear_confirmed(9) is False


# ---------------------------------------------------------------- with the opener

def _xi_for(d: dict) -> dict[str, list[int]]:
    """11 squad players with data for each side, best projections first (a real XI is not needed for the test)."""
    out = {}
    for side in ("team1", "team2"):
        ps = [p for p in d["players"] if p["side"] == side and p["player_id"] is not None]
        ps.sort(key=lambda p: (p["projection"] is None, -(p["projection"] or 0), p["player_id"]))
        out[side] = [p["player_id"] for p in ps[:11]]
    return out


@needs_data
def test_confirmed_xi_reruns_fast_with_badge_and_xi_rule():
    before = fp.default_teams(OPENER)
    assert before["confirmed"] is None and all(p["in_confirmed_xi"] is None for p in before["players"])
    xi = _xi_for(before)
    pool = fp.get_pool(OPENER)
    ids, unmapped = fp.squad_sets(pool)
    t = time.perf_counter()
    cf.set_confirmed(OPENER, xi["team1"], xi["team2"], ids, fp._side_names(pool["fixture"]), by="admin 1",
                     unmapped=unmapped)
    after = fp.default_teams(OPENER)
    assert time.perf_counter() - t < 2.0  # rerun under 2 s
    allowed = set(xi["team1"]) | set(xi["team2"])
    assert after["confirmed"]["badge"] == "Confirmed XI"
    for key in ("h2h", "gl"):
        assert set(after[key]["player_ids"]) <= allowed
    assert {p["player_id"] for p in after["players"] if p["in_confirmed_xi"]} == allowed
    # a swap that brings in a squad player who is not in the XI names the XI rule
    team = after["h2h"]["player_ids"]
    outsider = next(p for p in after["players"] if p["player_id"] is not None and not p["in_confirmed_xi"])
    with pytest.raises(fp.tm.SwapError) as err:
        fp.swap_team(OPENER, team, team[0], outsider["player_id"], None, None)
    assert err.value.rule == "confirmed_xi" and err.value.message.startswith("XI rule:")
    cf.clear_confirmed(OPENER)
    assert fp.default_teams(OPENER)["confirmed"] is None


# ---------------------------------------------------------------- admin routes

def _client(admin: bool) -> TestClient:
    app = FastAPI()
    app.include_router(fantasy_router.router)

    def no_db():
        yield None  # a guest has no cookie, so current_user never uses it
    app.dependency_overrides[get_conn] = no_db
    if admin:
        app.dependency_overrides[require_admin] = lambda: User(1, "admin@crease.test", "admin")
    return TestClient(app)


@needs_data
def test_admin_routes():
    guest = _client(admin=False)
    assert guest.get("/api/fantasy/admin/confirmed-xi", params={"fixture_id": OPENER}).status_code == 401
    r = guest.post("/api/fantasy/admin/confirmed-xi", json={"fixture_id": OPENER, "team1": [], "team2": []},
                   headers={"X-Requested-With": "crease"})
    assert r.status_code == 401

    admin = _client(admin=True)
    xi = _xi_for(fp.default_teams(OPENER))
    body = {"fixture_id": OPENER, "team1": xi["team1"], "team2": xi["team2"]}
    assert admin.post("/api/fantasy/admin/confirmed-xi", json=body).status_code == 403  # no CSRF header
    hdr = {"X-Requested-With": "crease"}
    bad = admin.post("/api/fantasy/admin/confirmed-xi", json={**body, "team1": xi["team1"][:5]}, headers=hdr)
    assert bad.status_code == 400 and "Melbourne Renegades: give" in bad.json()["detail"]
    ok = admin.post("/api/fantasy/admin/confirmed-xi", json=body, headers=hdr)
    assert ok.status_code == 200 and ok.json()["confirmed"]["set_by"] == "admin 1"
    d = admin.get("/api/fantasy/default", params={"fixture_id": OPENER}).json()
    assert d["confirmed"]["badge"] == "Confirmed XI"
    got = admin.get("/api/fantasy/admin/confirmed-xi", params={"fixture_id": OPENER}).json()
    assert got["confirmed"]["team1"] == sorted(xi["team1"])
    clr = admin.post("/api/fantasy/admin/confirmed-xi/clear", json={"fixture_id": OPENER}, headers=hdr)
    assert clr.status_code == 200 and clr.json()["removed"] is True
    assert admin.get("/api/fantasy/default", params={"fixture_id": OPENER}).json()["confirmed"] is None


# ---------------------------------------------------------------- rate limit

def test_rate_limit_gives_429(monkeypatch):
    monkeypatch.setattr(fantasy_router, "FANTASY_LIMIT", RateLimit(3, 60))
    monkeypatch.setattr(fp, "default_teams", lambda fixture_id, max_per_side=None: {"ok": True})
    c = _client(admin=False)
    codes = [c.get("/api/fantasy/default", params={"fixture_id": OPENER}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    r = c.get("/api/fantasy/default", params={"fixture_id": OPENER})
    assert r.status_code == 429 and r.headers["Retry-After"] == "60"
    assert "wait a minute" in r.json()["detail"]
