"""Rule-based game plan (fix plan of 1 Dec, Day 2 item 6). No model: it always works.

build_rules_plan(inputs) turns the game plan inputs into a list of PlanItem dicts:
    {id, type: weakness|threat|phase|toss|conditions, player_id?, text, text_source: 'rules',
     evidence: [{cell_id, numbers: {name: number}}], low_sample}
Every cell_id is an evidence ID in the inputs. The text comes from templates, and every number in it comes from
the item's own evidence numbers (text_problems() checks this; the tests run it on every item).

Rules (thresholds are the fix plan values; they were not tuned to a count):
- Weakness (top 7 of the batting order), on cells with 30 or more balls: shrunk SR at least 8 below expected, or
  shrunk outs per 100 balls at least expected + 1.5. At most 3 per batter, most below expected first. When the
  all-competition cell and the IPL-only cell for the same bowler kind and phase both pass, the IPL-only cell is used.
  A batter with no weakness gets one "no clear weakness" item that cites his best (highest delta) cell with 30 or
  more balls; when no cell has 30 balls, the cell with the most balls (best_cell).
- Threat: an opponent bowler's economy in a phase at least 0.75 below expected, with 60 or more balls.
- Phase plan: per phase, the bowler kinds the likely top 7 are most exposed to (sum of balls x delta over their
  cells = sum of balls x delta / sum of balls, kinds with 60+ balls; most negative first, at most 2). With "my
  team", it names my likely bowlers of that kind with 30+ balls in that phase.
- Toss: bowl first if the chasing side won 55% or more of 15 or more results, or if dew was likely in half or more
  of the night matches. Else bat first.
- Conditions: venue first-innings average (par) and the dew note.
"""
from __future__ import annotations

import re

from app.agents.answer_check import number_supported, numbers_in_text

WEAK_SR_DELTA = -8.0
WEAK_MIN_BALLS = 30
WEAK_OUTS_EXTRA = 1.5
MAX_WEAK = 3
THREAT_ECON_DELTA = -0.75
THREAT_MIN_BALLS = 60
TOSS_CHASE_PCT = 55.0
TOSS_MIN_RESULTS = 15
TOSS_DEW_SHARE = 0.5
TOP_ORDER = 7
MAX_PHASE_KINDS = 2
PHASE_MIN_BALLS = 60  # a bowler kind needs this many top-order balls in the phase to be picked
OWN_MIN_BALLS = 30  # my bowler needs this many balls in the phase to be named (the low-sample line)
LOW_SAMPLE = 30
VENUE_LOW_INNINGS = 20

PHASE_TITLE = {1: "Powerplay", 2: "Middle overs", 3: "Death"}
PHASE_NAME = {1: "powerplay", 2: "middle overs", 3: "death overs"}
BAT_KEYS = ("balls", "runs", "outs", "sr", "sr_shrunk", "expected_sr", "delta", "outs_per_100_shrunk",
            "expected_outs_per_100")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _numbers(cell: dict, keys) -> dict:
    return {k: cell[k] for k in keys if _num(cell.get(k))}


def _ev(cell: dict, keys) -> dict:
    return {"cell_id": cell["evidence_id"], "numbers": _numbers(cell, keys)}


def fmt(v) -> str:
    """A number as the text shows it: 178.4, 7.71, 45 (never a minus sign; the words say below or above)."""
    v = abs(v)
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".") if v != int(v) else str(int(v))
    return str(v)


def _item(id_, type_, text, evidence, low_sample=False, player_id=None, **extra) -> dict:
    out = {"id": id_, "type": type_, "text": text, "text_source": "rules", "evidence": evidence,
           "low_sample": bool(low_sample)}
    if player_id is not None:
        out["player_id"] = player_id
    out.update(extra)
    return out


def short_name(name: str | None) -> str:
    return (name or "This batter").strip()


# ---------------------------------------------------------------- weakness

def weak_reason(c: dict) -> tuple[bool, bool]:
    """(slow, out) for one cell with 30 or more balls: slow = shrunk SR 8 or more below expected; out = shrunk outs
    per 100 balls at least expected + 1.5. The 30-ball line applies to both: under 30 balls the shrunk out rate is
    mostly the 60-ball prior (the batter's own out rate everywhere), not this bowler kind and phase."""
    if c.get("balls", 0) < WEAK_MIN_BALLS:
        return False, False
    slow = _num(c.get("delta")) and c["delta"] <= WEAK_SR_DELTA
    out = (_num(c.get("outs_per_100_shrunk")) and _num(c.get("expected_outs_per_100"))
           and c["outs_per_100_shrunk"] >= c["expected_outs_per_100"] + WEAK_OUTS_EXTRA - 1e-9)
    return bool(slow), bool(out)


def weaknesses(b: dict) -> list[dict]:
    """The batter's weak cells, at most 3, most below expected first; IPL-only cell preferred for the same context."""
    by_ctx: dict[tuple, dict] = {}
    for c in (b.get("weakest_vs_kind_phase") or []) + (b.get("ipl_vs_kind_phase") or []):
        if not any(weak_reason(c)):
            continue
        key = (c["kind"], c["phase"])
        if key not in by_ctx or c.get("scope") == "ipl":
            by_ctx[key] = c
    return sorted(by_ctx.values(), key=lambda c: (c["delta"], -c.get("outs_per_100_shrunk", 0), -c["balls"]))[:MAX_WEAK]


def _scope(c: dict) -> str:
    return " (IPL balls only)" if c.get("scope") == "ipl" else ""


def _weak_text(name: str, c: dict) -> str:
    slow, out = weak_reason(c)
    where = f"{c['kind']} in the {PHASE_NAME.get(c['phase'], 'phase')}{_scope(c)}"
    outs = (f"he gets out {fmt(c['outs_per_100_shrunk'])} times per hundred balls against "
            f"{fmt(c['expected_outs_per_100'])} expected")
    if slow:
        text = (f"{name}: slow against {where}. Shrunk strike rate {fmt(c['sr_shrunk'])} against "
                f"{fmt(c['expected_sr'])} expected ({fmt(c['delta'])} below) in {fmt(c['balls'])} balls.")
        return text + (f" Also, {outs}." if out else "")
    word = "above" if c["delta"] >= 0 else "below"
    return (f"{name}: gets out often against {where}: {outs}, in {fmt(c['balls'])} balls. He scores at a shrunk "
            f"strike rate of {fmt(c['sr_shrunk'])}, {fmt(c['delta'])} {word} the expected {fmt(c['expected_sr'])}.")


def _form_note(form: dict | None) -> tuple[str, dict | None]:
    if not form or not _num(form.get("bat_last10_sr")) or not form.get("bat_last10_innings"):
        return "", None
    return (f" Recent form: strike rate {fmt(form['bat_last10_sr'])} in his last {fmt(form['bat_last10_innings'])} "
            f"innings.", _ev(form, ("bat_last10_sr", "bat_last10_innings", "bat_last10_balls")))


def best_cell(cells: list[dict]) -> dict:
    """The "best match-up" a no-clear-weakness item cites: the highest delta among cells with 30 or more balls
    (a 12-ball cell is mostly noise). When no cell has 30 balls, the cell with the most balls."""
    big = [c for c in cells if c.get("balls", 0) >= WEAK_MIN_BALLS]
    if big:
        return max(big, key=lambda c: (c["delta"], c["balls"]))
    return max(cells, key=lambda c: (c.get("balls", 0), c["delta"]))


def batter_items(b: dict) -> list[dict]:
    pid, name = b["player_id"], short_name(b.get("name"))
    form_text, form_ev = _form_note(b.get("form"))
    items = []
    for i, c in enumerate(weaknesses(b), start=1):
        ev = [_ev(c, BAT_KEYS)]
        text = _weak_text(name, c)
        if i == 1 and form_ev:
            text += form_text
            ev.append(form_ev)
        slow, out = weak_reason(c)
        items.append(_item(f"weak:{pid}:{i}", "weakness", text, ev, c.get("low_sample"), pid,
                           rule="both" if slow and out else "slow" if slow else "out"))
    if items:
        return items
    cells = (b.get("weakest_vs_kind_phase") or []) + (b.get("ipl_vs_kind_phase") or [])
    if not cells:
        text = f"{name}: no clear weakness. He faced too few balls in the window to read one."
        ev = [{"cell_id": b["evidence_id"], "numbers": _numbers(b, ("balls",))}]
        return [_item(f"weak:{pid}:none", "weakness", text, ev, True, pid, no_clear_weakness=True)]
    best = best_cell(cells)
    word = "above" if best["delta"] >= 0 else "below"
    text = (f"{name}: no clear weakness. His best match-up is {best['kind']} in the "
            f"{PHASE_NAME.get(best['phase'], 'phase')}{_scope(best)}: shrunk strike rate {fmt(best['sr_shrunk'])}, "
            f"{fmt(best['delta'])} {word} the expected {fmt(best['expected_sr'])}, in {fmt(best['balls'])} balls.")
    ev = [_ev(best, BAT_KEYS)]
    if form_ev:
        text += form_text
        ev.append(form_ev)
    return [_item(f"weak:{pid}:none", "weakness", text, ev, best.get("low_sample"), pid, no_clear_weakness=True)]


# ---------------------------------------------------------------- threats

def threat_items(bowlers: list[dict]) -> list[dict]:
    found = []
    for w in bowlers:
        for p in w.get("by_phase", []):
            if _num(p.get("delta")) and p["delta"] <= THREAT_ECON_DELTA + 1e-9 and p["balls"] >= THREAT_MIN_BALLS:
                found.append((p["delta"], w, p))
    found.sort(key=lambda t: (t[0], -t[2]["balls"]))
    out = []
    for _, w, p in found:
        text = (f"{short_name(w.get('name'))} ({p['kind']}) is a threat in the {PHASE_NAME.get(p['phase'])}: "
                f"economy {fmt(p['economy'])} against {fmt(p['expected_economy'])} expected in {fmt(p['balls'])} "
                f"balls, with {fmt(p['wickets'])} wicket{'' if p['wickets'] == 1 else 's'}.")
        out.append(_item(f"threat:{w['player_id']}:{p['phase']}", "threat", text,
                         [_ev(p, ("economy", "expected_economy", "delta", "balls", "wickets"))],
                         p.get("low_sample"), w["player_id"]))
    return out


# ---------------------------------------------------------------- phase plan

def exposure(batters: list[dict], phase: int) -> list[tuple[float, str, list[tuple[dict, dict]]]]:
    """(balls-weighted delta, kind, [(batter, cell)]) per bowler kind for one phase, most exposed first, from the
    all-competition cells of the likely top 7. Balls-weighted delta = sum of balls x delta / sum of balls. A plain
    sum ranks a kind with few balls first whenever the deltas are above zero (strong top orders), so the sum is
    divided by the balls, and a kind needs 60 balls in total (the threat line). No kind with 60 balls: []."""
    kinds: dict[str, list[tuple[dict, dict]]] = {}
    for b in batters:
        for c in b.get("weakest_vs_kind_phase") or []:
            if c["phase"] == phase:
                kinds.setdefault(c["kind"], []).append((b, c))
    out = [(round(sum(c["balls"] * c["delta"] for _, c in cells) / sum(c["balls"] for _, c in cells), 2), kind,
            cells, sum(c["balls"] for _, c in cells)) for kind, cells in kinds.items()]
    enough = [t for t in out if t[3] >= PHASE_MIN_BALLS]
    return [t[:3] for t in sorted(enough, key=lambda t: t[0])]


def _thin_phase_item(batters: list[dict], phase: int) -> dict | None:
    """No bowler kind has 60 balls against the top order in this phase: say so, citing the kind with most balls."""
    kinds: dict[str, list[dict]] = {}
    for b in batters:
        for c in b.get("weakest_vs_kind_phase") or []:
            if c["phase"] == phase:
                kinds.setdefault(c["kind"], []).append(c)
    if not kinds:
        return None
    kind, cells = max(kinds.items(), key=lambda kv: sum(c["balls"] for c in kv[1]))
    balls = sum(c["balls"] for c in cells)
    text = (f"{PHASE_TITLE[phase]}: no pick from the data. No bowler kind has {PHASE_MIN_BALLS} balls against their "
            f"likely top order in this phase; the most is {kind} with {fmt(balls)} balls.")
    return _item(f"phase:{phase}", "phase", text, [_ev(c, ("balls", "delta")) for c in cells[:3]], True,
                 phase=phase, kinds=[])


def _own_options(own: dict | None, kind: str, phase: int) -> list[tuple[dict, dict]]:
    """My bowlers of this kind with 30+ balls in the phase, best economy against expected first."""
    if not own:
        return []
    opts = [(w, p) for w in own.get("bowlers", []) for p in w.get("by_phase", [])
            if p["phase"] == phase and p["kind"] == kind]
    return sorted([o for o in opts if o[1]["balls"] >= OWN_MIN_BALLS],
                  key=lambda t: t[1]["economy"] - t[1]["expected_economy"])[:2]


def phase_items(batters: list[dict], own: dict | None) -> list[dict]:
    items = []
    for phase in (1, 2, 3):
        ranked = exposure(batters, phase)
        if not ranked:
            thin = _thin_phase_item(batters, phase)
            if thin:
                items.append(thin)
            continue
        picks = [ranked[0]] + [r for r in ranked[1:MAX_PHASE_KINDS] if r[0] < 0 and ranked[0][0] < 0]
        sentences, ev, low = [], [], False
        for total, kind, cells in picks:
            cells = sorted(cells, key=lambda bc: bc[1]["delta"])
            named = [bc for bc in cells if not bc[1].get("low_sample")][:3] or cells[:3]  # 30+ balls first
            said = "; ".join(f"{short_name(b.get('name'))} {fmt(c['delta'])} "
                             f"{'below' if c['delta'] < 0 else 'above'} expected strike rate in {fmt(c['balls'])} balls"
                             for b, c in named)
            if all(c.get("low_sample") for _, c in named):
                said += "; each batter's sample is low"
            if total < 0:
                sentences.append(f"Bowl {kind}: their top order scores below expected against it ({said}).")
            else:
                sentences.append(f"Bowl {kind}: it is their weakest match-up, but no kind holds their top order "
                                 f"below expected ({said}).")
            for _, c in named:
                ev.append(_ev(c, ("delta", "balls", "sr_shrunk", "expected_sr")))
                low = low or bool(c.get("low_sample"))
            if own is not None:
                opts = _own_options(own, kind, phase)
                good = [o for o in opts if o[1]["economy"] <= o[1]["expected_economy"]]
                if good:  # only bowlers at or under the expected economy are put forward
                    sentences.append(f"Your {kind} options: " + "; ".join(
                        f"{short_name(w.get('name'))} (economy {fmt(p['economy'])} against "
                        f"{fmt(p['expected_economy'])} expected in {fmt(p['balls'])} balls)" for w, p in good) + ".")
                    ev += [_ev(p, ("economy", "expected_economy", "balls", "wickets")) for _, p in good]
                elif opts:
                    w, p = opts[0]
                    sentences.append(f"None of your {kind} bowlers beats the expected economy in this phase (best: "
                                     f"{short_name(w.get('name'))}, economy {fmt(p['economy'])} against "
                                     f"{fmt(p['expected_economy'])} expected in {fmt(p['balls'])} balls).")
                    ev.append(_ev(p, ("economy", "expected_economy", "balls", "wickets")))
                else:
                    sentences.append(f"Your likely XI has no {kind} bowler with a record in this phase.")
        items.append(_item(f"phase:{phase}", "phase", f"{PHASE_TITLE[phase]}: " + " ".join(sentences), ev, low,
                           phase=phase, kinds=[k for _, k, _ in picks]))
    return items


# ---------------------------------------------------------------- toss and conditions

def toss_item(venue: dict) -> dict:
    t, d = venue["toss_chase"], venue["dew_night"]
    results, wins, pct = t.get("results") or 0, t.get("chase_wins") or 0, t.get("chase_win_pct")
    nights, likely, share = d.get("night_matches") or 0, d.get("dew_likely_matches") or 0, d.get("dew_likely_share")
    chase_ok = results >= TOSS_MIN_RESULTS and pct is not None and pct >= TOSS_CHASE_PCT
    dew_ok = share is not None and share >= TOSS_DEW_SHARE
    call = "bowl" if chase_ok or dew_ok else "bat"
    chase_txt = (f"Chasing sides won {fmt(wins)} of {fmt(results)} results here ({fmt(pct)}%)." if results
                 else "There are no results here in the window.")
    dew_txt = (f"Dew was likely in {fmt(likely)} of {fmt(nights)} night matches ({fmt(round(share * 100, 1))}%)."
               if nights else "There is no dew estimate for this ground.")
    if chase_ok:
        text = f"Toss: bowl first. {chase_txt} {dew_txt}"
    elif dew_ok:
        text = f"Toss: bowl first, for the dew. {dew_txt} {chase_txt}"
    else:
        text = f"Toss: bat first. The chase has no clear edge here. {chase_txt} {dew_txt}"
    ev = [{"cell_id": t["evidence_id"], "numbers": _numbers(t, ("results", "chase_wins", "chase_win_pct"))},
          {"cell_id": d["evidence_id"], "numbers": _numbers(d, ("night_matches", "dew_likely_matches",
                                                                 "dew_likely_share"))}]
    low = (results < TOSS_MIN_RESULTS) if not dew_ok else (nights < TOSS_MIN_RESULTS)
    return _item("toss", "toss", text, ev, low, call=call)


def conditions_item(venue: dict) -> dict:
    f, d = venue["first_innings"], venue["dew_night"]
    name = venue.get("name") or "this ground"
    win = venue.get("window") or {}
    if f.get("innings"):
        span = f"the last {fmt(f['window_seasons'])} seasons" + (" (widened to reach enough innings)"
                                                                  if win.get("widened") else "")
        text = (f"Conditions at {name}: par first innings is {fmt(f['avg_first_innings'])} runs, the average of "
                f"{fmt(f['innings'])} first innings in {span}. Powerplay {fmt(f['avg_pp'])}, death "
                f"{fmt(f['avg_death'])}.")
    else:
        text = f"Conditions at {name}: there are no first innings here in the window, so there is no par score."
    if d.get("night_matches"):
        text += (f" Dew was likely in {fmt(d['dew_likely_matches'])} of {fmt(d['night_matches'])} night matches "
                 "(from reanalysis weather, not measured at the ground).")
    else:
        text += " There is no dew estimate for this ground."
    ev = [{"cell_id": f["evidence_id"], "numbers": _numbers(f, ("avg_first_innings", "innings", "avg_pp",
                                                                 "avg_middle", "avg_death", "window_seasons"))},
          {"cell_id": d["evidence_id"], "numbers": _numbers(d, ("night_matches", "dew_likely_matches",
                                                                 "avg_dew_gap_inn2_c"))}]
    return _item("conditions", "conditions", text, ev, (f.get("innings") or 0) < VENUE_LOW_INNINGS)


# ---------------------------------------------------------------- the plan

def build_rules_plan(inputs: dict) -> dict:
    top = [b for b in inputs["batters"]][:TOP_ORDER]
    items: list[dict] = []
    for b in top:
        items += batter_items(b)
    items += threat_items(inputs.get("bowlers", []))
    items += phase_items(top, inputs.get("own"))
    items.append(toss_item(inputs["venue"]))
    items.append(conditions_item(inputs["venue"]))
    counts: dict[str, int] = {}
    for it in items:
        key = "no_clear_weakness" if it.get("no_clear_weakness") else it["type"]
        counts[key] = counts.get(key, 0) + 1
        if it.get("rule"):
            counts["weakness_" + it["rule"]] = counts.get("weakness_" + it["rule"], 0) + 1
    xi = inputs["likely_xi"]
    return {"version": 2, "source": "rules", "items": items, "counts": counts,
            "top_order": [b["player_id"] for b in top],
            "xi_label": xi.get("label"), "thresholds": {
                "weak_sr_delta": WEAK_SR_DELTA, "weak_min_balls": WEAK_MIN_BALLS, "weak_outs_extra": WEAK_OUTS_EXTRA,
                "threat_econ_delta": THREAT_ECON_DELTA, "threat_min_balls": THREAT_MIN_BALLS,
                "toss_chase_pct": TOSS_CHASE_PCT, "toss_min_results": TOSS_MIN_RESULTS,
                "toss_dew_share": TOSS_DEW_SHARE}}


# ---------------------------------------------------------------- the number check (rules text and model text)

_ISO_DATE = re.compile(r"\b(19|20)\d\d-\d\d-\d\d\b")
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DAY_MONTH = re.compile(rf"\b\d{{1,2}}(st|nd|rd|th)?\s+{_MONTH}\b|\b{_MONTH}\s+\d{{1,2}}\b", re.I)


def item_numbers(item: dict) -> set[float]:
    """The numbers an item's text may use: its own evidence numbers (and their size without the sign)."""
    out: set[float] = set()
    for e in item.get("evidence", []):
        for v in e.get("numbers", {}).values():
            if _num(v):
                out.add(float(v))
                out.add(abs(float(v)))
    return out


def banned_numbers(inputs: dict) -> set[float]:
    """Numbers a plan text may never show: player, team and venue IDs, and the year parts of the dates."""
    ids: set[float] = set()
    xis = [inputs["likely_xi"]] + ([inputs["own"]["likely_xi"]] if inputs.get("own") else [])
    for xi in xis:
        ids |= {float(p["player_id"]) for p in xi.get("players", []) + xi.get("bench", [])}
        ids.add(float(xi["team_id"]))
    ids |= {float(b["player_id"]) for b in inputs.get("batters", []) + inputs.get("bowlers", [])}
    for key in ("opponent_team_id", "own_team_id"):
        if inputs.get(key) is not None:
            ids.add(float(inputs[key]))
    if inputs.get("venue", {}).get("venue_id") is not None:
        ids.add(float(inputs["venue"]["venue_id"]))
    for d in (inputs.get("before_date"), inputs.get("window", {}).get("from"),
              (inputs.get("venue", {}).get("window") or {}).get("from")):
        if d:
            ids.add(float(int(str(d)[:4])))
    return ids


# Words that are units or the method's own limits, not data: "per 100 balls", "at least 30 balls", "the 30-ball
# line". They are taken out before the number check (5 Dec 2026 smoke test: 2 false alarms cost a fix turn).
_METHOD_LIMITS = "|".join(str(n) for n in sorted({WEAK_MIN_BALLS, THREAT_MIN_BALLS, PHASE_MIN_BALLS, OWN_MIN_BALLS,
                                                  LOW_SAMPLE}))
_UNIT_PHRASES = re.compile(
    rf"\bper\s+(100|hundred)\b|\b(at least|under|fewer than|more than|over|below|minimum of|min\.?)\s+"
    rf"({_METHOD_LIMITS})\s+balls?\b|\b({_METHOD_LIMITS})-ball\b", re.I)


def text_problems(text: str, item: dict, banned: set[float] | frozenset = frozenset()) -> list[str]:
    """Problems with one plan text: a number that is not in the item's own evidence numbers, a number that is an ID
    or a year, or a date. Rounding is fine (178 for 178.4). An ID that is also exactly one of the item's own numbers
    (32 chase wins in a plan against team 32) is accepted: the text cannot be told apart, and the fact is true."""
    problems = []
    if _ISO_DATE.search(text or "") or _DAY_MONTH.search(text or ""):
        problems.append("the text has a date")
    known = item_numbers(item)
    for value, decimals, raw, pct in numbers_in_text(_UNIT_PHRASES.sub(" ", text or ""), with_pct=True):
        if decimals == 0 and value in banned and value not in known:
            problems.append(f"{raw} is an ID or a date part")
        elif not number_supported(value, decimals, known, pct):
            problems.append(f"{raw} is not in this item's evidence")
    return problems
