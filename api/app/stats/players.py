"""Player pages: profile, batting (F3) and bowling (F4).

Sums come from the materialized views. Per-ball detail (innings list, wagon wheel, pitch map,
head to head) comes from deliveries, filtered by the indexed batter_id or bowler_id.
Super overs are always left out.
"""
from psycopg import Connection

from app.filters import Filters
from app.stats import rates
from app.stats.rates import (GROUPS, LENGTHS, LINES, LOW_SAMPLE_BALLS, PHASES, PITCH_DOT_DASHED_BALLS,
                             UNKNOWN_GROUP, WEAKEST_GROUP_MIN_BALLS)

NOT_OUT_KINDS = "('retired hurt', 'retired not out')"


def profile(conn: Connection, player_id: int) -> dict | None:
    row = conn.execute(
        """
        SELECT p.player_id, p.full_name, p.scorecard_name, p.batting_hand,
               s.name AS bowling_style, COALESCE(g.bowling_group, 'Unknown') AS bowling_group
        FROM players p
        LEFT JOIN bowling_styles s ON s.style_id = p.style_id
        LEFT JOIN bowling_groups g ON g.style_id = p.style_id
        WHERE p.player_id = %(pid)s
        """,
        {"pid": player_id},
    ).fetchone()
    if row is None:
        return None
    teams = conn.execute(
        """
        SELECT t.team_id, t.name, t.is_international, COUNT(*) AS matches,
               MIN(m.season) AS first_season, MAX(m.season) AS last_season
        FROM match_players mp
        JOIN matches m ON m.match_id = mp.match_id
        JOIN teams t ON t.team_id = mp.team_id
        WHERE mp.player_id = %(pid)s
        GROUP BY t.team_id, t.name, t.is_international
        ORDER BY matches DESC
        """,
        {"pid": player_id},
    ).fetchall()
    roles = conn.execute(
        """
        SELECT (SELECT COALESCE(SUM(balls_faced), 0) FROM mv_batter_phase WHERE batter_id = %(pid)s) AS balls_faced,
               (SELECT COALESCE(SUM(legal_balls), 0) FROM mv_bowler_phase WHERE bowler_id = %(pid)s) AS balls_bowled
        """,
        {"pid": player_id},
    ).fetchone()
    country = next((t["name"] for t in teams if t["is_international"]), None)
    return {
        **row,
        "country": country,
        "matches": sum(t["matches"] for t in teams),
        "first_season": min((t["first_season"] for t in teams), default=None),
        "last_season": max((t["last_season"] for t in teams), default=None),
        "teams": teams,
        "balls_faced": roles["balls_faced"],
        "balls_bowled": roles["balls_bowled"],
    }


# ---------------------------------------------------------------- batting

def _batting_cells(conn: Connection, player_id: int, f: Filters) -> list[dict]:
    """One row per phase and bowling group from mv_batter_phase."""
    return conn.execute(
        f"""
        SELECT phase, bowling_group, SUM(balls_faced) AS balls, SUM(runs) AS runs, SUM(outs) AS outs,
               SUM(fours) AS fours, SUM(sixes) AS sixes, SUM(dots) AS dots
        FROM mv_batter_phase
        WHERE batter_id = %(pid)s AND {Filters.where()}
        GROUP BY phase, bowling_group
        """,
        {"pid": player_id, **f.params()},
    ).fetchall()


def _sum(rows: list[dict], *keys: str) -> dict:
    return {k: sum(r[k] for r in rows) for k in keys}


def _batting_line(totals: dict) -> dict:
    return {
        **totals,
        "strike_rate": rates.strike_rate(totals["runs"], totals["balls"]),
        "average": rates.average(totals["runs"], totals["outs"]),
        "low_sample": totals["balls"] < LOW_SAMPLE_BALLS,
    }


def weakest(lines: list[dict], min_balls: int) -> dict | None:
    """Lowest strike rate among known groups with at least min_balls balls (docs/CRICKET_RULES.md)."""
    eligible = [x for x in lines if x["bowling_group"] != UNKNOWN_GROUP and x["balls"] >= min_balls]
    return min(eligible, key=lambda x: (x["strike_rate"], -x["balls"]), default=None)


def batting_groups(cells: list[dict]) -> list[dict]:
    keys = ("balls", "runs", "outs", "fours", "sixes", "dots")
    return [
        {"bowling_group": g, **_batting_line(_sum([c for c in cells if c["bowling_group"] == g], *keys))}
        for g in GROUPS + [UNKNOWN_GROUP]
    ]


def innings_list(conn: Connection, player_id: int, f: Filters) -> list[dict]:
    """Every innings the player batted in (faced a ball or was out), newest first."""
    return conn.execute(
        f"""
        WITH faced AS (
            SELECT d.innings_id, SUM(d.runs_batter) AS runs, SUM((d.wides = 0)::int) AS balls,
                   SUM(d.is_four::int) AS fours, SUM(d.is_six::int) AS sixes
            FROM deliveries d
            JOIN innings i ON i.innings_id = d.innings_id
            WHERE d.batter_id = %(pid)s AND NOT i.is_super_over AND {Filters.where('d.')}
            GROUP BY d.innings_id
        ),
        outs AS (
            SELECT DISTINCT d.innings_id
            FROM wickets w
            JOIN deliveries d ON d.delivery_id = w.delivery_id
            JOIN innings i ON i.innings_id = d.innings_id
            WHERE w.player_out_id = %(pid)s AND w.kind NOT IN {NOT_OUT_KINDS}
              AND NOT i.is_super_over AND {Filters.where('d.')}
        ),
        batted AS (SELECT innings_id FROM faced UNION SELECT innings_id FROM outs)
        SELECT i.innings_id, m.match_id, m.match_date, c.short_name AS comp, m.season,
               opp.team_id AS opponent_id, opp.name AS opponent,
               COALESCE(fc.runs, 0) AS runs, COALESCE(fc.balls, 0) AS balls,
               COALESCE(fc.fours, 0) AS fours, COALESCE(fc.sixes, 0) AS sixes,
               (o.innings_id IS NULL) AS not_out
        FROM batted b
        JOIN innings i ON i.innings_id = b.innings_id
        JOIN matches m ON m.match_id = i.match_id
        JOIN competitions c ON c.competition_id = m.competition_id
        JOIN teams opp ON opp.team_id = i.bowling_team_id
        LEFT JOIN faced fc ON fc.innings_id = b.innings_id
        LEFT JOIN outs o ON o.innings_id = b.innings_id
        ORDER BY m.match_date DESC, i.innings_id DESC
        """,
        {"pid": player_id, **f.params()},
    ).fetchall()


def batting(conn: Connection, player_id: int, f: Filters) -> dict:
    cells = _batting_cells(conn, player_id, f)
    keys = ("balls", "runs", "outs", "fours", "sixes", "dots")
    summary = _batting_line(_sum(cells, *keys))
    summary["dot_percent"] = rates.percent(summary["dots"], summary["balls"])
    by_phase = [
        {"phase": p, "name": name, **_batting_line(_sum([c for c in cells if c["phase"] == p], *keys))}
        for p, name in PHASES.items()
    ]
    groups = batting_groups(cells)
    innings = innings_list(conn, player_id, f)
    last10 = innings[:10]
    return {
        "player_id": player_id,
        "filters": f.label(),
        "summary": {**summary, "innings": len(innings),
                    "not_outs": sum(i["not_out"] for i in innings),
                    "fifties": sum(50 <= i["runs"] < 100 for i in innings),
                    "hundreds": sum(i["runs"] >= 100 for i in innings),
                    "highest": max(innings, key=lambda i: (i["runs"], i["not_out"]), default=None)},
        "by_phase": by_phase,
        "by_group": groups,
        "weakest_group": weakest(groups, WEAKEST_GROUP_MIN_BALLS),
        "last_10_innings": {
            "innings": last10,
            **_batting_line(_sum(last10, "runs", "balls") | {"outs": sum(not i["not_out"] for i in last10)}),
        },
    }


def wagon(conn: Connection, player_id: int, f: Filters) -> dict:
    """Boundary lines for the wagon wheel, plus runs by zone. Only balls with wagon data."""
    params = {"pid": player_id, **f.params()}
    base = f"""
        FROM deliveries d
        JOIN innings i ON i.innings_id = d.innings_id
        JOIN ball_locations l ON l.delivery_id = d.delivery_id
        WHERE d.batter_id = %(pid)s AND NOT i.is_super_over AND d.wides = 0
          AND l.wagon_x IS NOT NULL AND l.wagon_y IS NOT NULL AND {Filters.where('d.')}
    """
    shots = conn.execute(
        f"SELECT l.wagon_x AS x, l.wagon_y AS y, l.wagon_zone AS zone, d.is_six AS six {base} "
        "AND (d.is_four OR d.is_six) ORDER BY d.delivery_id",
        params,
    ).fetchall()
    zones = conn.execute(
        f"SELECT l.wagon_zone AS zone, COUNT(*) AS balls, SUM(d.runs_batter) AS runs {base} "
        "GROUP BY l.wagon_zone ORDER BY l.wagon_zone",
        params,
    ).fetchall()
    return {
        "player_id": player_id,
        "filters": f.label(),
        "balls_with_location": sum(z["balls"] for z in zones),
        "runs_with_location": sum(z["runs"] for z in zones),
        "fours": [{"x": s["x"], "y": s["y"], "zone": s["zone"]} for s in shots if not s["six"]],
        "sixes": [{"x": s["x"], "y": s["y"], "zone": s["zone"]} for s in shots if s["six"]],
        "zones": zones,
    }


# ---------------------------------------------------------------- pitch maps

def _pitch_grid(rows: list[dict], value_key: str, make_value, dashed_under: int) -> list[dict]:
    by_cell = {(r["pitch_length"], r["pitch_line"]): r for r in rows}
    cells = []
    for length, length_label in LENGTHS.items():
        for line, line_label in LINES.items():
            r = by_cell.get((length, line))
            balls = r["balls"] if r else 0
            cells.append({
                "length": length, "length_label": length_label, "line": line, "line_label": line_label,
                "balls": balls,
                "runs": r["runs"] if r else 0,
                "wickets": r["wickets"] if r else 0,
                value_key: make_value(r["runs"], balls) if r else None,
                "low_sample": balls < dashed_under,
            })
    return cells


def batting_pitch_map(conn: Connection, player_id: int, f: Filters) -> dict:
    """Strike rate by length and line. Counts legal balls with both length and line known."""
    rows = conn.execute(
        f"""
        SELECT l.pitch_length, l.pitch_line, COUNT(*) AS balls, SUM(d.runs_batter) AS runs,
               COUNT(w.delivery_id) AS wickets
        FROM deliveries d
        JOIN innings i ON i.innings_id = d.innings_id
        JOIN ball_locations l ON l.delivery_id = d.delivery_id
        LEFT JOIN wickets w ON w.delivery_id = d.delivery_id AND w.player_out_id = d.batter_id
                           AND w.kind NOT IN {NOT_OUT_KINDS}
        WHERE d.batter_id = %(pid)s AND NOT i.is_super_over AND d.is_legal
          AND l.pitch_length IS NOT NULL AND l.pitch_line IS NOT NULL AND {Filters.where('d.')}
        GROUP BY l.pitch_length, l.pitch_line
        """,
        {"pid": player_id, **f.params()},
    ).fetchall()
    cells = _pitch_grid(rows, "strike_rate", rates.strike_rate, LOW_SAMPLE_BALLS)
    eligible = [c for c in cells if not c["low_sample"]]
    return {
        "player_id": player_id,
        "filters": f.label(),
        "balls_with_location": sum(c["balls"] for c in cells),
        "cells": cells,
        "weakest_cell": min(eligible, key=lambda c: (c["strike_rate"], -c["balls"]), default=None),
    }


def bowling_pitch_map(conn: Connection, player_id: int, f: Filters, hand: str | None) -> dict:
    """Economy by length and line, plus wickets by length. Legal balls with location data only.

    hand: 'R' or 'L' for right- or left-handed batters, None for all batters.
    """
    params = {"pid": player_id, "hand": hand, **f.params()}
    base = f"""
        FROM deliveries d
        JOIN innings i ON i.innings_id = d.innings_id
        JOIN ball_locations l ON l.delivery_id = d.delivery_id
        JOIN players bt ON bt.player_id = d.batter_id
        LEFT JOIN wickets w ON w.delivery_id = d.delivery_id AND w.bowler_credited
        WHERE d.bowler_id = %(pid)s AND NOT i.is_super_over AND d.is_legal
          AND (%(hand)s::text IS NULL OR bt.batting_hand = %(hand)s)
          AND {Filters.where('d.')}
    """
    rows = conn.execute(
        f"""
        SELECT l.pitch_length, l.pitch_line, COUNT(*) AS balls,
               SUM(d.runs_batter + d.wides + d.noballs) AS runs, COUNT(w.delivery_id) AS wickets
        {base} AND l.pitch_length IS NOT NULL AND l.pitch_line IS NOT NULL
        GROUP BY l.pitch_length, l.pitch_line
        """,
        params,
    ).fetchall()
    kinds = conn.execute(
        f"""
        SELECT l.pitch_length, w.kind, COUNT(*) AS wickets
        {base} AND w.delivery_id IS NOT NULL AND l.pitch_length IS NOT NULL
        GROUP BY l.pitch_length, w.kind
        """,
        params,
    ).fetchall()
    by_length = []
    for length, label in LENGTHS.items():
        here = [k for k in kinds if k["pitch_length"] == length]
        by_length.append({
            "length": length, "length_label": label,
            "wickets": sum(k["wickets"] for k in here),
            "kinds": {k["kind"]: k["wickets"] for k in sorted(here, key=lambda k: -k["wickets"])},
        })
    cells = _pitch_grid(rows, "economy", rates.economy, PITCH_DOT_DASHED_BALLS)
    return {
        "player_id": player_id,
        "filters": f.label(),
        "hand": hand,
        "balls_with_location": sum(c["balls"] for c in cells),
        "cells": cells,
        "wickets_by_length": by_length,
    }


# ---------------------------------------------------------------- bowling

def _bowling_line(t: dict) -> dict:
    return {
        **t,
        "economy": rates.economy(t["runs"], t["balls"]),
        "average": rates.average(t["runs"], t["wickets"]),
        "strike_rate": rates.per(t["balls"], t["wickets"]),
        "dot_percent": rates.percent(t["dots"], t["balls"]),
        "low_sample": t["balls"] < LOW_SAMPLE_BALLS,
    }


def bowling(conn: Connection, player_id: int, f: Filters) -> dict:
    """balls = legal balls. runs = runs conceded (no byes or leg-byes)."""
    cells = conn.execute(
        f"""
        SELECT phase, batter_hand, SUM(legal_balls) AS balls, SUM(runs_conceded) AS runs,
               SUM(wickets) AS wickets, SUM(dots) AS dots
        FROM mv_bowler_phase
        WHERE bowler_id = %(pid)s AND {Filters.where()}
        GROUP BY phase, batter_hand
        """,
        {"pid": player_id, **f.params()},
    ).fetchall()
    keys = ("balls", "runs", "wickets", "dots")
    summary = _bowling_line(_sum(cells, *keys))
    by_phase = []
    for p, name in PHASES.items():
        line = _bowling_line(_sum([c for c in cells if c["phase"] == p], *keys))
        by_phase.append({"phase": p, "name": name, **line,
                         "share_of_balls": rates.percent(line["balls"], summary["balls"])})
    hands = {"R": "Right-handers", "L": "Left-handers", "U": "Hand not known"}
    vs_hand = [{"hand": h, "name": name, **_bowling_line(_sum([c for c in cells if c["batter_hand"] == h], *keys))}
               for h, name in hands.items()]
    return {"player_id": player_id, "filters": f.label(), "summary": summary,
            "by_phase": by_phase, "vs_hand": vs_hand}


def head_to_head(conn: Connection, f: Filters, batter_id: int | None = None, bowler_id: int | None = None,
                 limit: int = 10) -> list[dict]:
    """Batter vs single bowlers (give batter_id) or bowler vs single batters (give bowler_id).

    Sorted by balls faced. outs = wickets the bowler gets credit for (run-outs do not count).
    """
    if (batter_id is None) == (bowler_id is None):
        raise ValueError("give batter_id or bowler_id")
    me, other = ("batter_id", "bowler_id") if batter_id is not None else ("bowler_id", "batter_id")
    rows = conn.execute(
        f"""
        SELECT d.{other} AS player_id, p.full_name,
               SUM((d.wides = 0)::int) AS balls, SUM(d.runs_batter) AS runs,
               SUM((d.wides = 0 AND d.runs_batter = 0)::int) AS dots,
               SUM(d.is_four::int) AS fours, SUM(d.is_six::int) AS sixes,
               COUNT(w.delivery_id) AS outs
        FROM deliveries d
        JOIN innings i ON i.innings_id = d.innings_id
        JOIN players p ON p.player_id = d.{other}
        LEFT JOIN wickets w ON w.delivery_id = d.delivery_id AND w.bowler_credited
                           AND w.player_out_id = d.batter_id
        WHERE d.{me} = %(pid)s AND NOT i.is_super_over AND {Filters.where('d.')}
        GROUP BY d.{other}, p.full_name
        ORDER BY balls DESC, outs DESC, d.{other}
        LIMIT %(limit)s
        """,
        {"pid": batter_id if batter_id is not None else bowler_id, "limit": limit, **f.params()},
    ).fetchall()
    return [{**r, "strike_rate": rates.strike_rate(r["runs"], r["balls"]),
             "balls_per_out": rates.per(r["balls"], r["outs"]),
             "low_sample": r["balls"] < LOW_SAMPLE_BALLS} for r in rows]
