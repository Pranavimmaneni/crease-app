"""W-22: default XI from the mapped squad file, role and side limits, captain and vice-captain, GL team, swaps,
India pool, API for guests (200, no quota row, no app database). No model.

Part 1 has no warehouse (made-up pools). Part 2 uses the warehouse and the mapped squad file (BBL 16 opener,
fixture 75: Melbourne Renegades v Perth Scorchers, 12 Dec 2026).
"""
from __future__ import annotations

import ast
import csv
import itertools
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.fantasy import pool as fp
from app.fantasy import team as tm
from app.fantasy.points import history_points, match_points
from app.fantasy.rules import ROLES, load_rules
from app.fantasy.squads import NO_SOURCE, load_squads, squad_file
from app.routers import fantasy as fantasy_router
from tests.warehouse_fixture import has_warehouse, warehouse

RULES = load_rules()
LIMITS = RULES["team"]["role_limits"]
SIDES = {"team1": "Team One", "team2": "Team Two"}

# ---------------------------------------------------------------- 1. no warehouse


def test_percentile_and_projection():
    assert tm.percentile([10, 20, 30, 40, 50], 0.2) == 18.0
    assert tm.percentile([10, 20, 30, 40, 50], 0.8) == 42.0
    assert tm.percentile([], 0.5) is None
    p = tm.projection([50, 40, 30, 20, 10, 0], 6)
    assert p == {"projection": 25.0, "floor": 10.0, "ceiling": 40.0, "gl_score": 40.0}
    assert tm.projection([50, 40, 30, 20, 10], 5)["gl_score"] is None          # GL score only from 6 matches
    assert tm.projection([50, 40], 2)["projection"] is None                     # under 3 matches: no data
    assert tm.projection([], 0) == {"projection": None, "floor": None, "ceiling": None, "gl_score": None}


def make_pool(spec: list[tuple[str, str, float | None]]) -> list[dict]:
    return [{"player_id": i + 1, "name": f"P{i + 1}", "side": side, "role": role, "projection": proj,
             "gl_score": proj} for i, (side, role, proj) in enumerate(spec)]


def brute_force(pool, score, max_per_side):
    best = None
    cands = [p for p in pool if score(p) is not None]
    for combo in itertools.combinations(cands, 11):
        try:
            tm.check_team(list(combo), LIMITS, max_per_side, SIDES)
        except tm.SwapError:
            continue
        total = round(sum(score(p) for p in combo), 6)
        if best is None or total > best:
            best = total
    return best


SPEC = [  # 16 players: strong team1 batters to push the side limit, few keepers
    ("team1", "BAT", 90), ("team1", "BAT", 85), ("team1", "BAT", 80), ("team1", "AR", 75), ("team1", "AR", 70),
    ("team1", "BOWL", 65), ("team1", "BOWL", 60), ("team1", "WK", 55), ("team1", "BOWL", 50),
    ("team2", "WK", 20), ("team2", "BAT", 30), ("team2", "BOWL", 25), ("team2", "BOWL", 15), ("team2", "AR", 10),
    ("team2", "BAT", None), ("team2", "WK", None),
]


@pytest.mark.parametrize("max_per_side", [7, 8, 10])
def test_best_team_is_exact_and_keeps_rules(max_per_side):
    pool = make_pool(SPEC)
    score = lambda p: p["projection"]  # noqa: E731
    ids = tm.best_team(pool, score, LIMITS, max_per_side)
    picked = [p for p in pool if p["player_id"] in ids]
    assert len(picked) == 11
    tm.check_team(picked, LIMITS, max_per_side, SIDES)
    assert all(p["projection"] is not None for p in picked)
    assert round(sum(p["projection"] for p in picked), 6) == brute_force(pool, score, max_per_side)
    assert tm.side_counts(picked)["team1"] == min(max_per_side, 9)


def test_best_team_none_when_rules_cannot_be_kept():
    pool = make_pool([("team1", "BAT", 50)] * 6 + [("team2", "BAT", 40)] * 6)  # no WK, no BOWL
    assert tm.best_team(pool, lambda p: p["projection"], LIMITS, 7) is None


def test_captains_and_total():
    pool = make_pool([("team1", "BAT", 10), ("team1", "BAT", 30), ("team2", "BOWL", 20), ("team2", "WK", None)])
    c, v = tm.captains(pool, lambda p: p["projection"])
    assert (c, v) == (2, 3)
    # 10 + 30x2 + 20x1.5 + 0
    assert tm.team_total(pool, c, v, lambda p: p["projection"], RULES["multipliers"]) == 100.0


# A legal team from SPEC (ids 1-16), max 7 per side. team1: 1, 2, 3 BAT, 4 AR, 6, 7 BOWL, 8 WK (7 players);
# team2: 10 WK, 11 BAT, 12 BOWL, 14 AR. Roles: WK 2, BAT 4, AR 2, BOWL 3.
BASE = [1, 2, 3, 4, 6, 7, 8, 10, 11, 12, 14]


def _by_id():
    by_id = {p["player_id"]: p for p in make_pool(SPEC)}
    tm.check_team([by_id[i] for i in BASE], LIMITS, 7, SIDES)
    return by_id


def test_swap_role_rule_is_named():
    by_id = _by_id()
    with pytest.raises(tm.SwapError) as err:  # BOWL 3 -> 2
        tm.swap(by_id, BASE, 12, 15, None, None, LIMITS, 7, SIDES)
    assert err.value.rule == "role_limits"
    assert err.value.message == "Role rule: BOWL must be 3 to 6. After this swap the team has 2 BOWL."
    one_wk = [13 if i == 10 else i for i in BASE]  # WK 1
    with pytest.raises(tm.SwapError) as err:  # WK 1 -> 0
        tm.swap(by_id, one_wk, 8, 5, None, None, LIMITS, 7, SIDES)
    assert err.value.rule == "role_limits"
    assert err.value.message.startswith("Role rule: WK must be 1 to 4")


def test_swap_side_rule_is_named():
    by_id = _by_id()
    with pytest.raises(tm.SwapError) as err:  # team1 7 -> 8
        tm.swap(by_id, BASE, 12, 9, None, None, LIMITS, 7, SIDES)
    assert err.value.rule == "max_per_side"
    assert err.value.message == ("Side rule: at most 7 players from one team. "
                                 "After this swap the team has 8 from Team One.")
    done = tm.swap(by_id, BASE, 12, 9, None, None, LIMITS, 8, SIDES)  # allowed when the setting is 8
    assert 9 in done["ids"] and 12 not in done["ids"]


def test_swap_other_rules_and_captain_moves():
    by_id = _by_id()
    for args, rule in [((1, 999), "squad"), ((5, 9), "out_not_in_team"), ((1, 2), "in_already_in_team")]:
        with pytest.raises(tm.SwapError) as err:
            tm.swap(by_id, BASE, *args, 1, 2, LIMITS, 10, SIDES)
        assert err.value.rule == rule
    with pytest.raises(tm.SwapError) as err:
        tm.swap(by_id, BASE, 3, 15, 1, 1, LIMITS, 10, SIDES)
    assert err.value.rule == "captain"
    with pytest.raises(tm.SwapError) as err:
        tm.swap(by_id, BASE, 3, 15, 5, 1, LIMITS, 10, SIDES)  # captain not in the team
    assert err.value.rule == "captain"
    with pytest.raises(tm.SwapError) as err:
        tm.swap(by_id, BASE + [1], 3, 15, 1, 2, LIMITS, 10, SIDES)
    assert err.value.rule == "team_size"
    # the captain goes out: the new player (a BAT with no data) is the captain
    done = tm.swap(by_id, BASE, 1, 15, 1, 2, LIMITS, 7, SIDES)
    assert done["captain"] == 15 and done["vice_captain"] == 2 and 1 not in done["ids"]


# ---------------------------------------------------------------- 2. warehouse + squad file

needs_data = pytest.mark.skipif(not (has_warehouse() and squad_file().exists()),
                                reason="needs the DuckDB snapshot and squads_upcoming_mapped.csv")
OPENER = 75


def csv_rows(team: str) -> list[dict]:
    with squad_file().open(newline="", encoding="utf-8-sig") as fh:
        return [r for r in csv.DictReader(fh) if r["league"] == "BBL" and r["team"] == team]


@needs_data
def test_opener_fixture_is_from_ref_fixtures():
    fx = fp.fixture(OPENER, warehouse())
    assert (fx["match_date"], fx["team1_name"], fx["team2_name"]) == (
        "2026-12-12", "Melbourne Renegades", "Perth Scorchers")
    assert fx["venue_name"] == "MA Chidambaram Stadium"


@needs_data
def test_default_xi_comes_from_the_squad_file_only():
    d = fp.default_teams(OPENER)
    squad_ids = {int(float(r["player_id"])) for t in ("Melbourne Renegades", "Perth Scorchers")
                 for r in csv_rows(t) if r["player_id"]}
    n_rows = sum(len(csv_rows(t)) for t in ("Melbourne Renegades", "Perth Scorchers"))
    assert len(d["players"]) == n_rows  # every row kept, also "no data in our sources"
    by_id = {p["player_id"]: p for p in d["players"] if p["player_id"] is not None}
    for key in ("h2h", "gl"):
        t = d[key]
        assert len(t["player_ids"]) == 11 and len(set(t["player_ids"])) == 11
        assert set(t["player_ids"]) <= squad_ids
        team = [by_id[i] for i in t["player_ids"]]
        tm.check_team(team, LIMITS, 7, {"team1": "a", "team2": "b"})  # role limits and max 7 per side
        assert all(p["projection"] is not None and p["n_matches"] >= 3 for p in team)
        assert t["no_data_players"] == []
        assert t["captain"] in t["player_ids"] and t["vice_captain"] in t["player_ids"]
        assert t["captain"] != t["vice_captain"]
    unmapped = [p for p in d["players"] if p["player_id"] is None]
    assert unmapped and all(p["label"] == NO_SOURCE and p["projection"] is None for p in unmapped)
    few = [p for p in d["players"] if p["player_id"] is not None and p["n_matches"] < 3]
    assert all(p["projection"] is None and p["label"].startswith("no data") for p in few)
    assert all(p["player_id"] not in d["h2h"]["player_ids"] for p in few)
    assert any("no data" in n for n in d["notes"])
    assert d["rules"]["label"] and d["rules"]["max_per_side"] == 7


@needs_data
def test_gl_rules():
    d = fp.default_teams(OPENER)
    by_id = {p["player_id"]: p for p in d["players"] if p["player_id"] is not None}
    assert all((p["gl_score"] is None) == (p["n_matches"] < 6) for p in by_id.values() if p["projection"] is not None)
    gl, h2h = d["gl"], d["h2h"]
    differ = len(set(gl["player_ids"]) - set(h2h["player_ids"]))
    if gl["same_as_h2h"]:
        assert gl["player_ids"] == h2h["player_ids"] and gl["note"].startswith("GL team = H2H team")
    else:
        assert differ >= 2 and gl["differs_by"] == differ and gl["note"] is None


@needs_data
def test_projection_numbers_equal_sql_points_before_the_match():
    d = fp.default_teams(OPENER)
    wh = warehouse()
    for p in [p for p in d["players"] if p["projection"] is not None][:6]:
        hist = history_points([p["player_id"]], "2026-12-12", 10, wh=wh)
        assert hist and all(h["match_date"] < "2026-12-12" for h in hist)      # no row on or after the match
        again = {r["match_id"]: r["total"] for r in match_points([h["match_id"] for h in hist], wh=wh)
                 if r["player_id"] == p["player_id"]}
        totals = [again[h["match_id"]] for h in hist]
        assert p["projection"] == round(sum(totals) / len(totals), 1)
        assert p["last5"] == totals[:5]
        n = wh.query("SELECT COUNT(*) FROM core_player_match WHERE player_id = :p AND match_date < :d",
                     {"p": p["player_id"], "d": "2026-12-12"}).scalar()
        assert p["n_matches"] == n


@needs_data
def test_india_pool_is_a_list_of_india_t20i_players():
    ip = fp.india_pool()
    assert ip["note"].startswith("India has not named")
    assert ip["players"] and "player_ids" not in ip and "captain" not in ip
    assert all(p["team"] == "India" and p["t20i_last_12_months"] >= 1 for p in ip["players"])
    assert all("2025-12-22" <= p["last_t20i"] < "2026-12-22" for p in ip["players"])


# ---------------------------------------------------------------- API

@pytest.fixture()
def guest():
    app = FastAPI()
    app.include_router(fantasy_router.router)
    return TestClient(app)  # no cookie: a guest


def _calls(dependant) -> set:
    """All dependency functions of a route, also nested ones."""
    out = set()
    for d in dependant.dependencies:
        out.add(d.call)
        out |= _calls(d)
    return out


def test_routes_use_no_user_no_database_no_quota():
    from app.accounts import current_user, require_admin
    from app.db import get_conn
    routes = [r for r in fantasy_router.router.routes if r.path.startswith("/api/fantasy")]
    public = [r for r in routes if not r.path.startswith("/api/fantasy/admin/")]
    assert {r.path for r in public} == {"/api/fantasy/default", "/api/fantasy/swap", "/api/fantasy/india-pool",
                                        "/api/fantasy/player/{player_id}", "/api/fantasy/backtest"}
    for r in public:
        assert r.methods == {"GET"}, r.path
        # only the per-IP limit: no current_user, no get_conn, no quota check
        assert _calls(r.dependant) == {fantasy_router.fantasy_rate_limit}, r.path
    admin = [r for r in routes if r.path.startswith("/api/fantasy/admin/")]
    assert admin
    for r in admin:
        calls = _calls(r.dependant)
        assert {require_admin, current_user, get_conn, fantasy_router.fantasy_rate_limit} <= calls, r.path


@needs_data
def test_guest_gets_team_and_swaps(guest, monkeypatch):
    import app.db as db

    def no_db(*a, **k):
        raise AssertionError("fantasy must not open the app database")
    monkeypatch.setattr(db, "connection", no_db)
    monkeypatch.setattr(db, "get_conn", no_db)

    r = guest.get("/api/fantasy/default", params={"fixture_id": OPENER})
    assert r.status_code == 200
    d = r.json()
    ids = d["h2h"]["player_ids"]
    by_id = {p["player_id"]: p for p in d["players"] if p["player_id"] is not None}
    team = [by_id[i] for i in ids]
    # a legal swap: same role, same side, a player with data not in the team
    out_p = next(p for p in team if p["player_id"] not in (d["h2h"]["captain"], d["h2h"]["vice_captain"]))
    in_p = next(p for p in by_id.values() if p["player_id"] not in ids and p["role"] == out_p["role"]
                and p["side"] == out_p["side"])
    r = guest.get("/api/fantasy/swap", params={
        "fixture_id": OPENER, "team": ",".join(map(str, ids)), "out": out_p["player_id"], "in": in_p["player_id"],
        "captain": d["h2h"]["captain"], "vice_captain": d["h2h"]["vice_captain"]})
    assert r.status_code == 200, r.text
    new = r.json()["team"]
    assert in_p["player_id"] in new["player_ids"] and out_p["player_id"] not in new["player_ids"]
    assert new["captain"] == d["h2h"]["captain"]

    # a swap that breaks a rule: 400 and the message names the rule
    bowlers = [p for p in team if p["role"] == "BOWL"]
    side = bowlers[0]["side"]
    bat_in = next((p for p in by_id.values() if p["player_id"] not in ids and p["role"] == "BAT"
                   and p["side"] == side), None)
    if len(bowlers) == LIMITS["BOWL"][0] and bat_in:
        r = guest.get("/api/fantasy/swap", params={
            "fixture_id": OPENER, "team": ",".join(map(str, ids)), "out": bowlers[0]["player_id"],
            "in": bat_in["player_id"]})
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "role_limits"
        assert r.json()["detail"]["message"].startswith("Role rule: BOWL must be 3 to 6")

    assert guest.get("/api/fantasy/india-pool").status_code == 200


@needs_data
def test_bad_inputs(guest):
    assert guest.get("/api/fantasy/default", params={"fixture_id": 99999}).status_code == 404
    assert guest.get("/api/fantasy/default", params={"fixture_id": OPENER, "max_per_side": 11}).status_code == 422
    assert guest.get("/api/fantasy/default", params={"fixture_id": OPENER, "max_per_side": 6}).status_code == 422
    assert guest.get("/api/fantasy/default", params={"fixture_id": OPENER, "max_per_side": 10}).status_code == 200
    r = guest.get("/api/fantasy/swap", params={"fixture_id": OPENER, "team": "1,x", "out": 1, "in": 2})
    assert r.status_code == 422
    r = guest.get("/api/fantasy/swap", params={"fixture_id": OPENER, "team": "1,2", "out": 1, "in": 3})
    assert r.status_code == 400 and r.json()["detail"]["rule"] == "squad"


def test_missing_squad_file_gives_503(guest, monkeypatch, tmp_path):
    import app.fantasy.squads as sq
    monkeypatch.setattr(sq, "squad_file", lambda: tmp_path / "none.csv")
    fp._pool_cached.cache_clear()
    if not has_warehouse():
        pytest.skip("needs the DuckDB snapshot")
    assert guest.get("/api/fantasy/default", params={"fixture_id": OPENER}).status_code == 503
    with pytest.raises(Exception):
        load_squads("BBL")
    fp._pool_cached.cache_clear()


def test_no_model_client_in_fantasy_router():
    path = Path(fantasy_router.__file__)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for n in names:
                assert not n.startswith(("anthropic", "google", "openai", "app.llm", "app.agents", "app.ask")), n


def test_roles_constant():
    assert ROLES == ("WK", "BAT", "AR", "BOWL")
