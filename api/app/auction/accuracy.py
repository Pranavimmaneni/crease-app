"""How good the frozen forecast was (W-52 code; W-57 runs it on the real results on 17 Dec).

Input: the frozen forecast (app/auction/freeze.py) and a results CSV with one row per player on the official list:
    list_sr_no, name, status (sold | unsold | not called), team (code, sold only), price_cr (sold only)
"not called" counts as unsold. Metrics (all from code; the same file and CSV give the same report):
- sold or not: F1 of the "sold" class (forecast sold when the chance is 0.5 or more), precision at K (K = open
  slots: of the K players with the highest chance, the share sold), Brier score of the chance;
- price, for players who were sold: log error |ln(forecast / price)| and crore error |forecast - price|, median
  and mean, overall and by segment (overseas or Indian x capped or uncapped; role);
- buyer, for players who were sold: top-1 and top-3 (the real buyer is the forecast's first, or in its first 3),
  and the mean chance the forecast gave the real buyer (given that he is sold);
- top-10 recall: of the 10 highest real prices, how many are in the forecast's top 10;
- teams: forecast mean spend and buys against the real spend and buys, mean absolute error.
Baselines: B0 (the price model's P50 and p_sell, no engine), base price, last IPL price (else the base price).

    python -m app.auction.accuracy FORECAST.json RESULTS.csv [--out DIR]
    python -m app.auction.accuracy FORECAST.json --dummy OUT.csv [--seed 7]     (a made-up results file for tests)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import random
import statistics
from pathlib import Path

METRICS = ["sold_f1", "sold_precision_at_slots", "sold_brier", "price_log_error", "price_cr_error",
           "price_error_by_segment", "buyer_top1", "buyer_top3", "buyer_probability", "top10_recall",
           "team_spend_error_cr", "team_buys_error"]
BASELINES = {"B0": "the price model's P10/P50/P90 and p_sell, frozen with no engine",
             "base": "the base price",
             "last": "the last IPL price, else the base price"}
STATUSES = {"sold": True, "unsold": False, "not called": False}


class ResultsError(ValueError):
    pass


def read_results(text: str, forecast: dict) -> dict[int, dict]:
    """By list_sr_no: {"sold": bool, "team": str | None, "price": float | None}. Every list row must be there once."""
    teams = {t["team"] for t in forecast["teams"]}
    want = {p["list_sr_no"] for p in forecast["players"]}
    out: dict[int, dict] = {}
    for n, r in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        try:
            sr = int(r["list_sr_no"])
        except (KeyError, ValueError):
            raise ResultsError(f"Row {n}: list_sr_no must be a number.") from None
        status = r.get("status", "").lower()
        if status not in STATUSES:
            raise ResultsError(f"Row {n}: status must be sold, unsold or not called.")
        if sr in out:
            raise ResultsError(f"Row {n}: list_sr_no {sr} is in the file twice.")
        sold = STATUSES[status]
        team, price = (r.get("team") or "").upper() or None, None
        if sold:
            if team not in teams:
                raise ResultsError(f"Row {n}: a sold player needs a team code ({', '.join(sorted(teams))}).")
            try:
                price = float(r["price_cr"])
            except (KeyError, ValueError):
                raise ResultsError(f"Row {n}: a sold player needs price_cr.") from None
            if not 0.1 <= price <= 50:
                raise ResultsError(f"Row {n}: price_cr must be from 0.1 to 50.")
        out[sr] = {"sold": sold, "team": team if sold else None, "price": price}
    missing, extra = want - set(out), set(out) - want
    if missing or extra:
        raise ResultsError(f"The results do not match the frozen list: {len(missing)} missing, {len(extra)} extra.")
    return out


def _stats(xs: list[float]) -> dict:
    return {"n": len(xs), "median": round(statistics.median(xs), 3) if xs else None,
            "mean": round(statistics.fmean(xs), 3) if xs else None}


def _sold_metrics(chance: list[float], truth: list[bool], k: int) -> dict:
    pred = [c >= 0.5 for c in chance]
    tp = sum(p and t for p, t in zip(pred, truth))
    fp = sum(p and not t for p, t in zip(pred, truth))
    fn = sum(t and not p for p, t in zip(pred, truth))
    f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None
    order = sorted(range(len(chance)), key=lambda i: -chance[i])[:k]
    return {"f1": None if f1 is None else round(f1, 3),
            "precision_at_slots": round(sum(truth[i] for i in order) / len(order), 3) if order else None,
            "brier": round(statistics.fmean((c - t) ** 2 for c, t in zip(chance, truth)), 4)}


def _segment(p: dict) -> str:
    return f"{'overseas' if p['overseas'] else 'Indian'} {'capped' if p.get('capped') else 'uncapped'}"


def _price_forecasts(p: dict) -> dict[str, float]:
    e, b0 = p["engine"], p["b0"]
    return {"engine": e["price_p50"] if e["price_p50"] is not None else b0["p50"], "B0": b0["p50"],
            "base": p["base_cr"], "last": p.get("last_price_cr") or p["base_cr"]}


def evaluate(forecast: dict, results: dict[int, dict]) -> dict:
    players = forecast["players"]
    truth = [results[p["list_sr_no"]]["sold"] for p in players]
    k = forecast["slots"]
    sold_class = {"engine": _sold_metrics([p["engine"]["p_sold"] for p in players], truth, k),
                  "B0": _sold_metrics([p["b0"]["p_sell"] or 0.0 for p in players], truth, k)}
    sold = [(p, results[p["list_sr_no"]]) for p in players if results[p["list_sr_no"]]["sold"]]
    names = ("engine", "B0", "base", "last")
    log_err = {n: [] for n in names}
    cr_err = {n: [] for n in names}
    seg: dict[str, dict[str, list[float]]] = {}
    for p, r in sold:
        for n, f in _price_forecasts(p).items():
            log_err[n].append(abs(math.log(f / r["price"])))
            cr_err[n].append(abs(f - r["price"]))
            for s in (_segment(p), f"role: {p['role']}"):
                seg.setdefault(s, {m: [] for m in names})[n].append(abs(math.log(f / r["price"])))
    top1 = top3 = 0
    chance = []
    for p, r in sold:
        buyers = sorted(p["engine"]["buyers"].items(), key=lambda x: -x[1])
        first = [t for t, _ in buyers]
        top1 += bool(first) and first[0] == r["team"]
        top3 += r["team"] in first[:3]
        ps = p["engine"]["p_sold"]
        chance.append(p["engine"]["buyers"].get(r["team"], 0.0) / ps if ps else 0.0)
    real_top = sorted(sold, key=lambda x: -x[1]["price"])[:10]
    real_ids = {p["id"] for p, _ in real_top}

    def top10(score) -> float | None:
        ranked = sorted(players, key=lambda p: -score(p))[:10]
        return round(len(real_ids & {p["id"] for p in ranked}) / len(real_ids), 3) if real_ids else None

    teams = []
    for t in forecast["teams"]:
        spend = sum(r["price"] for _, r in sold if r["team"] == t["team"])
        buys = sum(1 for _, r in sold if r["team"] == t["team"])
        teams.append({"team": t["team"], "spend_forecast_cr": t["spend_cr_mean"], "spend_real_cr": round(spend, 2),
                      "buys_forecast": t["bought_mean"], "buys_real": buys})
    n_sold = len(sold)
    return {
        "players": len(players), "sold_real": n_sold, "slots": k,
        "sold_class": sold_class,
        "price_log_error": {n: _stats(v) for n, v in log_err.items()},
        "price_cr_error": {n: _stats(v) for n, v in cr_err.items()},
        "price_log_error_by_segment": {s: {n: _stats(v) for n, v in m.items()} for s, m in sorted(seg.items())},
        "buyer": {"top1": round(top1 / n_sold, 3) if n_sold else None, "top3": round(top3 / n_sold, 3) if n_sold else None,
                  "probability_mean": round(statistics.fmean(chance), 3) if chance else None},
        "top10_recall": {"engine": top10(lambda p: (p["engine"]["price_p50"] or 0) if p["engine"]["p_sold"] >= 0.5 else 0),
                         "B0": top10(lambda p: p["b0"]["p50"])},
        "teams": teams,
        "team_spend_error_cr": round(statistics.fmean(abs(t["spend_forecast_cr"] - t["spend_real_cr"]) for t in teams), 2),
        "team_buys_error": round(statistics.fmean(abs(t["buys_forecast"] - t["buys_real"]) for t in teams), 2),
    }


def report_md(rep: dict, title: str) -> str:
    sc, le, ce = rep["sold_class"], rep["price_log_error"], rep["price_cr_error"]
    lines = [f"# {title}", "",
             f"{rep['players']} players on the list, {rep['sold_real']} sold, {rep['slots']} open slots. "
             "'Not called' counts as unsold. Lower error is better.", "",
             "## Sold or not", "", "| Forecast | F1 (sold) | Precision at slots | Brier |", "|---|---|---|---|"]
    lines += [f"| {n} | {m['f1']} | {m['precision_at_slots']} | {m['brier']} |" for n, m in sc.items()]
    lines += ["", "## Price of the players who were sold", "",
              "| Forecast | Log error median | Log error mean | Crore error median | Crore error mean |", "|---|---|---|---|---|"]
    lines += [f"| {n} | {le[n]['median']} | {le[n]['mean']} | {ce[n]['median']} | {ce[n]['mean']} |" for n in le]
    lines += ["", "Log error median by segment:", "", "| Segment | n | engine | B0 | base | last |", "|---|---|---|---|---|---|"]
    lines += [f"| {s} | {m['engine']['n']} | {m['engine']['median']} | {m['B0']['median']} | {m['base']['median']} | "
              f"{m['last']['median']} |" for s, m in rep["price_log_error_by_segment"].items()]
    b = rep["buyer"]
    lines += ["", "## Buyer", "", f"Top-1 {b['top1']}, top-3 {b['top3']}, mean chance given to the real buyer "
              f"{b['probability_mean']}.", "", "## Top 10 prices", "",
              f"Recall of the real top 10: engine {rep['top10_recall']['engine']}, B0 {rep['top10_recall']['B0']}.",
              "", "## Teams", "", "| Team | Spend forecast | Spend real | Buys forecast | Buys real |", "|---|---|---|---|---|"]
    lines += [f"| {t['team']} | {t['spend_forecast_cr']} | {t['spend_real_cr']} | {t['buys_forecast']} | {t['buys_real']} |"
              for t in rep["teams"]]
    lines += ["", f"Mean absolute error: spend {rep['team_spend_error_cr']} cr, buys {rep['team_buys_error']}."]
    return "\n".join(lines) + "\n"


def dummy_results(forecast: dict, seed: int = 7) -> str:
    """A made-up results CSV drawn from the forecast itself (for tests and the W-52 check; never real data)."""
    rng = random.Random(seed)
    slots = {t["team"]: t["slots"] for t in forecast["teams"]}
    rows = ["list_sr_no,name,status,team,price_cr"]
    for p in sorted(forecast["players"], key=lambda p: p["list_sr_no"]):
        e = p["engine"]
        open_teams = [t for t, n in e["buyers"].items() if slots.get(t, 0) > 0]
        if open_teams and rng.random() < e["p_sold"]:
            team = max(open_teams, key=lambda t: e["buyers"][t] * rng.random())
            slots[team] -= 1
            price = max(p["base_cr"], round((e["price_p50"] or p["b0"]["p50"]) * math.exp(rng.gauss(0, 0.4)), 2))
            rows.append(f"{p['list_sr_no']},\"{p['name']}\",sold,{team},{min(price, 50.0)}")
        else:
            rows.append(f"{p['list_sr_no']},\"{p['name']}\",{rng.choice(['unsold', 'not called'])},,")
    return "\n".join(rows) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("forecast", type=Path)
    ap.add_argument("results", type=Path, nargs="?")
    ap.add_argument("--dummy", type=Path, help="write a made-up results CSV here instead")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, help="folder for report .md and .json (default: next to the results)")
    a = ap.parse_args()
    forecast = json.loads(a.forecast.read_text(encoding="utf-8"))
    if a.dummy:
        a.dummy.write_text(dummy_results(forecast, a.seed), encoding="utf-8")
        print(f"Made-up results (not real): {a.dummy}")
        return
    if a.results is None:
        raise SystemExit("Give the results CSV, or --dummy OUT.csv.")
    rep = evaluate(forecast, read_results(a.results.read_text(encoding="utf-8-sig"), forecast))
    out = a.out or a.results.parent
    out.mkdir(parents=True, exist_ok=True)
    stem = f"accuracy_{a.results.stem}"
    (out / f"{stem}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    (out / f"{stem}.md").write_text(report_md(rep, f"Forecast accuracy: {a.results.name}"), encoding="utf-8")
    print(f"Report: {out / (stem + '.md')}")


if __name__ == "__main__":
    main()
