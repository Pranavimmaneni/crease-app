"""Build the views from db/views.sql on the Parquet files with DuckDB and check the test fixtures.

No Postgres needed. Run from the repo root:
    api/.venv/Scripts/python.exe db/verify_duckdb.py

DuckDB has no materialized views, so each one is built as a table. Index, GRANT and ANALYZE
statements are Postgres-only and are skipped.
"""
import os
import re
import sys
from pathlib import Path

import duckdb

from fixtures import run_all

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("CRICKET_DATA_DIR", ROOT.parent / "crease-data" / "master"))
if not DATA.is_absolute():
    DATA = ROOT / DATA
TABLES = ["competitions", "teams", "venues", "venue_aliases", "bowling_styles", "players", "matches",
          "match_players", "innings", "deliveries", "wickets", "ball_locations", "commentary"]
SKIP = ("CREATE UNIQUE INDEX", "CREATE INDEX", "GRANT", "ANALYZE")


def statements(sql_text):
    """Split a SQL file on semicolons, after removing -- comments."""
    no_comments = re.sub(r"--[^\n]*", "", sql_text)
    return [s.strip() for s in no_comments.split(";") if s.strip()]


def main():
    con = duckdb.connect()
    for table in TABLES:
        con.execute(f"CREATE TABLE {table} AS SELECT * FROM read_parquet('{(DATA / 'parquet' / table).as_posix()}.parquet')")

    # The table comes from schema_additions.sql. views.sql seeds its rows.
    con.execute("CREATE TABLE bowling_groups (style_id SMALLINT PRIMARY KEY, bowling_group TEXT NOT NULL)")

    for stmt in statements((ROOT / "db" / "views.sql").read_text(encoding="utf-8")):
        if stmt.startswith(SKIP):
            continue
        stmt = stmt.replace("DROP MATERIALIZED VIEW", "DROP TABLE").replace("CREATE MATERIALIZED VIEW", "CREATE TABLE")
        con.execute(stmt)

    print("Bowling-group map (28 styles -> 6 groups, plus Unknown for players with no style)")
    print(con.sql("""
        SELECT COALESCE(g.bowling_group, 'Unknown') AS bowling_group,
               COUNT(DISTINCT s.style_id)           AS styles,
               COUNT(DISTINCT p.player_id)          AS bowlers,
               COUNT(*)                             AS balls_bowled
        FROM deliveries d
        JOIN players p ON p.player_id = d.bowler_id
        LEFT JOIN bowling_styles s ON s.style_id = p.style_id
        LEFT JOIN bowling_groups g ON g.style_id = s.style_id
        GROUP BY 1 ORDER BY balls_bowled DESC
    """).fetchdf().to_string(index=False))
    print()

    print("View row counts")
    for view in ["mv_batter_phase", "mv_bowler_phase", "mv_pitch_map", "mv_batter_venue", "mv_venue_season",
                 "mv_innings_totals"]:
        print(f"  {view:<18} {con.execute(f'SELECT COUNT(*) FROM {view}').fetchone()[0]:>9,}")
    print()

    lines, failures = run_all(lambda sql: con.execute(sql).fetchone())
    print("\n".join(lines))
    print(f"\n{'All checks pass.' if failures == 0 else f'{failures} check(s) FAILED.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
