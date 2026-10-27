"""sqlcheck rules (docs/PRD.md, Ask step 5). No database needed."""
import pytest

from app.ask.sqlcheck import check

GOOD = [
    "SELECT SUM(runs) FROM mv_batter_phase WHERE batter_id = 669",
    """WITH s AS (SELECT batter_id, SUM(runs) AS r, SUM(balls_faced) AS b FROM mv_batter_phase GROUP BY batter_id)
       SELECT p.full_name, ROUND(r * 100.0 / NULLIF(b, 0), 1) AS sr FROM s JOIN players p ON p.player_id = s.batter_id
       WHERE b >= 100 ORDER BY sr DESC LIMIT 10""",
    "SELECT COUNT(*) FILTER (WHERE d.wides = 0) FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id",
    "SELECT name FROM venues UNION SELECT name FROM teams",
    "SELECT EXTRACT(year FROM match_date) AS y, COUNT(*) FROM matches GROUP BY 1",
    "SELECT full_name, RANK() OVER (ORDER BY player_id) FROM players",
    "SELECT CASE WHEN phase = 3 THEN 'death' ELSE 'other' END, COALESCE(SUM(runs_batter), 0) FROM deliveries GROUP BY 1",
    """SELECT full_name FROM players WHERE player_id = 1 AND style_id <> 2 OR NOT batting_hand = 'L'
       AND player_id IN (1, 2) AND player_id BETWEEN 1 AND 9 AND style_id IS NULL AND full_name LIKE 'V%'
       AND full_name ILIKE 'v%' AND (player_id + 1) * 2 > 0 AND full_name || 'x' <> 'y'
       AND EXISTS (SELECT 1 FROM match_players mp WHERE mp.player_id = players.player_id)""",
]


@pytest.mark.parametrize("sql", GOOD)
def test_good_sql_passes(sql):
    result = check(sql)
    assert result.ok, result.reason


@pytest.mark.parametrize("sql, reason", [
    ("DELETE FROM players", "only SELECT"),
    ("UPDATE players SET full_name = 'x'", "only SELECT"),
    ("INSERT INTO users (email, password_hash) VALUES ('a', 'b')", "only SELECT"),
    ("DROP TABLE deliveries", "only SELECT"),
    ("SELECT 1; DROP TABLE players", "one statement"),
    ("SELECT * INTO copy_of_players FROM players", "INTO"),
    ("SELECT * FROM players FOR UPDATE", "LOCK"),
    ("SELECT * FROM pg_catalog.pg_tables", "schema prefix"),
    ("SELECT * FROM information_schema.tables", "schema prefix"),
    ("SELECT * FROM pg_tables", "not allowed"),
    ("SELECT * FROM users", "table 'users'"),
    ("SELECT * FROM query_log", "table 'query_log'"),
    ("SELECT pg_sleep(10)", "pg_sleep"),
    ("SELECT current_setting('statement_timeout')", "current_setting"),
    ("SELECT * FROM generate_series(1, 10)", "not allowed"),
    ("COPY players TO STDOUT", "only SELECT"),
    ("SET statement_timeout = 0", "only SELECT"),
    ("WITH x AS (DELETE FROM players RETURNING *) SELECT * FROM x", "DELETE"),
    ("", "empty"),
    ("SELEKT nonsense FROM", ""),
])
def test_bad_sql_is_refused(sql, reason):
    result = check(sql)
    assert not result.ok
    assert reason.lower() in result.reason.lower()


def test_limit_is_added():
    assert check("SELECT full_name FROM players").sql.endswith("LIMIT 200")


def test_big_limit_is_cut_to_200():
    assert check("SELECT full_name FROM players LIMIT 5000").sql.endswith("LIMIT 200")


def test_small_limit_is_kept():
    assert check("SELECT full_name FROM players LIMIT 5").sql.endswith("LIMIT 5")
