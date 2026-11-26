"""Player price bands for the mock IPL 2027 auction (PRD v2 4.5 step 3; ARCHITECTURE.md 6.5).

Quantile gradient boosting (P10, P50, P90) on IPL auction sales. Train on the 2018-2024 auctions, test on 2025-2026.
No model API is called: this is a small tree model written with numpy (scikit-learn is not a dependency).

Target: log(price / purse per team that year), so one model covers auctions with different purses. Features
are computed as of the auction date only (no future data): T20 form in the 3 years before the auction (all 9
master competitions), IPL matches, past IPL prices, role, age, overseas, international cap, mega or mini auction.
Unsold players are not in the training set (censored; a known limit in the model card).
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass

import numpy as np

from app.data.warehouse import Warehouse, page_warehouse

ALPHAS = (0.1, 0.5, 0.9)
TRAIN_SEASONS = range(2018, 2025)
TEST_SEASONS = (2025, 2026)
MEGA = {2018, 2022, 2025}
# Purse per team, in crore. 2018-2025 are the published values; 2026 is assumed equal to 2025 (check);
# 2027 is from purse.csv (mart_auction_team_2027.total_purse_cr).
PURSE_CR = {2018: 80, 2019: 82, 2020: 85, 2021: 85, 2022: 90, 2023: 95, 2024: 100, 2025: 120, 2026: 120, 2027: 130}
AUCTION_2027 = "2026-12-16"
WINDOW_DAYS = 3 * 365
MIN_PRICE_CR = 0.3  # lowest base price in 2025-26
FEATURES = ["matches_3y", "matches_1y", "bat_runs", "bat_balls", "bat_sr", "runs_per_out", "bowl_balls",
            "bowl_wkts", "bowl_econ", "ipl_matches_3y", "ipl_matches_all", "prev_max_cr", "prev_last_cr",
            "seasons_since_price", "overseas", "age", "role", "intl_capped", "mega"]
ROLE_CODE = {"batter": 0, "keeper": 1, "allrounder": 2, "bowler": 3}


def norm_role(raw: str | None, bat_balls: float = 0, bowl_balls: float = 0) -> str:
    """One of batter, keeper, allrounder, bowler. Unknown roles come from the ball counts."""
    r = (raw or "").lower()
    if "keep" in r or "wk" in r:
        return "keeper"
    if "all" in r:
        return "allrounder"
    if "bowl" in r:
        return "bowler"
    if "bat" in r:
        return "batter"
    if bowl_balls > 3 * max(bat_balls, 1):
        return "bowler"
    if bowl_balls > 0.5 * bat_balls and bowl_balls > 120:
        return "allrounder"
    return "batter"


# ---------------------------------------------------------------- quantile gradient boosting

class _Tree:
    """Regression tree on the negative gradient; leaf values are set by the caller (quantile of residuals)."""

    def __init__(self, depth: int, min_leaf: int, thresholds: list[np.ndarray]):
        self.depth, self.min_leaf, self.thresholds = depth, min_leaf, thresholds
        self.nodes: list = []  # (feature, threshold, left, right) or ("leaf", leaf_no)
        self.n_leaves = 0

    def fit(self, X: np.ndarray, g: np.ndarray) -> np.ndarray:
        leaf_of = np.zeros(len(g), dtype=int)
        self._grow(X, g, np.arange(len(g)), 0, leaf_of)
        return leaf_of

    def _grow(self, X, g, idx, level, leaf_of) -> int:
        node = len(self.nodes)
        self.nodes.append(None)
        best = None
        if level < self.depth and len(idx) >= 2 * self.min_leaf:
            gi = g[idx]
            total, n = gi.sum(), len(idx)
            for f, cuts in enumerate(self.thresholds):
                col = X[idx, f]
                for t in cuts:
                    left = col <= t
                    nl = int(left.sum())
                    if nl < self.min_leaf or n - nl < self.min_leaf:
                        continue
                    sl = gi[left].sum()
                    gain = sl * sl / nl + (total - sl) ** 2 / (n - nl) - total * total / n
                    if best is None or gain > best[0]:
                        best = (gain, f, t, left)
        if best is None or best[0] <= 1e-12:
            self.nodes[node] = ("leaf", self.n_leaves)
            leaf_of[idx] = self.n_leaves
            self.n_leaves += 1
            return node
        _, f, t, left = best
        li = self._grow(X, g, idx[left], level + 1, leaf_of)
        ri = self._grow(X, g, idx[~left], level + 1, leaf_of)
        self.nodes[node] = (f, t, li, ri)
        return node

    def leaf(self, X: np.ndarray) -> np.ndarray:
        out = np.empty(len(X), dtype=int)
        for i, x in enumerate(X):
            node = self.nodes[0]
            while node[0] != "leaf":
                node = self.nodes[node[2] if x[node[0]] <= node[1] else node[3]]
            out[i] = node[1]
        return out


class QuantileGBM:
    def __init__(self, alpha: float, n_trees: int = 150, lr: float = 0.08, depth: int = 3, min_leaf: int = 12,
                 subsample: float = 0.8, seed: int = 20261126):
        self.alpha, self.n_trees, self.lr, self.depth, self.min_leaf = alpha, n_trees, lr, depth, min_leaf
        self.subsample, self.seed = subsample, seed
        self.trees: list[tuple[_Tree, np.ndarray]] = []
        self.f0 = 0.0

    def fit(self, X: np.ndarray, y: np.ndarray) -> QuantileGBM:
        rng = np.random.default_rng(self.seed)
        thresholds = [np.unique(np.quantile(X[:, f], np.linspace(0.04, 0.96, 24))) for f in range(X.shape[1])]
        self.f0 = float(np.quantile(y, self.alpha))
        F = np.full(len(y), self.f0)
        for _ in range(self.n_trees):
            idx = rng.choice(len(y), size=max(2 * self.min_leaf, int(self.subsample * len(y))), replace=False)
            r = y[idx] - F[idx]
            g = np.where(r > 0, self.alpha, self.alpha - 1.0)
            tree = _Tree(self.depth, self.min_leaf, thresholds)
            leaf_of = tree.fit(X[idx], g)
            values = np.zeros(tree.n_leaves)
            for leaf in range(tree.n_leaves):
                values[leaf] = np.quantile(r[leaf_of == leaf], self.alpha)
            self.trees.append((tree, values))
            F += self.lr * values[tree.leaf(X)]
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        F = np.full(len(X), self.f0)
        for tree, values in self.trees:
            F += self.lr * values[tree.leaf(X)]
        return F


# ---------------------------------------------------------------- features

@dataclass
class History:
    """Per-player match rows and price rows, loaded once."""
    matches: dict[int, np.ndarray]  # player -> rows of [date_ord, comp, bat_runs, bat_balls, bat_out, bowl_balls,
    #                                                bowl_runs, bowl_wkts]
    prices: dict[int, list[tuple[int, float]]]  # player -> [(season, amount_cr)] from auction sales and retentions
    players: dict[int, dict]  # core_player facts: dob, role, nationality, first T20I date


def _ord(date_text: str | None) -> int | None:
    if not date_text:
        return None
    try:
        return dt.date.fromisoformat(str(date_text)[:10]).toordinal()
    except ValueError:
        return None


def load_history(wh: Warehouse | None = None) -> History:
    wh = wh or page_warehouse()
    rows = wh.query("SELECT player_id, match_date, competition_id, bat_runs, bat_balls, bat_out, bowl_balls, bowl_runs,"
                    " bowl_wkts FROM core_player_match", max_rows=None, timeout_s=120).rows
    by_player: dict[int, list] = {}
    for pid, d, comp, *nums in rows:
        o = _ord(d)
        if o is not None:
            by_player.setdefault(pid, []).append([o, comp, *[n or 0 for n in nums]])
    matches = {p: np.array(sorted(v), dtype=float) for p, v in by_player.items()}
    prices: dict[int, list] = {}
    for pid, season, amount in wh.query("SELECT player_id, season, amount_cr FROM mart_ipl_price_history "
                                        "WHERE amount_cr IS NOT NULL", max_rows=None).rows:
        if pid is not None:
            prices.setdefault(pid, []).append((int(season), float(amount)))
    players = {}
    for pid, dob, role, nat, country, t20i_first in wh.query(
            "SELECT player_id, date_of_birth, playing_role, nationality, country, t20i_first_date FROM core_player",
            max_rows=None).rows:
        players[pid] = {"dob": _ord(dob), "role": role, "nationality": nat or country, "t20i_first": _ord(t20i_first)}
    return History(matches, prices, players)


def features(h: History, player_id: int | None, season: int, date_text: str, *, overseas: bool | None = None,
             role: str | None = None) -> tuple[np.ndarray, dict]:
    """Feature vector as of the auction date (rows strictly before it). Returns (vector, readable facts)."""
    d = _ord(date_text)
    m = h.matches.get(player_id) if player_id is not None else None
    facts = {"matches_3y": 0, "matches_1y": 0, "bat_runs": 0, "bat_balls": 0, "bat_out": 0, "bowl_balls": 0,
             "bowl_runs": 0, "bowl_wkts": 0, "ipl_matches_3y": 0, "ipl_matches_all": 0}
    if m is not None and len(m):
        before = m[m[:, 0] < d]
        win = before[before[:, 0] >= d - WINDOW_DAYS]
        facts["matches_3y"] = len(win)
        facts["matches_1y"] = int((win[:, 0] >= d - 365).sum())
        for i, k in enumerate(["bat_runs", "bat_balls", "bat_out", "bowl_balls", "bowl_runs", "bowl_wkts"]):
            facts[k] = int(win[:, 2 + i].sum())
        facts["ipl_matches_3y"] = int((win[:, 1] == 2).sum())
        facts["ipl_matches_all"] = int((before[:, 1] == 2).sum())
    past = [(s, a) for s, a in h.prices.get(player_id, []) if s < season] if player_id is not None else []
    prev_max = max((a for _, a in past), default=0.0)
    last = max(past) if past else None
    p = h.players.get(player_id, {}) if player_id is not None else {}
    if overseas is None:
        overseas = (p.get("nationality") or "India") != "India"
    role = role or norm_role(p.get("role"), facts["bat_balls"], facts["bowl_balls"])
    age = (d - p["dob"]) / 365.25 if p.get("dob") else 28.0
    sr = 100.0 * facts["bat_runs"] / facts["bat_balls"] if facts["bat_balls"] >= 30 else 0.0
    rpo = facts["bat_runs"] / max(facts["bat_out"], 1) if facts["bat_balls"] >= 30 else 0.0
    econ = 6.0 * facts["bowl_runs"] / facts["bowl_balls"] if facts["bowl_balls"] >= 60 else 0.0
    capped = 1.0 if p.get("t20i_first") and p["t20i_first"] < d else 0.0
    vec = [facts["matches_3y"], facts["matches_1y"], facts["bat_runs"], facts["bat_balls"], sr, rpo,
           facts["bowl_balls"], facts["bowl_wkts"], econ, facts["ipl_matches_3y"], facts["ipl_matches_all"], prev_max,
           last[1] if last else 0.0, season - last[0] if last else 20, 1.0 if overseas else 0.0, age,
           ROLE_CODE[role], capped, 1.0 if season in MEGA else 0.0]
    facts.update({"role": role, "age": round(age, 1), "overseas": bool(overseas), "prev_max_cr": prev_max,
                  "last_price_cr": last[1] if last else None, "last_price_season": last[0] if last else None,
                  "bat_sr": round(sr, 1) if sr else None, "bowl_econ": round(econ, 2) if econ else None,
                  "intl_capped": bool(capped)})
    return np.array(vec, dtype=float), facts


def training_rows(h: History, wh: Warehouse | None = None) -> list[dict]:
    wh = wh or page_warehouse()
    rows = wh.query(
        """
        SELECT s.season, s.player_id, s.price_cr_best AS price, s.country, d.first_date
        FROM stg_ipl_auction_sales s
        JOIN (SELECT season, MIN(auction_date) AS first_date FROM stg_ipl_auction_sales GROUP BY season) d
          ON d.season = s.season
        WHERE s.player_id IS NOT NULL AND s.price_cr_best > 0 AND s.season >= 2018
        ORDER BY s.season, s.sale_id
        """, max_rows=None).dicts()
    out = []
    for r in rows:
        x, _ = features(h, r["player_id"], int(r["season"]), str(r["first_date"]),
                        overseas=None if r["country"] is None else r["country"] != "India")
        out.append({"season": int(r["season"]), "player_id": r["player_id"], "price": float(r["price"]), "x": x,
                    "y": math.log(float(r["price"]) / PURSE_CR[int(r["season"])])})
    return out


def _spearman(a: np.ndarray, b: np.ndarray) -> float:
    ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
    return float(np.corrcoef(ra, rb)[0, 1])


@dataclass
class PriceModel:
    models: dict[float, QuantileGBM]
    card: dict

    def band(self, x: np.ndarray, season: int = 2027) -> tuple[float, float, float]:
        q = sorted(float(math.exp(self.models[a].predict(x[None, :])[0]) * PURSE_CR[season]) for a in ALPHAS)
        return tuple(round(max(MIN_PRICE_CR, v), 2) for v in q)  # type: ignore[return-value]


def train(h: History, wh: Warehouse | None = None) -> PriceModel:
    rows = training_rows(h, wh)
    tr = [r for r in rows if r["season"] in TRAIN_SEASONS]
    te = [r for r in rows if r["season"] in TEST_SEASONS]
    Xtr, ytr = np.array([r["x"] for r in tr]), np.array([r["y"] for r in tr])
    models = {a: QuantileGBM(a).fit(Xtr, ytr) for a in ALPHAS}
    Xte = np.array([r["x"] for r in te])
    price = np.array([r["price"] for r in te])
    purse = np.array([PURSE_CR[r["season"]] for r in te])
    pred = {a: np.exp(models[a].predict(Xte)) * purse for a in ALPHAS}
    lo, mid, hi = (np.maximum(MIN_PRICE_CR, np.minimum.reduce([pred[a] for a in ALPHAS])),
                   pred[0.5], np.maximum.reduce([pred[a] for a in ALPHAS]))
    last = np.array([r["x"][FEATURES.index("prev_last_cr")] for r in te])
    has_last = last > 0
    base = np.full(len(te), MIN_PRICE_CR)
    card = {
        "model": "quantile gradient boosting (numpy), 150 trees, depth 3, learning rate 0.08",
        "target": "log(price / purse per team)", "train": f"{len(tr)} sales, 2018-2024",
        "test": f"{len(te)} sales, 2025-2026", "features": FEATURES,
        "mae_cr": round(float(np.mean(np.abs(mid - price))), 2),
        "median_ae_cr": round(float(np.median(np.abs(mid - price))), 2),
        "spearman": round(_spearman(mid, price), 3),
        "band_coverage_p10_p90": round(float(np.mean((price >= lo) & (price <= hi))), 3),
        "baselines": {
            "last_price": {"n": int(has_last.sum()),
                           "mae_cr": round(float(np.mean(np.abs(last[has_last] - price[has_last]))), 2)
                           if has_last.any() else None,
                           "model_mae_cr_same_rows": round(float(np.mean(np.abs(mid[has_last] - price[has_last]))), 2)
                           if has_last.any() else None},
            "min_base_price": {"mae_cr": round(float(np.mean(np.abs(base - price))), 2)},
        },
        "assumptions": ["2026 purse assumed 120 cr (same as 2025)", "unsold players are not in the training set",
                        "prices are ranges, not promises"],
    }
    return PriceModel(models, card)
