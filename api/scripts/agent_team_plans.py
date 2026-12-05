"""Write the AI franchise plans with the auction agent (app/analyst/auction.py) and store them (source 'model').

Calls the model: this costs money (about $0.40-1.00 a team, not measured yet). Ask Pranav first.

    python scripts/agent_team_plans.py --teams CSK,MI --max-usd 3          (from api/; stores in the app database)
    python scripts/agent_team_plans.py --teams SRH --dry-run               (prints the plan, stores nothing)

One run per team for the active pool version. A stored model plan needs an admin review like a rules plan
(when auction_require_review is on). The mock auction uses the model targets only while the switch
agent_auction_teams is on; with it off, the engine gets the rules targets kept in the same plan.
A team whose run fails keeps its current plan. Results go to eval/results/team_plans_<UTC time>.jsonl (plans and
problems; no data rows).
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))

from app import llm  # noqa: E402
from app.analyst import auction as aa  # noqa: E402
from app.auction import plans as plans_mod  # noqa: E402
from app.auction import pool as pool_mod  # noqa: E402
from app.db import connection  # noqa: E402
from app.llm import LazyProvider  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--teams", default="", help="comma list (default: all 10)")
    ap.add_argument("--max-usd", type=float, default=5.0, help="stop before the next team at this cost")
    ap.add_argument("--dry-run", action="store_true", help="print the plans; store nothing")
    a = ap.parse_args()
    if not llm.configured():
        print("No model key is set: this script needs a real model.")
        return 2
    with connection() as conn:
        pool = pool_mod.active_pool(conn)
    teams = pool_mod.team_state()
    hist = plans_mod.team_history()
    wanted = [t.strip().upper() for t in a.teams.split(",") if t.strip()] or [t["team"] for t in teams]
    out_dir = ROOT / "eval" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cost, provider = 0.0, LazyProvider()
    with open(out_dir / f"team_plans_{stamp}.jsonl", "w", encoding="utf-8") as f:
        for team in wanted:
            if cost >= a.max_usd:
                print(f"Stopped: cost ${cost:.3f} reached --max-usd {a.max_usd}")
                break
            r = aa.make_auction_plan(team, pool, provider, teams=teams, hist=hist, roles=("auction_team",))
            cost += r.cost_usd
            stored = False
            if r.status == "ok" and not a.dry_run:
                with connection() as conn:
                    plans_mod.save_model_plan(conn, pool, team, r.plan)
                stored = True
            agent = (r.plan or {}).get("agent") or {}
            f.write(json.dumps({"team": team, "status": r.status, "stored": stored, "cost_usd": round(r.cost_usd, 4),
                                "ms": r.ms, "models": r.models, "submits": r.submits, "problems": r.problems[:20],
                                "dropped": r.dropped, "questions": r.questions, "agent": agent},
                               default=str) + "\n")
            print(f"{team}: {r.status} needs {len(agent.get('needs', []))} questions {len(r.questions)} "
                  f"${r.cost_usd:.3f} {r.ms / 1000:.0f} s{' stored' if stored else ''}", flush=True)
            if a.dry_run and agent:
                print(json.dumps({"summary": agent["summary"]["text"], "targets": r.plan["targets"]}, indent=1))
    print(f"Total ${cost:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
