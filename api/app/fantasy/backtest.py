"""Backtest of the default team (W-35). SQL only, no model.

For each test match (BBL 15 = season 2025-26, the last 20 matches with a full result):
1. The pool = the 22 players who played (we have no old squad lists; the real squads were larger).
2. Our team: the same rules and the same code as the page (projection = mean of the last 10 matches before the match
   date; under 3 matches = no data and not picked; role limits; max 7 per side; C/VC = the top two projections).
3. Hindsight best: the 11 and the C/VC with the most actual points under the same rules (exact).
4. Career-average XI: the same rules, but the score is the mean fantasy points of all matches before the date.
Every team is scored with the actual points of the match (match_points, the W-11 SQL).

Data used for a match is only data before its date: history_points and match_counts read `match_date < :before`.
"""
from __future__ import annotations

import statistics
from functools import lru_cache

from app.data.version import data_version
from app.data.warehouse import Warehouse, page_warehouse
from app.fantasy import team as tm
from app.fantasy.points import history_points, match_counts, match_points
from app.fantasy.rules import ROLES, load_rules

SEASON = "2025-26"      # BBL 15
COMPETITION_ID = 4      # BBL
N_MATCHES = 20
FLOOR = 10              # fewer usable matches than this: no result is shown
MAX_PER_SIDE = 7
LAST_N = 10
MIN_MATCHES = 3
CAREER_ALL = 100000     # "all matches before the date"

SMALL_TEST = ("Small test: {n} BBL 15 matches. The pool is the 22 players who played, because we have no old squad "
              "lists. Treat the result as a rough check, not proof.")


def pick_matches(wh: Warehouse, n: int = N_MATCHES) -> list[dict]:
    """The last `n` BBL 15 matches with a full result (no no-result, no D/L), newest first."""
    return wh.query("""
SELECT m.match_id, m.match_date, m.team1_id, m.team2_id, t1.name AS team1, t2.name AS team2
FROM matches m JOIN teams t1 ON t1.team_id = m.team1_id JOIN teams t2 ON t2.team_id = m.team2_id
WHERE m.competition_id = :c AND m.season_key = :s AND m.result = 'win' AND m.method IS NULL
ORDER BY m.match_date DESC, m.match_id DESC
LIMIT :n""", {"c": COMPETITION_ID, "s": SEASON, "n": int(n)}).dicts()


def best_with_captains(pool: list[dict], score, limits: dict, max_per_side: int, multipliers: dict
                       ) -> tuple[list[int], int, int, float] | None:
    """The team and C/VC with the highest total (C x2, VC x1.5) under the rules. Exact: for every captain and
    vice-captain pair, the best team with those two scores raised; each team found is then scored with its own best
    C/VC. A pair is skipped only when even the best plain team plus that pair's extra points cannot beat the best
    total found so far (a safe bound)."""
    cands = [p for p in pool if score(p) is not None]
    mc, mv = multipliers["captain"], multipliers["vice_captain"]
    by_id = {p["player_id"]: p for p in cands}

    def scored(ids):
        players = [by_id[i] for i in ids]
        c, v = tm.captains(players, score)
        return (ids, c, v, tm.team_total(players, c, v, score, multipliers))

    plain = tm.best_team(cands, score, limits, max_per_side)
    if plain is None:
        return None
    s_max = sum(score(by_id[i]) for i in plain)  # no team under the rules has a higher plain total
    best = scored(plain)
    for c in cands:
        for v in cands:
            if v is c or s_max + (mc - 1) * score(c) + (mv - 1) * score(v) <= best[3] + 1e-9:
                continue
            cid, vid = c["player_id"], v["player_id"]

            def boosted(p, cid=cid, vid=vid):
                s = score(p)
                return s * mc if p["player_id"] == cid else (s * mv if p["player_id"] == vid else s)
            ids = tm.best_team(cands, boosted, limits, max_per_side)
            if ids is None:
                continue
            found = scored(ids)
            if found[3] > best[3] + 1e-9:
                best = found
    return best


def _team(ids, captain, vice, actual: dict[int, int], by_id: dict, multipliers: dict) -> dict:
    players = [by_id[i] for i in ids]
    return {"player_ids": list(ids), "captain": captain, "vice_captain": vice,
            "actual_points": tm.team_total(players, captain, vice, lambda p: actual[p["player_id"]], multipliers),
            "role_counts": tm.role_counts(players), "side_counts": tm.side_counts(players)}


def run_match(m: dict, rules: dict, wh: Warehouse) -> dict:
    """One test match: our team, the hindsight best and the career-average XI, all scored with actual points."""
    limits, mult = rules["team"]["role_limits"], rules["multipliers"]
    before = str(m["match_date"])[:10]
    rows = match_points([m["match_id"]], rules=rules, wh=wh)
    actual = {r["player_id"]: int(r["total"]) for r in rows}
    ids = sorted(actual)
    counts = match_counts(ids, before, wh=wh)
    last: dict[int, list[int]] = {}
    for h in history_points(ids, before, LAST_N, rules=rules, wh=wh):
        assert str(h["match_date"])[:10] < before
        last.setdefault(h["player_id"], []).append(int(h["total"]))
    career: dict[int, list[int]] = {}
    for h in history_points(ids, before, CAREER_ALL, rules=rules, wh=wh):
        assert str(h["match_date"])[:10] < before
        career.setdefault(h["player_id"], []).append(int(h["total"]))
    pool = []
    for r in rows:
        pid = r["player_id"]
        n = int((counts.get(pid) or {}).get("n_matches") or 0)
        proj = tm.projection(last.get(pid, []), n, min_matches=MIN_MATCHES)["projection"]
        cm = career.get(pid, [])
        pool.append({"player_id": pid, "name": r["name"], "role": r["role"],
                     "side": "team1" if r["team_id"] == m["team1_id"] else "team2",
                     "projection": proj, "n_matches": n,
                     "career_mean": round(sum(cm) / len(cm), 1) if n >= MIN_MATCHES and cm else None})
    by_id = {p["player_id"]: p for p in pool}

    out = {"match_id": m["match_id"], "match_date": before, "team1": m["team1"], "team2": m["team2"],
           "n_no_data": sum(1 for p in pool if p["projection"] is None)}
    proj = lambda p: p["projection"]  # noqa: E731
    ours = tm.best_team(pool, proj, limits, MAX_PER_SIDE)
    car = tm.best_team(pool, lambda p: p["career_mean"], limits, MAX_PER_SIDE)
    best = best_with_captains(pool, lambda p: actual[p["player_id"]], limits, MAX_PER_SIDE, mult)
    if ours is None or car is None or best is None:
        return {**out, "usable": False, "reason": "Not enough players with data to make a team under the rules."}
    c, v = tm.captains([by_id[i] for i in ours], proj)
    cc, cv = tm.captains([by_id[i] for i in car], lambda p: p["career_mean"])
    out.update({
        "usable": True,
        "ours": _team(ours, c, v, actual, by_id, mult),
        "career_xi": _team(car, cc, cv, actual, by_id, mult),
        "hindsight": _team(best[0], best[1], best[2], actual, by_id, mult),
        "players": [{**p, "actual": actual[p["player_id"]]} for p in sorted(pool, key=lambda p: p["player_id"])],
    })
    out["ours_pct_of_best"] = round(100 * out["ours"]["actual_points"] / out["hindsight"]["actual_points"], 1)
    out["career_pct_of_best"] = round(100 * out["career_xi"]["actual_points"] / out["hindsight"]["actual_points"], 1)
    return out


def _stats(values: list[float]) -> dict:
    return {"mean": round(statistics.fmean(values), 1), "median": round(statistics.median(values), 1)}


def run_backtest(wh: Warehouse | None = None, n: int = N_MATCHES) -> dict:
    wh = wh or page_warehouse()
    rules = load_rules()
    matches = [run_match(m, rules, wh) for m in pick_matches(wh, n)]
    used = [m for m in matches if m["usable"]]
    out = {"season": SEASON, "competition": "BBL", "asked": n, "n_used": len(used), "floor": FLOOR,
           "rules_version": rules["version"], "max_per_side": MAX_PER_SIDE,
           "method": ("Our team = the page's default team, made with data before each match only. Hindsight best = "
                      "the 11 and C/VC with the most actual points under the same rules. Career-average XI = the "
                      "same rules, scored by the mean of all matches before the date."),
           "matches": matches}
    if len(used) < FLOOR:
        return {**out, "status": "too_few", "summary": None,
                "note": f"Only {len(used)} usable matches (floor {FLOOR}). No result is shown."}
    ours = [m["ours"]["actual_points"] for m in used]
    best = [m["hindsight"]["actual_points"] for m in used]
    car = [m["career_xi"]["actual_points"] for m in used]
    out["status"] = "ok"
    out["summary"] = {
        "ours": _stats(ours), "hindsight": _stats(best), "career_xi": _stats(car),
        "ours_pct_of_best": _stats([m["ours_pct_of_best"] for m in used]),
        "career_pct_of_best": _stats([m["career_pct_of_best"] for m in used]),
        "ours_beat_career": sum(1 for a, b in zip(ours, car) if a > b),
        "career_beat_ours": sum(1 for a, b in zip(ours, car) if b > a),
        "ties": sum(1 for a, b in zip(ours, car) if a == b),
    }
    out["note"] = SMALL_TEST.format(n=len(used))
    return out


def roles_ok(team: dict, limits: dict) -> bool:
    return all(limits[r][0] <= team["role_counts"][r] <= limits[r][1] for r in ROLES)


@lru_cache(maxsize=2)
def _backtest_cached(version: str, rules_version: str) -> dict:
    from app.fantasy import precompute as pc
    data = pc.read_json(pc.backtest_path(version, rules_version))
    if data and data.get("data_version") == version and data.get("rules_version") == rules_version:
        return {**data, "source": "precomputed"}
    return {**run_backtest(), "data_version": version, "source": "computed now"}


def backtest_result() -> dict:
    """The backtest for the current data version and rules (precomputed file, else computed once in this process)."""
    return _backtest_cached(data_version(), load_rules()["version"])
