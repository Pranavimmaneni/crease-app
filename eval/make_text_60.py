"""Fixed 60-question set for Mode 2 groundedness (PRD v2 4.2), sampled from the 83 labelled retrieval questions.

Source: crease-data phase3/rag/eval/eval_set_full.jsonl (read only; no new questions are written, PRD section 2).
Stratified by doc_type (proportional, at least 2 per type), seed 20261127. Writes eval/text_60.jsonl
(qid, question, doc_type, gold chunk ids).

Usage (repo root): api/.venv/Scripts/python.exe eval/make_text_60.py
"""
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
from app.config import settings  # noqa: E402

SEED, N = 20261127, 60


def main() -> int:
    data = Path(settings().get("CREASE_DATA_DIR") or Path.home() / "Downloads" / "crease-data")
    rows = [json.loads(x) for x in open(data / "phase3" / "rag" / "eval" / "eval_set_full.jsonl", encoding="utf-8")]
    by = defaultdict(list)
    for r in rows:
        by[r["doc_type"]].append(r)
    quota = {k: max(2, round(N * len(v) / len(rows))) for k, v in by.items()}
    while sum(quota.values()) > N:
        quota[max(quota, key=lambda k: quota[k])] -= 1
    while sum(quota.values()) < N:
        k = max(by, key=lambda k: len(by[k]) - quota[k])
        quota[k] += 1
    rng = random.Random(SEED)
    picked = []
    for k in sorted(by):
        picked += rng.sample(sorted(by[k], key=lambda r: r["qid"]), min(quota[k], len(by[k])))
    picked.sort(key=lambda r: r["qid"])
    out = ROOT / "eval" / "text_60.jsonl"
    with open(out, "w", encoding="utf-8") as f:
        for r in picked:
            f.write(json.dumps({"qid": r["qid"], "question": r["question"], "doc_type": r["doc_type"],
                                "gold": r["gold"]}) + "\n")
    print(f"{len(picked)} questions -> {out.relative_to(ROOT)}; by doc_type " +
          ", ".join(f"{k} {sum(1 for r in picked if r['doc_type'] == k)}" for k in sorted(by)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
