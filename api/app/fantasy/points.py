"""Fantasy points by SQL (plan W-11). The rules come from rules_v1.json. No model.

One SQL statement gives, for each player in each scored match:
1. The Crease role on the match date, from the 10 matches before it (rules "roles").
2. The counts: runs, balls faced, fours, sixes, outs, legal balls bowled, runs conceded, wickets, LBW/bowled,
   maidens, catches, stumpings, run outs.
3. The points for each part and the total.

Rule values go into the SQL as bound parameters (`:r_...`), never as text. Super over balls are not counted.
The SQL is ANSI SQL for DuckDB and Postgres.
"""
from __future__ import annotations

from app.data.warehouse import Warehouse, page_warehouse
from app.fantasy.rules import BAND_OPS, POINT_PARTS, load_rules


def in_list(prefix: str, values) -> tuple[str, dict]:
    """`:p0, :p1, ...` and the parameters, for an IN list of whole numbers."""
    values = [int(v) for v in values]
    if not values:
        raise ValueError("an empty list")
    names = [f"{prefix}{i}" for i in range(len(values))]
    return ", ".join(f":{n}" for n in names), dict(zip(names, values))


# ---------------------------------------------------------------- role and counts

# The match history of the players in a `who` CTE: one row for each player and match, with legal balls bowled,
# batting position (order of the first ball as striker or non-striker; not batted = NULL) and kept wicket (1/0).
# (core_player_match.list_order is the order of the player list, not the batting order.)
_HIST_CTES = """hist AS (
  SELECT pm.player_id, pm.match_id, pm.match_date, pm.bowl_balls FROM core_player_match pm
  WHERE pm.player_id IN (SELECT player_id FROM who){hist_filter}),
hist_m AS (SELECT DISTINCT match_id FROM hist),
arrive AS (
  SELECT f.match_id, f.innings_no, f.player_id, MIN(f.k) AS k FROM (
    SELECT b.match_id, b.innings_no, b.batter_id AS player_id, b.over_no * 1000 + b.ball_seq * 2 AS k
    FROM core_ball b WHERE NOT b.is_super_over AND b.match_id IN (SELECT match_id FROM hist_m)
    UNION ALL
    SELECT b.match_id, b.innings_no, b.non_striker_id AS player_id, b.over_no * 1000 + b.ball_seq * 2 + 1 AS k
    FROM core_ball b WHERE NOT b.is_super_over AND b.match_id IN (SELECT match_id FROM hist_m)) f
  WHERE f.player_id IS NOT NULL
  GROUP BY f.match_id, f.innings_no, f.player_id),
pos AS (
  SELECT a.match_id, a.player_id, MIN(a.rn) AS bat_pos FROM (
    SELECT match_id, player_id, ROW_NUMBER() OVER (PARTITION BY match_id, innings_no ORDER BY k) AS rn
    FROM arrive) a
  GROUP BY a.match_id, a.player_id),
kept AS (
  SELECT DISTINCT k.match_id, k.keeper_id AS player_id FROM (
    SELECT match_id, team1_keeper_id AS keeper_id FROM core_match_context
    UNION ALL
    SELECT match_id, team2_keeper_id AS keeper_id FROM core_match_context) k
  WHERE k.keeper_id IS NOT NULL),
hist2 AS (
  SELECT h.player_id, h.match_id, h.match_date, COALESCE(h.bowl_balls, 0) AS bowl_balls, p.bat_pos,
         CASE WHEN k.player_id IS NULL THEN 0 ELSE 1 END AS kept
  FROM hist h
  LEFT JOIN pos p ON p.match_id = h.match_id AND p.player_id = h.player_id
  LEFT JOIN kept k ON k.match_id = h.match_id AND k.player_id = h.player_id),
"""

# The Crease role from the counts of the last `window` matches (rules "roles"; rules.role_from_counts is the same).
ROLE_CASE = """         CASE
           WHEN prior_kept = 1 THEN 'WK'
           WHEN prior_matches = 0 THEN 'BAT'
           WHEN prior_balls >= :r_bowl_min_balls * prior_matches
                AND (pos_count = 0 OR pos_sum >= :r_low_from * pos_count) THEN 'BOWL'
           WHEN prior_balls >= :r_ar_min_balls * prior_matches
                AND pos_count > 0 AND pos_sum < :r_low_from * pos_count THEN 'AR'
           ELSE 'BAT'
         END AS role
"""


def _hist_ctes(hist_filter: str = "") -> str:
    return _HIST_CTES.replace("{hist_filter}", hist_filter)


def _base_sql(target_sql: str, window: int) -> str:
    """CTEs from `target` (match_id, player_id, team_id, match_date) to `comp` (the counts and the role)."""
    w = int(window)
    return f"""
WITH target AS ({target_sql}),
who AS (SELECT DISTINCT player_id FROM target),
target_m AS (SELECT DISTINCT match_id FROM target),
{_hist_ctes()}roll AS (
  SELECT player_id, match_id,
         COUNT(*) OVER w AS prior_matches,
         COALESCE(SUM(bowl_balls) OVER w, 0) AS prior_balls,
         COALESCE(SUM(bat_pos) OVER w, 0) AS pos_sum,
         COUNT(bat_pos) OVER w AS pos_count,
         COALESCE(MAX(kept) OVER w, 0) AS prior_kept
  FROM hist2
  WINDOW w AS (PARTITION BY player_id ORDER BY match_date, match_id ROWS BETWEEN {w} PRECEDING AND 1 PRECEDING)),
role AS (
  SELECT player_id, match_id, prior_matches, prior_balls, pos_sum, pos_count, prior_kept,
{ROLE_CASE}  FROM roll),
wk AS (
  SELECT b.match_id, b.bowler_id, w.player_out_id, w.kind, w.bowler_credited, w.fielder_id, w.fielder2_id
  FROM wickets w JOIN core_ball b ON b.delivery_id = w.delivery_id
  WHERE NOT b.is_super_over AND b.match_id IN (SELECT match_id FROM target_m)),
bowl_w AS (
  SELECT match_id, bowler_id AS player_id, COUNT(*) AS wkts,
         SUM(CASE WHEN kind IN ('lbw', 'bowled') THEN 1 ELSE 0 END) AS lbw_bowled
  FROM wk WHERE bowler_credited GROUP BY match_id, bowler_id),
outs AS (
  SELECT match_id, player_out_id AS player_id, COUNT(*) AS outs
  FROM wk WHERE kind NOT IN ('retired hurt', 'retired not out') AND player_out_id IS NOT NULL
  GROUP BY match_id, player_out_id),
field AS (
  SELECT x.match_id, x.player_id, SUM(x.c) AS catches, SUM(x.s) AS stumpings, SUM(x.rd) AS ro_direct,
         SUM(x.ro) AS ro_other
  FROM (
    SELECT match_id, fielder_id AS player_id, 1 AS c, 0 AS s, 0 AS rd, 0 AS ro
      FROM wk WHERE kind = 'caught' AND fielder_id IS NOT NULL
    UNION ALL SELECT match_id, bowler_id, 1, 0, 0, 0 FROM wk WHERE kind = 'caught and bowled'
    UNION ALL SELECT match_id, fielder_id, 0, 1, 0, 0 FROM wk WHERE kind = 'stumped' AND fielder_id IS NOT NULL
    UNION ALL SELECT match_id, fielder_id, 0, 0, 1, 0
      FROM wk WHERE kind = 'run out' AND fielder_id IS NOT NULL AND fielder2_id IS NULL
    UNION ALL SELECT match_id, fielder_id, 0, 0, 0, 1
      FROM wk WHERE kind = 'run out' AND fielder_id IS NOT NULL AND fielder2_id IS NOT NULL
    UNION ALL SELECT match_id, fielder2_id, 0, 0, 0, 1 FROM wk WHERE kind = 'run out' AND fielder2_id IS NOT NULL
  ) x
  GROUP BY x.match_id, x.player_id),
maidens AS (
  SELECT o.match_id, o.bowler_id AS player_id, COUNT(*) AS maidens FROM (
    SELECT b.match_id, b.innings_id, b.over_no, MIN(b.bowler_id) AS bowler_id
    FROM core_ball b
    WHERE NOT b.is_super_over AND b.match_id IN (SELECT match_id FROM target_m)
    GROUP BY b.match_id, b.innings_id, b.over_no
    HAVING COUNT(DISTINCT b.bowler_id) = 1 AND SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) = 6
       AND SUM(b.bowler_runs) = 0) o
  GROUP BY o.match_id, o.bowler_id),
comp AS (
  SELECT t.match_id, t.player_id, t.team_id, t.match_date, p.scorecard_name AS name, r.role, r.prior_matches,
         COALESCE(pm.bat_runs, 0) AS bat_runs, COALESCE(pm.bat_balls, 0) AS bat_balls,
         COALESCE(pm.bat_fours, 0) AS bat_fours, COALESCE(pm.bat_sixes, 0) AS bat_sixes,
         COALESCE(o.outs, 0) AS outs,
         COALESCE(pm.bowl_balls, 0) AS bowl_balls, COALESCE(pm.bowl_runs, 0) AS bowl_runs,
         COALESCE(bw.wkts, 0) AS wkts, COALESCE(bw.lbw_bowled, 0) AS lbw_bowled,
         COALESCE(md.maidens, 0) AS maidens,
         COALESCE(f.catches, 0) AS catches, COALESCE(f.stumpings, 0) AS stumpings,
         COALESCE(f.ro_direct, 0) AS ro_direct, COALESCE(f.ro_other, 0) AS ro_other
  FROM target t
  JOIN core_player_match pm ON pm.match_id = t.match_id AND pm.player_id = t.player_id
  JOIN role r ON r.match_id = t.match_id AND r.player_id = t.player_id
  LEFT JOIN core_player p ON p.player_id = t.player_id
  LEFT JOIN outs o ON o.match_id = t.match_id AND o.player_id = t.player_id
  LEFT JOIN bowl_w bw ON bw.match_id = t.match_id AND bw.player_id = t.player_id
  LEFT JOIN maidens md ON md.match_id = t.match_id AND md.player_id = t.player_id
  LEFT JOIN field f ON f.match_id = t.match_id AND f.player_id = t.player_id)"""


def role_params(rules: dict) -> dict:
    r = rules["roles"]
    return {"r_bowl_min_balls": r["bowl_min_balls_per_match"], "r_ar_min_balls": r["ar_min_balls_per_match"],
            "r_low_from": r["low_order_avg_position_from"]}


# ---------------------------------------------------------------- scoring

def _bands_case(num: str, den: str, bands: list[dict], prefix: str, params: dict) -> str:
    """CASE over value bands. value = num / den; `value OP x` is written `num OP x * den` (no division)."""
    whens = []
    for i, band in enumerate(bands):
        conds = []
        for key, limit in band.items():
            if key == "points":
                continue
            name = f"{prefix}{i}_{key}"
            params[name] = limit
            conds.append(f"{num} {BAND_OPS[key]} :{name} * {den}")
        params[f"{prefix}{i}_pts"] = band["points"]
        whens.append(f"WHEN {' AND '.join(conds)} THEN :{prefix}{i}_pts")
    return f"CASE {' '.join(whens)} ELSE 0 END"


def _steps_case(col: str, steps: list[dict], key: str, prefix: str, params: dict) -> str:
    whens = []
    for i, step in enumerate(steps):  # highest step first (rules.check_rules makes sure)
        params[f"{prefix}{i}_min"] = step[key]
        params[f"{prefix}{i}_pts"] = step["points"]
        whens.append(f"WHEN {col} >= :{prefix}{i}_min THEN :{prefix}{i}_pts")
    return f"CASE {' '.join(whens)} ELSE 0 END"


def _roles_in(roles: list[str], prefix: str, params: dict) -> str:
    if not roles:
        return "FALSE"
    names = []
    for i, role in enumerate(roles):
        params[f"{prefix}{i}"] = role
        names.append(f":{prefix}{i}")
    return f"role IN ({', '.join(names)})"


def score_select(rules: dict, source: str = "comp") -> tuple[str, dict]:
    """SELECT with each point part and the total, over a source that has the count columns and `role`."""
    p = rules["points"]
    prm: dict = {}
    for key in ("in_xi", "run", "four_bonus", "six_bonus", "duck", "wicket", "lbw_bowled_bonus", "maiden", "catch",
                "stumping", "run_out_direct", "run_out_other"):
        prm[f"r_{key}"] = p[key]
    prm["r_catch_bonus_min"] = p["catch_bonus"]["min_catches"]
    prm["r_catch_bonus"] = p["catch_bonus"]["points"]
    prm["r_eco_min"] = p["economy"]["min_legal_balls"]
    prm["r_sr_min"] = p["strike_rate"]["min_balls_faced"]
    duck_exempt = _roles_in(p["duck_exempt_roles"], "r_duck_ex", prm)
    sr_exempt = _roles_in(p["strike_rate"].get("exempt_roles", []), "r_sr_ex", prm)
    parts = {
        "pts_xi": ":r_in_xi",
        "pts_runs": "bat_runs * :r_run + bat_fours * :r_four_bonus + bat_sixes * :r_six_bonus",
        "pts_milestone": _steps_case("bat_runs", p["run_milestones"], "min_runs", "r_ms", prm),
        "pts_duck": f"CASE WHEN outs > 0 AND bat_runs = 0 AND NOT ({duck_exempt}) THEN :r_duck ELSE 0 END",
        "pts_wickets": "wkts * :r_wicket + lbw_bowled * :r_lbw_bowled_bonus",
        "pts_haul": _steps_case("wkts", p["wicket_hauls"], "min_wickets", "r_haul", prm),
        "pts_maiden": "maidens * :r_maiden",
        "pts_economy": (f"CASE WHEN bowl_balls >= :r_eco_min THEN "
                        f"{_bands_case('bowl_runs * 6', 'bowl_balls', p['economy']['bands'], 'r_eco', prm)} "
                        f"ELSE 0 END"),
        "pts_strike_rate": (f"CASE WHEN bat_balls >= :r_sr_min AND NOT ({sr_exempt}) THEN "
                            f"{_bands_case('bat_runs * 100', 'bat_balls', p['strike_rate']['bands'], 'r_sr', prm)} "
                            f"ELSE 0 END"),
        "pts_fielding": ("catches * :r_catch + CASE WHEN catches >= :r_catch_bonus_min THEN :r_catch_bonus ELSE 0 END"
                         " + stumpings * :r_stumping + ro_direct * :r_run_out_direct + ro_other * :r_run_out_other"),
    }
    assert tuple(parts) == POINT_PARTS
    inner = ",\n       ".join(f"CAST({expr} AS INTEGER) AS {name}" for name, expr in parts.items())
    total = " + ".join(f"s.{name}" for name in POINT_PARTS)
    sql = f"SELECT s.*, {total} AS total FROM (\n  SELECT {source}.*,\n       {inner}\n  FROM {source}) s"
    return sql, prm


# ---------------------------------------------------------------- queries

def match_points(match_ids, *, rules: dict | None = None, wh: Warehouse | None = None) -> list[dict]:
    """Points for every player in the match player list of each match. One row for each player and match."""
    rules = rules or load_rules()
    wh = wh or page_warehouse()
    ids_sql, ids_prm = in_list("m", match_ids)
    target = ("SELECT pm.match_id, pm.player_id, pm.team_id, pm.match_date FROM core_player_match pm "
              f"WHERE pm.match_id IN ({ids_sql})")
    score, score_prm = score_select(rules)
    sql = _base_sql(target, rules["roles"]["window_matches"]) + "\n" + score + \
        "\nORDER BY s.match_id, s.team_id, s.player_id"
    return wh.query(sql, {**ids_prm, **role_params(rules), **score_prm}, timeout_s=30).dicts()


def history_points(player_ids, before: str, last_n: int, *, rules: dict | None = None,
                   wh: Warehouse | None = None) -> list[dict]:
    """Points in each of the last `last_n` matches of each player before the date (all T20 competitions in the data).
    Newest match first for each player. Nothing on or after `before` is read for the scored matches."""
    rules = rules or load_rules()
    wh = wh or page_warehouse()
    ids_sql, ids_prm = in_list("p", player_ids)
    target = f"""SELECT x.match_id, x.player_id, x.team_id, x.match_date FROM (
    SELECT pm.match_id, pm.player_id, pm.team_id, pm.match_date,
           ROW_NUMBER() OVER (PARTITION BY pm.player_id ORDER BY pm.match_date DESC, pm.match_id DESC) AS rn
    FROM core_player_match pm WHERE pm.player_id IN ({ids_sql}) AND pm.match_date < :before) x
  WHERE x.rn <= :last_n"""
    score, score_prm = score_select(rules)
    sql = (_base_sql(target, rules["roles"]["window_matches"]) + "\n" + score
           + "\nORDER BY s.player_id, s.match_date DESC, s.match_id DESC")
    prm = {**ids_prm, "before": before, "last_n": int(last_n), **role_params(rules), **score_prm}
    return wh.query(sql, prm, timeout_s=30).dicts()


def roles_as_of(player_ids, before: str, *, rules: dict | None = None, wh: Warehouse | None = None) -> dict[int, dict]:
    """The Crease role of each player for a match on `before`, from his last matches before that date.
    A player with no match before the date is not in the result (role BAT, see rules)."""
    rules = rules or load_rules()
    wh = wh or page_warehouse()
    ids_sql, ids_prm = in_list("p", player_ids)
    w = int(rules["roles"]["window_matches"])
    sql = f"""
WITH who AS (SELECT DISTINCT player_id FROM core_player_match WHERE player_id IN ({ids_sql})),
{_hist_ctes(" AND pm.match_date < :before")}lastn AS (
  SELECT h.*, ROW_NUMBER() OVER (PARTITION BY h.player_id ORDER BY h.match_date DESC, h.match_id DESC) AS rn
  FROM hist2 h),
roll AS (
  SELECT player_id, COUNT(*) AS prior_matches, COALESCE(SUM(bowl_balls), 0) AS prior_balls,
         COALESCE(SUM(bat_pos), 0) AS pos_sum, COUNT(bat_pos) AS pos_count, COALESCE(MAX(kept), 0) AS prior_kept
  FROM lastn WHERE rn <= {w} GROUP BY player_id)
SELECT player_id, prior_matches, prior_balls, pos_sum, pos_count, prior_kept,
{ROLE_CASE}FROM roll"""
    rows = wh.query(sql, {**ids_prm, "before": before, **role_params(rules)}, timeout_s=30).dicts()
    return {r["player_id"]: r for r in rows}


def match_counts(player_ids, before: str, *, wh: Warehouse | None = None) -> dict[int, dict]:
    """For each player: matches before the date (all T20 in the data), the last match date and its competition."""
    wh = wh or page_warehouse()
    ids_sql, ids_prm = in_list("p", player_ids)
    rows = wh.query(f"""
SELECT x.player_id, x.n_matches, x.last_match_date, x.competition_id AS last_competition_id,
       c.name AS last_competition FROM (
  SELECT pm.player_id, pm.competition_id, pm.match_date AS last_match_date,
         COUNT(*) OVER (PARTITION BY pm.player_id) AS n_matches,
         ROW_NUMBER() OVER (PARTITION BY pm.player_id ORDER BY pm.match_date DESC, pm.match_id DESC) AS rn
  FROM core_player_match pm WHERE pm.player_id IN ({ids_sql}) AND pm.match_date < :before) x
LEFT JOIN competitions c ON c.competition_id = x.competition_id
WHERE x.rn = 1""", {**ids_prm, "before": before}).dicts()
    return {r["player_id"]: r for r in rows}
