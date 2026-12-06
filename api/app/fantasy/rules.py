"""Fantasy points rules (rules_v1.json): load, check, and a plain-Python scorer.

The product scores points in SQL (points.py). `score_row` here is a second, separate scorer. Tests use it to
check the SQL scorer row by row. It has no database access.
"""
from __future__ import annotations

import json
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parent
ROLES = ("WK", "BAT", "AR", "BOWL")
BAND_OPS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}

# The count columns that points.py gives for each player in a match.
COMPONENTS = ("bat_runs", "bat_balls", "bat_fours", "bat_sixes", "outs", "bowl_balls", "bowl_runs", "wkts",
              "lbw_bowled", "maidens", "catches", "stumpings", "ro_direct", "ro_other")
# The point columns. total = the sum of these.
POINT_PARTS = ("pts_xi", "pts_runs", "pts_milestone", "pts_duck", "pts_wickets", "pts_haul", "pts_maiden",
               "pts_economy", "pts_strike_rate", "pts_fielding")


class RulesError(ValueError):
    pass


@lru_cache
def load_rules(version: str = "rules_v1") -> dict:
    if not version.replace("_", "").isalnum() or not (RULES_DIR / f"{version}.json").exists():
        raise RulesError(f"No rules file for {version!r}")
    path = RULES_DIR / f"{version}.json"
    rules = json.loads(path.read_text(encoding="utf-8"))
    check_rules(rules)
    return rules


def _number(value, where: str):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RulesError(f"{where}: a number is necessary, not {value!r}")
    return value


def check_rules(rules: dict) -> None:
    """Refuse a rules file with a missing key, a value that is not a number, or a band with no limit."""
    p = rules.get("points")
    if not isinstance(p, dict):
        raise RulesError("points: missing")
    for key in ("in_xi", "run", "four_bonus", "six_bonus", "duck", "wicket", "lbw_bowled_bonus", "maiden", "catch",
                "stumping", "run_out_direct", "run_out_other"):
        _number(p.get(key), f"points.{key}")
    for key, count in (("run_milestones", "min_runs"), ("wicket_hauls", "min_wickets")):
        steps = p.get(key)
        if not isinstance(steps, list) or not steps:
            raise RulesError(f"points.{key}: a list is necessary")
        mins = [_number(s.get(count), f"points.{key}.{count}") for s in steps]
        for s in steps:
            _number(s.get("points"), f"points.{key}.points")
        if mins != sorted(mins, reverse=True):
            raise RulesError(f"points.{key}: put the highest step first")
    _number(p["catch_bonus"].get("min_catches"), "points.catch_bonus.min_catches")
    _number(p["catch_bonus"].get("points"), "points.catch_bonus.points")
    for key, min_key in (("economy", "min_legal_balls"), ("strike_rate", "min_balls_faced")):
        block = p.get(key) or {}
        _number(block.get(min_key), f"points.{key}.{min_key}")
        if not block.get("bands"):
            raise RulesError(f"points.{key}.bands: missing")
        for band in block["bands"]:
            limits = [k for k in band if k != "points"]
            if not limits or any(k not in BAND_OPS for k in limits):
                raise RulesError(f"points.{key}.bands: each band needs gt, gte, lt or lte only ({band})")
            for k in limits:
                _number(band[k], f"points.{key}.bands.{k}")
            _number(band.get("points"), f"points.{key}.bands.points")
    for key in ("duck_exempt_roles",):
        if any(r not in ROLES for r in p.get(key, [])):
            raise RulesError(f"points.{key}: unknown role")
    if any(r not in ROLES for r in p["strike_rate"].get("exempt_roles", [])):
        raise RulesError("points.strike_rate.exempt_roles: unknown role")
    r = rules.get("roles") or {}
    for key in ("window_matches", "bowl_min_balls_per_match", "ar_min_balls_per_match",
                "low_order_avg_position_from"):
        _number(r.get(key), f"roles.{key}")
    m = rules.get("multipliers") or {}
    _number(m.get("captain"), "multipliers.captain")
    _number(m.get("vice_captain"), "multipliers.vice_captain")
    t = rules.get("team") or {}
    limits = t.get("role_limits") or {}
    if set(limits) != set(ROLES):
        raise RulesError("team.role_limits: give WK, BAT, AR and BOWL")


def rules_label(rules: dict) -> str:
    """The text for the page: "Points: Dream11-style T20, checked <date> by <name>"."""
    if rules.get("checked_on") and rules.get("checked_by"):
        return f"Points: {rules['name']}, checked {rules['checked_on']} by {rules['checked_by']}"
    return f"Points: {rules['name']} (rules not checked yet)"


# ---------------------------------------------------------------- the second scorer (tests use it)

def _in_band(value: Fraction, band: dict) -> bool:
    for key, limit in band.items():
        if key == "points":
            continue
        lim = Fraction(str(limit))
        if key == "gt" and not value > lim:
            return False
        if key == "gte" and not value >= lim:
            return False
        if key == "lt" and not value < lim:
            return False
        if key == "lte" and not value <= lim:
            return False
    return True


def _band_points(value: Fraction, bands: list[dict]) -> int:
    for band in bands:
        if _in_band(value, band):
            return band["points"]
    return 0


def _step_points(count: int, steps: list[dict], key: str) -> int:
    for step in steps:
        if count >= step[key]:
            return step["points"]
    return 0


def score_row(c: dict, role: str, rules: dict) -> dict:
    """Points for one player in one match, from the counts in `c` (see COMPONENTS). Returns each part and total."""
    p = rules["points"]
    get = lambda k: int(c.get(k) or 0)  # noqa: E731
    runs, balls = get("bat_runs"), get("bat_balls")
    out = {
        "pts_xi": p["in_xi"],
        "pts_runs": runs * p["run"] + get("bat_fours") * p["four_bonus"] + get("bat_sixes") * p["six_bonus"],
        "pts_milestone": _step_points(runs, p["run_milestones"], "min_runs"),
        "pts_duck": p["duck"] if get("outs") > 0 and runs == 0 and role not in p["duck_exempt_roles"] else 0,
        "pts_wickets": get("wkts") * p["wicket"] + get("lbw_bowled") * p["lbw_bowled_bonus"],
        "pts_haul": _step_points(get("wkts"), p["wicket_hauls"], "min_wickets"),
        "pts_maiden": get("maidens") * p["maiden"],
        "pts_economy": 0,
        "pts_strike_rate": 0,
        "pts_fielding": (get("catches") * p["catch"]
                         + (p["catch_bonus"]["points"] if get("catches") >= p["catch_bonus"]["min_catches"] else 0)
                         + get("stumpings") * p["stumping"] + get("ro_direct") * p["run_out_direct"]
                         + get("ro_other") * p["run_out_other"]),
    }
    eco, sr = p["economy"], p["strike_rate"]
    if get("bowl_balls") >= eco["min_legal_balls"]:
        out["pts_economy"] = _band_points(Fraction(get("bowl_runs") * 6, get("bowl_balls")), eco["bands"])
    if balls >= sr["min_balls_faced"] and role not in sr.get("exempt_roles", []):
        out["pts_strike_rate"] = _band_points(Fraction(runs * 100, balls), sr["bands"])
    out["total"] = sum(out[k] for k in POINT_PARTS)
    return out


def role_from_counts(prior_matches: int, prior_balls: int, pos_sum: int, pos_count: int, kept: int,
                     rules: dict) -> str:
    """The Crease role from the counts of the last window_matches matches (the same rule as the SQL)."""
    r = rules["roles"]
    if kept:
        return "WK"
    if not prior_matches:
        return "BAT"
    low = pos_count == 0 or Fraction(pos_sum, pos_count) >= Fraction(str(r["low_order_avg_position_from"]))
    if prior_balls >= r["bowl_min_balls_per_match"] * prior_matches and low:
        return "BOWL"
    if prior_balls >= r["ar_min_balls_per_match"] * prior_matches and not low:
        return "AR"
    return "BAT"
