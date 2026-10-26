"""Matchups (F5): batter vs bowling group by phase (heat grid), and head to head vs single bowlers."""
from psycopg import Connection

from app.filters import Filters
from app.stats import players, rates
from app.stats.rates import GROUPS, LOW_SAMPLE_BALLS, PHASES, UNKNOWN_GROUP, WEAKEST_GROUP_MIN_BALLS


def batter_matchups(conn: Connection, batter_id: int, f: Filters) -> dict:
    cells = players._batting_cells(conn, batter_id, f)
    keys = ("balls", "runs", "outs")
    overall = players._sum(cells, *keys)
    grid = []
    for group in GROUPS + [UNKNOWN_GROUP]:
        for phase, name in PHASES.items():
            here = players._sum([c for c in cells if c["bowling_group"] == group and c["phase"] == phase], *keys)
            grid.append({"bowling_group": group, "phase": phase, "phase_name": name, **here,
                         "strike_rate": rates.strike_rate(here["runs"], here["balls"]),
                         "low_sample": here["balls"] < LOW_SAMPLE_BALLS})
    # Heat grid highlight: the weakest known cell with 30+ balls (docs/design.md, "Heat grid").
    eligible = [c for c in grid if c["bowling_group"] != UNKNOWN_GROUP and not c["low_sample"]]
    groups = players.batting_groups(cells)
    return {
        "batter_id": batter_id,
        "filters": f.label(),
        "overall": {**overall, "strike_rate": rates.strike_rate(overall["runs"], overall["balls"])},
        "grid": grid,
        "weakest_cell": min(eligible, key=lambda c: (c["strike_rate"], -c["balls"]), default=None),
        "weakest_group": players.weakest(groups, WEAKEST_GROUP_MIN_BALLS),
        "unknown_style_balls": sum(c["balls"] for c in grid if c["bowling_group"] == UNKNOWN_GROUP),
        "head_to_head": players.head_to_head(conn, f, batter_id=batter_id),
    }
