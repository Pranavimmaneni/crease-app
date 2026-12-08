"""Value model v2 for the mock IPL 2027 auction (plan v4 X-3, item A1). Price band (P10, P50, P90) and sell chance.

What is new against v1 (valuation.py for the price, sell.py for the sell chance):
  1. Form in the last 365 days in all T20 competitions, each match weighted by league strength. League strength is
     the share of player-matches in the competition (in the 3 years before the auction) by players who also played
     the IPL in those 3 years. The IPL is 1 by definition. Only rows before the auction date are used.
  2. Experience and star level from the official register: T20I caps, IPL caps, capped status, and the base price
     the player set. Past top IPL price and last price (decayed by years) from the price history.
  3. Scarcity: in the same register, the number of players of the same role and the same overseas group with a base
     price at least as high (the alternatives a team has), and the number of good players (base >= 1 cr) of the role.
  4. Mini-auction inflation: the money all teams have before the auction, per star (base >= 1.5 cr) and per player
     on the register. A mega-auction flag.
  5. Indian conditions (8 Dec, Pranav): strike rate and economy in T20 matches played in India in the 2 years before
     the auction, and strike rate in T20Is against India in the last 12 months (overseas players). Each is shrunk to
     par with a prior of 30 balls (bat) or 60 balls (bowl), so a few balls do not make a big number.

Rows: one row per player on an official register 2023-2026 that is linked to a master player. The sell chance is a
logistic regression (label: sold at that auction). The price is quantile gradient boosting on the sold rows; the
target is log(price / base price), so a band never starts below the base price.
Backtest: split A trains on 2023-2025 and tests on 2026; split B trains on 2024-2026 and tests on 2023. v1 is
trained again on the same windows for the comparison (python -m app.auction.value_v2_backtest). No model API is called.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.auction import sell
from app.auction import valuation as val

SEASONS = (2023, 2024, 2025, 2026)
SPLITS = {"A": ((2023, 2024, 2025), (2026,)), "B": ((2024, 2025, 2026), (2023,))}
IPL = 2
WINDOW_STRENGTH = 3 * 365
WINDOW_FORM = 365
GOOD_BASE_CR = 1.0
STAR_BASE_CR = 1.5
NEVER_YEARS = sell.NEVER_YEARS
SR_PAR, ECON_PAR = 135.0, 8.2
INDIA_TEAM = 157  # teams.team_id of India
WINDOW_INDIA = 730
BAT_PRIOR_BALLS, BOWL_PRIOR_BALLS = 30.0, 60.0

DATA = Path(r"C:\Users\ipran\Downloads\crease-data\phase2\out\scouts")
REGISTERS_CSV = DATA / "official_sites" / "official_auction_lists.csv"
UNSOLD_CSV = DATA / "auction_ipl" / "ipl_unsold_by_year.csv"
PURSE_CSV = DATA / "auction_ipl" / "ipl_purse_history.csv"

SELL_FEATURES = [
    "log_base", "base_top", "capped", "overseas", "log_t20_caps", "log_ipl_caps", "ipl_ever", "years_since_ipl",
    "log_ipl_matches_2y", "log_w_matches_1y", "log_matches_1y", "w_sr_z", "w_econ_z", "log_w_wkts_1y",
    "log_prev_max", "log_last_decayed", "unsold_last", "called_unsold_last", "age", "age_34_plus",
    "log_alternatives", "log_good_in_role", "log_money_per_star", "log_money_per_player", "mega",
    "set_1_2", "set_3_6", "list_pos",
    "india_sr_z", "india_econ_z", "v_india_sr_z", "log_v_india_matches",
]
PRICE_FEATURES = SELL_FEATURES + ["role"]
LABELS = {
    "log_base": "base price", "base_top": "top base price (2 cr)", "capped": "capped player",
    "overseas": "overseas player", "log_t20_caps": "T20I caps", "log_ipl_caps": "IPL caps",
    "ipl_ever": "has played IPL", "years_since_ipl": "years since last IPL match",
    "log_ipl_matches_2y": "IPL matches in the last 2 years",
    "log_w_matches_1y": "matches in the last 12 months, weighted by league strength",
    "log_matches_1y": "T20 matches in the last 12 months", "w_sr_z": "strike rate, last 12 months, strong leagues",
    "w_econ_z": "economy, last 12 months, strong leagues", "log_w_wkts_1y": "wickets, last 12 months, strong leagues",
    "log_prev_max": "top past IPL price", "log_last_decayed": "last IPL price (decayed by years since)",
    "unsold_last": "on a recent register and not sold", "called_unsold_last": "called at a recent auction and unsold",
    "age": "age", "age_34_plus": "aged 34 or more",
    "log_alternatives": "players of the same role and base price or more in the pool (scarcity)",
    "log_good_in_role": "good players (base 1 cr or more) of the role in the pool",
    "log_money_per_star": "money in the room per star player (inflation)",
    "log_money_per_player": "money in the room per player on the list", "mega": "mega auction",
    "set_1_2": "in the first 2 sets of the official list (marquee)", "set_3_6": "in sets 3-6 of the official list",
    "list_pos": "place in the official list order",
    "india_sr_z": "strike rate in India, last 2 years", "india_econ_z": "economy in India, last 2 years",
    "v_india_sr_z": "strike rate in T20Is against India, last 12 months",
    "log_v_india_matches": "T20Is against India, last 12 months", "role": "role",
}


# ---------------------------------------------------------------- inputs

@dataclass
class Reg:
    """One player on one official register (facts known before the auction)."""
    season: int
    player_id: int | None
    name: str
    base_cr: float
    overseas: bool
    role: str
    capped: bool
    t20_caps: int = 0
    ipl_caps: int = 0
    unsold_last: bool = False
    called_unsold_last: bool = False
    set_no: int | None = None  # official set (the IPL puts the players it expects to be wanted first)
    list_sr_no: int | None = None


@dataclass
class AuctionCtx:
    season: int
    date: str  # first auction day, ISO
    money_cr: float  # all teams' purse left before the auction
    regs: list[Reg] = field(default_factory=list)
    india: dict[int, np.ndarray] | None = None  # load_india(): None gives par values (tests, no warehouse)


def _int(x: str | None) -> int:
    try:
        return int(float(x)) if x not in (None, "") else 0
    except ValueError:
        return 0


def reg_from_row(season: int, r: dict) -> Reg:
    lakh = _int(r.get("reserve_price_lakh")) or 20
    capped_text = (r.get("capped_status") or r.get("c_u_a") or "").lower()
    country = r.get("country") or r.get("nationality") or "India"
    overseas = (r.get("overseas") or "").lower() in ("yes", "true", "1") if r.get("overseas") else country != "India"
    pid = r.get("player_id")
    return Reg(season=season, player_id=_int(pid) if pid not in (None, "") else None,
               name=r.get("player") or r.get("name") or "", base_cr=lakh / 100.0, overseas=overseas,
               role=val.norm_role(r.get("specialism") or r.get("role")),
               capped=capped_text.startswith("capped") or capped_text == "associate",
               t20_caps=_int(r.get("t20_caps")), ipl_caps=_int(r.get("ipl_caps")),
               set_no=_int(r.get("set_no")) or None, list_sr_no=_int(r.get("list_sr_no")) or None)


def read_registers(path: Path = REGISTERS_CSV, seasons=SEASONS) -> dict[int, list[Reg]]:
    out: dict[int, list[Reg]] = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            y = _int(r["year"])
            if y in seasons:
                out.setdefault(y, []).append(reg_from_row(y, r))
    return out


def read_called_unsold(path: Path = UNSOLD_CSV) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["player_id"] and r["called_unsold"] == "True":
                out.setdefault(_int(r["season"]), set()).add(_int(r["player_id"]))
    return out


def read_money(path: Path = PURSE_CSV) -> dict[int, float]:
    """Sum over teams of the purse left before the auction (official rows first; one row per team id)."""
    best: dict[tuple[int, str], tuple[int, float]] = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not r["field"].startswith("remaining_before_auction") or not r["value_cr"]:
                continue
            key = (_int(r["season"]), r["team_id"] or r["team"])
            rank = 0 if r["confidence"].startswith("official") else 1
            if key not in best or rank < best[key][0]:
                best[key] = (rank, float(r["value_cr"]))
    money: dict[int, float] = {}
    for (season, _), (_, v) in best.items():
        money[season] = money.get(season, 0.0) + v
    return money


def mark_unsold_last(regs: dict[int, list[Reg]], sold: dict[int, dict[int, float]],
                     called: dict[int, set[int]], all_regs: dict[int, set[int]]) -> None:
    """unsold_last: on a register in the 3 years before and not sold since. all_regs: player ids per earlier year."""
    for y, rows in regs.items():
        for r in rows:
            if r.player_id is None:
                continue
            seen = [yy for yy in range(y - 3, y) if r.player_id in all_regs.get(yy, set())]
            r.unsold_last = bool(seen) and not any(r.player_id in sold.get(yy, {}) for yy in range(max(seen), y))
            r.called_unsold_last = r.unsold_last and r.player_id in called.get(max(seen), set())


# ---------------------------------------------------------------- features

# load_india() columns
I_DATE, I_IN_INDIA, I_V_INDIA, I_SMAT, I_RUNS, I_BALLS, I_BOWL_BALLS, I_BOWL_RUNS, I_WKTS = range(9)
INDIA_SQL = f"""
SELECT pm.player_id, pm.match_date,
       CASE WHEN v.country = 'India' THEN 1 ELSE 0 END AS in_india,
       CASE WHEN co.short_name = 'T20I' AND {INDIA_TEAM} IN (m.team1_id, m.team2_id) AND pm.team_id <> {INDIA_TEAM}
            THEN 1 ELSE 0 END AS v_india,
       CASE WHEN co.short_name = 'SMAT' THEN 1 ELSE 0 END AS smat,
       pm.bat_runs, pm.bat_balls, pm.bowl_balls, pm.bowl_runs, pm.bowl_wkts
FROM core_player_match pm
JOIN matches m ON m.match_id = pm.match_id
JOIN competitions co ON co.competition_id = m.competition_id
LEFT JOIN venues v ON v.venue_id = m.venue_id
"""


def load_india(wh) -> dict[int, np.ndarray]:
    """Per player: rows of [date_ord, in India, T20I against India, SMAT, bat runs, bat balls, bowl balls,
    bowl runs, wickets] (all T20 matches in the warehouse)."""
    out: dict[int, list] = {}
    for pid, d, *nums in wh.query(INDIA_SQL, max_rows=None, timeout_s=120).rows:
        try:
            o = dt.date.fromisoformat(str(d)[:10]).toordinal()
        except ValueError:
            continue
        out.setdefault(int(pid), []).append([o, *[float(n or 0) for n in nums]])
    return {p: np.array(v, dtype=float) for p, v in out.items()}


def shrunk_sr(runs: float, balls: float) -> float:
    return 100.0 * (runs + SR_PAR / 100.0 * BAT_PRIOR_BALLS) / (balls + BAT_PRIOR_BALLS)


def shrunk_econ(runs: float, balls: float) -> float:
    return 6.0 * (runs + ECON_PAR / 6.0 * BOWL_PRIOR_BALLS) / (balls + BOWL_PRIOR_BALLS)


def india_facts(rows: np.ndarray | None, d: int) -> dict:
    """Indian-conditions numbers before day d: in India (2 years) and T20Is against India (12 months)."""
    f = {"india_runs": 0.0, "india_balls": 0.0, "india_bowl_balls": 0.0, "india_bowl_runs": 0.0, "india_wkts": 0.0,
         "v_india_matches": 0, "v_india_runs": 0.0, "v_india_balls": 0.0}
    if rows is None or not len(rows):
        return f
    before = rows[rows[:, I_DATE] < d]
    ind = before[(before[:, I_IN_INDIA] == 1) & (before[:, I_DATE] >= d - WINDOW_INDIA)]
    f["india_runs"], f["india_balls"] = float(ind[:, I_RUNS].sum()), float(ind[:, I_BALLS].sum())
    f["india_bowl_balls"], f["india_bowl_runs"] = float(ind[:, I_BOWL_BALLS].sum()), float(ind[:, I_BOWL_RUNS].sum())
    f["india_wkts"] = float(ind[:, I_WKTS].sum())
    vi = before[(before[:, I_V_INDIA] == 1) & (before[:, I_DATE] >= d - WINDOW_FORM)]
    f["v_india_matches"] = len(vi)
    f["v_india_runs"], f["v_india_balls"] = float(vi[:, I_RUNS].sum()), float(vi[:, I_BALLS].sum())
    return f


def smat_facts(rows: np.ndarray | None, d: int) -> dict:
    """SMAT (Indian domestic T20) in the 12 months before day d."""
    f = {"smat_matches": 0, "smat_runs": 0.0, "smat_balls": 0.0, "smat_bowl_balls": 0.0, "smat_bowl_runs": 0.0,
         "smat_wkts": 0.0}
    if rows is None or not len(rows):
        return f
    s = rows[(rows[:, I_SMAT] == 1) & (rows[:, I_DATE] < d) & (rows[:, I_DATE] >= d - WINDOW_FORM)]
    f["smat_matches"] = len(s)
    for k, c in (("smat_runs", I_RUNS), ("smat_balls", I_BALLS), ("smat_bowl_balls", I_BOWL_BALLS),
                 ("smat_bowl_runs", I_BOWL_RUNS), ("smat_wkts", I_WKTS)):
        f[k] = float(s[:, c].sum())
    return f

def league_strength(h: val.History, date_text: str) -> dict[int, float]:
    """Per competition: share of player-matches in the 3 years before the date by players who also played IPL then."""
    d = dt.date.fromisoformat(date_text[:10]).toordinal()
    total: dict[int, int] = {}
    with_ipl: dict[int, int] = {}
    for m in h.matches.values():
        w = m[(m[:, 0] < d) & (m[:, 0] >= d - WINDOW_STRENGTH)]
        if not len(w):
            continue
        comps, counts = np.unique(w[:, 1].astype(int), return_counts=True)
        ipl = bool((comps == IPL).any())
        for c, n in zip(comps.tolist(), counts.tolist()):
            total[c] = total.get(c, 0) + n
            if ipl:
                with_ipl[c] = with_ipl.get(c, 0) + n
    out = {c: round(with_ipl.get(c, 0) / n, 3) for c, n in total.items() if n}
    out[IPL] = 1.0
    return out


def pool_context(regs: list[Reg]) -> dict[int, tuple[int, int]]:
    """Per register row index: (alternatives, good players in the role)."""
    good: dict[str, int] = {}
    for r in regs:
        if r.base_cr >= GOOD_BASE_CR:
            good[r.role] = good.get(r.role, 0) + 1
    out = {}
    for i, r in enumerate(regs):
        alt = sum(1 for o in regs if o is not r and o.role == r.role and o.overseas == r.overseas
                  and o.base_cr >= r.base_cr - 1e-9)
        out[i] = (alt, good.get(r.role, 0))
    return out


def features(h: val.History, r: Reg, a: AuctionCtx, strength: dict[int, float], alt: int, good_in_role: int
             ) -> tuple[np.ndarray, dict]:
    """Feature vector (PRICE_FEATURES order; the sell model uses the first len(SELL_FEATURES)) and readable facts.
    Only match rows strictly before the auction date and prices from earlier seasons are used."""
    d = dt.date.fromisoformat(a.date[:10]).toordinal()
    m = h.matches.get(r.player_id) if r.player_id is not None else None
    f = {"ipl_last_season": None, "ipl_matches_2y": 0, "matches_1y": 0, "w_matches_1y": 0.0, "w_runs": 0.0,
         "w_balls": 0.0, "w_bowl_balls": 0.0, "w_bowl_runs": 0.0, "w_wkts": 0.0}
    if m is not None and len(m):
        before = m[m[:, 0] < d]
        ipl = before[before[:, 1] == IPL]
        if len(ipl):
            f["ipl_last_season"] = dt.date.fromordinal(int(ipl[:, 0].max())).year
        f["ipl_matches_2y"] = int((ipl[:, 0] >= d - 730).sum())
        y1 = before[before[:, 0] >= d - WINDOW_FORM]
        f["matches_1y"] = len(y1)
        if len(y1):
            w = np.array([strength.get(int(c), 0.0) for c in y1[:, 1]])
            f["w_matches_1y"] = float(w.sum())
            f["w_runs"], f["w_balls"] = float(w @ y1[:, 2]), float(w @ y1[:, 3])
            f["w_bowl_balls"], f["w_bowl_runs"], f["w_wkts"] = float(w @ y1[:, 5]), float(w @ y1[:, 6]), float(w @ y1[:, 7])
    p = h.players.get(r.player_id, {}) if r.player_id is not None else {}
    age = (d - p["dob"]) / 365.25 if p.get("dob") else 28.0
    past = [(s, amt) for s, amt in h.prices.get(r.player_id, []) if s < a.season] if r.player_id is not None else []
    prev_max = max((amt for _, amt in past), default=0.0)
    last = max(past) if past else None
    decayed = last[1] * 0.75 ** (a.season - last[0]) if last else 0.0
    years = NEVER_YEARS if f["ipl_last_season"] is None else min(NEVER_YEARS, a.season - f["ipl_last_season"])
    sr = 100.0 * f["w_runs"] / f["w_balls"] if f["w_balls"] >= 60 else None
    econ = 6.0 * f["w_bowl_runs"] / f["w_bowl_balls"] if f["w_bowl_balls"] >= 60 else None
    ind = india_facts(a.india.get(r.player_id) if a.india and r.player_id is not None else None, d)
    stars = sum(1 for o in a.regs if o.base_cr >= STAR_BASE_CR)
    listed = max((o.list_sr_no or 0) for o in a.regs) or 1
    list_pos = (r.list_sr_no or listed) / listed
    vec = [math.log(r.base_cr), 1.0 if r.base_cr >= 2.0 - 1e-9 else 0.0, 1.0 if r.capped else 0.0,
           1.0 if r.overseas else 0.0, math.log1p(r.t20_caps), math.log1p(r.ipl_caps),
           1.0 if f["ipl_last_season"] else 0.0, years, math.log1p(f["ipl_matches_2y"]),
           math.log1p(f["w_matches_1y"]), math.log1p(f["matches_1y"]),
           ((sr if sr is not None else SR_PAR) - SR_PAR) / 20.0, ECON_PAR - (econ if econ is not None else ECON_PAR),
           math.log1p(f["w_wkts"]), math.log1p(prev_max), math.log1p(decayed), 1.0 if r.unsold_last else 0.0,
           1.0 if r.called_unsold_last else 0.0, age, 1.0 if age >= 34 else 0.0, math.log1p(alt),
           math.log1p(good_in_role), math.log(max(a.money_cr, 1.0) / max(stars, 1)),
           math.log(max(a.money_cr, 1.0) / max(len(a.regs), 1)), 1.0 if a.season in val.MEGA else 0.0,
           1.0 if r.set_no is not None and r.set_no <= 2 else 0.0,
           1.0 if r.set_no is not None and 3 <= r.set_no <= 6 else 0.0, list_pos,
           (shrunk_sr(ind["india_runs"], ind["india_balls"]) - SR_PAR) / 20.0,
           ECON_PAR - shrunk_econ(ind["india_bowl_runs"], ind["india_bowl_balls"]),
           (shrunk_sr(ind["v_india_runs"], ind["v_india_balls"]) - SR_PAR) / 20.0,
           math.log1p(ind["v_india_matches"]),
           float(val.ROLE_CODE[r.role])]
    facts = {**f, "age": round(age, 1), "years_since_ipl": years, "prev_max_cr": prev_max,
             "last_price_decayed_cr": round(decayed, 2), "w_sr_1y": round(sr, 1) if sr else None,
             "w_econ_1y": round(econ, 2) if econ else None, "alternatives": alt, "good_in_role": good_in_role,
             "stars": stars, **ind}
    return np.array(vec, dtype=float), facts


def auction_rows(h: val.History, a: AuctionCtx, sold: dict[int, float] | None = None, *,
                 include_unlinked: bool = False) -> list[dict]:
    """Feature rows for every linked player on the register (and the unlinked ones when asked: register facts only).
    sold: player_id -> price (training labels)."""
    strength = league_strength(h, a.date)
    ctx = pool_context(a.regs)
    rows = []
    for i, r in enumerate(a.regs):
        if r.player_id is None and not include_unlinked:
            continue
        x, facts = features(h, r, a, strength, *ctx[i])
        price = (sold or {}).get(r.player_id)
        rows.append({"season": a.season, "player_id": r.player_id, "name": r.name, "base_cr": r.base_cr, "x": x,
                     "facts": facts, "sold": price is not None, "price": price, "reg": r})
    return rows


# ---------------------------------------------------------------- models

class Logistic(sell.Logistic):
    """sell.Logistic with its own feature list (v2)."""

    def to_json(self) -> dict:
        d = super().to_json()
        d["features"] = SELL_FEATURES
        return d


@dataclass
class ValueModelV2:
    sell_model: Logistic
    price: dict[float, val.QuantileGBM]
    widen: float = 1.0  # P50-to-P90 width factor (log scale, >= 1), chosen by cross-validation in the train seasons
    low: float = 1.0  # P10 factor (log of P10 / base, 0..1): 0 puts P10 at the base price; chosen the same way
    cap_cr: float = 1e9  # P50 and P90 are at most the highest price in the training sales
    choice: dict = field(default_factory=dict)  # what the inner cross-validation chose, for the model card

    def p_sell(self, X: np.ndarray) -> np.ndarray:
        return self.sell_model.predict(X[:, : len(SELL_FEATURES)])

    def bands(self, X: np.ndarray, base: np.ndarray) -> np.ndarray:
        """(n, 3) P10, P50, P90 in crore: sorted, at least the base price."""
        q = np.sort(np.stack([self.price[a].predict(X) for a in val.ALPHAS], axis=1), axis=1)
        q[:, 0] = self.low * np.maximum(q[:, 0], 0.0)  # many players sell at the base price (40-66% a season)
        q[:, 2] = q[:, 1] + self.widen * (q[:, 2] - q[:, 1])
        b = np.maximum(np.exp(q) * base[:, None], base[:, None])
        return np.maximum(np.minimum(b, self.cap_cr), base[:, None])

    def drivers(self, x: np.ndarray, top: int = 3, effect: str | None = None) -> list[dict]:
        """The features that move this player's sell chance most against an average register player.
        effect="down": only the ones that lower it (the written reason when a player rarely sells)."""
        m = self.sell_model
        xs = x[: len(SELL_FEATURES)]
        contrib = ((xs - m.mu) / m.sd) * m.w
        if effect == "down":
            contrib = np.minimum(contrib, 0.0)
        order = np.argsort(-np.abs(contrib))[:top]
        return [{"label": LABELS[SELL_FEATURES[i]], "effect": "up" if contrib[i] > 0 else "down",
                 "logit": round(float(contrib[i]), 2)} for i in order if abs(contrib[i]) >= 0.15]


SELL_L2 = (1.0, 5.0, 25.0)  # the inner cross-validation picks one (lowest log loss)
GBM = (  # the inner cross-validation picks one (lowest P50 error in crore)
    {"n_trees": 120, "lr": 0.08, "depth": 2, "min_leaf": 10},
    {"n_trees": 80, "lr": 0.05, "depth": 2, "min_leaf": 20},
    {"n_trees": 150, "lr": 0.05, "depth": 3, "min_leaf": 15},
)
TAIL = 0.10  # at most 10% of the cross-validation sales below P10, and at most 10% above P90
LOW = tuple(round(1.0 - 0.1 * i, 1) for i in range(11))  # 1.0 .. 0.0
WIDEN = tuple(round(1.0 + 0.1 * i, 1) for i in range(21))  # 1.0 .. 3.0


def _xy_price(rows: list[dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    sold = [r for r in rows if r["sold"]]
    base = np.array([r["base_cr"] for r in sold])
    price = np.array([max(r["price"], r["base_cr"]) for r in sold])
    return np.array([r["x"] for r in sold]), np.log(price / base), base, price


def _xy_sell(rows: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    return (np.array([r["x"][: len(SELL_FEATURES)] for r in rows]),
            np.array([1.0 if r["sold"] else 0.0 for r in rows]))


def inner_cv(rows: list[dict]) -> dict:
    """Leave one training season out, inside the training rows only: pick the sell L2, the price settings and the
    P10 factor (the largest with at most 10% of sales below P10) and the P50-to-P90 width (the smallest with at most
    10% above P90). The test season is never seen."""
    seasons = sorted({r["season"] for r in rows})
    folds = [([r for r in rows if r["season"] != s], [r for r in rows if r["season"] == s]) for s in seasons]
    loss = {}
    for l2 in SELL_L2:
        ll = []
        for tr, te in folds:
            X, y = _xy_sell(tr)
            Xt, yt = _xy_sell(te)
            p = Logistic(l2=l2).fit(X, y).predict(Xt)
            ll.append(float(-np.mean(yt * np.log(p + 1e-9) + (1 - yt) * np.log(1 - p + 1e-9))))
        loss[l2] = float(np.mean(ll))
    mae, logs = {}, {}
    for i, g in enumerate(GBM):
        err, parts = [], []
        for tr, te in folds:
            X, y, _, _ = _xy_price(tr)
            Xt, yt, bt, pt = _xy_price(te)
            q = np.sort(np.stack([val.QuantileGBM(a, **g).fit(X, y).predict(Xt) for a in val.ALPHAS], axis=1), axis=1)
            err.append(np.abs(np.exp(q[:, 1]) * bt - pt))
            parts.append((q, yt))
        mae[i] = float(np.mean(np.concatenate(err)))
        logs[i] = parts
    best = min(mae, key=mae.get)
    q = np.concatenate([q for q, _ in logs[best]])
    yt = np.concatenate([y for _, y in logs[best]])
    base = np.concatenate([np.array([r["base_cr"] for r in te if r["sold"]]) for _, te in folds])
    cap = np.log(max(r["price"] for r in rows if r["sold"]) / base)  # the cap of bands(), on the log(price/base) scale
    low = next((k for k in LOW if float(np.mean(yt < k * np.maximum(q[:, 0], 0.0) - 1e-9)) <= TAIL), 0.0)
    widen = next((k for k in WIDEN if float(np.mean(
        yt > np.minimum(np.maximum(q[:, 1] + k * (q[:, 2] - q[:, 1]), 0.0), cap) + 1e-9)) <= TAIL), WIDEN[-1])
    return {"sell_l2": min(loss, key=loss.get), "sell_log_loss_cv": {str(k): round(v, 4) for k, v in loss.items()},
            "gbm": GBM[best], "price_mae_cv": {str(GBM[i]): round(v, 3) for i, v in mae.items()}, "low": low,
            "widen": widen}


def fit(rows: list[dict], choice: dict | None = None) -> ValueModelV2:
    choice = choice or inner_cv(rows)
    X, y = _xy_sell(rows)
    sm = Logistic(l2=choice["sell_l2"]).fit(X, y)
    Xs, ys, _, _ = _xy_price(rows)
    price = {a: val.QuantileGBM(a, **choice["gbm"]).fit(Xs, ys) for a in val.ALPHAS}
    cap = max(r["price"] for r in rows if r["sold"])
    return ValueModelV2(sm, price, choice["widen"], choice.get("low", 1.0), cap, {**choice, "cap_cr": cap})


# ---------------------------------------------------------------- scores

def auc(p: np.ndarray, y: np.ndarray) -> float:
    r = np.argsort(np.argsort(p)) + 1
    n1, n0 = y.sum(), len(y) - y.sum()
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)) if n1 and n0 else float("nan")


def f1(pred: np.ndarray, y: np.ndarray) -> float:
    tp = float((pred & (y == 1)).sum())
    return 2 * tp / max(1.0, float(pred.sum() + y.sum()))


def sell_scores(p: np.ndarray, y: np.ndarray) -> dict:
    return {"n": int(len(y)), "sold": int(y.sum()), "expected_sold": round(float(p.sum()), 1),
            "f1_at_0_5": round(f1(p >= 0.5, y), 3), "auc": round(auc(p, y), 3),
            "log_loss": round(float(-np.mean(y * np.log(p + 1e-9) + (1 - y) * np.log(1 - p + 1e-9))), 3)}


def price_scores(band: np.ndarray, price: np.ndarray) -> dict:
    lo, mid, hi = band[:, 0], band[:, 1], band[:, 2]
    return {"n": int(len(price)), "mae_cr": round(float(np.mean(np.abs(mid - price))), 2),
            "median_ae_cr": round(float(np.median(np.abs(mid - price))), 2),
            "spearman": round(val._spearman(mid, price), 3),
            "coverage_p10_p90": round(float(np.mean((price >= lo - 1e-9) & (price <= hi + 1e-9))), 3)}
