"""Load the phase-3 warehouse tables into Postgres (Neon). NOT run by the pipeline.

    python -m phase3.pipeline.load_postgres                  # dry run: prints the plan, connects to nothing
    python -m phase3.pipeline.load_postgres --execute        # loads (needs DATABASE_URL in the environment)

- The connection string comes only from the DATABASE_URL environment variable, which the user sets.
  This script never asks for, prints, stores or logs a password or key.
- Order: sql/schema.sql must already be applied (13 cricket tables, app tables, feat_ball_tags);
  the master tables are loaded by the existing phase-1 loader. This script applies
  phase3/warehouse/postgres_marts.sql (CREATE ... IF NOT EXISTS) and then, per table:
  COPY into a temporary table -> INSERT ... ON CONFLICT (key) DO UPDATE -> one transaction per table.
  Re-running it changes nothing when the parquet files did not change (idempotent upsert).
- One pipeline_runs row per run (status running -> pass/fail).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import pandas as pd

from . import config as C

WH = C.WAREHOUSE


def plan():
    cat = pd.read_parquet(WH / "parquet" / "etl_table_catalog.parquet")
    ddl = (WH / "postgres_marts.sql").read_text(encoding="utf-8")
    master = {"competitions", "teams", "venues", "venue_aliases", "bowling_styles", "players", "matches",
              "match_players", "innings", "deliveries", "wickets", "ball_locations"}
    rows = []
    for r in cat.itertuples():
        if r.table_name in master or r.sqlite_object == "view":
            continue
        in_ddl = f"CREATE TABLE IF NOT EXISTS {r.table_name} (" in ddl or r.table_name in ("feat_ball_tags",)
        if in_ddl:
            rows.append((r.table_name, r.primary_key, int(r.row_count)))
    return rows


def _rows(df: pd.DataFrame):
    obj = df.astype(object).where(df.notna(), None)
    return obj.itertuples(index=False, name=None)


def load(dsn: str, tables):
    import psycopg  # psycopg 3 (installed); imported only when executing

    with psycopg.connect(dsn, autocommit=False) as con:
        with con.cursor() as cur:
            cur.execute("INSERT INTO pipeline_runs (source, status, log_text) VALUES (%s, 'running', %s) RETURNING run_id",
                        ("phase3 warehouse", "load_postgres.py"))
            run_id = cur.fetchone()[0]
        con.commit()
        try:
            with con.cursor() as cur:
                cur.execute((WH / "postgres_marts.sql").read_text(encoding="utf-8"))
            con.commit()
            for name, key, n in tables:
                df = pd.read_parquet(WH / "parquet" / f"{name}.parquet")
                cols = list(df.columns)
                keys = [k.strip() for k in key.split(",") if k.strip()]
                collist = ", ".join(cols)
                with con.cursor() as cur:
                    cur.execute(f"CREATE TEMP TABLE _stage (LIKE {name} INCLUDING DEFAULTS) ON COMMIT DROP")
                    with cur.copy(f"COPY _stage ({collist}) FROM STDIN") as cp:
                        for row in _rows(df):
                            cp.write_row(row)
                    upd = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in keys) or None
                    conflict = f"ON CONFLICT ({', '.join(keys)}) " + (f"DO UPDATE SET {upd}" if upd else "DO NOTHING")
                    cur.execute(f"INSERT INTO {name} ({collist}) SELECT {collist} FROM _stage {conflict}")
                con.commit()
                print(f"loaded {name}: {n:,} rows", flush=True)
            with con.cursor() as cur:
                cur.execute("UPDATE pipeline_runs SET status='pass', finished_at=now() WHERE run_id=%s", (run_id,))
            con.commit()
        except Exception as exc:  # noqa: BLE001
            con.rollback()
            with con.cursor() as cur:
                cur.execute("UPDATE pipeline_runs SET status='fail', finished_at=now(), log_text=%s WHERE run_id=%s",
                            (f"{type(exc).__name__}: {str(exc)[:500]}", run_id))
            con.commit()
            raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--execute", action="store_true", help="really load (default is a dry run)")
    a = ap.parse_args(argv)
    tables = plan()
    print(f"{len(tables)} tables to upsert from {WH}:")
    for n, k, c in tables:
        print(f"  {n:<32} key=({k})  rows={c:,}")
    if not a.execute:
        print("dry run only; pass --execute with DATABASE_URL set to load")
        return
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        sys.exit("DATABASE_URL is not set; the user sets it. Nothing was loaded.")
    t0 = time.time()
    load(dsn, tables)
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
