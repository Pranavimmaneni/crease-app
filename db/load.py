"""Load Crease into PostgreSQL without psql (CLAUDE.md, "How to work").

Runs the steps in this order, as the owner role in DATABASE_URL_ADMIN (from .env):
  schema     db/schema.sql
  additions  db/schema_additions.sql
  roles      db/roles.sql, then sets the passwords of crease_api and crease_ask
  data       COPY of the 13 CSV files listed in db/load.sql, then ANALYZE
  views      db/views.sql
  seed       db/seed_aliases.sql (player nicknames)
  checks     db/checks.sql (13 checks + a pipeline_runs row)
  report     test fixtures, view consistency checks and database size

Run from the repo root:
  api/.venv/Scripts/python.exe db/load.py              all steps
  api/.venv/Scripts/python.exe db/load.py views checks report   only these steps

Passwords: if DATABASE_URL_APP or DATABASE_URL_ASK in .env still says PASSWORD, the roles step makes a
strong random password and writes the full URL into .env. The password is never printed.
Neon rejects weak passwords. Add --new-passwords to the roles step to replace both with random ones.
"""
import argparse
import re
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
from dotenv import dotenv_values
from psycopg import sql

from fixtures import run_all

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "db"
STEPS = ["schema", "additions", "roles", "data", "views", "seed", "checks", "report"]
LOGIN_ROLES = {"DATABASE_URL_APP": "crease_api", "DATABASE_URL_ASK": "crease_ask"}


def run_sql_file(conn, name):
    """Run one SQL file in one transaction. Returns the rows of the last result that has rows."""
    started = time.time()
    last_rows = None
    with conn.transaction(), conn.cursor() as cur:
        cur.execute((DB / name).read_text(encoding="utf-8"))
        while True:
            if cur.description:
                last_rows = cur.fetchall()
            if not cur.nextset():
                break
    print(f"  {name} done in {time.time() - started:.1f} s")
    return last_rows


def table_exists(conn, table):
    return conn.execute("SELECT to_regclass(%s) IS NOT NULL", (table,)).fetchone()[0]


def step_schema(conn, env):
    if table_exists(conn, "deliveries"):
        sys.exit("The schema already exists. Nothing was changed. Run the later steps only, "
                 "for example: db/load.py views checks report")
    run_sql_file(conn, "schema.sql")


def step_additions(conn, env):
    if table_exists(conn, "bowling_groups"):
        sys.exit("The schema additions already exist. Nothing was changed.")
    run_sql_file(conn, "schema_additions.sql")


def login_url(admin_url, role, password):
    parts = urlsplit(admin_url)
    host = parts.netloc.split("@", 1)[1]
    return urlunsplit(parts._replace(netloc=f"{role}:{quote(password, safe='')}@{host}"))


def step_roles(conn, env):
    run_sql_file(conn, "roles.sql")
    env_text = env["_file"].read_text(encoding="utf-8")
    for key, role in LOGIN_ROLES.items():
        current = env.get(key) or ""
        parts = urlsplit(current)
        keep = current and parts.username == role and parts.password and parts.password != "PASSWORD"
        if keep and not env["_new_passwords"]:
            password = parts.password
            print(f"  {role}: password taken from {key} in .env")
        else:
            password = secrets.token_urlsafe(32)
            new_url = login_url(env["DATABASE_URL_ADMIN"], role, password)
            line = f"{key}={new_url}"
            if re.search(rf"^{key}=.*$", env_text, flags=re.M):
                env_text = re.sub(rf"^{key}=.*$", lambda _: line, env_text, flags=re.M)
            else:
                env_text += f"\n{line}\n"
            print(f"  {role}: new random password, full URL written to {key} in .env")
        try:
            conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
        except psycopg.Error as error:
            sys.exit(f"Could not set the {role} password: {error}\n"
                     "Neon rejects weak passwords. Run again with: db/load.py roles --new-passwords")
    env["_file"].write_text(env_text, encoding="utf-8")


def copy_jobs():
    """Read the table order and CSV paths from db/load.sql, so both loaders use the same list."""
    pattern = re.compile(r"^\\copy (\w+) FROM '([^']+)'", flags=re.M)
    return [(table, (ROOT / path).resolve()) for table, path in pattern.findall((DB / "load.sql").read_text())]


def step_data(conn, env):
    if conn.execute("SELECT EXISTS (SELECT 1 FROM deliveries)").fetchone()[0]:
        sys.exit("deliveries already has rows. Nothing was loaded again.")
    jobs = copy_jobs()
    missing = [str(path) for _, path in jobs if not path.exists()]
    if missing:
        sys.exit("Missing CSV files:\n  " + "\n  ".join(missing))
    with conn.transaction(), conn.cursor() as cur:
        for table, path in jobs:
            started = time.time()
            with cur.copy(f"COPY {table} FROM STDIN WITH (FORMAT csv, HEADER true)") as copy, open(path, "rb") as f:
                while chunk := f.read(1 << 20):
                    copy.write(chunk)
            print(f"  {table:<15} {cur.rowcount:>10,} rows  {time.time() - started:6.1f} s")
    conn.execute("ANALYZE")
    print("  ANALYZE done")


def step_views(conn, env):
    run_sql_file(conn, "views.sql")


def step_seed(conn, env):
    run_sql_file(conn, "seed_aliases.sql")


def step_checks(conn, env):
    rows = run_sql_file(conn, "checks.sql")
    for check_no, name, result, detail in rows:
        print(f"  {check_no:>2}. {result}  {name}{f'  ({detail})' if detail else ''}")
    passed = sum(row[2] == "PASS" for row in rows)
    print(f"  {passed} of {len(rows)} checks pass. A pipeline_runs row was added.")


def step_report(conn, env):
    lines, failures = run_all(lambda q: conn.execute(q).fetchone())
    print("\n".join("  " + line for line in lines))
    size = conn.execute("SELECT pg_size_pretty(pg_database_size(current_database()))").fetchone()[0]
    print(f"\n  Database size: {size}")
    biggest = conn.execute("""
        SELECT c.relname, pg_size_pretty(pg_total_relation_size(c.oid))
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'm')
        ORDER BY pg_total_relation_size(c.oid) DESC LIMIT 8""").fetchall()
    for name, pretty in biggest:
        print(f"    {name:<18} {pretty}")
    failures += check_login_roles(dotenv_values(env["_file"]))
    if failures:
        sys.exit(f"{failures} check(s) failed.")


# (env key, what we try, SQL, should it work?)
ROLE_CHECKS = [
    ("DATABASE_URL_ASK", "crease_ask reads mv_batter_phase", "SELECT count(*) FROM mv_batter_phase", True),
    ("DATABASE_URL_ASK", "crease_ask reads users", "SELECT count(*) FROM users", False),
    ("DATABASE_URL_ASK", "crease_ask deletes a ball", "DELETE FROM deliveries WHERE delivery_id = -1", False),
    ("DATABASE_URL_ASK", "crease_ask runs pg_sleep(6) (5 s limit)", "SELECT pg_sleep(6)", False),
    ("DATABASE_URL_APP", "crease_api reads sessions", "SELECT count(*) FROM sessions", True),
    ("DATABASE_URL_APP", "crease_api deletes a ball", "DELETE FROM deliveries WHERE delivery_id = -1", False),
]


def check_login_roles(env):
    """Connect as each login role and check what it may and may not do. Returns the number of failures."""
    print("\n  Login roles")
    failures = 0
    for key, label, query, should_work in ROLE_CHECKS:
        try:
            with psycopg.connect(env[key], autocommit=True, connect_timeout=30) as c:
                c.execute(query)
            worked = True
        except psycopg.Error:
            worked = False
        ok = worked == should_work
        failures += not ok
        print(f"    {'PASS' if ok else 'FAIL'}  {label}: {'allowed' if worked else 'blocked'}")
    return failures


def main():
    parser = argparse.ArgumentParser(description="Load Crease into PostgreSQL.")
    parser.add_argument("steps", nargs="*", choices=STEPS, help="steps to run (default: all, in order)")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env", help="default: .env in the repo root")
    parser.add_argument("--new-passwords", action="store_true",
                        help="roles step: make new random passwords for crease_api and crease_ask and write them to .env")
    args = parser.parse_args()
    steps = [s for s in STEPS if s in (args.steps or STEPS)]

    env = dict(dotenv_values(args.env_file), _file=args.env_file, _new_passwords=args.new_passwords)
    url = env.get("DATABASE_URL_ADMIN") or ""
    if not url or "OWNER:PASSWORD" in url:
        sys.exit("Fill in DATABASE_URL_ADMIN in .env first (Neon owner role, direct host).")
    if "-pooler" in url:
        sys.exit("DATABASE_URL_ADMIN uses the -pooler host. Use the direct host.")

    # Autocommit: each SQL file and the COPY run in their own explicit transaction.
    with psycopg.connect(url, autocommit=True) as conn:
        print(f"Connected to {conn.info.host} / {conn.info.dbname} as {conn.info.user}")
        for step in steps:
            print(f"\n== {step}")
            globals()[f"step_{step}"](conn, env)
    print("\nDone.")


if __name__ == "__main__":
    main()
