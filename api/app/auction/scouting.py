"""SMAT scouting rule for the 2027 pool (Pranav, 8 Dec 2026).

The value model learns from the 2023-2026 auctions, but the warehouse has almost no SMAT (Indian domestic T20) for
those seasons (8 matches in Nov-Dec 2024, none in late 2025), so it cannot learn what SMAT form is worth. SMAT 2026
(Nov-Dec 2026) is in. So this is a rule, not a learned feature:

- who: an uncapped Indian player in the pool;
- strong batting: 100+ balls in SMAT in the 12 months before the auction and a strike rate of 150+ (shrunk to par
  with a prior of 30 balls);
- strong bowling: 120+ balls, 8+ wickets and an economy of 7.5 or less (shrunk to par with a prior of 60 balls);
- effect: + LIFT_LOGIT on the sell chance (logit scale). Step 1 of the misses study (collab/review/
  X_misses_step1_2026-12-08.md): uncapped Indians with 5+ SMAT games sold 0.17 more often than predicted (± 0.16,
  25 rows). The price band does not change (not proven).

The AI planner gets the same list as its scouting list (app/analyst/auction.py).
"""
from __future__ import annotations

import datetime as dt
import functools
import math

import numpy as np

from app.auction import valuation as val
from app.auction import value_v2 as v2
from app.data.warehouse import page_warehouse

MIN_BAT_BALLS, MIN_BAT_SR = 100, 150.0
MIN_BOWL_BALLS, MIN_BOWL_WKTS, MAX_BOWL_ECON = 120, 8, 7.5
LIFT_LOGIT = 0.7  # about +0.17 at a sell chance of 0.3


def scout_row(rows: np.ndarray | None, date_text: str) -> dict | None:
    """SMAT numbers in the 12 months before the date and the rule's verdict, or None without SMAT matches."""
    d = dt.date.fromisoformat(date_text[:10]).toordinal()
    f = v2.smat_facts(rows, d)
    if not f["smat_matches"]:
        return None
    sr = v2.shrunk_sr(f["smat_runs"], f["smat_balls"])
    econ = v2.shrunk_econ(f["smat_bowl_runs"], f["smat_bowl_balls"])
    bat = f["smat_balls"] >= MIN_BAT_BALLS and sr >= MIN_BAT_SR
    bowl = f["smat_bowl_balls"] >= MIN_BOWL_BALLS and f["smat_wkts"] >= MIN_BOWL_WKTS and econ <= MAX_BOWL_ECON
    # score: how far past the line (0 when not strong); the list is sorted by it
    score = max((sr - MIN_BAT_SR) / 20.0 + 1.0 if bat else 0.0, (MAX_BOWL_ECON - econ) + 1.0 if bowl else 0.0)
    raw_sr = 100.0 * f["smat_runs"] / f["smat_balls"] if f["smat_balls"] else None
    raw_econ = 6.0 * f["smat_bowl_runs"] / f["smat_bowl_balls"] if f["smat_bowl_balls"] else None
    return {"smat_matches": f["smat_matches"], "smat_runs": int(f["smat_runs"]), "smat_balls": int(f["smat_balls"]),
            "smat_sr": round(raw_sr, 1) if raw_sr is not None else None, "smat_wkts": int(f["smat_wkts"]),
            "smat_bowl_balls": int(f["smat_bowl_balls"]),
            "smat_econ": round(raw_econ, 2) if raw_econ is not None else None,
            "strong_bat": bool(bat), "strong_bowl": bool(bowl), "score": round(score, 3)}


def eligible(p: dict) -> bool:
    return not p.get("overseas") and not p.get("capped")


def scouts(players: list[dict], india: dict[int, np.ndarray], date_text: str) -> list[dict]:
    """Pool players who pass the rule, best first: {player, smat}. india: value_v2.load_india()."""
    out = []
    for p in players:
        pid = p.get("player_id")
        if not eligible(p) or pid is None:
            continue
        s = scout_row(india.get(int(pid)), date_text)
        if s and (s["strong_bat"] or s["strong_bowl"]):
            out.append({"player": p, "smat": s})
    out.sort(key=lambda x: (-x["smat"]["score"], x["player"]["name"]))
    return out


def lift(p_sell: float) -> float:
    p = min(max(p_sell, 1e-4), 1 - 1e-4)
    return round(1.0 / (1.0 + math.exp(-(math.log(p / (1 - p)) + LIFT_LOGIT))), 3)


def reason(s: dict) -> str:
    """Short text from the SMAT numbers (every number comes from the row)."""
    parts = []
    if s["strong_bat"]:
        parts.append(f"{s['smat_runs']} runs from {s['smat_balls']} balls (strike rate {s['smat_sr']})")
    if s["strong_bowl"]:
        parts.append(f"{s['smat_wkts']} wickets, economy {s['smat_econ']}")
    return f"SMAT, last 12 months, {s['smat_matches']} matches: " + "; ".join(parts)


@functools.lru_cache(maxsize=1)
def india_rows() -> dict[int, np.ndarray]:
    """value_v2.load_india() on the page warehouse, loaded once per process."""
    return v2.load_india(page_warehouse())


def pool_scouts(players: list[dict], date_text: str = val.AUCTION_2027) -> dict[int, dict]:
    """Pool id -> SMAT row with its reason, for the pool players who pass the rule."""
    return {int(x["player"]["id"]): {**x["smat"], "reason": reason(x["smat"])}
            for x in scouts(players, india_rows(), date_text)}
