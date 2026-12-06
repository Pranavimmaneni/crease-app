"""W-31 Haiku gate (PAID; run only after Pranav's yes with the amount): Haiku v Sonnet v ladder on the 20 dev questions.

    cd api
    ..\\..\\..\\"Untitled Folder"\\crease-app\\api\\.venv\\Scripts\\python.exe -m app.llm.ladder_check --max-usd 0.19

The production path: templates first (no model), then the router, then the stats agent. For each question that
needs the agent, the agent runs once on "stats_haiku" (Haiku 5.5) and once on "stats" (Sonnet 5.5); all Haiku
runs come first (they are cheap), then the Sonnet runs, each only while the money allows. Scored with
eval/run_gate.py score(). The ladder column = the Haiku answer if ladder.stats_accept() keeps it, else the
Sonnet answer of the same question (the ladder's second rung is the same Sonnet run).
Dev questions only (rule 9: never held_out). Rows (answers, SQL, tokens) go to
%LOCALAPPDATA%\\crease\\eval\\ladder_dev_<time>.jsonl, outside git. Never prints the key. Tests never run this file.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _gate_module():
    spec = importlib.util.spec_from_file_location("run_gate", ROOT / "eval" / "run_gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-usd", type=float, default=0.19)
    a = ap.parse_args()

    import csv

    from app.agents import stats_agent
    from app.llm import ladder
    from app.llm.anthropic_provider import AnthropicProvider
    from app.llm.base import ModelError
    from app.tools.base import ToolContext

    gate = _gate_module()
    rows = [r for r in csv.DictReader(open(gate.GATE, encoding="utf-8")) if r["split"] == "dev"]
    assert rows and all(r["split"] == "dev" for r in rows)  # rule 9
    provider = AnthropicProvider()
    spent = 0.0
    recs: dict[str, dict] = {}
    agent_rows = []
    for row in rows:
        tmpl = gate.template_answer(row["question"])
        if tmpl is not None:
            s = gate.score(row, tmpl)
            recs[row["qid"]] = {"qid": row["qid"], "path": "template", "haiku": s, "sonnet": s, "ladder": s}
            continue
        route = gate.router_mod.route(row["question"], provider)
        spent += route.cost_usd
        if route.mode != "stats":
            s = {"pass": False, "why": f"routed to {route.intent}", "counting_rule_error": False}
            recs[row["qid"]] = {"qid": row["qid"], "path": f"router {route.intent}", "haiku": s, "sonnet": s,
                                "ladder": s}
            continue
        agent_rows.append(row)
        recs[row["qid"]] = {"qid": row["qid"], "path": "agent"}

    def run(row, role):
        p = provider if role == "stats" else ladder.RoleSwap(provider, "stats", role)
        try:
            ans = stats_agent.answer(row["question"], p, ctx=ToolContext())
        except ModelError as error:
            cost = error.spent.cost_usd if getattr(error, "spent", None) else 0.0
            return None, {"pass": False, "why": f"model error {error.kind}", "counting_rule_error": False}, cost
        return ans, gate.score(row, ans), ans.cost_usd

    largest = {"stats_haiku": 0.0, "stats": 0.0}
    floor = {"stats_haiku": 0.01, "stats": 0.04}
    for role, col in (("stats_haiku", "haiku"), ("stats", "sonnet")):
        for row in agent_rows:
            rec = recs[row["qid"]]
            if spent + max(largest[role], floor[role]) > a.max_usd:
                rec[col] = None
                print(f"{row['qid']} {col}: not run (money: spent ${spent:.4f} of ${a.max_usd:.2f})", flush=True)
                continue
            ans, s, cost = run(row, role)
            spent += cost
            largest[role] = max(largest[role], cost)
            rec[col] = s
            rec[f"{col}_status"] = getattr(ans, "status", "error")
            rec[f"{col}_cost"] = round(cost, 5)
            rec[f"{col}_turns"] = getattr(ans, "turns", 0)
            rec[f"{col}_answer"] = getattr(ans, "text", "")
            rec[f"{col}_sql"] = getattr(ans, "sql", None)
            print(f"{row['qid']} {col}: {'PASS' if s['pass'] else 'FAIL'} {s['why']} status={rec[f'{col}_status']} "
                  f"turns={rec[f'{col}_turns']} ${cost:.4f}", flush=True)
    for row in agent_rows:
        rec = recs[row["qid"]]
        kept = rec.get("haiku") is not None and rec.get("haiku_status") in ladder.ACCEPT_STATUSES
        rec["ladder"] = rec.get("haiku") if kept else rec.get("sonnet")
        rec["ladder_rung"] = "haiku" if kept else "sonnet"

    def total(col):
        vals = [r[col] for r in recs.values() if r.get(col) is not None]
        return f"{sum(v['pass'] for v in vals)} of {len(vals)}"

    print("\n| qid | path | Haiku | Sonnet | Ladder (rung) |\n|---|---|---|---|---|")
    for r in recs.values():
        def cell(col):
            v = r.get(col)
            return "not run" if v is None else ("pass" if v["pass"] else f"fail: {v['why']}")
        rung = f" ({r['ladder_rung']})" if r.get("ladder_rung") else ""
        print(f"| {r['qid']} | {r['path']} | {cell('haiku')} | {cell('sonnet')} | {cell('ladder')}{rung} |")
    print(f"| **total** | | {total('haiku')} | {total('sonnet')} | {total('ladder')} |")
    hc = sum(r.get("haiku_cost", 0) for r in recs.values())
    sc = sum(r.get("sonnet_cost", 0) for r in recs.values())
    lc = sum(r.get("haiku_cost", 0) + (r.get("sonnet_cost", 0) if r.get("ladder_rung") == "sonnet" else 0)
             for r in recs.values())
    n = max(len(agent_rows), 1)
    print(f"\nagent questions: {len(agent_rows)}; cost per agent question: Haiku ${hc / n:.4f}, Sonnet ${sc / n:.4f}, "
          f"ladder ${lc / n:.4f}; total spent ${spent:.4f}")
    out = Path(os.environ.get("LOCALAPPDATA", ".")) / "crease" / "eval"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out / f"ladder_dev_{stamp}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for r in recs.values():
            f.write(json.dumps(r, default=str) + "\n")
    print(f"rows: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
