"""Fantasy (W-22): default team, swaps, India pool. Code only: no model, no app database, no quota.

Guests and signed-in users get the same answers. The GET routes do not read the user or write any row, so a guest
call never makes a quota or log row. A swap only checks rules and returns a new team (no state).
Every route has a per-IP limit (W-51): FANTASY_LIMIT requests a minute, then 429.
The confirmed-XI routes (W-51) are for admins only; they write one JSON file (app/fantasy/confirmed.py).
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request

from app.accounts import RateLimit, User, client_ip, require_admin, require_csrf_header

from app.fantasy import backtest as fb
from app.fantasy import charts as ch
from app.fantasy import confirmed as cf
from app.fantasy import pool as fp
from app.fantasy.rules import load_rules
from app.fantasy.squads import SquadFileMissing
from app.fantasy.team import SwapError

FANTASY_PER_MINUTE = 120  # per IP; a page load makes about 3 calls, a swap 1
FANTASY_LIMIT = RateLimit(FANTASY_PER_MINUTE, 60)


def fantasy_rate_limit(request: Request) -> None:
    """Per-IP limit for /api/fantasy/* (memory of this process; one worker). No user, no database."""
    if not FANTASY_LIMIT.hit(client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many requests. Please wait a minute.",
                            headers={"Retry-After": "60"})


router = APIRouter(prefix="/api/fantasy", dependencies=[Depends(fantasy_rate_limit)])

_SIDE = load_rules()["team"]
MAX_SIDE_LOW, MAX_SIDE_HIGH = _SIDE["max_per_side"], _SIDE["max_per_side_allowed"]


def _fixture_id(fixture_id: int | None) -> int:
    try:
        return fixture_id if fixture_id is not None else fp.next_fixture_id()
    except fp.FixtureError as error:
        raise HTTPException(404, str(error)) from error
    except SquadFileMissing as error:
        raise HTTPException(503, str(error)) from error


def _ids(text: str) -> list[int]:
    try:
        ids = [int(x) for x in text.split(",") if x.strip()]
    except ValueError as error:
        raise HTTPException(422, "team: give player ids as whole numbers, with commas between them.") from error
    if len(ids) > 15:
        raise HTTPException(422, "team: too many player ids.")
    return ids


@router.get("/default")
def default(fixture_id: int | None = Query(None, ge=1),
            max_per_side: int = Query(MAX_SIDE_LOW, ge=MAX_SIDE_LOW, le=MAX_SIDE_HIGH)) -> dict:
    """The squad pool and the default H2H and GL teams for a fixture (default: the next BBL fixture)."""
    fid = _fixture_id(fixture_id)
    try:
        return fp.default_teams(fid, max_per_side)
    except fp.FixtureError as error:
        raise HTTPException(404, str(error)) from error
    except SquadFileMissing as error:
        raise HTTPException(503, str(error)) from error


@router.get("/swap")
def swap(team: str = Query(..., max_length=200, description="11 player ids, with commas"),
         out: int = Query(..., ge=1), in_: int = Query(..., ge=1, alias="in"),
         captain: int | None = Query(None, ge=1), vice_captain: int | None = Query(None, ge=1),
         fixture_id: int | None = Query(None, ge=1),
         max_per_side: int = Query(MAX_SIDE_LOW, ge=MAX_SIDE_LOW, le=MAX_SIDE_HIGH)) -> dict:
    """Swap one player. A broken rule gives 400 with {"rule", "message"}: the message names the rule."""
    fid = _fixture_id(fixture_id)
    try:
        return fp.swap_team(fid, _ids(team), out, in_, captain, vice_captain, max_per_side)
    except SwapError as error:
        raise HTTPException(400, {"rule": error.rule, "message": error.message}) from error
    except fp.FixtureError as error:
        raise HTTPException(404, str(error)) from error
    except SquadFileMissing as error:
        raise HTTPException(503, str(error)) from error


@router.get("/player/{player_id}")
def player(player_id: int, fixture_id: int | None = Query(None, ge=1)) -> dict:
    """The "Last 10 matches" panel for one squad player: counts and points of each match (SQL, before the match)."""
    fid = _fixture_id(fixture_id)
    try:
        return fp.player_last10(fid, player_id)
    except KeyError as error:
        raise HTTPException(404, "This player is not in the two squads of this fixture.") from error
    except fp.FixtureError as error:
        raise HTTPException(404, str(error)) from error
    except SquadFileMissing as error:
        raise HTTPException(503, str(error)) from error


@router.get("/backtest")
def backtest(details: bool = Query(False, description="also the teams of each match")) -> dict:
    """The W-35 backtest on BBL 15: our default team v the hindsight best v the career-average XI."""
    data = {**fb.backtest_result()}
    data["chart_rows"] = {"backtest": ch.backtest_rows(data)}
    data["charts"] = {"backtest": ch.backtest_spec(data["chart_rows"]["backtest"], data.get("data_to"))}
    if details:
        return data
    keep = ("match_id", "match_date", "team1", "team2", "usable", "n_no_data", "ours_pct_of_best",
            "career_pct_of_best")
    matches = [{**{k: m.get(k) for k in keep},
                **{f"{t}_points": (m.get(t) or {}).get("actual_points") for t in ("ours", "hindsight", "career_xi")}}
               for m in data["matches"]]
    return {**{k: v for k, v in data.items() if k != "matches"}, "matches": matches}


@router.get("/india-pool")
def india_pool() -> dict:
    """India T20I players of the last 12 months before the 1st T20I v Sri Lanka. A list, not a team."""
    return fp.india_pool()


# ---------------------------------------------------------------- confirmed XI (admin, W-51)

def _xi_context(fixture_id: int) -> tuple[dict, dict[str, set[int]], dict[str, int]]:
    try:
        pool = fp.get_pool(fixture_id)
    except fp.FixtureError as error:
        raise HTTPException(404, str(error)) from error
    except SquadFileMissing as error:
        raise HTTPException(503, str(error)) from error
    ids, unmapped = fp.squad_sets(pool)
    return pool, ids, unmapped


@router.get("/admin/confirmed-xi")
def get_confirmed_xi(fixture_id: int = Query(..., ge=1), admin: User = Depends(require_admin)) -> dict:
    _xi_context(fixture_id)
    return {"fixture_id": fixture_id, "confirmed": cf.get_confirmed(fixture_id)}


@router.post("/admin/confirmed-xi", dependencies=[Depends(require_csrf_header)])
def set_confirmed_xi(fixture_id: int = Body(..., ge=1), team1: list[int] = Body(..., max_length=11),
                     team2: list[int] = Body(..., max_length=11), admin: User = Depends(require_admin)) -> dict:
    """Save the two playing XIs (player ids). The next /default call uses only these 22 players."""
    pool, ids, unmapped = _xi_context(fixture_id)
    try:
        saved = cf.set_confirmed(fixture_id, team1, team2, ids, fp._side_names(pool["fixture"]),
                                 by=f"admin {admin.user_id}", unmapped=unmapped)
    except cf.ConfirmedError as error:
        raise HTTPException(400, str(error)) from error
    return {"fixture_id": fixture_id, "confirmed": saved}


@router.post("/admin/confirmed-xi/clear", dependencies=[Depends(require_csrf_header)])
def clear_confirmed_xi(fixture_id: int = Body(..., ge=1, embed=True), admin: User = Depends(require_admin)) -> dict:
    """Remove the confirmed XI: the page goes back to the squads."""
    _xi_context(fixture_id)
    return {"fixture_id": fixture_id, "removed": cf.clear_confirmed(fixture_id)}
