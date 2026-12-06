"""Confirmed XI (W-51): an admin types the two playing XIs after the toss. Then the default team uses only those
22 players, and the page shows a "Confirmed XI" badge. No model, no app database.

Where: one JSON file for each fixture in FANTASY_CACHE_DIR (precompute.cache_dir). On Render that folder must be on
the data disk, or a restart loses the XI (the page then shows the squads again, which is safe).
"""
from __future__ import annotations

import datetime as dt
import threading
from pathlib import Path

from app.fantasy import precompute as pc

XI_SIZE = 11
_LOCK = threading.Lock()


class ConfirmedError(ValueError):
    pass


def confirmed_path(fixture_id: int) -> Path:
    return pc.cache_dir() / f"confirmed_xi_{int(fixture_id)}.json"


def get_confirmed(fixture_id: int) -> dict | None:
    data = pc.read_json(confirmed_path(fixture_id))
    if not data or data.get("fixture_id") != int(fixture_id):
        return None
    return data


def check_xi(squad_ids: dict[str, set[int]], team1: list[int], team2: list[int], side_names: dict,
             unmapped: dict[str, int] | None = None) -> None:
    """Raise ConfirmedError when an XI is not 11 different players of that side's squad. A squad row with no
    player_id ("no data in our sources") cannot be picked, so a side may have fewer ids by that many rows."""
    unmapped = unmapped or {}
    for side, ids in (("team1", team1), ("team2", team2)):
        name = side_names[side]
        low = max(XI_SIZE - int(unmapped.get(side, 0)), 1)
        if len(set(ids)) != len(ids):
            raise ConfirmedError(f"{name}: a player is in the XI two times.")
        if not low <= len(ids) <= XI_SIZE:
            need = f"{XI_SIZE}" if low == XI_SIZE else f"{low} to {XI_SIZE}"
            raise ConfirmedError(f"{name}: give {need} players. You gave {len(ids)}.")
        outside = sorted(set(ids) - squad_ids[side])
        if outside:
            raise ConfirmedError(f"{name}: not in the {name} squad: {', '.join(map(str, outside))}.")


def set_confirmed(fixture_id: int, team1: list[int], team2: list[int], squad_ids: dict[str, set[int]],
                  side_names: dict, by: str, unmapped: dict[str, int] | None = None) -> dict:
    team1, team2 = [int(i) for i in team1], [int(i) for i in team2]
    check_xi(squad_ids, team1, team2, side_names, unmapped)
    data = {"fixture_id": int(fixture_id), "team1": sorted(team1), "team2": sorted(team2), "set_by": by,
            "set_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with _LOCK:
        pc.write_json(confirmed_path(fixture_id), data)
    return data


def clear_confirmed(fixture_id: int) -> bool:
    with _LOCK:
        try:
            confirmed_path(fixture_id).unlink()
            return True
        except FileNotFoundError:
            return False
