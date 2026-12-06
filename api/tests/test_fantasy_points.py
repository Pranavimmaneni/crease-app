"""W-11: fantasy points by SQL from rules_v1.json, and the Crease role rule.

1. Rules file: it loads, and the check refuses bad files.
2. Rule edges (no warehouse): the SQL scorer, run on rows in an in-memory DuckDB, and the Python scorer
   (rules.score_row) give the points that the rules table gives, at each band edge.
3. Real matches (warehouse): 3 past BBL 15 matches x 22 players. The product SQL (points.match_points) must
   equal a separate count from the raw tables (deliveries, innings, wickets, match_players), done in plain Python
   loops with its own role rule code. The totals are also frozen below, so a change in the rules or the SQL that
   moves a number makes the test fail. Teammates check 4 players by hand (collab/review/fantasy_check.md).
4. No model client in app/fantasy.
"""
from __future__ import annotations

import ast
import copy
from collections import defaultdict
from pathlib import Path

import duckdb
import pytest

from app.data.sqltext import to_backend_params
from app.fantasy.points import in_list, match_points, score_select
from app.fantasy.rules import (COMPONENTS, POINT_PARTS, RulesError, check_rules, load_rules, role_from_counts,
                               rules_label, score_row)
from tests.warehouse_fixture import needs_warehouse, warehouse

RULES = load_rules()

# ---------------------------------------------------------------- 1. rules file


def test_rules_file_loads_with_plan_values():
    p = RULES["points"]
    assert RULES["version"] == "rules_v1"
    assert (p["in_xi"], p["run"], p["four_bonus"], p["six_bonus"]) == (4, 1, 1, 2)
    assert [(s["min_runs"], s["points"]) for s in p["run_milestones"]] == [(100, 16), (50, 8), (30, 4)]
    assert (p["duck"], p["wicket"], p["lbw_bowled_bonus"], p["maiden"], p["catch"]) == (-2, 25, 8, 12, 8)
    assert [(s["min_wickets"], s["points"]) for s in p["wicket_hauls"]] == [(5, 16), (4, 8), (3, 4)]
    assert (p["stumping"], p["run_out_direct"], p["run_out_other"]) == (12, 12, 6)
    assert RULES["multipliers"] == {"captain": 2, "vice_captain": 1.5}
    assert RULES["team"]["role_limits"] == {"WK": [1, 4], "BAT": [3, 6], "AR": [1, 4], "BOWL": [3, 6]}
    assert RULES["team"]["max_per_side"] == 7
    assert RULES["source_url"].startswith("https://")


def test_rules_label_says_not_checked_until_a_teammate_checks():
    assert "not checked" in rules_label(RULES)
    checked = {**RULES, "checked_on": "2026-12-07", "checked_by": "Parth"}
    assert rules_label(checked) == "Points: Dream11-style T20, checked 2026-12-07 by Parth"


@pytest.mark.parametrize("change", [
    lambda r: r["points"].pop("wicket"),
    lambda r: r["points"].__setitem__("maiden", "12"),
    lambda r: r["points"]["economy"]["bands"].append({"points": 3}),
    lambda r: r["points"]["economy"]["bands"].append({"between": 5, "points": 3}),
    lambda r: r["points"]["run_milestones"].reverse(),
    lambda r: r["points"].__setitem__("duck_exempt_roles", ["BOWLER"]),
])
def test_bad_rules_are_refused(change):
    bad = copy.deepcopy(RULES)
    change(bad)
    with pytest.raises(RulesError):
        check_rules(bad)


def test_unknown_or_unsafe_rules_version_is_refused():
    for name in ("rules_v9", "../rules_v1", "rules_v1.json"):
        with pytest.raises(RulesError):
            load_rules(name)


# ---------------------------------------------------------------- 2. rule edges

def zero(**kw) -> dict:
    row = {k: 0 for k in COMPONENTS}
    row.update(kw)
    return row


# (name, role, counts, the part to look at, points that the rules table gives)
EDGES = [
    ("in XI only", "BAT", zero(), "total", 4),
    ("29 runs: no milestone", "BAT", zero(bat_runs=29, bat_balls=29), "pts_milestone", 0),
    ("30 runs", "BAT", zero(bat_runs=30, bat_balls=30), "pts_milestone", 4),
    ("49 runs", "BAT", zero(bat_runs=49, bat_balls=40), "pts_milestone", 4),
    ("50 runs: highest step only", "BAT", zero(bat_runs=50, bat_balls=40), "pts_milestone", 8),
    ("100 runs", "BAT", zero(bat_runs=100, bat_balls=60), "pts_milestone", 16),
    ("runs, fours and sixes", "BAT", zero(bat_runs=40, bat_balls=30, bat_fours=3, bat_sixes=2), "pts_runs", 47),
    ("duck BAT", "BAT", zero(bat_balls=1, outs=1), "pts_duck", -2),
    ("duck WK", "WK", zero(bat_balls=3, outs=1), "pts_duck", -2),
    ("duck AR", "AR", zero(bat_balls=3, outs=1), "pts_duck", -2),
    ("duck BOWL: none", "BOWL", zero(bat_balls=3, outs=1), "pts_duck", 0),
    ("duck run out with no ball faced", "BAT", zero(outs=1), "pts_duck", -2),
    ("0 not out: no duck", "BAT", zero(bat_balls=4), "pts_duck", 0),
    ("1 wicket", "BOWL", zero(wkts=1), "pts_wickets", 25),
    ("2 wickets, 1 lbw/bowled", "BOWL", zero(wkts=2, lbw_bowled=1), "pts_wickets", 58),
    ("2 wickets: no haul", "BOWL", zero(wkts=2), "pts_haul", 0),
    ("3 wickets", "BOWL", zero(wkts=3), "pts_haul", 4),
    ("4 wickets", "BOWL", zero(wkts=4), "pts_haul", 8),
    ("5 wickets: highest step only", "BOWL", zero(wkts=5), "pts_haul", 16),
    ("6 wickets", "BOWL", zero(wkts=6), "pts_haul", 16),
    ("2 maidens", "BOWL", zero(maidens=2), "pts_maiden", 24),
    ("2 catches", "BAT", zero(catches=2), "pts_fielding", 16),
    ("3 catches + bonus", "BAT", zero(catches=3), "pts_fielding", 28),
    ("stumping", "WK", zero(stumpings=1), "pts_fielding", 12),
    ("direct run out", "BAT", zero(ro_direct=1), "pts_fielding", 12),
    ("run out, 2 fielders", "BAT", zero(ro_other=2), "pts_fielding", 12),
    # economy = runs x 6 / legal balls; minimum 12 legal balls
    ("11 balls: no economy points", "BOWL", zero(bowl_balls=11, bowl_runs=0), "pts_economy", 0),
    ("economy 4.5", "BOWL", zero(bowl_balls=24, bowl_runs=18), "pts_economy", 6),
    ("economy 5.0", "BOWL", zero(bowl_balls=24, bowl_runs=20), "pts_economy", 4),
    ("economy 5.75", "BOWL", zero(bowl_balls=24, bowl_runs=23), "pts_economy", 4),
    ("economy 6.0", "BOWL", zero(bowl_balls=24, bowl_runs=24), "pts_economy", 2),
    ("economy 7.0", "BOWL", zero(bowl_balls=24, bowl_runs=28), "pts_economy", 2),
    ("economy 7.25", "BOWL", zero(bowl_balls=24, bowl_runs=29), "pts_economy", 0),
    ("economy 9.75", "BOWL", zero(bowl_balls=24, bowl_runs=39), "pts_economy", 0),
    ("economy 10.0", "BOWL", zero(bowl_balls=24, bowl_runs=40), "pts_economy", -2),
    ("economy 11.0", "BOWL", zero(bowl_balls=24, bowl_runs=44), "pts_economy", -2),
    ("economy 11.25", "BOWL", zero(bowl_balls=24, bowl_runs=45), "pts_economy", -4),
    ("economy 12.0", "BOWL", zero(bowl_balls=24, bowl_runs=48), "pts_economy", -4),
    ("economy 12.25", "BOWL", zero(bowl_balls=24, bowl_runs=49), "pts_economy", -6),
    ("economy 13 (26 runs off 12 balls)", "BOWL", zero(bowl_balls=12, bowl_runs=26), "pts_economy", -6),
    # strike rate = runs x 100 / balls; minimum 10 balls; BOWL gets none
    ("9 balls: no SR points", "BAT", zero(bat_runs=0, bat_balls=9), "pts_strike_rate", 0),
    ("SR 180", "BAT", zero(bat_runs=18, bat_balls=10), "pts_strike_rate", 6),
    ("SR 170", "BAT", zero(bat_runs=17, bat_balls=10), "pts_strike_rate", 4),
    ("SR 150", "BAT", zero(bat_runs=15, bat_balls=10), "pts_strike_rate", 2),
    ("SR 130", "BAT", zero(bat_runs=13, bat_balls=10), "pts_strike_rate", 2),
    ("SR 120", "BAT", zero(bat_runs=12, bat_balls=10), "pts_strike_rate", 0),
    ("SR 70", "BAT", zero(bat_runs=7, bat_balls=10), "pts_strike_rate", -2),
    ("SR 60", "BAT", zero(bat_runs=6, bat_balls=10), "pts_strike_rate", -2),
    ("SR 55", "BAT", zero(bat_runs=11, bat_balls=20), "pts_strike_rate", -4),
    ("SR 50", "BAT", zero(bat_runs=5, bat_balls=10), "pts_strike_rate", -4),
    ("SR 40", "BAT", zero(bat_runs=4, bat_balls=10), "pts_strike_rate", -6),
    ("SR 40, BOWL: none", "BOWL", zero(bat_runs=4, bat_balls=10), "pts_strike_rate", 0),
    ("SR 69.23 (9 off 13)", "AR", zero(bat_runs=9, bat_balls=13), "pts_strike_rate", -2),
]


def sql_scores(rows: list[tuple[str, dict]]) -> list[dict]:
    """Run the product score SQL on rows in an in-memory DuckDB (integer division on, as in the warehouse)."""
    con = duckdb.connect(":memory:")
    con.execute("SET integer_division = true")
    cols = ["role", *COMPONENTS]
    values = ", ".join("(" + ", ".join(["?"] * len(cols)) + ")" for _ in rows)
    flat = [v for role, c in rows for v in (role, *[c[k] for k in COMPONENTS])]
    con.execute(f"CREATE TABLE comp_in ({', '.join(c + (' VARCHAR' if c == 'role' else ' BIGINT') for c in cols)})")
    con.execute(f"INSERT INTO comp_in VALUES {values}", flat)
    sql, prm = score_select(RULES, source="comp_in")
    cur = con.execute(to_backend_params(sql, "duckdb"), prm)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


@pytest.mark.parametrize("name,role,counts,part,points", EDGES, ids=[e[0] for e in EDGES])
def test_python_scorer_rule_edges(name, role, counts, part, points):
    assert score_row(counts, role, RULES)[part] == points


def test_sql_scorer_rule_edges_equal_python_scorer():
    got = sql_scores([(role, counts) for _, role, counts, _, _ in EDGES])
    for (name, role, counts, part, points), row in zip(EDGES, got):
        py = score_row(counts, role, RULES)
        assert row[part] == points, name
        assert {k: row[k] for k in (*POINT_PARTS, "total")} == py, name


@pytest.mark.parametrize("counts,role", [
    ((0, 0, 0, 0, 0), "BAT"),          # no match before the date
    ((10, 0, 0, 0, 1), "WK"),          # kept in 1 of the last 10
    ((10, 240, 90, 10, 0), "BOWL"),    # 4 overs a match, bats 9
    ((10, 240, 0, 0, 0), "BOWL"),      # 4 overs a match, did not bat
    ((10, 120, 75, 10, 0), "BOWL"),    # 2 overs a match, average position 7.5 = low order
    ((10, 119, 90, 10, 0), "BAT"),     # 1.98 overs a match, bats 9: not BOWL, not AR
    ((10, 240, 50, 10, 0), "AR"),      # 4 overs a match, bats 5
    ((10, 90, 74, 10, 0), "AR"),       # 1.5 overs a match, average position 7.4
    ((10, 89, 30, 10, 0), "BAT"),      # under 1.5 overs a match
    ((10, 300, 40, 10, 1), "WK"),      # keeper first
])
def test_role_rule(counts, role):
    assert role_from_counts(*counts, RULES) == role


def test_in_list_binds_whole_numbers_only():
    sql, prm = in_list("m", [5, "6"])
    assert sql == ":m0, :m1" and prm == {"m0": 5, "m1": 6}
    with pytest.raises(ValueError):
        in_list("m", ["5; DROP TABLE x"])
    with pytest.raises(ValueError):
        in_list("m", [])


# ---------------------------------------------------------------- 3. real matches: hand count from raw tables

# BBL 15 (2025-26). 5470 Perth Scorchers v Melbourne Renegades (the BBL 16 opener teams): maiden, stumping,
# run outs with 2 fielders, 3 catches, BOWL ducks. 5437 Sydney Sixers v Sydney Thunder: 5-wicket haul, stumping.
# 5431 Melbourne Renegades v Brisbane Heat: a hundred, a direct run out, a duck, economy above 12.
MATCHES = (5470, 5437, 5431)

# Frozen totals (match_id: {player_id: points}), made by hand_count() below on data v2 (freeze 2), 5 Dec 2026.
# Past matches do not change (data is added, never rebuilt). But a role uses the 10 matches before the date: if a
# data version adds an older match of one of these players, a role (and so duck or strike-rate points) can change.
# Then compare with hand_count() again before you change a number here.
FROZEN_TOTALS: dict[int, dict[int, int]] = {
    5470: {22: 13, 436: 114, 574: 31, 627: 41, 1029: 61, 1340: 43, 1386: 4, 1463: 15, 1551: 14, 1596: 71, 1617: 49,
           2208: 36, 2387: 33, 2767: 47, 3488: 24, 3508: 58, 4084: 6, 4238: 62, 4305: 22, 4775: 74, 5725: 36,
           5747: 49},
    5437: {517: 18, 1090: 14, 1223: 52, 1226: 138, 1242: 7, 1306: 14, 1823: 20, 1949: 2, 2033: 94, 2714: 20,
           3080: 81, 3152: 95, 3545: 56, 3876: 45, 4361: 88, 4567: 13, 4860: 19, 4942: 6, 5015: 43, 5058: 5,
           5458: 46, 5566: 158},
    5431: {82: 2, 436: 62, 689: 28, 788: 68, 934: 86, 1029: 10, 1244: -2, 1283: 32, 1534: -2, 1551: 149, 1596: 27,
           1617: 62, 2059: 29, 2208: 23, 3488: 29, 3508: 95, 3946: 86, 4238: 86, 4897: 4, 5233: 22, 5421: 89,
           5449: 27},
}


def _hand_roles(wh, match_id: int, match_date: str, players: list[int], window: int) -> dict[int, str]:
    """The role rule in plain Python from raw tables: the `window` matches of each player before this match."""
    ids_sql, ids_prm = in_list("p", players)
    hist = wh.query(
        f"SELECT mp.player_id, mp.match_id, m.match_date FROM match_players mp JOIN matches m "
        f"ON m.match_id = mp.match_id WHERE mp.player_id IN ({ids_sql})", ids_prm).rows
    before: dict[int, list] = defaultdict(list)
    for pid, mid, date in hist:
        if (str(date), mid) < (match_date, match_id):
            before[pid].append((str(date), mid))
    last = {pid: [mid for _, mid in sorted(rows)[-window:]] for pid, rows in before.items()}
    all_m = sorted({m for ms in last.values() for m in ms})
    balls_by = defaultdict(int)       # (match, bowler) -> legal balls
    first_seen: dict[tuple, dict] = defaultdict(dict)  # (match, innings) -> player -> key
    keepers = set()
    if all_m:
        m_sql, m_prm = in_list("h", all_m)
        for mid, inn, over, seq, bat, ns, bowl, wides, noballs in wh.query(
                f"SELECT d.match_id, d.innings_id, d.over_no, d.ball_seq, d.batter_id, d.non_striker_id, d.bowler_id,"
                f" d.wides, d.noballs FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id "
                f"WHERE d.match_id IN ({m_sql}) AND NOT i.is_super_over", m_prm).rows:
            if wides == 0 and noballs == 0:
                balls_by[(mid, bowl)] += 1
            seen = first_seen[(mid, inn)]
            for pid, key in ((bat, (over, seq, 0)), (ns, (over, seq, 1))):
                if pid is not None and (pid not in seen or key < seen[pid]):
                    seen[pid] = key
        for mid, k1, k2 in wh.query(f"SELECT match_id, team1_keeper_id, team2_keeper_id FROM core_match_context "
                                    f"WHERE match_id IN ({m_sql})", m_prm).rows:
            keepers.update({(mid, k1), (mid, k2)})
    position: dict[tuple, int] = {}
    for (mid, _), seen in first_seen.items():
        for pos, pid in enumerate(sorted(seen, key=seen.get), start=1):
            position[(mid, pid)] = min(pos, position.get((mid, pid), 99))
    roles = {}
    for pid in players:
        ms = last.get(pid, [])
        pos = [position[(m, pid)] for m in ms if (m, pid) in position]
        roles[pid] = role_from_counts(len(ms), sum(balls_by[(m, pid)] for m in ms), sum(pos), len(pos),
                                      int(any((m, pid) in keepers for m in ms)), RULES)
    return roles


def hand_count(wh, match_id: int) -> dict[int, dict]:
    """Counts and points for each player of one match, from the raw tables, in plain Python."""
    players = wh.query("SELECT player_id FROM match_players WHERE match_id = :m", {"m": match_id}).rows
    date = str(wh.query("SELECT match_date FROM matches WHERE match_id = :m", {"m": match_id}).scalar())
    c = {pid: zero() for (pid,) in players}
    balls = wh.query(
        "SELECT d.delivery_id, d.innings_id, d.over_no, d.batter_id, d.bowler_id, d.runs_batter, d.wides, d.noballs,"
        " d.is_four, d.is_six FROM deliveries d JOIN innings i ON i.innings_id = d.innings_id "
        "WHERE d.match_id = :m AND NOT i.is_super_over", {"m": match_id}).rows
    overs: dict[tuple, list] = defaultdict(list)
    bowler_of = {}
    for did, inn, over, bat, bowl, rb, wides, noballs, four, six in balls:
        bowler_of[did] = bowl
        if bat in c:
            c[bat]["bat_runs"] += rb
            c[bat]["bat_balls"] += wides == 0
            c[bat]["bat_fours"] += bool(four)
            c[bat]["bat_sixes"] += bool(six)
        conceded = rb + wides + noballs
        legal = wides == 0 and noballs == 0
        if bowl in c:
            c[bowl]["bowl_balls"] += legal
            c[bowl]["bowl_runs"] += conceded
        overs[(inn, over)].append((bowl, legal, conceded))
    for over in overs.values():
        bowlers = {b for b, _, _ in over}
        if len(bowlers) == 1 and sum(lg for _, lg, _ in over) == 6 and sum(r for _, _, r in over) == 0:
            b = bowlers.pop()
            if b in c:
                c[b]["maidens"] += 1
    bowler_kinds = {"caught", "bowled", "lbw", "caught and bowled", "stumped", "hit wicket"}
    for did, out, kind, f1, f2 in wh.query(
            "SELECT w.delivery_id, w.player_out_id, w.kind, w.fielder_id, w.fielder2_id FROM wickets w "
            "JOIN deliveries d ON d.delivery_id = w.delivery_id JOIN innings i ON i.innings_id = d.innings_id "
            "WHERE d.match_id = :m AND NOT i.is_super_over", {"m": match_id}).rows:
        bowl = bowler_of[did]
        add = lambda pid, key: c[pid].__setitem__(key, c[pid][key] + 1) if pid in c else None  # noqa: E731
        if kind not in ("retired hurt", "retired not out"):
            add(out, "outs")
        if kind in bowler_kinds:
            add(bowl, "wkts")
            if kind in ("lbw", "bowled"):
                add(bowl, "lbw_bowled")
        if kind == "caught":
            add(f1, "catches")
        elif kind == "caught and bowled":
            add(bowl, "catches")
        elif kind == "stumped":
            add(f1, "stumpings")
        elif kind == "run out" and f1 is not None:
            if f2 is None:
                add(f1, "ro_direct")
            else:
                add(f1, "ro_other")
                add(f2, "ro_other")
    roles = _hand_roles(wh, match_id, date, list(c), RULES["roles"]["window_matches"])
    return {pid: {**counts, "role": roles[pid], **score_row(counts, roles[pid], RULES)} for pid, counts in c.items()}


@needs_warehouse
def test_three_matches_22_players_equal_hand_count():
    wh = warehouse()
    rows = match_points(MATCHES, wh=wh)
    by_match = defaultdict(dict)
    for r in rows:
        by_match[r["match_id"]][r["player_id"]] = r
    assert sorted(by_match) == sorted(MATCHES)
    checked = 0
    for mid in MATCHES:
        hand = hand_count(wh, mid)
        assert len(hand) == 22 and len(by_match[mid]) == 22, mid
        assert set(hand) == set(by_match[mid])
        for pid, h in hand.items():
            s = by_match[mid][pid]
            for key in (*COMPONENTS, "role", *POINT_PARTS, "total"):
                assert s[key] == h[key], (mid, pid, s["name"], key, s[key], h[key])
            checked += 1
    assert checked == 66


@needs_warehouse
def test_three_matches_cover_the_rare_rules():
    rows = match_points(MATCHES, wh=warehouse())
    assert sum(r["maidens"] for r in rows) >= 1
    assert sum(r["stumpings"] for r in rows) >= 2
    assert sum(r["ro_direct"] for r in rows) >= 1 and sum(r["ro_other"] for r in rows) >= 2
    assert any(r["catches"] >= 3 for r in rows)
    assert any(r["wkts"] >= 5 for r in rows)
    assert any(r["bat_runs"] >= 100 for r in rows)
    assert any(r["pts_duck"] < 0 for r in rows)
    assert any(r["outs"] and r["bat_runs"] == 0 and r["role"] == "BOWL" and r["pts_duck"] == 0 for r in rows)
    assert any(r["pts_economy"] == -6 for r in rows) and any(r["pts_strike_rate"] < 0 for r in rows)
    assert {r["role"] for r in rows} == {"WK", "BAT", "AR", "BOWL"}


@needs_warehouse
def test_frozen_totals():
    rows = match_points(MATCHES, wh=warehouse())
    got = defaultdict(dict)
    for r in rows:
        got[r["match_id"]][r["player_id"]] = r["total"]
    assert dict(got) == FROZEN_TOTALS


@needs_warehouse
def test_super_over_balls_are_not_counted():
    wh = warehouse()
    mid = wh.query("SELECT MIN(match_id) FROM core_ball WHERE is_super_over").scalar()
    rows = match_points([mid], wh=wh)
    hand = hand_count(wh, mid)
    for r in rows:
        assert r["total"] == hand[r["player_id"]]["total"], r["name"]
    so = wh.query("SELECT batter_id, SUM(runs_batter) FROM core_ball WHERE match_id = :m AND is_super_over "
                  "GROUP BY batter_id", {"m": mid}).rows
    normal = wh.query("SELECT batter_id, SUM(runs_batter) FROM core_ball WHERE match_id = :m AND NOT is_super_over "
                      "GROUP BY batter_id", {"m": mid}).rows
    runs = {r["player_id"]: r["bat_runs"] for r in rows}
    assert so and all(runs.get(pid, 0) == dict(normal).get(pid, 0) for pid, _ in so)


# ---------------------------------------------------------------- 4. no model

MODEL_MODULES = ("anthropic", "google", "openai", "app.llm", "app.agents", "app.ask")


def test_no_model_client_in_fantasy_package():
    root = Path(__file__).resolve().parents[1] / "app" / "fantasy"
    files = list(root.rglob("*.py"))
    assert files
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                assert not name.startswith(MODEL_MODULES), f"{path.name} imports {name}"
