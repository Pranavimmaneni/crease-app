"""Venues (F6).

chase win % = chasing wins / matches with a result (no ties, no results).
First-innings average leaves out no-result and rain-rule (D/L, VJD) matches.
"""
from psycopg import Connection

from app.filters import Filters
from app.stats import rates
from app.stats.rates import PHASES, VENUE_MIN_BALLS


def venue_name(conn: Connection, venue_id: int) -> str:
    return conn.execute("SELECT name FROM venues WHERE venue_id = %(vid)s", {"vid": venue_id}).fetchone()["name"]


def venue_list(conn: Connection, f: Filters) -> list[dict]:
    """Venues grouped by competition, busiest first."""
    rows = conn.execute(
        f"""
        SELECT c.short_name AS comp, c.name AS comp_name, v.venue_id, v.name, v.city, v.country,
               SUM(mv.matches) AS matches, MIN(mv.season) AS first_season, MAX(mv.season) AS last_season
        FROM mv_venue_season mv
        JOIN venues v ON v.venue_id = mv.venue_id
        JOIN competitions c ON c.competition_id = mv.competition_id
        WHERE {Filters.where('mv.')}
        GROUP BY c.competition_id, c.short_name, c.name, v.venue_id, v.name, v.city, v.country
        ORDER BY c.competition_id, matches DESC, v.name
        """,
        f.params(),
    ).fetchall()
    groups: dict[str, dict] = {}
    for r in rows:
        group = groups.setdefault(r["comp"], {"comp": r["comp"], "comp_name": r["comp_name"], "venues": []})
        group["venues"].append({k: r[k] for k in ("venue_id", "name", "city", "country", "matches",
                                                   "first_season", "last_season")})
    return list(groups.values())


SUMS = """SUM(matches) AS matches, SUM(results) AS results, SUM(chase_wins) AS chase_wins,
          SUM(first_inns_runs) AS first_inns_runs, SUM(first_inns_count) AS first_inns_count,
          SUM(pace_wickets) AS pace_wickets, SUM(spin_wickets) AS spin_wickets,
          SUM(unknown_style_wickets) AS unknown_style_wickets"""


def _headline(t: dict) -> dict:
    t = {k: (v or 0) for k, v in t.items()}
    return {
        **t,
        "chase_win_percent": rates.percent(t["chase_wins"], t["results"]),
        "first_inns_average": rates.average(t["first_inns_runs"], t["first_inns_count"]),
        "pace_wicket_percent": rates.percent(t["pace_wickets"], t["pace_wickets"] + t["spin_wickets"]),
    }


def venue(conn: Connection, venue_id: int, f: Filters) -> dict | None:
    info = conn.execute("SELECT venue_id, name, city, country FROM venues WHERE venue_id = %(vid)s",
                        {"vid": venue_id}).fetchone()
    if info is None:
        return None
    params = {"vid": venue_id, **f.params()}
    here = conn.execute(f"SELECT {SUMS} FROM mv_venue_season WHERE venue_id = %(vid)s AND {Filters.where()}",
                        params).fetchone()
    # "League" = every venue under the same filter, for comparison.
    league = conn.execute(f"SELECT {SUMS} FROM mv_venue_season WHERE {Filters.where()}", params).fetchone()
    comps = conn.execute(
        f"""
        SELECT c.short_name AS comp, SUM(mv.matches) AS matches
        FROM mv_venue_season mv JOIN competitions c ON c.competition_id = mv.competition_id
        WHERE mv.venue_id = %(vid)s AND {Filters.where('mv.')}
        GROUP BY c.competition_id, c.short_name ORDER BY c.competition_id
        """,
        params,
    ).fetchall()
    seasons = conn.execute(
        f"""
        SELECT season, SUM(matches) AS matches, SUM(first_inns_runs) AS first_inns_runs,
               SUM(first_inns_count) AS first_inns_count
        FROM mv_venue_season WHERE venue_id = %(vid)s AND {Filters.where()}
        GROUP BY season ORDER BY season
        """,
        params,
    ).fetchall()
    phase_rows = conn.execute(
        f"""
        SELECT innings_no,
               SUM(runs_p1) AS runs_p1, SUM(balls_p1) AS balls_p1,
               SUM(runs_p2) AS runs_p2, SUM(balls_p2) AS balls_p2,
               SUM(runs_p3) AS runs_p3, SUM(balls_p3) AS balls_p3,
               COUNT(*) AS innings
        FROM mv_innings_totals
        WHERE venue_id = %(vid)s AND innings_no IN (1, 2) AND NOT rain_method AND {Filters.where()}
        GROUP BY innings_no
        """,
        params,
    ).fetchall()
    by_innings = {r["innings_no"]: r for r in phase_rows}
    run_rate_by_phase = []
    for p, name in PHASES.items():
        line = {"phase": p, "name": name}
        for no, key in ((1, "bat_first"), (2, "chasing")):
            r = by_innings.get(no)
            runs, balls = (r[f"runs_p{p}"], r[f"balls_p{p}"]) if r else (0, 0)
            line[key] = {"runs": runs, "balls": balls, "run_rate": rates.run_rate(runs, balls)}
        run_rate_by_phase.append(line)
    return {
        **info,
        "filters": f.label(),
        "competitions": comps,
        "headline": _headline(here),
        "league": _headline(league),
        "first_innings_by_season": [
            {**s, "average": rates.average(s["first_inns_runs"], s["first_inns_count"])} for s in seasons
        ],
        "run_rate_by_phase": run_rate_by_phase,
        "run_rate_innings": {"bat_first": by_innings.get(1, {}).get("innings", 0),
                             "chasing": by_innings.get(2, {}).get("innings", 0)},
        **faster_slower(conn, venue_id, f),
    }


def faster_slower(conn: Connection, venue_id: int, f: Filters, limit: int = 5) -> dict:
    """Batters with 60+ balls here and 60+ balls elsewhere, by strike-rate gap.

    With no season filter, only batters who played in the last 3 seasons of the data are listed: otherwise players
    who retired 15 years ago fill the lists (user review 9 Dec, item 28). Their numbers still use every season."""
    recent_only = f.season_from is None and f.season_to is None
    rows = conn.execute(
        f"""
        WITH here AS (
            SELECT batter_id, SUM(balls_faced) AS balls, SUM(runs) AS runs
            FROM mv_batter_venue WHERE venue_id = %(vid)s AND {Filters.where()}
              AND (NOT %(recent_only)s OR batter_id IN (
                  SELECT batter_id FROM mv_batter_venue
                  WHERE season >= (SELECT MAX(season) FROM mv_batter_venue) - 2))
            GROUP BY batter_id HAVING SUM(balls_faced) >= %(min_balls)s
        ),
        everywhere AS (
            SELECT batter_id, SUM(balls_faced) AS balls, SUM(runs) AS runs
            FROM mv_batter_venue WHERE batter_id IN (SELECT batter_id FROM here) AND {Filters.where()}
            GROUP BY batter_id
        )
        SELECT h.batter_id AS player_id, p.full_name, h.balls, h.runs,
               e.balls - h.balls AS balls_elsewhere, e.runs - h.runs AS runs_elsewhere
        FROM here h JOIN everywhere e ON e.batter_id = h.batter_id
        JOIN players p ON p.player_id = h.batter_id
        WHERE e.balls - h.balls >= %(min_balls)s
        """,
        {"vid": venue_id, "min_balls": VENUE_MIN_BALLS, "recent_only": recent_only, **f.params()},
    ).fetchall()
    out = []
    for r in rows:
        here_sr = rates.strike_rate(r["runs"], r["balls"])
        else_sr = rates.strike_rate(r["runs_elsewhere"], r["balls_elsewhere"])
        out.append({**r, "strike_rate": here_sr, "strike_rate_elsewhere": else_sr,
                    "gap": round(here_sr - else_sr, 1)})
    return {
        "min_balls": VENUE_MIN_BALLS,
        "recent_only": recent_only,
        "score_faster": sorted([x for x in out if x["gap"] > 0], key=lambda x: -x["gap"])[:limit],
        "slow_down": sorted([x for x in out if x["gap"] < 0], key=lambda x: x["gap"])[:limit],
    }
