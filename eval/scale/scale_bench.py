"""Behavior at scale: query plans and timings on the v3 warehouse (DuckDB, 2,033,648 balls in core_ball).

Each case runs the same question two ways: RAW (aggregate core_ball at request time) and MART (read the precomputed
mart the app uses; marts leave out super-over balls, so RAW does too). It checks that both give the same numbers, then times each one (median of N runs, 1 thread,
like the 1-CPU API container) and saves EXPLAIN ANALYZE. Read only. Usage:
    python eval/scale/scale_bench.py <path to crease.duckdb> [out_dir]
"""
import json
import statistics
import sys
import time
from pathlib import Path

import duckdb

N = 7
db = sys.argv[1]
out = Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).parent / "results")
out.mkdir(parents=True, exist_ok=True)
c = duckdb.connect(db, read_only=True)
c.execute("SET threads = 1")

# The batter-bowler pair with the most balls, so the test uses a real, busy matchup.
bat, bowl = c.execute("SELECT batter_id, bowler_id FROM mart_batter_vs_bowler ORDER BY balls DESC LIMIT 1").fetchone()
top_bat = c.execute("SELECT batter_id FROM core_ball GROUP BY 1 ORDER BY count(*) DESC LIMIT 1").fetchone()[0]
P = {"bat": bat, "bowl": bowl, "top": top_bat}

CASES = [
    ("Q1 head-to-head (batter v bowler)",
     """SELECT sum(is_ball_faced) AS balls, sum(runs_batter) AS runs,
               sum(CASE WHEN is_wicket AND player_out_id = batter_id AND bowler_wickets > 0 THEN 1 ELSE 0 END) AS outs
        FROM core_ball WHERE batter_id = $bat AND bowler_id = $bowl AND NOT is_super_over""",
     "SELECT balls, runs, outs FROM mart_batter_vs_bowler WHERE batter_id = $bat AND bowler_id = $bowl"),
    ("Q2 batter v bowling style by phase",
     """SELECT phase, bowl_kind, sum(is_ball_faced) AS balls, sum(runs_batter) AS runs
        FROM core_ball WHERE batter_id = $top AND bowl_kind IS NOT NULL AND NOT is_super_over
        GROUP BY ALL ORDER BY phase, bowl_kind""",
     """SELECT phase, bowl_kind, sum(balls) AS balls, sum(runs) AS runs
        FROM mart_matchup_style_phase WHERE batter_id = $top AND phase > 0
        GROUP BY ALL ORDER BY phase, bowl_kind"""),
    ("Q3 all batter-bowler pairs (whole table)",
     """SELECT count(*) AS pairs, sum(balls) AS balls FROM (
          SELECT batter_id, bowler_id, sum(is_ball_faced) AS balls FROM core_ball WHERE NOT is_super_over GROUP BY ALL HAVING sum(is_ball_faced) > 0)""",
     "SELECT count(*) AS pairs, sum(balls) AS balls FROM mart_batter_vs_bowler WHERE balls > 0"),
]
FULL_SCAN = [
    ("S1 count the primary table", "SELECT count(*) FROM core_ball"),
    ("S2 death-over (phase 3) strike rates, top 10 (full scan + group)",
     """SELECT batter_id, sum(runs_batter) * 100.0 / sum(is_ball_faced) AS sr, sum(is_ball_faced) AS balls
        FROM core_ball WHERE phase = 3 GROUP BY 1 HAVING sum(is_ball_faced) >= 300 ORDER BY sr DESC LIMIT 10"""),
]


def params(sql):
    return {k: v for k, v in P.items() if "$" + k in sql}


def timed(sql):
    ts = []
    for _ in range(N):
        t0 = time.perf_counter(); rows = c.execute(sql, params(sql)).fetchall(); ts.append((time.perf_counter() - t0) * 1000)
    return rows, statistics.median(ts)


def plan(sql):
    return "\n".join(r[1] for r in c.execute("EXPLAIN ANALYZE " + sql, params(sql)).fetchall())


report = {"warehouse": db, "duckdb": duckdb.__version__, "threads": 1, "runs": N, "params": P, "cases": []}
for name, raw, mart in CASES:
    r_rows, r_ms = timed(raw); m_rows, m_ms = timed(mart)
    same = [tuple(float(x) if isinstance(x, (int, float)) else x for x in r) for r in r_rows] == \
           [tuple(float(x) if isinstance(x, (int, float)) else x for x in r) for r in m_rows]
    report["cases"].append({"name": name, "raw_ms": round(r_ms, 2), "mart_ms": round(m_ms, 2),
                            "speedup": round(r_ms / m_ms, 1) if m_ms else None, "same_result": same,
                            "raw_rows": [list(map(str, r)) for r in r_rows][:12], "mart_rows": [list(map(str, r)) for r in m_rows][:12]})
    slug = name.split()[0]
    (out / f"{slug}_raw_plan.txt").write_text(plan(raw)); (out / f"{slug}_mart_plan.txt").write_text(plan(mart))
for name, sql in FULL_SCAN:
    rows, ms = timed(sql)
    report["cases"].append({"name": name, "ms": round(ms, 2), "rows": [list(map(str, r)) for r in rows][:10]})
    (out / f"{name.split()[0]}_plan.txt").write_text(plan(sql))
report["table_rows"] = dict(c.execute("""SELECT table_name, estimated_size FROM duckdb_tables()
    WHERE table_name IN ('core_ball','mart_batter_vs_bowler','mart_matchup_style_phase','mart_player_form')""").fetchall())
(out / "scale_results.json").write_text(json.dumps(report, indent=2))
for x in report["cases"]:
    print({k: v for k, v in x.items() if not k.endswith("rows")})
