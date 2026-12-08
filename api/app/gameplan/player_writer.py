"""Player plan section 6: the written plan (plan v3 W-17, D4).

The data pack (player_plan.build_player_pack, sections 1-5, 7, 8) comes from SQL; section 9 (match reports) never
goes to the model. One model call writes section 6
with the tool submit_plan: Plan A (overs 1-2), Plan B (if he starts fast), who bowls the first over at him, the
field (a labelled template) and the death overs. Every item cites evidence IDs of the pack. Code checks every
number against the cited cells (the team plan's number check), and also: no years or dates, no rate under 30 balls,
no speeds, the labels "field template" and "past reports at this venue", no IPL-team frame in a T20I, the first-over
bowler is in the announced squad, and no invented death plan when he has few death balls.

One call (no fix turn). Items that fail are dropped and listed. Fewer than MIN_ITEMS items pass: no section 6, the
page shows the pack only. The model never sees a data row: only the pack's numbers by evidence ID.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from app.gameplan.agent import _IPL_FRAME, _SPEED, _TrackedChat, cell_numbers
from app.gameplan.inputs import evidence_index
from app.gameplan.player_plan import LOW_SAMPLE
from app.gameplan.rules_plan import text_problems
from app.llm.base import ROLES, ModelError, Usage
from app.tools.base import Tool

# Sonnet medium (plan v3 section 7). Until P adds the role "player_plan" to app/llm, the team plan role is used.
ROLE = "player_plan" if "player_plan" in ROLES else "gameplan"
FALLBACK_ROLE = "gameplan_fallback"
DEADLINE_S = 60.0  # W-29: p90 at most 60 s
TYPES = ("plan_a", "plan_b", "first_over", "field", "death")
MIN_ITEMS = 3
MAX_ITEMS = 8
MAX_TEXT_CHARS = 500
MAX_WORDS = 20  # plan v4 U1: section 6 is at most 6 bullets (summary + 5 items) of at most 20 words
MAX_CITES = 8
DEATH_MIN_BALLS = LOW_SAMPLE  # under this many death balls: "not enough data", no death plan

# a year: 1990-2039, not a count ("2040 balls", "2025 runs")
_YEAR = re.compile(r"\b(199\d|20[0-3]\d)\b(?!\s*(balls?|runs?|deliveries|dots?|innings|matches))", re.I)
_RATE_WORDS = re.compile(r"\b(strike[- ]rate|SR|economy|econ|average|avg|per cent|percent)\b|%", re.I)
_NOT_ENOUGH = re.compile(r"\bnot enough (data|balls)\b", re.I)
# window and method words, not data: "in the last 3 years", "last 12 months", "first 10 balls", "overs 1-2"
_WINDOW_WORDS = re.compile(r"\blast (3|three) years\b|\blast 12 months\b|\bfirst 10 balls\b|"
                           r"\bovers? (1|2|1-2|1 and 2|1 to 2|1-6|7-15|16-20)\b", re.I)
# keys the model does not get: IDs, dates and windows (the plan has no years), and long notes
_DROP = {"player_id", "team_id", "venue_id", "target_id", "opponent_team_id", "bowling_team_id", "match_id",
         "date", "match_date", "from", "to_before", "as_of", "data_to", "his_last_ball", "window", "window_from",
         "source", "ms", "file", "fixture_id"}

RULES = """You are the analyst of {team}. Write section 6 of a plan against one batter: {player}.
The match is a T20 International unless the data says otherwise. Do not call any side an "IPL team".

You get a data pack (JSON). Each group has an "id" (an evidence ID) and its numbers. Code made every number from
ball-by-ball data before the match date.

Call submit_plan one time with:
- summary: 1 or 2 sentences.
- items, one of each type:
  - plan_a: overs 1-2 at him. Name the bowler kind with his lowest strike rate or most outs in the powerplay, the
    length with his lowest strike rate, and the zone to deny (his top run zone).
  - plan_b: if he starts fast. A second bowler kind. If the data has no answer (for example change of pace), say so.
  - first_over: the bowler from the announced squad who bowls the first over at him. Give bowler_id. Use the
    bowler's own row (economy v his hand, powerplay).
  - field: cite one field template ID and say "field template" in the text. Say which zone to cover for him.
  - death: if he has fewer than {death_min} death-overs balls, write "He has N death balls: not enough data." and
    nothing more. Do not invent a death plan.

Rules (code checks each item and drops an item that breaks one):
1. Every number in a text must be in the cells that the item cites (evidence_ids). Rounding is fine. Do not add,
   subtract or compute new numbers.
2. No years and no dates. Say "in the last 3 years" or "in the last 12 months", never a year.
3. Under {low} balls a cell has no rate: give the counts (balls, runs, outs), never a strike rate or an economy.
4. Dismissals are counts ("4 of his 32 outs").
5. A pitch fact cites the reports ID and says "past reports at this venue". The data has no ball speeds.
6. Plain words, short sentences. Each text (the summary too) at most {max_words} words."""

# Every object has additionalProperties false: strict tool use refuses the call without it (400, found by the W-29
# run on 6 Dec; before it, every player plan fell back to the data pack).
SUBMIT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "summary": {"type": "object", "additionalProperties": False, "properties": {
            "text": {"type": "string"},
            "evidence_ids": {"type": "array", "items": {"type": "string"}}},
            "required": ["text", "evidence_ids"]},
        "items": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
            "type": {"type": "string", "enum": list(TYPES)},
            "text": {"type": "string"},
            "evidence_ids": {"type": "array", "items": {"type": "string"}},
            "bowler_id": {"type": "integer", "description": "first_over only: the bowler's player_id"}},
            "required": ["type", "text", "evidence_ids"]}},
    },
    "required": ["summary", "items"],
}


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def short_text(text: str, max_words: int = MAX_WORDS) -> str:
    """The text cut to whole sentences of at most max_words words in all. When the first sentence alone is longer,
    the text stays as it is (the check then refuses it). Code checks the cut text, so a label or a name that was
    only in a cut sentence is missing and the check says so."""
    text = text.strip()
    if len(text.split()) <= max_words:
        return text
    kept, words = [], 0
    for sentence in _SENTENCE_END.split(text):
        n = len(sentence.split())
        if words + n > max_words:
            break
        kept.append(sentence)
        words += n
    return " ".join(kept) if kept else text


_DATE_VALUE = re.compile(r"^(19|20)\d\d([-/]\d\d)?")
_DATE_IN_TEXT = re.compile(r"\b(19|20)\d\d-\d\d-\d\d\b")


def _strip(x):
    """The pack for the model: evidence_id -> id, no IDs, dates, seasons or windows."""
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k == "evidence_id":
                out["id"] = v
            elif k in _DROP or k.startswith("last_match") or "date" in k or "season" in k or "year" in k:
                continue
            elif isinstance(v, str) and _DATE_VALUE.match(v):
                continue
            else:
                out[k] = _strip(v)
        return out
    if isinstance(x, list):
        return [_strip(v) for v in x]
    if isinstance(x, str):
        return _DATE_IN_TEXT.sub("the last data date", x)
    return x


def model_payload(pack: dict, field_templates: list[dict], competition: str) -> dict:
    s = pack["sections"]
    options = _strip(s["5_options"])
    for b, raw in zip(options.get("bowlers", []), s["5_options"].get("bowlers", [])):
        b["bowler_id"] = raw["player_id"]  # first_over needs it
    return {"match": {"competition": competition, "opponent": pack.get("opponent"),
                      "venue": s["7_venue"].get("name")},
            "batter": {"name": s["1_snapshot"].get("name"), "hand": s["1_snapshot"].get("batting_hand"),
                       "role": s["1_snapshot"].get("role")},
            "1_snapshot": _strip(s["1_snapshot"]), "2_matchups": _strip(s["2_matchups"]),
            "3_dismissals": _strip(s["3_dismissals"]), "4_zones": _strip(s["4_zones"]),
            "5_options": options, "7_venue": _strip(s["7_venue"]), "8_unknown": _strip(s["8_unknown"]),
            "field_templates": [_strip(f) for f in field_templates]}


class PlayerChecker:
    """Checks section 6 items against the pack and the field templates."""

    def __init__(self, pack: dict, field_templates: list[dict], competition: str = "T20I"):
        self.pack = pack
        self.index = evidence_index({"pack": pack, "field_templates": field_templates})
        self.competition = competition
        s = pack["sections"]
        self.bowlers = {b["player_id"]: b for b in s["5_options"].get("bowlers", [])}
        death = next((p for p in s["1_snapshot"].get("by_phase", []) if p.get("phase") == 3), None)
        self.death_balls = (death or {}).get("balls") or 0
        ids = {pack.get("target_id"), pack.get("opponent_team_id"), pack.get("venue_id")}
        ids |= set(self.bowlers) | {b["player_id"] for b in s["5_options"].get("no_bowling", [])}
        self.banned = {float(i) for i in ids if i is not None}

    def evidence(self, ids) -> tuple[list[dict], list[str]]:
        if not isinstance(ids, list) or not ids:
            return [], ["no evidence_ids"]
        unknown = [str(i)[:60] for i in ids if i not in self.index]
        if unknown:
            return [], [f"unknown evidence ID {', '.join(unknown[:3])}"]
        return [{"cell_id": i, "numbers": cell_numbers(self.index[i])} for i in list(dict.fromkeys(ids))[:MAX_CITES]], []

    def text(self, text, card: dict) -> list[str]:
        if not isinstance(text, str) or not text.strip():
            return ["empty text"]
        if len(text) > MAX_TEXT_CHARS:
            return [f"text longer than {MAX_TEXT_CHARS} characters"]
        if len(text.split()) > MAX_WORDS:
            return [f"at most {MAX_WORDS} words (the first sentence is longer)"]
        problems = []
        if _YEAR.search(text):
            problems.append("no years in the plan")
        problems += [p.replace("this item's evidence", "the cited cells")
                     for p in text_problems(_WINDOW_WORDS.sub(" ", text), card, self.banned)]
        if _SPEED.search(text):
            problems.append("no bowling speeds: the data has none")
        cited = [e["cell_id"] for e in card["evidence"]]
        low = text.lower()
        if any(c.endswith("reports") for c in cited) and "past report" not in low:
            problems.append('a pitch fact needs the label "past reports at this venue"')
        if any(c.startswith("field:") for c in cited) and "field template" not in low:
            problems.append('a field suggestion needs the label "field template"')
        if self.competition == "T20I" and _IPL_FRAME.search(text):
            problems.append("this is a T20 International: no IPL team frame")
        sized = [self.index[c] for c in cited if isinstance(self.index[c].get("balls"), int)]
        if sized and all(c["balls"] < LOW_SAMPLE for c in sized) and _RATE_WORDS.search(text):
            problems.append(f"under {LOW_SAMPLE} balls: give counts, not a rate")
        return problems

    def item(self, raw: dict) -> tuple[dict | None, list[str]]:
        kind = raw.get("type")
        if kind not in TYPES:
            return None, [f"unknown type {kind!r}"]
        ev, problems = self.evidence(raw.get("evidence_ids"))
        if problems:
            return None, problems
        text = short_text(raw.get("text")) if isinstance(raw.get("text"), str) else raw.get("text")
        card = {"type": kind, "text": text, "text_source": "model", "evidence": ev}
        problems = self.text(text, card)
        cited = [e["cell_id"] for e in ev]
        if kind == "first_over":
            bid = raw.get("bowler_id")
            b = self.bowlers.get(bid)
            if b is None:
                problems.append("bowler_id must be a bowler of the announced squad (section 5)")
            else:
                card["bowler_id"] = bid
                if f"pp:opt:{bid}" not in cited:
                    problems.append(f"a first_over item cites the bowler's row pp:opt:{bid}")
                if b["name"].split()[-1].lower() not in (text or "").lower():
                    problems.append(f"the text must name {b['name']}")
        if kind == "field" and not any(c.startswith("field:") for c in cited):
            problems.append("a field item cites a field template ID")
        if kind == "death" and self.death_balls < DEATH_MIN_BALLS and not _NOT_ENOUGH.search(text or ""):
            problems.append(f"he has {self.death_balls} death balls: say 'not enough data', no death plan")
        if kind in ("plan_a", "plan_b") and not any(c.startswith(("pp:kind:", "pp:by_", "pp:zones", "pp:snap",
                                                                   "pp:out")) for c in cited):
            problems.append("a plan item cites his matchup, length, zone or dismissal cells")
        return (None if problems else card), problems[:5]

    def alarms(self, text: str, evidence_ids: list[str], kind: str = "plan_a", **extra) -> list[str]:
        """The problems of one line (for tests and the eval)."""
        return self.item({"type": kind, "text": text, "evidence_ids": evidence_ids, **extra})[1]


def review(body: dict, checker: PlayerChecker) -> tuple[dict | None, list[str], list[dict]]:
    """(section 6 or None, accepted types, rejected items). One item per type: the first that passes."""
    items, accepted, rejected = [], [], []
    raw_items = body.get("items") if isinstance(body.get("items"), list) else []
    for i, raw in enumerate(raw_items[:MAX_ITEMS]):
        if not isinstance(raw, dict):
            rejected.append({"id": f"item {i + 1}", "problems": ["not an object"]})
            continue
        card, problems = checker.item(raw)
        if card is not None and card["type"] in accepted:
            problems = [f"a second {card['type']} item"]
            card = None
        if card is None:
            rejected.append({"id": f"item {i + 1} ({raw.get('type')})", "problems": problems})
        else:
            items.append(card)
            accepted.append(card["type"])
    if len(raw_items) > MAX_ITEMS:
        rejected.append({"id": f"item {MAX_ITEMS + 1}+", "problems": [f"at most {MAX_ITEMS} items"]})
    summary = None
    raw_s = body.get("summary")
    if isinstance(raw_s, dict):
        ev, problems = checker.evidence(raw_s.get("evidence_ids"))
        if not problems:
            text = short_text(raw_s.get("text")) if isinstance(raw_s.get("text"), str) else raw_s.get("text")
            summary = {"text": text, "evidence": ev}
            problems = checker.text(text, summary)
        if problems:
            rejected.append({"id": "summary", "problems": problems[:5]})
            summary = None
    else:
        rejected.append({"id": "summary", "problems": ["no summary"]})
    if len(items) < MIN_ITEMS:
        return None, accepted, rejected
    items.sort(key=lambda it: TYPES.index(it["type"]))
    missing = [t for t in TYPES if t not in accepted]
    return ({"version": 1, "writer": "model", "summary": summary, "items": items, "missing": missing,
             "note": "Code checked every number against the cited cells. Items that failed the check are left out."}
            if items else None), accepted, rejected


@dataclass
class WriteResult:
    status: str  # ok, rejected (too few items passed), no_submit, model_error
    section: dict | None = None
    accepted: list[str] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    error_kind: str | None = None
    error: str | None = None
    models: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    submitted: dict | None = None  # the model's raw submit (for the run log)
    ms: int = 0


def write_section6(pack: dict, provider, *, field_templates: list[dict], competition: str = "T20I",
                   team: str | None = None, deadline_s: float | None = DEADLINE_S) -> WriteResult:
    """One model call. provider: a Provider (wrapped by the spend slot in the route)."""
    started = time.monotonic()
    out = WriteResult("no_submit")
    checker = PlayerChecker(pack, field_templates, competition)
    tool = Tool("submit_plan", "Submit section 6 of the player plan. Code checks every number against the cited "
                               "cells.", SUBMIT_SCHEMA, lambda ctx, **body: {"received": True})
    system = [RULES.format(team=team or pack.get("opponent") or "the bowling side",
                           player=pack["sections"]["1_snapshot"].get("name"), death_min=DEATH_MIN_BALLS,
                           low=LOW_SAMPLE, max_words=MAX_WORDS)]
    user = ("Write section 6 from this data pack (JSON):\n"
            + json.dumps(model_payload(pack, field_templates, competition), default=str, separators=(",", ":")))
    deadline = time.monotonic() + deadline_s if deadline_s else None
    cancel = threading.Event()
    chats: list[_TrackedChat] = []

    def call():
        for role in (ROLE, FALLBACK_ROLE):
            chat = _TrackedChat(provider.chat(role, system=system, tools=[tool.spec()], user=user), deadline, cancel,
                                deadline_s)
            chats.append(chat)
            try:
                return chat.step()
            except ModelError as error:
                if role == FALLBACK_ROLE or not error.retryable or chat.turns > 0:
                    raise
        raise AssertionError("unreachable")

    reply = None
    try:
        if deadline is None:
            reply = call()
        else:
            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="player-plan")
            future = pool.submit(call)
            pool.shutdown(wait=False)
            try:
                reply = future.result(timeout=max(0.0, deadline - time.monotonic()))
            except FutureTimeout:
                cancel.set()
                raise ModelError(f"the plan model did not finish within {deadline_s:g} s", kind="timeout") from None
    except ModelError as error:
        out.status, out.error_kind, out.error = "model_error", error.kind, str(error)[:500]
    for chat in chats:
        out.usage.add(chat.usage)
        out.cost_usd += chat.cost_usd
        out.turns += chat.turns
        out.models += [m for m in chat.models if m not in out.models]
    if reply is not None:
        body = next((c.input for c in reply.tool_calls if c.name == "submit_plan"), None)
        if body is not None:
            out.submitted = body
            out.section, out.accepted, out.rejected = review(body, checker)
            out.status = "ok" if out.section is not None else "rejected"
    out.ms = int((time.monotonic() - started) * 1000)
    return out
