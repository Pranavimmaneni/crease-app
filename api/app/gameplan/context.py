"""Match context for the game plan and the player plan (plan v3, W-16; CA-10, CA-11, CA-13).

- frame(): the competition frame of a match. A national-team opponent means a T20 International: the plan never
  uses an "IPL team" frame then, and IPL-only cells are a second view, not the match competition.
- past_reports(): ICC match-referee pitch ratings and pitch-report tags at the ground, before the date. Label:
  "past reports at this venue" (not today's pitch).
- field_templates(): suggested field templates (ref_field_templates), one per bowler group, batting hand and phase.
  Label: "field template (suggested, not this captain's data)".
- squad_ids(): player IDs of an announced squad (the mapped squad file, L's W-4), for the likely XI.
"""
from __future__ import annotations

from app.data.warehouse import Warehouse

PAST_REPORTS_LABEL = "past reports at this venue"
FIELD_TEMPLATE_LABEL = "field template (suggested, not this captain's data)"
PHASE_OF = {"pp": 1, "middle": 2, "death": 3}


def frame(wh: Warehouse, opponent_team_id: int, own_team_id: int | None = None) -> dict:
    """{'competition': 'T20I' | 'IPL', 'opponent_international': bool}. A national team on either side = T20I."""
    ids = [t for t in (opponent_team_id, own_team_id) if t is not None]
    marks = ", ".join(f":t{i}" for i in range(len(ids)))
    rows = wh.query(f"SELECT team_id, is_international FROM teams WHERE team_id IN ({marks})",
                    {f"t{i}": t for i, t in enumerate(ids)}).dicts()
    intl = {r["team_id"]: bool(r["is_international"]) for r in rows}
    t20i = any(intl.get(t) for t in ids)
    return {"competition": "T20I" if t20i else "IPL", "opponent_international": bool(intl.get(opponent_team_id))}


def past_reports(wh: Warehouse, venue_id: int, before: str, evidence_id: str = "venue:reports") -> dict:
    ratings = wh.query("""
SELECT r.match_date, r.format, r.pitch_rating, r.outfield_rating FROM stg_icc_pitch_ratings r
WHERE COALESCE(r.venue_id, r.venue_id_guess) = :v AND r.venue_link_confidence IN ('high', 'medium')
  AND NOT r.is_women AND r.match_date < :before
ORDER BY r.match_date, r.format, r.pitch_rating, r.outfield_rating""", {"v": venue_id, "before": before}).dicts()
    facts = wh.query("""
SELECT f.match_date, f.fact_type, f.value_text FROM stg_pitch_report_facts f
WHERE f.venue_id = :v AND f.pre_match_usable AND f.match_date < :before
ORDER BY f.match_date, f.fact_type, f.value_text""",
                     {"v": venue_id, "before": before}).dicts()
    return {"evidence_id": evidence_id, "label": PAST_REPORTS_LABEL,
            "icc_ratings": [{"date": str(r["match_date"])[:10], "format": r["format"], "pitch": r["pitch_rating"],
                             "outfield": r["outfield_rating"]} for r in ratings],
            "pitch_tags": [{"date": str(f["match_date"])[:10], "type": f["fact_type"], "tag": f["value_text"]}
                           for f in facts][-20:],
            "note": "ICC match-referee ratings and pitch-report tags from earlier matches here; not today's pitch"}


def field_templates(wh: Warehouse, hands: set[str] | None = None) -> list[dict]:
    """One template per (bowler group, batting hand, phase): the lowest template_id. hands limits the hands."""
    rows = wh.query("""
SELECT t.template_id, t.plan_name, t.bowler_kind_group, t.batter_hand, t.phase, t.intended_line,
       t.intended_length, t.positions FROM ref_field_templates t ORDER BY t.template_id""").dicts()
    out, seen = [], set()
    for r in rows:
        key = (r["bowler_kind_group"], r["batter_hand"], r["phase"])
        if key in seen or (hands and r["batter_hand"] not in hands):
            continue
        seen.add(key)
        out.append({"evidence_id": f"field:{r['template_id']}", "label": FIELD_TEMPLATE_LABEL,
                    "plan_name": r["plan_name"], "bowler_group": r["bowler_kind_group"], "batter_hand": r["batter_hand"],
                    "phase": PHASE_OF.get(r["phase"]), "line": r["intended_line"], "length": r["intended_length"],
                    "positions": r["positions"]})
    return out


def squad_ids(team_name: str, league: str = "T20I") -> dict | None:
    """The announced squad for a team (mapped squad file). None when the file or the team is not there."""
    from app.gameplan.player_plan import load_squad

    sq = load_squad(team_name, league)
    if sq["status"] != "ok" or not sq["rows"]:
        return None
    return {"ids": {r["player_id"] for r in sq["rows"] if r["player_id"] is not None}, "size": sq["size"],
            "unmapped": [r["player"] for r in sq["rows"] if r["player_id"] is None], "file": sq["file"]}
