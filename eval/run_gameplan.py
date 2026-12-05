"""Live game plan eval (PRD v2 4.4; fix plan of 1 Dec). Calls the model: this costs money. Ask Pranav first.

Since 5 Dec 2026 the model writes the whole plan (api/app/gameplan/agent.py). For 10 IPL matches from 2025-2026
(the same spread as the leakage test), it makes the plan for team 1 against team 2 at the match ground, with data
from before the match date only, and records per plan:
- status (ok = the model's plan passed the check; else the user would get the rules plan)
- items kept and dropped, items filled from the rules plan, submits, cost, time
Targets: 9 of 10 plans ok, p90 time under 60 s. People then score the plans by hand (4 of 5, 10 plans, 2 people).
Writes eval/results/gameplan_<UTC time>.jsonl and .md: the plans (model text and evidence IDs), no data rows;
and _review.csv: one row per plan item, for people to score.

Usage (repo root): api/.venv/Scripts/python.exe eval/run_gameplan.py [--limit 10] [--max-usd 5] [--analyst]
--analyst: the model first asks its own questions through Ask (switch agent_gameplan_analyst; 240 s, 12 questions).
"""
import argparse
import csv
import datetime
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from app import llm  # noqa: E402
from app.data.warehouse import ask_warehouse  # noqa: E402
from app.gameplan.agent import ANALYST_DEADLINE_S, MODEL_DEADLINE_S, make_plan  # noqa: E402
from app.llm import LazyProvider, provider_name  # noqa: E402

OUT = ROOT / "eval" / "results"


def matches(n: int) -> list[tuple]:
    """10 IPL matches from 2025-2026 with ball data, spread over the two seasons (as in test_gameplan.py)."""
    rows = ask_warehouse().query("""
SELECT m.match_id, m.match_date, m.team1_id, m.team2_id, m.venue_id, t1.name, t2.name, v.name
FROM matches m JOIN teams t1 ON t1.team_id = m.team1_id JOIN teams t2 ON t2.team_id = m.team2_id
JOIN core_venue v ON v.venue_id = m.venue_id
WHERE m.competition_id = 2 AND m.season_key IN ('2025', '2026') AND m.result IS DISTINCT FROM 'no result'
  AND EXISTS (SELECT 1 FROM core_ball b WHERE b.match_id = m.match_id)
ORDER BY m.match_id""").rows
    return rows[::max(1, len(rows) // 10)][:10][:n]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--max-usd", type=float, default=5.0, help="stop before the next plan at this cost")
    ap.add_argument("--analyst", action="store_true", help="analyst mode: the model asks its own questions")
    a = ap.parse_args()
    if not llm.configured():
        print("No model key is set: this eval needs a real model.")
        return 2
    OUT.mkdir(exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rows, cost, stopped = [], 0.0, None
    provider = LazyProvider()
    for match_id, date, t1, t2, venue, n1, n2, vname in matches(a.limit):
        if cost >= a.max_usd:
            stopped = f"cost ${cost:.3f} reached --max-usd {a.max_usd}"
            break
        r = make_plan(t2, venue, str(date)[:10], provider, own_team_id=t1,
                      labels={"opponent": n2, "venue": vname, "own_team": n1}, analyst_mode=a.analyst,
                      deadline_s=ANALYST_DEADLINE_S if a.analyst else MODEL_DEADLINE_S)
        cost += r.cost_usd
        plan = r.plan or {}
        row = {"match_id": match_id, "date": str(date)[:10], "own_team": n1, "opponent": n2, "venue": vname,
               "status": r.status, "error_kind": r.error_kind, "kept": len(r.accepted), "dropped": len(r.rejected),
               "filled_from_rules": plan.get("filled_from_rules", []), "submits": r.submits, "turns": r.turns,
               "models": r.models, "questions": r.questions,
               "fix_problems": [p for c in r.tool_calls if c.get("problems") for p in c["problems"]][:30], "cost_usd": round(r.cost_usd, 4), "ms": r.ms, "problems": r.problems[:20],
               "summary": (plan.get("summary") or {}).get("text") if r.status == "ok" else None,
               "items": [{"type": it["type"], "text": it["text"], "source": it["text_source"],
                          "evidence": [e["cell_id"] for e in it["evidence"]]} for it in plan.get("items", [])]}
        rows.append(row)
        print(f"{match_id} {row['date']} {n1} v {n2}: {r.status} kept {row['kept']} dropped {row['dropped']} "
              f"${r.cost_usd:.3f} {r.ms / 1000:.1f} s", flush=True)
    ok = sum(r["status"] == "ok" for r in rows)
    times = sorted(r["ms"] / 1000 for r in rows)
    p90 = times[min(len(times) - 1, int(0.9 * len(times)))] if times else 0.0
    with open(OUT / f"gameplan_{stamp}.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(OUT / f"gameplan_{stamp}_review.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["match", "date", "own_team", "opponent", "venue", "status", "item_type", "source", "text",
                    "evidence", "correct_1to5", "useful_1to5", "specific_1to5", "reviewer", "notes"])
        for r in rows:
            for it in r["items"] or [{"type": "(no plan)", "source": "", "text": "", "evidence": []}]:
                w.writerow([r["match_id"], r["date"], r["own_team"], r["opponent"], r["venue"], r["status"],
                            it["type"], it["source"], it["text"], " ".join(it["evidence"]), "", "", "", "", ""])
    lines = [f"# Game plan eval {stamp} ({provider_name()}{', analyst mode' if a.analyst else ''})", "",
             f"- Plans ok: {ok} of {len(rows)} (target 9 of 10)",
             f"- Time p50 {statistics.median(times) if times else 0:.1f} s, p90 {p90:.1f} s (target p90 under 60 s)",
             f"- Cost: ${cost:.3f} (${cost / max(1, len(rows)):.3f} a plan)",
             f"- Items dropped by the check: {sum(r['dropped'] for r in rows)}; plans with a fix submit: "
             f"{sum(r['submits'] > 1 for r in rows)}; items filled from rules: "
             f"{sum(len(r['filled_from_rules']) for r in rows)}"]
    if stopped:
        lines.append(f"- Stopped early: {stopped}")
    fixes = [x for r in rows for x in r["fix_problems"]]
    if fixes:
        lines += ["", "Problems the fix turn was asked to fix:"] + [f"- {x}" for x in fixes[:40]]
    lines += ["", "| Match | Status | Kept | Dropped | Submits | Cost | Time |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {r['date']} {r['own_team']} v {r['opponent']} | {r['status']} | {r['kept']} | {r['dropped']} | "
              f"{r['submits']} | ${r['cost_usd']:.3f} | {r['ms'] / 1000:.1f} s |" for r in rows]
    (OUT / f"gameplan_{stamp}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:7]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
