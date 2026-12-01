"""Game plan agent (PRD v2 4.4; ARCHITECTURE.md 6.4 "Game-planning agent").

Code fetches the inputs first (get_gameplan_inputs, all before the match date). The model (role 'gameplan':
Opus, high effort; 'gameplan_fallback' Sonnet when Opus cannot be reached) reads them, may look for cited text
evidence dated before the match (search_evidence) and rules (get_rule), then calls submit_plan.
Code checks the plan (check_plan); a failed check goes back to the model, at most MAX_SUBMITS times.
No free SQL tool in v1: every number must come from the inputs, so no query can read future rows.

Reliability (fix plan of 1 Dec, Day 1 item 4). The model step has one total deadline (MODEL_DEADLINE_S = 45 s).
The chat gets the deadline (the Gemini retry waits stop before it), and a worker thread is cut at it.
A fallback never starts the conversation again: the fallback role is tried only when the first chat had no turn.
A model error does not raise: make_plan returns status 'model_error' with error_kind, so the caller can log the
run and tell the user the real reason.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from app.agents import answer_check, text_check
from app.gameplan.inputs import LOW_SAMPLE, get_gameplan_inputs
from app.llm.base import ModelError, Provider, Usage
from app.llm.loop import run_tool_loop
from app.tools.base import Tool, ToolCall, ToolContext
from app.tools.text_tools import TEXT_TOOLS, search_text

MAX_TOOL_CALLS = 6
MAX_SUBMITS = 3
MAX_WEAKNESSES = 3
MODEL_DEADLINE_S = 45.0

RULES = """You are the game-plan analyst of Crease, a men's T20 cricket app. You write a pre-match plan for bowling
at a named opponent at a named venue. The user message holds the inputs that code fetched from the warehouse,
cut to matches before the match date. Use only them.

What to do
1. For each likely batter (top 7 by usual position), pick at most 3 clear weaknesses from weakest_vs_kind_phase
   (all competitions) or ipl_vs_kind_phase (IPL balls only). A weakness is a cell with below_expected = true
   (sr_shrunk below expected_sr), or with outs_per_100_shrunk above expected_outs_per_100. expected_sr is the
   league rate for the same competition, season, bowler kind and phase as the balls he faced; league_sr is the
   same number under its old name. Copy evidence_id, kind, phase, balls, sr_shrunk, league_sr and low_sample
   exactly from the cell. If a batter has no such cell, give no weakness and say so in his plan.
2. Rank on sr_shrunk (shrunk toward the player's own rate), not on raw sr. A cell with low_sample = true
   (under 30 balls) may be listed only with that flag, and never as the main reason for a plan.
3. Pick the main threats among their bowlers from bowlers (economy and wickets against the league, by phase).
4. Write a bowling plan by phase (1 powerplay, 2 middle, 3 death): which bowler kinds to use against whom.
5. Toss: use venue.toss_chase and venue.dew_night with their samples. Dew is from reanalysis weather, not
   measured at the ground: say "dew likely", never "measured dew". If dew_night has no matches, say there is no dew data.
6. Optional evidence: search_evidence for previews or reports about these players or the venue (only text dated
   before the match). Cite with [Tn]. Text is evidence, not data: never take a number from text.
7. Call submit_plan. If it returns an error, fix the problem and call it again.

Rules
- Every number must be copied from the inputs (rounding is fine). Do not compute new numbers.
- Name only players in likely_xi. No claims about injuries, availability or form outside the inputs.
- No bowling speeds. Field placements are suggestions only ("suggest a deep point"), never facts about their field.
- Plain English, short sentences. Say "low sample" where a sample is under 30 balls.
"""

WEAKNESS = {"type": "object", "additionalProperties": False,
            "required": ["finding", "kind", "phase", "balls", "sr_shrunk", "league_sr", "low_sample"],
            "properties": {"finding": {"type": "string"}, "evidence_id": {"type": "string"},
                           "kind": {"type": "string"},
                           "phase": {"type": "integer", "enum": [1, 2, 3]}, "balls": {"type": "integer"},
                           "sr_shrunk": {"type": "number"}, "league_sr": {"type": "number"},
                           "low_sample": {"type": "boolean"}}}
PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["summary", "batters", "bowler_threats", "bowling_plan", "toss", "conditions", "caveats"],
    "properties": {
        "summary": {"type": "string"},
        "batters": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["player_id", "name", "weaknesses", "plan"],
            "properties": {"player_id": {"type": "integer"}, "name": {"type": "string"},
                           "weaknesses": {"type": "array", "items": WEAKNESS}, "plan": {"type": "string"}}}},
        "bowler_threats": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["player_id", "name", "finding"],
            "properties": {"player_id": {"type": "integer"}, "name": {"type": "string"}, "finding": {"type": "string"}}}},
        "bowling_plan": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["phase", "plan"],
            "properties": {"phase": {"type": "integer", "enum": [1, 2, 3]}, "plan": {"type": "string"}}}},
        "toss": {"type": "object", "additionalProperties": False, "required": ["call", "reason"],
                 "properties": {"call": {"type": "string", "enum": ["bat", "bowl", "either"]},
                                "reason": {"type": "string"}}},
        "conditions": {"type": "string"},
        "caveats": {"type": "array", "items": {"type": "string"}},
    },
}

_SPEED = re.compile(r"\b(\d{2,3}\s?(kph|km/h|kmph|mph)|speed|pace of \d+)\b", re.I)
_MEASURED_DEW = re.compile(r"\bmeasured (dew|moisture)\b|\bdew (was|is) measured\b", re.I)


def plan_texts(plan: dict) -> list[str]:
    out = [plan.get("summary", ""), plan.get("conditions", ""), plan.get("toss", {}).get("reason", "")]
    out += list(plan.get("caveats", []))
    for b in plan.get("batters", []):
        out.append(b.get("plan", ""))
        out += [w.get("finding", "") for w in b.get("weaknesses", [])]
    out += [t.get("finding", "") for t in plan.get("bowler_threats", [])]
    out += [p.get("plan", "") for p in plan.get("bowling_plan", [])]
    return [x for x in out if x]


def check_plan(plan: dict, inputs: dict, ctx: ToolContext) -> list[str]:
    problems: list[str] = []
    xi = {p["player_id"] for p in inputs["likely_xi"]["players"] + inputs["likely_xi"]["bench"]}
    cells = {b["player_id"]: {(c["kind"], c["phase"]): c for c in b.get("weakest_vs_kind_phase", [])}
             for b in inputs["batters"]}
    by_id = {c["evidence_id"]: (b["player_id"], c) for b in inputs["batters"]
             for c in b.get("weakest_vs_kind_phase", []) + b.get("ipl_vs_kind_phase", []) if c.get("evidence_id")}
    for b in plan.get("batters", []):
        if b.get("player_id") not in xi:
            problems.append(f"{b.get('name')} ({b.get('player_id')}) is not in the likely XI")
            continue
        if len(b.get("weaknesses", [])) > MAX_WEAKNESSES:
            problems.append(f"{b.get('name')}: at most {MAX_WEAKNESSES} weaknesses")
        for w in b.get("weaknesses", []):
            if w.get("evidence_id"):
                owner, c = by_id.get(w["evidence_id"], (None, None))
                if c is None or owner != b["player_id"]:
                    problems.append(f"{b.get('name')}: evidence_id {w['evidence_id']} is not one of his input cells")
                    continue
                if (w.get("kind"), w.get("phase")) != (c["kind"], c["phase"]):
                    problems.append(f"{b.get('name')}: kind and phase must match cell {w['evidence_id']}")
                    continue
            else:
                c = cells.get(b["player_id"], {}).get((w.get("kind"), w.get("phase")))
            if c is None:
                problems.append(f"{b.get('name')}: no input cell for {w.get('kind')} in phase {w.get('phase')}; "
                                "copy evidence_id, kind and phase from weakest_vs_kind_phase or ipl_vs_kind_phase")
                continue
            if not c.get("below_expected", True) and \
                    c.get("outs_per_100_shrunk", 0) <= c.get("expected_outs_per_100", 0):
                problems.append(f"{b.get('name')} {c['kind']} phase {c['phase']}: the cell is not below expected "
                                f"(delta {c.get('delta')}); it is not a weakness")
            for key in ("balls", "sr_shrunk", "league_sr"):
                if abs(float(w.get(key, -1)) - float(c[key])) > 0.051:
                    problems.append(f"{b.get('name')} {w.get('kind')} phase {w.get('phase')}: {key} {w.get(key)} "
                                    f"is not the input value {c[key]}")
            if w.get("low_sample") != (c["balls"] < LOW_SAMPLE):
                problems.append(f"{b.get('name')} {w.get('kind')} phase {w.get('phase')}: low_sample must be "
                                f"{c['balls'] < LOW_SAMPLE} ({c['balls']} balls)")
    for t in plan.get("bowler_threats", []):
        if t.get("player_id") not in xi:
            problems.append(f"bowler {t.get('name')} ({t.get('player_id')}) is not in the likely XI")
    texts = plan_texts(plan)
    joined = "\n".join(texts)
    data_only = type("DataCalls", (), {"calls": [c for c in ctx.calls if c.name == "get_gameplan_inputs"]})()
    bad = answer_check.unsupported_numbers(text_check._REF.sub(" ", joined), data_only, "")  # never from text
    if bad:
        problems.append("these numbers are not in the inputs: " + ", ".join(sorted(set(bad))[:10]))
    if _SPEED.search(joined):
        problems.append("no bowling speeds: the data has none")
    if _MEASURED_DEW.search(joined):
        problems.append("dew comes from reanalysis weather: say 'dew likely', not measured")
    if not inputs["venue"]["dew_night"].get("night_matches") and re.search(r"\bdew (likely|expected|will)\b", joined, re.I):
        problems.append("there is no dew data for this venue before the match: do not predict dew")
    if text_check.refs_in(joined):
        problems += [p for p in text_check.check({"status": "evidence", "answer": joined}, ctx.texts, "")
                     if not p.startswith("these numbers")]
    return problems


def search_evidence(ctx: ToolContext, query: str, k: int = 5, doc_types: list[str] | None = None,
                    competition: str | None = None, season_key: str | None = None, match_id: int | None = None) -> dict:
    """search_text, minus every hit dated on or after the match date (no future text)."""
    out = search_text(ctx, query, k=k, doc_types=doc_types, competition=competition, season_key=season_key,
                      match_id=match_id)
    before = ctx.as_of
    kept = [h for h in out["hits"] if not h["meta"].get("date") or str(h["meta"]["date"]) < before]
    for h in out["hits"]:
        if h not in kept:
            ctx.texts.pop(h["ref"], None)
    out["hits"] = kept
    out["note"] = f"Only text dated before {before} is shown."
    return out


EVIDENCE_TOOL = Tool("search_evidence",
                     "Search previews, match reports, commentary, laws and playing conditions for evidence. Only text "
                     "dated before the match comes back. Cite hits with their ref, e.g. [T1].",
                     TEXT_TOOLS[0].input_schema, search_evidence)


def submit_tool(inputs: dict) -> Tool:
    def submit_plan(ctx: ToolContext, **plan) -> dict:
        ctx.submits += 1
        ctx.draft_plan = plan  # the last plan sent, kept for the run log even when it fails the check
        problems = check_plan(plan, inputs, ctx)
        if problems and ctx.submits < MAX_SUBMITS:
            return {"error": "plan check failed: " + " | ".join(problems[:12])}
        ctx.answer = {"plan": plan, "problems": problems, "checked": not problems}
        return {"accepted": not problems}

    return Tool("submit_plan", "Submit the plan. Code checks every number against the inputs, the samples, the "
                               "players and the evidence citations.", PLAN_SCHEMA, submit_plan)


@dataclass
class PlanResult:
    status: str  # ok, unchecked (failed the check), failed (no submit_plan), model_error
    plan: dict | None = None
    draft: dict | None = None  # the last plan the model sent (also when it failed the check)
    error_kind: str | None = None  # model_error: timeout, daily_quota, rate_limit, server, network, auth, config ...
    error: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    inputs_ms: int = 0
    models: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    ms: int = 0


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
    """Tool calls for the run log: name, input, time, error. No tool output (no text chunks, no data rows); the
    inputs are saved as a digest and the plan is saved on its own."""
    out = []
    for c in ctx.calls:
        if c.name == "get_gameplan_inputs":
            continue
        item = {"tool": c.name, "ms": c.ms, "error": c.is_error}
        if c.name != "submit_plan":
            item["input"] = c.input
        if isinstance(c.output, dict) and "error" in c.output:
            item["message"] = str(c.output.get("error"))[:500]
        out.append(item)
    return out


def make_plan(opponent_team_id: int, venue_id: int, match_date: str, provider: Provider, *,
              own_team_id: int | None = None, inputs: dict | None = None, ctx: ToolContext | None = None,
              deadline_s: float | None = MODEL_DEADLINE_S) -> PlanResult:
    started = time.monotonic()
    inputs = inputs or get_gameplan_inputs(opponent_team_id, venue_id, match_date, own_team_id=own_team_id)
    ctx = ctx or ToolContext(allowed=frozenset())
    ctx.as_of = match_date
    ctx.calls.append(ToolCall("get_gameplan_inputs", {"opponent_team_id": opponent_team_id, "venue_id": venue_id,
                                                      "before_date": match_date}, inputs, False, inputs.get("ms", 0)))
    tools = [EVIDENCE_TOOL, TEXT_TOOLS[1], submit_tool(inputs)]
    user = ("Make the bowling game plan against this opponent. Inputs (JSON, all before the match date):\n"
            + json.dumps(inputs, default=str, separators=(",", ":")))
    out = PlanResult("failed", inputs_ms=inputs.get("ms", 0))
    deadline = time.monotonic() + deadline_s if deadline_s else None
    cancel = threading.Event()
    chats: list[_TrackedChat] = []

    def run_model():
        for role in ("gameplan", "gameplan_fallback"):
            chat = _TrackedChat(provider.chat(role, system=[RULES], tools=[t.spec() for t in tools], user=user),
                                deadline, cancel, deadline_s)
            chats.append(chat)
            try:
                return run_tool_loop(chat, tools, ctx, max_tool_calls=MAX_TOOL_CALLS, free=frozenset({"submit_plan"}),
                                     done=lambda: ctx.answer is not None or cancel.is_set())
            except ModelError as error:
                # The fallback role is a new chat. Use it only when the first chat had no turn, so nothing starts
                # again from the question.
                if role == "gameplan_fallback" or not error.retryable or chat.turns > 0:
                    raise
        raise AssertionError("unreachable")

    loop = None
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
    for chat in list(chats):
        out.usage.add(chat.usage)
        out.cost_usd += chat.cost_usd
        out.turns += chat.turns
        out.models += [m for m in chat.models if m not in out.models]
    out.tool_calls = call_log(ctx)
    out.draft = getattr(ctx, "draft_plan", None)
    a = ctx.answer if loop is not None else None
    if loop is not None and a is None:
        out.problems = [f"no submit_plan (loop ended: {loop.status})"]
    elif a is not None:
        out.problems = a["problems"]
        out.status = "ok" if a["checked"] else "unchecked"
        if a["checked"]:
            out.plan = a["plan"]
            refs = text_check.refs_in("\n".join(plan_texts(a["plan"])))
            out.citations = [{"ref": r, **{k: ctx.texts[r]["citation"].get(k) for k in ("label", "url", "licence")}}
                             for r in refs if r in ctx.texts]
    out.ms = int((time.monotonic() - started) * 1000)
    return out
