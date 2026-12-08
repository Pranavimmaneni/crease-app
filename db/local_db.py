"""Make a local copy of the app database for tests and for clicking through the app. It never touches Neon.

    docker run -d --name crease-local-pg -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=crease \
        -p 127.0.0.1:5418:5432 postgres:18-alpine
    api/.venv/Scripts/python.exe db/local_db.py

Loads the Phase 1 data that the live pages use (27 Oct 2026 backup), the Phase 1 schema and the Phase 3 app
tables, then adds one local test account for each role. The address is fixed to this PC and .env is not read.
"""
import re
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "db"), str(ROOT / "api")]

URL = "postgresql://postgres@127.0.0.1:5418/crease"
CSV = Path.home() / "Downloads" / "crease-data" / "master_backup_phase1_20261027" / "csv"
TEST_PASSWORD = "local-test-only-1"  # works only in this local database
PHASE3 = ("phase3_app.sql", "phase3_invites.sql")
TEST_USERS = {"user@crease.test": "user", "analyst@crease.test": "analyst", "admin@crease.test": "admin"}


def store_official_pool() -> None:
    """Store the official IPL 2027 list as the active auction pool (plan v4 X-1: with no pool the app serves the
    derived pool, whose sets come from P50, so the lot order looks random). It uses its own connection to this
    local address only: official.store() uses the app settings, which can point to Neon. It can run again."""
    from psycopg.rows import dict_row

    from app.auction import official, pool as pool_mod

    with psycopg.connect(URL, row_factory=dict_row) as conn:
        assert conn.info.host == "127.0.0.1" and conn.info.port == 5418
        if conn.execute("SELECT 1 FROM auction_pools WHERE is_active AND source = 'upload' AND label LIKE %(l)s",
                        {"l": official.LABEL + "%"}).fetchone():
            print("Official auction pool: already active.")
            return
        admin = conn.execute("SELECT user_id FROM users WHERE email = 'admin@crease.test'").fetchone()
        built = official.build(official.OFFICIAL_CSV, official.LINKED_CSV)
        version = pool_mod.store_pool(conn, built["label"], "upload", built["players"], built["card"], admin["user_id"])
        print(f"Official auction pool stored and active: pool_version {version}, {len(built['players'])} players.")


def main() -> int:
    import load
    from app import accounts

    with psycopg.connect(URL, autocommit=True) as conn:
        assert conn.info.host == "127.0.0.1" and conn.info.port == 5418
        if load.table_exists(conn, "deliveries"):
            for f in PHASE3:  # every step can run again: an old local database gets new Phase 3 tables
                load.run_sql_file(conn, f)
            print("The local database is already loaded. Phase 3 files applied again:", ", ".join(PHASE3))
            store_official_pool()
            return 0
        for f in ("schema.sql", "schema_additions.sql", "roles.sql"):
            load.run_sql_file(conn, f)
        tables = re.findall(r"^.copy (\w+) FROM", (ROOT / "db" / "load.sql").read_text(), flags=re.M)
        with conn.transaction(), conn.cursor() as cur:
            for t in tables:
                with cur.copy(f"COPY {t} FROM STDIN WITH (FORMAT csv, HEADER true)") as c, open(CSV / f"{t}.csv", "rb") as f:
                    while chunk := f.read(1 << 20):
                        c.write(chunk)
                print(f"  {t:<15} {cur.rowcount:>10,} rows")
        conn.execute("ANALYZE")
        for f in ("views.sql", "seed_aliases.sql", "checks.sql", *PHASE3):
            load.run_sql_file(conn, f)
        for email, role in TEST_USERS.items():
            conn.execute("INSERT INTO users (email, password_hash, role) VALUES (%s, %s, %s)",
                         (email, accounts.hash_password(TEST_PASSWORD), role))
    store_official_pool()
    print("Local database ready:", ", ".join(TEST_USERS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
