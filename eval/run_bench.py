"""Run the Ask v1 stats agent on eval/bench_300.csv and score it (PRD v2 4.1: >= 80%; 85% by 9 Dec).

Calls the model (MODEL_PROVIDER): this costs money. No app database is used.
Score: a numeric master_value must be in the answer (rounding allowed); a name (champion, runner-up)
must appear in the answer (case and punctuation ignored). Only 'answered' answers can pass.
--resume FILE skips the bench_ids already in FILE and appends to it, so a run that a quota stopped
can go on later.

Usage (repo root): api/.venv/Scripts/python.exe eval/run_bench.py [--limit 50] [--resume eval/results/bench_....jsonl]
"""
import argparse
import csv
import datetime
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "eval"))

from app.agents import answer_check, stats_agent  # noqa: E402
from app.llm import get_provider, provider_name  # noqa: E402
from app.llm.base import ModelError  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402
from run_gate import in_answer, template_answer  # noqa: E402

BENCH = ROOT / "eval" / "bench_300.csv"
OUT = ROOT / "eval" / "results"


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


# Rows whose expected value does not answer the question as asked (found 25 Nov). They are not scored.
KNOWN_BAD = {
    "B1435": "Wikipedia's table lists D'Arcy Short (483) first, but the warehouse's top scorer in T20 Blast 2019 is "
             "Babar Azam (578); the benchmark compared only D'Arcy Short's own runs.",
}


# T20 Blast brand names missing from ref_aliases (data gap reported 25 Nov). Scoring only.
BLAST_BRANDS = {"notts outlaws": "nottinghamshire", "birmingham bears": "warwickshire",
                "lancashire lightning": "lancashire", "yorkshire vikings": "yorkshire", "essex eagles": "essex",
                "hampshire hawks": "hampshire", "sussex sharks": "sussex", "kent spitfires": "kent",
                "worcestershire rapids": "worcestershire", "derbyshire falcons": "derbyshire",
                "leicestershire foxes": "leicestershire", "northamptonshire steelbacks": "northamptonshire",
                "durham jets": "durham", "somerset sabres": "somerset", "glamorgan dragons": "glamorgan",
                "middlesex panthers": "middlesex", "gloucestershire gladiators": "gloucestershire"}


def team_names(value: str) -> set[str]:
    """The value plus every alias of the team(s) it names (Notts Outlaws = Nottinghamshire)."""
    from app.data.warehouse import ask_warehouse

    wh = ask_warehouse()
    ids = [r[0] for r in wh.query("SELECT DISTINCT entity_id FROM ref_aliases WHERE entity_type = 'team' "
                                  "AND alias_norm = :a", {"a": norm(value)}).rows]
    names = {norm(value)}
    if norm(value) in BLAST_BRANDS:
        names.add(BLAST_BRANDS[norm(value)])
        ids += [r[0] for r in wh.query("SELECT DISTINCT entity_id FROM ref_aliases WHERE entity_type = 'team' "
                                       "AND alias_norm = :a", {"a": BLAST_BRANDS[norm(value)]}).rows]
    for i in ids:
        names |= {norm(r[0]) for r in wh.query("SELECT alias_norm FROM ref_aliases WHERE entity_type = 'team' "
                                                "AND entity_id = :i", {"i": i}).rows}
        names |= {norm(r[0]) for r in wh.query("SELECT name FROM teams WHERE team_id = :i", {"i": i}).rows}
    return {n for n in names if len(n) > 3}


def score(row: dict, status: str, text: str) -> tuple[bool, str]:
    if row.get("bench_id") in KNOWN_BAD:
        return False, "not scored: " + KNOWN_BAD[row["bench_id"]]
    if status != "answered":
        return False, f"status {status}"
    value = row["master_value"].strip()
    nums = answer_check.numbers_in_text(value)
    if nums and len(nums) == 1 and nums[0][2] == value:
        ok = in_answer((nums[0][0], nums[0][1]), text)
        return ok, "ok" if ok else f"{value} not in answer"
    t = f" {norm(text)} "
    ok = any(f" {n} " in t for n in team_names(value))
    return ok, "ok" if ok else f"'{value}' not in answer"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", default="")
    ap.add_argument("--agent-only", action="store_true", help="skip templates (score the agent alone)")
    a = ap.parse_args()
    rows = list(csv.DictReader(open(BENCH, encoding="utf-8")))
    OUT.mkdir(exist_ok=True)
    if a.resume:
        path = Path(a.resume)
        done = {json.loads(line)["bench_id"] for line in open(path, encoding="utf-8")}
    else:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path, done = OUT / f"bench_{stamp}.jsonl", set()
    todo = [r for r in rows if r["bench_id"] not in done]
    if a.limit:
        todo = todo[:a.limit]
    from app.llm import LazyProvider

    provider = LazyProvider()  # no model call until a question needs the agent
    with open(path, "a", encoding="utf-8") as f:
        for row in todo:
            try:
                ans = (None if a.agent_only else template_answer(row["question"])) or                     stats_agent.answer(row["question"], provider, ctx=ToolContext())
            except ModelError as error:
                print(f"STOP at {row['bench_id']}: {error}", flush=True)
                break
            text = " ".join(x for x in (ans.text, ans.coverage_note or "") if x)
            ok, why = score(row, ans.status, text)
            rec = {"bench_id": row["bench_id"], "metric": row["metric"], "competition": row["competition"],
                   "question": row["question"], "expected": row["master_value"], "status": ans.status,
                   "answer": ans.text, "sql": ans.sql, "problems": ans.problems, "pass": ok, "why": why,
                   "route": "template" if ans.loop_status == "template" else "agent", "models": ans.models, "turns": ans.turns, "ms": ans.ms, "cost_usd": round(ans.cost_usd, 5)}
            f.write(json.dumps(rec, default=str) + "\n")
            f.flush()
            print(f"{row['bench_id']} {'PASS' if ok else 'FAIL'}  {why}", flush=True)
    recs = [json.loads(line) for line in open(path, encoding="utf-8")]
    recs = [r for r in recs if r["bench_id"] not in KNOWN_BAD]  # not scored (see KNOWN_BAD)
    n, passed = len(recs), sum(r["pass"] for r in recs)
    by = {}
    for r in recs:
        by.setdefault(r["metric"], []).append(r["pass"])
    lines = [f"# Ask benchmark ({provider_name()}): {passed} of {n} = {100 * passed / max(n, 1):.1f}% "
             f"({len(rows) - len(KNOWN_BAD) - n} not run yet; {len(KNOWN_BAD)} not scored)", "", "| metric | n | pass % |", "|---|---|---|"]
    lines += [f"| {m} | {len(v)} | {100 * sum(v) / len(v):.0f} |" for m, v in sorted(by.items())]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(lines[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
