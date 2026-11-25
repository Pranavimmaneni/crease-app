"""Recall@5 and MRR of the lean index on the 83 labelled retrieval questions (PRD v2 4.2: recall@5 >= 0.90).

Reads crease-data/phase3/rag/eval/eval_set_full.jsonl (read only). Writes eval/rag_lean_results.md
(question ids and chunk ids only, no corpus text).
The headline is mode `hybrid` with the a-priori weights in lean_index.WEIGHTS. Other modes are shown
for comparison; they were not used to pick the weights.

Usage (repo root): api/.venv/Scripts/python.exe api/scripts/eval_lean_index.py
"""
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.rag.lean_index import LeanIndex  # noqa: E402

MODES = ["hybrid", "hybrid_sparse", "bm25", "dense"]
FULL_INDEX = {"hybrid": (0.952, 0.823), "hybrid_sparse": (0.916, 0.769), "bm25": (0.675, 0.549),
              "dense": (0.578, 0.527)}  # phase3/rag/eval/results_full.md (23 Nov)


def main() -> int:
    data = Path(settings().get("CREASE_DATA_DIR") or Path.home() / "Downloads" / "crease-data")
    ev = [json.loads(line) for line in open(data / "phase3" / "rag" / "eval" / "eval_set_full.jsonl", encoding="utf-8")]
    ix = LeanIndex()
    rows, misses, ms = [], [], defaultdict(list)
    ix.search("warm up the model", k=1)
    for mode in MODES:
        for it in ev:
            gold = set(it["gold"])
            t = time.perf_counter()
            hits = ix.search(it["question"], k=10, mode=mode)
            ms[mode].append((time.perf_counter() - t) * 1000)
            rr = next((1.0 / h.rank for h in hits if h.chunk_id in gold), 0.0)
            r5 = any(h.chunk_id in gold for h in hits[:5])
            rows.append((mode, it["qid"], it["doc_type"], r5, rr))
            if mode == "hybrid" and not r5:
                misses.append((it["qid"], it["doc_type"], it["question"],
                               [(h.meta["doc_type"], h.meta.get("rule_no") or h.meta.get("term")) for h in hits[:3]]))
    lines = [f"# Lean index retrieval eval: {len(ev)} questions, k = 5", "",
             f"Index: {ix.manifest['chunks']:,} chunks ({ix.manifest['dense_chunks']:,} with vectors), built "
             f"{ix.manifest['built_at']} from the 23 Nov corpus. Weights (a priori): {ix.manifest['weights']}.", "",
             "| mode | recall@5 | MRR | full index recall@5 | full index MRR | p50 ms | p90 ms |", "|---|---|---|---|---|---|---|"]
    for mode in MODES:
        r = [x for x in rows if x[0] == mode]
        rec, mrr = sum(x[3] for x in r) / len(r), sum(x[4] for x in r) / len(r)
        t = sorted(ms[mode])
        lines.append(f"| {mode} | {rec:.3f} | {mrr:.3f} | {FULL_INDEX[mode][0]:.3f} | {FULL_INDEX[mode][1]:.3f} | "
                     f"{t[len(t) // 2]:.0f} | {t[int(len(t) * 0.9)]:.0f} |")
    lines += ["", "## Hybrid recall@5 by doc_type", "", "| doc_type | n | recall@5 | MRR |", "|---|---|---|---|"]
    by = defaultdict(list)
    for x in rows:
        if x[0] == "hybrid":
            by[x[2]].append(x)
    for dt in sorted(by):
        r = by[dt]
        lines.append(f"| {dt} | {len(r)} | {sum(x[3] for x in r) / len(r):.3f} | {sum(x[4] for x in r) / len(r):.3f} |")
    lines += ["", "## Hybrid misses (recall@5 = 0)", ""]
    lines += [f"- {q} [{dt}] {text} -> top 3 {got}" for q, dt, text, got in misses]
    out = Path(__file__).resolve().parents[2] / "eval" / "rag_lean_results.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
