"""Writers: parquet per table, SQLite (stdlib), DuckDB (optional), table catalog and Postgres DDL."""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from .util import REGISTRY, Context, file_freshness, log, rel, spec

spec("etl_table_catalog", "meta", "one row per warehouse table", ["table_name"], "pipeline registry",
     "Table catalog: layer, grain, key, sources, row count, build time and input freshness.")

LAYER_ORDER = {"core": 0, "staging": 1, "ref": 2, "feat": 3, "mart": 4, "meta": 5}
MASTER_ORDER = ["competitions", "teams", "venues", "venue_aliases", "bowling_styles", "players", "matches",
                "match_players", "innings", "deliveries", "wickets", "ball_locations"]
VIEW_TABLES = {"core_ball"}      # materialised in parquet/DuckDB, a view in SQLite and Postgres


def ordered_tables(ctx: Context) -> list[str]:
    names = [n for n in REGISTRY if n in ctx.t]
    master = [n for n in MASTER_ORDER if n in names]
    rest = sorted((n for n in names if n not in master), key=lambda n: (LAYER_ORDER[REGISTRY[n].layer], n))
    return master + rest


# ----------------------------------------------------------------------------- catalog
def build_catalog(ctx: Context, built_at: str):
    rows = []
    for n in ordered_tables(ctx):
        if n == "etl_table_catalog":
            continue
        s = REGISTRY[n]
        df = ctx.t[n]
        inputs = ctx.input_files.get(n, [])
        rows.append({"table_name": n, "layer": s.layer, "grain": s.grain,
                     "primary_key": ", ".join(s.key or []), "sources": s.sources, "description": s.description,
                     "row_count": int(len(df)), "n_columns": int(df.shape[1]), "private": bool(s.private),
                     "built_at_utc": built_at, "mode": ctx.mode,
                     "inputs_freshness_utc": file_freshness(inputs) if inputs else "",
                     "build_seconds": round(float(ctx.timings.get(n, 0.0)), 2),
                     "sqlite_object": "view" if n in VIEW_TABLES else "table"})
    rows.append({"table_name": "etl_table_catalog", "layer": "meta", "grain": REGISTRY["etl_table_catalog"].grain,
                 "primary_key": "table_name", "sources": "pipeline registry",
                 "description": REGISTRY["etl_table_catalog"].description, "row_count": len(rows) + 1,
                 "n_columns": 15, "private": False, "built_at_utc": built_at, "mode": ctx.mode,
                 "inputs_freshness_utc": "", "build_seconds": 0.0, "sqlite_object": "table"})
    ctx.put("etl_table_catalog", pd.DataFrame(rows))


# ----------------------------------------------------------------------------- parquet
def write_parquet(ctx: Context):
    d = ctx.out_dir / "parquet"
    d.mkdir(parents=True, exist_ok=True)
    for n in ordered_tables(ctx):
        tmp = d / f".{n}.parquet.tmp"
        ctx.t[n].to_parquet(tmp, index=False)
        os.replace(tmp, d / f"{n}.parquet")
    log(f"parquet: {len(ordered_tables(ctx))} tables -> {rel(d)}")


# ----------------------------------------------------------------------------- types
def _sqlite_type(s: pd.Series) -> str:
    k = s.dtype.kind
    if k in "iu" or str(s.dtype) in ("Int64", "Int32", "Int16"):
        return "INTEGER"
    if k == "b" or str(s.dtype) == "boolean":
        return "INTEGER"
    if k == "f" or str(s.dtype) == "Float64":
        return "REAL"
    return "TEXT"


def _pg_type(name: str, s: pd.Series) -> str:
    k = s.dtype.kind
    if k == "b" or str(s.dtype) == "boolean":
        return "boolean"
    if k in "iu" or str(s.dtype) in ("Int64", "Int32"):
        if name in ("delivery_id",) or name.startswith("cricinfo") or name == "espn_ground_id":
            return "bigint"
        return "integer"
    if k == "f" or str(s.dtype) == "Float64":
        if name in ("latitude", "longitude"):
            return "numeric(8,4)"
        return "double precision"
    if name.endswith("_utc") and "time" in name:
        return "timestamptz"
    if name.endswith("_date") or name in ("match_date", "first_date", "last_date", "date_of_birth", "as_of_date"):
        return "date"
    return "text"


def _key_clause(name, df, key, dialect):
    if not key:
        return None
    if all(c in df.columns for c in key) and not df[key].isna().any().any() and not df.duplicated(key).any():
        return f"PRIMARY KEY ({', '.join(key)})"
    return f"UNIQUE {'NULLS NOT DISTINCT ' if dialect == 'pg' else ''}({', '.join(key)})"


# ----------------------------------------------------------------------------- core_ball view
def core_ball_view_sql() -> str:
    return """CREATE VIEW core_ball AS
SELECT d.delivery_id, d.match_id, d.innings_id, i.innings_no, i.is_super_over, d.competition_id, m.season_key,
       m.match_date, d.venue_id, i.batting_team_id, i.bowling_team_id, d.over_no, d.ball_in_over, d.ball_seq, d.phase,
       EXISTS (SELECT 1 FROM stg_bbl_power_surge s
               WHERE s.match_id = d.match_id AND s.innings_no = i.innings_no
                 AND d.over_no + 1 BETWEEN s.surge_start_over AND s.surge_end_over) AS is_power_surge,
       d.batter_id, d.non_striker_id, d.bowler_id, d.runs_batter, d.runs_extras, d.runs_total, d.wides, d.noballs,
       d.byes, d.legbyes, d.is_legal, (d.wides = 0) AS is_ball_faced,
       d.runs_batter + d.wides + d.noballs AS bowler_runs, d.is_four, d.is_six,
       (d.wides = 0 AND d.runs_batter = 0) AS is_batter_dot,
       (d.is_legal AND d.runs_batter + d.wides + d.noballs = 0) AS is_bowler_dot,
       d.is_wicket, w.player_out_id, w.kind AS wicket_kind,
       (SELECT COUNT(*) FROM wickets w2 WHERE w2.delivery_id = d.delivery_id AND w2.bowler_credited) AS bowler_wickets,
       pb.batting_hand AS batter_hand, pw.bowling_arm AS bowler_arm, pw.pace_or_spin AS bowler_pace_or_spin,
       pw.spin_type AS bowler_spin_type, COALESCE(pw.bowl_kind, 'unknown') AS bowl_kind
FROM deliveries d
JOIN innings i ON i.innings_id = d.innings_id
JOIN matches m ON m.match_id = d.match_id
LEFT JOIN wickets w ON w.delivery_id = d.delivery_id AND w.wicket_no = 1
LEFT JOIN core_player pb ON pb.player_id = d.batter_id
LEFT JOIN core_player pw ON pw.player_id = d.bowler_id"""


INDEXES = {
    "deliveries": [["batter_id"], ["bowler_id"], ["match_id"], ["competition_id", "season"], ["venue_id"]],
    "matches": [["competition_id", "season_key"], ["match_date"]],
    "match_players": [["player_id"]],
    "wickets": [["player_out_id"]],
    "core_player_match": [["player_id", "match_date"]],
    "mart_batter_phase": [["competition_id", "season_key"]],
    "mart_bowler_phase": [["competition_id", "season_key"]],
    "mart_matchup_style_phase": [["competition_id", "season_key"]],
    "mart_batter_vs_bowler": [["bowler_id"]],
    "mart_player_form": [["match_id"]],
    "mart_venue_summary": [["competition_id", "season_key"]],
    "mart_team_season": [["competition_id", "season_key"]],
}


# ----------------------------------------------------------------------------- sqlite
def write_sqlite(ctx: Context):
    path = ctx.out_dir / "crease.sqlite"
    tmp = ctx.out_dir / "crease.sqlite.tmp"
    if tmp.exists():
        os.replace(tmp, ctx.out_dir / "crease.sqlite.stale")  # never delete: move aside, overwritten next run
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA foreign_keys=OFF")
    t0 = time.time()
    for n in ordered_tables(ctx):
        if n in VIEW_TABLES:
            continue
        df = ctx.t[n]
        s = REGISTRY[n]
        cols = [f'"{c}" {_sqlite_type(df[c])}' for c in df.columns]
        kc = _key_clause(n, df, s.key, "sqlite")
        if kc:
            cols.append(kc)
        for c, ref in s.fks.items():
            if c in df.columns and ref.split("(")[0] in ctx.t and ref.split("(")[0] not in VIEW_TABLES:
                cols.append(f'FOREIGN KEY ("{c}") REFERENCES {ref}')
        con.execute(f'CREATE TABLE "{n}" ({", ".join(cols)})')
        ph = ", ".join("?" * df.shape[1])
        conv = df.copy()
        for c in conv.columns:
            k = conv[c].dtype
            if str(k) in ("boolean",) or k.kind == "b":
                conv[c] = conv[c].astype("Int64")
            elif k.kind == "M":
                conv[c] = conv[c].astype(str)
        step = 200_000
        for i in range(0, len(conv), step):
            ch = conv.iloc[i:i + step].astype(object)
            ch = ch.where(ch.notna(), None)
            con.executemany(f'INSERT INTO "{n}" VALUES ({ph})', ch.itertuples(index=False, name=None))
        con.commit()
    con.execute(core_ball_view_sql())
    for t, idxs in INDEXES.items():
        if t in ctx.t:
            for cols in idxs:
                con.execute(f'CREATE INDEX "ix_{t}_{"_".join(cols)}" ON "{t}" ({", ".join(cols)})')
    con.commit()
    con.close()
    os.replace(tmp, path)
    log(f"sqlite: {rel(path)} ({path.stat().st_size / 1e6:.0f} MB, {time.time() - t0:.0f}s)")


# ----------------------------------------------------------------------------- duckdb (optional)
def write_duckdb(ctx: Context):
    try:
        import duckdb
    except ImportError:
        log("duckdb not installed: skipped")
        return
    path = ctx.out_dir / "crease.duckdb"
    tmp = ctx.out_dir / "crease.duckdb.tmp"
    if tmp.exists():
        os.replace(tmp, ctx.out_dir / "crease.duckdb.stale")
    con = duckdb.connect(str(tmp))
    con.execute("SET threads TO 2")
    pq = ctx.out_dir / "parquet"
    for n in ordered_tables(ctx):
        p = str(pq / f"{n}.parquet").replace("\\", "/")
        con.execute(f"CREATE TABLE \"{n}\" AS SELECT * FROM read_parquet('{p}')")
    con.close()
    os.replace(tmp, path)
    log(f"duckdb: {rel(path)} ({path.stat().st_size / 1e6:.0f} MB)")


# ----------------------------------------------------------------------------- postgres DDL
PG_HEADER = """-- Crease · Phase 3 warehouse tables (core enrichments, marts, catalog) · PostgreSQL 16
-- Generated by phase3/pipeline/export.py from the pipeline registry. Do not edit by hand: re-run the pipeline.
-- Requires sql/schema.sql (the 13 cricket tables) to be loaded first. Table names follow the layer prefixes:
--   core_*  conformed enrichments on stable master ids     mart_*  feature tables for the app
--   stg_*   only the staging tables that a core view or the auction pages need
-- private = licensed or terms-restricted inputs (iplt20.com, ESPNcricinfo facts): numbers and flags only, no text.
-- Load order: this file, then phase3/pipeline/load_postgres.py (COPY + upsert). Not run by the pipeline.
"""

PG_STAGING_LOADED = ["stg_bbl_power_surge", "stg_substitutions", "stg_match_captain_keeper", "stg_ipl_auction_sales",
                     "stg_ipl_retentions", "stg_ipl_salary_by_season", "stg_auction2027_retained",
                     "stg_auction2027_released", "stg_auction2027_purse", "stg_ipl_capped_status_2027",
                     "stg_team_needs_2027", "stg_auction_pool_2027", "stg_context_player_form",
                     # scouts2 merge (25 Nov 2026). stg_tracking_ball (1.97 M rows) is left out until the Neon plan size is
                     # known; the app reads it from DuckDB.
                     "stg_ctx_competitions", "stg_ctx_teams", "stg_ctx_venues", "stg_ctx_players", "stg_ctx_matches",
                     "stg_ctx_innings", "stg_ctx_match_players", "stg_ctx_deliveries", "stg_ctx_wickets",
                     "stg_ctx_league_strength", "stg_ctx_inferred_field_settings", "stg_ctx_catch_positions",
                     "stg_hawkeye_bowler_pace", "stg_tag_bowler_variation", "stg_tag_batter_shot", "stg_field_move_events",
                     "stg_six_distance_events", "stg_commentary_pitch_facts",
                     "stg_team_news", "stg_match_story_facts_official", "stg_match_officials_appointed",
                     "stg_icc_pitch_ratings", "stg_captain_keeper_fill",
                     "stg_espn_story_facts", "stg_espn_case_studies", "stg_bowler_repertoire_stated", "stg_toss_reasons",
                     "stg_analyst_claims", "stg_analyst_case_studies", "stg_pitch_report_facts", "stg_venue_pitch_profile"]


def pg_tables(ctx: Context) -> list[str]:
    return [n for n in ordered_tables(ctx)
            if (REGISTRY[n].layer in ("core", "ref", "feat", "mart", "meta") and n not in MASTER_ORDER)
            or n in PG_STAGING_LOADED]


# tables already defined in sql/schema.sql (Appendix A applied): loaded, never re-created here
SCHEMA_SQL_TABLES = {"feat_ball_tags", "feat_tag_quality"}


def write_pg_ddl(ctx: Context):
    out = [PG_HEADER]
    names = pg_tables(ctx)
    for n in names:
        if n in VIEW_TABLES or n in SCHEMA_SQL_TABLES:
            if n in SCHEMA_SQL_TABLES:
                out.append(f"-- {n}: defined in sql/schema.sql; loaded by load_postgres.py")
            continue
        df = ctx.t[n]
        s = REGISTRY[n]
        out.append(f"-- {n}: {s.grain}. {s.description}" + ("  [private]" if s.private else ""))
        lines = []
        for c in df.columns:
            t = _pg_type(c, df[c])
            ref = s.fks.get(c)
            refs = ""
            if ref and ref.split("(")[0] in (MASTER_ORDER + names) and ref.split("(")[0] not in VIEW_TABLES:
                refs = f" REFERENCES {ref.replace('(', ' (')}"
            nn = " NOT NULL" if (s.key and c in s.key and not df[c].isna().any()) else ""
            lines.append(f"    {c:<28} {t}{nn}{refs}")
        kc = _key_clause(n, df, s.key, "pg")
        if kc:
            lines.append(f"    {kc}")
        out.append(f"CREATE TABLE IF NOT EXISTS {n} (\n" + ",\n".join(lines) + "\n);")
        out.append(f"COMMENT ON TABLE {n} IS '{s.description.replace(chr(39), chr(39) * 2)}';\n")
    out.append("-- core_ball: deliveries enriched with innings, season_key, first wicket and player styles.")
    out.append("CREATE OR REPLACE " + core_ball_view_sql()[len("CREATE "):] + ";\n")
    out.append("-- Indexes")
    for t, idxs in INDEXES.items():
        if t in names:
            for cols in idxs:
                out.append(f"CREATE INDEX IF NOT EXISTS ix_{t}_{'_'.join(cols)} ON {t} ({', '.join(cols)});")
    public = [n for n in names if REGISTRY[n].layer in ("core", "ref", "mart") and not REGISTRY[n].private]
    out.append("\n-- Grants: ask_reader reads the non-private core_ and mart_ tables (allow-list from the registry).")
    out.append("GRANT SELECT ON " + ", ".join(public) + " TO ask_reader;")
    out.append("GRANT SELECT, INSERT, UPDATE, DELETE ON " + ", ".join(n for n in names if n not in VIEW_TABLES
                                                                       and n not in SCHEMA_SQL_TABLES)
               + " TO crease_loader;")
    out.append("GRANT SELECT ON " + ", ".join(names) + " TO crease_app;")
    p = C.WAREHOUSE / "postgres_marts.sql" if ctx.mode == "full" else ctx.out_dir / "postgres_marts.sql"
    p.write_text("\n".join(out) + "\n", encoding="utf-8")
    log(f"postgres DDL: {rel(p)} ({len(names)} objects)")
