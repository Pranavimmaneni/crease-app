"""Sell probability (p_sell) for the mock IPL 2027 auction.

The price model (valuation.py) learns only from sold players, so it gives a "price if sold" even to a player the
market does not want. This model answers the other question: will any team buy him at all?

Logistic regression (numpy), one row per player on an official auction register 2018-2026, label = sold that year.
Train 2018-2024, test 2025-2026. Features are computed as of the auction date only. The coefficients are small and
readable; they are stored in p_sell_model.json (no data rows), written by scripts/train_p_sell.py.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

from app.auction import valuation as val

MODEL_PATH = Path(__file__).with_name("p_sell_model.json")
IPL, INTL, SMAT, LEAGUES = 2, (1, 7), 3, (4, 5, 6, 8, 9)
NEVER_YEARS = 6  # years since the last IPL match for a player who never played IPL
FEATURES = ["ipl_ever", "years_since_ipl", "log_ipl_matches_2y", "log_matches_1y", "log_intl_1y", "log_league_1y",
            "log_smat_1y", "bat_sr_1y_z", "bowl_econ_1y_z", "age", "age_34_plus", "overseas", "intl_capped",
            "log_last_price_decayed", "unsold_last", "called_unsold_last", "mega"]
LABELS = {  # plain words for the reason text in the UI
    "ipl_ever": "has played IPL", "years_since_ipl": "years since last IPL match",
    "log_ipl_matches_2y": "IPL matches in the last 2 years", "log_matches_1y": "T20 matches in the last 12 months",
    "log_intl_1y": "T20Is in the last 12 months", "log_league_1y": "overseas league matches in the last 12 months",
    "log_smat_1y": "SMAT matches in the last 12 months", "bat_sr_1y_z": "batting strike rate, last 12 months",
    "bowl_econ_1y_z": "bowling economy, last 12 months", "age": "age", "age_34_plus": "aged 34 or more",
    "overseas": "overseas player", "intl_capped": "international cap",
    "log_last_price_decayed": "last IPL price (decayed by years since)", "unsold_last": "on a recent register and not sold",
    "called_unsold_last": "called at a recent auction and unsold",
    "mega": "mega auction",
}


def features(h: val.History, player_id: int | None, season: int, date_text: str, *, overseas: bool,
             unsold_last: bool, called_unsold_last: bool = False) -> tuple[np.ndarray, dict]:
    """Feature vector as of the auction date (rows strictly before it), plus readable facts."""
    d = dt.date.fromisoformat(date_text[:10]).toordinal()
    m = h.matches.get(player_id) if player_id is not None else None
    facts = {"ipl_last_season": None, "ipl_matches_2y": 0, "matches_1y": 0, "intl_1y": 0, "league_1y": 0,
             "smat_1y": 0, "bat_sr_1y": None, "bowl_econ_1y": None}
    if m is not None and len(m):
        before = m[m[:, 0] < d]
        ipl = before[before[:, 1] == IPL]
        if len(ipl):
            facts["ipl_last_season"] = dt.date.fromordinal(int(ipl[:, 0].max())).year
        facts["ipl_matches_2y"] = int((ipl[:, 0] >= d - 730).sum())
        y1 = before[before[:, 0] >= d - 365]
        facts["matches_1y"] = len(y1)
        facts["intl_1y"] = int(np.isin(y1[:, 1], INTL).sum())
        facts["league_1y"] = int(np.isin(y1[:, 1], LEAGUES).sum())
        facts["smat_1y"] = int((y1[:, 1] == SMAT).sum())
        runs, balls, bowl_balls, bowl_runs = y1[:, 2].sum(), y1[:, 3].sum(), y1[:, 5].sum(), y1[:, 6].sum()
        if balls >= 60:
            facts["bat_sr_1y"] = round(100.0 * runs / balls, 1)
        if bowl_balls >= 60:
            facts["bowl_econ_1y"] = round(6.0 * bowl_runs / bowl_balls, 2)
    p = h.players.get(player_id, {}) if player_id is not None else {}
    age = (d - p["dob"]) / 365.25 if p.get("dob") else 28.0
    capped = 1.0 if p.get("t20i_first") and p["t20i_first"] < d else 0.0
    past = [(s, a) for s, a in h.prices.get(player_id, []) if s < season] if player_id is not None else []
    last = max(past) if past else None
    decayed = last[1] * 0.75 ** (season - last[0]) if last else 0.0
    years = NEVER_YEARS if facts["ipl_last_season"] is None else min(NEVER_YEARS, season - facts["ipl_last_season"])
    vec = [1.0 if facts["ipl_last_season"] else 0.0, years, math.log1p(facts["ipl_matches_2y"]),
           math.log1p(facts["matches_1y"]), math.log1p(facts["intl_1y"]), math.log1p(facts["league_1y"]),
           math.log1p(facts["smat_1y"]), ((facts["bat_sr_1y"] or 135.0) - 135.0) / 20.0,
           (8.2 - (facts["bowl_econ_1y"] or 8.2)) / 1.0, age, 1.0 if age >= 34 else 0.0, 1.0 if overseas else 0.0,
           capped, math.log1p(decayed), 1.0 if unsold_last else 0.0,
           1.0 if called_unsold_last else 0.0, 1.0 if season in val.MEGA else 0.0]
    facts.update({"years_since_ipl": years, "age": round(age, 1), "last_price_decayed_cr": round(decayed, 2)})
    return np.array(vec, dtype=float), facts


class Logistic:
    """L2-regularised logistic regression on standardised features (numpy, gradient descent)."""

    def __init__(self, l2: float = 1.0):
        self.l2 = l2
        self.mu = self.sd = self.w = None
        self.b = 0.0

    def fit(self, X: np.ndarray, y: np.ndarray, iters: int = 4000, lr: float = 0.1) -> "Logistic":
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = (X - self.mu) / self.sd
        self.w, self.b = np.zeros(X.shape[1]), float(np.log(y.mean() / (1 - y.mean())))
        n = len(y)
        for _ in range(iters):
            p = 1 / (1 + np.exp(-(Z @ self.w + self.b)))
            g = p - y
            self.w -= lr * (Z.T @ g / n + self.l2 * self.w / n)
            self.b -= lr * g.mean()
        return self

    def logit(self, X: np.ndarray) -> np.ndarray:
        return ((X - self.mu) / self.sd) @ self.w + self.b

    def predict(self, X: np.ndarray) -> np.ndarray:
        return 1 / (1 + np.exp(-self.logit(X)))

    def to_json(self) -> dict:
        return {"features": FEATURES, "mu": self.mu.tolist(), "sd": self.sd.tolist(), "w": self.w.tolist(),
                "b": self.b, "l2": self.l2}

    @classmethod
    def from_json(cls, d: dict) -> "Logistic":
        if d["features"] != FEATURES:
            raise ValueError("p_sell_model.json was trained on other features; run scripts/train_p_sell.py")
        m = cls(d["l2"])
        m.mu, m.sd, m.w, m.b = np.array(d["mu"]), np.array(d["sd"]), np.array(d["w"]), float(d["b"])
        return m


def load() -> tuple[Logistic, dict] | None:
    if not MODEL_PATH.exists():
        return None
    d = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    return Logistic.from_json(d["model"]), d["card"]


def drivers(model: Logistic, x: np.ndarray, top: int = 3) -> list[dict]:
    """The features that move this player's p_sell most against an average register player (for the UI)."""
    contrib = ((x - model.mu) / model.sd) * model.w
    order = np.argsort(-np.abs(contrib))[:top]
    return [{"label": LABELS[FEATURES[i]], "effect": "up" if contrib[i] > 0 else "down",
             "logit": round(float(contrib[i]), 2)} for i in order if abs(contrib[i]) >= 0.15]
