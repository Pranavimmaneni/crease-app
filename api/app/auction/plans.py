"""Team plans for the 9 AI franchises (PRD v2 4.5 step 4), written by code from the data.

The PRD plan writer is a model that runs once per pool version. Until a model key is set, these plans are
made by rules from the same inputs (purse, slots, squad make-up, price bands, each team's auction history),
with source 'rules'. The JSON has the PRD fields. A teammate reviews each plan and fills reviewed_by;
an unreviewed plan does not go live (the AI team then bids on price bands and squad needs only).
"""
from __future__ import annotations

import datetime as dt
import statistics
from collections import defaultdict

from psycopg import Connection
from psycopg.types.json import Jsonb

from app import appsettings
from app.auction import pool as pool_mod
from app.data.warehouse import page_warehouse

# A balanced 25-man squad (role counts from mart_auction_team_2027; pace and spin count all-rounders too).
TARGET = {"keeper": 2, "batter": 6, "allrounder": 5, "bowler": 8, "pace": 6, "spin": 4}
RESERVE_PER_SLOT_CR = 0.3


def _clamp(x: float, lo: float, hi: float) -> float:
    return round(max(lo, min(hi, x)), 2)


def team_history() -> dict[str, dict]:
    """Each franchise's auction buys 2018-2026, against the league (mart_ipl_price_history, core_player)."""
    wh = page_warehouse()
    rows = wh.query(
        """
        SELECT h.team_id, h.season, h.amount_cr, h.player_id, p.scorecard_name AS name,
               COALESCE(p.nationality, p.country) AS nationality
        FROM mart_ipl_price_history h LEFT JOIN core_player p ON p.player_id = h.player_id
        WHERE h.kind = 'auction_sale' AND h.season >= 2018 AND h.amount_cr IS NOT NULL
        """, max_rows=None).dicts()
    team_of = {tid: code for code, ids in pool_mod.TEAM_IDS.items() for tid in ids}
    by_team: dict[str, list] = defaultdict(list)
    by_season: dict[int, list] = defaultdict(list)
    for r in rows:
        code = team_of.get(r["team_id"])
        if code:
            by_team[code].append(r)
            by_season[int(r["season"])].append(r)

    def top3(rs):
        prices = sorted((r["amount_cr"] for r in rs), reverse=True)[:3]
        return statistics.mean(prices) if prices else 0.0

    team_season: dict[tuple, list] = defaultdict(list)
    for code, rs in by_team.items():
        for r in rs:
            team_season[(code, int(r["season"]))].append(r)
    league_top3 = {s: statistics.mean(top3(v) for (c, s2), v in team_season.items() if s2 == s) for s in by_season}
    league_max = {s: max(r["amount_cr"] for r in rs) for s, rs in by_season.items()}
    all_rows = [r for rs in by_team.values() for r in rs]
    league_cheap = sum(1 for r in all_rows if r["amount_cr"] <= 0.5 and r["nationality"] == "India") / max(len(all_rows), 1)
    league_indian = sum(r["amount_cr"] for r in all_rows if r["nationality"] == "India") / \
        max(sum(r["amount_cr"] for r in all_rows), 1e-9)
    out = {}
    for code, rs in by_team.items():
        seasons = defaultdict(list)
        for r in rs:
            seasons[int(r["season"])].append(r)
        ratio = [top3(v) / league_top3[s] for s, v in seasons.items() if league_top3.get(s)]
        war = [max(r["amount_cr"] for r in v) / league_max[s] for s, v in seasons.items() if league_max.get(s)]
        spend = sum(r["amount_cr"] for r in rs)
        indian = sum(r["amount_cr"] for r in rs if r["nationality"] == "India") / max(spend, 1e-9)
        cheap = sum(1 for r in rs if r["amount_cr"] <= 0.5 and r["nationality"] == "India") / max(len(rs), 1)
        top = max(rs, key=lambda r: r["amount_cr"])
        out[code] = {
            "aggression": _clamp(statistics.mean(ratio) if ratio else 1.0, 0.8, 1.25),
            "bid_war_tolerance": _clamp(statistics.mean(war) if war else 0.5, 0.3, 0.95),
            "indian_capped_premium": _clamp(1 + 0.5 * (indian - league_indian), 0.9, 1.2),
            "uncapped_smat_premium": _clamp(1 + (cheap - league_cheap) / max(league_cheap, 1e-9) * 0.2, 0.9, 1.2),
            "history": {"seasons": "2018-2026", "buys": len(rs), "spend_cr": round(spend, 2),
                        "top_buy": {"name": top["name"], "season": int(top["season"]), "cr": top["amount_cr"]},
                        "mean_top3_vs_league": round(statistics.mean(ratio), 2) if ratio else None,
                        "indian_spend_share": round(indian, 2)},
        }
    return out


def _gaps(team: dict) -> list[dict]:
    c = team["counts"]
    gaps = []
    for role in ("keeper", "batter", "allrounder", "bowler", "pace", "spin"):
        short = TARGET[role] - c.get(role, 0)
        if short > 0:
            gaps.append({"role": role, "priority": "high" if short >= 2 or c.get(role, 0) == 0 else "medium",
                         "count": short, "overseas_ok": team["overseas_slots"] > 0})
    gaps.sort(key=lambda g: (g["priority"] != "high", -g["count"]))
    return gaps


def need_weight(player: dict, gaps: list[dict]) -> float:
    """1.0 for a player who fills a high gap, 0.6 for a medium gap, 0.25 for depth."""
    w = 0.25
    for g in gaps:
        fits = player["role"] == g["role"] or (g["role"] in ("pace", "spin") and player.get("bowl") == g["role"]
                                               and player["role"] in ("bowler", "allrounder"))
        if fits:
            w = max(w, 1.0 if g["priority"] == "high" else 0.6)
    return w


def make_plan(team: dict, players: list[dict], hist: dict, pool_version: int) -> dict:
    gaps = _gaps(team)
    slots, purse = team["slots"], team["purse_cr"]
    reserve = RESERVE_PER_SLOT_CR
    spendable = max(0.0, purse - reserve * max(slots - 1, 0))
    m = {"indian_capped_premium": hist.get("indian_capped_premium", 1.0),
         "uncapped_smat_premium": hist.get("uncapped_smat_premium", 1.0),
         "age_horizon_yrs": 5 if (team.get("median_age") or 28) < 27 else 3,
         "home_venue_fit_w": 0.0,  # no home-venue fit model yet: kept at 0
         "captaincy_bonus_cr": 0.0,  # no captaincy data for the pool: kept at 0
         "aggression": hist.get("aggression", 1.0), "bid_war_tolerance": hist.get("bid_war_tolerance", 0.5)}
    scored = []
    for p in players:
        if p["overseas"] and team["overseas_slots"] == 0:
            continue
        if p["p10"] > spendable:
            continue
        w = need_weight(p, gaps)
        age_fit = 1.0 if (p.get("age") or 28) <= 28 + m["age_horizon_yrs"] else 0.8
        scored.append((w * age_fit * (p["p50"] + 0.5), w, p))
    scored.sort(key=lambda s: (-s[0], s[2]["name"]))
    targets = []
    for i, (_, w, p) in enumerate(scored[:max(6, min(3 * slots, 18))]):
        tier = 1 if i < 3 else 2 if i < 8 else 3
        cap = p["p90"] * m["aggression"] * (1.1 if tier == 1 else 1.0)
        role_txt = p["role"] if not p.get("bowl") or p["role"] in ("batter", "keeper") else f"{p['bowl']} {p['role']}"
        targets.append({"player_id": p["id"], "name": p["name"], "tier": tier,
                        "max_bid_cr": round(min(cap, spendable), 2),
                        "reason": f"{role_txt.capitalize()}; {'fills a ' + ('high' if w == 1.0 else 'medium') + ' gap' if w > 0.25 else 'depth'}; "
                                  f"price band {p['p10']}-{p['p90']} cr",
                        "basis": "price model P50 x squad need"})
    overseas_roles = sorted({g["role"] for g in gaps if g["overseas_ok"]})
    return {
        "team": team["team"], "pool_version": pool_version, "reviewed_by": None,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "state": {"purse_cr": purse, "slots": slots, "overseas_slots": team["overseas_slots"],
                  "reserve_per_open_slot_cr": reserve, "retained": [r["name"] for r in team["retained"]]},
        "gaps": gaps,
        "overseas_policy": (f"Use the {team['overseas_slots']} overseas slot(s) for {', '.join(overseas_roles)}."
                            if team["overseas_slots"] and overseas_roles else
                            "No overseas slot left." if not team["overseas_slots"] else "Best value overseas player."),
        "targets": targets, "modifiers": m, "history": hist.get("history", {}), "manual": False,
        "source": "rules",
    }


def make_all(pool: dict) -> dict[str, dict]:
    teams = pool_mod.team_state()
    hist = team_history()
    return {t["team"]: make_plan(t, pool["players"], hist.get(t["team"], {}), pool["pool_version"]) for t in teams}


def stored_plans(conn: Connection, pool_version: int) -> dict[str, dict]:
    if not appsettings.table_exists(conn, "auction_team_plans"):
        return {}
    rows = conn.execute(
        """
        SELECT p.team, p.plan, p.source, p.reviewed_at, u.email AS reviewed_by
        FROM auction_team_plans p LEFT JOIN users u ON u.user_id = p.reviewed_by
        WHERE p.pool_version = %(v)s
        """, {"v": pool_version}).fetchall()
    return {r["team"]: {**r["plan"], "reviewed_by": r["reviewed_by"], "reviewed_at": r["reviewed_at"],
                        "source": r["source"]} for r in rows}


def _ensure_pool(conn: Connection, pool: dict) -> None:
    if not conn.execute("SELECT 1 FROM auction_pools WHERE pool_version = %(v)s",
                        {"v": pool["pool_version"]}).fetchone():
        conn.execute("INSERT INTO auction_pools (pool_version, label, source, players, model_card, is_active) "
                     "VALUES (%(v)s, %(l)s, %(s)s, %(p)s, %(c)s, NOT EXISTS (SELECT 1 FROM auction_pools "
                     "WHERE is_active))",
                     {"v": pool["pool_version"], "l": pool["label"], "s": pool["source"],
                      "p": Jsonb(pool["players"]), "c": Jsonb(pool.get("model_card"))})


def save_model_plan(conn: Connection, pool: dict, team: str, plan: dict) -> None:
    """Store one AI franchise plan (app/analyst/auction.py) with source 'model'. It replaces the team's plan for
    this pool version and needs a new review."""
    if not appsettings.table_exists(conn, "auction_pools"):
        raise RuntimeError("Run the Phase 3 migration first.")
    with conn.transaction():
        _ensure_pool(conn, pool)
        conn.execute(
            """
            INSERT INTO auction_team_plans (pool_version, team, plan, source) VALUES (%(v)s, %(t)s, %(p)s, 'model')
            ON CONFLICT (pool_version, team) DO UPDATE SET plan = EXCLUDED.plan, source = 'model',
                   generated_at = now(), reviewed_by = NULL, reviewed_at = NULL
            """, {"v": pool["pool_version"], "t": team, "p": Jsonb(plan)})


def live_targets(plan: dict, agents_on: bool) -> dict:
    """A model plan keeps the rules targets: with the switch agent_auction_teams off, the engine gets those."""
    if plan.get("source") == "model" and not agents_on and "rules_targets" in plan:
        return {**plan, "targets": plan["rules_targets"], "source": "rules", "agent_off": True}
    return plan


def save_plans(conn: Connection, pool: dict, plans: dict[str, dict]) -> int:
    """Store generated plans for a pool version. A reviewed plan is kept unless its pool changed. A model plan is
    replaced only when it is not reviewed."""
    if not appsettings.table_exists(conn, "auction_pools"):
        raise RuntimeError("Run the Phase 3 migration first.")
    with conn.transaction():
        _ensure_pool(conn, pool)
        n = 0
        for team, plan in plans.items():
            n += conn.execute(
                """
                INSERT INTO auction_team_plans (pool_version, team, plan, source) VALUES (%(v)s, %(t)s, %(p)s, 'rules')
                ON CONFLICT (pool_version, team) DO UPDATE SET plan = EXCLUDED.plan, source = 'rules',
                       generated_at = now(), reviewed_by = NULL, reviewed_at = NULL
                WHERE auction_team_plans.reviewed_by IS NULL AND auction_team_plans.source <> 'model'
                """, {"v": pool["pool_version"], "t": team, "p": Jsonb(plan)}).rowcount
    return n


def review(conn: Connection, pool_version: int, team: str, user_id: int, approve: bool = True) -> bool:
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE auction_team_plans SET reviewed_by = %(u)s, reviewed_at = CASE WHEN %(u)s IS NULL THEN NULL
                   ELSE now() END
            WHERE pool_version = %(v)s AND team = %(t)s RETURNING team
            """, {"u": user_id if approve else None, "v": pool_version, "t": team}).fetchone()
    return row is not None
