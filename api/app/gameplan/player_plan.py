"""Player plan data pack (plan v3, W-9; CA template "Plan against one batter", sections 1-5, 7, 8; section 9 match reports in reports.py, W-61).

Code makes every number here with SQL. A model (W-17) only writes section 6 from these rows.

Rules
- No leakage: every dated query reads only rows with match_date < :before (the as_of date). The window starts
  3 years before as_of (:start). The last-12-months column starts 1 year before as_of.
- Super overs are not counted. Balls faced = is_ball_faced (no wides). Outs join player_out_id; "retired hurt"
  and "retired not out" are not outs.
- Under 30 balls a rate is not shown (None). The counts (balls, runs, outs) are always shown.
- Dismissals are always counts ("4 of 11 outs"), never rates.
- Matchups have three columns: All, T20I, IPL. The unknown-kind row is shown, but it is not in the kind split.
- T20I balls against Associate members are marked. "T20I v full members" is a ball count.
- Location data (length, line, wagon) is uneven. Each grid says "from N balls with location data".
"""
from __future__ import annotations

import csv
import datetime
import os
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from app.config import settings
from app.data.warehouse import Warehouse, ask_warehouse
from app.gameplan import context
from app.gameplan import inputs as gi
from app.gameplan import reports

LOW_SAMPLE = 30  # under this many balls: counts only, no rate
SEASONS_BACK = 3
T20I, IPL = 1, 2  # competitions.competition_id
SCOPES = {"all": None, "t20i": T20I, "ipl": IPL}
KINDS = ("right-arm pace", "left-arm pace", "off-spin", "left-arm orthodox", "leg-spin", "left-arm wrist-spin",
         "spin (other)")
PACE_KINDS = {"right-arm pace", "left-arm pace"}
UNKNOWN = "unknown"
PHASES = {1: "powerplay", 2: "middle", 3: "death"}
NOT_OUT_KINDS = ("retired hurt", "retired not out")
FIRST_BALLS = 10
LENGTHS = ("FULL_TOSS", "YORKER", "FULL", "GOOD_LENGTH", "SHORT_OF_A_GOOD_LENGTH", "SHORT")
LINES = ("WIDE_OUTSIDE_OFFSTUMP", "OUTSIDE_OFFSTUMP", "ON_THE_STUMPS", "DOWN_LEG", "WIDE_DOWN_LEG")
# Wagon zones 1-8 are drawn from the right-hander's view; a left-hander's zones are mirrored (web WagonWheel.tsx).
ZONES_RIGHT_HANDER = {1: "fine leg", 2: "square leg", 3: "midwicket", 4: "long-on", 5: "long-off", 6: "cover",
                      7: "point", 8: "third man"}
VENUE_YEARS = 5
PATTERN_MIN = 3  # a dismissal pattern line needs 3 or more outs that agree
SAMPLE_LABELS = ((120, "H"), (60, "M"), (LOW_SAMPLE, "L"))  # W-28: H 120+, M 60-119, L 30-59 balls
COUNTS_ONLY = "counts only"  # under 30 balls
GAP_YEARS = 3  # W-28: a venue window never runs across a gap of more than 3 years between matches


def sample_label(balls: int) -> str:
    """H 120+ balls, M 60-119, L 30-59, 'counts only' under 30."""
    return next((lab for low, lab in SAMPLE_LABELS if (balls or 0) >= low), COUNTS_ONLY)


def rate(num: float, balls: int, per: float = 100.0, digits: int = 1):
    """A rate per `per` balls, or None under LOW_SAMPLE balls (counts only)."""
    return round(per * num / balls, digits) if balls and balls >= LOW_SAMPLE else None


def zone_name(zone, hand: str | None) -> str | None:
    if zone is None:
        return None
    z = int(zone)
    if hand == "L":
        z = 9 - z
    return ZONES_RIGHT_HANDER.get(z, f"zone {zone}")


def _years_back(day: str, years: int) -> str:
    return gi._window(day, years)


def _line(balls: int, runs: int, outs: int, **extra) -> dict:
    """One count line. sr is None under 30 balls."""
    return {"balls": balls, "runs": runs, "outs": outs, "sr": rate(runs, balls), "low_sample": balls < LOW_SAMPLE,
            "sample": sample_label(balls),
            **extra}


# ---------------------------------------------------------------- squad file (W-4 output)

def squad_file() -> Path:
    s = settings()
    if s.get("SQUADS_MAPPED_CSV"):
        return Path(s["SQUADS_MAPPED_CSV"])
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return home / "Downloads" / "crease-data" / "phase2" / "out" / "collect_20261205" / "squads_upcoming_mapped.csv"


def load_squad(team: str, league: str = "T20I", path: Path | None = None) -> dict:
    """The announced squad from the mapped squad file. Every row is kept. A row with no player_id gets the label
    "no data in our sources". When the file does not exist yet, status = 'missing'."""
    path = path or squad_file()
    if not path.exists():
        return {"status": "missing", "file": path.name, "team": team, "rows": [],
                "note": "The mapped squad file is not ready. Sri Lanka options wait for it."}
    rows, seen = [], set()
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if (r.get("team") or "").strip().lower() != team.lower():
                continue
            if league and (r.get("league") or "").strip().lower() != league.lower():
                continue
            name = (r.get("player") or "").strip()
            raw = (r.get("player_id") or "").strip()
            pid = int(float(raw)) if raw not in ("", "nan", "None") else None
            key = pid if pid is not None else name.lower()
            if key in seen:  # the source file repeats rows
                continue
            seen.add(key)
            rows.append({"player": name, "player_id": pid,
                         "label": None if pid is not None else "no data in our sources"})
    return {"status": "ok", "file": path.name, "team": team, "rows": rows,
            "mapped": sum(1 for r in rows if r["player_id"] is not None), "size": len(rows)}


# ---------------------------------------------------------------- queries

def _balls(wh: Warehouse, pid: int, before: str, start: str) -> list[dict]:
    """Every ball he faced or saw as striker in the window (wides included; is_ball_faced marks balls faced)."""
    return wh.query("""
SELECT b.match_id, b.innings_no, b.over_no * 1000 + b.ball_seq * 2 AS k, b.match_date, b.competition_id, b.phase,
       b.season_key, b.bowl_kind, b.bowler_id, b.bowling_team_id, b.runs_batter, b.is_ball_faced, b.is_four, b.is_six,
       b.is_batter_dot, l.pitch_length, l.pitch_line, l.wagon_zone
FROM core_ball b LEFT JOIN ball_locations l ON l.delivery_id = b.delivery_id
WHERE b.batter_id = :p AND NOT b.is_super_over AND b.match_date < :before AND b.match_date >= :start
ORDER BY b.match_date, b.match_id, b.innings_no, k""", {"p": pid, "before": before, "start": start}).dicts()


def _dismissals(wh: Warehouse, pid: int, before: str, start: str) -> list[dict]:
    return wh.query("""
SELECT b.match_id, b.innings_no, b.over_no * 1000 + b.ball_seq * 2 AS k, b.match_date, b.competition_id, b.phase,
       b.season_key, b.over_no, b.wicket_kind, b.bowl_kind, b.bowler_id, b.batter_id, b.bowler_wickets, b.bowling_team_id,
       p.scorecard_name AS bowler, t.name AS opponent, l.pitch_length, l.pitch_line
FROM core_ball b LEFT JOIN ball_locations l ON l.delivery_id = b.delivery_id
LEFT JOIN core_player p ON p.player_id = b.bowler_id LEFT JOIN teams t ON t.team_id = b.bowling_team_id
WHERE b.player_out_id = :p AND NOT b.is_super_over AND b.wicket_kind NOT IN ('retired hurt', 'retired not out')
  AND b.match_date < :before AND b.match_date >= :start
ORDER BY b.match_date, b.match_id, b.innings_no, k""", {"p": pid, "before": before, "start": start}).dicts()


def _positions(wh: Warehouse, pid: int, before: str, start: str) -> list[int]:
    """His batting position in each innings: the order of each batter's first ball (striker or non-striker)."""
    rows = wh.query("""
WITH inn AS (
  SELECT DISTINCT b.match_id, b.innings_no FROM core_ball b
  WHERE (b.batter_id = :p OR b.non_striker_id = :p) AND NOT b.is_super_over
    AND b.match_date < :before AND b.match_date >= :start)
SELECT f.match_id, f.innings_no, f.player_id, MIN(f.k) AS k FROM (
  SELECT b.match_id, b.innings_no, b.batter_id AS player_id, b.over_no * 1000 + b.ball_seq * 2 AS k
  FROM core_ball b JOIN inn i ON i.match_id = b.match_id AND i.innings_no = b.innings_no
  WHERE NOT b.is_super_over AND b.match_date < :before
  UNION ALL
  SELECT b.match_id, b.innings_no, b.non_striker_id AS player_id, b.over_no * 1000 + b.ball_seq * 2 + 1 AS k
  FROM core_ball b JOIN inn i ON i.match_id = b.match_id AND i.innings_no = b.innings_no
  WHERE NOT b.is_super_over AND b.match_date < :before) f
WHERE f.player_id IS NOT NULL
GROUP BY f.match_id, f.innings_no, f.player_id ORDER BY f.match_id, f.innings_no, f.player_id""", {"p": pid, "before": before, "start": start}).dicts()
    innings: dict[tuple, list[tuple]] = defaultdict(list)
    for r in rows:
        innings[(r["match_id"], r["innings_no"])].append((r["k"], r["player_id"]))
    out = []
    for players in innings.values():
        for pos, (_, who) in enumerate(sorted(players), start=1):
            if who == pid:
                out.append(pos)
    return out


# ---------------------------------------------------------------- section 1: snapshot

def _faced(rows):
    return [r for r in rows if r["is_ball_faced"]]


def _sum_line(rows: list[dict], outs: int) -> dict:
    faced = _faced(rows)
    return _line(len(faced), sum(r["runs_batter"] or 0 for r in faced), outs)


def _snapshot(wh, pid, player, balls, outs, positions, before, start, comp_names: dict) -> dict:
    faced = _faced(balls)
    runs = sum(r["runs_batter"] or 0 for r in faced)
    n_out = len(outs)
    by_comp = []
    for cid in sorted({r["competition_id"] for r in balls}):
        cr = [r for r in balls if r["competition_id"] == cid]
        line = _sum_line(cr, sum(1 for o in outs if o["competition_id"] == cid))
        by_comp.append({"evidence_id": f"pp:snap:comp:{comp_names.get(cid, cid)}", "competition": comp_names.get(cid),
                        "matches": len({r["match_id"] for r in cr}), "last_match": max(r["match_date"] for r in cr),
                        **line})
    y1 = _years_back(before, 1)
    last12 = [r for r in balls if r["match_date"] >= y1]
    by_phase = [{"evidence_id": f"pp:snap:phase:{ph}", "phase": ph, "phase_name": PHASES[ph],
                 **_sum_line([r for r in balls if r["phase"] == ph], sum(1 for o in outs if o["phase"] == ph))}
                for ph in PHASES]
    # first 10 balls faced in each innings
    seq: dict[tuple, int] = defaultdict(int)
    first_runs = first_balls = 0
    for r in balls:  # ordered by innings, then ball
        if not r["is_ball_faced"]:
            continue
        key = (r["match_id"], r["innings_no"])
        seq[key] += 1
        if seq[key] <= FIRST_BALLS:
            first_balls += 1
            first_runs += r["runs_batter"] or 0
    innings = {(r["match_id"], r["innings_no"]) for r in balls} | {(o["match_id"], o["innings_no"]) for o in outs}
    outs_first = sum(1 for o in outs if o["ball_no"] <= FIRST_BALLS)
    # T20I opponents, with member status
    t20i = [r for r in faced if r["competition_id"] == T20I]
    opp_ids = sorted({r["bowling_team_id"] for r in t20i})
    opps = []
    if opp_ids:
        tl, tp = gi._in("t", opp_ids)
        teams = {r["team_id"]: r for r in wh.query(
            f"SELECT team_id, name, member_status FROM teams WHERE team_id IN ({tl})", tp).dicts()}
        for t in opp_ids:
            tr = [r for r in t20i if r["bowling_team_id"] == t]
            status = (teams.get(t) or {}).get("member_status")
            opps.append({"team_id": t, "team": (teams.get(t) or {}).get("name"), "member_status": status or "unknown",
                         "associate": status == "Associate", "balls": len(tr),
                         "matches": len({r["match_id"] for r in tr})})
        opps.sort(key=lambda o: -o["balls"])
    full_balls = sum(o["balls"] for o in opps if o["member_status"] == "Full")
    return {
        "evidence_id": "pp:snap",
        "player_id": pid, "name": player.get("full_name") or player.get("scorecard_name"),
        "batting_hand": player.get("batting_hand"), "role": player.get("playing_role"),
        "usual_position": statistics.median(positions) if positions else None, "innings_with_position": len(positions),
        "window": {"from": start, "to_before": before},
        "total": {"evidence_id": "pp:snap:total", **_line(len(faced), runs, n_out),
                  "average": round(runs / n_out, 1) if n_out and len(faced) >= LOW_SAMPLE else None,
                  "matches": len({r["match_id"] for r in balls})},
        "by_competition": by_comp,
        "last_12_months": {"evidence_id": "pp:snap:12m", "from": y1,
                           **_sum_line(last12, sum(1 for o in outs if o["match_date"] >= y1))},
        "by_phase": by_phase,
        "first_10_balls": {"evidence_id": "pp:snap:first10", "balls": first_balls, "runs": first_runs,
                           "sr": rate(first_runs, first_balls), "outs": outs_first, "innings": len(innings),
                           "note": f"outs in his first {FIRST_BALLS} balls of an innings, of all his innings"},
        "boundary_dot": {"evidence_id": "pp:snap:bdry", "balls": len(faced),
                         "fours": sum(1 for r in faced if r["is_four"]), "sixes": sum(1 for r in faced if r["is_six"]),
                         "dots": sum(1 for r in faced if r["is_batter_dot"]),
                         "boundary_pct": rate(sum(1 for r in faced if r["is_four"] or r["is_six"]), len(faced)),
                         "dot_pct": rate(sum(1 for r in faced if r["is_batter_dot"]), len(faced))},
        "t20i_opponents": opps,
        "t20i_v_full_members": {"evidence_id": "pp:snap:t20i_full", "balls": full_balls,
                                "of_t20i_balls": len(t20i),
                                "associate_balls": sum(o["balls"] for o in opps if o["associate"]),
                                "status_unknown_balls": sum(o["balls"] for o in opps if o["member_status"] == "unknown")},
    }


# ---------------------------------------------------------------- section 2: matchups

def _matchups(pid, balls, outs, lg, before, start) -> dict:
    """kind x phase with columns All / T20I / IPL. The All column also has the expected SR (same competition,
    season, kind and phase in the window) and the shrunk SR (gameplan inputs method)."""
    faced = _faced(balls)
    # his context rows for the expected SR (known kinds only), the same shape as gameplan inputs
    season_rows: dict[tuple, dict] = {}
    for r in faced:
        if r["bowl_kind"] == UNKNOWN:
            continue
        key = (r["competition_id"], r["season_key"], r["bowl_kind"], r["phase"])
        s = season_rows.setdefault(key, {"competition_id": r["competition_id"], "season_key": r["season_key"],
                                         "bowl_kind": r["bowl_kind"], "phase": r["phase"], "runs": 0, "balls": 0,
                                         "outs": 0, "dots": 0})
        s["runs"] += r["runs_batter"] or 0
        s["balls"] += 1
        s["dots"] += bool(r["is_batter_dot"])
    for o in outs:
        if o["bowler_wickets"] and o["batter_id"] == pid and o["bowl_kind"] != UNKNOWN:
            key = (o["competition_id"], o["season_key"], o["bowl_kind"], o["phase"])
            if key in season_rows:
                season_rows[key]["outs"] += 1
    srows = list(season_rows.values())
    total = gi._bat_totals(srows, lg)
    sr_index, out_index = gi._index(total, "runs"), gi._index(total, "outs")
    y1 = _years_back(before, 1)

    def cell(kind, phase, scope_id, rows, outs_n, scope):
        line = _line(len(rows), sum(r["runs_batter"] or 0 for r in rows), outs_n)
        out = {"evidence_id": f"pp:kind:{gi.kind_slug(kind)}:{phase}:{scope}", **line}
        if scope == "all" and kind != UNKNOWN:
            t = gi._bat_totals([s for s in srows if s["bowl_kind"] == kind and s["phase"] == phase], lg)
            c = gi._bat_cell(pid, kind, phase, t, sr_index, out_index, False) if t["balls"] else None
            if c and line["balls"] >= LOW_SAMPLE:
                out.update({"expected_sr": c["expected_sr"], "sr_shrunk": c["sr_shrunk"], "delta": c["delta"]})
        return out

    table = []
    for kind in (*KINDS, UNKNOWN):
        kr = [r for r in faced if r["bowl_kind"] == kind]
        if not kr and kind != UNKNOWN:
            continue
        row = {"kind": kind, "in_split": kind != UNKNOWN, "phases": []}
        for phase in PHASES:
            pr = [r for r in kr if r["phase"] == phase]
            cols = {}
            for scope, cid in SCOPES.items():
                sr_rows = [r for r in pr if cid is None or r["competition_id"] == cid]
                n_out = sum(1 for o in outs if o["bowl_kind"] == kind and o["phase"] == phase and o["bowler_wickets"]
                            and o["batter_id"] == pid and (cid is None or o["competition_id"] == cid))
                cols[scope] = cell(kind, phase, cid, sr_rows, n_out, scope)
            recent = [r for r in pr if str(r["match_date"]) >= y1]
            n_recent = sum(1 for o in outs if o["bowl_kind"] == kind and o["phase"] == phase and o["bowler_wickets"]
                           and o["batter_id"] == pid and str(o["match_date"]) >= y1)
            cols["last_12m"] = cell(kind, phase, None, recent, n_recent, "12m")
            row["phases"].append({"phase": phase, "phase_name": PHASES[phase], **cols})
        all_rows = kr
        row["total"] = _line(len(all_rows), sum(r["runs_batter"] or 0 for r in all_rows),
                             sum(1 for o in outs if o["bowl_kind"] == kind and o["bowler_wickets"]
                                 and o["batter_id"] == pid))
        last12 = [r for r in kr if str(r["match_date"]) >= y1]
        row["total_12m"] = _line(len(last12), sum(r["runs_batter"] or 0 for r in last12),
                                 sum(1 for o in outs if o["bowl_kind"] == kind and o["bowler_wickets"]
                                     and o["batter_id"] == pid and str(o["match_date"]) >= y1))
        if kind == UNKNOWN:
            row["note"] = "bowler kind not known for these balls: not in the split"
        table.append(row)
    known = sum(1 for r in faced if r["bowl_kind"] != UNKNOWN)
    t20i = [r for r in faced if r["competition_id"] == T20I]
    return {"evidence_id": "pp:matchups", "rows": table,
            "kind_known_pct": round(100.0 * known / len(faced), 1) if faced else None,
            "unknown_kind_balls": len(faced) - known,
            "columns": {"all": f"All T20 from {start}", "t20i": "T20I, same window",
                        "ipl": "IPL, same window", "last_12m": f"all T20, last 12 months (from {y1})"},
            "sr_index": round(sr_index, 3),
            "note": "expected SR = league SR for the same competition, season, bowler kind and phase in the "
                    "window; sr_shrunk = 60-ball prior toward expected SR x his SR index. Outs = bowler-credited "
                    "outs. Sample: H 120+ balls, M 60-119, L 30-59; under 30 balls: counts only.",
            "t20i_balls": len(t20i)}


# ---------------------------------------------------------------- section 3: dismissals

def _number_outs(balls: list[dict], outs: list[dict]) -> None:
    """ball_no = his balls faced in that innings up to and including the dismissal ball."""
    by_inn: dict[tuple, list[int]] = defaultdict(list)
    for r in balls:
        if r["is_ball_faced"]:
            by_inn[(r["match_id"], r["innings_no"])].append(r["k"])
    for o in outs:
        ks = by_inn.get((o["match_id"], o["innings_no"]), [])
        o["ball_no"] = sum(1 for k in ks if k <= o["k"])


def _dismissals_section(outs: list[dict], comp: dict) -> dict:
    items = []
    for i, o in enumerate(outs, start=1):
        credited = bool(o["bowler_wickets"]) and o["wicket_kind"] not in ("run out", "obstructing the field")
        items.append({"evidence_id": f"pp:out:{i}", "date": o["match_date"],
                      "competition": comp.get(o["competition_id"], str(o["competition_id"])),
                      "opponent": o["opponent"], "how": o["wicket_kind"], "bowler": o["bowler"] if credited else None,
                      "bowler_kind": o["bowl_kind"] if credited else None, "bowler_credited": credited,
                      "phase": o["phase"], "phase_name": PHASES.get(o["phase"]), "over": (o["over_no"] or 0) + 1,
                      "ball_no_in_innings": o["ball_no"], "length": o["pitch_length"], "line": o["pitch_line"]})
    credited = [d for d in items if d["bowler_credited"]]
    n = len(items)
    patterns = []
    for (kind, phase), group in Counter((d["bowler_kind"], d["phase"]) for d in credited).most_common():
        if group < PATTERN_MIN or kind in (None, UNKNOWN):
            continue
        lengths = Counter(d["length"] for d in credited if d["bowler_kind"] == kind and d["phase"] == phase
                          and d["length"])
        top = lengths.most_common(1)
        patterns.append({"kind": kind, "phase": phase, "phase_name": PHASES.get(phase), "outs": group, "of": n,
                         "top_length": top[0][0] if top else None, "top_length_outs": top[0][1] if top else 0,
                         "text": f"{group} of {n} outs to {kind} in the {PHASES.get(phase)}"
                                 + (f", {top[0][1]} of them {top[0][0].replace('_', ' ').lower()}" if top else "")})
    for kind, group in Counter(d["bowler_kind"] for d in credited).most_common():
        if group >= PATTERN_MIN and kind not in (None, UNKNOWN) and not any(p["kind"] == kind for p in patterns):
            patterns.append({"kind": kind, "phase": None, "outs": group, "of": n,
                             "text": f"{group} of {n} outs to {kind}"})
    return {"evidence_id": "pp:outs", "outs": n, "items": items,
            "by_how": dict(Counter(d["how"] for d in items).most_common()),
            "by_kind": dict(Counter(d["bowler_kind"] or "not bowler-credited" for d in items).most_common()),
            "in_first_10_balls": sum(1 for d in items if d["ball_no_in_innings"] <= FIRST_BALLS),
            "patterns": patterns,
            "note": "Dismissals are counts, never rates. A pattern line needs 3 or more outs that agree."}


# ---------------------------------------------------------------- section 4: zones

def _zones(balls: list[dict], hand: str | None) -> dict:
    faced = _faced(balls)
    wagon = [r for r in faced if r["wagon_zone"] is not None]
    out = {"evidence_id": "pp:zones", "balls_faced": len(faced), "balls_with_wagon": len(wagon)}
    for group, test in (("pace", lambda k: k in PACE_KINDS), ("spin", lambda k: k not in PACE_KINDS and k != UNKNOWN)):
        g = [r for r in wagon if test(r["bowl_kind"])]
        runs = sum(r["runs_batter"] or 0 for r in g)
        zones = []
        for z in range(1, 9):
            zr = [r for r in g if int(r["wagon_zone"]) == z]
            zruns = sum(r["runs_batter"] or 0 for r in zr)
            zones.append({"zone": z, "name": zone_name(z, hand), "balls": len(zr), "runs": zruns,
                          "sixes": sum(1 for r in zr if r["is_six"]),
                          "run_share_pct": round(100.0 * zruns / runs, 1) if runs and len(g) >= LOW_SAMPLE else None})
        top = max(zones, key=lambda z: z["runs"]) if runs else None
        out[group] = {"evidence_id": f"pp:zones:{group}", "balls": len(g), "runs": runs, "zones": zones,
                      "top_zone": top["name"] if top and len(g) >= LOW_SAMPLE else None,
                      "label": f"from {len(g)} balls with location data"}
    sixes = Counter(zone_name(r["wagon_zone"], hand) for r in wagon if r["is_six"])
    out["six_zones"] = [{"zone": k, "sixes": v} for k, v in sixes.most_common()]
    for key, values, col in (("by_length", LENGTHS, "pitch_length"), ("by_line", LINES, "pitch_line")):
        known = [r for r in faced if r[col]]
        rows = []
        for v in values:
            vr = [r for r in known if r[col] == v]
            rows.append({"evidence_id": f"pp:{key}:{v.lower()}", col.split("_")[1]: v, "balls": len(vr),
                         "runs": sum(r["runs_batter"] or 0 for r in vr),
                         "dots": sum(1 for r in vr if r["is_batter_dot"]),
                         "sr": rate(sum(r["runs_batter"] or 0 for r in vr), len(vr)),
                         "low_sample": len(vr) < LOW_SAMPLE, "sample": sample_label(len(vr))})
        out[key] = {"balls": len(known), "rows": rows, "label": f"from {len(known)} balls with location data"}
    return out


# ---------------------------------------------------------------- section 5: opponent options

def _options(wh, target_id, hand, squad: dict, lg, before, start) -> dict:
    if squad["status"] != "ok":
        return {"evidence_id": "pp:options", "status": squad["status"], "note": squad.get("note"), "bowlers": [],
                "no_data": [], "squad_size": 0}
    ids = [r["player_id"] for r in squad["rows"] if r["player_id"] is not None]
    bowl = gi._bowler_rows(wh, ids, before, start, lg) if ids else {}
    names: dict[int, dict] = {}
    vs: dict[int, dict] = {}
    if ids:
        pl, pp = gi._in("p", ids)
        names = {r["player_id"]: r for r in wh.query(
            f"SELECT player_id, scorecard_name, full_name, bowl_kind FROM core_player WHERE player_id IN ({pl})",
            pp).dicts()}
        vs = {r["bowler_id"]: r for r in wh.query(f"""
SELECT b.bowler_id, SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) AS balls, SUM(b.runs_batter) AS runs,
       SUM(CASE WHEN b.player_out_id = :t AND b.bowler_wickets > 0 THEN 1 ELSE 0 END) AS outs
FROM core_ball b WHERE b.batter_id = :t AND b.bowler_id IN ({pl}) AND NOT b.is_super_over
  AND b.match_date < :before GROUP BY b.bowler_id""", {**pp, "t": target_id, "before": before}).dicts()}
    bowlers, no_bowling = [], []
    for r in squad["rows"]:
        pid = r["player_id"]
        if pid is None:
            continue
        b = bowl.get(pid)
        info = names.get(pid, {})
        v = vs.get(pid)
        v_line = {"balls": (v or {}).get("balls") or 0, "runs": (v or {}).get("runs") or 0,
                  "outs": (v or {}).get("outs") or 0, "window": "all matches before the date"}
        if not b:
            no_bowling.append({"player_id": pid, "name": r["player"], "v_target": v_line})
            continue
        hand_row = next((h for h in b["vs_hand"] if h["hand"] == hand), None)
        pp_row = next((p for p in b["by_phase"] if p["phase"] == 1), None)
        bowlers.append({
            "evidence_id": f"pp:opt:{pid}", "player_id": pid, "name": r["player"],
            "kind": info.get("bowl_kind"), "balls": b["balls"], "wickets": b["wickets"],
            "sample": sample_label(b["balls"]), "economy": b["economy"] if b["balls"] >= LOW_SAMPLE else None,
            "v_hand": None if not hand_row else {
                "hand": hand, "balls": hand_row["balls"], "wickets": hand_row["wickets"],
                "economy": hand_row["economy"] if hand_row["balls"] >= LOW_SAMPLE else None},
            "powerplay": None if not pp_row else {
                "balls": pp_row["balls"], "wickets": pp_row["wickets"],
                "economy": pp_row["economy"] if pp_row["balls"] >= LOW_SAMPLE else None,
                "expected_economy": pp_row["expected_economy"] if pp_row["balls"] >= LOW_SAMPLE else None},
            "v_target": v_line})
    bowlers.sort(key=lambda b: -b["balls"])
    return {"evidence_id": "pp:options", "status": "ok", "team": squad["team"], "squad_size": squad["size"],
            "mapped": squad["mapped"], "bowlers": bowlers, "no_bowling": no_bowling,
            "no_data": [r["player"] for r in squad["rows"] if r["player_id"] is None],
            "note": "announced squad only; economy = runs conceded x 6 / legal balls in the window; v target = "
                    "his balls faced from that bowler, counts only"}


# ---------------------------------------------------------------- section 7: venue

def since_last_gap(rows: list[dict], years: int = GAP_YEARS) -> tuple[list[dict], int]:
    """The rows (in date order) after the last gap of more than `years` years between two matches, and how many
    earlier rows were left out. A venue window never runs across such a gap (W-28)."""
    for i in range(len(rows) - 1, 0, -1):
        d1 = datetime.date.fromisoformat(str(rows[i - 1]["match_date"])[:10])
        d2 = datetime.date.fromisoformat(str(rows[i]["match_date"])[:10])
        if (d2 - d1).days > years * 365.25:
            return rows[i:], i
    return rows, 0


def _venue(wh, venue_id, before) -> dict:
    v5 = _years_back(before, VENUE_YEARS)
    info = wh.query("SELECT name, city, country, boundary_straight_m, boundary_square_m, boundary_basis "
                    "FROM core_venue WHERE venue_id = :v", {"v": venue_id}).dicts()
    first = wh.query("""
SELECT m.match_id, m.match_date, m.competition_id, c.short_name AS competition, s.runs
FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id
JOIN competitions c ON c.competition_id = m.competition_id
WHERE m.venue_id = :v AND s.innings_no = 1 AND NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result'
  AND m.method IS NULL AND m.match_date < :before
ORDER BY m.match_date, m.match_id""", {"v": venue_id, "before": before}).dicts()

    def par(rows, eid, label):
        rows, dropped = since_last_gap(rows)
        comps = dict(Counter(r["competition"] for r in rows))
        if dropped:  # the date itself is in window_from (the model gets no dates)
            label += f", after the last gap of more than {GAP_YEARS} years"
        if len(comps) > 1:  # W-28: a mixed window always says so
            label += " (mixed competitions: " + ", ".join(f"{k} {n}" for k, n in comps.items()) + ")"
        out = {"evidence_id": eid, "label": label, "innings": len(rows),
               "average": round(sum(r["runs"] for r in rows) / len(rows), 1) if rows else None,
               "years": sorted({str(r["match_date"])[:4] for r in rows}),
               "competitions": comps, "window_from": str(rows[0]["match_date"])[:10] if rows else None}
        if dropped:
            out["gap_note"] = f"{dropped} earlier innings left out (before a gap of more than {GAP_YEARS} years)"
        # A-2 venue par line. The key has "year" in it, so the section 6 writer (_strip) does not send it.
        by_year: dict[str, list[int]] = {}
        for r in rows:
            by_year.setdefault(str(r["match_date"])[:4], []).append(r["runs"])
        out["by_year"] = [{"evidence_id": f"{eid}:{y}", "year": y, "innings": len(v),
                           "average": round(sum(v) / len(v), 1)} for y, v in sorted(by_year.items())]
        return out

    t20i = [r for r in first if r["competition_id"] == T20I]
    recent = [r for r in first if str(r["match_date"]) >= v5]
    kept, dropped = since_last_gap(recent)
    if dropped:  # the 5-year window starts after the gap: chase, pace and spin, dew use the same start
        v5 = str(kept[0]["match_date"])[:10]
    chase = wh.query("""
SELECT COUNT(*) AS results, SUM(CASE WHEN c.chase_won THEN 1 ELSE 0 END) AS chase_wins
FROM core_match_context c WHERE c.venue_id = :v AND c.chase_won IS NOT NULL AND c.match_date < :before
  AND c.match_date >= :start""", {"v": venue_id, "before": before, "start": v5}).dicts()[0]
    econ = wh.query("""
SELECT CASE WHEN b.bowl_kind IN ('right-arm pace', 'left-arm pace') THEN 'pace'
            WHEN b.bowl_kind = 'unknown' THEN 'unknown' ELSE 'spin' END AS grp,
       SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END) AS balls, SUM(b.bowler_runs) AS runs,
       SUM(b.bowler_wickets) AS wickets
FROM core_ball b WHERE b.venue_id = :v AND NOT b.is_super_over AND b.match_date < :before AND b.match_date >= :start
GROUP BY 1 ORDER BY 1""", {"v": venue_id, "before": before, "start": v5}).dicts()
    dew = wh.query("""
SELECT COUNT(*) AS night_matches, SUM(CASE WHEN d.dew_likely_inn2 THEN 1 ELSE 0 END) AS dew_likely_matches
FROM mart_dew_match d WHERE d.venue_id = :v AND d.day_night = 'night' AND d.dew_gap_inn2_mean_c IS NOT NULL
  AND d.match_date < :before AND d.match_date >= :start""", {"v": venue_id, "before": before, "start": v5}).dicts()[0]
    e = {r["grp"]: r for r in econ}
    v = info[0] if info else {}
    return {
        "evidence_id": "pp:venue", "venue_id": venue_id, **v,
        "last_match_here": str(first[-1]["match_date"]) if first else None,
        "par_t20i": par(t20i, "pp:venue:par_t20i", "first innings, T20I only"),
        "par_recent": par(recent, "pp:venue:par_5y",
                          f"first innings, all T20 competitions, last {VENUE_YEARS} years"),
        "chase": {"evidence_id": "pp:venue:chase", "results": chase["results"] or 0,
                  "chase_wins": chase["chase_wins"] or 0, "window_from": v5},
        "pace_spin": {"evidence_id": "pp:venue:pace_spin", "window_from": v5, **{
            g: {"balls": (e.get(g) or {}).get("balls") or 0, "wickets": (e.get(g) or {}).get("wickets") or 0,
                "economy": rate((e.get(g) or {}).get("runs") or 0, (e.get(g) or {}).get("balls") or 0, 6.0, 2)}
            for g in ("pace", "spin")}},
        "boundary": {"evidence_id": "pp:venue:boundary", "straight_m": v.get("boundary_straight_m"),
                     "square_m": v.get("boundary_square_m"), "basis": v.get("boundary_basis")},
        "past_reports": context.past_reports(wh, venue_id, before, "pp:venue:reports"),
        "dew": {"evidence_id": "pp:venue:dew", "label": "estimate from weather, not measured",
                "night_matches": dew["night_matches"] or 0, "dew_likely": dew["dew_likely_matches"] or 0,
                "window_from": v5},
    }


# ---------------------------------------------------------------- the pack

def build_player_pack(target_id: int, opponent_team_id: int, venue_id: int, as_of: str, *,
                      squad: dict | None = None, seasons_back: int = SEASONS_BACK,
                      wh: Warehouse | None = None) -> dict:
    """Sections 1-5, 7, 8, 9 of the player plan (9 = match reports, W-61). as_of = match date; every row is before it.
    squad: load_squad(...) output for the opponent; None reads the mapped squad file by the opponent's name."""
    started = time.monotonic()
    wh = wh or ask_warehouse()
    datetime.date.fromisoformat(as_of)  # a bad date fails here, not in SQL
    start = _years_back(as_of, seasons_back)
    player = (wh.query("SELECT * FROM core_player WHERE player_id = :p", {"p": target_id}).dicts() or [{}])[0]
    if not player:
        raise ValueError(f"no player {target_id}")
    team = (wh.query("SELECT name FROM teams WHERE team_id = :t", {"t": opponent_team_id}).dicts() or [{}])[0]
    if squad is None:
        squad = load_squad(team.get("name") or "", "T20I")
    balls = _balls(wh, target_id, as_of, start)
    outs = _dismissals(wh, target_id, as_of, start)
    _number_outs(balls, outs)
    positions = _positions(wh, target_id, as_of, start)
    lg = gi.league_rates(wh, as_of, start)
    hand = player.get("batting_hand")
    data_end = wh.query("SELECT MAX(b.match_date) FROM core_ball b WHERE b.match_date < :before",
                        {"before": as_of}).scalar()
    comp_names = {r[0]: r[1] for r in wh.query("SELECT competition_id, short_name FROM competitions").rows}
    venue_section = _venue(wh, venue_id, as_of)
    snap = _snapshot(wh, target_id, player, balls, outs, positions, as_of, start, comp_names)
    matchups = _matchups(target_id, balls, outs, lg, as_of, start)
    zones = _zones(balls, hand)
    last_ball = max((r["match_date"] for r in balls), default=None)
    gap_days = (datetime.date.fromisoformat(as_of) - datetime.date.fromisoformat(str(data_end)[:10])).days \
        if data_end else None
    unknowns = [
        "ball speed (no pace data)",
        "today's pitch",
        "his team's XI and team news on the day",
        "field settings used by this captain",
    ]
    if gap_days and gap_days > 14:
        unknowns.append(f"his matches after {data_end} (the data ends {gap_days} days before the match)")
    if matchups["unknown_kind_balls"]:
        unknowns.append(f"bowler kind for {matchups['unknown_kind_balls']} of his {snap['total']['balls']} balls")
    return {
        "kind": "player_plan_pack", "version": 1,
        "target_id": target_id, "opponent_team_id": opponent_team_id, "opponent": team.get("name"),
        "venue_id": venue_id, "as_of": as_of, "data_to": data_end, "his_last_ball": last_ball,
        "window": {"from": start, "to_before": as_of, "seasons_back": seasons_back},
        "sections": {
            "1_snapshot": snap,
            "2_matchups": matchups,
            "3_dismissals": _dismissals_section(outs, comp_names),
            "4_zones": zones,
            "5_options": _options(wh, target_id, hand, squad, lg, as_of, start),
            "7_venue": venue_section,
            "8_unknown": {"evidence_id": "pp:unknown", "items": unknowns, "data_to": data_end,
                          "gap_days": gap_days,
                          "location_balls": zones["by_length"]["balls"]},
            "9_reports": reports.match_reports(wh, target_id, opponent_team_id, team.get("name"), venue_id,
                                               venue_section.get("name"), as_of),
        },
        "rules": {"low_sample_balls": LOW_SAMPLE, "counts_only_under": LOW_SAMPLE,
                  "dismissals": "counts only", "super_overs": "not counted"},
        "source": "core_ball, ball_locations, core_player, teams, competitions, core_innings_summary, matches, "
                  "core_match_context, mart_dew_match, stg_icc_pitch_ratings, stg_pitch_report_facts, core_venue "
                  "(all rows before as_of)",
        "ms": int((time.monotonic() - started) * 1000),
    }
