"""Write the AI franchise plans with the auction agent (app/analyst/auction.py) and store them (source 'model').

Calls the model: this costs money (about $0.11-0.25 a team on 5 Dec). Ask Pranav first, with the amount.

    python scripts/agent_team_plans.py --teams CSK,MI --max-usd 2.5        (from api/; stores in the app database)
    python scripts/agent_team_plans.py --teams SRH --dry-run               (prints the plan, stores nothing)
    python scripts/agent_team_plans.py --from-jsonl <file> --review-pack   (no model: the pack from a saved run)

One run per team for the active pool version. The run stops before a team when the cost so far plus the most
expensive team so far (at least $0.30) would pass --max-usd. A stored model plan needs an admin review like a rules
plan (when auction_require_review is on). The mock auction uses the model targets only while the switch
agent_auction_teams is on; with it off, the engine gets the rules targets kept in the same plan.
A team whose run fails keeps its current plan. Results go to eval/results/team_plans_<UTC time>.jsonl (plans and
problems; no data rows).

Auto check (W-21): every target is in the active pool and not retained. --review-pack writes the teammates' check
files (plan section 11.1, T1) to <data>/collab/review/FRANCHISE_PLANS_<date>.md and ..._scores.csv: for each number
in a plan text, the cited source and the field that holds it. With --engine-state the engine-test state with the
AI targets is written for `AUCTION_STATE=<path> npm --prefix web run test:engine` (0 rule breaks).
"""
import argparse
import csv
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))

from app import llm  # noqa: E402
from app.agents.answer_check import number_supported, numbers_in_text  # noqa: E402
from app.analyst import auction as aa  # noqa: E402
from app.auction import official  # noqa: E402
from app.auction import plans as plans_mod  # noqa: E402
from app.auction import pool as pool_mod  # noqa: E402
from app.db import connection  # noqa: E402
from app.llm import LazyProvider  # noqa: E402

REVIEW_DIR = official.DATA_DIR / "collab" / "review"
MIN_TEAM_USD = 0.30


def auto_check(pool: dict, teams: list[dict], plans: dict[str, dict]) -> list[str]:
    """Problems: a target outside the pool, or a retained player as a target."""
    ids = {p["id"] for p in pool["players"]}
    kept = {r["player_id"] for t in teams for r in t["retained"] if r["player_id"] is not None}
    pool_pid = {p["id"]: p.get("player_id") for p in pool["players"]}
    out = []
    for team, plan in plans.items():
        for t in plan.get("targets", []):
            if t["player_id"] not in ids:
                out.append(f"{team}: {t['name']} is not in the pool")
            elif pool_pid.get(t["player_id"]) in kept:
                out.append(f"{team}: {t['name']} is a retained player")
    return out


def _paths(data, value: float, decimals: int, path: str = "", pct: bool = False):
    """Field paths in a source that hold this number (as the plan check reads it; F2: a share x100 only for a percent)."""
    if isinstance(data, bool) or data is None:
        return
    if isinstance(data, (int, float)):
        if number_supported(value, decimals, [float(data)], pct):
            yield path, data
    elif isinstance(data, dict):
        for k, v in data.items():
            yield from _paths(v, value, decimals, f"{path}.{k}" if path else str(k), pct)
    elif isinstance(data, (list, tuple)):
        for i, v in enumerate(data):
            yield from _paths(v, value, decimals, f"{path}[{i}]", pct)


def _source_lines(w: aa.World, reg: aa.Registry, questions: dict, text: str, ids: list[str], pick: dict | None,
                  bids: dict) -> list[dict]:
    """One row per number in the text: the source and field that hold it."""
    rows = []
    for value, dec, raw, pct in numbers_in_text(text, with_pct=True):
        found = None
        if pick is not None:
            for path, v in _paths({k: pick.get(k) for k in ("base_cr", "price_band_cr", "p_sell", "age", "bat2y",
                                                            "bowl2y", "max_bid_cr")}, value, dec, pct=pct):
                found = (f"P{pick['player_id']}", path, v)
                break
        for sid in ids if found is None else []:
            if sid in questions:
                q = questions[sid]
                if any(number_supported(value, dec, [n], pct) for n, _, _ in numbers_in_text(q.get("text") or "")):
                    found = (sid, f"answer to: {q['question']}", raw)
                    break
                continue
            s = reg.get(sid)
            if s is not None:
                hit = next(_paths(s["data"], value, dec, pct=pct), None)
                if hit:
                    found = (sid, hit[0], hit[1])
                    break
        team = reg.get("TEAM") if found is None else None
        if team is not None:  # the plan check always knows the TEAM numbers (the retained squad too)
            hit = next(_paths(team["data"], value, dec, pct=pct), None)
            found = ("TEAM", hit[0], hit[1]) if hit else None
        if found is None:
            hit = next(_paths(bids, value, dec, pct=pct), None)
            found = ("PLAN", hit[0], hit[1]) if hit else ("fixed", "a counting word, year or the 2-year window", raw)
        rows.append({"number": raw, "source_id": found[0], "field": found[1], "source_value": found[2]})
    return rows


def review_pack(results: list[dict], pool: dict, teams: list[dict], day: str) -> tuple[Path, Path]:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    md_path = REVIEW_DIR / f"FRANCHISE_PLANS_{day}.md"
    csv_path = REVIEW_DIR / f"FRANCHISE_PLANS_{day}_scores.csv"
    lines = [f"# AI franchise plans: review pack ({day})", "",
             f"Pool: {pool['label']} (version {pool['pool_version']}, {len(pool['players'])} players).",
             "Each plan was written by the model and checked by code: every player is in the pool, every bid fits "
             "the purse, and every number is in a cited source.", "",
             "**Your check (T1).** For each team, read each row of the table under the plan. Check that the number "
             "equals the value in its source. Write `ok` or the difference in the scores file, column `result`, and "
             "your name in `checked_by`. Sources: P<id> = a pool player (2-year numbers from our match data), "
             "W<id> = a retained player, TEAM = the team's purse and squad, MKT = the pool market for a role, "
             "A<n> = an answer from Ask (the answer text is shown), PLAN = a bid or budget figure of this plan.", ""]
    rows = []
    for res in results:
        team, agent = res["team"], res.get("agent") or {}
        t = next(x for x in teams if x["team"] == team)
        lines += [f"## {team}: {t['name']}", "",
                  f"Purse {t['purse_cr']} cr · {t['slots']} open slots · {t['overseas_slots']} overseas slots. "
                  f"Run: {res['status']}, ${res['cost_usd']}, {res['submits']} submit(s).", ""]
        if res["status"] != "ok" or not agent:
            lines += [f"No AI plan (status {res['status']}). The rules plan stays. Problems: "
                      + "; ".join(res.get("problems", [])[:5]), ""]
            continue
        w = aa.load_world(team, pool, teams)
        reg = aa.Registry(w, None)
        questions = {q["id"]: q for q in res.get("questions") or []}
        # the plan check allows the budget and every pick's max bid in any text of the plan
        bids = {"budget": agent.get("budget"),
                "max_bid_cr": {x["name"]: x["max_bid_cr"] for n in agent.get("needs", [])
                               for x in [n["first_choice"]] + n.get("backups", [])}}
        lines += [f"**Summary.** {agent['summary']['text']}", ""]
        items = [("summary", agent["summary"]["text"], [e["id"] for e in agent["summary"]["evidence"]], None)]
        lines += ["| # | Need | Player | Max bid (cr) | Price band P10/P50/P90 | Reason |", "|---|---|---|---|---|---|"]
        for i, n in enumerate(agent.get("needs", []), start=1):
            for k, x in enumerate([n["first_choice"]] + n.get("backups", [])):
                who = "first" if k == 0 else f"backup {k}"
                band = "/".join(str(v) for v in x["price_band_cr"])
                lines.append(f"| {i} | {n['need']} ({n['priority']}) | {x['name']} ({who}) | {x['max_bid_cr']} | "
                             f"{band} | {x['reason'].replace('|', '/')} |")
                items.append((f"need {i} {who}: {x['name']}", x["reason"], [e["id"] for e in x["evidence"]], x))
        for k, r in enumerate(agent.get("risks", []), start=1):
            lines.append("")
            lines.append(f"Risk {k}: {r['text']}")
            items.append((f"risk {k}", r["text"], [e["id"] for e in r["evidence"]], None))
        lines += ["", "Numbers to check:", "", "| Where | Number | Source | Field | Value in source |",
                  "|---|---|---|---|---|"]
        for where, text, ids, pick in items:
            for row in _source_lines(w, reg, questions, text, ids, pick, bids):
                lines.append(f"| {where} | {row['number']} | {row['source_id']} | {row['field']} | "
                             f"{row['source_value']} |")
                rows.append({"team": team, "where": where, **row, "checked_by": "", "result": ""})
        if questions:
            lines += ["", "Answers from Ask in this plan:", ""]
            lines += [f"- {q['id']}: {q['question']} → {q.get('text') or q.get('status')}" for q in questions.values()]
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=["team", "where", "number", "source_id", "field", "source_value",
                                           "checked_by", "result"])
        wr.writeheader()
        wr.writerows(rows)
    return md_path, csv_path


def engine_state(pool: dict, teams: list[dict], plans: dict[str, dict]) -> Path:
    rules = plans_mod.make_all(pool)
    state_teams = [{**t, "plan": plans.get(t["team"]) or rules[t["team"]]} for t in teams]
    out = pool_mod.cache_dir() / "state_official_ai.json"
    out.write_text(json.dumps({"players": pool["players"], "teams": state_teams, "rules": pool_mod.rules()}),
                   encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--teams", default="", help="comma list (default: all 10)")
    ap.add_argument("--max-usd", type=float, default=2.5, help="the run stops before a team that could pass this")
    ap.add_argument("--dry-run", action="store_true", help="print the plans; store nothing")
    ap.add_argument("--from-jsonl", type=Path, help="no model: read a saved run (for --review-pack, --engine-state)")
    ap.add_argument("--review-pack", action="store_true", help="write the review files in <data>/collab/review")
    ap.add_argument("--engine-state", action="store_true", help="write the engine-test state with the AI targets")
    ap.add_argument("--day", default=datetime.date.today().isoformat(), help="date in the review file names")
    a = ap.parse_args()
    with connection() as conn:
        pool = pool_mod.active_pool(conn)
    teams = pool_mod.team_state()
    results: list[dict] = []
    if a.from_jsonl:
        results = [json.loads(x) for x in a.from_jsonl.read_text(encoding="utf-8").splitlines() if x.strip()]
    else:
        if not llm.configured():
            print("No model key is set: this script needs a real model.")
            return 2
        hist = plans_mod.team_history()
        wanted = [t.strip().upper() for t in a.teams.split(",") if t.strip()] or [t["team"] for t in teams]
        out_dir = ROOT / "eval" / "results"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        cost, most, provider = 0.0, MIN_TEAM_USD, LazyProvider()
        print(f"Pool version {pool['pool_version']}: {pool['label']} ({len(pool['players'])} players)")
        with open(out_dir / f"team_plans_{stamp}.jsonl", "w", encoding="utf-8") as f:
            for team in wanted:
                if cost + most > a.max_usd:
                    print(f"Stopped before {team}: ${cost:.3f} spent + ${most:.2f} for one more team > "
                          f"--max-usd {a.max_usd}")
                    break
                r = aa.make_auction_plan(team, pool, provider, teams=teams, hist=hist, roles=("auction_team",))
                cost += r.cost_usd
                most = max(most, r.cost_usd)
                stored = False
                if r.status == "ok" and not a.dry_run:
                    with connection() as conn:
                        plans_mod.save_model_plan(conn, pool, team, r.plan)
                    stored = True
                agent = (r.plan or {}).get("agent") or {}
                res = {"team": team, "status": r.status, "stored": stored, "cost_usd": round(r.cost_usd, 4),
                       "ms": r.ms, "models": r.models, "submits": r.submits, "problems": r.problems[:20],
                       "dropped": r.dropped, "questions": r.questions, "agent": agent,
                       "targets": r.plan["targets"] if r.status == "ok" and r.plan else []}
                results.append(res)
                f.write(json.dumps(res, default=str) + "\n")
                print(f"{team}: {r.status} needs {len(agent.get('needs', []))} questions {len(r.questions)} "
                      f"${r.cost_usd:.3f} {r.ms / 1000:.0f} s{' stored' if stored else ''}", flush=True)
                if a.dry_run and agent:
                    print(json.dumps({"summary": agent["summary"]["text"], "targets": r.plan["targets"]}, indent=1))
        print(f"Total ${cost:.3f}")
    plans = {r["team"]: {"targets": r["targets"]} for r in results if r["status"] == "ok"}
    problems = auto_check(pool, teams, plans)
    print(f"Auto check: {len(plans)} AI plans, {sum(len(p['targets']) for p in plans.values())} targets, "
          f"{len(problems)} problems")
    for p in problems:
        print("  " + p)
    if a.review_pack:
        md, sc = review_pack(results, pool, teams, a.day)
        print(f"Review pack: {md}\nScores file: {sc}")
    if a.engine_state:
        rules = plans_mod.make_all(pool)
        full = {r["team"]: {**rules[r["team"]], "source": "model", "targets": r["targets"]} for r in results
                if r["status"] == "ok"}
        print(f"Engine state: {engine_state(pool, teams, full)}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
