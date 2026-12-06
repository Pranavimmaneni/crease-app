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
--player: W-29, the 4 player plans in PLAYER_CASES (pack by SQL, section 6 by 1 model call, checked by code).
  Pass = section 6 ok; also p90 time under 60 s and no date on or after as_of anywhere in the pack.
Results go to <data>/eval_results/ (Downloads/crease-data), with the full pack, the model's raw submit and the
check results, so every output is kept.
"""
import argparse
import csv
import datetime
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from app import llm  # noqa: E402
from app.data.warehouse import ask_warehouse  # noqa: E402
from app.gameplan.agent import ANALYST_DEADLINE_S, MODEL_DEADLINE_S, make_plan  # noqa: E402
from app.llm import LazyProvider, provider_name  # noqa: E402

# Results go to the data folder (outside git and outside the worktree, so a removed worktree keeps them).
DATA_OUT = Path.home() / "Downloads" / "crease-data" / "eval_results"
OUT = DATA_OUT if DATA_OUT.parent.is_dir() else ROOT / "eval" / "results"

# W-29 player plans: (player_id, opponent team_id, venue_id, as_of, label). Ids from the warehouse (v3).
PLAYER_CASES = [
    (1566, 168, 77, "2026-12-22", "Suryavanshi v Sri Lanka, Rajkot (the demo fixture)"),
    (1566, 32, 70, "2026-05-24", "Suryavanshi v Mumbai Indians, Wankhede (past IPL, match 5644)"),
    (1566, 161, 131, "2026-10-24", "Suryavanshi v New Zealand, Hagley Oval (past T20I, match 5765)"),
    (4196, 27, 44, "2026-05-31", "Kohli v Gujarat Titans, Ahmedabad (past IPL, match 5649)"),
]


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
    ap.add_argument("--player", action="store_true", help="W-29: the player plans in PLAYER_CASES")
    a = ap.parse_args()
    if not llm.configured():
        print("No model key is set: this eval needs a real model.")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    if a.player:
        return player_main(a)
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


_ISO = re.compile(r"\b(19|20)\d\d-\d\d-\d\d\b")
_PLAIN_DATE_KEYS = {"as_of", "date", "before", "before_date", "to_before"}  # the cut-off itself, not data


def date_leaks(obj, as_of: str, path: str = "") -> list[str]:
    """Every ISO date on or after as_of in the pack, except the fields that only state the cut-off."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _PLAIN_DATE_KEYS and isinstance(v, str):
                continue
            out += date_leaks(v, as_of, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += date_leaks(v, as_of, f"{path}[{i}]")
    elif isinstance(obj, str):
        out += [f"{path}: {m.group(0)}" for m in _ISO.finditer(obj) if m.group(0) >= as_of]
    return out


def player_main(a) -> int:
    from app.gameplan import context
    from app.gameplan.player_plan import build_player_pack
    from app.gameplan.player_writer import model_payload, write_section6

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    wh = ask_warehouse()
    provider = LazyProvider()
    rows, cost, stopped = [], 0.0, None
    jl = OUT / f"player_plan_{stamp}.jsonl"
    with open(jl, "w", encoding="utf-8") as f:
        for pid, opp, venue, as_of, label in PLAYER_CASES[:a.limit]:
            if cost >= a.max_usd:
                stopped = f"cost ${cost:.3f} reached --max-usd {a.max_usd}"
                break
            started = datetime.datetime.now()
            pack = build_player_pack(pid, opp, venue, as_of)
            hand = pack["sections"]["1_snapshot"].get("batting_hand")
            templates = context.field_templates(wh, {hand} if hand else None)
            competition = context.frame(wh, opp)["competition"]
            leaks = date_leaks(pack, as_of)
            w = write_section6(pack, provider, field_templates=templates, competition=competition)
            cost += w.cost_usd
            total_ms = int((datetime.datetime.now() - started).total_seconds() * 1000)
            row = {"label": label, "player_id": pid, "opponent_id": opp, "venue_id": venue, "as_of": as_of,
                   "competition": competition, "status": w.status, "pass": w.status == "ok" and not leaks,
                   "error_kind": w.error_kind, "error": w.error, "accepted": w.accepted, "rejected": w.rejected,
                   "models": w.models, "turns": w.turns, "cost_usd": round(w.cost_usd, 5), "model_ms": w.ms,
                   "total_ms": total_ms, "input_tokens": w.usage.input_tokens, "output_tokens": w.usage.output_tokens,
                   "date_leaks": leaks[:20], "section6": w.section, "submitted": w.submitted,
                   "model_payload": model_payload(pack, templates, competition), "pack": pack}
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            f.flush()
            print(f"{label}: {w.status} accepted {len(w.accepted)} rejected {len(w.rejected)} leaks {len(leaks)} "
                  f"${w.cost_usd:.3f} {total_ms / 1000:.1f} s", flush=True)
    ok = sum(r["pass"] for r in rows)
    times = sorted(r["total_ms"] / 1000 for r in rows)
    p90 = times[min(len(times) - 1, int(0.9 * len(times)))] if times else 0.0
    lines = [f"# Player plan eval (W-29) {stamp} ({provider_name()})", "",
             f"- Pass: {ok} of {len(rows)} (target 3 of 4): section 6 passed the code check and no date leak",
             f"- Time p90 {p90:.1f} s (target 60 s or less)",
             f"- Date leaks: {sum(len(r['date_leaks']) for r in rows)} (target 0)",
             f"- Cost: ${cost:.3f}"]
    if stopped:
        lines.append(f"- Stopped early: {stopped}")
    lines += ["", "| Case | as_of | Status | Accepted | Rejected | Leaks | Cost | Time |", "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {r['label']} | {r['as_of']} | {r['status']} | {len(r['accepted'])} | {len(r['rejected'])} | "
              f"{len(r['date_leaks'])} | ${r['cost_usd']:.3f} | {r['total_ms'] / 1000:.1f} s |" for r in rows]
    for r in rows:
        lines += ["", f"## {r['label']}", ""]
        sec = r["section6"] or {}
        for it in sec.get("items", []) if isinstance(sec, dict) else []:
            lines.append(f"- {it.get('text') if isinstance(it, dict) else it}")
        if r["rejected"]:
            lines += ["", "Rejected by the check:"] + [f"- {x}" for x in r["rejected"][:20]]
        if r["error"]:
            lines.append(f"- Error: {r['error']}")
    (OUT / f"player_plan_{stamp}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:7]))
    print(f"Saved: {jl} and .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
