"""Page endpoints (M2). All read-only, all with bound parameters.

Since 10 Dec 2026 the pages read the DuckDB warehouse (the same data as Ask, the plans and fantasy), through
app/stats/duck.py. PAGES_BACKEND=postgres goes back to the midterm copy on Neon.

Every stat endpoint takes the filters ?comp=IPL&from=2021&to=2024 (see app/filters.py).
"""
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection

from app.filters import Filters, get_filters
from app.stats import home, matchups, players, search, venues
from app.stats.duck import get_pages_conn

router = APIRouter(prefix="/api")


def _player_or_404(conn: Connection, player_id: int) -> dict:
    found = players.profile(conn, player_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Player not found")
    return found


@router.get("/meta")
def meta(conn: Connection = Depends(get_pages_conn)) -> dict:
    """Competitions and their season range, for the filter chips and season picker."""
    comps = conn.execute(
        """
        SELECT c.short_name AS comp, c.name, MIN(m.season) AS first_season, MAX(m.season) AS last_season,
               COUNT(*) AS matches
        FROM competitions c JOIN matches m ON m.competition_id = c.competition_id
        GROUP BY c.competition_id, c.short_name, c.name ORDER BY c.competition_id
        """
    ).fetchall()
    pages = conn.execute("SELECT COUNT(*) AS matches, MAX(match_date)::text AS last_date FROM matches").fetchone()
    return {"competitions": comps, "data": {"pages": pages, "ask": _ask_data()}}


@lru_cache
def _ask_data() -> dict | None:
    """The data behind Ask and Game plan: another, newer copy than the stat pages. None when it is not there."""
    from app.data.warehouse import QueryError, QueryTimeout, page_warehouse

    try:
        n, last = page_warehouse().query("SELECT COUNT(*), MAX(match_date) FROM matches").rows[0]
    except (QueryError, QueryTimeout, OSError, RuntimeError):
        return None
    return {"matches": int(n), "last_date": str(last)[:10]}


@router.get("/search")
def search_all(q: str = Query(..., min_length=2, max_length=60), conn: Connection = Depends(get_pages_conn)) -> dict:
    return search.search(conn, q.strip())


@router.get("/home")
def home_cards(f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    return home.cards(conn, f)


@router.get("/featured")
def featured_players(f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    return home.featured(conn, f)


@router.get("/players/{player_id}")
def player(player_id: int, conn: Connection = Depends(get_pages_conn)) -> dict:
    return _player_or_404(conn, player_id)


@router.get("/players/{player_id}/batting")
def player_batting(player_id: int, f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    _player_or_404(conn, player_id)
    return players.batting(conn, player_id, f)


@router.get("/players/{player_id}/batting/wagon")
def player_wagon(player_id: int, f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    _player_or_404(conn, player_id)
    return players.wagon(conn, player_id, f)


@router.get("/players/{player_id}/batting/pitch-map")
def player_batting_pitch_map(player_id: int, f: Filters = Depends(get_filters),
                             conn: Connection = Depends(get_pages_conn)) -> dict:
    _player_or_404(conn, player_id)
    return players.batting_pitch_map(conn, player_id, f)


@router.get("/players/{player_id}/bowling")
def player_bowling(player_id: int, f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    _player_or_404(conn, player_id)
    return players.bowling(conn, player_id, f)


@router.get("/players/{player_id}/bowling/pitch-map")
def player_bowling_pitch_map(player_id: int, hand: Literal["R", "L"] | None = None,
                             f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    _player_or_404(conn, player_id)
    return players.bowling_pitch_map(conn, player_id, f, hand)


@router.get("/players/{player_id}/bowling/vs-batters")
def player_vs_batters(player_id: int, f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    _player_or_404(conn, player_id)
    return {"player_id": player_id, "filters": f.label(),
            "batters": players.head_to_head(conn, f, bowler_id=player_id)}


@router.get("/matchups/{batter_id}")
def batter_matchups(batter_id: int, f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    _player_or_404(conn, batter_id)
    return matchups.batter_matchups(conn, batter_id, f)


@router.get("/venues")
def venue_list(f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    return {"filters": f.label(), "competitions": venues.venue_list(conn, f)}


@router.get("/venues/{venue_id}")
def venue(venue_id: int, f: Filters = Depends(get_filters), conn: Connection = Depends(get_pages_conn)) -> dict:
    found = venues.venue(conn, venue_id, f)
    if found is None:
        raise HTTPException(status_code=404, detail="Venue not found")
    return found
