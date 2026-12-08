"""Auction agent (collab/SPEC_agentic_analyst.md A3-A5; Pranav, 5 Dec 2026: build before 9 Dec).

One planner serves two uses:
- the auction assistant: a signed-in user picks a team (and may add a brief, e.g. "we need an overseas opener");
- the 9 AI franchises of the mock auction: the same run per team, stored as source 'agent' (admin only).

The model gets the team facts (purse, open slots, overseas slots, retained squad with 2-year numbers) and tools:
list_pool / get_players / find_player / get_role_market (free, from the pool and the warehouse) and `ask` (the Ask
path, budgeted). It submits needs in priority order; each need has a first choice with a maximum bid and 0-3
backups. Code checks every pick and every number:
- each player is in the active pool (not retained, not unavailable); overseas agrees with the need;
- base price <= maximum bid <= purse - 0.3 cr x (open slots - 1);
- first choices + 0.3 cr for each other open slot fit the purse; overseas first choices fit the overseas slots;
- a backup's bid fits what is left when its need's first choice goes elsewhere;
- every number in a text is in a cited source (TEAM, P<id>, MKT:<role>, A<n>), in the pick's own row, or is a bid
  or a budget figure of the plan.
A pick that fails is dropped; a broken budget rejects the submit. One fix turn; else the rules targets stay.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from statistics import median

from app.agents.answer_check import CONSTANTS, number_supported, numbers_in_text
from app.analyst import core
from app.auction import plans as plans_mod
from app.auction import pool as pool_mod
from app.auction import scouting
from app.auction import valuation as val
from app.data.warehouse import page_warehouse
from app.llm.base import Provider, Usage
from app.tools.base import Tool, ToolCall, ToolContext

try:  # W-53 F3: P's leak check (app/llm/leakcheck.py, branch wt/platform); present after the merge
    from app.llm import leakcheck
except ImportError:  # pragma: no cover - only before the merge of wt/platform
    leakcheck = None

DEADLINE_S = 240
MAX_TURNS = 8  # W-47: the shortlists in the user message replace most tool turns (W-32 plans used 4-5)
ASK_CALLS = 6  # calls of `ask` (each up to 4 questions); the fact tools are free
MAX_NEEDS = 8  # the most open slots of a team is 9 (5 Dec)
MAX_BACKUPS = 3
MAX_TEXT_CHARS = 500
MAX_SUBMITS = 2
RESERVE_CR = plans_mod.RESERVE_PER_SLOT_CR  # 0.3 cr: the lowest base price, kept for each other open slot
FACT_YEARS = 2
LIST_LIMIT = 25
ROLES = ("batter", "keeper", "allrounder", "bowler")


# ---------------------------------------------------------------- 2-year numbers from the ball data

_FACT_SQL = """
WITH ordered AS (
  SELECT innings_id, batter_id, non_striker_id,
         ROW_NUMBER() OVER (PARTITION BY innings_id ORDER BY over_no, ball_in_over, delivery_id) AS rn
  FROM core_ball WHERE match_date >= :since AND match_date < :until AND NOT is_super_over),
first AS (
  SELECT innings_id, batter_id AS pid FROM ordered WHERE rn = 1
  UNION ALL
  SELECT innings_id, non_striker_id FROM ordered WHERE rn = 1),
bat AS (
  SELECT batter_id AS pid, innings_id, competition_id,
         SUM(runs_batter) AS runs, SUM(CASE WHEN is_ball_faced THEN 1 ELSE 0 END) AS balls,
         SUM(CASE WHEN phase = 1 THEN runs_batter ELSE 0 END) AS pp_runs,
         SUM(CASE WHEN phase = 1 AND is_ball_faced THEN 1 ELSE 0 END) AS pp_balls,
         SUM(CASE WHEN phase = 3 THEN runs_batter ELSE 0 END) AS death_runs,
         SUM(CASE WHEN phase = 3 AND is_ball_faced THEN 1 ELSE 0 END) AS death_balls,
         SUM(CASE WHEN is_four OR is_six THEN 1 ELSE 0 END) AS boundaries,
         MAX(CASE WHEN player_out_id = batter_id THEN 1 ELSE 0 END) AS out_
  FROM core_ball WHERE match_date >= :since AND match_date < :until AND NOT is_super_over
  GROUP BY 1, 2, 3)
SELECT bat.pid, COUNT(*) AS innings, SUM(CASE WHEN f.pid IS NOT NULL THEN 1 ELSE 0 END) AS opened,
       SUM(runs) AS runs, SUM(balls) AS balls, SUM(out_) AS outs, SUM(pp_runs) AS pp_runs,
       SUM(pp_balls) AS pp_balls, SUM(death_runs) AS death_runs, SUM(death_balls) AS death_balls,
       SUM(boundaries) AS boundaries,
       SUM(CASE WHEN competition_id = 2 THEN 1 ELSE 0 END) AS ipl_innings,
       SUM(CASE WHEN competition_id = 2 THEN runs ELSE 0 END) AS ipl_runs,
       SUM(CASE WHEN competition_id = 2 THEN balls ELSE 0 END) AS ipl_balls
FROM bat LEFT JOIN first f ON f.innings_id = bat.innings_id AND f.pid = bat.pid
GROUP BY bat.pid
"""

_BOWL_SQL = """
SELECT bowler_id AS pid, COUNT(DISTINCT innings_id) AS innings,
       SUM(CASE WHEN is_legal THEN 1 ELSE 0 END) AS balls, SUM(bowler_runs) AS runs,
       SUM(bowler_wickets) AS wickets,
       SUM(CASE WHEN phase = 1 AND is_legal THEN 1 ELSE 0 END) AS pp_balls,
       SUM(CASE WHEN phase = 1 THEN bowler_runs ELSE 0 END) AS pp_runs,
       SUM(CASE WHEN phase = 3 AND is_legal THEN 1 ELSE 0 END) AS death_balls,
       SUM(CASE WHEN phase = 3 THEN bowler_runs ELSE 0 END) AS death_runs,
       SUM(CASE WHEN competition_id = 2 AND is_legal THEN 1 ELSE 0 END) AS ipl_balls,
       SUM(CASE WHEN competition_id = 2 THEN bowler_runs ELSE 0 END) AS ipl_runs
FROM core_ball WHERE match_date >= :since AND match_date < :until AND NOT is_super_over
GROUP BY 1
"""

# The over in which a batter first came to the crease (striker or non-striker), 1-based, per innings; the median
_ENTRY_SQL = """
WITH seen AS (
  SELECT innings_id, batter_id AS pid, over_no FROM core_ball
  WHERE match_date >= :since AND match_date < :until AND NOT is_super_over
  UNION ALL
  SELECT innings_id, non_striker_id, over_no FROM core_ball
  WHERE match_date >= :since AND match_date < :until AND NOT is_super_over),
entry AS (SELECT pid, innings_id, MIN(over_no) + 1 AS entry_over FROM seen GROUP BY 1, 2)
SELECT pid, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY entry_over) AS entry_median, COUNT(*) AS n
FROM entry GROUP BY pid
"""

# The same 2 years, split by competition (T20I, IPL, SMAT, BBL, ...)
_SPLIT_BAT_SQL = """
SELECT b.batter_id AS pid, c.short_name AS comp, COUNT(DISTINCT b.innings_id) AS innings,
       SUM(b.runs_batter) AS runs, SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls
FROM core_ball b JOIN competitions c ON c.competition_id = b.competition_id
WHERE b.match_date >= :since AND b.match_date < :until AND NOT b.is_super_over
GROUP BY 1, 2
ORDER BY 1, 2
"""

_SPLIT_BOWL_SQL = """
SELECT b.bowler_id AS pid, c.short_name AS comp, COUNT(DISTINCT b.innings_id) AS innings,
       SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS balls, SUM(b.bowler_runs) AS runs,
       SUM(b.bowler_wickets) AS wickets
FROM core_ball b JOIN competitions c ON c.competition_id = b.competition_id
WHERE b.match_date >= :since AND b.match_date < :until AND NOT b.is_super_over
GROUP BY 1, 2
ORDER BY 1, 2
"""

# Finisher (W-20): at least 60 balls faced in overs 16-20 in the 2 years, and a median entry over of 12 or later
FINISHER_DEATH_BALLS = 60
FINISHER_ENTRY_OVER = 12

_facts_lock = threading.Lock()
_facts_cache: dict[str, dict[int, dict]] = {}


def _rate(num, den, k=100.0, nd=1):
    return round(k * num / den, nd) if den else None


def _overs(balls) -> float:
    """Overs as cricket writes them: 47 balls = 7.5 (7 overs and 5 balls), not 7.8."""
    b = int(balls or 0)
    return float(f"{b // 6}.{b % 6}")


def _econ(runs, balls):
    return round(6.0 * runs / balls, 2) if balls else None


def all_facts(until: str = val.AUCTION_2027) -> dict[int, dict]:
    """{warehouse player_id: {"bat": {...}, "bowl": {...}}} over the FACT_YEARS years before `until` (all T20s in
    the data, with the IPL part). Cached per process: about 0.2 s once."""
    with _facts_lock:
        if until in _facts_cache:
            return _facts_cache[until]
        since = f"{int(until[:4]) - FACT_YEARS}{until[4:]}"
        wh = page_warehouse()
        p = {"since": since, "until": until}
        out: dict[int, dict] = {}
        for r in wh.query(_FACT_SQL, p, max_rows=None).dicts():
            if not r["balls"]:
                continue
            out.setdefault(int(r["pid"]), {})["bat"] = {
                "innings": r["innings"], "opened": r["opened"], "opened_pct": _rate(r["opened"], r["innings"], nd=0),
                "runs": r["runs"], "balls": r["balls"], "sr": _rate(r["runs"], r["balls"]),
                "avg": round(r["runs"] / r["outs"], 1) if r["outs"] else None,
                "pp_balls": r["pp_balls"], "pp_sr": _rate(r["pp_runs"], r["pp_balls"]),
                "death_balls": r["death_balls"], "death_sr": _rate(r["death_runs"], r["death_balls"]),
                "boundary_pct": _rate(r["boundaries"], r["balls"]),
                "ipl_innings": r["ipl_innings"], "ipl_sr": _rate(r["ipl_runs"], r["ipl_balls"])}
        for r in wh.query(_BOWL_SQL, p, max_rows=None).dicts():
            if not r["balls"]:
                continue
            out.setdefault(int(r["pid"]), {})["bowl"] = {
                "innings": r["innings"], "overs": _overs(r["balls"]), "wickets": r["wickets"],
                "econ": _econ(r["runs"], r["balls"]),
                "balls_per_wicket": round(r["balls"] / r["wickets"], 1) if r["wickets"] else None,
                "pp_overs": _overs(r["pp_balls"]), "pp_econ": _econ(r["pp_runs"], r["pp_balls"]),
                "death_overs": _overs(r["death_balls"]), "death_econ": _econ(r["death_runs"], r["death_balls"]),
                "ipl_overs": _overs(r["ipl_balls"]), "ipl_econ": _econ(r["ipl_runs"], r["ipl_balls"])}
        for r in wh.query(_ENTRY_SQL, p, max_rows=None).dicts():
            bat = out.get(int(r["pid"]), {}).get("bat") if r["pid"] is not None else None
            if bat is not None:
                bat["entry_over_median"] = round(float(r["entry_median"]), 1)
        for r in wh.query(_SPLIT_BAT_SQL, p, max_rows=None).dicts():
            bat = out.get(int(r["pid"]), {}).get("bat")
            if bat is not None and r["balls"]:
                bat.setdefault("by_comp", {})[r["comp"]] = {"innings": r["innings"], "runs": r["runs"],
                                                            "balls": r["balls"], "sr": _rate(r["runs"], r["balls"])}
        for r in wh.query(_SPLIT_BOWL_SQL, p, max_rows=None).dicts():
            bowl = out.get(int(r["pid"]), {}).get("bowl")
            if bowl is not None and r["balls"]:
                bowl.setdefault("by_comp", {})[r["comp"]] = {"innings": r["innings"], "overs": _overs(r["balls"]),
                                                             "wickets": r["wickets"], "econ": _econ(r["runs"], r["balls"])}
        for f in out.values():
            # W-39: the same prompt every run (replay key, prompt cache): by_comp in a fixed order, IPL first
            for side in ("bat", "bowl"):
                if f.get(side) and f[side].get("by_comp"):
                    f[side]["by_comp"] = dict(sorted(f[side]["by_comp"].items(), key=lambda kv: (kv[0] != "IPL", kv[0])))
            bat = f.get("bat")
            if bat is not None:
                bat["finisher"] = bool(bat["death_balls"] >= FINISHER_DEATH_BALLS and
                                       (bat.get("entry_over_median") or 0) >= FINISHER_ENTRY_OVER)
        _facts_cache[until] = out
        return out


FACTS_NOTE = (f"bat2y / bowl2y: all T20 matches in our data in the {FACT_YEARS} years before the auction "
              f"({val.AUCTION_2027}); opened = innings where the player faced or stood at the non-striker's end for the "
              "first ball; pp = powerplay (overs 1-6); death = overs 16-20; sr = runs per 100 balls; econ = runs per "
              "over; overs are written as cricket writes them (7.5 = 7 overs and 5 balls); entry_over_median = the median over (1-20) in which he came in to bat; finisher = at least "
              f"{FINISHER_DEATH_BALLS} balls faced in overs 16-20 and entry_over_median {FINISHER_ENTRY_OVER} or "
              "later; by_comp = the same 2 years by competition (full rows only). price_band_cr = the price model's "
              "P10 / P50 / P90 in crore. p_sell = chance the player is sold. has_data = false: the player is not "
              "linked to our match data, so there are no numbers for him.")
# What the data cannot say yet (W-32). Code adds these lines to every assistant plan; the model does not write them.
DATA_LIMITS = (
    "Venue fit is not in the data yet: the plan does not use the home ground or its pitch.",
    "Fitness, injuries and availability are not in the data: check them before the auction.",
)


# ---------------------------------------------------------------- the world the agent sees

@dataclass
class World:
    team: dict | None
    players: dict[int, dict]  # pool id -> pool row
    pool_version: int
    teams: list[dict]
    facts: dict[int, dict]
    others: dict[int, dict] = field(default_factory=dict)  # retained (all teams) and unavailable players, by player_id
    scouts: dict[int, dict] = field(default_factory=dict)  # pool id -> SMAT scouting row (app/auction/scouting.py)

    @property
    def cap_cr(self) -> float:
        """The highest bid on one player: the purse less the reserve for every other open slot."""
        if self.team is None:
            return 0.0
        return round(max(0.0, self.team["purse_cr"] - RESERVE_CR * max(self.team["slots"] - 1, 0)), 2)


def load_world(team_code: str | None, pool: dict, teams: list[dict] | None = None) -> World:
    """The facts for one team's plan; team_code None = no team (the question box)."""
    teams = teams or pool_mod.team_state()
    team = next((t for t in teams if t["team"] == team_code), None)
    if team is None and team_code is not None:
        raise ValueError(f"unknown team {team_code}")
    facts = all_facts()
    others: dict[int, dict] = {}
    for t in teams:
        for r in t["retained"]:
            if r["player_id"] is not None:
                others[int(r["player_id"])] = {"name": r["name"], "status": f"retained by {t['team']}",
                                              "role": r["role"], "bowl": r["bowl"], "overseas": r["overseas"],
                                              "salary_cr": r["salary_cr"]}
    if pool_mod.UNAVAILABLE and pool.get("source") == "derived":  # the official list already leaves them out
        names = page_warehouse().query(
            "SELECT player_id, COALESCE(full_name, scorecard_name) AS name FROM core_player WHERE player_id IN "
            "(SELECT UNNEST(:ids))", {"ids": list(pool_mod.UNAVAILABLE)}, max_rows=None).dicts()
        for r in names:
            others[int(r["player_id"])] = {"name": r["name"],
                                          "status": pool_mod.UNAVAILABLE[int(r["player_id"])].split(" (")[0]}
    return World(team, {int(p["id"]): p for p in pool["players"]}, int(pool["pool_version"]), teams, facts, others,
                 scouting.pool_scouts(pool["players"]))


def _compact(facts: dict | None, full: bool) -> dict | None:
    if not facts or full:
        return facts
    return {k: v for k, v in facts.items() if k != "by_comp"}


def has_data(p: dict) -> bool:
    """False for a pool player who is not linked to our match data (an official-list name with no player_id)."""
    return p.get("player_id") is not None


def pool_row(w: World, p: dict, full: bool = True) -> dict:
    """A pool player for the model. full=False leaves out the split by competition (list rows)."""
    f = (w.facts.get(p["player_id"]) or {}) if p.get("player_id") else {}
    row = {"id": p["id"], "name": p["name"], "role": p["role"], "bowl": p.get("bowl"), "bowl_kind": p.get("bowl_kind"),
           "bat_hand": p.get("bat_hand"), "overseas": p["overseas"], "nationality": p.get("nationality"),
           "capped": p.get("capped"), "has_data": has_data(p), "age": p.get("age"), "last_team": p.get("last_team"),
           "base_cr": p["base_cr"], "price_band_cr": [p["p10"], p["p50"], p["p90"]], "p_sell": p["p_sell"],
           "ipl_matches_2y": p.get("ipl_matches_2y")}
    if p.get("set_code"):
        row["set_code"] = p["set_code"]
    if int(p["id"]) in w.scouts:
        sc = w.scouts[int(p["id"])]
        row["smat_12m"] = {k: sc[k] for k in ("smat_matches", "smat_runs", "smat_balls", "smat_sr", "smat_wkts",
                                              "smat_econ")}
    if f.get("bat"):
        row["bat2y"] = _compact(f["bat"], full)
    if f.get("bowl") and (p.get("bowl") or f["bowl"]["overs"] >= 10):
        row["bowl2y"] = _compact(f["bowl"], full)
    return row


NO_DATA_LABEL = "{n} of {m} players have no match data in Crease"


def no_data_count(w: World, role: str | None = None, overseas: bool | None = None,
                  capped: bool | None = None) -> tuple[int, int]:
    """(players with no match data, players) in the pool for a role / overseas / capped group (None = any)."""
    ps = [p for p in w.players.values() if (role is None or p["role"] == role)
          and (overseas is None or p["overseas"] == overseas) and (capped is None or bool(p.get("capped")) == capped)]
    return sum(not has_data(p) for p in ps), len(ps)


def group_name(role: str | None, overseas: bool | None) -> str:
    who = "" if overseas is None else "overseas " if overseas else "Indian "
    return f"{who}{role or 'player'}s" if role else f"{who}players".strip()


# A "best" claim is refused when the pool has players of that kind with no match data (W-20, risk R4)
SUPERLATIVE = re.compile(r"\b(best|strongest|greatest|finest|number one|no\. ?1)\b", re.IGNORECASE)


def superlative_problems(w: World, text: str, groups: set[tuple]) -> list[str]:
    if not isinstance(text, str) or not SUPERLATIVE.search(text):
        return []
    out = []
    for role, overseas in sorted(groups, key=str):
        n, m = no_data_count(w, role, overseas)
        if n:
            out.append(f"do not call a player the best: {n} of {m} {group_name(role, overseas)} in the pool have no "
                       "match data in Crease, so we cannot rank them. Say 'best among the players with data' or "
                       "'highest strike rate in our data'.")
    return out


def other_row(w: World, pid: int) -> dict | None:
    o = w.others.get(pid)
    if o is None:
        return None
    f = w.facts.get(pid) or {}
    row = {"player_id": pid, **o, "in_pool": False}
    if f.get("bat"):
        row["bat2y"] = f["bat"]
    if f.get("bowl"):
        row["bowl2y"] = f["bowl"]
    return row


def team_facts(w: World) -> dict:
    t = w.team
    return {"team": t["team"], "name": t["name"], "purse_cr": t["purse_cr"], "open_slots": t["slots"],
            "overseas_slots": t["overseas_slots"], "squad_size": t["squad_size"], "overseas_held": t["overseas_held"],
            "role_counts": t["counts"], "max_single_bid_cr": w.cap_cr, "reserve_per_other_slot_cr": RESERVE_CR,
            "retained": [{**((other_row(w, int(r["player_id"])) if r["player_id"] is not None else None)
                             or {"name": r["name"], "role": r["role"], "bowl": r["bowl"], "overseas": r["overseas"],
                                 "salary_cr": r["salary_cr"], "note": "no match data"}), "status": "retained"}
                         for r in t["retained"]]}


def role_market(w: World, role: str, overseas: bool | None = None) -> dict:
    """Supply and demand for a role: the pool's players, their price bands, and how many teams lack the role."""
    if role not in ROLES:
        return {"error": f"role must be one of {list(ROLES)}"}
    ps = [p for p in w.players.values() if p["role"] == role and (overseas is None or p["overseas"] == overseas)]
    demand = [t["team"] for t in w.teams if any(g["role"] == role for g in plans_mod._gaps(t))]
    top = sorted(ps, key=lambda p: -p["p50"])[:8]
    n_none = sum(not has_data(p) for p in ps)
    return {"role": role, "overseas": overseas, "players_in_pool": len(ps), "players_no_data": n_none,
            "label": NO_DATA_LABEL.format(n=n_none, m=len(ps)),
            "expected_sold": round(sum(p["p_sell"] for p in ps), 1),
            "p50_median_cr": round(median([p["p50"] for p in ps]), 2) if ps else None,
            "teams_short_of_role": len(demand), "teams": demand,
            "top_by_p50": [{"id": p["id"], "name": p["name"], "overseas": p["overseas"],
                            "price_band_cr": [p["p10"], p["p50"], p["p90"]], "p_sell": p["p_sell"]} for p in top]}


# ---------------------------------------------------------------- sources and their numbers

def _numbers(value, out: set[float]) -> set[float]:
    if isinstance(value, bool) or value is None:
        return out
    if isinstance(value, (int, float)):
        out.add(float(value))
    elif isinstance(value, dict):
        for v in value.values():
            _numbers(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _numbers(v, out)
    return out


class Registry:
    """Every source the plan may cite, with its numbers: TEAM, P<id> (a pool player), W<id> (a retained or
    unavailable player, by warehouse id), MKT:<role>, MKT:<role>:overseas|domestic, A<n> (answers), L<n> (a list
    from list_pool in this run)."""

    def __init__(self, w: World, answers: core.Sources | None, lists: dict[str, dict] | None = None):
        self.w, self.answers, self.lists = w, answers, lists if lists is not None else {}

    def get(self, sid: str) -> dict | None:
        if not isinstance(sid, str):
            return None
        if sid == "TEAM":
            if self.w.team is None:
                return None
            return {"label": f"{self.w.team['name']}: purse, slots and squad", "data": team_facts(self.w)}
        if sid in self.lists:
            out = self.lists[sid]
            return {"label": out["title"], "data": {k: out[k] for k in ("matches", "players_in_group",
                                                                        "players_no_data", "players")}}
        m = re.fullmatch(r"P(\d+)", sid)
        if m and int(m.group(1)) in self.w.players:
            p = self.w.players[int(m.group(1))]
            return {"label": p["name"], "data": pool_row(self.w, p)}
        m = re.fullmatch(r"W(\d+)", sid)
        if m:
            row = other_row(self.w, int(m.group(1)))
            return {"label": row["name"], "data": row} if row else None
        m = re.fullmatch(r"MKT:(\w+)(?::(overseas|domestic))?", sid)
        if m and m.group(1) in ROLES:
            ov = None if m.group(2) is None else m.group(2) == "overseas"
            return {"label": f"Pool market: {m.group(1)}" + (f" ({m.group(2)})" if m.group(2) else ""),
                    "data": role_market(self.w, m.group(1), ov)}
        if core.is_answer_id(sid) and self.answers is not None:
            a = self.answers.get(sid)
            if a is None or a.get("status") != "answered":
                return None
            return {"label": a["question"], "question": a["question"], "answer": a.get("text"),
                    "numbers": set(float(v) for v in a["numbers"].values())}
        return None

    def numbers(self, sid: str) -> set[float]:
        s = self.get(sid)
        if s is None:
            return set()
        return s["numbers"] if "numbers" in s else _numbers(s["data"], set())

    def evidence(self, ids: list) -> list[dict]:
        out = []
        for sid in ids:
            s = self.get(sid)
            if s is not None:
                e = {"id": sid, "label": s["label"]}
                if "question" in s:
                    e |= {"question": s["question"], "answer": s["answer"]}
                out.append(e)
        return out


# ---------------------------------------------------------------- tools (free: no model)

BOWL_KINDS = ("right-arm pace", "left-arm pace", "off-spin", "leg-spin", "left-arm orthodox", "left-arm wrist-spin")
LIST_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "role": {"type": "string", "enum": list(ROLES)},
    "bowl": {"type": "string", "enum": ["pace", "spin"]},
    "bowl_kind": {"type": "string", "enum": list(BOWL_KINDS),
                  "description": "players with no match data have no known kind, so they are left out"},
    "overseas": {"type": "boolean"},
    "opener": {"type": "boolean", "description": "only players who opened in at least half their innings (min 5)"},
    "max_p50_cr": {"type": "number"},
    "min_innings": {"type": "integer", "description": "batting innings in 2 years"},
    "finisher": {"type": "boolean", "description": "only finishers (see the note)"},
    "capped": {"type": "boolean", "description": "true: capped (played international cricket); false: uncapped"},
    "sort": {"type": "string", "enum": ["p50", "bat_sr", "pp_sr", "death_sr", "bat_avg", "bowl_econ", "death_econ",
                                         "wickets", "age", "p_sell"]},
    "limit": {"type": "integer", "description": f"1-{LIST_LIMIT}"}}}

IDS_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ids"], "properties": {
    "ids": {"type": "array", "items": {"type": "string"},
            "description": "1-5 source IDs: P<id> for a pool player, W<id> for a retained or unavailable player"}}}

FIND_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["name"],
               "properties": {"name": {"type": "string", "description": "part of a player's name"}}}

MARKET_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["role"], "properties": {
    "role": {"type": "string", "enum": list(ROLES)}, "overseas": {"type": "boolean"}}}

_SORTS = {
    "p50": (lambda r: r["price_band_cr"][1], True),
    "bat_sr": (lambda r: (r.get("bat2y") or {}).get("sr"), True),
    "pp_sr": (lambda r: (r.get("bat2y") or {}).get("pp_sr"), True),
    "death_sr": (lambda r: (r.get("bat2y") or {}).get("death_sr"), True),
    "bat_avg": (lambda r: (r.get("bat2y") or {}).get("avg"), True),
    "bowl_econ": (lambda r: (r.get("bowl2y") or {}).get("econ"), False),
    "death_econ": (lambda r: (r.get("bowl2y") or {}).get("death_econ"), False),
    "wickets": (lambda r: (r.get("bowl2y") or {}).get("wickets"), True),
    "age": (lambda r: r.get("age"), False),
    "p_sell": (lambda r: r.get("p_sell"), True),
}


def fact_tools(w: World, lists: dict[str, dict] | None = None) -> list[Tool]:
    """The free tools. With `lists`, each list_pool result is kept as source L<n> (the question box)."""
    def list_pool(ctx: ToolContext, role=None, bowl=None, overseas=None, opener=None, max_p50_cr=None,
                  min_innings=None, finisher=None, capped=None, sort="p50", limit=15, bowl_kind=None) -> dict:
        group, rows = [], []
        for p in w.players.values():
            if role and p["role"] != role or bowl and p.get("bowl") != bowl:
                continue
            if overseas is not None and p["overseas"] != overseas:
                continue
            if capped is not None and bool(p.get("capped")) != capped:
                continue
            if max_p50_cr is not None and p["p50"] > max_p50_cr:
                continue
            group.append(p)  # the filters that do not need match data
            if bowl_kind and p.get("bowl_kind") != bowl_kind:  # a data filter: unknown kind = no data
                continue
            r = pool_row(w, p, full=False)
            bat = r.get("bat2y") or {}
            if opener and not (bat.get("innings", 0) >= 5 and (bat.get("opened_pct") or 0) >= 50):
                continue
            if min_innings and bat.get("innings", 0) < min_innings:
                continue
            if finisher is not None and bool(bat.get("finisher")) != finisher:
                continue
            rows.append(r)
        key, desc = _SORTS.get(sort or "p50", _SORTS["p50"])
        have = [r for r in rows if key(r) is not None]
        have.sort(key=key, reverse=desc)
        rows = have + [r for r in rows if key(r) is None]
        n = max(1, min(int(limit or 15), LIST_LIMIT))
        n_none = sum(not has_data(p) for p in group)
        out = {"matches": len(rows), "players_in_group": len(group), "players_no_data": n_none,
               "label": NO_DATA_LABEL.format(n=n_none, m=len(group)),
               "players": [{"source_id": f"P{r['id']}", **r} for r in rows[:n]], "note": FACTS_NOTE}
        if n_none:
            out["warning"] = (f"{n_none} of the {len(group)} players in this group (before the data filters) have no "
                              "match data in Crease. Do not call any player the best of this group.")
        if lists is not None:
            sid = f"L{len(lists) + 1}"
            lists[sid] = {**out, "title": f"Pool list {sid}", "filters": {
                "role": role, "bowl": bowl, "bowl_kind": bowl_kind, "overseas": overseas, "capped": capped, "opener": opener,
                "finisher": finisher, "min_innings": min_innings, "max_p50_cr": max_p50_cr, "sort": sort}}
            out = {"source_id": sid, **out}
        return out

    def get_players(ctx: ToolContext, ids=None) -> dict:
        out = []
        for sid in (ids or [])[:5]:
            m = re.fullmatch(r"([PW])(\d+)", str(sid).strip())
            if not m:
                out.append({"id": sid, "error": "use P<id> or W<id>"})
            elif m.group(1) == "P" and int(m.group(2)) in w.players:
                out.append({"source_id": f"P{m.group(2)}", "in_pool": True,
                            **pool_row(w, w.players[int(m.group(2))])})
            elif (row := other_row(w, int(m.group(2)))) is not None:
                out.append({"source_id": f"W{m.group(2)}", **row})
            else:
                out.append({"id": sid, "error": "not in the pool, not retained, not known"})
        return {"players": out, "note": FACTS_NOTE}

    def find_player(ctx: ToolContext, name="") -> dict:
        q = name.strip().lower()
        if len(q) < 3:
            return {"error": "give at least 3 letters"}
        hits = [{"source_id": f"P{p['id']}", "name": p["name"], "in_pool": True, "role": p["role"],
                 "overseas": p["overseas"]} for p in w.players.values() if q in p["name"].lower()]
        hits += [{"source_id": f"W{pid}", "name": o["name"], "in_pool": False, "status": o["status"]}
                 for pid, o in w.others.items() if q in (o["name"] or "").lower()]
        return {"players": hits[:10]}

    def get_role_market(ctx: ToolContext, role="", overseas=None) -> dict:
        sid = f"MKT:{role}" + ("" if overseas is None else ":overseas" if overseas else ":domestic")
        return {"source_id": sid, **role_market(w, role, overseas)}

    return [
        Tool("list_pool", "List players in the auction pool with filters, sorted. Each row has a source_id to cite.",
             LIST_SCHEMA, list_pool),
        Tool("get_players", "Full rows of 1-5 players (pool P<id>, or retained / unavailable W<id>) to compare.",
             IDS_SCHEMA, get_players),
        Tool("find_player", "Find a player by name in the pool, in the retained squads, or among unavailable players.",
             FIND_SCHEMA, find_player),
        Tool("get_role_market", "Supply and demand for a role: pool size, price bands, teams short of the role.",
             MARKET_SCHEMA, get_role_market),
    ]


FREE = frozenset({"list_pool", "get_players", "find_player", "get_role_market", "submit_auction_plan"})


# ---------------------------------------------------------------- the plan and its checks

_PICK = {"type": "object", "additionalProperties": False,
         "required": ["player_id", "max_bid_cr", "reason", "evidence_ids"],
         "properties": {"player_id": {"type": "integer", "description": "the pool id (the number in P<id>)"},
                        "max_bid_cr": {"type": "number"},
                        "reason": {"type": "string", "description": "why this player, with numbers from the sources"},
                        "evidence_ids": {"type": "array", "items": {"type": "string"}}}}

SUBMIT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["summary", "needs"], "properties": {
    "summary": {"type": "object", "additionalProperties": False, "required": ["text", "evidence_ids"],
                "properties": {"text": {"type": "string"}, "evidence_ids": {"type": "array", "items": {"type": "string"}}}},
    "needs": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["need", "priority", "first_choice"],
        "properties": {"need": {"type": "string", "description": "e.g. 'aggressive overseas opener'"},
                       "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                       "overseas": {"type": "boolean", "description": "true: overseas only; false: Indian only"},
                       "first_choice": _PICK,
                       "backups": {"type": "array", "items": _PICK, "description": f"0-{MAX_BACKUPS} backups"}}}},
    "risks": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["text", "evidence_ids"],
        "properties": {"text": {"type": "string"}, "evidence_ids": {"type": "array", "items": {"type": "string"}}}}}}}


@dataclass
class Review:
    plan: dict | None = None
    problems: list[str] = field(default_factory=list)  # each one the model can fix
    dropped: list[dict] = field(default_factory=list)
    usable: bool = False  # the budget checks pass and at least one need is left
    budget_problems: list[str] = field(default_factory=list)  # X-5: purse, slots, backups (the plan chat refuses)

    @property
    def clean(self) -> bool:
        return self.usable and not self.problems


def _cr(x) -> float | None:
    return round(float(x), 2) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


# fixed numbers a text may always use: the counting constants, the 2-year window and the season years
ALWAYS = {float(c) for c in CONSTANTS} | {float(FACT_YEARS)} | {float(y) for y in range(2020, 2028)}


class Checker:
    def __init__(self, w: World, reg: Registry):
        self.w, self.reg = w, reg
        self.team_numbers = _numbers(team_facts(w), set()) if w.team is not None else set()

    def text_problems(self, text: str, ids: list, extra: set[float], groups: set[tuple] | None = None) -> list[str]:
        """Empty, too long, unknown sources, numbers not in the cited sources, and a "best" claim for a group
        (role, overseas) of the pool that has players with no match data."""
        if not isinstance(text, str) or not text.strip():
            return ["the text is empty"]
        if len(text) > MAX_TEXT_CHARS:
            return [f"the text is longer than {MAX_TEXT_CHARS} characters"]
        bad_ids = [i for i in ids if self.reg.get(i) is None]
        known = set(extra) | self.team_numbers | ALWAYS
        for sid in ids:
            known |= self.reg.numbers(sid)
        out = [f"unknown or unusable source {i}" for i in bad_ids]
        # F2: a share x100 matches only a number written as a percent (85% of the purse, not 85 runs)
        out += [f"the number {raw} is not in the cited sources"
                for v, d, raw, pct in numbers_in_text(text, with_pct=True) if not number_supported(v, d, known, pct)]
        # W-53 F3: a retained player's salary is in the TEAM facts (so the number check passes it), but the plan
        # page is public: the plan text must not say it.
        if leakcheck is not None:
            pay = {o["name"]: o["salary_cr"] for o in self.w.others.values() if o.get("salary_cr") is not None}
            hit = leakcheck.salary(text, pay)
            if hit:
                out.append(f"do not write a salary in the plan ({hit.split(':')[0]}): the plan page is public")
        return out + superlative_problems(self.w, text, groups or set())

    def pick(self, x: dict, overseas: bool | None, plan_numbers: set[float]) -> tuple[dict | None, list[str]]:
        pid = x.get("player_id")
        p = self.w.players.get(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
        if p is None:
            o = self.w.others.get(pid) if isinstance(pid, int) else None
            return None, [f"player {pid} is not in the auction pool" + (f" ({o['name']}: {o['status']})" if o else "")]
        bid, probs = _cr(x.get("max_bid_cr")), []
        if overseas is not None and p["overseas"] != overseas:
            probs.append(f"{p['name']} is {'an overseas' if p['overseas'] else 'an Indian'} player; the need says "
                         f"{'overseas' if overseas else 'Indian'}")
        if bid is None or bid < p["base_cr"]:
            probs.append(f"{p['name']}: the maximum bid must be at least the base price {p['base_cr']} cr")
        elif bid > self.w.cap_cr:
            probs.append(f"{p['name']}: the maximum bid {bid} cr is above the team's limit {self.w.cap_cr} cr")
        ids = [i for i in (x.get("evidence_ids") or []) if isinstance(i, str)]
        cited = list(dict.fromkeys([f"P{p['id']}"] + ids))  # the pick's own row once (X-5: the chat round trip)
        own = _numbers(pool_row(self.w, p), set())
        probs += [f"{p['name']}: {e}" for e in self.text_problems(x.get("reason"), ids, own | plan_numbers,
                                                                  {(p["role"], p["overseas"])})]
        if probs:
            return None, probs
        return {"player_id": p["id"], "name": p["name"], "role": p["role"], "bowl": p.get("bowl"),
                "overseas": p["overseas"], "age": p.get("age"), "base_cr": p["base_cr"],
                "price_band_cr": [p["p10"], p["p50"], p["p90"]], "p_sell": p["p_sell"], "max_bid_cr": bid,
                "reason": x["reason"].strip(), "evidence": self.reg.evidence(cited),
                "bat2y": (self.w.facts.get(p["player_id"]) or {}).get("bat") if p.get("player_id") else None,
                "bowl2y": (self.w.facts.get(p["player_id"]) or {}).get("bowl") if p.get("player_id") else None}, []


def budget_view(w: World, needs: list[dict]) -> dict:
    t = w.team
    first = round(sum(n["first_choice"]["max_bid_cr"] for n in needs), 2)
    reserve = round(RESERVE_CR * max(t["slots"] - len(needs), 0), 2)
    return {"purse_cr": t["purse_cr"], "open_slots": t["slots"], "overseas_slots": t["overseas_slots"],
            "first_choice_total_cr": first, "reserve_other_slots_cr": reserve,
            # F2: the share of the purse the first choices use, made by code, so a true percent has its own cell
            "first_choice_share_of_purse": round(first / t["purse_cr"], 3) if t["purse_cr"] else None,
            "left_after_cr": round(t["purse_cr"] - first - reserve, 2), "max_single_bid_cr": w.cap_cr}


def review_plan(body: dict, w: World, checker: Checker) -> Review:
    r = Review()
    t = w.team
    raw_needs = [n for n in (body.get("needs") or []) if isinstance(n, dict)][:MAX_NEEDS]
    if len(body.get("needs") or []) > MAX_NEEDS:
        r.problems.append(f"at most {MAX_NEEDS} needs")
    # every bid is a number the texts may use, and the budget figures too
    bids = {_cr(x.get("max_bid_cr")) for n in raw_needs
            for x in [n.get("first_choice") or {}] + list(n.get("backups") or []) if isinstance(x, dict)}
    plan_numbers = {b for b in bids if b is not None}
    needs, used = [], set()
    for i, n in enumerate(raw_needs):
        label = f"need {i + 1} ({str(n.get('need'))[:40]})"
        ov = n.get("overseas") if isinstance(n.get("overseas"), bool) else None
        first, probs = checker.pick(n.get("first_choice") or {}, ov, plan_numbers)
        if first is not None and first["player_id"] in used:
            first, probs = None, [f"{first['name']} is already a pick in another need"]
        if first is None:
            r.problems += [f"{label}: {p}" for p in probs]
            r.dropped.append({"need": n.get("need"), "why": probs[:3]})
            continue
        used.add(first["player_id"])
        backups = []
        for b in (n.get("backups") or [])[:MAX_BACKUPS]:
            got, bp = checker.pick(b if isinstance(b, dict) else {}, ov, plan_numbers)
            if got is not None and got["player_id"] in used:
                got, bp = None, [f"{got['name']} is already a pick in another need"]
            if got is None:
                r.problems += [f"{label} backup: {p}" for p in bp]
                r.dropped.append({"need": n.get("need"), "backup": b.get("player_id") if isinstance(b, dict) else None,
                                  "why": bp[:3]})
                continue
            used.add(got["player_id"])
            backups.append(got)
        needs.append({"need": str(n.get("need") or "").strip()[:80], "priority": n.get("priority", "medium"),
                      "overseas": ov, "first_choice": first, "backups": backups})
    # budget checks over the needs that are left (these reject the submit)
    budget_probs = []
    if not needs:
        budget_probs.append("no need is left after the checks")
    if len(needs) > t["slots"]:
        budget_probs.append(f"{len(needs)} needs but only {t['slots']} open slots")
    ov_first = sum(1 for n in needs if n["first_choice"]["overseas"])
    if ov_first > t["overseas_slots"]:
        budget_probs.append(f"{ov_first} overseas first choices but only {t['overseas_slots']} overseas slots")
    b = budget_view(w, needs)
    if b["left_after_cr"] < -0.005:
        budget_probs.append(f"the first choices ({b['first_choice_total_cr']} cr) plus {RESERVE_CR} cr for each other "
                            f"open slot ({b['reserve_other_slots_cr']} cr) are more than the purse {t['purse_cr']} cr")
    for n in needs:
        room = round(t["purse_cr"] - (b["first_choice_total_cr"] - n["first_choice"]["max_bid_cr"])
                     - b["reserve_other_slots_cr"], 2)
        for x in n["backups"]:
            if x["max_bid_cr"] > room + 0.005:
                budget_probs.append(f"backup {x['name']}: {x['max_bid_cr']} cr is more than the {room} cr left when "
                                    f"the first choice of '{n['need']}' goes elsewhere")
    plan_numbers |= _numbers(b, set())
    summary = body.get("summary") or {}
    s_ids = [i for i in (summary.get("evidence_ids") or []) if isinstance(i, str)]
    groups = {(x["role"], x["overseas"]) for n in needs for x in [n["first_choice"]] + n["backups"]}
    s_probs = checker.text_problems(summary.get("text"), s_ids, plan_numbers | _pick_numbers(needs), groups)
    risks = []
    for k, x in enumerate((body.get("risks") or [])[:6]):
        ids = [i for i in (x.get("evidence_ids") or []) if isinstance(i, str)] if isinstance(x, dict) else []
        rp = checker.text_problems(x.get("text") if isinstance(x, dict) else None, ids,
                                   plan_numbers | _pick_numbers(needs), groups)
        if rp:
            r.problems += [f"risk {k + 1}: {p}" for p in rp]
            continue
        risks.append({"text": x["text"].strip(), "evidence": checker.reg.evidence(ids)})
    r.problems += [f"summary: {p}" for p in s_probs] + budget_probs
    r.budget_problems = list(budget_probs)
    r.usable = not budget_probs and not s_probs and bool(needs)
    if r.usable:
        r.plan = {"summary": {"text": summary["text"].strip(), "evidence": checker.reg.evidence(s_ids)},
                  "needs": needs, "budget": b, "risks": risks}
    return r


def _pick_numbers(needs: list[dict]) -> set[float]:
    """Numbers of the picked players' rows: the summary may say a pick's strike rate or price band."""
    out: set[float] = set()
    for n in needs:
        for x in [n["first_choice"]] + n["backups"]:
            _numbers({k: x.get(k) for k in ("base_cr", "price_band_cr", "p_sell", "age", "bat2y", "bowl2y")}, out)
    return out


def _problems_for_model(r: Review) -> list[str]:
    return r.problems[:30]


def submit_tool(w: World, checker: Checker, state: dict, emit=None) -> Tool:
    def submit_auction_plan(ctx: ToolContext, **body) -> dict:
        ctx.submits += 1
        emit and emit({"stage": "checking", "submit": ctx.submits})
        r = review_plan(body, w, checker)
        best = state.get("best")
        if r.usable and (best is None or len(r.plan["needs"]) >= len(best.plan["needs"])):
            state["best"] = r
        state["last"] = r
        if r.clean or ctx.submits >= MAX_SUBMITS:
            ctx.answer = {"final": True}
            return {"received": True, "needs_kept": len(r.plan["needs"]) if r.plan else 0}
        return {"usable": r.usable, "problems": _problems_for_model(r),
                "message": "Fix the problems and call submit_auction_plan again with the whole plan. This is your "
                           "last submit."}

    return Tool("submit_auction_plan", "Submit the whole auction plan. Code checks every player, bid and number.",
                SUBMIT_SCHEMA, submit_auction_plan)


# ---------------------------------------------------------------- prompts

RULES = """You are the auction strategist of an IPL franchise for the 2027 mini auction. Plan who to buy, the most to
pay for each, and the backup when the first choice goes to another team.

How to work
1. Read the team facts: purse, open slots, overseas slots, the retained squad with their 2-year numbers, and the
   brief (if the user gave one). Work out the needs: a role that the squad lacks, a weak spot (for example no
   aggressive opener, no death bowler, too few spinners), or a player who left. A player marked unavailable will not
   play: do not plan for him; you may compare others with his numbers.
2. Start from the code's shortlists (per need, with each player's 2-year numbers). Use list_pool, find_player and
   get_players only for what they lack: a need the shortlists do not cover (from the brief or your own reading of
   the squad), a split by competition, or a retained player's numbers. You have at most 8 turns.
   Read the scouting list too: uncapped Indian players with a strong SMAT season (smat_12m). Scouting young
   domestic players is a big part of a real auction. Where one fits a need, use him as a first choice for a
   low-priority need or as a backup, and give his SMAT numbers in the reason.
   Compare the candidates with the retained players they would
   play with or replace, on the numbers that matter for the role (openers: powerplay strike rate and how often they
   opened; finishers: strike rate; bowlers: economy by phase and wickets). Use get_role_market to judge how many
   teams want the same role (bidding wars) and how many good players are in the pool.
3. Ask questions (tool `ask`) when the pool rows do not answer what you need: for example a player's record in
   the IPL, against pace or spin, at the home ground, or in one phase. Ask only what changes a decision.
4. Set the bids to win the players you need. The hard limits: a maximum bid is at least the base price and at
   most max_single_bid_cr; the first choices together, plus 0.3 cr for each other open slot, fit the purse; a
   backup's bid fits what is left when the first choice of its need goes elsewhere; overseas first choices fit the
   overseas slots. Inside these limits:
   - The maximum bid is the most you will pay, not the price you expect. Other teams bid too. For a high-priority
     first choice with p_sell 0.6 or more, set the maximum bid between P50 and P90 (near P90 when
     teams_short_of_role in get_role_market is 4 or more). A maximum bid below P50 for such a player will lose him.
   - Only a player with p_sell under 0.3 is likely to go near his base price.
   - Use the purse. A real team spends most of it. Unless the pool has no player worth it, the first choices
     together should use 60-85% of the purse; keep the rest for the backups and the other open slots. If you
     commit less, say why in the summary.
5. Call submit_auction_plan once with the whole plan: needs in priority order for most of the open slots (at
   least open_slots - 2, at most 8), each with a first choice and 1-3 backups where the pool has them; a summary
   of 2-4 sentences; 1-4 risks.

Rules for the text
- Every number in a reason, the summary or a risk must come from a source you cite in evidence_ids: TEAM (the team
  facts), P<id> (a pool player), W<id> (a retained or unavailable player), MKT:<role> (get_role_market) or A<n> (an
  answer). A pick's own row and the plan's bids and budget figures are always allowed. Write numbers as the source
  gives them; do not compute new ones (no sums, differences or ratios of your own).
- Player IDs in the plan are pool IDs (the number in P<id>). Name players by name in the text.
- Write short, plain sentences for a coach. No team or player names that are not in the data.
- Some pool players have no match data in Crease (has_data false). When a list says so, do not call any player the
  best of that group; say "best among the players with data" or name the number you compare.
"""


# ---------------------------------------------------------------- run

@dataclass
class AuctionResult:
    status: str  # ok, rejected, no_submit, model_error, rules
    team: str
    plan: dict | None = None  # the checked plan with engine targets, or the rules plan
    rules_plan: dict | None = None
    problems: list[str] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)
    error_kind: str | None = None
    error: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    submits: int = 0
    ms: int = 0


def engine_targets(needs: list[dict]) -> list[dict]:
    """The engine's target list (web/src/auction/engine.ts): tier 1 = first choices, tier 2 = backups."""
    out = []
    for n in needs:
        for tier, x in [(1, n["first_choice"])] + [(2, b) for b in n["backups"]]:
            out.append({"player_id": x["player_id"], "name": x["name"], "tier": tier, "max_bid_cr": x["max_bid_cr"],
                        "reason": f"{n['need']}: {x['reason']}"[:300], "basis": "AI auction agent"})
    return out


SHORTLIST_HIGH, SHORTLIST_MEDIUM = 20, 15  # W-47: players a need gets (high / medium priority)
SCOUT_LIMIT = 15  # players on the SMAT scouting list (8 Dec)


def scouting_list(w: World) -> tuple[dict, dict[str, dict]]:
    """Uncapped Indian pool players with a strong SMAT season (scouting.py rule) whom the team can pay, best first.
    A separate list: the need shortlists sort by P50 x p_sell, so these cheap players rarely reach them."""
    fit = [w.players[i] for i in w.scouts if w.players[i]["p10"] <= w.cap_cr]
    fit.sort(key=lambda p: (-w.scouts[int(p["id"])]["score"], p["name"]))
    top = fit[:SCOUT_LIMIT]
    rows = {f"P{p['id']}": pool_row(w, p, full=False) for p in top}
    return {"rule": "uncapped Indian; SMAT in the last 12 months: strike rate 150+ on 100+ balls, or 8+ wickets "
                    "at an economy of 7.5 or less on 120+ balls", "players_that_pass": len(w.scouts),
            "ids": [f"P{p['id']}" for p in top]}, rows


def shortlists(w: World) -> tuple[list[dict], dict[str, dict]]:
    """Per squad need (the rules plan's gaps): the pool players who fit it and whom the team can pay (P10 within the
    limit; overseas only with an overseas slot), by P50 x p_sell. Made by code, so the model needs fewer tool turns.
    Returns (one entry per need, the player rows by source id). The rows are P<id> sources, not TEAM."""
    out, rows = [], {}
    for g in plans_mod._gaps(w.team):
        fit = [p for p in w.players.values() if plans_mod.need_weight(p, [{**g, "priority": "high"}]) == 1.0
               and (w.team["overseas_slots"] > 0 or not p["overseas"]) and p["p10"] <= w.cap_cr]
        fit.sort(key=lambda p: (-(p["p50"] * p["p_sell"]), p["name"]))
        top = fit[:SHORTLIST_HIGH if g["priority"] == "high" else SHORTLIST_MEDIUM]
        n_none = sum(not has_data(p) for p in fit)
        out.append({"need": g["role"], "priority": g["priority"], "count": g["count"], "players_that_fit": len(fit),
                    "label": NO_DATA_LABEL.format(n=n_none, m=len(fit)), "ids": [f"P{p['id']}" for p in top]})
        for p in top:
            rows[f"P{p['id']}"] = pool_row(w, p, full=False)
    return out, rows


def user_message(w: World, brief: str | None) -> str:
    lists, rows = shortlists(w)
    scout, scout_rows = scouting_list(w)
    rows = {**rows, **scout_rows}
    payload = {"team": team_facts(w), "pool_version": w.pool_version, "pool_players": len(w.players),
               "unavailable": [{"source_id": f"W{pid}", "name": o["name"], "status": o["status"]}
                               for pid, o in w.others.items() if not o["status"].startswith("retained")],
               "rules": {k: v for k, v in pool_mod.rules().items() if k in ("squad_min", "squad_max", "overseas_max")},
               "note": FACTS_NOTE}
    text = "Plan the auction for this team. Team facts (JSON, source TEAM):\n" + json.dumps(
        payload, default=str, separators=(",", ":"))
    text += ("\n\nShortlists made by code (JSON): for each squad need, the pool players who fit it and whom the team "
             "can pay, by P50 x p_sell. Each player row is its own source P<id> (cite it; it is not TEAM):\n"
             + json.dumps({"needs": lists, "scouting": scout, "players": rows}, default=str, separators=(",", ":")))
    if brief and brief.strip():
        text += "\n\nBrief from the user (a wish, not data; check it against the data):\n" + brief.strip()[:600]
    return text


def make_auction_plan(team_code: str, pool: dict, provider: Provider | None, *, brief: str | None = None,
                      teams: list[dict] | None = None, deadline_s: float | None = DEADLINE_S, emit=None,
                      budget: core.Budget | None = None, roles: tuple[str, ...] = ("auction_plan",
                                                                                  "auction_plan_fallback"),
                      hist: dict | None = None) -> AuctionResult:
    """The checked AI plan for one team, or the rules plan (status says which). The plan keeps the rules plan's
    gaps and modifiers, so the mock auction engine can use it as it is."""
    started = time.monotonic()
    teams = teams or pool_mod.team_state()
    w = load_world(team_code, pool, teams)
    rules = {**plans_mod.make_plan(w.team, pool["players"], (hist or {}).get(team_code, {}), w.pool_version),
             "data_limits": list(DATA_LIMITS)}
    out = AuctionResult("rules", team_code, plan=rules, rules_plan=rules)
    if provider is None:
        out.ms = int((time.monotonic() - started) * 1000)
        return out
    from app.gameplan.agent import call_log

    ctx = ToolContext(allowed=frozenset())
    answers = core.Sources()
    budget = budget or core.Budget()
    reg = Registry(w, answers)
    checker = Checker(w, reg)
    state: dict = {}
    cancel = threading.Event()
    tools = fact_tools(w) + [core.ask_tool(provider, answers, budget, emit, as_of=None, cancel=cancel),
                             submit_tool(w, checker, state, emit)]
    ctx.calls.append(ToolCall("team_state", {"team": team_code}, {"purse_cr": w.team["purse_cr"],
                                                                  "slots": w.team["slots"]}, False, 0))
    run = core.run_planner(provider, roles, system=[RULES, core.ASK_RULES.format(max_questions=budget.max_questions)],
                           tools=tools, user=user_message(w, brief), ctx=ctx, deadline_s=deadline_s,
                           max_turns=MAX_TURNS, max_tool_calls=ASK_CALLS, free=FREE, cancel=cancel)
    out.usage.add(run.usage)
    out.usage.add(budget.usage)
    out.cost_usd = run.cost_usd + budget.usd
    out.turns = run.turns
    out.models = run.models + [m for m in budget.models if m not in run.models]
    out.questions = answers.public()
    out.tool_calls = call_log(ctx)
    out.submits = ctx.submits
    if run.error is not None:
        out.status, out.error_kind, out.error = "model_error", getattr(run.error, "kind", "error"), str(run.error)[:500]
    best, last = state.get("best"), state.get("last")
    if best is not None:
        out.status, out.error_kind, out.error = "ok", None, None
        out.problems, out.dropped = list(best.problems), list(best.dropped)
        if run.error is not None:
            out.problems.append(f"the fix turn did not finish ({getattr(run.error, 'kind', 'error')}): "
                                "the first checked plan is used")
        # source 'model' (the auction_team_plans CHECK allows rules, model, manual); rules_targets stay for the
        # switch agent_auction_teams = off
        out.plan = {**rules, "source": "model", "writer": "model", "targets": engine_targets(best.plan["needs"]),
                    "rules_targets": rules["targets"],
                    "agent": {**best.plan, "questions": out.questions, "dropped": best.dropped,
                              "brief": (brief or "").strip()[:600] or None, "models": out.models}}
    elif last is not None:
        out.status = "rejected"
        out.problems, out.dropped = list(last.problems), list(last.dropped)
    elif run.loop is not None:
        out.status = "no_submit"
        out.problems = [f"no submit_auction_plan (loop ended: {run.loop.status})"]
    out.ms = int((time.monotonic() - started) * 1000)
    return out


# ---------------------------------------------------------------- question box (W-20)
#
# A signed-in user asks one question about the pool ("best overseas finisher available"). The model uses the free
# tools only (no `ask`) and submits a short answer with the players it names and the sources it cites. Code checks
# every player (in the pool) and every number (in the cited sources), refuses a "best" claim for a group with
# unlinked players, and adds the "N of M players have no match data in Crease" line itself.

QUESTION_DEADLINE_S = 90
QUESTION_TURNS = 8
QUESTION_MAX_PLAYERS = 8
QUESTION_MAX_CHARS = 300
try:  # a role of its own when session P adds it to app/llm (Sonnet medium); else the AI-franchise role
    from app.llm.base import ROLES as _LLM_ROLES
except ImportError:  # pragma: no cover
    _LLM_ROLES = ()
QUESTION_ROLES = ("auction_question",) if "auction_question" in _LLM_ROLES else ("auction_team",)

ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["text", "player_ids", "evidence_ids"],
                 "properties": {
                     "text": {"type": "string", "description": "the answer: 1-4 short sentences"},
                     "player_ids": {"type": "array", "items": {"type": "integer"},
                                    "description": f"0-{QUESTION_MAX_PLAYERS} pool ids (the number in P<id>) the "
                                                   "answer names, best first"},
                     "evidence_ids": {"type": "array", "items": {"type": "string"},
                                      "description": "sources of the numbers: L<n>, P<id>, W<id>, MKT:<role>"}}}

QUESTION_RULES = """You answer one question about the players in the IPL 2027 mini-auction pool for a fan or a coach.

How to work
1. Find the players with list_pool (filters: role, bowl, overseas, capped, opener, finisher, min_innings,
   max_p50_cr; sort), find_player and get_players. A keeper is a player with role "keeper" (the official list role).
   A finisher has the finisher flag (see the note). by_comp in get_players splits the 2 years by competition.
2. Call submit_answer once: the text (1-4 short sentences), the pool ids of the players you name (best first, at
   most 8), and the source ids of every number.

Rules
- Every number in the text must come from a cited source: L<n> (a list_pool result), P<id> (a pool player), W<id>
  (a retained player) or MKT:<role>. Write numbers as the source gives them; do not compute new ones.
- Name only players in the pool. A player who is not in the pool is not available in this auction.
- Some pool players have no match data in Crease (has_data false). If a list warns about them, do not call any
  player the best: say "best among the players with data" or "highest death-overs strike rate in our data".
- No bids, no betting advice, no team selection. If the question is not about the auction pool, say so in one
  sentence with no players.
"""


@dataclass
class QuestionResult:
    status: str  # ok, rejected, no_submit, model_error
    question: str
    answer: dict | None = None
    problems: list[str] = field(default_factory=list)
    error_kind: str | None = None
    error: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    submits: int = 0
    ms: int = 0


def answer_row(w: World, p: dict) -> dict:
    """What the page shows for a named player: code-made, from the pool row."""
    f = (w.facts.get(p["player_id"]) or {}) if p.get("player_id") else {}
    bat, bowl = f.get("bat") or {}, f.get("bowl") or {}
    return {"id": p["id"], "name": p["name"], "role": p["role"], "overseas": p["overseas"], "capped": p.get("capped"),
            "has_data": has_data(p), "set_code": p.get("set_code"), "base_cr": p["base_cr"],
            "price_band_cr": [p["p10"], p["p50"], p["p90"]],
            "bat2y": {k: bat.get(k) for k in ("innings", "sr", "death_balls", "death_sr", "entry_over_median",
                                              "finisher")} if bat else None,
            "bowl2y": {k: bowl.get(k) for k in ("overs", "wickets", "econ", "death_econ")} if bowl else None}


def answer_labels(w: World, players: list[dict], lists: list[dict]) -> list[str]:
    """One "N of M players have no match data in Crease" line per group the answer lists (code, not the model)."""
    groups = [(f["role"], f["overseas"], f["capped"]) for f in (x["filters"] for x in lists)]
    groups += [(p["role"], p["overseas"], None) for p in players]
    out = []
    for role, overseas, capped in dict.fromkeys(groups):
        n, m = no_data_count(w, role, overseas, capped)
        line = f"{group_name(role, overseas).capitalize()}" + (
            "" if capped is None else ", capped" if capped else ", uncapped") + ": " + NO_DATA_LABEL.format(n=n, m=m)
        if line not in out:
            out.append(line)
    return out


def review_answer(body: dict, w: World, checker: Checker, lists: dict[str, dict]) -> tuple[dict | None, list[str]]:
    problems = []
    raw = body.get("player_ids") or []
    players = []
    for pid in raw[:QUESTION_MAX_PLAYERS]:
        p = w.players.get(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
        if p is None:
            o = w.others.get(pid) if isinstance(pid, int) else None
            problems.append(f"player {pid} is not in the auction pool" + (f" ({o['name']}: {o['status']})" if o else ""))
        elif p not in players:
            players.append(p)
    if len(raw) > QUESTION_MAX_PLAYERS:
        problems.append(f"name at most {QUESTION_MAX_PLAYERS} players")
    ids = [i for i in (body.get("evidence_ids") or []) if isinstance(i, str)]
    own: set[float] = set()
    for p in players:
        _numbers(pool_row(w, p), own)
    used = [lists[i] for i in ids if i in lists] or list(lists.values())
    groups = {(p["role"], p["overseas"]) for p in players}
    groups |= {(x["filters"]["role"], x["filters"]["overseas"]) for x in used}
    problems += checker.text_problems(body.get("text"), ids, own, groups)
    if problems:
        return None, problems
    return {"text": body["text"].strip(), "players": [answer_row(w, p) for p in players],
            "labels": answer_labels(w, players, used), "evidence": checker.reg.evidence(ids),
            "data_note": FACTS_NOTE}, []


def answer_question(question: str, pool: dict, provider: Provider, *, team: str | None = None,
                    teams: list[dict] | None = None, deadline_s: float | None = QUESTION_DEADLINE_S,
                    emit=None) -> QuestionResult:
    """The checked answer to one pool question (status ok), else no answer (rejected, no_submit, model_error)."""
    from app.gameplan.agent import call_log

    started = time.monotonic()
    question = question.strip()[:QUESTION_MAX_CHARS]
    out = QuestionResult("no_submit", question)
    w = load_world(team, pool, teams)
    lists: dict[str, dict] = {}
    reg = Registry(w, None, lists)
    checker = Checker(w, reg)
    state: dict = {}
    ctx = ToolContext(allowed=frozenset())

    def submit_answer(ctx: ToolContext, **body) -> dict:
        ctx.submits += 1
        emit and emit({"stage": "checking", "submit": ctx.submits})
        answer, problems = review_answer(body, w, checker, lists)
        state["problems"] = problems
        if answer is not None:
            state["answer"] = answer
        if answer is not None or ctx.submits >= MAX_SUBMITS:
            ctx.answer = {"final": True}
            return {"received": True}
        return {"problems": problems[:20], "message": "Fix the problems and call submit_answer again. This is your "
                                                      "last submit."}

    tools = fact_tools(w, lists) + [Tool("submit_answer", "Submit the answer. Code checks every player and number.",
                                         ANSWER_SCHEMA, submit_answer)]
    user = "Question: " + question
    if w.team is not None:
        user += "\n\nThe user's team (source TEAM): " + json.dumps(team_facts(w), default=str, separators=(",", ":"))
    run = core.run_planner(provider, QUESTION_ROLES, system=[QUESTION_RULES], tools=tools, user=user, ctx=ctx,
                           deadline_s=deadline_s, max_turns=QUESTION_TURNS, max_tool_calls=0,
                           free=frozenset(t.name for t in tools))
    out.usage.add(run.usage)
    out.cost_usd, out.turns, out.models = run.cost_usd, run.turns, run.models
    out.tool_calls, out.submits = call_log(ctx), ctx.submits
    if state.get("answer") is not None:
        out.status, out.answer = "ok", state["answer"]
    elif run.error is not None:
        out.status, out.error_kind, out.error = "model_error", getattr(run.error, "kind", "error"), str(run.error)[:500]
    elif ctx.submits:
        out.status, out.problems = "rejected", list(state.get("problems") or [])
    out.ms = int((time.monotonic() - started) * 1000)
    return out
