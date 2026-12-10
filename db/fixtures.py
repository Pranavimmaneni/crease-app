"""Test fixtures and consistency checks for the materialized views.

The SQL here runs on both PostgreSQL (db/load.py) and DuckDB (db/verify_duckdb.py).
Expected numbers come from docs/PRD.md, "Test fixtures" (IPL 2021-24).

Player and venue ids (checked on the master data, all names unique):
  669 Suryakumar Yadav, 1238 Jasprit Bumrah, 3374 Virat Kohli, venue 64 Wankhede Stadium. IPL = competition 2.
"""
import numbers

IPL_21_24 = "competition_id = 2 AND season BETWEEN 2021 AND 2024"

# (name, sql, expected row). Rates are rounded as in the PRD.
FIXTURES = [
    (
        "Bumrah: legal balls, economy",
        f"""SELECT SUM(legal_balls), ROUND(SUM(runs_conceded) * 6.0 / SUM(legal_balls), 2)
            FROM mv_bowler_phase WHERE bowler_id = 1238 AND {IPL_21_24}""",
        (961, 7.05),
    ),
    (
        "Bumrah death overs: legal balls, economy",
        f"""SELECT SUM(legal_balls), ROUND(SUM(runs_conceded) * 6.0 / SUM(legal_balls), 2)
            FROM mv_bowler_phase WHERE bowler_id = 1238 AND phase = 3 AND {IPL_21_24}""",
        (361, 7.26),
    ),
    (
        "Suryakumar: runs, balls faced, strike rate, sixes",
        f"""SELECT SUM(runs), SUM(balls_faced), ROUND(SUM(runs) * 100.0 / SUM(balls_faced), 1), SUM(sixes)
            FROM mv_batter_phase WHERE batter_id = 669 AND {IPL_21_24}""",
        (1570, 969, 162.0, 72),
    ),
    (
        "Kohli: runs, balls faced, strike rate",
        f"""SELECT SUM(runs), SUM(balls_faced), ROUND(SUM(runs) * 100.0 / SUM(balls_faced), 1)
            FROM mv_batter_phase WHERE batter_id = 3374 AND {IPL_21_24}""",
        (2126, 1569, 135.5),
    ),
    (
        "Wankhede: matches, chasing wins",
        f"""SELECT SUM(matches), SUM(chase_wins)
            FROM mv_venue_season WHERE venue_id = 64 AND {IPL_21_24}""",
        (45, 27),
    ),
]

# Super overs to leave out (docs/CRICKET_RULES.md; 478 balls in the midterm load).
NOT_SUPER = "JOIN innings i ON i.innings_id = d.innings_id WHERE NOT i.is_super_over"
NOT_OUT_KINDS = "('retired hurt', 'retired not out')"

# (name, sql on a view, sql on the raw tables). Both must return the same row.
CONSISTENCY = [
    (
        "Super-over balls left out",
        "SELECT COUNT(*) FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id WHERE i.is_super_over",
        "SELECT 478",
    ),
    (
        "mv_batter_phase = deliveries (runs, balls faced, fours, sixes)",
        "SELECT SUM(runs), SUM(balls_faced), SUM(fours), SUM(sixes) FROM mv_batter_phase",
        f"""SELECT SUM(d.runs_batter), SUM((d.wides = 0)::int), SUM(d.is_four::int), SUM(d.is_six::int)
            FROM deliveries d {NOT_SUPER}""",
    ),
    (
        "mv_batter_phase outs = wickets (by player_out_id)",
        "SELECT SUM(outs) FROM mv_batter_phase",
        f"""SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id {NOT_SUPER}
            AND w.kind NOT IN {NOT_OUT_KINDS}""",
    ),
    (
        "mv_batter_venue = mv_batter_phase (runs, balls faced, outs)",
        "SELECT SUM(runs), SUM(balls_faced), SUM(outs) FROM mv_batter_venue",
        "SELECT SUM(runs), SUM(balls_faced), SUM(outs) FROM mv_batter_phase",
    ),
    (
        "mv_bowler_phase = deliveries (legal balls, runs conceded, wickets)",
        "SELECT SUM(legal_balls), SUM(runs_conceded), SUM(wickets) FROM mv_bowler_phase",
        f"""SELECT SUM(d.is_legal::int), SUM(d.runs_batter + d.wides + d.noballs),
                   (SELECT COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
                    {NOT_SUPER} AND w.bowler_credited)
            FROM deliveries d {NOT_SUPER}""",
    ),
    (
        "mv_pitch_map = legal balls with length and line",
        "SELECT SUM(legal_balls) FROM mv_pitch_map",
        f"""SELECT COUNT(*) FROM deliveries d JOIN ball_locations l ON l.delivery_id = d.delivery_id {NOT_SUPER}
            AND d.is_legal AND l.pitch_length IS NOT NULL AND l.pitch_line IS NOT NULL""",
    ),
    (
        "mv_innings_totals = deliveries (runs, legal balls, phase runs add up)",
        "SELECT SUM(runs), SUM(legal_balls), SUM(runs_p1 + runs_p2 + runs_p3) FROM mv_innings_totals",
        f"SELECT SUM(d.runs_total), SUM(d.is_legal::int), SUM(d.runs_total) FROM deliveries d {NOT_SUPER}",
    ),
    (
        "mv_venue_season matches = matches table",
        "SELECT SUM(matches), SUM(results) FROM mv_venue_season",
        "SELECT COUNT(*), SUM((result = 'win')::int) FROM matches",
    ),
    (
        "mv_venue_season style wickets = bowler wickets",
        "SELECT SUM(pace_wickets + spin_wickets + unknown_style_wickets) FROM mv_venue_season",
        "SELECT SUM(wickets) FROM mv_bowler_phase",
    ),
]


def normalize(row):
    """Turn Decimal / numpy values into plain floats and ints so rows compare cleanly."""
    out = []
    for value in row:
        if value is None or isinstance(value, numbers.Integral):
            out.append(value if value is None else int(value))
        else:
            out.append(round(float(value), 2))
    return tuple(out)


def run_all(fetch_one):
    """Run every fixture and consistency check. fetch_one(sql) returns one row.

    Returns (lines, failures) so the caller can print the report and set the exit code.
    """
    lines, failures = [], 0
    lines.append("Test fixtures (docs/PRD.md, IPL 2021-24)")
    for name, sql, expected in FIXTURES:
        got = normalize(fetch_one(sql))
        ok = got == normalize(expected)
        failures += not ok
        lines.append(f"  {'PASS' if ok else 'FAIL'}  {name}: expected {expected}, got {got}")
    lines.append("Consistency checks (view vs raw tables)")
    for name, view_sql, raw_sql in CONSISTENCY:
        got, want = normalize(fetch_one(view_sql)), normalize(fetch_one(raw_sql))
        ok = got == want
        failures += not ok
        lines.append(f"  {'PASS' if ok else 'FAIL'}  {name}: view {got}, raw {want}")
    return lines, failures
