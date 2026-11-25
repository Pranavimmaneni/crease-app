"""Fixed 300-row benchmark sample for Ask (PRD v2 4.1: score >= 80%; course target 85% on 9 Dec).

Source: crease-data phase2/out/scouts/knowledge/validation_benchmarks.csv, rows with master_agrees = 'yes'
(1,775 rows where the warehouse value equals the published value). Read only.
Stratified by (metric, competition) with proportional allocation (largest remainder) and at least one row
per stratum. Seed 20261126. The expected value for scoring is master_value (what the data gives); the
published value is kept as published_value.

Usage (repo root): api/.venv/Scripts/python.exe eval/make_bench_300.py
"""
import csv
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
from app.config import settings  # noqa: E402

SEED = 20261126
N = 300
OUT = ROOT / "eval" / "bench_300.csv"
COLS = ["bench_id", "question", "competition", "season_label", "master_season_key", "metric", "entity",
        "master_value", "published_value", "scope_note", "source"]


def main() -> int:
    data = Path(settings().get("CREASE_DATA_DIR") or Path.home() / "Downloads" / "crease-data")
    src = data / "phase2" / "out" / "scouts" / "knowledge" / "validation_benchmarks.csv"
    rows = [r for r in csv.DictReader(open(src, encoding="utf-8")) if r["master_agrees"] == "yes"]
    strata = defaultdict(list)
    for r in rows:
        strata[(r["metric"], r["competition"])].append(r)
    keys = sorted(strata)
    total = len(rows)
    quota = {k: max(1, int(N * len(strata[k]) / total)) for k in keys}
    rest = N - sum(quota.values())
    by_remainder = sorted(keys, key=lambda k: -((N * len(strata[k]) / total) % 1))
    i = 0
    while rest > 0:
        k = by_remainder[i % len(by_remainder)]
        if quota[k] < len(strata[k]):
            quota[k] += 1
            rest -= 1
        i += 1
    while rest < 0:  # minimum-1 strata pushed the sum over N: take from the largest
        k = max(keys, key=lambda x: quota[x])
        quota[k] -= 1
        rest += 1
    rng = random.Random(SEED)
    picked = []
    for k in keys:
        pool = sorted(strata[k], key=lambda r: r["benchmark_id"])
        picked += rng.sample(pool, min(quota[k], len(pool)))
    picked.sort(key=lambda r: r["benchmark_id"])
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in picked:
            w.writerow({"bench_id": r["benchmark_id"], "question": r["question"], "competition": r["competition"],
                        "season_label": r["season_label"], "master_season_key": r["master_season_key"],
                        "metric": r["metric"], "entity": r["entity"], "master_value": r["master_value"],
                        "published_value": r["expected_value"], "scope_note": r["scope_note"], "source": r["source"]})
    print(f"{len(picked)} rows from {total} agreeing rows, {len(keys)} strata -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
