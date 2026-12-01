"""Train the sell-probability model (app/auction/sell.py) and write app/auction/p_sell_model.json.

    python scripts/train_p_sell.py [path/to/official_auction_lists.csv]   (from api/)

Data: the official IPL auction registers 2018-2026 (crease-data scouts; not in the warehouse, so this runs on the
data machine) and stg_ipl_auction_sales (label: sold that year). Only coefficients and test scores go into the
JSON file; no data rows. Train 2018-2024, test 2025-2026, then refit on 2018-2026 for the 2027 pool.
"""
import csv
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auction import sell, valuation as val  # noqa: E402
from app.config import settings  # noqa: E402
from app.data.warehouse import page_warehouse  # noqa: E402

DEFAULT_CSV = r"C:\Users\ipran\Downloads\crease-data\phase2\out\scouts\official_sites\official_auction_lists.csv"
SEASONS = range(2018, 2027)
TEST = (2025, 2026)


def register_rows(path: str) -> dict[int, dict[int, dict]]:
    out: dict[int, dict[int, dict]] = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not r["player_id"]:
                continue  # not matched to a master player: no history to compute features from
            y, pid = int(r["year"]), int(float(r["player_id"]))
            out.setdefault(y, {}).setdefault(pid, {"country": r["country"]})
    return out


def called_unsold(path: str) -> dict[int, set[int]]:
    """Players called at an auction and unsold (reported lists, 2022-2026), from ipl_unsold_by_year.csv."""
    out: dict[int, set[int]] = {}
    f = Path(path).parents[1] / "auction_ipl" / "ipl_unsold_by_year.csv"
    with open(f, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["player_id"] and r["called_unsold"] == "True":
                out.setdefault(int(r["season"]), set()).add(int(float(r["player_id"])))
    return out


def build(path: str):
    wh = page_warehouse()
    h = val.load_history(wh)
    reg = register_rows(path)
    called = called_unsold(path)
    sold: dict[int, set[int]] = {}
    dates: dict[int, str] = {}
    for season, pid, d in wh.query("SELECT season, player_id, auction_date FROM stg_ipl_auction_sales "
                                   "WHERE player_id IS NOT NULL", max_rows=None).rows:
        sold.setdefault(int(season), set()).add(int(pid))
    for season, d in wh.query("SELECT season, MIN(auction_date) FROM stg_ipl_auction_sales GROUP BY season",
                              max_rows=None).rows:
        dates[int(season)] = str(d)[:10]
    rows = []
    for y in SEASONS:
        for pid, r in reg.get(y, {}).items():
            seen = [yy for yy in range(y - 3, y) if pid in reg.get(yy, {})]
            unsold_last = bool(seen) and not any(pid in sold.get(yy, set()) for yy in range(max(seen), y))
            called_last = bool(seen) and pid in called.get(max(seen), set()) and unsold_last
            x, _ = sell.features(h, pid, y, dates[y], overseas=(r["country"] or "India") != "India",
                                 unsold_last=unsold_last, called_unsold_last=called_last)
            rows.append({"season": y, "x": x, "y": 1.0 if pid in sold.get(y, set()) else 0.0,
                         "played_last": x[sell.FEATURES.index("years_since_ipl")] <= 1})
    return rows


def auc(p: np.ndarray, y: np.ndarray) -> float:
    r = np.argsort(np.argsort(p)) + 1
    n1, n0 = y.sum(), len(y) - y.sum()
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def f1(pred: np.ndarray, y: np.ndarray) -> float:
    tp = float((pred & (y == 1)).sum())
    return round(2 * tp / max(1.0, pred.sum() + y.sum()), 3)


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else settings().get("AUCTION_REGISTERS_CSV") or DEFAULT_CSV
    rows = build(path)
    tr = [r for r in rows if r["season"] not in TEST]
    te = [r for r in rows if r["season"] in TEST]
    X, y = np.array([r["x"] for r in tr]), np.array([r["y"] for r in tr])
    Xt, yt = np.array([r["x"] for r in te]), np.array([r["y"] for r in te])
    m = sell.Logistic(l2=5.0).fit(X, y)
    pt = m.predict(Xt)
    base = np.array([r["played_last"] for r in te])
    by_year = {}
    for s in TEST:
        k = np.array([r["season"] == s for r in te])
        by_year[str(s)] = {"register": int(k.sum()), "sold": int(yt[k].sum()), "expected_sold": round(float(pt[k].sum()), 1)}
    card = {
        "model": "logistic regression (numpy), L2 = 5, standardised features",
        "label": "sold at that year's auction (stg_ipl_auction_sales)",
        "rows": "players on the official registers 2018-2026 matched to a master player",
        "train": f"{len(tr)} register rows, 2018-2024", "test": f"{len(te)} register rows, 2025-2026",
        "features": sell.FEATURES,
        "test_auc": round(auc(pt, yt), 3),
        "test_log_loss": round(float(-np.mean(yt * np.log(pt + 1e-9) + (1 - yt) * np.log(1 - pt + 1e-9))), 3),
        "test_f1_at_0_5": f1(pt >= 0.5, yt),
        "baseline_played_ipl_last_season": {"f1": f1(base, yt), "auc": round(auc(base.astype(float), yt), 3)},
        "test_by_year": by_year,
        "limits": ["register players not matched to a master player are left out (mostly uncapped, mostly unsold)",
                   "registers for 2014-2017 are missing, so 'unsold at a recent auction' is partial for 2018",
                   "SMAT data ends Dec 2024, so form for uncapped Indian players is old"],
    }
    final = sell.Logistic(l2=5.0).fit(np.vstack([X, Xt]), np.concatenate([y, yt]))
    card["coefficients_per_sd"] = {f: round(float(w), 3) for f, w in zip(sell.FEATURES, final.w)}
    sell.MODEL_PATH.write_text(json.dumps({"model": final.to_json(), "card": card}, indent=1), encoding="utf-8")
    print(json.dumps(card, indent=1))


if __name__ == "__main__":
    main()
