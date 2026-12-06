"""Auction pool and team state for the mock IPL 2027 auction (PRD v2 4.5 steps 1-2).

Pool version 1 is derived from the warehouse (stg_auction_pool_2027 + mart_auction_player_2027) and is labelled
"derived, not the official register". An admin uploads a CSV for a new version (the official list, about 9 Dec);
it is stored in auction_pools with no redeploy. The browser gets only what the engine needs: names, roles,
flags, price bands and a few form numbers. No private text and no source rows.

The private tables are read on the API server only. The derived pool is cached on disk next to the warehouse
snapshot (never in git), and in memory.
"""
from __future__ import annotations

import csv
import io
import json
import re
import threading
from pathlib import Path

from psycopg import Connection
from psycopg.types.json import Jsonb

from app import appsettings
from app.auction import backtest, sell
from app.auction import valuation as val
from app.data.warehouse import duckdb_path, page_warehouse

SQUAD_MIN, SQUAD_MAX, OVERSEAS_MAX = 18, 25, 8
DERIVED_LABEL = "Derived pool (not the official register)"
# Bid increments: 2024-25 values; the 2027 values are not confirmed (ARCHITECTURE.md 6.4, auction rule 5).
INCREMENTS = [{"from_cr": 0.0, "step_cr": 0.05}, {"from_cr": 1.0, "step_cr": 0.1}, {"from_cr": 2.0, "step_cr": 0.2},
              {"from_cr": 3.0, "step_cr": 0.25}]
BASE_PRICES_CR = [2.0, 1.5, 1.25, 1.0, 0.75, 0.5, 0.4, 0.3]
TEAM_IDS = {"CSK": [22], "DC": [24, 25], "GT": [27], "KKR": [30], "LSG": [31], "MI": [32], "PBKS": [34, 28],
            "RCB": [39, 38], "RR": [35], "SRH": [40]}
# Players in the derived pool who will not be in the 2027 auction (warehouse player_id -> why). The official
# register (an admin CSV upload) replaces the derived pool and this list.
UNAVAILABLE = {378: "not available for IPL 2027 (Travis Head; Pranav, 5 Dec 2026)"}
# Fixes to the warehouse retained list (stg_auction2027_retained, 184 players): (team, name) -> (warehouse
# player_id, official role). The ID is set for the 5 players the warehouse does not link (None: not in the match
# data). The role is the official list role where the warehouse role is missing or different; the team role counts
# (mart_auction_team_2027) use these roles. Source: scouts/auction_ipl/_team_needs_player_detail.csv (22 Nov 2026).
# Remove when the pipeline carries the official role and the IDs (test plan finding L2-6, 5 Dec 2026).
RETAINED_FIX_2027: dict[tuple[str, str], tuple[int | None, str | None]] = {
    ("CSK", "Kartik Sharma"): (None, 'keeper'),
    ("CSK", "Ramakrishna Ghosh"): (4998, 'allrounder'),
    ("DC", "Ashutosh Sharma"): (None, 'allrounder'),
    ("DC", "Auqib Dar"): (2755, 'allrounder'),
    ("DC", "Madhav Tiwari"): (None, 'allrounder'),
    ("DC", "Sameer Rizvi"): (None, 'allrounder'),
    ("DC", "Tripurana Vijay"): (None, 'allrounder'),
    ("DC", "Vipraj Nigam"): (None, 'allrounder'),
    ("DC", "Zeeshan Ansari"): (None, 'bowler'),
    ("GT", "Ashok Sharma"): (None, 'bowler'),
    ("GT", "Gurnoor Singh Brar"): (3435, 'bowler'),
    ("GT", "Manav Suthar"): (None, 'bowler'),
    ("KKR", "Angkrish Raghuvanshi"): (None, 'batter'),
    ("KKR", "Saurabh Dubey"): (None, 'bowler'),
    ("LSG", "Akshat Raghuwanshi"): (None, 'batter'),
    ("LSG", "Arshin Kulkarni"): (None, 'allrounder'),
    ("LSG", "Mukul Choudhary"): (577, 'keeper'),
    ("LSG", "Prince Yadav"): (None, 'bowler'),
    ("MI", "Naman Dhir"): (None, 'allrounder'),
    ("PBKS", "Harnoor Pannu"): (None, 'batter'),
    ("PBKS", "Priyansh Arya"): (None, 'allrounder'),
    ("RCB", "Abhinandan Singh"): (None, 'bowler'),
    ("RCB", "Kanishk Chouhan"): (None, 'allrounder'),
    ("RCB", "Vicky Ostwal"): (None, 'allrounder'),
    ("RR", "Aman Rao Perala"): (None, 'batter'),
    ("RR", "Brijesh Sharma"): (None, 'bowler'),
    ("RR", "Lhuan-dre Pretorius"): (None, 'batter'),
    ("RR", "Yash Raj Punja"): (None, 'bowler'),
    ("SRH", "Krains Fuletra"): (None, 'allrounder'),
    ("SRH", "Praful Hinge"): (None, 'bowler'),
    ("SRH", "Sakib Hussain"): (None, 'bowler'),
    ("SRH", "Salil Arora"): (None, 'keeper'),
    ("SRH", "Shivang Kumar"): (None, 'allrounder'),
    ("SRH", "Smaran Ravichandran"): (4374, 'batter'),
}
_lock = threading.Lock()
_cache: dict = {}


def cache_dir() -> Path:
    d = duckdb_path().parent.parent / "auction"
    d.mkdir(parents=True, exist_ok=True)
    return d


def base_price(p10: float, capped: bool) -> float:
    """Estimated base price: the highest slab at or below P10 (uncapped players start at 0.3 cr)."""
    if not capped:
        return 0.3
    return next((b for b in BASE_PRICES_CR if b <= p10 + 1e-9), 0.3)


def _capped(label: str | None, intl_capped: bool) -> bool:
    text = (label or "").lower()
    if text.startswith("uncapped") or text.startswith("associate"):
        return False
    if text.startswith("capped"):
        return True
    return intl_capped


def _short_reason(reason: str | None) -> str:
    r = (reason or "").lower()
    if r.startswith("released"):
        return "Released for 2027"
    if "unsold" in r:
        return "Unsold at an earlier auction"
    if "official" in r and "list" in r:
        return "On an earlier auction list"
    return "Derived candidate"


# ---------------------------------------------------------------- derived pool (version 1)

def build_derived(model: val.PriceModel | None = None, history: val.History | None = None) -> dict:
    wh = page_warehouse()
    h = history or val.load_history(wh)
    model = model or val.train(h, wh)
    rows = wh.query(
        """
        SELECT p.candidate_id, p.player, p.player_id, p.nationality, p.overseas, p.pool_reason, p.last_ipl_team,
               p.last_ipl_fee_lakh, p.capped_status_2027, p.withdrawal_ban_flag, p.last_auction_outcome,
               p.last_auction_season, COALESCE(r.retired, false) AS retired,
               m.playing_role, m.bowl_kind, m.pace_or_spin, m.batting_hand, m.age_at_auction,
               m.t20_matches_24m, m.t20_runs_24m, m.t20_sr_24m, m.t20_wkts_24m, m.t20_econ_24m
        FROM stg_auction_pool_2027 p
        LEFT JOIN mart_auction_player_2027 m ON m.player_id = p.player_id
        LEFT JOIN (SELECT player_id, MAX(CASE WHEN retired THEN 1 ELSE 0 END) = 1 AS retired
                   FROM stg_auction2027_released GROUP BY player_id) r ON r.player_id = p.player_id
        ORDER BY p.candidate_id
        """, max_rows=None).dicts()
    seller = sell.load()
    kept = retained_ids(wh)
    players, left_out = [], []
    for r in rows:
        if r["player_id"] in kept:
            left_out.append({"name": r["player"], "why": f"retained by {kept[r['player_id']]} (official list)"})
            continue
        if r["withdrawal_ban_flag"]:
            left_out.append({"name": r["player"], "why": "2-season IPL ban covers 2027"})
            continue
        if r["retired"]:
            left_out.append({"name": r["player"], "why": "retired (official release list)"})
            continue
        if r["player_id"] in UNAVAILABLE:
            left_out.append({"name": r["player"], "why": UNAVAILABLE[r["player_id"]]})
            continue
        x, facts = val.features(h, r["player_id"], 2027, val.AUCTION_2027, overseas=bool(r["overseas"]),
                                role=val.norm_role(r["playing_role"]) if r["playing_role"] else None)
        p10, p50, p90 = model.band(x)
        capped = _capped(r["capped_status_2027"], facts["intl_capped"])
        kind = (r["pace_or_spin"] or "").lower() or None
        called = (r["last_auction_outcome"] or "").startswith("called")
        recent = r["last_auction_outcome"] is not None and (r["last_auction_season"] or 0) >= 2024
        sx, sf = sell.features(h, r["player_id"], 2027, val.AUCTION_2027, overseas=bool(r["overseas"]),
                               unsold_last=recent, called_unsold_last=called and recent)
        p_sell = round(float(seller[0].predict(sx[None, :])[0]), 3) if seller else 1.0
        players.append({
            "id": int(r["player_id"] or 1_000_000 + r["candidate_id"]), "player_id": r["player_id"],
            "name": r["player"], "nationality": r["nationality"], "overseas": bool(r["overseas"]), "capped": capped,
            "role": facts["role"], "bowl": kind if kind in ("pace", "spin") else None,
            "bowl_kind": r["bowl_kind"], "bat_hand": r["batting_hand"],
            "age": round(float(r["age_at_auction"]), 1) if r["age_at_auction"] is not None else facts["age"],
            "reason": _short_reason(r["pool_reason"]), "last_team": r["last_ipl_team"],
            "last_price_cr": round(r["last_ipl_fee_lakh"] / 100, 2) if r["last_ipl_fee_lakh"] else None,
            "base_cr": base_price(p10, capped), "p10": p10, "p50": p50, "p90": p90,
            "form": {"matches_24m": r["t20_matches_24m"], "runs_24m": r["t20_runs_24m"],
                     "sr_24m": r["t20_sr_24m"], "wkts_24m": r["t20_wkts_24m"], "econ_24m": r["t20_econ_24m"]},
            "p_sell": p_sell, "sell_drivers": sell.drivers(seller[0], sx) if seller else [],
            "ipl_last_season": sf["ipl_last_season"], "ipl_matches_2y": sf["ipl_matches_2y"],
            "last_auction": ({"season": r["last_auction_season"], "called": called}
                             if r["last_auction_outcome"] else None),
        })
    players.sort(key=lambda p: (-p["p50"], p["name"]))
    widths = sorted(p["p90"] / p["p10"] for p in players if p["p10"] > 0)
    card = {**model.card, "sell_model": seller[1] if seller else None, "left_out": left_out,
            "expected_sold": round(sum(p["p_sell"] for p in players), 1),
            "pool_band_width_median": round(widths[len(widths) // 2], 2) if widths else None,
            "real_auctions": backtest.real_reference(h, model, wh)}
    return {"pool_version": 1, "label": DERIVED_LABEL, "source": "derived", "players": players,
            "model_card": card}


def derived_pool() -> dict:
    with _lock:
        if "derived" in _cache:
            return _cache["derived"]
        # v1 + sell model + real-auction reference + UNAVAILABLE + retained players out; rebuilt when the warehouse or model changes
        path = cache_dir() / "pool_v1_ret.json"
        newest = max(duckdb_path().stat().st_mtime,
                     sell.MODEL_PATH.stat().st_mtime if sell.MODEL_PATH.exists() else 0)
        if path.exists() and path.stat().st_mtime >= newest:
            pool = json.loads(path.read_text(encoding="utf-8"))
        else:
            pool = build_derived()
            path.write_text(json.dumps(pool), encoding="utf-8")
        _cache["derived"] = pool
        return pool


# ---------------------------------------------------------------- active pool and uploads

def official_exists(conn: Connection | None) -> bool:
    """True when the table holds a pool that is not the derived one (an upload of the official register)."""
    return bool(conn is not None and appsettings.table_exists(conn, "auction_pools") and conn.execute(
        "SELECT 1 FROM auction_pools WHERE source <> 'derived' LIMIT 1").fetchone())


def active_pool(conn: Connection | None) -> dict:
    """The active pool. When an official pool exists, the derived pool is never served (W-10): if the active row
    is the derived one, or no row is active, the newest official pool is used."""
    if conn is not None and appsettings.table_exists(conn, "auction_pools"):
        cols = "SELECT pool_version, label, source, players, model_card FROM auction_pools "
        row = conn.execute(cols + "WHERE is_active").fetchone()
        if row and row["source"] != "derived":
            return dict(row)
        official = conn.execute(cols + "WHERE source <> 'derived' ORDER BY pool_version DESC LIMIT 1").fetchone()
        if official:
            return dict(official)
        if row:
            return dict(row)
    return derived_pool()


def pools(conn: Connection) -> list[dict]:
    if not appsettings.table_exists(conn, "auction_pools"):
        p = derived_pool()
        return [{"pool_version": 1, "label": p["label"], "source": "derived", "players": len(p["players"]),
                 "is_active": True, "created_at": None, "stored": False}]
    rows = conn.execute("SELECT pool_version, label, source, jsonb_array_length(players) AS players, is_active, "
                        "created_at, true AS stored FROM auction_pools ORDER BY pool_version DESC").fetchall()
    return rows or [{"pool_version": 1, "label": DERIVED_LABEL, "source": "derived",
                     "players": len(derived_pool()["players"]), "is_active": True, "created_at": None,
                     "stored": False}]


CSV_COLUMNS = {"name", "overseas", "role"}
NAME_MAX = 60
# W-47: a player name is letters (any alphabet) with single spaces, dots, hyphens or apostrophes between them. A name
# goes to the model, so no digits, brackets, colons or other text that could read as an instruction.
NAME_RE = re.compile(r"^[^\W\d_]+(?:[ .'\-]{1,2}[^\W\d_]+)*\.?$")


class PoolError(ValueError):
    pass


def parse_upload(text: str) -> list[dict]:
    """CSV with columns name, overseas (yes/no), role (batter, keeper, allrounder, bowler) and optional
    player_id, nationality, capped (yes/no), base_cr, bowl (pace/spin), set_no, set_code, list_sr_no (the official
    list order). Prices come from the price model when player_id is known; else from the base price."""
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.strip().lower() for c in reader.fieldnames or []}
    if not CSV_COLUMNS <= cols:
        raise PoolError(f"The CSV needs the columns {', '.join(sorted(CSV_COLUMNS))}.")
    yes = lambda v: str(v or "").strip().lower() in ("1", "y", "yes", "true")  # noqa: E731
    out, seen = [], set()
    for n, raw in enumerate(reader, start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        if not r.get("name"):
            raise PoolError(f"Row {n}: the name is empty.")
        if len(r["name"]) > NAME_MAX or not NAME_RE.fullmatch(r["name"]):
            raise PoolError(f"Row {n}: a name has at most {NAME_MAX} characters: letters, spaces, dots, hyphens and "
                            "apostrophes only.")
        role = val.norm_role(r.get("role"))
        try:
            pid = int(r["player_id"]) if r.get("player_id") else None
            base = float(r["base_cr"]) if r.get("base_cr") else None
            set_no = int(r["set_no"]) if r.get("set_no") else None
            sr_no = int(r["list_sr_no"]) if r.get("list_sr_no") else None
        except ValueError:
            raise PoolError(f"Row {n}: player_id, base_cr, set_no and list_sr_no must be numbers.") from None
        if set_no is not None and not 1 <= set_no <= 200:
            raise PoolError(f"Row {n}: set_no must be from 1 to 200.")
        if base is not None and not 0.1 <= base <= 50:  # also refuses nan and inf
            raise PoolError(f"Row {n}: base_cr must be from 0.1 to 50 (crore).")
        key = pid if pid is not None else r["name"].lower()
        if key in seen:
            raise PoolError(f"Row {n}: {r['name']} is in the list twice.")
        seen.add(key)
        out.append({"player_id": pid, "name": " ".join(r["name"].split()), "overseas": yes(r.get("overseas")),
                    "capped": yes(r.get("capped")) if r.get("capped") else None, "role": role,
                    "nationality": r.get("nationality") or None, "base_cr": base,
                    "bowl": r.get("bowl", "").lower() if r.get("bowl", "").lower() in ("pace", "spin") else None,
                    "set_no": set_no, "set_code": (r.get("set_code") or "")[:10] or None, "list_sr_no": sr_no})
    if not 20 <= len(out) <= 1000:
        raise PoolError("A pool needs from 20 to 1000 players.")
    return out


def link_upload(rows: list[dict], by_name: bool = True, trusted: set[int] | None = None) -> list[str]:
    """Fill player_id from the name when one player in the data has exactly that name (by_name=False: keep only the
    CSV's own links). Returns the names that have no link. A link is refused when India/overseas in the register
    does not agree with the data, or the id is not in the data; `trusted` ids (a date of birth agrees) skip the
    India/overseas check (Nikhil Chaudhary: Australia on the list, India in core_player)."""
    trusted = trusted or set()
    from app.ask.templates_v2 import norm

    wh = page_warehouse()
    country = {int(i): c for i, c in wh.query("SELECT player_id, country FROM core_player", max_rows=None).rows}
    names: dict[str, set[int]] = {}
    for a, i in wh.query("SELECT alias_norm, entity_id FROM ref_aliases WHERE entity_type = 'player'",
                         max_rows=None).rows if by_name else []:
        names.setdefault(a, set()).add(int(i))
    agrees = lambda pid, r: pid in country and (  # noqa: E731
        country[pid] is None or (country[pid] == "India") != r["overseas"])
    used = {r["player_id"] for r in rows if r["player_id"] is not None}
    unlinked = []
    for r in rows:
        if r["player_id"] is None:
            ids = [i for i in names.get(norm(r["name"]), ()) if agrees(i, r)] if " " in norm(r["name"]) else []
            if len(ids) == 1 and ids[0] not in used:
                r["player_id"] = ids[0]
                used.add(ids[0])
        elif not (agrees(r["player_id"], r) or (r["player_id"] in trusted and r["player_id"] in country)):
            r["player_id"] = None
        if r["player_id"] is None:
            unlinked.append(r["name"])
    return unlinked


def upload_card(players: list[dict]) -> dict | None:
    """The price model's own facts, with the numbers about the pool made again for this pool."""
    base = derived_pool().get("model_card")
    if not base:
        return None
    widths = sorted(p["p90"] / p["p10"] for p in players if p["p10"] > 0)
    return {**base, "left_out": [], "expected_sold": round(sum(p["p_sell"] for p in players), 1),
            "pool_band_width_median": round(widths[len(widths) // 2], 2) if widths else None}


def build_from_upload(rows: list[dict]) -> list[dict]:
    h = val.load_history()
    model = val.train(h)
    seller = sell.load()
    # The official register has no auction history: take it from the derived pool table, by player_id.
    past = {pid: (outcome, season) for pid, outcome, season in page_warehouse().query(
        "SELECT player_id, last_auction_outcome, last_auction_season FROM stg_auction_pool_2027 "
        "WHERE player_id IS NOT NULL", max_rows=None).rows}
    # Bowling kind and batting hand of a linked player (the question box and the engine's sub-needs use them)
    linked = sorted({int(r["player_id"]) for r in rows if r["player_id"] is not None})
    style = {pid: (None if kind in (None, "unknown") else kind, hand) for pid, kind, hand in page_warehouse().query(
        "SELECT player_id, bowl_kind, batting_hand FROM core_player WHERE player_id = ANY(:ids)",
        {"ids": linked}, max_rows=None).rows} if linked else {}
    players = []
    for i, r in enumerate(rows):
        outcome, season = past.get(r["player_id"], (None, None))
        recent = outcome is not None and (season or 0) >= 2024
        sx, sf = sell.features(h, r["player_id"], 2027, val.AUCTION_2027, overseas=r["overseas"],
                               unsold_last=recent, called_unsold_last=recent and str(outcome).startswith("called"))
        x, facts = val.features(h, r["player_id"], 2027, val.AUCTION_2027, overseas=r["overseas"], role=r["role"])
        p10, p50, p90 = model.band(x)
        capped = r["capped"] if r["capped"] is not None else facts["intl_capped"]
        base = r["base_cr"] or base_price(p10, capped)
        if r["player_id"] is None or not facts["matches_3y"]:  # no form in the data: the band starts at the base
            p10, p50, p90 = base, round(base * 1.3, 2), round(base * 2.5, 2)
        players.append({"id": int(r["player_id"] or 2_000_000 + i), "player_id": r["player_id"], "name": r["name"],
                        "nationality": r["nationality"], "overseas": r["overseas"], "capped": bool(capped),
                        "role": r["role"], "bowl": r["bowl"],
                        "bowl_kind": style.get(r["player_id"], (None, None))[0],
                        "bat_hand": style.get(r["player_id"], (None, None))[1],
                        "age": facts["age"] if r["player_id"] else None, 
                        "reason": "Official register" if r["player_id"] else "Official register, no data found",
                        "last_team": None, "last_price_cr": facts["last_price_cr"], "base_cr": base,
                        "p10": max(p10, base), "p50": max(p50, base), "p90": max(p90, base),
                        "form": {"matches_24m": None, "runs_24m": None, "sr_24m": facts["bat_sr"],
                                 "wkts_24m": None, "econ_24m": facts["bowl_econ"]},
                        "p_sell": round(float(seller[0].predict(sx[None, :])[0]), 3) if seller else 1.0,
                        "sell_drivers": sell.drivers(seller[0], sx) if seller else [],
                        "ipl_last_season": sf["ipl_last_season"], "ipl_matches_2y": sf["ipl_matches_2y"],
                        "last_auction": ({"season": season, "called": str(outcome).startswith("called")}
                                         if outcome else None),
                        "set_no": r.get("set_no"), "set_code": r.get("set_code"), "list_sr_no": r.get("list_sr_no")})
    players.sort(key=lambda p: (-p["p50"], p["name"]))
    return players


def store_pool(conn: Connection, label: str, source: str, players: list[dict], card: dict | None,
               user_id: int, activate: bool = True) -> int:
    with conn.transaction():
        if not conn.execute("SELECT 1 FROM auction_pools LIMIT 1").fetchone() and source != "derived":
            d = derived_pool()  # keep version 1 (derived) in the table, so versions stay numbered from 1
            conn.execute("INSERT INTO auction_pools (pool_version, label, source, players, model_card, is_active, "
                         "created_by) VALUES (1, %(l)s, 'derived', %(p)s, %(c)s, false, %(u)s)",
                         {"l": d["label"], "p": Jsonb(d["players"]), "c": Jsonb(d["model_card"]), "u": user_id})
        version = conn.execute("SELECT COALESCE(MAX(pool_version), 0) + 1 AS v FROM auction_pools").fetchone()["v"]
        if activate:
            conn.execute("UPDATE auction_pools SET is_active = false WHERE is_active")
        conn.execute("INSERT INTO auction_pools (pool_version, label, source, players, model_card, is_active, "
                     "created_by) VALUES (%(v)s, %(l)s, %(s)s, %(p)s, %(c)s, %(a)s, %(u)s)",
                     {"v": version, "l": label[:120], "s": source, "p": Jsonb(players), "c": Jsonb(card),
                      "a": activate, "u": user_id})
    return version


# ---------------------------------------------------------------- teams

def _retained_rows(wh) -> list[dict]:
    """The official retained list with RETAINED_FIX_2027 applied: team, name, player_id, overseas, salary_cr,
    official_role (None: use the warehouse role)."""
    rows = wh.query("SELECT team, player, player_id, overseas, salary_cr FROM stg_auction2027_retained "
                    "ORDER BY team, salary_cr DESC, player", max_rows=None).dicts()
    out = []
    for r in rows:
        pid, role = RETAINED_FIX_2027.get((r["team"], r["player"]), (None, None))
        out.append({"team": r["team"], "name": r["player"],
                    "player_id": int(r["player_id"]) if r["player_id"] is not None else pid,
                    "overseas": bool(r["overseas"]), "salary_cr": r["salary_cr"], "official_role": role})
    return out


def retained_ids(wh=None) -> dict[int, str]:
    """{warehouse player_id: team} for the retained players (they are not in the auction pool)."""
    return {r["player_id"]: r["team"] for r in _retained_rows(wh or page_warehouse()) if r["player_id"] is not None}


def team_state() -> list[dict]:
    """Purse, slots and squad make-up for the 10 franchises. Overseas slots = min(8 - overseas held, open slots)
    (PRD v2 4.5 step 1; the source column adds up to a different total). The squad is the official retained list
    (all 184 players, also the 10 the player mart does not link); a player's role is the official role, else the
    warehouse role, else one from the ball counts. The role counts are counted from these roles, so the squad list
    and the counts always agree (finding L2-6)."""
    wh = page_warehouse()
    teams = wh.query("SELECT * FROM mart_auction_team_2027 ORDER BY team").dicts()
    retained = _retained_rows(wh)
    ids = [r["player_id"] for r in retained if r["player_id"] is not None]
    mart = {int(m["player_id"]): m for m in wh.query(
        "SELECT player_id, playing_role, pace_or_spin, t20_balls_24m, t20_bowl_balls_24m FROM mart_auction_player_2027 "
        "WHERE player_id IN (SELECT UNNEST(:ids))", {"ids": ids}, max_rows=None).dicts()}
    out = []
    for t in teams:
        squad = []
        for r in retained:
            if r["team"] != t["team"]:
                continue
            m = mart.get(r["player_id"]) or {}
            role = r["official_role"] or val.norm_role(m.get("playing_role"), m.get("t20_balls_24m") or 0,
                                                       m.get("t20_bowl_balls_24m") or 0)
            squad.append({"player_id": r["player_id"], "name": r["name"], "overseas": r["overseas"], "role": role,
                          "bowl": (m.get("pace_or_spin") or "").lower() or None, "salary_cr": r["salary_cr"]})
        slots = int(t["slots_left"])
        out.append({
            "team": t["team"], "name": t["team_name"], "purse_cr": float(t["purse_left_cr"]),
            "total_purse_cr": float(t["total_purse_cr"]), "squad_size": int(t["players_held"]),
            "overseas_held": int(t["overseas_held"]), "slots": slots,
            "overseas_slots": max(0, min(OVERSEAS_MAX - int(t["overseas_held"]), slots)),
            "overseas_slots_source": int(t["overseas_slots_left"]),
            "counts": {**{k: sum(p["role"] == k for p in squad) for k in ("batter", "keeper", "allrounder", "bowler")},
                       "pace": int(t["pace_bowlers_specialist_or_ar"]), "spin": int(t["spinners_specialist_or_ar"]),
                       "unknown": 0},
            "median_age": t["median_age"], "retained": squad,
            # Sub-needs for the AI strategy (engine.ts): wrist spin and left-hand batting in the retained squad.
            "sub": {"wrist_spin": int(t["wrist_spinners_any_role"] or 0), "left_bat": int(t["left_hand_batters"] or 0)},
        })
    return out


OVERSEAS_SALARY_CAP_CR = 18.0  # W-62 (plan v3): the mini-auction cap on an overseas player's salary


def rules() -> dict:
    return {"squad_min": SQUAD_MIN, "squad_max": SQUAD_MAX, "overseas_max": OVERSEAS_MAX, "increments": INCREMENTS,
            "increments_note": "2024-25 values. The 2027 increments are not confirmed.",
            "rtm": False, "rtm_note": "No right-to-match card in this mini auction (reported).",
            "overseas_salary_cap_cr": OVERSEAS_SALARY_CAP_CR,
            "overseas_salary_note": f"An overseas player's salary is at most {OVERSEAS_SALARY_CAP_CR:g} cr. The team "
                                    "still pays the full bid from its purse.",
            "lot_seconds": [5, 10, 25]}
