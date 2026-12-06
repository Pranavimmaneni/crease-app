"""Fantasy (W-22): default team, swaps, India pool. Code only: no model, no app database, no quota.

Guests and signed-in users get the same answers. These routes do not read the user or write any row, so a guest
call never makes a quota or log row. All are GET: a swap only checks rules and returns a new team (no state).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.fantasy import backtest as fb
from app.fantasy import pool as fp
from app.fantasy.rules import load_rules
from app.fantasy.squads import SquadFileMissing
from app.fantasy.team import SwapError

router = APIRouter(prefix="/api/fantasy")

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
    data = fb.backtest_result()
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
