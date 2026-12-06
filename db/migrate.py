"""Apply db/phase3_app.sql and db/phase3_invites.sql to the app database as the owner (DATABASE_URL_ADMIN in .env).

    python db/migrate.py             # dry run: says what is there now and what the file adds
    python db/migrate.py --execute   # runs the files in one transaction (all or nothing)

The files only add tables, columns, grants and wider checks. It deletes no rows. The URL is never printed.
"""
import argparse
import sys
from pathlib import Path

import psycopg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
FILES = [ROOT / "db" / "phase3_app.sql", ROOT / "db" / "phase3_invites.sql"]
TABLES = ["app_agent_runs", "app_eval_results", "app_settings", "auction_pools", "auction_team_plans", "auction_runs",
          "invite_codes"]


def state(conn) -> dict:
    out = {t: conn.execute("SELECT to_regclass(%s) IS NOT NULL", (t,)).fetchone()[0] for t in TABLES}
    out["users.role allows analyst"] = bool(conn.execute(
        "SELECT pg_get_constraintdef(oid) LIKE '%analyst%' FROM pg_constraint WHERE conname = 'users_role_check'"
    ).fetchone()[0])
    out["guests may use the model"] = conn.execute(
        "SELECT NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'query_log_check')").fetchone()[0]
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--execute", action="store_true", help="run the migration (default: dry run)")
    args = parser.parse_args()
    url = {**dotenv_values(ROOT / ".env")}.get("DATABASE_URL_ADMIN") or ""
    if not url:
        sys.exit("DATABASE_URL_ADMIN is not set in .env (Neon owner role).")
    with psycopg.connect(url) as conn:
        before = state(conn)
        for k, v in before.items():
            print(f"  {k}: {'yes' if v else 'no'}")
        if not args.execute:
            print("Dry run. Add --execute to apply", " and ".join(f"db/{f.name}" for f in FILES) + ".")
            return
        with conn.transaction(), conn.cursor() as cur:
            for f in FILES:
                cur.execute(f.read_text(encoding="utf-8"))
        after = state(conn)
        print("Applied. Now:", ", ".join(k for k, v in after.items() if v))


if __name__ == "__main__":
    main()
