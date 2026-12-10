"""4 sample charts from the warehouse, one per chart rule (plan v4 P-1, P-2 /dev/ui page).

Virat Kohli in the IPL (player_id from core_player, competition_id from competitions; no fixed ids):
1. bar: strike rate by bowling type;
2. line: runs by season;
3. heat map: strike rate by bowling type and phase;
4. range: runs per innings, floor (P10), mid (P50) and ceiling (P90) by season, last 6 seasons.
Cricket rules (docs/CRICKET_RULES.md): no super overs; balls faced = is_ball_faced; strike rate = runs x 100 / balls faced.
"""
from __future__ import annotations

import datetime as dt

from app.data.warehouse import Warehouse
from app.viz import spec

PLAYER = "Virat Kohli"
COMP = "IPL"

_WHERE = "b.batter_id = :p AND b.competition_id = :c AND NOT b.is_super_over"
_BALLS = "SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END)"

SQL = {
    "bar": f"""
        SELECT b.bowl_kind AS bowling_type, ROUND(100.0 * SUM(b.runs_batter) / {_BALLS}, 2) AS strike_rate,
               {_BALLS} AS balls
        FROM core_ball b WHERE {_WHERE} AND b.bowl_kind <> 'unknown'
        GROUP BY b.bowl_kind HAVING {_BALLS} > 0 ORDER BY strike_rate DESC""",
    "line": f"""
        SELECT b.season_key AS season, SUM(b.runs_batter) AS runs, {_BALLS} AS balls
        FROM core_ball b WHERE {_WHERE} GROUP BY b.season_key ORDER BY b.season_key""",
    "heatmap": f"""
        SELECT b.bowl_kind AS bowling_type, b.phase, ROUND(100.0 * SUM(b.runs_batter) / {_BALLS}, 2) AS strike_rate,
               {_BALLS} AS balls
        FROM core_ball b WHERE {_WHERE} AND b.bowl_kind <> 'unknown'
        GROUP BY b.bowl_kind, b.phase HAVING {_BALLS} > 0 ORDER BY b.bowl_kind, b.phase""",
    "range": f"""
        WITH inn AS (
            SELECT b.season_key, b.innings_id, SUM(b.runs_batter) AS runs
            FROM core_ball b WHERE {_WHERE} GROUP BY b.season_key, b.innings_id),
        last6 AS (SELECT DISTINCT season_key FROM inn ORDER BY season_key DESC LIMIT 6)
        SELECT i.season_key AS season,
               PERCENTILE_CONT(0.1) WITHIN GROUP (ORDER BY i.runs) AS floor,
               PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY i.runs) AS mid,
               PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY i.runs) AS ceiling
        FROM inn i WHERE i.season_key IN (SELECT season_key FROM last6)
        GROUP BY i.season_key ORDER BY i.season_key""",
}

TITLES = {
    "bar": "Kohli in the IPL: strike rate by bowling type",
    "line": "Kohli in the IPL: runs by season",
    "heatmap": "Kohli in the IPL: strike rate by bowling type and phase",
    "range": "Kohli in the IPL: runs per innings, recent seasons",
}

LABELS = {"bowling_type": "Bowling type", "strike_rate": "Strike rate", "floor": "Floor (P10)",
          "mid": "Mid (P50)", "ceiling": "Ceiling (P90)"}


def ids(wh: Warehouse) -> dict:
    p = wh.query("SELECT player_id FROM core_player WHERE full_name = :n ORDER BY n_matches DESC",
                 {"n": PLAYER}).rows
    c = wh.query("SELECT competition_id FROM competitions WHERE short_name = :s", {"s": COMP}).rows
    if not p or not c:
        raise LookupError("sample player or competition is not in the warehouse")
    return {"p": p[0][0], "c": c[0][0]}


def data_date(wh: Warehouse, params: dict) -> dt.date | None:
    v = wh.query("SELECT MAX(b.match_date) FROM core_ball b WHERE b.competition_id = :c", {"c": params["c"]}).scalar()
    if isinstance(v, str):
        v = dt.date.fromisoformat(v[:10])
    return v


def rows(wh: Warehouse) -> dict[str, list[dict]]:
    params = ids(wh)
    return {kind: wh.query(sql, params).dicts() for kind, sql in SQL.items()}


def charts(wh: Warehouse) -> list[dict]:
    """[{kind, spec, why}] for the 4 samples. spec is None (and why says why) when a check refuses it."""
    params = ids(wh)
    as_of = data_date(wh, params)
    out = []
    for kind, sql in SQL.items():
        data = wh.query(sql, params).dicts()
        chart, why = spec.make(data, title=TITLES[kind], labels=LABELS, as_of=as_of)
        out.append({"kind": kind, "spec": chart, "why": why})
    return out


if __name__ == "__main__":  # write the samples for the Playwright chart test: python -m app.viz.samples OUT.json
    import json
    import sys

    from app.data.warehouse import ask_warehouse

    out = {"charts": charts(ask_warehouse())}
    with open(sys.argv[1], "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
        fh.write("\n")
    print(f"wrote {len(out['charts'])} charts to {sys.argv[1]}")
