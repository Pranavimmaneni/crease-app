"""Plan v3 W-12 (decision D9): Neon branch `crease-v2` for the app, and no ESPN text in Postgres.

    python db/w12_neon.py migrate            # dry run: what the branch has now, what the 2 Phase 3 files add
    python db/w12_neon.py migrate --execute  # crease-v2: phase3_app.sql + phase3_invites.sql, one transaction
    python db/w12_neon.py drop               # dry run: is `commentary` on crease-v2, and how many rows
    python db/w12_neon.py drop --execute     # crease-v2: DROP TABLE commentary (no CASCADE)
    python db/w12_neon.py revoke             # dry run: can ask_reader / crease_app read `commentary` on main
    python db/w12_neon.py revoke --execute   # main: REVOKE ALL ON commentary FROM ask_reader, crease_app

Every --execute is a PROD step: run it only after Pranav's yes for that step.
URLs come from .env and are never printed:
  DATABASE_URL_ADMIN_V2  owner role on crease-v2 (migrate, drop)
  DATABASE_URL_ADMIN     owner role on main (revoke)
  DATABASE_URL_APP       the app login; Pranav pointed it at crease-v2, so it marks which host is the branch.
Target check before any connection: migrate and drop run only on the host of DATABASE_URL_APP and never on the host
of DATABASE_URL_ADMIN; revoke runs only on the host of DATABASE_URL_ADMIN and never on the host of DATABASE_URL_APP.
"""
import argparse
import sys
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parent))
import migrate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
READERS = ("ask_reader", "crease_app")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def target(env: dict, step: str) -> str:
    """The URL for the step, after the host check. Exits with a message (never the URL) when the check fails."""
    key = "DATABASE_URL_ADMIN" if step == "revoke" else "DATABASE_URL_ADMIN_V2"
    url, app, main = env.get(key) or "", env.get("DATABASE_URL_APP") or "", env.get("DATABASE_URL_ADMIN") or ""
    if not url:
        sys.exit(f"{key} is not set in .env.")
    if not app or not main:
        sys.exit("DATABASE_URL_APP (crease-v2) and DATABASE_URL_ADMIN (main) must both be set for the target check.")
    if _host(app) == _host(main):
        sys.exit("DATABASE_URL_APP and DATABASE_URL_ADMIN have the same host: cannot tell crease-v2 from main. Stop.")
    if step == "revoke":
        ok = _host(url) != _host(app)
        where = "main (not the crease-v2 host of DATABASE_URL_APP)"
    else:
        ok = _host(url) == _host(app) and _host(url) != _host(main)
        where = "crease-v2 (the host of DATABASE_URL_APP, not the main host of DATABASE_URL_ADMIN)"
    if not ok:
        sys.exit(f"Target check failed: {key} must point to {where}. Nothing was run.")
    print(f"Target check passed: {key} points to {where}.")
    return url


def _exists(conn, table: str) -> bool:
    return conn.execute("SELECT to_regclass(%s) IS NOT NULL", (table,)).fetchone()[0]


def step_migrate(conn, execute: bool) -> None:
    for k, v in migrate.state(conn).items():
        print(f"  {k}: {'yes' if v else 'no'}")
    if not execute:
        print("Dry run. Add --execute to apply", " and ".join(f"db/{f.name}" for f in migrate.FILES), "on crease-v2.")
        return
    with conn.transaction(), conn.cursor() as cur:
        for f in migrate.FILES:
            cur.execute(f.read_text(encoding="utf-8"))
    print("Applied. Now:", ", ".join(k for k, v in migrate.state(conn).items() if v))


def step_drop(conn, execute: bool) -> None:
    if not _exists(conn, "commentary"):
        print("  commentary: not there (nothing to drop)")
        return
    n = conn.execute("SELECT COUNT(*) FROM commentary").fetchone()[0]
    deps = conn.execute(
        "SELECT COUNT(*) FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid "
        "WHERE d.refobjid = 'commentary'::regclass AND r.ev_class <> 'commentary'::regclass").fetchone()[0]
    print(f"  commentary: {n:,} rows; views that use it: {deps}")
    if not execute:
        print("Dry run. Add --execute to DROP TABLE commentary on crease-v2 (no CASCADE: a view that uses it stops it).")
        return
    with conn.transaction():
        conn.execute("DROP TABLE commentary")
    print("Dropped. commentary on crease-v2:", "still there" if _exists(conn, "commentary") else "gone")


def _can_read(conn) -> dict:
    out = {}
    for role in READERS:
        known = conn.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)", (role,)).fetchone()[0]
        out[role] = known and conn.execute("SELECT has_table_privilege(%s, 'commentary', 'SELECT')", (role,)).fetchone()[0]
    return out


def step_revoke(conn, execute: bool) -> None:
    if not _exists(conn, "commentary"):
        print("  commentary: not there on main (nothing to revoke)")
        return
    for role, ok in _can_read(conn).items():
        print(f"  {role} can SELECT commentary: {'yes' if ok else 'no'}")
    if not execute:
        print("Dry run. Add --execute to REVOKE ALL ON commentary FROM", ", ".join(READERS), "on main. No row changes.")
        return
    roles = [r for r in READERS if conn.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)",
                                                (r,)).fetchone()[0]]
    with conn.transaction():
        conn.execute(f"REVOKE ALL ON commentary FROM {', '.join(roles)}")
    for role, ok in _can_read(conn).items():
        print(f"  after: {role} can SELECT commentary: {'yes' if ok else 'no'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=["migrate", "drop", "revoke"])
    parser.add_argument("--execute", action="store_true", help="make the change (default: dry run, reads only)")
    args = parser.parse_args()
    url = target({**dotenv_values(ROOT / ".env")}, args.step)
    with psycopg.connect(url) as conn:
        {"migrate": step_migrate, "drop": step_drop, "revoke": step_revoke}[args.step](conn, args.execute)


if __name__ == "__main__":
    main()
