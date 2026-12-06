"""Run the Ask v1 stats agent on eval/gate_30.csv and score it (PRD v2 4.1 Ask gate).

Calls the model (MODEL_PROVIDER, ANTHROPIC or GEMINI): this costs money. No app database is used.
Auto-score (a first pass; teammates confirm by hand):
- expected 'refuse_with_reason' -> pass when the agent refused.
- expected value starting 'no ' (no data for the scope) -> pass on refused or no_rows.
- otherwise -> pass when status is 'answered', the headline numbers of the expected value are in the answer
  (first list item, before any '(' detail; rounding allowed), and for 'answer_with_coverage_note' a coverage note is present.
- 'grade the method' rows (the numbers depend on a threshold the question does not set): pass when status is
  'answered', the answer states a minimum, that minimum and the question's own limits are in the final SQL, and a
  required coverage note is present. Check these by hand too.
- counting_rule_error: the answer check found a counting-rule problem in the final SQL.
Held-out rule: look at held-out failures only to fix bugs in code or data, never to add held-out
questions or answers to the prompt or the examples.

Usage (repo root): api/.venv/Scripts/python.exe eval/run_gate.py [--split dev|held_out|all] [--qids Q007,Q012]
    [--max-usd 5]  (stop before the next question once the estimated cost reaches this)
--qids runs the questions in the order given.
Writes <data>/eval_results/gate_<split>_<UTC time>.jsonl and .md (Downloads/crease-data; answers, SQL and every
tool call; no secrets, no ESPN text).
A busy or failed model call (503 after retries and the fallback model) is written as an error for that
question and the run goes on; a daily quota, a key or a config error stops the run. MAX_BUSY model errors of
kind 'server' in a row also stop it: the model is down, and more tries only use the daily quota.
"""
import argparse
import csv
import datetime
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from app.agents import answer_check  # noqa: E402
from app.agents import router as router_mod  # noqa: E402
from app.agents import stats_agent  # noqa: E402
from app.llm import provider_name  # noqa: E402
from app.llm.base import ModelError  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402

GATE = ROOT / "eval" / "gate_30.csv"
# Results go to the data folder (outside git and outside the worktree, so a removed worktree keeps them).
DATA_OUT = Path.home() / "Downloads" / "crease-data" / "eval_results"
OUT = DATA_OUT if DATA_OUT.parent.is_dir() else ROOT / "eval" / "results"
MAX_BUSY = 2


def key_numbers(expected_value: str) -> list[tuple[float, int]]:
    """The headline numbers: first list item, before any '(' detail. A leading 'min N balls ...:' scope is skipped."""
    text = expected_value.split(":", 1)[1] if expected_value.startswith("min ") else expected_value
    first = re.split(r"[;:|]", text, maxsplit=1)[0].split("(", 1)[0]
    return [(v, d) for v, d, _ in answer_check.numbers_in_text(first)]


def in_answer(num: tuple[float, int], text: str) -> bool:
    got = [v for v, _, _ in answer_check.numbers_in_text(text)]
    value, dec = num
    return any(answer_check.number_supported(g, min(dec, 2), [value]) or
               answer_check.number_supported(value, dec, [g]) for g in got)


def template_answer(question: str):
    """The Ask flow tries a template first (no model). Returns an AgentAnswer-like result, or None."""
    from app.ask import templates_v2

    t = templates_v2.answer(question)
    if t is None:
        return None
    status = {"ok": "answered", "no_rows": "no_rows"}.get(t.status, "refused")
    return stats_agent.AgentAnswer(status=status, text=t.sentence if status == "answered" else "",
                                   reason=None if status == "answered" else t.sentence,
                                   coverage_note=t.coverage_note, sql=t.sql, columns=t.columns, rows=t.rows,
                                   balls_sql=t.balls_sql, sample_balls=t.sample_balls,
                                   sample_matches=t.sample_matches, loop_status="template", models=["template"])


# "the 15 lowest all fall under 100" is a result, not a limit that the answer chose. "min 150 balls" is a limit.
_RESULT_CLAIM = re.compile(
    r"\b(?:fall|falls|fell|is|are|was|were|stay|stays|stayed|sit|sits|sat|finish|finished)\s+(?:all\s+|both\s+|well\s+|just\s+)?"
    r"(?:under|below|over|above|less than|more than|fewer than)\s+\d[\d,]*(?:\.\d+)?", re.I)


def stated_minimums(text: str, asked: set[float]) -> list[float]:
    """The limits that the answer sets itself: not the question's own limits and not result claims."""
    return [v for v in answer_check.stated_limits(_RESULT_CLAIM.sub(" ", text or "")) if v not in asked]


def score(row: dict, a) -> dict:
    exp_beh, exp_val = row["expected_behavior"], row["expected_value"]
    text = " ".join(x for x in (a.text, a.coverage_note or "", a.reason or "") if x)
    rule_error = any("super over" in p or "bowler_wickets" in p or "retired hurt" in p or "no-result" in p
                     for p in a.problems)
    if exp_beh == "refuse_with_reason":
        ok = a.status == "refused"
        why = "refused" if ok else f"expected a refusal, got {a.status}"
    elif exp_val.lower().startswith("no "):
        ok = a.status in ("refused", "no_rows")
        why = "no data, said so" if ok else f"expected no rows/refusal, got {a.status}"
    elif "grade the method" in row.get("notes", ""):
        limits = answer_check.sql_limits(a.sql or "")
        asked = {v for v, _, _ in answer_check.numbers_in_text(row["question"])}
        minimum = stated_minimums(text, asked)
        note_ok = exp_beh != "answer_with_coverage_note" or bool(a.coverage_note)
        why = (f"status {a.status}" if a.status != "answered" else
               "no minimum stated" if not minimum else
               "stated minimum is not in the SQL" if not set(minimum) <= limits else
               "a limit in the question is not in the SQL" if not asked <= limits else
               "no coverage note" if not note_ok else "ok (numbers depend on a threshold: check by hand)")
        ok = why.startswith("ok")
    else:
        missing = [n for n in key_numbers(exp_val) if not in_answer(n, text)]
        note_ok = exp_beh != "answer_with_coverage_note" or bool(a.coverage_note)
        ok = a.status == "answered" and not missing and note_ok
        why = ("ok" if ok else f"status {a.status}" if a.status != "answered" else
               f"missing numbers {[m[0] for m in missing]}" if missing else "no coverage note")
    return {"pass": ok, "why": why, "counting_rule_error": rule_error}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "held_out", "all"])
    ap.add_argument("--qids", default="")
    ap.add_argument("--agent-only", action="store_true", help="skip templates (score the agent alone)")
    ap.add_argument("--templates-only", action="store_true", help="no model: questions without a template are skipped")
    ap.add_argument("--max-usd", type=float, default=None, help="stop once the estimated cost reaches this")
    a = ap.parse_args()
    rows = list(csv.DictReader(open(GATE, encoding="utf-8")))
    if a.qids:
        # run in the order given (a daily quota run puts the questions that failed before last)
        by_qid = {r["qid"]: r for r in rows}
        want = list(dict.fromkeys(q.strip() for q in a.qids.split(",") if q.strip()))
        unknown = [q for q in want if q not in by_qid]
        if unknown:
            print(f"unknown qids: {', '.join(unknown)}", flush=True)
            return 2
        rows = [by_qid[q] for q in want]
    elif a.split != "all":
        rows = [r for r in rows if r["split"] == a.split]
    from app.llm import LazyProvider

    provider = LazyProvider()  # no model call until a question needs the router model or the agent
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    OUT.mkdir(parents=True, exist_ok=True)
    jl = OUT / f"gate_{a.split if not a.qids else 'qids'}_{stamp}.jsonl"
    results, cost, stopped, busy = [], 0.0, None, 0
    with open(jl, "w", encoding="utf-8") as f:
        for row in rows:
            if a.max_usd is not None and cost >= a.max_usd:
                stopped = f"{row['qid']}: cost ${cost:.3f} reached --max-usd {a.max_usd}"
                print(f"STOP at {stopped}", flush=True)
                break
            tmpl = None if a.agent_only else template_answer(row["question"])
            if tmpl is None and a.templates_only:
                print(f"{row['qid']} {row['split']:8s} SKIP  needs the model", flush=True)
                continue
            route = router_mod.Route("stats", 1.0, "template") if tmpl else router_mod.route(row["question"], provider)
            if route.mode != "stats":
                cost += route.cost_usd
                rec = {"qid": row["qid"], "split": row["split"], "route": route.intent, "pass": False,
                       "why": f"routed to {route.intent}", "counting_rule_error": False}
            else:
                try:
                    ans = tmpl or stats_agent.answer(row["question"], provider, ctx=ToolContext())
                except ModelError as error:
                    if error.kind in ("daily_quota", "auth", "config"):
                        stopped = f"{row['qid']}: {error}"
                        print(f"STOP at {stopped}", flush=True)
                        break
                    rec = {"qid": row["qid"], "split": row["split"], "question": row["question"],
                           "status": "error", "pass": False, "why": f"model error: {error}",
                           "counting_rule_error": False}
                    results.append(rec)
                    f.write(json.dumps(rec, default=str) + "\n")
                    print(f"{rec['qid']} {rec['split']:8s} ERROR {rec['why']}", flush=True)
                    busy = busy + 1 if error.kind == "server" else 0
                    if busy >= MAX_BUSY:
                        stopped = f"{rec['qid']}: the model was busy {busy} times in a row"
                        print(f"STOP at {stopped}", flush=True)
                        break
                    continue
                busy = 0
                cost += ans.cost_usd + route.cost_usd
                rec = {"qid": row["qid"], "split": row["split"], "question": row["question"],
                       "route": "template" if tmpl else route.intent,
                       "status": ans.status, "answer": ans.text, "coverage_note": ans.coverage_note,
                       "reason": ans.reason, "sample_balls": ans.sample_balls, "sql": ans.sql,
                       "balls_sql": ans.balls_sql, "problems": ans.problems, "expected": row["expected_value"],
                       "expected_behavior": row["expected_behavior"], "models": ans.models, "turns": ans.turns,
                       "tool_calls": ans.tool_calls, "cost_usd": round(ans.cost_usd, 5), "ms": ans.ms,
                       "input_tokens": ans.usage.input_tokens, "output_tokens": ans.usage.output_tokens, "cache_read_tokens": ans.usage.cache_read_tokens,
                       **score(row, ans)}
            results.append(rec)
            f.write(json.dumps(rec, default=str) + "\n")
            used = f"  (requests {rec['turns']}, models {rec['models']})" if rec.get("turns") else ""
            print(f"{rec['qid']} {rec['split']:8s} {'PASS' if rec['pass'] else 'FAIL'}  {rec['why']}{used}", flush=True)
    n = len(results)
    passed = sum(r["pass"] for r in results)
    held = [r for r in results if r["split"] == "held_out"]
    rule_errors = sum(r["counting_rule_error"] for r in results)
    ms = sorted(r.get("ms", 0) for r in results)
    lines = [f"# Ask gate run {stamp} ({"no model" if a.templates_only else provider_name()}, split {a.split}"
             f"{', agent only' if a.agent_only else ', templates first'})", "",
             f"- Answered by templates: {sum(r.get('route') == 'template' for r in results)} of {n}",
             f"- Auto-score: {passed} of {n}" + (f"; held out {sum(r['pass'] for r in held)} of {len(held)}" if held else ""),
             f"- Counting-rule errors in final SQL: {rule_errors}",
             f"- Stopped early: {stopped} ({len(rows) - n} questions not run)" if stopped else "- Ran all questions",
             f"- Cost: ${cost:.3f}; p50 {ms[n // 2] / 1000:.1f} s, p90 {ms[int(n * 0.9)] / 1000:.1f} s" if n else "",
             "", "| qid | split | pass | why | status |", "|---|---|---|---|---|"]
    lines += [f"| {r['qid']} | {r['split']} | {'yes' if r['pass'] else 'no'} | {r['why']} | {r.get('status', '')} |"
              for r in results]
    (jl.with_suffix(".md")).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:5]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
