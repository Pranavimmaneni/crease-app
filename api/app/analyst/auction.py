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
from app.auction import valuation as val
from app.data.warehouse import page_warehouse
from app.llm.base import Provider, Usage
from app.tools.base import Tool, ToolCall, ToolContext

DEADLINE_S = 240
MAX_TURNS = 18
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
         SUM(CASE WHEN is_four OR is_six THEN 1 ELSE 0 END) AS boundaries,
         MAX(CASE WHEN player_out_id = batter_id THEN 1 ELSE 0 END) AS out_
  FROM core_ball WHERE match_date >= :since AND match_date < :until AND NOT is_super_over
  GROUP BY 1, 2, 3)
SELECT bat.pid, COUNT(*) AS innings, SUM(CASE WHEN f.pid IS NOT NULL THEN 1 ELSE 0 END) AS opened,
       SUM(runs) AS runs, SUM(balls) AS balls, SUM(out_) AS outs, SUM(pp_runs) AS pp_runs,
       SUM(pp_balls) AS pp_balls, SUM(boundaries) AS boundaries,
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

_facts_lock = threading.Lock()
_facts_cache: dict[str, dict[int, dict]] = {}


def _rate(num, den, k=100.0, nd=1):
    return round(k * num / den, nd) if den else None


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
                "boundary_pct": _rate(r["boundaries"], r["balls"]),
                "ipl_innings": r["ipl_innings"], "ipl_sr": _rate(r["ipl_runs"], r["ipl_balls"])}
        for r in wh.query(_BOWL_SQL, p, max_rows=None).dicts():
            if not r["balls"]:
                continue
            out.setdefault(int(r["pid"]), {})["bowl"] = {
                "innings": r["innings"], "overs": round(r["balls"] / 6, 1), "wickets": r["wickets"],
                "econ": _econ(r["runs"], r["balls"]),
                "balls_per_wicket": round(r["balls"] / r["wickets"], 1) if r["wickets"] else None,
                "pp_overs": round(r["pp_balls"] / 6, 1), "pp_econ": _econ(r["pp_runs"], r["pp_balls"]),
                "death_overs": round(r["death_balls"] / 6, 1), "death_econ": _econ(r["death_runs"], r["death_balls"]),
                "ipl_overs": round(r["ipl_balls"] / 6, 1), "ipl_econ": _econ(r["ipl_runs"], r["ipl_balls"])}
        _facts_cache[until] = out
        return out


FACTS_NOTE = (f"bat2y / bowl2y: all T20 matches in our data in the {FACT_YEARS} years before the auction "
              f"({val.AUCTION_2027}); opened = innings where the player faced or stood at the non-striker's end for the "
              "first ball; pp = powerplay (overs 1-6); death = overs 16-20; sr = runs per 100 balls; econ = runs per "
              "over. price_band_cr = the price model's P10 / P50 / P90 in crore. p_sell = chance the player is sold.")


# ---------------------------------------------------------------- the world the agent sees

@dataclass
class World:
    team: dict
    players: dict[int, dict]  # pool id -> pool row
    pool_version: int
    teams: list[dict]
    facts: dict[int, dict]
    others: dict[int, dict] = field(default_factory=dict)  # retained (all teams) and unavailable players, by player_id

    @property
    def cap_cr(self) -> float:
        """The highest bid on one player: the purse less the reserve for every other open slot."""
        return round(max(0.0, self.team["purse_cr"] - RESERVE_CR * max(self.team["slots"] - 1, 0)), 2)


def load_world(team_code: str, pool: dict, teams: list[dict] | None = None) -> World:
    teams = teams or pool_mod.team_state()
    team = next((t for t in teams if t["team"] == team_code), None)
    if team is None:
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
    return World(team, {int(p["id"]): p for p in pool["players"]}, int(pool["pool_version"]), teams, facts, others)


def pool_row(w: World, p: dict) -> dict:
    f = (w.facts.get(p["player_id"]) or {}) if p.get("player_id") else {}
    row = {"id": p["id"], "name": p["name"], "role": p["role"], "bowl": p.get("bowl"), "bowl_kind": p.get("bowl_kind"),
           "bat_hand": p.get("bat_hand"), "overseas": p["overseas"], "nationality": p.get("nationality"),
           "age": p.get("age"), "last_team": p.get("last_team"), "base_cr": p["base_cr"],
           "price_band_cr": [p["p10"], p["p50"], p["p90"]], "p_sell": p["p_sell"],
           "ipl_matches_2y": p.get("ipl_matches_2y")}
    if f.get("bat"):
        row["bat2y"] = f["bat"]
    if f.get("bowl") and (p.get("bowl") or f["bowl"]["overs"] >= 10):
        row["bowl2y"] = f["bowl"]
    return row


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
    return {"role": role, "overseas": overseas, "players_in_pool": len(ps),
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
    unavailable player, by warehouse id), MKT:<role>, MKT:<role>:overseas|domestic, A<n> (answers)."""

    def __init__(self, w: World, answers: core.Sources | None):
        self.w, self.answers = w, answers

    def get(self, sid: str) -> dict | None:
        if not isinstance(sid, str):
            return None
        if sid == "TEAM":
            return {"label": f"{self.w.team['name']}: purse, slots and squad", "data": team_facts(self.w)}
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

LIST_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "role": {"type": "string", "enum": list(ROLES)},
    "bowl": {"type": "string", "enum": ["pace", "spin"]},
    "overseas": {"type": "boolean"},
    "opener": {"type": "boolean", "description": "only players who opened in at least half their innings (min 5)"},
    "max_p50_cr": {"type": "number"},
    "min_innings": {"type": "integer", "description": "batting innings in 2 years"},
    "sort": {"type": "string", "enum": ["p50", "bat_sr", "pp_sr", "bat_avg", "bowl_econ", "death_econ", "wickets",
                                         "age", "p_sell"]},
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
    "bat_avg": (lambda r: (r.get("bat2y") or {}).get("avg"), True),
    "bowl_econ": (lambda r: (r.get("bowl2y") or {}).get("econ"), False),
    "death_econ": (lambda r: (r.get("bowl2y") or {}).get("death_econ"), False),
    "wickets": (lambda r: (r.get("bowl2y") or {}).get("wickets"), True),
    "age": (lambda r: r.get("age"), False),
    "p_sell": (lambda r: r.get("p_sell"), True),
}


def fact_tools(w: World) -> list[Tool]:
    def list_pool(ctx: ToolContext, role=None, bowl=None, overseas=None, opener=None, max_p50_cr=None,
                  min_innings=None, sort="p50", limit=15) -> dict:
        rows = []
        for p in w.players.values():
            if role and p["role"] != role or bowl and p.get("bowl") != bowl:
                continue
            if overseas is not None and p["overseas"] != overseas:
                continue
            if max_p50_cr is not None and p["p50"] > max_p50_cr:
                continue
            r = pool_row(w, p)
            bat = r.get("bat2y") or {}
            if opener and not (bat.get("innings", 0) >= 5 and (bat.get("opened_pct") or 0) >= 50):
                continue
            if min_innings and bat.get("innings", 0) < min_innings:
                continue
            rows.append(r)
        key, desc = _SORTS.get(sort or "p50", _SORTS["p50"])
        have = [r for r in rows if key(r) is not None]
        have.sort(key=key, reverse=desc)
        rows = have + [r for r in rows if key(r) is None]
        n = max(1, min(int(limit or 15), LIST_LIMIT))
        return {"matches": len(rows), "players": [{"source_id": f"P{r['id']}", **r} for r in rows[:n]],
                "note": FACTS_NOTE}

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
        self.team_numbers = _numbers(team_facts(w), set())

    def text_problems(self, text: str, ids: list, extra: set[float]) -> list[str]:
        if not isinstance(text, str) or not text.strip():
            return ["the text is empty"]
        if len(text) > MAX_TEXT_CHARS:
            return [f"the text is longer than {MAX_TEXT_CHARS} characters"]
        bad_ids = [i for i in ids if self.reg.get(i) is None]
        known = set(extra) | self.team_numbers | ALWAYS
        for sid in ids:
            known |= self.reg.numbers(sid)
        out = [f"unknown or unusable source {i}" for i in bad_ids]
        out += [f"the number {raw} is not in the cited sources" for v, d, raw in numbers_in_text(text)
                if not number_supported(v, d, known)]
        return out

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
        own = _numbers(pool_row(self.w, p), set())
        probs += [f"{p['name']}: {e}" for e in self.text_problems(x.get("reason"), ids, own | plan_numbers)]
        if probs:
            return None, probs
        return {"player_id": p["id"], "name": p["name"], "role": p["role"], "bowl": p.get("bowl"),
                "overseas": p["overseas"], "age": p.get("age"), "base_cr": p["base_cr"],
                "price_band_cr": [p["p10"], p["p50"], p["p90"]], "p_sell": p["p_sell"], "max_bid_cr": bid,
                "reason": x["reason"].strip(), "evidence": self.reg.evidence([f"P{p['id']}"] + ids),
                "bat2y": (self.w.facts.get(p["player_id"]) or {}).get("bat") if p.get("player_id") else None,
                "bowl2y": (self.w.facts.get(p["player_id"]) or {}).get("bowl") if p.get("player_id") else None}, []


def budget_view(w: World, needs: list[dict]) -> dict:
    t = w.team
    first = round(sum(n["first_choice"]["max_bid_cr"] for n in needs), 2)
    reserve = round(RESERVE_CR * max(t["slots"] - len(needs), 0), 2)
    return {"purse_cr": t["purse_cr"], "open_slots": t["slots"], "overseas_slots": t["overseas_slots"],
            "first_choice_total_cr": first, "reserve_other_slots_cr": reserve,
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
    s_probs = checker.text_problems(summary.get("text"), s_ids, plan_numbers | _pick_numbers(needs))
    risks = []
    for k, x in enumerate((body.get("risks") or [])[:6]):
        ids = [i for i in (x.get("evidence_ids") or []) if isinstance(i, str)] if isinstance(x, dict) else []
        rp = checker.text_problems(x.get("text") if isinstance(x, dict) else None, ids,
                                   plan_numbers | _pick_numbers(needs))
        if rp:
            r.problems += [f"risk {k + 1}: {p}" for p in rp]
            continue
        risks.append({"text": x["text"].strip(), "evidence": checker.reg.evidence(ids)})
    r.problems += [f"summary: {p}" for p in s_probs] + budget_probs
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
2. Find candidates with list_pool, find_player and get_players. Compare them with the retained players they would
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


def user_message(w: World, brief: str | None) -> str:
    payload = {"team": team_facts(w), "pool_version": w.pool_version, "pool_players": len(w.players),
               "unavailable": [{"source_id": f"W{pid}", "name": o["name"], "status": o["status"]}
                               for pid, o in w.others.items() if not o["status"].startswith("retained")],
               "rules": {k: v for k, v in pool_mod.rules().items() if k in ("squad_min", "squad_max", "overseas_max")},
               "note": FACTS_NOTE}
    text = "Plan the auction for this team. Team facts (JSON, source TEAM):\n" + json.dumps(
        payload, default=str, separators=(",", ":"))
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
    rules = plans_mod.make_plan(w.team, pool["players"], (hist or {}).get(team_code, {}), w.pool_version)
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
