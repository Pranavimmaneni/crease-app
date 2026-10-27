"""Example questions with SQL for the prompt (few-shot). Pick the 3 to 5 closest to a question.

Seed examples live here. Examples an admin approves later (nl_sql_examples, M5) are added to them.
Keep these different from eval/ask_questions.csv, so the eval measures the model, not copying.
"""
import re

from psycopg import Connection

SEED = [
    {
        "question": "What is Jos Buttler's strike rate in the powerplay?",
        "sql_text": "SELECT p.full_name, SUM(m.runs) AS runs, SUM(m.balls_faced) AS balls, "
                    "ROUND(SUM(m.runs) * 100.0 / NULLIF(SUM(m.balls_faced), 0), 1) AS strike_rate "
                    "FROM mv_batter_phase m JOIN players p ON p.player_id = m.batter_id "
                    "WHERE m.batter_id = 2772 AND m.phase = 1 GROUP BY p.full_name",
    },
    {
        "question": "Which bowlers took the most wickets in the BBL 2022 season?",
        "sql_text": "SELECT p.full_name, SUM(m.wickets) AS wickets, SUM(m.legal_balls) AS balls, "
                    "ROUND(SUM(m.runs_conceded) * 6.0 / NULLIF(SUM(m.legal_balls), 0), 2) AS economy "
                    "FROM mv_bowler_phase m JOIN players p ON p.player_id = m.bowler_id "
                    "WHERE m.competition_id = 4 AND m.season = 2022 GROUP BY p.full_name "
                    "ORDER BY wickets DESC LIMIT 20",
    },
    {
        "question": "How many runs did Shubman Gill score in IPL 2023?",
        "sql_text": "SELECT p.full_name, SUM(m.runs) AS runs, SUM(m.balls_faced) AS balls, SUM(m.outs) AS outs "
                    "FROM mv_batter_phase m JOIN players p ON p.player_id = m.batter_id "
                    "WHERE m.batter_id = 3274 AND m.competition_id = 2 AND m.season = 2023 GROUP BY p.full_name",
    },
    {
        "question": "What is the highest team total in the CPL?",
        "sql_text": "SELECT t.name AS team, x.runs, x.wickets, m.match_date, v.name AS venue "
                    "FROM mv_innings_totals x JOIN teams t ON t.team_id = x.batting_team_id "
                    "JOIN matches m ON m.match_id = x.match_id JOIN venues v ON v.venue_id = x.venue_id "
                    "WHERE x.competition_id = 5 ORDER BY x.runs DESC LIMIT 20",
    },
    {
        "question": "What is the average powerplay score batting first at the MCG?",
        "sql_text": "SELECT ROUND(AVG(runs_p1), 1) AS average_powerplay_runs, COUNT(*) AS innings "
                    "FROM mv_innings_totals WHERE venue_id = 17 AND innings_no = 1 AND NOT rain_method",
    },
    {
        "question": "How many dot balls has Rashid Khan bowled in the middle overs?",
        "sql_text": "SELECT p.full_name, SUM(m.dots) AS dot_balls, SUM(m.legal_balls) AS balls, "
                    "ROUND(SUM(m.dots) * 100.0 / NULLIF(SUM(m.legal_balls), 0), 1) AS dot_percent "
                    "FROM mv_bowler_phase m JOIN players p ON p.player_id = m.bowler_id "
                    "WHERE m.bowler_id = 1677 AND m.phase = 2 GROUP BY p.full_name",
    },
    {
        "question": "Who has been caught the most times off Yuzvendra Chahal's bowling?",
        "sql_text": "SELECT p.full_name AS batter, COUNT(*) AS times_caught "
                    "FROM wickets w JOIN deliveries d ON d.delivery_id = w.delivery_id "
                    "JOIN innings i ON i.innings_id = d.innings_id JOIN players p ON p.player_id = w.player_out_id "
                    "WHERE d.bowler_id = 1554 AND w.kind IN ('caught', 'caught and bowled') AND NOT i.is_super_over "
                    "GROUP BY p.full_name ORDER BY times_caught DESC LIMIT 20",
    },
    {
        "question": "Which team won the most toss-and-chose-to-field matches in the T20 Blast?",
        "sql_text": "SELECT t.name AS team, COUNT(*) AS matches "
                    "FROM matches m JOIN teams t ON t.team_id = m.toss_winner_id "
                    "WHERE m.competition_id = 6 AND m.toss_decision = 'field' AND m.winner_id = m.toss_winner_id "
                    "GROUP BY t.name ORDER BY matches DESC LIMIT 20",
    },
    {
        "question": "How does Andre Russell bowl to left-handers?",
        "sql_text": "SELECT p.full_name, SUM(m.legal_balls) AS balls, SUM(m.wickets) AS wickets, "
                    "ROUND(SUM(m.runs_conceded) * 6.0 / NULLIF(SUM(m.legal_balls), 0), 2) AS economy "
                    "FROM mv_bowler_phase m JOIN players p ON p.player_id = m.bowler_id "
                    "WHERE m.bowler_id = 3410 AND m.batter_hand = 'L' GROUP BY p.full_name",
    },
    {
        "question": "Which batter hits a four most often per ball at the death in the BBL?",
        "sql_text": "SELECT p.full_name, SUM(m.fours) AS fours, SUM(m.balls_faced) AS balls, "
                    "ROUND(SUM(m.fours) * 100.0 / NULLIF(SUM(m.balls_faced), 0), 1) AS fours_per_100_balls, "
                    "ROUND(SUM(m.balls_faced) * 1.0 / NULLIF(SUM(m.fours), 0), 1) AS balls_per_four "
                    "FROM mv_batter_phase m JOIN players p ON p.player_id = m.batter_id "
                    "WHERE m.competition_id = 4 AND m.phase = 3 GROUP BY p.player_id, p.full_name "
                    "HAVING SUM(m.balls_faced) >= 100 ORDER BY fours_per_100_balls DESC LIMIT 20",
    },
    {
        "question": "What is the economy of yorkers in the IPL?",
        "sql_text": "SELECT SUM(legal_balls) AS balls, ROUND(SUM(runs_conceded) * 6.0 / NULLIF(SUM(legal_balls), 0), 2) "
                    "AS economy FROM mv_pitch_map WHERE pitch_length = 'YORKER' AND competition_id = 2",
    },
]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2}


def pick(conn: Connection | None, question: str, k: int = 4) -> list[dict]:
    """The k examples that share the most words with the question. Approved DB examples count too."""
    bank = list(SEED)
    if conn is not None:
        bank += conn.execute(
            "SELECT question, sql_text FROM nl_sql_examples WHERE is_active ORDER BY approved_at DESC LIMIT 200"
        ).fetchall()
    words = _words(question)
    scored = sorted(bank, key=lambda e: -len(words & _words(e["question"])))
    return scored[:k]
