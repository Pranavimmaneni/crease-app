"""Game plan agent (PRD v2 4.4). Since 5 Dec 2026 (owner's decision) the model writes the whole plan.

1. Code fetches the inputs (get_gameplan_inputs, all before the match date). Every input group has an evidence ID.
2. Code builds the rules plan (rules_plan.build_rules_plan). It is the fallback, and it fills a gap the model leaves.
3. The model (role 'gameplan'; 'gameplan_fallback' only when the first chat had no turn) reads all the inputs
   (model_payload: likely XI, every batter cell, form, dismissals, bowlers by phase and by batting hand, my bowlers,
   the venue record) and writes the plan with submit_plan: a summary and the items it thinks matter, in its own
   order. Each item has a type (toss, conditions, phase, weakness, threat), a text and the evidence IDs it uses.
   It has no other tool: no search and no SQL.
4. Code checks every item (check_item). An item is kept only if each cited evidence ID exists, every number in the
   text is a number of its cited cells (rounding is fine), no number is an ID or a year, there is no date, and a
   batter or bowler item names its player and cites that player's cell. A weakness item must cite a cell where the
   batter is below the expected rate (or say "no clear weakness"); a threat item a cell where the bowler is under
   the expected economy. The first submit with a problem gets the problems back for one corrected submit.
5. The plan is used when MIN_ITEMS or more items pass. A missing toss, conditions or phase item is filled from the
   rules plan (text_source 'rules'). With fewer items, the user gets the rules plan (status 'rejected').

Analyst mode (switch agent_gameplan_analyst; Pranav 5 Dec 2026, collab/SPEC_agentic_analyst.md). The model also
gets the `ask` tool (app/analyst/core.py): it writes its own questions (who is in form, how each batter gets out,
match-ups with our bowlers, records at this ground), asks them through Ask, and cites the answers (A1, A2 ...) in
the plan. The number check treats an answer like a cell. Longer deadline (ANALYST_DEADLINE_S) and more turns.

Reliability. One total deadline (MODEL_DEADLINE_S); a worker thread is cut at it. If a checked plan was already
submitted when the deadline comes, that plan is used. A model error does not raise: make_plan returns status
'model_error' with error_kind, and the plan is the rules plan. With no provider (no model key) make_plan returns
the rules plan with status 'rules'.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from app.analyst import core as analyst
from app.gameplan.inputs import evidence_index, get_gameplan_inputs
from app.gameplan.rules_plan import banned_numbers, build_rules_plan, text_problems, weak_reason
from app.llm.base import ModelError, Provider, Usage
from app.llm.loop import run_tool_loop
from app.tools.base import Tool, ToolCall, ToolContext

MODEL_DEADLINE_S = 120.0  # was 90 s; the 5 Dec smoke test took 83 s with one fix turn (Pranav: fix it)
MAX_TEXT_CHARS = 600
MAX_SUMMARY_CHARS = 800
MAX_ITEMS = 30
MAX_CITES = 8
MIN_ITEMS = 4  # fewer checked model items than this: the rules plan is shown instead
MAX_SUBMITS = 2
MAX_TURNS = 5
ANALYST_DEADLINE_S = 240.0
ANALYST_MAX_TURNS = 14
ANALYST_ASK_CALLS = 6  # ask calls (each 1-4 questions); the question budget is analyst.MAX_QUESTIONS
TYPES = ("toss", "conditions", "phase", "weakness", "threat")
REQUIRED = ("toss", "conditions")  # filled from the rules plan when the model has none that passes

RULES_TEMPLATE = """You are the analyst of {team}. You write the pre-match T20 bowling and match plan against one
opponent at one ground, for Crease, a men's T20 cricket app. A coach reads it before the match.

You get the data as JSON. Each group has an "id" (its evidence ID). The data covers the 3 seasons before the match
date, all T20 competitions, plus IPL-only cells where the batter has enough IPL balls.{frame_line}
- batters: their likely XI in batting order. "cells" = the batter against one bowler kind in one phase:
  sr_shrunk = strike rate pulled toward his own level with a 60-ball prior (call it "adjusted strike rate");
  expected_sr = the league rate for the same competition, season, bowler kind and phase; delta = sr_shrunk minus
  expected_sr (negative = weaker than expected); outs_per_100_shrunk against expected_outs_per_100; dot_pct;
  scope all or ipl; low_sample = under 30 balls. Also form (last 5 and 10 innings, last 365 days) and dismissal modes.
- bowlers: their main bowlers, economy by phase against expected_economy, and by batting hand.
- own_bowlers (only when the user picked their own team): your bowlers by phase.
- venue: par first innings and phase averages, toss and chase results, dew in night matches (dew comes from
  reanalysis weather: say "dew likely", never "measured dew"). venue.past_reports (id venue:reports): ICC pitch
  ratings and pitch-report tags from earlier matches here, not today's pitch.
- field_templates: suggested fields (one per bowler group, batting hand and phase). They are templates, not this
  captain's data.
Phases: 1 = powerplay, 2 = middle overs, 3 = death overs. Write the phase as a word, never as a number.

Write the whole plan. You decide what matters most and the order. A complete plan has:
- summary: 2-4 sentences, the main idea of the plan (how to bowl at them and the toss call).
- one toss item ("call": bat or bowl) and one conditions item (par score and what the ground means for the plan);
- one phase item for each phase (1, 2 and 3): which bowler kinds to use ("kinds", at most 2) and against whom; with
  own_bowlers, name your bowlers for it;
- weakness items for the batters who matter, most important first (at most 3 per batter). If a top-order batter has
  no weak cell with 30 or more balls, you may write one item that says "no clear weakness";
- threat items for their bowlers who are clearly better than expected.

Rules (code checks every item; an item that breaks a rule is thrown away)
- Every item and the summary cite the evidence IDs they use ("evidence_ids"). Put the main cell first.
- Use only numbers that are in the cited cells. Rounding is fine. Do not add, subtract, compare or compute numbers,
  and do not write counts of your own ("three batters", "top 2"): write those as words without numbers.
- Never write a player, team or venue ID, a date or a year.
- A weakness or threat item sets "player_id" and names the player. Its first cited cell is that player's own cell:
  for a weakness, a cell where he is below expected (delta below 0, or outs above expected), unless the text says
  "no clear weakness"; for a threat, a phase cell where his economy is under expected.
- Prefer cells with 30 or more balls. If you use a low-sample cell, say the sample is small.
- No bowling speeds, injuries or team news: the data has none of these.
- A pitch fact cites venue:reports and the text says "past reports at this venue". Never say it is today's pitch.
- A field suggestion cites its field template ID (field:...) and the text says "field template".
- Plain English, short sentences, active voice. Each item text at most 600 characters.

Call submit_plan once with the whole plan. If code finds problems, it sends them back: fix them and call
submit_plan again with the whole plan (one more time only). Do not write anything else.
"""

T20I_LINE = """
This match is a T20 International. The match competition is T20I. Cells with scope ipl hold IPL balls only: use
them only as a second view, and do not frame either side as a franchise side."""


def rules_text(competition: str = "IPL", own_team: str | None = None) -> str:
    """The system rules for one match. A T20I plan has no IPL frame (plan v3 W-16, CA-10)."""
    if competition == "T20I":
        return RULES_TEMPLATE.format(team=own_team or "the national side that plays them", frame_line=T20I_LINE)
    return RULES_TEMPLATE.format(team=own_team or "an IPL team", frame_line="")


RULES = rules_text("IPL")  # the IPL frame (old name, kept for readers)

ANALYST_RULES = """You can also ask questions (tool `ask`) before you write the plan. Work like an analyst:
1. Read the data. Pick the batters and bowlers who matter most: in form, high strike rate, wicket takers.
2. Decide what you still need to know to beat them, and ask it. Good questions: how a key batter gets out and
   against which bowler kind; his record at this ground or against our named bowlers; their bowlers' records in
   the death overs this season; how teams have won here when batting first or chasing.
3. Write the plan from the data and the answers. A plan point that uses an answer cites its ID (A1, A2 ...); a
   weakness or threat may cite an answer about that player first instead of a cell.
Ask only what changes the plan. Do not ask what the data above already shows.
"""

ITEM_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["type", "text", "evidence_ids"],
    "properties": {
        "type": {"type": "string", "enum": list(TYPES)},
        "text": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "player_id": {"type": "integer", "description": "weakness and threat items: the player"},
        "phase": {"type": "integer", "enum": [1, 2, 3], "description": "phase items"},
        "kinds": {"type": "array", "items": {"type": "string"}, "description": "phase items: bowler kinds to use"},
        "call": {"type": "string", "enum": ["bat", "bowl"], "description": "toss item"},
    },
}
SUBMIT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["summary", "items"],
    "properties": {
        "summary": {"type": "object", "additionalProperties": False, "required": ["text", "evidence_ids"],
                    "properties": {"text": {"type": "string"},
                                   "evidence_ids": {"type": "array", "items": {"type": "string"}}}},
        "items": {"type": "array", "items": ITEM_SCHEMA},
    },
}

_SPEED = re.compile(r"\b(\d{2,3}\s?(kph|km/h|kmph|mph)|speed|pace of \d+)\b", re.I)
_MEASURED_DEW = re.compile(r"\bmeasured (dew|moisture)\b|\bdew (was|is) measured\b", re.I)
_IPL_FRAME = re.compile(r"\bIPL\s+(team|side|franchise)s?\b", re.I)
_NO_WEAKNESS = re.compile(r"\bno (clear |obvious |real )?weak(ness|nesses|\s+spot|\s+point)\b", re.I)

# Keys the model and the cards do not need: old names of the same values, IDs and dates.
_HIDDEN = {"league_sr", "league_outs_per_100", "gap", "league_economy", "player_id", "team_id", "venue_id",
           "evidence_id", "dismissals_evidence_id", "as_of", "before_date", "from", "to_before", "last_played"}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def cell_numbers(d: dict) -> dict:
    """The numbers one evidence group holds, by name: its own numbers, and the numbers of nested rows that have no
    evidence ID of their own (dismissal modes, the venue window). Nested cells with their own ID are left out."""
    out: dict = {}
    for k, v in d.items():
        if k in _HIDDEN:
            continue
        if _num(v):
            out[k] = v
        elif isinstance(v, dict) and "evidence_id" not in v:
            out.update({f"{k} {k2}": v2 for k2, v2 in v.items() if _num(v2) and k2 not in _HIDDEN})
        elif isinstance(v, list):
            for i, e in enumerate(v):
                if isinstance(e, dict) and "evidence_id" not in e:
                    label = e.get("kind") or e.get("hand") or e.get("name") or str(i + 1)
                    out.update({(label if k2 == "n" else f"{label} {k2}"): v2 for k2, v2 in e.items()
                                if _num(v2) and k2 not in _HIDDEN})
    return out


def _cell(c: dict | None) -> dict | None:
    if not c:
        return None
    return {"id": c["evidence_id"], **{k: v for k, v in c.items()
                                       if k not in _HIDDEN and k not in ("phase_name", "below_expected", "prior_sr")
                                       and not isinstance(v, (list, dict))}}


def _bowler(w: dict) -> dict:
    return {"player_id": w["player_id"], "name": w.get("name"), "kind": w.get("bowl_kind"), "id": w["evidence_id"],
            "balls": w.get("balls"), "wickets": w.get("wickets"), "economy": w.get("economy"),
            "by_phase": [_cell(p) for p in w.get("by_phase", [])],
            "vs_hand": [_cell(h) for h in w.get("vs_hand", [])]}


def model_payload(inputs: dict, labels: dict | None = None) -> dict:
    """Everything the model may use, compact: each group with its evidence ID and its numbers (no data rows)."""
    labels = labels or {}
    xi = inputs["likely_xi"]
    batters = []
    for b in inputs["batters"]:
        batters.append({
            "player_id": b["player_id"], "name": b.get("name"), "position": b.get("usual_position"),
            "hand": b.get("batting_hand"), "id": b["evidence_id"], "balls": b.get("balls"), "runs": b.get("runs"),
            "outs": b.get("outs"), "sr": b.get("sr"),
            "cells": [_cell(c) for c in (b.get("weakest_vs_kind_phase") or []) + (b.get("ipl_vs_kind_phase") or [])],
            "form": _cell(b.get("form")),
            "dismissals": {"id": b.get("dismissals_evidence_id"), "modes": b.get("dismissal_modes", [])}
            if b.get("dismissals_evidence_id") else None})
    v = inputs["venue"]
    venue = {"id": v["evidence_id"], "name": v.get("name"), "city": v.get("city"),
             "boundary_straight_m": v.get("boundary_straight_m"), "boundary_square_m": v.get("boundary_square_m"),
             "window": {k: (v.get("window") or {}).get(k) for k in ("seasons", "innings", "widened")},
             "first_innings": _cell(v.get("first_innings")), "toss": _cell(v.get("toss_chase")),
             "dew": {**(_cell(v.get("dew_night")) or {}), "note": (v.get("dew_night") or {}).get("note")}}
    pr = v.get("past_reports")
    if pr:
        venue["past_reports"] = {"id": pr["evidence_id"], "label": pr["label"], "icc_ratings": pr["icc_ratings"],
                                 "pitch_tags": pr["pitch_tags"]}
    out = {"match": {"opponent": labels.get("opponent"), "venue": labels.get("venue") or v.get("name"),
                     "own_team": labels.get("own_team")},
           "likely_xi": {"id": xi["evidence_id"], "label": xi.get("label"), "squad_source": xi.get("squad_source"),
                         "bench": [p.get("name") for p in xi.get("bench", [])]},
           "batters": batters, "bowlers": [_bowler(w) for w in inputs.get("bowlers", [])], "venue": venue,
           "field_templates": [{"id": f["evidence_id"], **{k: f[k] for k in ("label", "plan_name", "bowler_group",
                                                                              "batter_hand", "phase", "line", "length",
                                                                              "positions")}}
                               for f in inputs.get("field_templates", [])]}
    competition = labels.get("competition") or (inputs.get("frame") or {}).get("competition")
    if competition:
        out["match"]["competition"] = competition
    if inputs.get("own"):
        out["own_bowlers"] = [_bowler(w) for w in inputs["own"].get("bowlers", [])]
    return out


def player_names(inputs: dict) -> dict[int, str]:
    out: dict[int, str] = {}
    for p in inputs.get("batters", []) + inputs.get("bowlers", []):
        if p.get("name"):
            out[p["player_id"]] = p["name"]
    return out


def _kinds(inputs: dict) -> set[str]:
    out = set()
    for b in inputs.get("batters", []):
        out |= {c["kind"] for c in (b.get("weakest_vs_kind_phase") or []) + (b.get("ipl_vs_kind_phase") or [])}
    for w in inputs.get("bowlers", []) + ((inputs.get("own") or {}).get("bowlers") or []):
        out |= {p["kind"] for p in w.get("by_phase", []) if p.get("kind")}
    return {k.lower() for k in out if k}


class Checker:
    """Checks one submitted plan against the inputs. Builds the cards of the items that pass."""

    def __init__(self, inputs: dict, sources: analyst.Sources | None = None):
        self.inputs = inputs
        self.sources = sources
        self.index = evidence_index(inputs)
        self.banned = banned_numbers(inputs)
        self.names = player_names(inputs)
        self.batter_ids = {b["player_id"] for b in inputs.get("batters", [])}
        self.bowler_ids = {w["player_id"] for w in inputs.get("bowlers", [])}
        self.kinds = _kinds(inputs)
        self.competition = (inputs.get("frame") or {}).get("competition") or "IPL"

    def evidence(self, ids) -> tuple[list[dict], list[str]]:
        if not isinstance(ids, list) or not ids:
            return [], ["no evidence_ids"]
        unknown = [str(i)[:60] for i in ids if i not in self.index and self.answer(i) is None]
        if unknown:
            return [], [f"unknown evidence ID {', '.join(unknown[:3])}"]
        seen = list(dict.fromkeys(ids))[:MAX_CITES]
        out = []
        for i in seen:
            a = self.answer(i)
            out.append({"cell_id": i, "numbers": a["numbers"], "question": a["question"], "answer": a.get("text")}
                       if a is not None else {"cell_id": i, "numbers": cell_numbers(self.index[i])})
        return out, []

    def answer(self, sid) -> dict | None:
        """An answered question (A1 ...) that the plan may cite. A refused or failed question gives no numbers."""
        if self.sources is None or not analyst.is_answer_id(sid):
            return None
        a = self.sources.get(sid)
        return a if a is not None and a.get("status") in ("answered", "no_rows") else None

    def text(self, text, card: dict, limit: int) -> list[str]:
        if not isinstance(text, str) or not text.strip():
            return ["empty text"]
        if len(text) > limit:
            return [f"text longer than {limit} characters"]
        problems = [p.replace("this item's evidence", "the cited cells") for p in text_problems(text, card, self.banned)]
        if _SPEED.search(text):
            problems.append("no bowling speeds: the data has none")
        if _MEASURED_DEW.search(text):
            problems.append("dew comes from reanalysis weather: say 'dew likely', not measured")
        cited = [e["cell_id"] for e in card.get("evidence", [])]
        low = text.lower()
        if any(c.endswith("reports") for c in cited) and "past report" not in low:
            problems.append('a pitch fact needs the label "past reports at this venue"')
        if any(c.startswith("field:") for c in cited) and "field template" not in low:
            problems.append('a field suggestion needs the label "field template"')
        if self.competition == "T20I" and _IPL_FRAME.search(text):
            problems.append("this is a T20 International: no IPL team frame")
        return problems

    def item(self, raw: dict, n: int) -> tuple[dict | None, list[str]]:
        kind = raw.get("type")
        if kind not in TYPES:
            return None, [f"unknown type {kind!r}"]
        ev, problems = self.evidence(raw.get("evidence_ids"))
        if problems:
            return None, problems
        card = {"id": f"{kind}:{n}", "type": kind, "text": (raw.get("text") or "").strip(), "text_source": "model",
                "evidence": ev,
                "low_sample": any(bool(self.index.get(e["cell_id"], {}).get("low_sample")) for e in ev)}
        problems = self.text(raw.get("text"), card, MAX_TEXT_CHARS)
        first = self.index.get(ev[0]["cell_id"], {})
        first_answer = self.answer(ev[0]["cell_id"])
        pid = raw.get("player_id")
        if kind in ("weakness", "threat"):
            mine = self.batter_ids if kind == "weakness" else self.bowler_ids
            if pid not in mine:
                problems.append(f"player_id must be one of their {'batters' if kind == 'weakness' else 'bowlers'}")
            else:
                card["player_id"] = pid
                name = self.names.get(pid)
                if name and name.split()[-1].lower() not in card["text"].lower():
                    problems.append(f"the text must name {name}")
                prefix = f"bat:{pid}:" if kind == "weakness" else f"bowl:{pid}:"
                if first_answer is not None:
                    said = f"{first_answer['question']} {first_answer.get('text') or ''}".lower()
                    if name and name.split()[-1].lower() not in said:
                        problems.append(f"the first cited answer must be about {name}")
                    elif kind == "weakness" and _NO_WEAKNESS.search(card["text"]):
                        card["no_clear_weakness"] = True
                elif not (ev[0]["cell_id"].startswith(prefix) or ev[0]["cell_id"] == prefix[:-1]):
                    problems.append(f"the first evidence ID must be one of this player's cells ({prefix}...)")
                elif kind == "weakness":
                    if _NO_WEAKNESS.search(card["text"]):
                        card["no_clear_weakness"] = True
                    elif "kind" in first:
                        slow = _num(first.get("delta")) and first["delta"] < 0
                        out = (_num(first.get("outs_per_100_shrunk")) and _num(first.get("expected_outs_per_100"))
                               and first["outs_per_100_shrunk"] > first["expected_outs_per_100"])
                        if not (slow or out):
                            problems.append("a weakness needs a first cell where he is below expected "
                                            "(delta below 0 or outs above expected)")
                        else:
                            s, o = weak_reason(first)
                            card["rule"] = "both" if s and o else "out" if o else "slow"
                    else:
                        problems.append("a weakness needs a bowler-kind and phase cell first")
                elif not (_num(first.get("delta")) and first["delta"] < 0):
                    problems.append("a threat needs a first cell where his economy is under expected")
        if kind == "phase":
            kinds = [str(k).strip().lower() for k in raw.get("kinds") or []]
            if raw.get("phase") not in (1, 2, 3):
                problems.append("a phase item needs phase 1, 2 or 3")
            elif not kinds or len(kinds) > 2 or any(k not in self.kinds for k in kinds):
                problems.append(f"kinds must be 1 or 2 of: {', '.join(sorted(self.kinds))}")
            else:
                card["phase"], card["kinds"] = raw["phase"], kinds
        if kind == "toss":
            if raw.get("call") not in ("bat", "bowl"):
                problems.append("a toss item needs call bat or bowl")
            elif not {"venue:toss", "venue:dew"} & {e["cell_id"] for e in ev}:
                problems.append("a toss item cites venue:toss or venue:dew")
            else:
                card["call"] = raw["call"]
        if kind == "conditions" and not any(e["cell_id"].startswith("venue:") for e in ev):
            problems.append("a conditions item cites a venue cell")
        return (None if problems else card), problems[:5]

    def summary(self, raw) -> tuple[dict | None, list[str]]:
        if not isinstance(raw, dict):
            return None, ["no summary"]
        ev, problems = self.evidence(raw.get("evidence_ids"))
        if problems:
            return None, problems
        card = {"text": (raw.get("text") or "").strip(), "evidence": ev}
        problems = self.text(raw.get("text"), card, MAX_SUMMARY_CHARS)
        return (None if problems else card), problems[:5]


@dataclass
class Review:
    plan: dict | None  # the plan to show when this submit is used (None: too few items passed)
    accepted: list[str]
    rejected: list[dict]
    summary_ok: bool

    @property
    def usable(self) -> bool:
        return self.plan is not None

    @property
    def clean(self) -> bool:
        return self.usable and not self.rejected and self.summary_ok


def review_plan(body: dict, inputs: dict, rules: dict, checker: Checker | None = None) -> Review:
    """Check a submitted plan. Items that pass become cards in the model's order; a missing toss, conditions or
    phase item is filled from the rules plan. Fewer than MIN_ITEMS passing items: Review.plan is None."""
    checker = checker or Checker(inputs)
    items, accepted, rejected, n = [], [], [], {}
    raw_items = body.get("items") if isinstance(body.get("items"), list) else []
    for i, raw in enumerate(raw_items[:MAX_ITEMS]):
        if not isinstance(raw, dict):
            rejected.append({"id": f"item {i + 1}", "problems": ["not an object"]})
            continue
        kind = raw.get("type")
        n[kind] = n.get(kind, 0) + 1
        card, problems = checker.item(raw, n[kind])
        if card is None:
            who = checker.names.get(raw.get("player_id")) if raw.get("player_id") is not None else None
            rejected.append({"id": f"item {i + 1} ({kind}{', ' + who if who else ''})", "problems": problems})
        else:
            items.append(card)
            accepted.append(card["id"])
    if len(raw_items) > MAX_ITEMS:
        rejected.append({"id": f"item {MAX_ITEMS + 1}+", "problems": [f"at most {MAX_ITEMS} items"]})
    summary, s_problems = checker.summary(body.get("summary"))
    if s_problems:
        rejected.append({"id": "summary", "problems": s_problems})
    if len(items) < MIN_ITEMS:
        return Review(None, accepted, rejected, summary is not None)
    have = {it["type"] for it in items}
    phases = {it.get("phase") for it in items if it["type"] == "phase"}
    filled = [it for it in rules["items"] if (it["type"] in REQUIRED and it["type"] not in have)
              or (it["type"] == "phase" and it.get("phase") not in phases)]
    counts: dict[str, int] = {}
    for it in items + filled:
        counts[it["type"]] = counts.get(it["type"], 0) + 1
    plan = {"version": 3, "writer": "model", "source": "mixed" if filled else "model", "summary": summary,
            "questions": checker.sources.public() if checker.sources is not None else [],
            "items": items + filled, "counts": counts, "filled_from_rules": [it["id"] for it in filled],
            "top_order": rules.get("top_order"), "xi_label": rules.get("xi_label"),
            "thresholds": rules.get("thresholds")}
    return Review(plan, accepted, rejected, summary is not None)


def _problem_list(r: Review) -> list[str]:
    return [f"{x['id']}: {'; '.join(x['problems'])}" for x in r.rejected]


def submit_tool(inputs: dict, rules: dict, state: dict, sources: analyst.Sources | None = None,
                emit=None) -> Tool:
    checker = Checker(inputs, sources)

    def submit_plan(ctx: ToolContext, **body) -> dict:
        ctx.submits += 1
        emit and emit({"stage": "checking", "submit": ctx.submits})
        r = review_plan(body, inputs, rules, checker)
        best = state.get("best")
        if r.usable and (best is None or len(r.accepted) >= len(best.accepted)):
            state["best"] = r
        state["last"] = r
        if r.clean or ctx.submits >= MAX_SUBMITS:
            ctx.answer = {"final": True}
            return {"received": True, "items_kept": len(r.accepted), "items_rejected": len(r.rejected)}
        msg = (f"{len(r.accepted)} items passed; " + (f"the plan needs at least {MIN_ITEMS}. " if not r.usable else "")
               + "Fix the problems below and call submit_plan again with the whole plan. This is your last submit.")
        return {"items_kept": len(r.accepted), "problems": _problem_list(r)[:30], "message": msg}

    return Tool("submit_plan", "Submit the whole game plan: a summary and the items, each with the evidence IDs it "
                               "uses. Code checks every number against the cited cells.", SUBMIT_SCHEMA, submit_plan)


@dataclass
class PlanResult:
    # rules (no model), ok (the model's plan passed), rejected (too few model items passed),
    # no_submit (the model ended without submit_plan), model_error
    status: str
    plan: dict | None = None  # always the plan to show: the model's checked plan, or the rules plan
    rules_plan: dict | None = None
    accepted: list[str] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    error_kind: str | None = None  # model_error: timeout, daily_quota, rate_limit, server, network, auth, config ...
    error: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    inputs_ms: int = 0
    models: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    submits: int = 0
    questions: list[dict] = field(default_factory=list)  # analyst mode: every question and its answer
    ms: int = 0

    @property
    def model_used(self) -> bool:
        return self.status == "ok"


class _TrackedChat:
    """Wraps a provider chat. Counts turns, usage and models even when a later turn fails. Gives the chat the
    deadline and turns off its restart-from-the-question fallback. No new turn after the deadline or a cancel."""

    def __init__(self, chat, deadline: float | None, cancel: threading.Event, deadline_s: float | None):
        self.chat, self.deadline, self.cancel, self.deadline_s = chat, deadline, cancel, deadline_s
        self.turns, self.usage, self.cost_usd, self.models = 0, Usage(), 0.0, []
        for name, value in (("deadline", deadline), ("allow_restart", False)):
            try:
                setattr(chat, name, value)
            except AttributeError:
                pass

    def step(self):
        if self.cancel.is_set() or (self.deadline is not None and time.monotonic() >= self.deadline):
            raise ModelError(f"the plan model did not finish within {self.deadline_s:g} s", kind="timeout")
        reply = self.chat.step()
        self.turns += 1
        self.usage.add(reply.usage)
        self.cost_usd += reply.cost_usd
        if reply.model and reply.model not in self.models:
            self.models.append(reply.model)
        return reply

    def add_tool_results(self, results):
        self.chat.add_tool_results(results)


def call_log(ctx: ToolContext) -> list[dict]:
    """Tool calls for the run log: name, time, error, the submitted plan (short model text) and the problems."""
    out = []
    for c in ctx.calls:
        if c.name == "get_gameplan_inputs":
            continue
        item = {"tool": c.name, "ms": c.ms, "error": c.is_error, "input": c.input}
        if isinstance(c.output, dict):
            if "error" in c.output:
                item["message"] = str(c.output.get("error"))[:500]
            if c.output.get("problems"):
                item["problems"] = c.output["problems"]
        out.append(item)
    return out


def make_plan(opponent_team_id: int, venue_id: int, match_date: str, provider: Provider | None, *,
              own_team_id: int | None = None, inputs: dict | None = None, ctx: ToolContext | None = None,
              deadline_s: float | None = MODEL_DEADLINE_S, labels: dict | None = None, analyst_mode: bool = False,
              emit=None, budget: analyst.Budget | None = None, slot=None) -> PlanResult:
    started = time.monotonic()
    inputs = inputs or get_gameplan_inputs(opponent_team_id, venue_id, match_date, own_team_id=own_team_id)
    rules = build_rules_plan(inputs)
    out = PlanResult("rules", plan=rules, rules_plan=rules, inputs_ms=inputs.get("ms", 0))
    if provider is None:
        out.ms = int((time.monotonic() - started) * 1000)
        return out
    ctx = ctx or ToolContext(allowed=frozenset())
    ctx.as_of = match_date
    ctx.calls.append(ToolCall("get_gameplan_inputs", {"opponent_team_id": opponent_team_id, "venue_id": venue_id,
                                                      "before_date": match_date}, {"ms": inputs.get("ms")}, False,
                              inputs.get("ms", 0)))
    state: dict = {}
    cancel = threading.Event()
    sources = analyst.Sources() if analyst_mode else None
    budget = budget or analyst.Budget(slot=slot)
    tools = [submit_tool(inputs, rules, state, sources, emit)]
    competition = (labels or {}).get("competition") or (inputs.get("frame") or {}).get("competition") or "IPL"
    system = [rules_text(competition, (labels or {}).get("own_team"))]
    if analyst_mode:
        as_of = match_date if match_date <= _data_end() else None
        tools.insert(0, analyst.ask_tool(provider, sources, budget, emit, as_of=as_of, cancel=cancel))
        system += [ANALYST_RULES, analyst.ASK_RULES.format(max_questions=budget.max_questions)]
    user = ("Write the game plan from this data (JSON):\n"
            + json.dumps(model_payload(inputs, labels), default=str, separators=(",", ":")))
    deadline = time.monotonic() + deadline_s if deadline_s else None
    chats: list[_TrackedChat] = []

    def run_model():
        for role in ("gameplan", "gameplan_fallback"):
            chat = _TrackedChat(provider.chat(role, system=system, tools=[t.spec() for t in tools], user=user),
                                deadline, cancel, deadline_s)
            chats.append(chat)
            try:
                return run_tool_loop(chat, tools, ctx, max_tool_calls=ANALYST_ASK_CALLS if analyst_mode else 0,
                                     free=frozenset({"submit_plan"}),
                                     done=lambda: ctx.answer is not None or cancel.is_set(),
                                     max_turns=ANALYST_MAX_TURNS if analyst_mode else MAX_TURNS)
            except ModelError as error:
                # The fallback role is a new chat. Use it only when the first chat had no turn, so nothing starts
                # again from the question.
                if role == "gameplan_fallback" or not error.retryable or chat.turns > 0:
                    raise
        raise AssertionError("unreachable")

    loop, late = None, None
    try:
        if deadline is None:
            loop = run_model()
        else:
            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gameplan")
            future = pool.submit(run_model)
            pool.shutdown(wait=False)  # never wait for a slow model call here; the thread stops at its next turn
            try:
                loop = future.result(timeout=max(0.0, deadline - time.monotonic()))
            except FutureTimeout:
                cancel.set()
                raise ModelError(f"the plan model did not finish within {deadline_s:g} s", kind="timeout") from None
    except ModelError as error:
        out.status, out.error_kind, out.error = "model_error", error.kind, str(error)[:500]
        late = error
    for chat in list(chats):
        out.usage.add(chat.usage)
        out.cost_usd += chat.cost_usd
        out.turns += chat.turns
        out.models += [m for m in chat.models if m not in out.models]
    if analyst_mode:  # the sub-questions cost money too
        out.usage.add(budget.usage)
        out.cost_usd += budget.usd
        out.models += [m for m in budget.models if m not in out.models]
        out.questions = sources.public()
    out.tool_calls = call_log(ctx)
    out.submits = ctx.submits
    best, last = state.get("best"), state.get("last")
    if best is not None:
        # a checked plan was submitted: use it, also when the fix turn failed or was cut at the deadline
        out.status, out.error_kind, out.error = "ok", None, None
        out.plan, out.accepted, out.rejected = best.plan, best.accepted, best.rejected
        out.problems = _problem_list(best)
        if late is not None:
            out.problems.append(f"the fix turn did not finish ({late.kind}): the first checked plan is used")
    elif last is not None:
        out.status, out.error_kind, out.error = "rejected", None, None
        out.accepted, out.rejected = last.accepted, last.rejected
        out.problems = [f"only {len(last.accepted)} items passed (the plan needs {MIN_ITEMS})"] + _problem_list(last)
    elif loop is not None:
        out.status = "no_submit"
        out.problems = [f"no submit_plan (loop ended: {loop.status})"]
    out.ms = int((time.monotonic() - started) * 1000)
    return out


def _data_end() -> str:
    """The last match date in the warehouse: a plan for a later date needs no date limit on its questions."""
    try:
        from app.agents.stats_agent import data_end_date
        return str(data_end_date())[:10]
    except Exception:  # noqa: BLE001
        return "9999-12-31"
