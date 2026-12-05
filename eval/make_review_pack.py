"""Build one review file of all AI outputs from eval runs, with the data each output was built on. No model calls.

For people who review the AI (collab/TEST_PLAN_AI_AGENTS.md level 4). It reads the eval result files
(eval/results/gameplan_*.jsonl, auction_agent_*.jsonl) and rebuilds the data the AI saw from the same warehouse:
- game plans: the match, the likely XI, each batter's cells, their bowlers, our bowlers, the ground record; each
  plan item with the numbers of the cells it cites; the data-only (rules) plan for the same match;
- every question the AI asked through Ask, with the answer;
- auction plans: the team's purse, slots and retained squad with 2-year numbers; each pick with its pool row
  (price band, chance of sale, 2-year numbers); the data-only (rules) targets for the team.
Writes <out>.md (to read) and <out>_scores.csv (one row per thing to score, keyed by the reference in the .md).
The files hold data from private tables (pool, price model): keep them out of git.

Usage (repo root):
  api/.venv/Scripts/python.exe eval/make_review_pack.py --stamp 20261205 --out <path without extension>
"""
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from app.analyst import auction as aa  # noqa: E402
from app.auction import plans as plans_mod  # noqa: E402
from app.auction import pool as pool_mod  # noqa: E402
from app.data.warehouse import ask_warehouse  # noqa: E402
from app.gameplan.agent import cell_numbers  # noqa: E402
from app.gameplan.inputs import evidence_index, get_gameplan_inputs  # noqa: E402
from app.gameplan.rules_plan import build_rules_plan  # noqa: E402

RESULTS = ROOT / "eval" / "results"
PHASE = {1: "powerplay", 2: "middle", 3: "death"}
SCORE = "Score: ___ / 5 · Notes: ________"


def fmt(v) -> str:
    if v is None:
        return "–"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def cell_text(cid: str, index: dict) -> str:
    d = index.get(cid)
    if d is None:
        return f"`{cid}` (not found)"
    nums = cell_numbers(d)
    shown = ", ".join(f"{k} {fmt(v)}" for k, v in list(nums.items())[:14])
    return f"`{cid}`: {shown}"


def md_table(head: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(fmt(c).replace("|", "/").replace("\n", " ") for c in r) + " |" for r in rows]
    return out


# ---------------------------------------------------------------- game plans

def match_context(match_id: int) -> tuple[dict, list[str], dict]:
    m = ask_warehouse().query(
        "SELECT m.match_id, m.match_date, m.team1_id, m.team2_id, m.venue_id, t1.name, t2.name, v.name "
        "FROM matches m JOIN teams t1 ON t1.team_id = m.team1_id JOIN teams t2 ON t2.team_id = m.team2_id "
        "JOIN core_venue v ON v.venue_id = m.venue_id WHERE m.match_id = :id", {"id": match_id}).rows[0]
    date = str(m[1])[:10]
    x = get_gameplan_inputs(m[3], m[4], date, own_team_id=m[2])
    L = [f"**Match:** {m[5]} (our team) against {m[6]} at {m[7]}, {date}. The AI saw only data from before this date.",
         f"**Player data window:** {x['window']['from']} to before {x['window']['to_before']} "
         f"({x['window']['seasons_back']} seasons). Ground data window: {x['venue']['window']['from']} to before "
         f"{x['venue']['window']['to_before']}, {x['venue']['window']['innings']} first innings.", ""]
    xi = x["likely_xi"]
    L += [f"**Their likely XI** ({xi.get('squad_source') or 'recent matches'}): "
          + ", ".join(p["name"] for p in xi["players"]) + ". Bench: " + ", ".join(p["name"] for p in xi["bench"]) + ".",
          f"How it is chosen: {xi.get('note')}", ""]
    L += ["**Their batters** (all T20s in the window; adjusted SR = strike rate pulled toward the average when the "
          "sample is small; expected = the league rate for the same bowler kind and phase)", ""]
    rows = []
    for b in x["batters"]:
        cells = sorted((b.get("weakest_vs_kind_phase") or []) + (b.get("ipl_vs_kind_phase") or []),
                       key=lambda c: c.get("delta", 0))
        weak = "; ".join([f"{c['kind']} {c['phase_name']}{' (IPL)' if c.get('scope') == 'ipl' else ''}: "
                          f"SR {fmt(c['sr'])} adj {fmt(c['sr_shrunk'])} vs exp {fmt(c['expected_sr'])} in {c['balls']} b"
                          for c in cells if c.get("below_expected")][:3])
        f = b.get("form") or {}
        rows.append([b["name"], fmt(b.get("usual_position")), b.get("batting_hand"), b.get("balls"), b.get("runs"), b.get("outs"),
                     b.get("sr"), f.get("bat_last10_sr"), weak or "none below expected"])
    L += md_table(["Batter", "Pos", "Hand", "Balls", "Runs", "Outs", "SR", "SR last 10 inns", "Weakest cells"], rows)
    L += ["", "**Their bowlers**", ""]
    L += md_table(["Bowler", "Kind", "Balls", "Wkts", "Econ", "By phase: econ (expected)"],
                  [[w["name"], w.get("bowl_kind"), w.get("balls"), w.get("wickets"), w.get("economy"),
                    "; ".join(f"{p['phase_name']} {fmt(p['economy'])} ({fmt(p['expected_economy'])}) in {p['balls']} b"
                              for p in w.get("by_phase", []))] for w in x["bowlers"]])
    own = (x.get("own") or {}).get("bowlers") or []
    if own:
        L += ["", f"**Our bowlers ({m[5]})**", ""]
        L += md_table(["Bowler", "Kind", "Balls", "Econ", "By phase: econ (expected)"],
                      [[w["name"], w.get("bowl_kind"), w.get("balls"), w.get("economy"),
                        "; ".join(f"{p['phase_name']} {fmt(p['economy'])} ({fmt(p.get('expected_economy'))})"
                                  for p in w.get("by_phase", []))] for w in own])
    v = x["venue"]
    t, fi, dw = v["toss_chase"], v["first_innings"], v["dew_night"]
    L += ["", f"**Ground ({v['name']})**: par first innings {fmt(fi['avg_first_innings'])} (powerplay "
          f"{fmt(fi['avg_pp'])}, middle {fmt(fi['avg_middle'])}, death {fmt(fi['avg_death'])}); chasing side won "
          f"{t['chase_wins']} of {t['results']} ({fmt(t['chase_win_pct'])}%); toss winners chose to field "
          f"{t['chose_field']} times; night matches {dw['night_matches']}, dew likely in {dw['dew_likely_matches']} "
          f"(chasers won {dw['dew_chase_wins']} of those). Dew is from reanalysis weather, not measured. Boundaries: "
          f"straight {fmt(v.get('boundary_straight_m'))} m, square {fmt(v.get('boundary_square_m'))} m."]
    return {"date": date, "own": m[5], "opp": m[6], "venue": m[7]}, L, x


def plan_section(ref: str, title: str, r: dict, index: dict, scores: list) -> list[str]:
    L = [f"### {ref}. {title}", "",
         f"Status **{r['status']}** · model {', '.join(r['models']) or '–'} · {r['submits']} submit(s) · "
         f"{len(r['items'])} items · ${r['cost_usd']:.3f} · {r['ms'] / 1000:.0f} s", ""]
    if r.get("summary"):
        L += [f"**Summary (AI):** {r['summary']}", "", f"> {ref}.S review — {SCORE}", ""]
        scores.append([f"{ref}.S", "game plan summary", title, r["summary"], "", ""])
    answers = {q["id"]: q for q in r.get("questions") or []}
    for i, it in enumerate(r["items"], 1):
        L += [f"**{ref}.{i} · {it['type']}** ({'AI' if it['source'] == 'model' else 'from the rules plan'})", "",
              it["text"], "", "Evidence it cites:"]
        for e in it["evidence"]:
            if e in answers:
                L.append(f"- `{e}` (question asked): {answers[e]['question']} → {answers[e].get('text') or '–'}")
            else:
                L.append(f"- {cell_text(e, index)}")
        L += ["", f"> {ref}.{i} review — correct ___ · useful ___ · specific ___ (each 1-5) · Notes: ______", ""]
        scores.append([f"{ref}.{i}", f"game plan item ({it['type']})", title, it["text"], " ".join(it["evidence"]), ""])
    return L


def rules_section(ref: str, x: dict) -> list[str]:
    plan = build_rules_plan(x)
    L = [f"### {ref}. Data-only plan for the same match (code, no AI) — for comparison", ""]
    for i, it in enumerate(plan["items"], 1):
        L.append(f"{i}. **{it['type']}**: {it['text']}")
    return L + [""]


# ---------------------------------------------------------------- auction

def team_context(w: aa.World) -> list[str]:
    tf = aa.team_facts(w)
    c = tf["role_counts"]
    L = [f"**{tf['name']} ({tf['team']})**: purse left ₹{fmt(tf['purse_cr'])} cr · open slots {tf['open_slots']} · "
         f"overseas slots {tf['overseas_slots']} (holds {tf['overseas_held']} of 8) · squad {tf['squad_size']} of 25 · "
         f"most for one player ₹{fmt(tf['max_single_bid_cr'])} cr (purse less 0.3 cr for each other open slot).",
         f"Squad roles: {c['batter']} batters, {c['keeper']} keepers, {c['allrounder']} all-rounders, "
         f"{c['bowler']} bowlers; {c['pace']} pace and {c['spin']} spin options.", "",
         "Retained squad, numbers from all T20s in the 2 years before the auction (16 Dec 2026):", ""]
    rows = []
    for r in tf["retained"]:
        b, wb = r.get("bat2y") or {}, r.get("bowl2y") or {}
        rows.append([r["name"], r.get("role"), "yes" if r.get("overseas") else "", r.get("salary_cr"),
                     b.get("innings"), b.get("opened_pct"), b.get("sr"), b.get("pp_sr"),
                     wb.get("overs") if wb.get("overs", 0) >= 10 else None,
                     wb.get("econ") if wb.get("overs", 0) >= 10 else None,
                     wb.get("death_econ") if wb.get("overs", 0) >= 10 else None])
    L += md_table(["Player", "Role", "Overseas", "Salary cr", "Inns", "Opened %", "SR", "PP SR", "Overs", "Econ",
                   "Death econ"], rows)
    gone = [o for o in w.others.values() if not o["status"].startswith("retained")]
    for o in gone:
        pid = next(k for k, v in w.others.items() if v is o)
        b = (w.facts.get(pid) or {}).get("bat") or {}
        L += ["", f"Not available (left out of the pool for every team): **{o['name']}** ({o['status']}). Last 2 years: {b.get('innings')} innings, opened "
                  f"{fmt(b.get('opened_pct'))}%, SR {fmt(b.get('sr'))}, powerplay SR {fmt(b.get('pp_sr'))}."]
    return L


def pick_row(w: aa.World, name: str) -> dict | None:
    hits = [p for p in w.players.values() if p["name"] == name]
    return aa.pool_row(w, hits[0]) if hits else None


def pick_lines(w: aa.World, label: str, x: dict) -> list[str]:
    row = pick_row(w, x["name"])
    L = [f"- **{label}: {x['name']}**, bid up to ₹{fmt(x['max_bid_cr'])} cr. AI reason: {x['reason']}"]
    if row:
        b, wb = row.get("bat2y") or {}, row.get("bowl2y") or {}
        data = (f"  - Data: {row['role']}{' · bowls ' + row['bowl'] if row.get('bowl') else ''} · "
                f"{'overseas (' + (row.get('nationality') or '?') + ')' if row['overseas'] else 'Indian'} · age "
                f"{fmt(row.get('age'))} · last IPL team {row.get('last_team') or '–'} · base ₹{fmt(row['base_cr'])} cr · "
                f"price band P10/P50/P90 ₹{'/'.join(fmt(v) for v in row['price_band_cr'])} cr · chance sold "
                f"{round(100 * row['p_sell'])}% · IPL matches in 2 years {fmt(row.get('ipl_matches_2y'))}")
        if b:
            data += (f" · bat: {b['innings']} inns, opened {fmt(b['opened_pct'])}%, SR {fmt(b['sr'])}, avg "
                     f"{fmt(b['avg'])}, PP SR {fmt(b['pp_sr'])}, IPL SR {fmt(b['ipl_sr'])}")
        if wb:
            data += (f" · bowl: {fmt(wb['overs'])} ov, {wb['wickets']} wkts, econ {fmt(wb['econ'])}, PP econ "
                     f"{fmt(wb['pp_econ'])}, death econ {fmt(wb['death_econ'])} ({fmt(wb['death_overs'])} ov)")
        L.append(data)
    return L


def auction_section(ref: str, title: str, r: dict, w: aa.World, scores: list) -> list[str]:
    L = [f"### {ref}. {title}", ""]
    if r.get("brief"):
        L += [f"**Brief from the user:** {r['brief']}", ""]
    if r.get("good_plan"):
        L += [f"**What a good plan does (set before the run):** {r['good_plan']}", ""]
    L += [f"Status **{r['status']}**" + (f" ({r['error_kind']}: {r.get('error') or ''})" if r.get("error_kind") else "")
          + f" · model {', '.join(r['models']) or '–'} · {len(r['questions'])} questions · ${r['cost_usd']:.3f} · "
          f"{r['ms'] / 1000:.0f} s · code audit: {'OK' if not r['audit'] else '; '.join(r['audit'])}", ""]
    if r["status"] != "ok":
        L += ["No AI plan: the user would get the data-only plan (below), not counted.", ""]
    if r.get("summary"):
        L += [f"**Summary (AI):** {r['summary']}", "", f"> {ref}.S review — overall plan {SCORE}", ""]
        scores.append([f"{ref}.S", "auction plan overall", title, r["summary"], "", ""])
    for i, n in enumerate(r["needs"], 1):
        L += [f"**{ref}.{i} Need: {n['need']}** (priority {n['priority']}"
              + (f", {'overseas' if n['overseas'] else 'Indian'} only" if n.get("overseas") is not None else "") + ")"]
        L += pick_lines(w, "First choice", n["first"])
        for k, b in enumerate(n["backups"], 1):
            L += pick_lines(w, f"Backup {k}", b)
        L += ["", f"> {ref}.{i} review — need right ___ · player fit ___ · bid sensible ___ · backups realistic ___ "
                  "(each 1-5) · Notes: ______", ""]
        scores.append([f"{ref}.{i}", "auction need", title,
                       f"{n['need']}: {n['first']['name']} up to {n['first']['max_bid_cr']} cr; backups "
                       + "; ".join(f"{b['name']} ({b['max_bid_cr']})" for b in n["backups"]), "", ""])
    if r.get("budget"):
        b = r["budget"]
        L += [f"**Budget:** first choices ₹{fmt(b['first_choice_total_cr'])} cr "
              f"({round(100 * b['first_choice_total_cr'] / b['purse_cr'])}% of the purse) + reserve "
              f"₹{fmt(b['reserve_other_slots_cr'])} cr for the other slots → ₹{fmt(b['left_after_cr'])} cr left of "
              f"₹{fmt(b['purse_cr'])} cr.", ""]
    if r.get("risks"):
        L += ["**Risks (AI):**"] + [f"- {x}" for x in r["risks"]] + [""]
    return L


def rules_targets(w: aa.World, pool: dict, hist: dict) -> list[str]:
    plan = plans_mod.make_plan(w.team, pool["players"], hist.get(w.team["team"], {}), pool["pool_version"])
    L = ["Data-only (rules) plan for this team, for comparison: gaps "
         + ", ".join(f"{g['role']} ({g['count']}, {g['priority']})" for g in plan["gaps"]) + ". Top targets:", ""]
    L += md_table(["Tier", "Player", "Max bid cr", "Why"],
                  [[t["tier"], t["name"], t["max_bid_cr"], t["reason"]] for t in plan["targets"][:10]])
    return L + [""]


def data_problems(teams: list[dict]) -> list[str]:
    """Problems in the data the auction AI sees, as the data is now. Not AI errors."""
    rows = []
    for t in teams:
        lab = {k: sum(p["role"] == k for p in t["retained"]) for k in ("batter", "keeper", "allrounder", "bowler")}
        c = t["counts"]
        if any(lab[k] != c[k] for k in lab) or len(t["retained"]) != t["squad_size"]:
            rows.append([t["team"], f"{lab['batter']}/{lab['keeper']}/{lab['allrounder']}/{lab['bowler']}",
                         f"{c['batter']}/{c['keeper']}/{c['allrounder']}/{c['bowler']}",
                         f"{len(t['retained'])} of {t['squad_size']}"])
    L = ["## Known data problems (not AI errors)", "",
         "This file shows the data as it is when the file is built. If the data changed after a run, the AI saw "
         "the older data: see the notes here.", ""]
    if rows:
        L += ["1. **Player role labels do not agree with the team role counts** (the AI sees both):", ""]
        L += md_table(["Team", "Labels in the squad list (bat/keep/AR/bowl)", "Team counts (bat/keep/AR/bowl)",
                       "Players listed"], rows)
        L += [""]
    else:
        L += ["1. Role labels, team role counts and the squad list agree for all teams (fixed 5 Dec 2026, test plan "
              "finding L2-6). Runs before that fix saw squad lists with 10 retained players missing and 19 players "
              "with no role labelled \"batter\"; see `AI_OUTPUTS_REVIEW_2026-12-05.md`.", ""]
    L += ["2. **Bowling type on batters.** A pick's data line says \"bowls spin\" or \"bowls pace\" when the "
          "player has a bowling type, also for part-time bowlers. Look at the overs bowled before you count "
          "the player as a bowling option.", ""]
    return L


# ---------------------------------------------------------------- questions

def questions_section(runs: list[tuple[str, str, dict]], scores: list) -> list[str]:
    L = ["## Part B. Every question the AI asked through Ask", "",
         "The agents wrote these questions themselves and sent them to Ask (a template, else the stats agent with "
         "SQL and the answer check). A failed question gave no numbers and could not be cited. To check an answer, "
         "ask the same question on the Ask page, or open the player page.", ""]
    for ref, title, r in runs:
        qs = r.get("questions") or []
        if not qs:
            continue
        L += [f"### Questions in {ref} ({title})", ""]
        for q in qs:
            qref = f"{ref}.{q['id']}"
            L += [f"**{qref}** — {q['question']}", "",
                  f"Status: {q['status']}. Answer: {q.get('text') or '(no answer)'}", "",
                  f"> {qref} review — answer correct ___ · answers the question (yes/no) ___ · useful for the plan ___ · "
                  "Notes: ______", ""]
            scores.append([qref, "Ask answer", title, f"Q: {q['question']} A: {q.get('text') or ''}", q["status"], ""])
    return L


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stamp", default="20261205", help="use the result files whose time starts with this")
    ap.add_argument("--out", required=True, help="output path without extension")
    a = ap.parse_args()
    gp = sorted(RESULTS.glob(f"gameplan_{a.stamp}*.jsonl"))
    asst = sorted(RESULTS.glob(f"auction_agent_assistant_{a.stamp}*.jsonl"))
    fr = sorted(RESULTS.glob(f"auction_agent_franchise_{a.stamp}*.jsonl"))
    scores: list = []
    L = [f"# AI outputs for review ({a.stamp[:4]}-{a.stamp[4:6]}-{a.stamp[6:8]} test runs)", "",
         "Every output the AI gave in the test runs of this day, with the data it was built on. Made by "
         "`eval/make_review_pack.py` from the files in `crease-app/eval/results/`; the data was read again from the "
         "same warehouse (no model call). Test plan: `collab/TEST_PLAN_AI_AGENTS.md`.", "",
         "## How to review", "",
         "1. Read the context (the data) first, then the AI output.",
         "2. Score each output where it says `review` (1 = wrong or useless, 3 = fine, 5 = very good). Use the score "
         "sheet `" + Path(a.out).name + "_scores.csv`: one row per reference (G1.3, P4.2, G2.A1 ...).",
         "3. **Correct**: every number and claim agrees with the evidence shown. Code already checked that each "
         "number is in a cited source; you check that the claim *means* what the data says (for example \"weak "
         "against leg-spin\" really follows from the cell).",
         "4. **Useful / sensible**: would a coach or an auction team act on it? Is it the right priority?",
         "5. Write a note for every score of 1 or 2, and for anything a cricket person would see as wrong.",
         "6. Two reviewers score on their own; compare after both are done.", "",
         "Words: SR = runs per 100 balls; adj = adjusted (pulled toward the average for small samples); expected = "
         "the league rate for the same bowler kind and phase; econ = runs per over; PP = powerplay (overs 1-6); death "
         "= overs 16-20; P10/P50/P90 = the price model's low / middle / high price; chance sold (p_sell) = the sell "
         "model's chance that the player is bought; ov = overs as a decimal number (46.8 ov = 281 balls), not the cricket notation; cr = crore rupees.", "",
         "## Runs in this file", ""]
    index_rows, gp_runs, q_runs = [], [], []
    for i, f in enumerate(gp, 1):
        r = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
        mode = "analyst mode" if r.get("questions") else "normal mode"
        title = f"Game plan, {mode} — {r['own_team']} v {r['opponent']}, {r['date']} (run {f.stem[9:]})"
        gp_runs.append((f"G{i}", title, r))
        index_rows.append([f"G{i}", "Game plan", mode, r["status"], f"${r['cost_usd']:.3f}", f"{r['ms'] / 1000:.0f} s"])
    a_runs = []
    k = 0
    for f in asst:
        for line in f.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            k += 1
            title = f"Auction assistant {r['case']} — {r['team']} (run {f.stem[24:]})"
            a_runs.append((f"P{k}", title, r))
            index_rows.append([f"P{k}", "Auction assistant", r["case"], r["status"], f"${r['cost_usd']:.3f}",
                               f"{r['ms'] / 1000:.0f} s"])
    for f in fr:
        for line in f.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            k += 1
            title = f"AI franchise plan — {r['team']} (run {f.stem[24:]})"
            a_runs.append((f"P{k}", title, r))
            index_rows.append([f"P{k}", "AI franchise plan", r["team"], r["status"], f"${r['cost_usd']:.3f}",
                               f"{r['ms'] / 1000:.0f} s"])
    L += md_table(["Ref", "Feature", "Case", "Status", "Cost", "Time"], index_rows)
    L += ["", "Versions: the auction runs from 17:59 UTC on (run times in the titles) used the fixed bidding rules "
              "(test plan 4.3); the earlier ones used the first prompt. The game plan number-check fix (units such as "
              "\"per 100 balls\") came after all game plan runs. All runs: Claude Sonnet 5.5.", ""]

    teams = pool_mod.team_state()
    L += data_problems(teams)

    # Part A: game plans, grouped by match
    L += ["## Part A. Game plans", ""]
    by_match: dict = {}
    for ref, title, r in gp_runs:
        by_match.setdefault(r["match_id"], []).append((ref, title, r))
    for mid, runs in by_match.items():
        info, ctx, x = match_context(mid)
        index = evidence_index(x)
        L += [f"### Context: the data for {info['own']} v {info['opp']}, {info['date']}", ""] + ctx + [""]
        for ref, title, r in runs:
            L += plan_section(ref, title, r, index, scores)
            q_runs.append((ref, title, r))
        L += rules_section(f"G-rules-{mid}", x)

    # Part B: questions
    L += questions_section(q_runs + [(ref, t, r) for ref, t, r in a_runs], scores)

    # Part C: auction plans, grouped by team
    L += ["## Part C. Auction plans", "",
          "The pool is the derived pool (not the official register). Code checked every pick: in the pool, bid between "
          "base price and the team's limit, purse, overseas slots, backups affordable.", ""]
    pool = pool_mod.derived_pool()
    hist = plans_mod.team_history()
    by_team: dict = {}
    for ref, title, r in a_runs:
        by_team.setdefault(r["team"], []).append((ref, title, r))
    for team, runs in by_team.items():
        w = aa.load_world(team, pool, teams)
        L += [f"### Context: {team}", ""] + team_context(w) + [""] + rules_targets(w, pool, hist)
        for ref, title, r in runs:
            L += auction_section(ref, title, r, w, scores)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".md").write_text("\n".join(L) + "\n", encoding="utf-8")
    with open(f"{out}_scores.csv", "w", encoding="utf-8", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["ref", "what", "run", "output", "evidence_or_status", "extra", "score_1", "score_2", "score_3",
                     "score_4", "reviewer", "notes"])
        for s in scores:
            wr.writerow(s + ["", "", "", "", "", ""])
    print(f"Wrote {out.with_suffix('.md')} ({len(L)} lines) and {out}_scores.csv ({len(scores)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
