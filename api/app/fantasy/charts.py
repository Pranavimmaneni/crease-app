"""Chart rows for the fantasy page (plan v4 F-1). No model, no new numbers.

Each function copies values from rows that SQL made (the pool, the "Last 10 matches" panel, the backtest). It does
not compute a new number, except an order field and a low-sample flag. When P's chart core (`app/viz`, P-1) is
merged, these rows go into its spec builder (`*_spec` below): the API sends the specs as `charts` and the rows
as `chart_rows`. A spec that fails the chart check is None: the page then shows the table only.

Charts:
1. "xi_range": projected points range of the XI: floor (P20), projection (mean), ceiling (P80) for each player.
2. "last10": points in each of the last 10 matches (oldest first), for the sparkline in the player panel.
3. "backtest_summary": mean points a match of our team, the hindsight best and the career-average XI.
4. "backtest_matches": the same 3 teams in each test match (long form: one row a team and match).
"""
from __future__ import annotations

import datetime as dt

from app.viz import spec

LOW_SAMPLE_MATCHES = 6  # under 6 matches: the range is drawn hollow, with "low sample" (same as the GL rule)

BACKTEST_TEAMS = (("ours", "Our default team"), ("hindsight", "Hindsight best"), ("career_xi", "Career-average XI"))


def xi_range_rows(players: list[dict], team_ids: list[int], captain: int | None = None,
                  vice: int | None = None) -> dict:
    """Rows for the range chart of a team, highest projection first. A player with no projection is not drawn;
    his name is in `no_data`."""
    by_id = {p["player_id"]: p for p in players if p.get("player_id") is not None}
    rows, no_data = [], []
    for pid in team_ids:
        p = by_id[pid]
        if p.get("projection") is None:
            no_data.append(p["name"])
            continue
        rows.append({"player_id": pid, "name": p["name"], "team": p["team"], "role": p["role"],
                     "floor": p["floor"], "projection": p["projection"], "ceiling": p["ceiling"],
                     "n_matches": p["n_matches"], "low_sample": p["n_matches"] < LOW_SAMPLE_MATCHES,
                     "tag": "C" if pid == captain else ("VC" if pid == vice else None)})
    rows.sort(key=lambda r: (-r["projection"], r["player_id"]))
    for i, r in enumerate(rows, 1):
        r["order"] = i
    return {"chart": "xi_range", "rows": rows, "no_data": no_data,
            "fields": {"low": "floor", "mid": "projection", "high": "ceiling", "label": "name"}}


def last10_rows(matches: list[dict]) -> dict:
    """Rows for the sparkline: the panel matches, oldest first (the panel lists newest first)."""
    rows = [{"order": i, "match_id": m["match_id"], "match_date": m["match_date"], "total": m["total"],
             "competition": m.get("competition"), "opponent": m.get("opponent")}
            for i, m in enumerate(reversed(matches), 1)]
    return {"chart": "last10", "rows": rows, "low_sample": len(rows) < LOW_SAMPLE_MATCHES,
            "fields": {"x": "order", "y": "total", "label": "match_date"}}


def backtest_rows(bt: dict) -> dict:
    """Rows for the backtest bars: the summary (mean and median) and each test match. Empty when the backtest
    has no result (under the floor)."""
    summary = bt.get("summary")
    if not summary:
        return {"chart": "backtest", "summary": [], "matches": []}
    rows = [{"key": key, "team": label, "mean": summary[key]["mean"], "median": summary[key]["median"]}
            for key, label in BACKTEST_TEAMS]
    matches = []
    for m in bt["matches"]:
        if not m.get("usable"):
            continue
        for key, label in BACKTEST_TEAMS:
            points = m[key]["actual_points"] if isinstance(m.get(key), dict) else m.get(f"{key}_points")
            matches.append({"match_id": m["match_id"], "match_date": m["match_date"],
                            "match": f"{m['team1']} v {m['team2']}", "key": key, "team": label, "points": points})
    return {"chart": "backtest", "summary": rows, "matches": matches,
            "fields": {"x": "team", "y": "mean"}}


# ---------------------------------------------------------------- specs (P-1 chart core)

def _date(value) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _who(r: dict) -> str:
    name = r["name"] + (f" ({r['tag']})" if r.get("tag") else "")
    return name + (" · low sample" if r["low_sample"] else "")


def xi_range_spec(rows: dict, data_to=None) -> dict | None:
    """Range chart of the XI: floor - projected - ceiling. Low sample (under 6 matches) is in the player label,
    because the chart core's hollow mark counts balls, not matches."""
    data = [{"player": _who(r), "floor": r["floor"], "mid": r["projection"], "ceiling": r["ceiling"]}
            for r in rows["rows"]]
    return spec.build(data, kind="range", title="Projected points: floor to ceiling",
                      labels={"player": "Player", "floor": "Floor (P20)", "mid": "Projected",
                              "ceiling": "Ceiling (P80)"},
                      as_of=_date(data_to))


def last10_spec(rows: dict, data_to=None) -> dict | None:
    data = [{"match_date": r["match_date"], "points": r["total"]} for r in rows["rows"]]
    return spec.build(data, kind="line", title="Points in the last matches",
                      labels={"match_date": "Match date", "points": "Points"}, as_of=_date(data_to))


def backtest_spec(rows: dict, data_to=None) -> dict | None:
    data = [{"team": r["team"], "mean_points": r["mean"]} for r in rows["summary"]]
    return spec.build(data, kind="bar", title="Mean points a match in the backtest",
                      labels={"team": "Team", "mean_points": "Mean points a match"}, as_of=_date(data_to))
