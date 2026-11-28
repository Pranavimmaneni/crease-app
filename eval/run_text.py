"""Run the Mode 2 text agent on eval/text_60.jsonl (PRD v2 4.2). Calls the model: this costs money.

Measures, per question and in total:
- status (answered / not_found / refused / unchecked / failed)
- cited_gold: a cited chunk is one of the labelled gold chunks; found_gold: any retrieved chunk is gold
- quote compliance: the code check (text_check) passed on the final answer (target 100%)
- groundedness (with --judge): the router model splits the answer into claims and marks each one supported
  or not by the cited chunk texts (target >= 90%; a 20-answer human audit confirms it)
- latency p50 / p90 (target p90 < 10 s)
Writes eval/results/text_<UTC time>.jsonl and .md: answers, refs and chunk ids only, never chunk text.

Usage (repo root): api/.venv/Scripts/python.exe eval/run_text.py [--limit 10] [--judge]
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from app.agents import text_agent  # noqa: E402
from app.llm import LazyProvider, provider_name  # noqa: E402
from app.llm.base import ModelError  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402

SET = ROOT / "eval" / "text_60.jsonl"
OUT = ROOT / "eval" / "results"

JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["claims"],
    "properties": {"claims": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["claim", "supported"],
        "properties": {"claim": {"type": "string"}, "supported": {"type": "boolean"}}}}},
}
JUDGE_SYSTEM = ("You check a cricket answer against its sources. Split the answer into its factual claims. "
                "For each claim, supported = true only if the cited source texts state it (paraphrase is fine). "
                "Return only the JSON object.")


def judge(provider, answer: str, sources: dict[str, str]) -> tuple[int, int, float]:
    src = "\n\n".join(f"[{k}] {v[:3000]}" for k, v in sources.items())
    data, reply = provider.structured("router", system=[JUDGE_SYSTEM],
                                      user=f"Answer:\n{answer}\n\nSources:\n{src}", schema=JUDGE_SCHEMA)
    claims = data.get("claims") or []
    return sum(1 for c in claims if c.get("supported")), len(claims), reply.cost_usd or 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--qids", default="", help="comma list, for example E001,E042")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--max-usd", type=float, default=None, help="stop before the next question at this cost")
    a = ap.parse_args()
    rows = [json.loads(x) for x in open(SET, encoding="utf-8")]
    if a.qids:
        want = set(a.qids.split(","))
        rows = [r for r in rows if r["qid"] in want]
    if a.limit:
        rows = rows[:a.limit]
    provider = LazyProvider()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    OUT.mkdir(exist_ok=True)
    path = OUT / f"text_{stamp}.jsonl"
    recs, stopped, cost = [], None, 0.0
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            if a.max_usd is not None and cost >= a.max_usd:
                stopped = f"{r['qid']}: cost ${cost:.3f} reached --max-usd {a.max_usd}"
                print(f"STOP at {stopped}", flush=True)
                break
            ctx = ToolContext(allowed=frozenset())
            try:
                ans = text_agent.answer(r["question"], provider, ctx=ctx)
                sup = tot = None
                judge_usd = 0.0
                if a.judge and ans.status == "answered":
                    srcs = {f"{c['n']}": ctx.texts[c["ref"]]["text"] for c in ans.citations}
                    sup, tot, judge_usd = judge(provider, ans.text, srcs)
                cost += (ans.cost_usd or 0.0) + judge_usd
            except ModelError as error:
                stopped = f"{r['qid']}: {error}"
                print(f"STOP at {stopped}", flush=True)
                break
            gold = set(r["gold"])
            rec = {"qid": r["qid"], "doc_type": r["doc_type"], "question": r["question"], "status": ans.status,
                   "answer": ans.text, "citations": ans.citations, "chunk_ids": ans.chunk_ids,
                   "cited_gold": bool(gold & set(ans.chunk_ids)),
                   "found_gold": bool(gold & {t["chunk_id"] for t in ctx.texts.values()}),
                   "quote_ok": ans.status != "unchecked", "problems": ans.problems, "supported": sup, "claims": tot,
                   "models": ans.models, "turns": ans.turns, "ms": ans.ms,
                   "cost_usd": round((ans.cost_usd or 0.0) + judge_usd, 5),
                   "input_tokens": ans.usage.input_tokens, "output_tokens": ans.usage.output_tokens,
                   "cache_read_tokens": ans.usage.cache_read_tokens}
            recs.append(rec)
            f.write(json.dumps(rec, default=str) + "\n")
            print(f"{r['qid']} {ans.status:10s} cited_gold={rec['cited_gold']} {ans.ms / 1000:.1f}s "
                  f"(requests {ans.turns}, ${rec['cost_usd']:.4f}, total ${cost:.3f})", flush=True)
    n = len(recs)
    if not n:
        print("no answers")
        return 1
    ms = sorted(x["ms"] for x in recs)
    answered = [x for x in recs if x["status"] == "answered"]
    judged = [x for x in answered if x["claims"]]
    lines = [f"# Text search run {stamp} ({provider_name()}): {n} questions", "",
             f"- Answered {len(answered)}, not found {sum(x['status'] == 'not_found' for x in recs)}, "
             f"unchecked {sum(x['status'] == 'unchecked' for x in recs)}, failed {sum(x['status'] == 'failed' for x in recs)}",
             f"- Cited a gold chunk: {sum(x['cited_gold'] for x in recs)} of {n}; retrieved one: "
             f"{sum(x['found_gold'] for x in recs)} of {n}",
             f"- Quote compliance (code check): {sum(x['quote_ok'] for x in recs)} of {n}",
             (f"- Groundedness (judge): {sum(x['supported'] for x in judged)} of {sum(x['claims'] for x in judged)} claims"
              if judged else "- Groundedness: not judged (use --judge)"),
             f"- Latency p50 {ms[n // 2] / 1000:.1f} s, p90 {ms[int(n * 0.9)] / 1000:.1f} s",
             f"- Cost: ${cost:.3f} (agent and judge)",
             f"- Stopped early: {stopped}" if stopped else "- Ran all questions"]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
