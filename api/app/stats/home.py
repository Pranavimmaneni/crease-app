"""Home (F1): the 4 popular stat cards. Fixed definitions, computed live under the current filter.

The players and stats are the 4 cards in docs/mockups/DesktopHome.png. Raw numbers, never "adjusted".
A card has value None when the filter leaves too little data. The UI then shows an empty state.
"""
from typing import NamedTuple

from psycopg import Connection

from app.filters import Filters
from app.stats import players, rates, venues
from app.stats.duck import pages_backend
from app.stats.rates import VENUE_MIN_BALLS, WEAKEST_GROUP_MIN_BALLS

# The two data stores number players and venues differently, so each has its own IDs (checked by name on 10 Dec).
class _Ids(NamedTuple):
    abhishek_sharma: int
    virat_kohli: int
    kl_rahul: int
    kagiso_rabada: int
    suryakumar_yadav: int
    wankhede: int
    featured: list[int]  # Suryakumar, Kohli, Dhoni, Bumrah, Rashid Khan, Russell


_IDS = {
    "postgres": _Ids(4393, 3374, 3225, 4168, 669, 64, [669, 3374, 1323, 1238, 1677, 3410]),
    "duckdb": _Ids(5441, 4196, 4004, 5163, 838, 70, [838, 4196, 1649, 1546, 2089, 4232]),
}


def ids() -> _Ids:
    return _IDS[pages_backend()]


def _name(conn: Connection, player_id: int) -> str:
    return conn.execute("SELECT full_name FROM players WHERE player_id = %(pid)s", {"pid": player_id}).fetchone()[
        "full_name"]


def form_card(conn: Connection, f: Filters) -> dict:
    """Strike rate in the last 10 innings vs all innings before them."""
    inns = players.innings_list(conn, ids().abhishek_sharma, f)
    last, before = inns[:10], inns[10:]
    last_runs, last_balls = sum(i["runs"] for i in last), sum(i["balls"] for i in last)
    before_runs, before_balls = sum(i["runs"] for i in before), sum(i["balls"] for i in before)
    enough = len(last) == 10 and before_balls > 0
    return {
        "kind": "form", "player_id": ids().abhishek_sharma, "player": _name(conn, ids().abhishek_sharma),
        "label": "strike rate in his last 10 innings",
        "value": rates.strike_rate(last_runs, last_balls) if enough else None,
        "balls": last_balls,
        "compare_label": "before that",
        "compare_value": rates.strike_rate(before_runs, before_balls) if enough else None,
        "compare_balls": before_balls,
    }


def weak_spot_card(conn: Connection, f: Filters) -> dict:
    """Strike rate against his weakest bowling group (60+ balls) vs his overall strike rate."""
    cells = players._batting_cells(conn, ids().virat_kohli, f)
    overall = players._sum(cells, "runs", "balls")
    weakest = players.weakest(players.batting_groups(cells), WEAKEST_GROUP_MIN_BALLS)
    return {
        "kind": "weak_spot", "player_id": ids().virat_kohli, "player": _name(conn, ids().virat_kohli),
        "label": f"against {weakest['bowling_group'].lower()}, all overs" if weakest else None,
        "value": weakest["strike_rate"] if weakest else None,
        "balls": weakest["balls"] if weakest else 0,
        "compare_label": "overall",
        "compare_value": rates.strike_rate(overall["runs"], overall["balls"]),
        "compare_balls": overall["balls"],
    }


def bowler_edge_card(conn: Connection, f: Filters) -> dict:
    """Balls per dismissal against one bowler vs against everyone."""
    h2h = players.head_to_head(conn, f, batter_id=ids().kl_rahul, limit=10_000)
    vs = next((r for r in h2h if r["player_id"] == ids().kagiso_rabada), None)
    cells = players._batting_cells(conn, ids().kl_rahul, f)
    overall = players._sum(cells, "balls", "outs")
    return {
        "kind": "bowler_edge", "player_id": ids().kl_rahul, "player": _name(conn, ids().kl_rahul),
        "bowler_id": ids().kagiso_rabada, "bowler": _name(conn, ids().kagiso_rabada),
        "label": "balls per dismissal against Rabada",
        "value": vs["balls_per_out"] if vs else None,
        "balls": vs["balls"] if vs else 0,
        "outs": vs["outs"] if vs else 0,
        "compare_label": "against everyone",
        "compare_value": rates.per(overall["balls"], overall["outs"]),
        "compare_balls": overall["balls"],
    }


def venue_card(conn: Connection, f: Filters) -> dict:
    """Strike rate at one venue vs everywhere else (60+ balls in each)."""
    row = conn.execute(
        f"""
        SELECT SUM(balls_faced) FILTER (WHERE venue_id = %(vid)s) AS balls_here,
               SUM(runs) FILTER (WHERE venue_id = %(vid)s) AS runs_here,
               SUM(balls_faced) FILTER (WHERE venue_id <> %(vid)s) AS balls_else,
               SUM(runs) FILTER (WHERE venue_id <> %(vid)s) AS runs_else
        FROM mv_batter_venue WHERE batter_id = %(pid)s AND {Filters.where()}
        """,
        {"pid": ids().suryakumar_yadav, "vid": ids().wankhede, **f.params()},
    ).fetchone()
    row = {k: v or 0 for k, v in row.items()}
    enough = row["balls_here"] >= VENUE_MIN_BALLS and row["balls_else"] >= VENUE_MIN_BALLS
    venue_name = venues.venue_name(conn, ids().wankhede)
    return {
        "kind": "venue", "player_id": ids().suryakumar_yadav, "player": _name(conn, ids().suryakumar_yadav),
        "venue_id": ids().wankhede, "venue": venue_name,
        "label": f"strike rate at {venue_name}",
        "value": rates.strike_rate(row["runs_here"], row["balls_here"]) if enough else None,
        "balls": row["balls_here"],
        "compare_label": "elsewhere",
        "compare_value": rates.strike_rate(row["runs_else"], row["balls_else"]) if enough else None,
        "compare_balls": row["balls_else"],
    }


# Featured players for Home and the Players tab (PRD default list, approved by Pranav for M3): `featured` in _IDS above.


def featured(conn: Connection, f: Filters) -> dict:
    """Each featured player with one headline stat: strike rate for a batter, economy for a bowler.

    A player is a batter if he has faced more balls than he has bowled (all competitions, all seasons), a bowler
    if he has bowled more. When each count is at least half the other he is an all-rounder, shown with his strike
    rate (a bowler's economy alone hides half his game, e.g. Russell).
    """
    rows = conn.execute(
        f"""
        SELECT p.player_id, p.full_name,
               (SELECT COALESCE(SUM(balls_faced), 0) FROM mv_batter_phase WHERE batter_id = p.player_id)
                   AS career_faced,
               (SELECT COALESCE(SUM(legal_balls), 0) FROM mv_bowler_phase WHERE bowler_id = p.player_id)
                   AS career_bowled,
               (SELECT COALESCE(SUM(runs), 0) FROM mv_batter_phase
                WHERE batter_id = p.player_id AND {Filters.where()}) AS runs,
               (SELECT COALESCE(SUM(balls_faced), 0) FROM mv_batter_phase
                WHERE batter_id = p.player_id AND {Filters.where()}) AS balls_faced,
               (SELECT COALESCE(SUM(runs_conceded), 0) FROM mv_bowler_phase
                WHERE bowler_id = p.player_id AND {Filters.where()}) AS runs_conceded,
               (SELECT COALESCE(SUM(legal_balls), 0) FROM mv_bowler_phase
                WHERE bowler_id = p.player_id AND {Filters.where()}) AS legal_balls
        FROM players p WHERE p.player_id = ANY(%(ids)s)
        """,
        {"ids": ids().featured, **f.params()},
    ).fetchall()
    by_id = {r["player_id"]: r for r in rows}
    out = []
    for pid in ids().featured:
        r = by_id[pid]
        faced, bowled = r["career_faced"], r["career_bowled"]
        allround = min(faced, bowled) * 2 >= max(faced, bowled) > 0
        if allround or faced >= bowled:
            stat = {"role": "all-rounder" if allround else "batter", "stat": "SR", "value": rates.strike_rate(r["runs"], r["balls_faced"]),
                    "balls": r["balls_faced"]}
        else:
            stat = {"role": "bowler", "stat": "ECON", "value": rates.economy(r["runs_conceded"], r["legal_balls"]),
                    "balls": r["legal_balls"]}
        out.append({"player_id": pid, "full_name": r["full_name"], **stat})
    return {"filters": f.label(), "players": out}


def cards(conn: Connection, f: Filters) -> dict:
    return {"filters": f.label(),
            "cards": [form_card(conn, f), weak_spot_card(conn, f), bowler_edge_card(conn, f), venue_card(conn, f)]}
