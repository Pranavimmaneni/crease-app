"""Game plan inputs (PRD v2 4.4; ARCHITECTURE.md UC14 and 6.4). Code runs these before the model starts.

No leakage: every query reads only matches with match_date < :before (and >= :start, the window start).
Pooled marts (all-time aggregates) are not used. mart_dew_match is per match, so it is cut by date too.
Rates are shrunk toward the player's own rate with a 60-ball prior (empirical Bayes) and compared with the
league rate for the same bowler kind and phase in the same window. Under 30 balls is "low sample".
"""
from __future__ import annotations

import datetime
import time

from app.data.warehouse import Warehouse, ask_warehouse

PRIOR_BALLS = 60
LOW_SAMPLE = 30
MIN_CELL_BALLS = 12  # smaller cells are not sent to the model at all
TOP_CELLS = 6
PHASE_NAME = {1: "powerplay", 2: "middle", 3: "death"}


def _window(before: str, seasons_back: int) -> str:
    d = datetime.date.fromisoformat(before)
    return d.replace(year=d.year - seasons_back).isoformat()


def _in(prefix: str, values) -> tuple[str, dict]:
    values = list(values)
    names = [f"{prefix}{i}" for i in range(len(values))]
    return ", ".join(":" + n for n in names) or "NULL", dict(zip(names, values))


def team_ids(wh: Warehouse, team_id: int) -> list[int]:
    """Every team_id that shares the canonical franchise (renamed teams)."""
    rows = wh.query("SELECT t2.team_id FROM teams t1 JOIN teams t2 ON t2.canonical_team_id = t1.canonical_team_id "
                    "WHERE t1.team_id = :t", {"t": team_id}).rows
    return sorted({r[0] for r in rows} | {team_id})


def get_likely_xi(team_id: int, before_date: str, last_n_matches: int = 5, wh: Warehouse | None = None) -> dict:
    wh = wh or ask_warehouse()
    tl, tp = _in("tm", team_ids(wh, team_id))
    rows = wh.query(f"""
WITH last_m AS (
  SELECT DISTINCT pm.match_id, pm.match_date FROM core_player_match pm
  WHERE pm.team_id IN ({tl}) AND pm.match_date < :before
  ORDER BY pm.match_date DESC LIMIT :n)
SELECT pm.player_id, p.scorecard_name AS name, COUNT(*) AS appearances,
       ROUND(AVG(1.0 * pm.list_order), 1) AS usual_position,
       SUM(CASE WHEN pm.bowled THEN 1 ELSE 0 END) AS bowled_in, p.playing_role AS role, p.bowl_kind,
       p.batting_hand, MAX(pm.match_date) AS last_played
FROM core_player_match pm JOIN last_m l ON l.match_id = pm.match_id JOIN core_player p ON p.player_id = pm.player_id
WHERE pm.team_id IN ({tl})
GROUP BY pm.player_id, p.scorecard_name, p.playing_role, p.bowl_kind, p.batting_hand
ORDER BY appearances DESC, usual_position ASC, p.scorecard_name LIMIT 15""",
                    {**tp, "before": before_date, "n": int(last_n_matches)}).dicts()
    n = wh.query(f"SELECT COUNT(DISTINCT match_id) FROM core_player_match WHERE team_id IN ({tl}) "
                 f"AND match_date < :before AND match_date >= :from",
                 {**tp, "before": before_date, "from": _window(before_date, 1)}).scalar()
    return {"team_id": team_id, "before_date": before_date, "last_n_matches": last_n_matches,
            "players": rows[:11], "bench": rows[11:], "matches_last_year": n,
            "source": "core_player_match (the team's last matches before the date)",
            "note": "Likely XI = most appearances in the last matches. No injury or availability data."}


def _batter_cells(wh, ids, before, start) -> dict[int, dict]:
    pl, pp = _in("p", ids)
    params = {**pp, "before": before, "start": start}
    overall = {r["batter_id"]: r for r in wh.query(f"""
SELECT b.batter_id, SUM(b.runs_batter) AS runs, SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls,
       SUM(b.bowler_wickets) AS outs,
       SUM(CASE WHEN b.is_ball_faced AND b.bowl_kind <> 'unknown' THEN 1 ELSE 0 END) AS kind_known
FROM core_ball b WHERE b.batter_id IN ({pl}) AND NOT b.is_super_over AND b.match_date < :before
  AND b.match_date >= :start GROUP BY b.batter_id""", params).dicts()}
    cells = wh.query(f"""
WITH c AS (
  SELECT b.batter_id, b.bowl_kind, b.phase, SUM(b.runs_batter) AS runs,
         SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls, SUM(b.bowler_wickets) AS outs,
         SUM(CASE WHEN b.is_ball_faced AND b.runs_batter = 0 THEN 1 ELSE 0 END) AS dots
  FROM core_ball b WHERE b.batter_id IN ({pl}) AND NOT b.is_super_over AND b.bowl_kind <> 'unknown'
    AND b.match_date < :before AND b.match_date >= :start
  GROUP BY b.batter_id, b.bowl_kind, b.phase),
lg AS (
  SELECT b.bowl_kind, b.phase, 100.0 * SUM(b.runs_batter) / NULLIF(SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END), 0) AS sr,
         100.0 * SUM(b.bowler_wickets) / NULLIF(SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END), 0) AS outs100
  FROM core_ball b WHERE NOT b.is_super_over AND b.bowl_kind <> 'unknown' AND b.match_date < :before
    AND b.match_date >= :start GROUP BY b.bowl_kind, b.phase)
SELECT c.*, lg.sr AS league_sr, lg.outs100 AS league_outs100 FROM c
JOIN lg ON lg.bowl_kind = c.bowl_kind AND lg.phase = c.phase WHERE c.balls >= :minb""",
                     {**params, "minb": MIN_CELL_BALLS}).dicts()
    modes = wh.query(f"""
SELECT b.player_out_id AS batter_id, b.wicket_kind AS kind, COUNT(*) AS n FROM core_ball b
WHERE b.player_out_id IN ({pl}) AND NOT b.is_super_over AND b.wicket_kind NOT IN ('retired hurt', 'retired not out')
  AND b.match_date < :before AND b.match_date >= :start
GROUP BY b.player_out_id, b.wicket_kind ORDER BY n DESC""", params).dicts()
    out: dict[int, dict] = {}
    for pid in ids:
        o = overall.get(pid)
        if not o or not o["balls"]:
            out[pid] = {"balls": 0, "note": "no balls faced in the window"}
            continue
        base_sr = 100.0 * o["runs"] / o["balls"]
        mine = []
        for c in cells:
            if c["batter_id"] != pid:
                continue
            sr = 100.0 * c["runs"] / c["balls"]
            shrunk = 100.0 * (c["runs"] + PRIOR_BALLS * base_sr / 100.0) / (c["balls"] + PRIOR_BALLS)
            mine.append({"kind": c["bowl_kind"], "phase": c["phase"], "phase_name": PHASE_NAME.get(c["phase"]),
                         "balls": c["balls"], "runs": c["runs"], "outs": c["outs"], "sr": round(sr, 1),
                         "sr_shrunk": round(shrunk, 1), "league_sr": round(c["league_sr"], 1),
                         "outs_per_100": round(100.0 * c["outs"] / c["balls"], 1),
                         "league_outs_per_100": round(c["league_outs100"], 1),
                         "dot_pct": round(100.0 * c["dots"] / c["balls"], 1),
                         "low_sample": c["balls"] < LOW_SAMPLE,
                         "gap": round(shrunk - c["league_sr"], 1)})
        mine.sort(key=lambda x: (x["gap"], -x["balls"]))  # most below the league first, ranked on shrunk SR
        out[pid] = {"balls": o["balls"], "runs": o["runs"], "outs": o["outs"], "sr": round(base_sr, 1),
                    "bowler_kind_known_pct": round(100.0 * o["kind_known"] / o["balls"], 1),
                    "weakest_vs_kind_phase": mine[:TOP_CELLS],
                    "dismissal_modes": [{"kind": m["kind"], "n": m["n"]} for m in modes if m["batter_id"] == pid][:5]}
    return out


def _bowler_rows(wh, ids, before, start) -> dict[int, dict]:
    pl, pp = _in("p", ids)
    params = {**pp, "before": before, "start": start}
    rows = wh.query(f"""
WITH c AS (
  SELECT b.bowler_id, b.bowl_kind, b.phase, SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS balls,
         SUM(b.bowler_runs) AS runs, SUM(b.bowler_wickets) AS wickets
  FROM core_ball b WHERE b.bowler_id IN ({pl}) AND NOT b.is_super_over AND b.match_date < :before
    AND b.match_date >= :start GROUP BY b.bowler_id, b.bowl_kind, b.phase),
lg AS (
  SELECT b.bowl_kind, b.phase, 6.0 * SUM(b.bowler_runs) / NULLIF(SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END), 0) AS econ
  FROM core_ball b WHERE NOT b.is_super_over AND b.match_date < :before AND b.match_date >= :start
  GROUP BY b.bowl_kind, b.phase)
SELECT c.*, lg.econ AS league_econ FROM c LEFT JOIN lg ON lg.bowl_kind = c.bowl_kind AND lg.phase = c.phase""",
                    params).dicts()
    hand = wh.query(f"""
SELECT b.bowler_id, b.batter_hand AS hand, SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS balls,
       SUM(b.bowler_runs) AS runs, SUM(b.bowler_wickets) AS wickets
FROM core_ball b WHERE b.bowler_id IN ({pl}) AND NOT b.is_super_over AND b.batter_hand IN ('L', 'R')
  AND b.match_date < :before AND b.match_date >= :start GROUP BY b.bowler_id, b.batter_hand""", params).dicts()
    out: dict[int, dict] = {}
    for pid in ids:
        mine = [r for r in rows if r["bowler_id"] == pid and r["balls"]]
        total = sum(r["balls"] for r in mine)
        if total < 6:
            continue
        out[pid] = {
            "balls": total, "wickets": sum(r["wickets"] for r in mine),
            "economy": round(6.0 * sum(r["runs"] for r in mine) / total, 2),
            "by_phase": [{"phase": r["phase"], "phase_name": PHASE_NAME.get(r["phase"]), "kind": r["bowl_kind"],
                          "balls": r["balls"], "wickets": r["wickets"], "economy": round(6.0 * r["runs"] / r["balls"], 2),
                          "league_economy": round(r["league_econ"], 2) if r["league_econ"] else None,
                          "low_sample": r["balls"] < LOW_SAMPLE}
                         for r in sorted(mine, key=lambda x: x["phase"])],
            "vs_hand": [{"hand": h["hand"], "balls": h["balls"], "wickets": h["wickets"],
                         "economy": round(6.0 * h["runs"] / h["balls"], 2), "low_sample": h["balls"] < LOW_SAMPLE}
                        for h in hand if h["bowler_id"] == pid and h["balls"]],
        }
    return out


def _venue(wh, venue_id, before) -> dict:
    v = wh.query("SELECT name, city, boundary_straight_m, boundary_square_m, boundary_basis FROM core_venue "
                 "WHERE venue_id = :v", {"v": venue_id}).dicts()
    inn = wh.query("""
SELECT COUNT(*) AS innings, ROUND(AVG(1.0 * s.runs), 1) AS avg_first_innings, ROUND(AVG(1.0 * s.pp_runs), 1) AS avg_pp,
       ROUND(AVG(1.0 * s.mid_runs), 1) AS avg_middle, ROUND(AVG(1.0 * s.death_runs), 1) AS avg_death
FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id
WHERE m.venue_id = :v AND s.innings_no = 1 AND NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result'
  AND m.match_date < :before""", {"v": venue_id, "before": before}).dicts()[0]
    toss = wh.query("""
SELECT COUNT(*) AS results, SUM(CASE WHEN c.chase_won THEN 1 ELSE 0 END) AS chase_wins,
       SUM(CASE WHEN c.toss_decision = 'field' THEN 1 ELSE 0 END) AS chose_field,
       SUM(CASE WHEN c.toss_winner_won THEN 1 ELSE 0 END) AS toss_winner_won
FROM core_match_context c WHERE c.venue_id = :v AND c.chase_won IS NOT NULL AND c.match_date < :before""",
                    {"v": venue_id, "before": before}).dicts()[0]
    dew = wh.query("""
SELECT COUNT(*) AS night_matches, ROUND(AVG(d.dew_gap_inn2_mean_c), 1) AS avg_dew_gap_inn2_c,
       SUM(CASE WHEN d.dew_likely_inn2 THEN 1 ELSE 0 END) AS dew_likely_matches,
       SUM(CASE WHEN d.dew_likely_inn2 AND d.chase_won THEN 1 ELSE 0 END) AS dew_chase_wins,
       SUM(CASE WHEN NOT d.dew_likely_inn2 AND d.chase_won THEN 1 ELSE 0 END) AS no_dew_chase_wins
FROM mart_dew_match d WHERE d.venue_id = :v AND d.day_night = 'night' AND d.dew_gap_inn2_mean_c IS NOT NULL
  AND d.match_date < :before""", {"v": venue_id, "before": before}).dicts()[0]
    basis = wh.query("SELECT MIN(w.source) FROM core_match_weather w JOIN matches m ON m.match_id = w.match_id "
                     "WHERE m.venue_id = :v AND m.match_date < :before", {"v": venue_id, "before": before}).scalar()
    return {"venue_id": venue_id, **(v[0] if v else {}), "first_innings": inn, "toss_chase": toss,
            "dew_night": {**dew, "basis": basis,
                          "note": "dew gap = air temperature minus dew point in the second innings (reanalysis "
                                  "weather, not measured at the ground); smaller gap = dew more likely"}}


def get_gameplan_inputs(opponent_team_id: int, venue_id: int, before_date: str, *, own_team_id: int | None = None,
                        seasons_back: int = 3, player_ids: list[int] | None = None,
                        wh: Warehouse | None = None) -> dict:
    started = time.monotonic()
    wh = wh or ask_warehouse()
    start = _window(before_date, seasons_back)
    xi = get_likely_xi(opponent_team_id, before_date, wh=wh)
    ids = player_ids or [p["player_id"] for p in xi["players"]]
    names = {p["player_id"]: p for p in xi["players"] + xi["bench"]}
    bat = _batter_cells(wh, ids, before_date, start)
    bowl = _bowler_rows(wh, ids, before_date, start)
    batters = [{"player_id": pid, "name": names.get(pid, {}).get("name"),
                "usual_position": names.get(pid, {}).get("usual_position"),
                "batting_hand": names.get(pid, {}).get("batting_hand"), **bat[pid]} for pid in ids]
    batters.sort(key=lambda b: (b.get("usual_position") or 99))
    bowlers = [{"player_id": pid, "name": names.get(pid, {}).get("name"), "bowl_kind": names.get(pid, {}).get("bowl_kind"),
                **row} for pid, row in bowl.items()]
    bowlers.sort(key=lambda b: -b["balls"])
    return {"before_date": before_date, "window": {"from": start, "to_before": before_date, "seasons_back": seasons_back},
            "opponent_team_id": opponent_team_id, "own_team_id": own_team_id, "likely_xi": xi,
            "batters": batters, "bowlers": bowlers[:7], "venue": _venue(wh, venue_id, before_date),
            "method": {"shrinkage_prior_balls": PRIOR_BALLS, "low_sample_balls": LOW_SAMPLE,
                       "min_cell_balls": MIN_CELL_BALLS,
                       "ranking": "sr_shrunk minus league_sr for the same bowler kind and phase (negative = weaker)"},
            "source": "core_ball, core_player_match, core_innings_summary, core_match_context, mart_dew_match "
                      "(all rows before the date)",
            "ms": int((time.monotonic() - started) * 1000)}
