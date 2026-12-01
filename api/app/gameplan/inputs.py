"""Game plan inputs (PRD v2 4.4; ARCHITECTURE.md UC14 and 6.4). Code runs these before the model starts.

No leakage: every query reads only matches with match_date < :before (and >= :start, the window start).
Pooled marts (all-time aggregates) are not used. mart_dew_match is per match, so it is cut by date too.

Expected rate (fix plan of 1 Dec, Day 1 item 3). A batter is not compared with one pooled league rate: about
59% of the window's balls are T20Is, so IPL batters looked strong everywhere. For each ball he faced, the
expected SR and outs per ball are the league rates for the same (competition_id, season_key, bowler kind, phase)
in the window. A cell's expected value is the ball-weighted mean of those rates. Bowler economy works the same way.
Shrinkage: a cell's SR is shrunk with a 60-ball prior toward the batter's own level in that context, that is
expected SR x his SR index (index = his runs / his expected runs over all his known-kind balls). Shrinking toward
his raw career SR would pull every death cell down and every middle cell up.
A cell is below_expected when the shrunk SR is below the expected SR (rounded to 0.1). Under 30 balls is "low sample".
IPL-only cells repeat the method on IPL balls only, when the batter has 30 or more IPL balls in the cell.
Every input group has a stable evidence_id (see evidence_ids()).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import time
from collections import Counter, defaultdict

from app.data.warehouse import Warehouse, ask_warehouse

PRIOR_BALLS = 60
LOW_SAMPLE = 30
MIN_CELL_BALLS = 12  # smaller cells are not sent to the model at all
TOP_CELLS = 6
IPL_COMPETITION_ID = 2  # competitions.short_name = 'IPL'
IPL_MIN_BALLS = 30  # an IPL-only cell needs this many IPL balls
PHASE_NAME = {1: "powerplay", 2: "middle", 3: "death"}


def kind_slug(kind: str) -> str:
    """'right-arm pace' -> 'right-arm-pace' (evidence IDs have no spaces)."""
    return str(kind).strip().lower().replace(" ", "-")


def bat_cell_id(player_id: int, kind: str, phase: int, ipl: bool = False) -> str:
    return f"bat:{player_id}:{kind_slug(kind)}:{phase}" + (":ipl" if ipl else "")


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
    return {"evidence_id": f"xi:{team_id}", "team_id": team_id, "before_date": before_date,
            "last_n_matches": last_n_matches, "players": rows[:11], "bench": rows[11:], "matches_last_year": n,
            "source": "core_player_match (the team's last matches before the date)",
            "note": "Likely XI = most appearances in the last matches. No injury or availability data."}


# ---------------------------------------------------------------- league rates by context

def league_rates(wh: Warehouse, before: str, start: str) -> dict[tuple, dict]:
    """League totals per (competition_id, season_key, bowl_kind, phase) in the window: batter runs, balls faced,
    bowler-credited outs, bowler runs and legal balls. Every ball of every team, before the date."""
    rows = wh.query("""
SELECT b.competition_id, b.season_key, b.bowl_kind, b.phase, SUM(b.runs_batter) AS runs,
       SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls, SUM(b.bowler_wickets) AS outs,
       SUM(b.bowler_runs) AS bowler_runs, SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS legal
FROM core_ball b WHERE NOT b.is_super_over AND b.match_date < :before AND b.match_date >= :start
GROUP BY b.competition_id, b.season_key, b.bowl_kind, b.phase""", {"before": before, "start": start}).dicts()
    return {(r["competition_id"], r["season_key"], r["bowl_kind"], r["phase"]): r for r in rows}


def _ctx(r: dict) -> tuple:
    return r["competition_id"], r["season_key"], r["bowl_kind"], r["phase"]


def _bat_totals(rows: list[dict], lg: dict[tuple, dict]) -> dict:
    """Actual and expected totals for one batter's context rows. Expected runs (outs) = sum over his context rows of
    his balls x the league runs (outs) per ball in that context."""
    t = {"runs": 0, "balls": 0, "outs": 0, "dots": 0, "exp_runs": 0.0, "exp_outs": 0.0, "exp_balls": 0}
    for r in rows:
        for k in ("runs", "balls", "outs", "dots"):
            t[k] += r[k] or 0
        league = lg.get(_ctx(r))
        if r["balls"] and league and league["balls"]:
            t["exp_runs"] += r["balls"] * league["runs"] / league["balls"]
            t["exp_outs"] += r["balls"] * league["outs"] / league["balls"]
            t["exp_balls"] += r["balls"]
    return t


def _index(t: dict, key: str) -> float:
    """The batter's actual / expected ratio (1.0 = league level for his contexts)."""
    exp = t["exp_" + key]
    return t[key] / exp if exp > 0 else 1.0


def _bat_cell(pid: int, kind: str, phase: int, t: dict, sr_index: float, out_index: float, ipl: bool) -> dict | None:
    if not t["balls"] or not t["exp_balls"]:
        return None
    balls, runs, outs = t["balls"], t["runs"], t["outs"]
    exp_sr = 100.0 * t["exp_runs"] / t["exp_balls"]
    exp_out = 100.0 * t["exp_outs"] / t["exp_balls"]
    prior_sr = exp_sr * sr_index
    shrunk = 100.0 * (runs + PRIOR_BALLS * prior_sr / 100.0) / (balls + PRIOR_BALLS)
    out_shrunk = 100.0 * (outs + PRIOR_BALLS * exp_out * out_index / 100.0) / (balls + PRIOR_BALLS)
    delta = round(shrunk - exp_sr, 1)
    return {"evidence_id": bat_cell_id(pid, kind, phase, ipl), "scope": "ipl" if ipl else "all",
            "kind": kind, "phase": phase, "phase_name": PHASE_NAME.get(phase),
            "balls": balls, "runs": runs, "outs": outs, "sr": round(100.0 * runs / balls, 1),
            "sr_shrunk": round(shrunk, 1), "prior_sr": round(prior_sr, 1), "expected_sr": round(exp_sr, 1),
            "delta": delta, "below_expected": delta < 0,
            "outs_per_100": round(100.0 * outs / balls, 1), "outs_per_100_shrunk": round(out_shrunk, 1),
            "expected_outs_per_100": round(exp_out, 1),
            "dot_pct": round(100.0 * t["dots"] / balls, 1), "low_sample": balls < LOW_SAMPLE,
            # Old names, kept for the plan schema and older readers: league_* = expected_*, gap = delta.
            "league_sr": round(exp_sr, 1), "league_outs_per_100": round(exp_out, 1), "gap": delta}


def _batter_cells(wh, ids, before, start, lg: dict[tuple, dict] | None = None) -> dict[int, dict]:
    pl, pp = _in("p", ids)
    params = {**pp, "before": before, "start": start}
    lg = lg if lg is not None else league_rates(wh, before, start)
    overall = {r["batter_id"]: r for r in wh.query(f"""
SELECT b.batter_id, SUM(b.runs_batter) AS runs, SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls,
       SUM(b.bowler_wickets) AS outs,
       SUM(CASE WHEN b.is_ball_faced AND b.bowl_kind <> 'unknown' THEN 1 ELSE 0 END) AS kind_known
FROM core_ball b WHERE b.batter_id IN ({pl}) AND NOT b.is_super_over AND b.match_date < :before
  AND b.match_date >= :start GROUP BY b.batter_id""", params).dicts()}
    ctx_rows = wh.query(f"""
SELECT b.batter_id, b.competition_id, b.season_key, b.bowl_kind, b.phase, SUM(b.runs_batter) AS runs,
       SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls, SUM(b.bowler_wickets) AS outs,
       SUM(CASE WHEN b.is_ball_faced AND b.runs_batter = 0 THEN 1 ELSE 0 END) AS dots
FROM core_ball b WHERE b.batter_id IN ({pl}) AND NOT b.is_super_over AND b.bowl_kind <> 'unknown'
  AND b.match_date < :before AND b.match_date >= :start
GROUP BY b.batter_id, b.competition_id, b.season_key, b.bowl_kind, b.phase""", params).dicts()
    modes = wh.query(f"""
SELECT b.player_out_id AS batter_id, b.wicket_kind AS kind, COUNT(*) AS n FROM core_ball b
WHERE b.player_out_id IN ({pl}) AND NOT b.is_super_over AND b.wicket_kind NOT IN ('retired hurt', 'retired not out')
  AND b.match_date < :before AND b.match_date >= :start
GROUP BY b.player_out_id, b.wicket_kind ORDER BY n DESC""", params).dicts()
    by_batter: dict[int, list[dict]] = defaultdict(list)
    for r in ctx_rows:
        by_batter[r["batter_id"]].append(r)
    out: dict[int, dict] = {}
    for pid in ids:
        o = overall.get(pid)
        if not o or not o["balls"]:
            out[pid] = {"evidence_id": f"bat:{pid}", "balls": 0, "note": "no balls faced in the window",
                        "weakest_vs_kind_phase": [], "ipl_vs_kind_phase": [], "cells_below_expected": 0}
            continue
        rows = by_batter.get(pid, [])
        ipl_rows = [r for r in rows if r["competition_id"] == IPL_COMPETITION_ID]
        total, ipl_total = _bat_totals(rows, lg), _bat_totals(ipl_rows, lg)
        cells, ipl_cells = [], []
        for scope_rows, idx_t, ipl, min_balls, sink in ((rows, total, False, MIN_CELL_BALLS, cells),
                                                        (ipl_rows, ipl_total, True, IPL_MIN_BALLS, ipl_cells)):
            groups: dict[tuple, list[dict]] = defaultdict(list)
            for r in scope_rows:
                groups[(r["bowl_kind"], r["phase"])].append(r)
            for (kind, phase), group in groups.items():
                t = _bat_totals(group, lg)
                if t["balls"] < min_balls:
                    continue
                c = _bat_cell(pid, kind, phase, t, _index(idx_t, "runs"), _index(idx_t, "outs"), ipl)
                if c:
                    sink.append(c)
            sink.sort(key=lambda x: (x["delta"], -x["balls"]))  # most below expected first, ranked on shrunk SR
        out[pid] = {"evidence_id": f"bat:{pid}", "balls": o["balls"], "runs": o["runs"], "outs": o["outs"],
                    "sr": round(100.0 * o["runs"] / o["balls"], 1),
                    "sr_index": round(_index(total, "runs"), 3),
                    "bowler_kind_known_pct": round(100.0 * o["kind_known"] / o["balls"], 1),
                    "cells_below_expected": sum(1 for c in cells if c["below_expected"]),
                    "weakest_vs_kind_phase": cells[:TOP_CELLS],
                    "ipl_balls": ipl_total["balls"], "ipl_sr_index": round(_index(ipl_total, "runs"), 3),
                    "ipl_vs_kind_phase": ipl_cells[:TOP_CELLS],
                    "dismissals_evidence_id": f"bat:{pid}:dismissals",
                    "dismissal_modes": [{"kind": m["kind"], "n": m["n"]} for m in modes if m["batter_id"] == pid][:5]}
    return out


def _bowler_rows(wh, ids, before, start, lg: dict[tuple, dict] | None = None) -> dict[int, dict]:
    pl, pp = _in("p", ids)
    params = {**pp, "before": before, "start": start}
    lg = lg if lg is not None else league_rates(wh, before, start)
    rows = wh.query(f"""
SELECT b.bowler_id, b.competition_id, b.season_key, b.bowl_kind, b.phase,
       SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS balls, SUM(b.bowler_runs) AS runs,
       SUM(b.bowler_wickets) AS wickets
FROM core_ball b WHERE b.bowler_id IN ({pl}) AND NOT b.is_super_over AND b.match_date < :before
  AND b.match_date >= :start
GROUP BY b.bowler_id, b.competition_id, b.season_key, b.bowl_kind, b.phase""", params).dicts()
    hand = wh.query(f"""
SELECT b.bowler_id, b.batter_hand AS hand, SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS balls,
       SUM(b.bowler_runs) AS runs, SUM(b.bowler_wickets) AS wickets
FROM core_ball b WHERE b.bowler_id IN ({pl}) AND NOT b.is_super_over AND b.batter_hand IN ('L', 'R')
  AND b.match_date < :before AND b.match_date >= :start GROUP BY b.bowler_id, b.batter_hand""", params).dicts()
    out: dict[int, dict] = {}
    for pid in ids:
        phases: dict[int, dict] = {}
        for r in rows:
            if r["bowler_id"] != pid or not r["balls"]:
                continue
            p = phases.setdefault(r["phase"], {"balls": 0, "runs": 0, "wickets": 0, "exp_runs": 0.0, "exp_balls": 0,
                                               "kinds": Counter()})
            p["balls"] += r["balls"]
            p["runs"] += r["runs"] or 0
            p["wickets"] += r["wickets"] or 0
            p["kinds"][r["bowl_kind"]] += r["balls"]
            league = lg.get(_ctx(r))
            if league and league["legal"]:
                p["exp_runs"] += r["balls"] * league["bowler_runs"] / league["legal"]
                p["exp_balls"] += r["balls"]
        total = sum(p["balls"] for p in phases.values())
        if total < 6:
            continue
        by_phase = []
        for phase in sorted(phases):
            p = phases[phase]
            econ = round(6.0 * p["runs"] / p["balls"], 2)
            exp = round(6.0 * p["exp_runs"] / p["exp_balls"], 2) if p["exp_balls"] else None
            by_phase.append({"evidence_id": f"bowl:{pid}:{phase}", "phase": phase, "phase_name": PHASE_NAME.get(phase),
                             "kind": p["kinds"].most_common(1)[0][0], "balls": p["balls"], "wickets": p["wickets"],
                             "economy": econ, "expected_economy": exp,
                             "delta": round(econ - exp, 2) if exp is not None else None,
                             "league_economy": exp,  # old name, kept: = expected_economy
                             "low_sample": p["balls"] < LOW_SAMPLE})
        out[pid] = {
            "evidence_id": f"bowl:{pid}",
            "balls": total, "wickets": sum(p["wickets"] for p in phases.values()),
            "economy": round(6.0 * sum(p["runs"] for p in phases.values()) / total, 2),
            "by_phase": by_phase,
            "vs_hand": [{"evidence_id": f"bowl:{pid}:hand:{h['hand']}", "hand": h["hand"], "balls": h["balls"],
                         "wickets": h["wickets"], "economy": round(6.0 * h["runs"] / h["balls"], 2),
                         "low_sample": h["balls"] < LOW_SAMPLE}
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
    return {"evidence_id": "venue:ground", "venue_id": venue_id, **(v[0] if v else {}),
            "first_innings": {"evidence_id": "venue:first_inns", **inn},
            "toss_chase": {"evidence_id": "venue:toss", **toss},
            "dew_night": {"evidence_id": "venue:dew", **dew, "basis": basis,
                          "note": "dew gap = air temperature minus dew point in the second innings (reanalysis "
                                  "weather, not measured at the ground); smaller gap = dew more likely"}}


# ---------------------------------------------------------------- evidence IDs

ID_KEYS = ("evidence_id", "dismissals_evidence_id")


def evidence_ids(inputs) -> list[str]:
    """Every evidence ID in the inputs, in order, duplicates kept (a test checks they are unique)."""
    out: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ID_KEYS and isinstance(v, str):
                    out.append(v)
                else:
                    walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)

    walk(inputs)
    return out


def evidence_index(inputs) -> dict[str, dict]:
    """evidence_id -> the dict that carries it (the dismissal list is under its batter's ID)."""
    out: dict[str, dict] = {}

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("evidence_id"), str):
                out.setdefault(x["evidence_id"], x)
            if isinstance(x.get("dismissals_evidence_id"), str):
                out.setdefault(x["dismissals_evidence_id"], {"dismissal_modes": x.get("dismissal_modes", [])})
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)

    walk(inputs)
    return out


def inputs_digest(inputs: dict) -> str:
    """sha256 of the inputs (without the timing), so a saved run can be matched to the data it used."""
    body = {k: v for k, v in inputs.items() if k != "ms"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def get_gameplan_inputs(opponent_team_id: int, venue_id: int, before_date: str, *, own_team_id: int | None = None,
                        seasons_back: int = 3, player_ids: list[int] | None = None,
                        wh: Warehouse | None = None) -> dict:
    started = time.monotonic()
    wh = wh or ask_warehouse()
    start = _window(before_date, seasons_back)
    xi = get_likely_xi(opponent_team_id, before_date, wh=wh)
    ids = player_ids or [p["player_id"] for p in xi["players"]]
    names = {p["player_id"]: p for p in xi["players"] + xi["bench"]}
    lg = league_rates(wh, before_date, start)
    bat = _batter_cells(wh, ids, before_date, start, lg)
    bowl = _bowler_rows(wh, ids, before_date, start, lg)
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
                       "min_cell_balls": MIN_CELL_BALLS, "ipl_min_cell_balls": IPL_MIN_BALLS,
                       "expected": "for each ball, the league rate for the same competition, season, bowler kind "
                                   "and phase in the window; a cell's expected value is the ball-weighted mean",
                       "shrinkage": "60-ball prior toward expected_sr x the batter's sr_index (his runs / his "
                                    "expected runs); prior_sr is that value",
                       "ranking": "delta = sr_shrunk minus expected_sr (negative = weaker); below_expected = delta < 0",
                       "old_names": "league_sr = expected_sr, league_outs_per_100 = expected_outs_per_100, "
                                    "gap = delta, league_economy = expected_economy"},
            "source": "core_ball, core_player_match, core_innings_summary, core_match_context, mart_dew_match "
                      "(all rows before the date)",
            "ms": int((time.monotonic() - started) * 1000)}
