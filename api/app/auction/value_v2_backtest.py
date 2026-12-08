"""Backtest of value model v2 against v1, and the 2027 pool on v2 (plan v4 X-3).

    python -m app.auction.value_v2_backtest [--out DIR]     (from api/; data machine, no model call)

Split A: train 2023-2025, test 2026. Split B: train 2024-2026, test 2023. The rows are the players on the official
register linked to a master player. v1 is the current code (valuation.py price, sell.py sell chance), trained again
on (1) the same 3 seasons and (2) every season from 2018 except the test season. v1 bands are clamped at the base
price, as pool.py does. Writes value_v2_report.json and state_v2.json (the official 2027 pool with the v2 band and
sell chance) to DIR (default: %LOCALAPPDATA%/crease/auction, outside git). The live pool does not change.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
from pathlib import Path

import numpy as np

from app.auction import official, sell
from app.auction import scouting
from app.auction import valuation as val
from app.auction import value_v2 as v2
from app.data.warehouse import page_warehouse

ALL_SEASONS = range(2018, 2027)
OUT_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / "crease" / "auction"


def load(wh=None) -> dict:
    wh = wh or page_warehouse()
    h = val.load_history(wh)
    sold: dict[int, dict[int, float]] = {}
    for season, pid, price in wh.query("SELECT season, player_id, price_cr_best FROM stg_ipl_auction_sales "
                                       "WHERE player_id IS NOT NULL AND price_cr_best > 0", max_rows=None).rows:
        sold.setdefault(int(season), {})[int(pid)] = float(price)
    dates = {int(s): str(d)[:10] for s, d in wh.query(
        "SELECT season, MIN(auction_date) FROM stg_ipl_auction_sales GROUP BY season", max_rows=None).rows}
    regs = v2.read_registers(seasons=ALL_SEASONS)
    with open(official.LINKED_CSV, encoding="utf-8") as f:
        regs[2027] = [v2.reg_from_row(2027, r) for r in csv.DictReader(f)]
    dates[2027] = val.AUCTION_2027
    ids = {y: {r.player_id for r in rows if r.player_id is not None} for y, rows in regs.items()}
    v2.mark_unsold_last(regs, sold, v2.read_called_unsold(), ids)
    money = v2.read_money()
    return {"h": h, "wh": wh, "sold": sold, "dates": dates, "regs": regs, "money": money, "india": v2.load_india(wh)}


def v2_rows(d: dict, season: int, include_unlinked: bool = False) -> list[dict]:
    ctx = v2.AuctionCtx(season, d["dates"][season], d["money"][season], d["regs"][season], d.get("india"))
    return v2.auction_rows(d["h"], ctx, d["sold"].get(season, {}), include_unlinked=include_unlinked)


def v1_sell_x(d: dict, row: dict) -> np.ndarray:
    r = row["reg"]
    x, _ = sell.features(d["h"], r.player_id, r.season, d["dates"][r.season], overseas=r.overseas,
                         unsold_last=r.unsold_last, called_unsold_last=r.called_unsold_last)
    return x


def v1_price_x(d: dict, row: dict) -> np.ndarray:
    r = row["reg"]
    x, _ = val.features(d["h"], r.player_id, r.season, d["dates"][r.season], overseas=r.overseas)
    return x


def v1_sell_rows(d: dict, seasons) -> tuple[np.ndarray, np.ndarray]:
    X, y = [], []
    for s in seasons:
        for r in d["regs"].get(s, []):
            if r.player_id is None:
                continue
            x, _ = sell.features(d["h"], r.player_id, s, d["dates"][s], overseas=r.overseas,
                                 unsold_last=r.unsold_last, called_unsold_last=r.called_unsold_last)
            X.append(x)
            y.append(1.0 if r.player_id in d["sold"].get(s, {}) else 0.0)
    return np.array(X), np.array(y)


def v1_fit(d: dict, price_rows: list[dict], seasons) -> tuple[sell.Logistic, dict[float, val.QuantileGBM]]:
    X, y = v1_sell_rows(d, seasons)
    sm = sell.Logistic(l2=5.0).fit(X, y)
    tr = [r for r in price_rows if r["season"] in seasons]
    Xp, yp = np.array([r["x"] for r in tr]), np.array([r["y"] for r in tr])
    return sm, {a: val.QuantileGBM(a).fit(Xp, yp) for a in val.ALPHAS}


def v1_bands(models: dict[float, val.QuantileGBM], X: np.ndarray, seasons: np.ndarray, base: np.ndarray) -> np.ndarray:
    purse = np.array([val.PURSE_CR[int(s)] for s in seasons])
    q = np.sort(np.stack([np.exp(models[a].predict(X)) * purse for a in val.ALPHAS], axis=1), axis=1)
    return np.maximum(np.maximum(q, val.MIN_PRICE_CR), base[:, None])


def backtest(d: dict) -> dict:
    rows = {s: v2_rows(d, s) for s in v2.SEASONS}
    price_rows_v1 = val.training_rows(d["h"], d["wh"])
    out = {}
    for name, (train, test) in v2.SPLITS.items():
        tr = [r for s in train for r in rows[s]]
        te = [r for s in test for r in rows[s]]
        y = np.array([1.0 if r["sold"] else 0.0 for r in te])
        Xte = np.array([r["x"] for r in te])
        sold_te = [r for r in te if r["sold"]]
        price = np.array([r["price"] for r in sold_te])
        base = np.array([r["base_cr"] for r in sold_te])
        Xs = np.array([r["x"] for r in sold_te])
        m = v2.fit(tr)
        res = {"train": list(train), "test": list(test), "train_rows": len(tr), "inner_cv": m.choice,
               "train_sold": sum(1 for r in tr if r["sold"]),
               "v2": {"sell": v2.sell_scores(m.p_sell(Xte), y), "price": v2.price_scores(m.bands(Xs, base), price)}}
        X1s = np.array([v1_sell_x(d, r) for r in te])
        X1p = np.array([v1_price_x(d, r) for r in sold_te])
        seasons_s = np.array([r["season"] for r in sold_te])
        wide = [s for s in ALL_SEASONS if s not in test]
        for label, seasons in (("v1_same_window", train), ("v1_wide", wide)):
            sm, pm = v1_fit(d, price_rows_v1, seasons)
            res[label] = {"seasons": f"{min(seasons)}-{max(seasons)}" + (" (no " + str(test[0]) + ")" if label == "v1_wide" else ""),
                          "sell": v2.sell_scores(sm.predict(X1s), y),
                          "price": v2.price_scores(v1_bands(pm, X1p, seasons_s, base), price)}
        # The 2 numbers a reader asks first: does v2 beat v1 on F1 and on price MAE?
        res["v2_better"] = {k: {"f1": res["v2"]["sell"]["f1_at_0_5"] > res[k]["sell"]["f1_at_0_5"],
                                "mae": res["v2"]["price"]["mae_cr"] < res[k]["price"]["mae_cr"]}
                            for k in ("v1_same_window", "v1_wide")}
        out[name] = res
    return out


def pool_2027(d: dict, state_path: Path) -> tuple[dict, list[dict]]:
    """Fit v2 on 2023-2026 and put its band and sell chance on the official 2027 pool (a copy of the state file)."""
    train = [r for s in v2.SEASONS for r in v2_rows(d, s)]
    m = v2.fit(train)
    rows = v2_rows(d, 2027, include_unlinked=True)
    X = np.array([r["x"] for r in rows])
    base = np.array([r["base_cr"] for r in rows])
    p = m.p_sell(X)
    b = m.bands(X, base)
    state = json.loads(state_path.read_text(encoding="utf-8"))
    by_key = {(r["player_id"], r["name"]): i for i, r in enumerate(rows)}
    changed = []
    for pl in state["players"]:
        i = by_key.get((pl.get("player_id"), pl["name"]))
        if i is None:
            continue
        old = {k: pl.get(k) for k in ("p10", "p50", "p90", "p_sell")}
        pl.update({"p10": round(float(b[i, 0]), 2), "p50": round(float(b[i, 1]), 2), "p90": round(float(b[i, 2]), 2),
                   "p_sell": round(float(p[i]), 3), "sell_drivers": m.drivers(rows[i]["x"])})
        changed.append({"name": pl["name"], "base": pl["base_cr"], "old": old,
                        "new": {k: pl[k] for k in ("p10", "p50", "p90", "p_sell")}, "drivers": pl["sell_drivers"],
                        "reasons_down": m.drivers(rows[i]["x"], top=3, effect="down"),
                        "facts": {k: rows[i]["facts"][k] for k in ("ipl_last_season", "ipl_matches_2y", "matches_1y",
                                                                     "w_matches_1y", "prev_max_cr", "alternatives",
                                                                     "age")},
                        "unsold_last": rows[i]["reg"].unsold_last})
    # SMAT scouting rule (scouting.py): a lift on the sell chance of strong uncapped Indian SMAT players
    scouted = scouting.scouts(state["players"], d.get("india") or {}, d["dates"][2027])
    for x in scouted:
        pl = x["player"]
        before = pl["p_sell"]
        pl["p_sell"] = scouting.lift(before)
        pl["scout"] = {**x["smat"], "reason": scouting.reason(x["smat"]), "p_sell_before": before}
    state["value_model"] = {"version": 2, "trained": "registers 2023-2026", "made": dt.date.today().isoformat(),
                            "smat_scouts": len(scouted)}
    card = {"inner_cv": m.choice, "sell_coefficients_per_sd": {f: round(float(w), 3) for f, w in zip(v2.SELL_FEATURES, m.sell_model.w)},
            "train_rows": len(train), "train_sold": sum(1 for r in train if r["sold"]),
            "expected_sold_2027": round(float(p.sum()), 1), "players_2027": len(rows),
            "matched_in_state": len(changed), "smat_scouts": [
                {"name": x["player"]["name"], "p_sell": x["player"]["p_sell"],
                 "p_sell_before": x["player"]["scout"]["p_sell_before"], "reason": x["player"]["scout"]["reason"]}
                for x in scouted]}
    return {"state": state, "card": card}, changed


def table(bt: dict) -> str:
    lines = ["| Split | Model | Sell F1 | Sell AUC | Expected / sold | Price MAE cr | Median AE | Spearman | P10-P90 coverage |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name, res in bt.items():
        for k in ("v2", "v1_same_window", "v1_wide"):
            s, p = res[k]["sell"], res[k]["price"]
            lines.append(f"| {name} (test {res['test'][0]}) | {k} | {s['f1_at_0_5']} | {s['auc']} | "
                         f"{s['expected_sold']} / {s['sold']} | {p['mae_cr']} | {p['median_ae_cr']} | {p['spearman']} | "
                         f"{p['coverage_p10_p90']} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    ap.add_argument("--state", type=Path, default=OUT_DIR / "state_official.json")
    args = ap.parse_args()
    d = load()
    bt = backtest(d)
    pool, changed = pool_2027(d, args.state)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "state_v2.json").write_text(json.dumps(pool["state"]), encoding="utf-8")
    report = {"backtest": bt, "card_2027": pool["card"], "players_2027": changed}
    (args.out / "value_v2_report.json").write_text(json.dumps(report, indent=1, default=float), encoding="utf-8")
    print(table(bt))
    print(json.dumps(pool["card"], indent=1))


if __name__ == "__main__":
    main()
