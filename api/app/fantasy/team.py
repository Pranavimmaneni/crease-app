"""Team rules, the best team, captain and vice-captain, and swaps. Plain Python, no database, no model.

A pool player is a dict with: player_id, name, side ("team1" or "team2"), role (WK, BAT, AR, BOWL), projection
(None = no data), gl_score (None when under 6 matches). The best team is exact (dynamic programming over the role
counts and the side count), not a guess.
"""
from __future__ import annotations

from app.fantasy.rules import ROLES



class SwapError(ValueError):
    """A swap that breaks a rule. `rule` names the rule; `message` says it in words for the page."""

    def __init__(self, rule: str, message: str):
        super().__init__(message)
        self.rule = rule
        self.message = message


# ---------------------------------------------------------------- projection

def percentile(values: list[float], q: float) -> float | None:
    """Linear percentile (the same as numpy's default). q from 0 to 1."""
    if not values:
        return None
    v = sorted(values)
    pos = q * (len(v) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def projection(points: list[int], n_matches: int, *, min_matches: int = 3, gl_min_matches: int = 6) -> dict:
    """Projection = mean of the points in the last matches (newest first in `points`); floor = P20; ceiling = P80.
    Under `min_matches` matches in the data: no projection ("no data"). GL score (= ceiling) only from
    `gl_min_matches` matches."""
    if n_matches < min_matches or not points:
        return {"projection": None, "floor": None, "ceiling": None, "gl_score": None}
    r1 = lambda x: round(x, 1)  # noqa: E731
    ceiling = percentile(points, 0.8)
    return {"projection": r1(sum(points) / len(points)), "floor": r1(percentile(points, 0.2)),
            "ceiling": r1(ceiling), "gl_score": r1(ceiling) if n_matches >= gl_min_matches else None}


def gl_pick_score(p: dict) -> float | None:
    """The score the GL team uses: the GL score, or the projection when there is no GL score yet."""
    return p["gl_score"] if p.get("gl_score") is not None else p.get("projection")


# ---------------------------------------------------------------- best team

def role_counts(players: list[dict]) -> dict[str, int]:
    return {r: sum(1 for p in players if p["role"] == r) for r in ROLES}


def side_counts(players: list[dict]) -> dict[str, int]:
    return {s: sum(1 for p in players if p["side"] == s) for s in ("team1", "team2")}


def best_team(pool: list[dict], score, limits: dict, max_per_side: int, size: int = 11) -> list[int] | None:
    """The `size` players with the highest total score that keep the role limits and the side limit.
    Players with no score are not picked. None if no team keeps all rules."""
    cands = [p for p in pool if p.get("player_id") is not None and score(p) is not None]
    cands.sort(key=lambda p: (-score(p), p["player_id"]))
    # state (WK, BAT, AR, BOWL, players from team1) -> (total, ids)
    best: dict[tuple, tuple[float, tuple]] = {(0, 0, 0, 0, 0): (0.0, ())}
    for p in cands:
        ri = ROLES.index(p["role"])
        t1 = 1 if p["side"] == "team1" else 0
        nxt = dict(best)
        for state, (total, ids) in best.items():
            n = sum(state[:4])
            if n >= size or state[ri] >= limits[p["role"]][1]:
                continue
            new = list(state)
            new[ri] += 1
            new[4] += t1
            if new[4] > max_per_side or (n + 1 - new[4]) > max_per_side:
                continue
            key, value = tuple(new), total + score(p)
            if key not in nxt or value > nxt[key][0] + 1e-9:
                nxt[key] = (value, ids + (p["player_id"],))
        best = nxt
    finals = [(total, ids) for state, (total, ids) in best.items()
              if sum(state[:4]) == size and all(state[i] >= limits[r][0] for i, r in enumerate(ROLES))]
    if not finals:
        return None
    _, ids = max(finals, key=lambda t: (round(t[0], 6), [-i for i in sorted(t[1])]))
    return sorted(ids)


def captains(players: list[dict], score) -> tuple[int | None, int | None]:
    """Captain = highest score, vice-captain = second (ties: lower player_id). Players with no score go last."""
    ranked = sorted(players, key=lambda p: (score(p) is None, -(score(p) or 0), p["player_id"]))
    return (ranked[0]["player_id"] if ranked else None, ranked[1]["player_id"] if len(ranked) > 1 else None)


def team_total(players: list[dict], captain: int | None, vice: int | None, score, multipliers: dict) -> float | None:
    """Sum of scores with captain x2 and vice-captain x1.5. A player with no score adds 0."""
    total = 0.0
    for p in players:
        s = score(p) or 0
        if p["player_id"] == captain:
            s *= multipliers["captain"]
        elif p["player_id"] == vice:
            s *= multipliers["vice_captain"]
        total += s
    return round(total, 1)


# ---------------------------------------------------------------- rule checks and swaps

def check_team(players: list[dict], limits: dict, max_per_side: int, side_names: dict, size: int = 11) -> None:
    """Raise SwapError for the first rule that the team breaks."""
    if len(players) != size:
        raise SwapError("team_size", f"Team size rule: a team has {size} players. This team has {len(players)}.")
    for role, n in role_counts(players).items():
        lo, hi = limits[role]
        if not lo <= n <= hi:
            raise SwapError("role_limits", f"Role rule: {role} must be {lo} to {hi}. "
                                           f"After this swap the team has {n} {role}.")
    for side, n in side_counts(players).items():
        if n > max_per_side:
            raise SwapError("max_per_side", f"Side rule: at most {max_per_side} players from one team. "
                                            f"After this swap the team has {n} from {side_names[side]}.")


def swap(pool_by_id: dict[int, dict], team_ids: list[int], out_id: int, in_id: int, captain: int | None,
         vice: int | None, limits: dict, max_per_side: int, side_names: dict) -> dict:
    """Replace `out_id` with `in_id`. The new player takes the captain or vice-captain role of the old player.
    Returns {"ids", "captain", "vice_captain"}. Raises SwapError that names the broken rule."""
    ids = list(team_ids)
    if len(set(ids)) != len(ids):
        raise SwapError("team_size", "Team rule: a player is in the team two times.")
    unknown = [i for i in ids if i not in pool_by_id]
    if unknown:
        raise SwapError("squad", "Squad rule: only players in the two announced squads can play. "
                                 f"Not in the squads: {', '.join(map(str, unknown))}.")
    if out_id not in ids:
        raise SwapError("out_not_in_team", "Swap rule: the player to take out is not in your team.")
    if in_id not in pool_by_id:
        raise SwapError("squad", "Squad rule: only players in the two announced squads can play. "
                                 "This player is not in the squads.")
    if in_id in ids:
        raise SwapError("in_already_in_team", f"Swap rule: {pool_by_id[in_id]['name']} is already in your team.")
    for role_id in (captain, vice):
        if role_id is not None and role_id not in ids:
            raise SwapError("captain", "Captain rule: the captain and vice-captain must be in the team.")
    if captain is not None and captain == vice:
        raise SwapError("captain", "Captain rule: the captain and the vice-captain must be two players.")
    new_ids = [in_id if i == out_id else i for i in ids]
    check_team([pool_by_id[i] for i in new_ids], limits, max_per_side, side_names, size=len(ids))
    return {"ids": sorted(new_ids),
            "captain": in_id if captain == out_id else captain,
            "vice_captain": in_id if vice == out_id else vice}
