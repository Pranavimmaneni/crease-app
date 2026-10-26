"""Home (F1): the 4 popular stat cards. Fixed definitions, computed live under the current filter.

The players and stats are the 4 cards in docs/mockups/DesktopHome.png. Raw numbers, never "adjusted".
A card has value None when the filter leaves too little data. The UI then shows an empty state.
"""
from psycopg import Connection

from app.filters import Filters
from app.stats import players, rates, venues
from app.stats.rates import VENUE_MIN_BALLS, WEAKEST_GROUP_MIN_BALLS

ABHISHEK_SHARMA, VIRAT_KOHLI, KL_RAHUL, KAGISO_RABADA, SURYAKUMAR_YADAV = 4393, 3374, 3225, 4168, 669
WANKHEDE = 64


def _name(conn: Connection, player_id: int) -> str:
    return conn.execute("SELECT full_name FROM players WHERE player_id = %(pid)s", {"pid": player_id}).fetchone()[
        "full_name"]


def form_card(conn: Connection, f: Filters) -> dict:
    """Strike rate in the last 10 innings vs all innings before them."""
    inns = players.innings_list(conn, ABHISHEK_SHARMA, f)
    last, before = inns[:10], inns[10:]
    last_runs, last_balls = sum(i["runs"] for i in last), sum(i["balls"] for i in last)
    before_runs, before_balls = sum(i["runs"] for i in before), sum(i["balls"] for i in before)
    enough = len(last) == 10 and before_balls > 0
    return {
        "kind": "form", "player_id": ABHISHEK_SHARMA, "player": _name(conn, ABHISHEK_SHARMA),
        "label": "strike rate in his last 10 innings",
        "value": rates.strike_rate(last_runs, last_balls) if enough else None,
        "balls": last_balls,
        "compare_label": "before that",
        "compare_value": rates.strike_rate(before_runs, before_balls) if enough else None,
        "compare_balls": before_balls,
    }


def weak_spot_card(conn: Connection, f: Filters) -> dict:
    """Strike rate against his weakest bowling group (60+ balls) vs his overall strike rate."""
    cells = players._batting_cells(conn, VIRAT_KOHLI, f)
    overall = players._sum(cells, "runs", "balls")
    weakest = players.weakest(players.batting_groups(cells), WEAKEST_GROUP_MIN_BALLS)
    return {
        "kind": "weak_spot", "player_id": VIRAT_KOHLI, "player": _name(conn, VIRAT_KOHLI),
        "label": f"against {weakest['bowling_group'].lower()}" if weakest else None,
        "value": weakest["strike_rate"] if weakest else None,
        "balls": weakest["balls"] if weakest else 0,
        "compare_label": "overall",
        "compare_value": rates.strike_rate(overall["runs"], overall["balls"]),
        "compare_balls": overall["balls"],
    }


def bowler_edge_card(conn: Connection, f: Filters) -> dict:
    """Balls per dismissal against one bowler vs against everyone."""
    h2h = players.head_to_head(conn, f, batter_id=KL_RAHUL, limit=10_000)
    vs = next((r for r in h2h if r["player_id"] == KAGISO_RABADA), None)
    cells = players._batting_cells(conn, KL_RAHUL, f)
    overall = players._sum(cells, "balls", "outs")
    return {
        "kind": "bowler_edge", "player_id": KL_RAHUL, "player": _name(conn, KL_RAHUL),
        "bowler_id": KAGISO_RABADA, "bowler": _name(conn, KAGISO_RABADA),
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
        {"pid": SURYAKUMAR_YADAV, "vid": WANKHEDE, **f.params()},
    ).fetchone()
    row = {k: v or 0 for k, v in row.items()}
    enough = row["balls_here"] >= VENUE_MIN_BALLS and row["balls_else"] >= VENUE_MIN_BALLS
    venue_name = venues.venue_name(conn, WANKHEDE)
    return {
        "kind": "venue", "player_id": SURYAKUMAR_YADAV, "player": _name(conn, SURYAKUMAR_YADAV),
        "venue_id": WANKHEDE, "venue": venue_name,
        "label": f"strike rate at {venue_name}",
        "value": rates.strike_rate(row["runs_here"], row["balls_here"]) if enough else None,
        "balls": row["balls_here"],
        "compare_label": "elsewhere",
        "compare_value": rates.strike_rate(row["runs_else"], row["balls_else"]) if enough else None,
        "compare_balls": row["balls_else"],
    }


def cards(conn: Connection, f: Filters) -> dict:
    return {"filters": f.label(),
            "cards": [form_card(conn, f), weak_spot_card(conn, f), bowler_edge_card(conn, f), venue_card(conn, f)]}
