"""W-35: the backtest and the precompute files. No model. Checks use separate SQL on the raw tables."""
from __future__ import annotations

import itertools
import random
import statistics
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.fantasy import backtest as fb
from app.fantasy import pool as fp
from app.fantasy import precompute as pc
from app.fantasy import team as tm
from app.fantasy.points import match_points
from app.fantasy.rules import ROLES, load_rules
from app.routers import fantasy as fantasy_router
from tests.warehouse_fixture import has_warehouse, warehouse

RULES = load_rules()
LIMITS = RULES["team"]["role_limits"]
MULT = RULES["multipliers"]
needs_wh = pytest.mark.skipif(not has_warehouse(), reason="needs the DuckDB snapshot")


# ---------------------------------------------------------------- exact hindsight best (no data needed)

def brute_best(pool, score, max_per_side):
    best = None
    for combo in itertools.combinations(pool, 11):
        rc = tm.role_counts(list(combo))
        sc = tm.side_counts(list(combo))
        if not all(LIMITS[r][0] <= rc[r] <= LIMITS[r][1] for r in ROLES) or max(sc.values()) > max_per_side:
            continue
        ranked = sorted(combo, key=lambda p: -score(p))
        total = sum(score(p) for p in combo) + (MULT["captain"] - 1) * score(ranked[0]) \
            + (MULT["vice_captain"] - 1) * score(ranked[1])
        best = total if best is None else max(best, total)
    return best


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_best_with_captains_is_exact(seed):
    rnd = random.Random(seed)
    roles = ["WK", "WK", "BAT", "BAT", "BAT", "BAT", "AR", "AR", "AR", "BOWL", "BOWL", "BOWL", "BOWL", "BOWL", "BAT"]
    pool = [{"player_id": i + 1, "role": r, "side": "team1" if i % 2 else "team2", "pts": rnd.randint(-4, 160)}
            for i, r in enumerate(roles)]
    score = lambda p: p["pts"]  # noqa: E731
    got = fb.best_with_captains(pool, score, LIMITS, 7, MULT)
    assert got is not None
    ids, c, v, total = got
    assert total == pytest.approx(brute_best(pool, score, 7))
    team = [p for p in pool if p["player_id"] in ids]
    assert len(team) == 11 and c in ids and v in ids and c != v
    assert total == pytest.approx(tm.team_total(team, c, v, score, MULT))


# ---------------------------------------------------------------- with data

@needs_wh
def test_test_matches_are_the_last_20_full_bbl15_matches():
    wh = warehouse()
    got = [m["match_id"] for m in fb.pick_matches(wh)]
    raw = [r[0] for r in wh.query("""SELECT match_id FROM matches WHERE competition_id = 4 AND season_key = '2025-26'
        AND result = 'win' AND method IS NULL ORDER BY match_date DESC, match_id DESC LIMIT 20""").rows]
    assert got == raw and len(got) == 20


@needs_wh
def test_run_match_rules_scores_and_no_later_data():
    wh = warehouse()
    for m in fb.pick_matches(wh)[::7]:  # 3 matches
        r = fb.run_match(m, RULES, wh)
        assert r["usable"]
        before = r["match_date"]
        played = {row[0] for row in wh.query("SELECT player_id FROM core_player_match WHERE match_id = :m",
                                             {"m": m["match_id"]}).rows}
        actual = {x["player_id"]: x["total"] for x in match_points([m["match_id"]], wh=wh)}
        for key in ("ours", "hindsight", "career_xi"):
            t = r[key]
            assert len(t["player_ids"]) == 11 and set(t["player_ids"]) <= played
            assert fb.roles_ok(t, LIMITS) and max(t["side_counts"].values()) <= fb.MAX_PER_SIDE
            mine = sum(actual[i] * (MULT["captain"] if i == t["captain"] else
                                    MULT["vice_captain"] if i == t["vice_captain"] else 1) for i in t["player_ids"])
            assert t["actual_points"] == pytest.approx(mine)
        assert r["hindsight"]["actual_points"] >= r["ours"]["actual_points"]
        assert r["hindsight"]["actual_points"] >= r["career_xi"]["actual_points"]
        # each projection = mean of that player's last 10 matches before the date (separate SQL for the match list)
        for p in r["players"]:
            if p["projection"] is None:
                assert p["player_id"] not in r["ours"]["player_ids"]
                continue
            last = [x[0] for x in wh.query("""SELECT match_id FROM core_player_match WHERE player_id = :p
                AND match_date < :d ORDER BY match_date DESC, match_id DESC LIMIT 10""",
                                             {"p": p["player_id"], "d": before}).rows]
            totals = [x["total"] for x in match_points(last, wh=wh) if x["player_id"] == p["player_id"]]
            assert p["projection"] == round(sum(totals) / len(totals), 1)
        # our C and VC = the top two projections in our team
        ours = [p for p in r["players"] if p["player_id"] in r["ours"]["player_ids"]]
        top = sorted(ours, key=lambda p: (-p["projection"], p["player_id"]))
        assert (r["ours"]["captain"], r["ours"]["vice_captain"]) == (top[0]["player_id"], top[1]["player_id"])


@needs_wh
def test_summary_and_floor():
    bt = fb.backtest_result()
    assert bt["status"] == "ok" and bt["n_used"] >= fb.FLOOR and bt["note"].startswith("Small test")
    used = [m for m in bt["matches"] if m["usable"]]
    ours = [m["ours"]["actual_points"] for m in used]
    assert bt["summary"]["ours"]["mean"] == round(statistics.fmean(ours), 1)
    assert bt["summary"]["ours"]["median"] == round(statistics.median(ours), 1)
    car = [m["career_xi"]["actual_points"] for m in used]
    s = bt["summary"]
    assert s["ours_beat_career"] + s["career_beat_ours"] + s["ties"] == len(used)
    assert s["ours_beat_career"] == sum(1 for a, b in zip(ours, car) if a > b)
    small = fb.run_backtest(n=fb.FLOOR - 1)
    assert small["status"] == "too_few" and small["summary"] is None


@needs_wh
def test_backtest_route_for_guest():
    app = FastAPI()
    app.include_router(fantasy_router.router)
    c = TestClient(app)
    r = c.get("/api/fantasy/backtest")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and len(d["matches"]) == 20 and "ours" not in d["matches"][0]
    assert {"ours_points", "hindsight_points", "career_xi_points"} <= set(d["matches"][0])
    full = c.get("/api/fantasy/backtest", params={"details": True}).json()
    assert "ours" in full["matches"][0]


# ---------------------------------------------------------------- precompute files

def test_cache_files_roundtrip_and_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("FANTASY_CACHE_DIR", str(tmp_path))
    p = pc.pool_path(75, "v3", "squads.csv:1")
    assert p.parent == tmp_path and p != pc.pool_path(75, "v4", "squads.csv:1") != pc.pool_path(75, "v3", "x:2")
    pc.write_json(p, {"fixture": {"fixture_id": 75}, "data_version": "v3", "history": {"12": [1]}})
    back = pc.pool_from_file(pc.read_json(p))
    assert back["history"] == {12: [1]}
    assert pc.read_json(tmp_path / "none.json") is None
    (tmp_path / "bad.json").write_text("{half", encoding="utf-8")
    assert pc.read_json(tmp_path / "bad.json") is None


@needs_wh
def test_default_team_loads_from_file_under_1_second(tmp_path, monkeypatch):
    from app.data.version import data_version
    from app.fantasy.squads import file_stamp, squad_file
    if not squad_file().exists():
        pytest.skip("needs squads_upcoming_mapped.csv")
    monkeypatch.setenv("FANTASY_CACHE_DIR", str(tmp_path))
    version = data_version()
    data = fp.compute_pool(75, version)
    pc.write_json(pc.pool_path(75, version, file_stamp()), {**data, "marker": "from file"})
    fp._pool_cached.cache_clear()
    t = time.perf_counter()
    d = fp.default_teams(75)
    assert time.perf_counter() - t < 1.0
    assert fp.get_pool(75)["marker"] == "from file" and len(d["h2h"]["player_ids"]) == 11
    # a file with another data version is not used
    pc.write_json(pc.pool_path(75, version, file_stamp()), {**data, "data_version": "old", "marker": "old"})
    fp._pool_cached.cache_clear()
    assert "marker" not in fp.get_pool(75)
    fp._pool_cached.cache_clear()
