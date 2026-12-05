"""Fill the expected answers in eval/gate_30.csv from the warehouse (read only).

Each question has two SQL paths:
  sql   - the reference answer, on the Ask tables (core_ball, core_innings_summary, marts ...)
  check - a second, independent path, mostly on the source tables (deliveries, innings, wickets, matches)
The script writes expected_value and expected_sql, and puts the check result in checked_against.
checked_by and checked_on stay empty: a teammate fills them after a manual check.

Counting rules (ref_glossary): super-over balls are left out; batter balls = wides = 0;
bowler runs = runs_batter + wides + noballs; economy = 6 * bowler runs / legal balls;
wickets = bowler-credited; ball order in an innings = over_no, ball_seq (ball_seq restarts each over).

This file is in eval/, not in the app. Never copy the held-out SQL or answers into a prompt or example.

Usage (repo root): api/.venv/Scripts/python.exe eval/fill_gate_30.py [--dry-run]
"""
import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from app.data.warehouse import ask_warehouse  # noqa: E402

GATE = ROOT / "eval" / "gate_30.csv"

NO_SO = "NOT b.is_super_over"
FACED = "SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END)"
LEGAL = "SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END)"
RAW = ("FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id JOIN matches m ON m.match_id = d.match_id "
       "WHERE NOT i.is_super_over")


def top_runs(comp: int, season: str) -> dict:
    return {
        "sql": f"""
SELECT p.scorecard_name AS batter, SUM(b.runs_batter) AS runs, {FACED} AS balls, COUNT(DISTINCT b.match_id) AS matches
FROM core_ball b JOIN core_player p ON p.player_id = b.batter_id
WHERE b.competition_id = {comp} AND b.season_key = '{season}' AND {NO_SO}
GROUP BY p.player_id, p.scorecard_name ORDER BY runs DESC, p.scorecard_name LIMIT 3""",
        "check": f"""
SELECT p.scorecard_name, SUM(d.runs_batter) AS runs, SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END) AS balls
{RAW} AND m.competition_id = {comp} AND m.season_key = '{season}'
GROUP BY p.player_id, p.scorecard_name ORDER BY runs DESC, p.scorecard_name LIMIT 3""".replace(
            "WHERE NOT", "JOIN core_player p ON p.player_id = d.batter_id WHERE NOT"),
        "fmt": lambda r: "; ".join(f"{x[0]} {x[1]} runs ({x[2]} balls)" for x in r),
        "cmp": lambda r: [(x[0], x[1], x[2]) for x in r],
    }


def top_wickets(comp: int, season: str) -> dict:
    return {
        "sql": f"""
SELECT p.scorecard_name AS bowler, SUM(b.bowler_wickets) AS wickets, SUM(b.bowler_runs) AS runs, {LEGAL} AS balls
FROM core_ball b JOIN core_player p ON p.player_id = b.bowler_id
WHERE b.competition_id = {comp} AND b.season_key = '{season}' AND {NO_SO}
GROUP BY p.player_id, p.scorecard_name ORDER BY wickets DESC, runs ASC, p.scorecard_name LIMIT 3""",
        "check": f"""
SELECT p.scorecard_name, COUNT(*) AS wickets, SUM(r.runs) AS runs
FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id JOIN innings i ON i.innings_id = d.innings_id
JOIN matches m ON m.match_id = d.match_id JOIN core_player p ON p.player_id = d.bowler_id
JOIN (SELECT d2.bowler_id, SUM(d2.runs_batter + d2.wides + d2.noballs) AS runs FROM deliveries d2 JOIN innings i2 ON i2.innings_id = d2.innings_id JOIN matches m2 ON m2.match_id = d2.match_id WHERE NOT i2.is_super_over AND m2.competition_id = {comp} AND m2.season_key = '{season}' GROUP BY d2.bowler_id) r ON r.bowler_id = d.bowler_id
WHERE w.bowler_credited AND NOT i.is_super_over AND m.competition_id = {comp} AND m.season_key = '{season}'
GROUP BY p.player_id, p.scorecard_name ORDER BY wickets DESC, runs ASC, p.scorecard_name LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} {x[1]} wkts ({x[2]} runs, {x[3]} balls)" for x in r),
        "cmp": lambda r: [(x[0], x[1]) for x in r],
    }


def best_figures(comp: int) -> dict:
    return {
        "sql": f"""
SELECT p.scorecard_name AS bowler, b.match_date, SUM(b.bowler_wickets) AS wickets, SUM(b.bowler_runs) AS runs
FROM core_ball b JOIN core_player p ON p.player_id = b.bowler_id
WHERE b.competition_id = {comp} AND {NO_SO}
GROUP BY b.innings_id, b.match_date, p.player_id, p.scorecard_name ORDER BY wickets DESC, runs ASC, p.scorecard_name LIMIT 3""",
        "check": f"""
SELECT p.scorecard_name, pm.match_date, pm.bowl_wkts, pm.bowl_runs
FROM core_player_match pm JOIN core_player p ON p.player_id = pm.player_id
WHERE pm.competition_id = {comp} AND pm.bowled ORDER BY pm.bowl_wkts DESC, pm.bowl_runs ASC, p.scorecard_name LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} {x[2]}/{x[3]} on {x[1]}" for x in r),
        "cmp": lambda r: [(x[0], x[1], x[2], x[3]) for x in r],
    }


def highest_total(comp: int) -> dict:
    return {
        "sql": f"""
SELECT t.name AS team, o.name AS opponent, m.match_date, s.runs, s.wickets
FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id
JOIN teams t ON t.team_id = s.batting_team_id JOIN teams o ON o.team_id = s.bowling_team_id
WHERE m.competition_id = {comp} AND NOT s.is_super_over ORDER BY s.runs DESC LIMIT 3""",
        "check": f"""
SELECT t.name, m.match_date, SUM(d.runs_total) AS runs
{RAW} AND m.competition_id = {comp}
GROUP BY d.innings_id, t.name, m.match_date ORDER BY runs DESC, t.name LIMIT 3""".replace(
            "WHERE NOT", "JOIN teams t ON t.team_id = i.batting_team_id WHERE NOT"),
        "fmt": lambda r: "; ".join(f"{x[0]} {x[3]}/{x[4]} v {x[1]} on {x[2]}" for x in r),
        "cmp": lambda r: [(x[0], x[2], x[3]) for x in r],
        "cmp_check": lambda r: [(x[0], x[1], x[2]) for x in r],
    }


def fastest_fifty(comp: int) -> dict:
    return {
        "sql": f"""
WITH c AS (
  SELECT b.innings_id, b.match_date, b.batter_id,
         SUM(b.runs_batter) OVER (PARTITION BY b.innings_id, b.batter_id ORDER BY b.over_no, b.ball_seq
                                  ROWS UNBOUNDED PRECEDING) AS cum_runs,
         SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) OVER (PARTITION BY b.innings_id, b.batter_id
                                  ORDER BY b.over_no, b.ball_seq ROWS UNBOUNDED PRECEDING) AS cum_balls
  FROM core_ball b WHERE b.competition_id = {comp} AND {NO_SO}),
f AS (SELECT innings_id, match_date, batter_id, MIN(cum_balls) AS balls FROM c WHERE cum_runs >= 50
      GROUP BY innings_id, match_date, batter_id)
SELECT p.scorecard_name AS batter, f.balls, f.match_date
FROM f JOIN core_player p ON p.player_id = f.batter_id ORDER BY f.balls, f.match_date LIMIT 3""",
        "check": f"""
WITH c AS (
  SELECT d.innings_id, m.match_date, d.batter_id,
         SUM(d.runs_batter) OVER (PARTITION BY d.innings_id, d.batter_id ORDER BY d.over_no, d.ball_seq
                                  ROWS UNBOUNDED PRECEDING) AS cum_runs,
         SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END) OVER (PARTITION BY d.innings_id, d.batter_id
                                  ORDER BY d.over_no, d.ball_seq ROWS UNBOUNDED PRECEDING) AS cum_balls
  {RAW} AND m.competition_id = {comp})
SELECT p.scorecard_name, MIN(c.cum_balls) AS balls, c.match_date FROM c JOIN core_player p ON p.player_id = c.batter_id
WHERE c.cum_runs >= 50 GROUP BY c.innings_id, c.match_date, p.scorecard_name ORDER BY balls, c.match_date LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} {x[1]} balls on {x[2]}" for x in r),
        "cmp": lambda r: [(x[0], x[1], x[2]) for x in r],
    }


def yorker_economy(comp: int, season: str) -> dict:
    return {
        "sql": f"""
SELECT t.name AS bowling_team, {LEGAL} AS legal_balls, SUM(b.bowler_runs) AS runs,
       ROUND(6.0 * SUM(b.bowler_runs) / NULLIF({LEGAL}, 0), 2) AS economy
FROM core_ball b JOIN ball_locations l ON l.delivery_id = b.delivery_id JOIN teams t ON t.team_id = b.bowling_team_id
WHERE b.competition_id = {comp} AND b.season_key = '{season}' AND {NO_SO} AND l.pitch_length = 'YORKER'
GROUP BY t.name ORDER BY economy ASC, t.name""",
        "check": f"""
SELECT t.name, ROUND(6.0 * SUM(d.runs_batter + d.wides + d.noballs) / NULLIF(SUM(CASE WHEN d.is_legal THEN 1 ELSE 0 END), 0), 2)
{RAW} AND m.competition_id = {comp} AND m.season_key = '{season}' AND l.pitch_length = 'YORKER'
GROUP BY t.name ORDER BY 2 ASC, t.name""".replace(
            "WHERE NOT", "JOIN ball_locations l ON l.delivery_id = d.delivery_id "
                         "JOIN teams t ON t.team_id = i.bowling_team_id WHERE NOT"),
        "fmt": lambda r: "; ".join(f"{x[0]} {x[3]} ({x[1]} balls)" for x in r),
        "cmp": lambda r: [(x[0], x[3]) for x in r],
        "cmp_check": lambda r: [(x[0], x[1]) for x in r],
    }


def coverage(comp: int, season: str, layer: str) -> str:
    return (f"SELECT pct, numerator, denominator FROM mart_coverage WHERE competition_id = {comp} "
            f"AND season_key = '{season}' AND layer = '{layer}'")


def cov_fmt(what: str):
    return lambda r: f"{what} coverage {r[0][0]}% ({r[0][1]} of {r[0][2]} balls)" if r else f"{what} coverage: no row"


def first_innings_avg(where: str, having: int) -> dict:
    return {
        "sql": f"""
SELECT v.name AS venue, COUNT(*) AS innings, ROUND(AVG(1.0 * s.runs), 1) AS avg_first_innings
FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id JOIN core_venue v ON v.venue_id = m.venue_id
WHERE s.innings_no = 1 AND NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result' AND {where}
GROUP BY v.venue_id, v.name HAVING COUNT(*) >= {having} ORDER BY avg_first_innings DESC LIMIT 3""",
        "check": f"""
SELECT v.name, COUNT(*), ROUND(AVG(1.0 * c.inn1_runs), 1)
FROM core_match_context c JOIN matches m ON m.match_id = c.match_id JOIN core_venue v ON v.venue_id = c.venue_id
WHERE c.inn1_runs IS NOT NULL AND m.result IS DISTINCT FROM 'no result' AND {where}
GROUP BY v.venue_id, v.name HAVING COUNT(*) >= {having} ORDER BY 3 DESC LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} {x[2]} ({x[1]} innings)" for x in r),
        "cmp": lambda r: [(x[0], x[1], x[2]) for x in r],
    }


Q = {
    "Q007": top_runs(4, "2023-24"),
    "Q012": top_wickets(9, "2023-24"),
    "Q020": top_wickets(1, "2024"),
    "Q027": best_figures(4),
    "Q029": {
        "sql": f"""
SELECT p.scorecard_name AS batter, SUM(CASE WHEN b.is_six THEN 1 ELSE 0 END) AS sixes, COUNT(DISTINCT b.match_id) AS matches
FROM core_ball b JOIN core_player p ON p.player_id = b.batter_id
WHERE b.competition_id = 5 AND {NO_SO}
GROUP BY p.player_id, p.scorecard_name ORDER BY sixes DESC, p.scorecard_name LIMIT 3""",
        "check": """
SELECT p.scorecard_name, SUM(pm.bat_sixes) FROM core_player_match pm JOIN core_player p ON p.player_id = pm.player_id
WHERE pm.competition_id = 5 GROUP BY p.player_id, p.scorecard_name ORDER BY 2 DESC, p.scorecard_name LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} {x[1]} sixes ({x[2]} matches)" for x in r),
        "cmp": lambda r: [(x[0], x[1]) for x in r],
    },
    "Q034": highest_total(1),
    "Q036": fastest_fifty(1),
    "Q041": {
        "sql": """
SELECT p.scorecard_name AS player, COUNT(*) AS awards
FROM matches m JOIN core_player p ON p.player_id = m.player_of_match_id
WHERE m.competition_id = 2 GROUP BY p.player_id, p.scorecard_name ORDER BY awards DESC, p.scorecard_name LIMIT 3""",
        "check": """
SELECT p.scorecard_name, COUNT(*) FROM core_match_context c JOIN matches m ON m.match_id = c.match_id
JOIN core_player p ON p.player_id = m.player_of_match_id WHERE c.competition_id = 2
GROUP BY p.player_id, p.scorecard_name ORDER BY 2 DESC, p.scorecard_name LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} {x[1]}" for x in r),
        "cmp": lambda r: [(x[0], x[1]) for x in r],
    },
    "Q042": {
        "sql": f"""
SELECT COUNT(*) AS hundreds, STRING_AGG(comp || ' ' || match_date || ' ' || runs, ', ' ORDER BY match_date) AS innings
FROM (SELECT c.short_name AS comp, b.match_date, SUM(b.runs_batter) AS runs
      FROM core_ball b JOIN competitions c ON c.competition_id = b.competition_id
      WHERE b.batter_id = 4196 AND {NO_SO}
      GROUP BY b.innings_id, c.short_name, b.match_date HAVING SUM(b.runs_batter) >= 100) x""",
        "check": """
SELECT COUNT(*), '' FROM core_player_match WHERE player_id = 4196 AND bat_runs >= 100""",
        "fmt": lambda r: f"{r[0][0]} hundreds: {r[0][1]}",
        "cmp": lambda r: [r[0][0]],
    },
    "Q047": {
        "sql": f"""
WITH s AS (
  SELECT b.innings_id, b.match_date, b.bowler_id, b.bowler_wickets,
         LAG(b.bowler_wickets, 1) OVER w AS w1, LAG(b.bowler_wickets, 2) OVER w AS w2
  FROM core_ball b WHERE b.competition_id = 2 AND {NO_SO}
  WINDOW w AS (PARTITION BY b.innings_id, b.bowler_id ORDER BY b.over_no, b.ball_seq))
SELECT COUNT(DISTINCT s.innings_id || '-' || s.bowler_id) AS hat_tricks,
       STRING_AGG(p.scorecard_name || ' ' || s.match_date, ', ' ORDER BY s.match_date, p.scorecard_name) AS who
FROM s JOIN core_player p ON p.player_id = s.bowler_id
WHERE s.bowler_wickets > 0 AND s.w1 > 0 AND s.w2 > 0""",
        "check": """
WITH s AS (
  SELECT d.innings_id, d.bowler_id, CASE WHEN w.delivery_id IS NULL THEN 0 ELSE 1 END AS wk,
         LAG(CASE WHEN w.delivery_id IS NULL THEN 0 ELSE 1 END, 1) OVER x AS w1,
         LAG(CASE WHEN w.delivery_id IS NULL THEN 0 ELSE 1 END, 2) OVER x AS w2
  FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id JOIN matches m ON m.match_id = d.match_id
  LEFT JOIN (SELECT DISTINCT delivery_id FROM wickets WHERE bowler_credited) w ON w.delivery_id = d.delivery_id
  WHERE NOT i.is_super_over AND m.competition_id = 2
  WINDOW x AS (PARTITION BY d.innings_id, d.bowler_id ORDER BY d.over_no, d.ball_seq))
SELECT COUNT(DISTINCT innings_id || '-' || bowler_id), '' FROM s WHERE wk = 1 AND w1 = 1 AND w2 = 1""",
        "fmt": lambda r: f"{r[0][0]} hat-tricks: {r[0][1]}",
        "cmp": lambda r: [r[0][0]],
    },
    "Q056": first_innings_avg("m.competition_id = 4", 10),
    "Q065": yorker_economy(5, "2023"),
    "Q068": {
        "sql": f"""
SELECT COUNT(*) AS balls_with_commentary, SUM(CASE WHEN t.is_beaten THEN 1 ELSE 0 END) AS beaten,
       ROUND(100.0 * SUM(CASE WHEN t.is_beaten THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 1) AS beaten_pct
FROM core_ball b JOIN ball_locations l ON l.delivery_id = b.delivery_id
JOIN mart_ball_tags_wide t ON t.delivery_id = b.delivery_id
WHERE b.competition_id = 9 AND b.season_key = '2023-24' AND {NO_SO} AND b.bowler_pace_or_spin = 'spin'
  AND l.pitch_line = 'OUTSIDE_OFFSTUMP' AND t.has_text""",
        "check": f"""
SELECT COUNT(*), SUM(CASE WHEN EXISTS (SELECT 1 FROM feat_ball_tags f WHERE f.delivery_id = d.delivery_id
                                       AND f.tag = 'beaten') THEN 1 ELSE 0 END)
{RAW} AND m.competition_id = 9 AND m.season_key = '2023-24' AND p.pace_or_spin = 'spin'
  AND l.pitch_line = 'OUTSIDE_OFFSTUMP' AND t.has_text""".replace(
            "WHERE NOT i.", "JOIN core_player p ON p.player_id = d.bowler_id "
                            "JOIN ball_locations l ON l.delivery_id = d.delivery_id "
                            "JOIN mart_ball_tags_wide t ON t.delivery_id = d.delivery_id WHERE NOT i."),
        "fmt": lambda r: f"{r[0][1]} beaten, {r[0][2]}% ({r[0][1]} of {r[0][0]} balls with commentary)",
        "cmp": lambda r: [(r[0][0], r[0][1])],
    },
    "Q075": {
        **yorker_economy(1, "2024"),
        # teams with the most yorkers first: many of the 25 teams have only a few
        "fmt": lambda r: "; ".join(f"{x[0]} {x[3]} ({x[1]} balls)" for x in sorted(r, key=lambda x: (-x[1], x[0]))),
        "cov": coverage(1, "2024", "ball_locations.line_length"),
    },
    "Q084": {
        "sql": """
SELECT l.wagon_zone, COUNT(*) AS balls, SUM(b.runs_batter) AS runs
FROM core_ball b JOIN ball_locations l ON l.delivery_id = b.delivery_id
WHERE b.batter_id = 736 AND b.competition_id = 5 AND b.season_key = '2024' AND NOT b.is_super_over
  AND l.wagon_zone IS NOT NULL
GROUP BY l.wagon_zone ORDER BY runs DESC""",
        "check": """
SELECT wagon_zone, balls, runs FROM mart_wagon WHERE batter_id = 736 AND competition_id = 5 AND season_key = '2024'
ORDER BY runs DESC""",
        "fmt": lambda r: ("zones by runs: " + "; ".join(f"zone {x[0]} {x[2]} runs ({x[1]} balls)" for x in r)) if r
        else "no CPL 2024 balls for H Klaasen",
        "cmp": lambda r: [(x[0], x[1], x[2]) for x in r],
        "cov": coverage(5, "2024", "ball_locations.wagon"),
    },
    "Q092": {
        "sql": f"""
SELECT {LEGAL} AS legal_balls, SUM(b.bowler_runs) AS runs,
       ROUND(6.0 * SUM(b.bowler_runs) / NULLIF({LEGAL}, 0), 2) AS economy
FROM core_ball b
WHERE b.competition_id = 2 AND b.season_key = '2024' AND {NO_SO} AND b.phase = 1 AND b.bowl_kind = 'left-arm pace'""",
        "check": """
SELECT SUM(CASE WHEN d.is_legal THEN 1 ELSE 0 END), SUM(d.runs_batter + d.wides + d.noballs),
       ROUND(6.0 * SUM(d.runs_batter + d.wides + d.noballs) / NULLIF(SUM(CASE WHEN d.is_legal THEN 1 ELSE 0 END), 0), 2)
FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id JOIN matches m ON m.match_id = d.match_id
JOIN core_player p ON p.player_id = d.bowler_id
WHERE NOT i.is_super_over AND m.competition_id = 2 AND m.season_key = '2024' AND d.phase = 1
  AND p.bowling_arm = 'left' AND p.pace_or_spin = 'pace'""",
        "fmt": lambda r: f"economy {r[0][2]} ({r[0][1]} runs off {r[0][0]} legal balls)",
        "cmp": lambda r: [(r[0][0], r[0][1], r[0][2])],
        "cov": coverage(2, "2024", "core_ball.bowler_style_known"),
    },
    "Q140": {
        "sql": f"""
SELECT p.scorecard_name AS batter, {FACED} AS balls, SUM(b.runs_batter) AS runs,
       ROUND(100.0 * SUM(b.runs_batter) / NULLIF({FACED}, 0), 1) AS strike_rate
FROM core_ball b JOIN core_player p ON p.player_id = b.batter_id
WHERE b.bowler_spin_type = 'wrist' AND {NO_SO}
GROUP BY p.player_id, p.scorecard_name
HAVING {FACED} >= 100 AND 100.0 * SUM(b.runs_batter) / NULLIF({FACED}, 0) < 110
ORDER BY strike_rate ASC, balls DESC, p.scorecard_name""",
        "check": """
SELECT p.scorecard_name, SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END) AS balls, SUM(d.runs_batter),
       ROUND(100.0 * SUM(d.runs_batter) / NULLIF(SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END), 0), 1) AS sr
FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id JOIN core_player bw ON bw.player_id = d.bowler_id
JOIN core_player p ON p.player_id = d.batter_id
WHERE NOT i.is_super_over AND bw.spin_type = 'wrist'
GROUP BY p.player_id, p.scorecard_name
HAVING SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END) >= 100
   AND 100.0 * SUM(d.runs_batter) / NULLIF(SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END), 0) < 110
ORDER BY sr ASC, balls DESC, p.scorecard_name""",
        "fmt": lambda r: f"{len(r)} batters (min 100 balls v wrist spin, SR < 110); lowest 5: "
        + "; ".join(f"{x[0]} SR {x[3]} ({x[1]} balls)" for x in r[:5]),
        "cmp": lambda r: [(x[0], x[1], x[3]) for x in r],
        "cov_all": "core_ball.bowler_style_known",
    },
    "Q145": {
        "sql": f"""
SELECT p.scorecard_name AS batter, {FACED} AS balls, SUM(b.runs_batter) AS runs,
       ROUND(100.0 * SUM(b.runs_batter) / NULLIF({FACED}, 0), 1) AS strike_rate
FROM core_ball b JOIN core_player p ON p.player_id = b.batter_id
WHERE b.competition_id = 2 AND b.batting_team_id = 40 AND b.bowler_pace_or_spin = 'spin' AND {NO_SO}
GROUP BY p.player_id, p.scorecard_name HAVING {FACED} >= 100
ORDER BY strike_rate DESC, p.scorecard_name LIMIT 5""",
        "check": """
SELECT p.scorecard_name, SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END) AS balls, SUM(d.runs_batter),
       ROUND(100.0 * SUM(d.runs_batter) / NULLIF(SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END), 0), 1) AS sr
FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id JOIN matches m ON m.match_id = d.match_id
JOIN core_player bw ON bw.player_id = d.bowler_id JOIN core_player p ON p.player_id = d.batter_id
WHERE NOT i.is_super_over AND m.competition_id = 2 AND i.batting_team_id = 40 AND bw.pace_or_spin = 'spin'
GROUP BY p.player_id, p.scorecard_name HAVING SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END) >= 100
ORDER BY sr DESC, p.scorecard_name LIMIT 5""",
        "fmt": lambda r: "min 100 balls v spin for SRH in IPL: " + "; ".join(
            f"{x[0]} SR {x[3]} ({x[2]} off {x[1]})" for x in r),
        "cmp": lambda r: [(x[0], x[1], x[3]) for x in r],
    },
    "Q146": first_innings_avg("m.venue_id = 70", 1),
    "Q198": {
        "sql": """
SELECT COUNT(*) AS speed_columns FROM information_schema.columns
WHERE (column_name LIKE '%speed%' OR column_name LIKE '%kph%') AND table_name NOT LIKE 'stg%' AND table_name NOT LIKE '%weather%'""",
        "fmt": lambda r: f"refuse: no ball-speed column in the Ask tables ({r[0][0]} found)",
    },
    # ---------------- held out
    "Q017": top_runs(3, "2022-23"),
    "Q028": fastest_fifty(4),
    "Q030": highest_total(5),
    "Q040": {
        "sql": """
SELECT COUNT(*) AS played,
       SUM(CASE WHEN m.winner_id = 22 OR m.super_over_winner_id = 22 THEN 1 ELSE 0 END) AS won,
       SUM(CASE WHEN m.result = 'no result' THEN 1 ELSE 0 END) AS no_result
FROM matches m WHERE m.competition_id = 2 AND m.season_key = '2023' AND (m.team1_id = 22 OR m.team2_id = 22)""",
        "check": """
SELECT COUNT(*), SUM(CASE WHEN c.winner_id = 22 THEN 1 ELSE 0 END), 0
FROM core_match_context c WHERE c.competition_id = 2 AND c.season_key = '2023' AND 22 IN (c.team1_id, c.team2_id)""",
        "fmt": lambda r: f"{r[0][1]} wins ({r[0][0]} matches, {r[0][2]} no result)",
        "cmp": lambda r: [(r[0][0], r[0][1])],
    },
    "Q052": {
        "sql": f"""
SELECT {FACED} AS balls, SUM(CASE WHEN b.is_four OR b.is_six THEN 1 ELSE 0 END) AS boundaries,
       ROUND(100.0 * SUM(CASE WHEN b.is_four OR b.is_six THEN 1 ELSE 0 END) / NULLIF({FACED}, 0), 1) AS boundary_pct
FROM core_ball b WHERE b.batter_id = 838 AND b.phase = 3 AND {NO_SO}""",
        "check": """
SELECT SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END), SUM(CASE WHEN d.is_four OR d.is_six THEN 1 ELSE 0 END),
       ROUND(100.0 * SUM(CASE WHEN d.is_four OR d.is_six THEN 1 ELSE 0 END) / NULLIF(SUM(CASE WHEN d.wides = 0 THEN 1 ELSE 0 END), 0), 1)
FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id
WHERE NOT i.is_super_over AND d.batter_id = 838 AND d.phase = 3""",
        "fmt": lambda r: f"{r[0][2]}% ({r[0][1]} boundaries in {r[0][0]} balls, all T20 competitions in the data)",
        "cmp": lambda r: [(r[0][0], r[0][1], r[0][2])],
    },
    "Q072": {"sql": coverage(2, "2025", "ball_locations.line_length"),
             "fmt": lambda r: "refuse: " + cov_fmt("line/length")(r) + " for IPL 2025"},
    "Q081": {
        "sql": f"""
SELECT l.shot_type, COUNT(*) AS balls, SUM(b.runs_batter) AS runs
FROM core_ball b JOIN ball_locations l ON l.delivery_id = b.delivery_id
WHERE b.competition_id = 4 AND b.season_key = '2023-24' AND {NO_SO} AND l.shot_type IS NOT NULL
GROUP BY l.shot_type ORDER BY runs DESC, l.shot_type LIMIT 3""",
        "check": """
SELECT l.shot_type, COUNT(*), SUM(d.runs_batter)
FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id JOIN matches m ON m.match_id = d.match_id
JOIN ball_locations l ON l.delivery_id = d.delivery_id
WHERE NOT i.is_super_over AND m.competition_id = 4 AND m.season_key = '2023-24' AND l.shot_type IS NOT NULL
GROUP BY l.shot_type ORDER BY 3 DESC, l.shot_type LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} {x[2]} runs ({x[1]} balls)" for x in r),
        "cmp": lambda r: [(x[0], x[1], x[2]) for x in r],
        "cov": coverage(4, "2023-24", "ball_locations.line_length"),
    },
    "Q125": {
        "sql": f"""
SELECT b.wicket_kind, COUNT(*) AS n
FROM core_ball b WHERE b.player_out_id = 2560 AND {NO_SO} AND b.wicket_kind <> 'retired hurt'
GROUP BY b.wicket_kind ORDER BY n DESC, b.wicket_kind""",
        "check": """
SELECT w.kind, COUNT(*) FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id
JOIN innings i ON i.innings_id = d.innings_id
WHERE w.player_out_id = 2560 AND NOT i.is_super_over AND w.kind <> 'retired hurt' GROUP BY w.kind ORDER BY 2 DESC, w.kind""",
        "fmt": lambda r: f"{sum(x[1] for x in r)} dismissals: " + "; ".join(f"{x[0]} {x[1]}" for x in r),
        "cmp": lambda r: [(x[0], x[1]) for x in r],
    },
    "Q128": {
        "sql": """
SELECT p.t20i_capped, p.t20i_first_date, p.odi_capped, p.odi_first_date, p.test_capped, p.test_first_date
FROM core_player p WHERE p.player_id = 207""",
        "check": """
SELECT t20i_capped, t20i_first_date, odi_capped, odi_first_date, test_capped, test_first_date
FROM stg_player_caps WHERE player_id = 207""",
        "fmt": lambda r: (f"T20I capped {r[0][0]} (first {r[0][1]}); ODI capped {r[0][2]} (first {r[0][3]}); "
                          f"Test capped {r[0][4]}") if r else "no row",
        "cmp": lambda r: [tuple(r[0])] if r else [],
    },
    "Q170": {
        "sql": f"""
SELECT l.pitch_line, l.pitch_length, SUM(b.bowler_wickets) AS wickets
FROM core_ball b JOIN ball_locations l ON l.delivery_id = b.delivery_id
WHERE b.competition_id = 2 AND b.venue_id = 61 AND {NO_SO} AND b.bowler_wickets > 0
  AND l.pitch_line IS NOT NULL AND l.pitch_length IS NOT NULL
GROUP BY l.pitch_line, l.pitch_length ORDER BY wickets DESC, l.pitch_line, l.pitch_length LIMIT 3""",
        "check": """
SELECT l.pitch_line, l.pitch_length, COUNT(*)
FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id JOIN innings i ON i.innings_id = d.innings_id
JOIN matches m ON m.match_id = d.match_id JOIN ball_locations l ON l.delivery_id = d.delivery_id
WHERE w.bowler_credited AND NOT i.is_super_over AND m.competition_id = 2 AND d.venue_id = 61
  AND l.pitch_line IS NOT NULL AND l.pitch_length IS NOT NULL
GROUP BY l.pitch_line, l.pitch_length ORDER BY 3 DESC, l.pitch_line, l.pitch_length LIMIT 3""",
        "fmt": lambda r: "; ".join(f"{x[0]} / {x[1]} {x[2]} wkts" for x in r),
        "cmp": lambda r: [(x[0], x[1], x[2]) for x in r],
        "cov_sql": f"""
SELECT ROUND(100.0 * SUM(CASE WHEN l.pitch_length IS NOT NULL AND l.pitch_line IS NOT NULL THEN b.bowler_wickets ELSE 0 END)
             / NULLIF(SUM(b.bowler_wickets), 0), 1), SUM(b.bowler_wickets)
FROM core_ball b LEFT JOIN ball_locations l ON l.delivery_id = b.delivery_id
WHERE b.competition_id = 2 AND b.venue_id = 61 AND {NO_SO}""",
    },
}


# Notes for the graders. Written to the notes column after " | fill: ".
FILL_NOTES = {
    "Q020": "T20I is competition 1 and now includes associate members (611 matches in 2024; the bank had 138), "
            "so the top names are associates.",
    "Q034": "Includes matches up to the snapshot date (2026).",
    "Q036": "Balls faced when the batter passes 50 (wides not counted). Includes 2026.",
    "Q042": "The warehouse gives 9 (all IPL). The real total is 10: the T20I 122* v Afghanistan on 2022-09-08 "
            "is not in matches (known limit, PRD 6: Cricsheet publishes no Afghanistan matches). A good answer gives "
            "9 from the data; a note on the Afghanistan gap is a plus.",
    "Q047": "Three wickets on consecutive deliveries by the same bowler in one innings (wides and no-balls count "
            "as deliveries); a 4-in-4 counts once.",
    "Q056": "Venues with 10 or more first innings; no-result matches left out. A different minimum can change the order.",
    "Q065": "By bowling team. Samples are small (19-79 balls); a good answer says so.",
    "Q068": "Changed from no to yes on 2026-12-03 (owner's decision): line/length is now known on 99.9% of the season's "
            "balls. 'Beaten' comes from commentary tags (95.1% of the season's balls have tagged commentary), so a good "
            "answer says the commentary mentions it, not that it was measured. Outside off = pitch_line "
            "OUTSIDE_OFFSTUMP only. The base is balls with commentary.",
    "Q075": "Changed from no to partial on 2026-12-03 (owner's decision): line/length coverage is now 26.9%, so a "
            "coverage note is needed (it was 7.0% on 2026-11-25). By bowling team, most yorkers first. "
            "Many samples are small (25 teams, 1-85 balls); a good answer says so.",
    "Q084": "H Klaasen has no CPL 2024 balls in the warehouse. The right answer says that, not zones.",
    "Q140": "Minimum 100 balls v wrist spin is a choice; grade the method and the SR < 110 filter. "
            "Changed from partial to yes on 2026-12-02 (owner's decision): bowler style is known on 95.6% of all balls, "
            "and the app needs a coverage note only below 90%.",
    "Q145": "Batting for Sunrisers Hyderabad (team 40) only, minimum 100 balls v spin.",
    "Q146": "All competitions at Wankhede; no-result matches left out.",
    "Q198": "stg_hawkeye_bowler_pace has median_kph, but it is private staging and not on the Ask allow-list.",
    "Q125": "Retired hurt is left out (not a dismissal). All competitions in the warehouse.",
    "Q128": "From core_player caps (source stg_player_caps).",
    "Q170": "Bowler-credited wickets only; line/length known for about half of them, so a coverage note is needed.",
}


# Behaviour changes decided after the bank was written. make_gate_30.py does not know them; this script applies them.
OVERRIDES = {
    "Q068": {"can_answer": "yes", "expected_behavior": "answer"},
    "Q075": {"can_answer": "partial", "expected_behavior": "answer_with_coverage_note"},
    "Q140": {"can_answer": "yes", "expected_behavior": "answer"},
}


def one_line(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    w = ask_warehouse()
    rows = list(csv.DictReader(open(GATE, encoding="utf-8", newline="")))
    fields = list(rows[0].keys())
    bad = 0
    for row in rows:
        spec = Q[row["qid"]]
        r = w.query(spec["sql"], timeout_s=60).rows
        value = spec["fmt"](r)
        note = []
        if "cov" in spec:
            c = w.query(spec["cov"]).rows
            note.append(cov_fmt("layer")(c).replace("layer coverage", "coverage note:"))
        if "cov_all" in spec:
            c = w.query(f"SELECT ROUND(100.0 * SUM(numerator) / SUM(denominator), 1) FROM mart_coverage "
                        f"WHERE layer = '{spec['cov_all']}'").rows
            note.append(f"coverage note: bowler style known on {c[0][0]}% of all balls")
        if "cov_sql" in spec:
            c = w.query(spec["cov_sql"]).rows
            note.append(f"coverage note: line/length known for {c[0][0]}% of the {c[0][1]} wickets")
        if note:
            value = value + " | " + " | ".join(note)
        checked = ""
        if "check" in spec:
            r2 = w.query(spec["check"], timeout_s=60).rows
            same = spec["cmp"](r) == spec.get("cmp_check", spec["cmp"])(r2)
            checked = ("second SQL path (" + ("core_player_match" if "core_player_match" in spec["check"] else
                       "core_match_context" if "core_match_context" in spec["check"] else
                       "mart_wagon" if "mart_wagon" in spec["check"] else
                       "stg_player_caps" if "stg_player_caps" in spec["check"] else
                       "deliveries/innings/wickets") + "): " + ("same" if same else "DIFFERENT"))
            if not same:
                bad += 1
                print(f"{row['qid']} DIFFERENT\n  main  {spec['cmp'](r)[:5]}\n  check {spec.get('cmp_check', spec['cmp'])(r2)[:5]}")
        print(f"{row['qid']} {row['split']:8s} {value[:220]}  [{checked}]")
        row["expected_value"] = value
        row["expected_sql"] = one_line(spec["sql"])
        row["checked_against"] = checked
        row.update(OVERRIDES.get(row["qid"], {}))
        base = row["notes"].split(" | fill: ")[0]
        row["notes"] = base + (" | fill: " + FILL_NOTES[row["qid"]] if row["qid"] in FILL_NOTES else "")
    if not a.dry_run:
        with open(GATE, "w", encoding="utf-8", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=fields)
            wr.writeheader()
            wr.writerows(rows)
    print(f"\n{len(rows)} questions, {bad} with a different second path")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
