"""Game plan agent (PRD v2 4.4; fix plan of 1 Dec, Day 2 item 6 "Change the model's role").

1. Code fetches the inputs (get_gameplan_inputs, all before the match date).
2. Code builds the whole plan from rules (rules_plan.build_rules_plan). This plan is always complete.
3. The model (role 'gameplan'; 'gameplan_fallback' only when the first chat had no turn) may only rewrite the
   text of each item. It gets the items (id, type, text, the item's own evidence numbers) and calls submit_texts
   once with {id, text} pairs. It has no other tool: no search and no SQL.
4. Code checks each rewrite (check_rewrite). A text is kept only if every number in it is one of that item's own
   evidence numbers, no number is an ID or a year, it has no date, and it names the item's player. A failed item
   keeps its rules text (text_source 'rules').

Reliability (Day 1 item 4, kept). The model step has one total deadline (MODEL_DEADLINE_S = 45 s); a worker thread
is cut at it. A model error does not raise: make_plan returns status 'model_error' with error_kind, and the plan is
the rules plan. With no provider (no model key) make_plan returns the rules plan with status 'rules'.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from app.gameplan.inputs import get_gameplan_inputs
from app.gameplan.rules_plan import banned_numbers, build_rules_plan, text_problems
from app.llm.base import ModelError, Provider, Usage
from app.llm.loop import run_tool_loop
from app.tools.base import Tool, ToolCall, ToolContext

MODEL_DEADLINE_S = 45.0
MAX_TEXT_CHARS = 600
MAX_TURNS = 3

RULES = """You edit the text of a pre-match T20 bowling plan for Crease, a men's T20 cricket app.
Code already wrote the plan from data. Each item has an id, a type, a text and its evidence numbers.
Your job: rewrite each text so a coach can read it fast. Plain English, short sentences, active voice.

Rules (code checks every text; a text that breaks a rule is thrown away and the old text is kept)
- Use only numbers from that item's own "numbers". Rounding is fine. Do not add, compute or compare numbers.
- Never write a player, team or venue ID, a date or a year. Do not write numbers from other items.
- Keep the player's name, the bowler kind and the phase. Keep the meaning: do not make a claim stronger.
- "Shrunk strike rate" is the batter's rate pulled toward his own level; you may call it "adjusted strike rate".
- Dew comes from reanalysis weather: say "dew likely", never "measured dew". No bowling speeds.
- Do not add field settings, injuries or team news.

Call submit_texts once with every item: {"items": [{"id": ..., "text": ...}, ...]}. Do not write anything else.
"""

SUBMIT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
                 "properties": {"items": {"type": "array", "items": {
                     "type": "object", "additionalProperties": False, "required": ["id", "text"],
                     "properties": {"id": {"type": "string"}, "text": {"type": "string"}}}}}}

_SPEED = re.compile(r"\b(\d{2,3}\s?(kph|km/h|kmph|mph)|speed|pace of \d+)\b", re.I)
_MEASURED_DEW = re.compile(r"\bmeasured (dew|moisture)\b|\bdew (was|is) measured\b", re.I)


def model_payload(plan: dict) -> list[dict]:
    """What the model sees: each item's id, type, text and evidence numbers (no cell IDs, no data rows)."""
    return [{"id": it["id"], "type": it["type"], "text": it["text"], "low_sample": it["low_sample"],
             "numbers": [e["numbers"] for e in it["evidence"]]} for it in plan["items"]]


def player_names(inputs: dict) -> dict[int, str]:
    out: dict[int, str] = {}
    for p in inputs.get("batters", []) + inputs.get("bowlers", []):
        if p.get("name"):
            out[p["player_id"]] = p["name"]
    return out


def check_rewrite(item: dict, text, banned: set[float], names: dict[int, str]) -> list[str]:
    """Problems with one model text for one item (empty list = accepted)."""
    if not isinstance(text, str) or not text.strip():
        return ["empty text"]
    if len(text) > MAX_TEXT_CHARS:
        return [f"text longer than {MAX_TEXT_CHARS} characters"]
    problems = text_problems(text, item, banned)
    if _SPEED.search(text):
        problems.append("no bowling speeds: the data has none")
    if _MEASURED_DEW.search(text):
        problems.append("dew comes from reanalysis weather, not measured")
    name = names.get(item.get("player_id"))
    if name:
        last = name.split()[-1].lower()
        if last not in text.lower():
            problems.append(f"the text must name {name}")
    return problems


def apply_rewrites(plan: dict, pairs, inputs: dict) -> tuple[dict, list[str], list[dict]]:
    """Merge the model's {id, text} pairs into a copy of the rules plan. Returns (plan, accepted ids, rejected)."""
    banned, names = banned_numbers(inputs), player_names(inputs)
    by_id = {it["id"]: it for it in plan["items"]}
    new: dict[str, str] = {}
    rejected: list[dict] = []
    for p in pairs if isinstance(pairs, list) else []:
        pid = p.get("id") if isinstance(p, dict) else None
        if pid not in by_id:
            rejected.append({"id": str(pid)[:60], "problems": ["unknown item id"]})
            continue
        if pid in new:
            continue
        problems = check_rewrite(by_id[pid], p.get("text"), banned, names)
        if problems:
            rejected.append({"id": pid, "problems": problems[:5]})
        else:
            new[pid] = p["text"].strip()
    items = []
    for it in plan["items"]:
        it = dict(it)
        if it["id"] in new:
            it["text"], it["text_source"] = new[it["id"]], "model"
        items.append(it)
    source = "rules" if not new else "model" if len(new) == len(items) else "mixed"
    return {**plan, "items": items, "source": source}, sorted(new), rejected


def submit_tool() -> Tool:
    def submit_texts(ctx: ToolContext, **body) -> dict:
        ctx.submits += 1
        if ctx.answer is None:  # one submit only: the first one is used
            ctx.answer = {"items": body.get("items", [])}
        return {"received": len(body.get("items", []))}

    return Tool("submit_texts", "Submit the rewritten text of every plan item as {id, text} pairs. Code checks "
                                "every number against the item's own evidence numbers.", SUBMIT_SCHEMA, submit_texts)


@dataclass
class PlanResult:
    # rules (no model), ok (1+ model texts kept), rejected (model texts all failed the check),
    # no_submit (the model ended without submit_texts), model_error
    status: str
    plan: dict | None = None  # always the plan to show: rules text, with the accepted model texts merged in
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
    """Tool calls for the run log: name, time, error, and the submitted pairs (they are short model text)."""
    out = []
    for c in ctx.calls:
        if c.name == "get_gameplan_inputs":
            continue
        item = {"tool": c.name, "ms": c.ms, "error": c.is_error, "input": c.input}
        if isinstance(c.output, dict) and "error" in c.output:
            item["message"] = str(c.output.get("error"))[:500]
        out.append(item)
    return out


def make_plan(opponent_team_id: int, venue_id: int, match_date: str, provider: Provider | None, *,
              own_team_id: int | None = None, inputs: dict | None = None, ctx: ToolContext | None = None,
              deadline_s: float | None = MODEL_DEADLINE_S) -> PlanResult:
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
    tools = [submit_tool()]
    user = ("Rewrite the text of each plan item. Items (JSON):\n"
            + json.dumps(model_payload(rules), default=str, separators=(",", ":")))
    deadline = time.monotonic() + deadline_s if deadline_s else None
    cancel = threading.Event()
    chats: list[_TrackedChat] = []

    def run_model():
        for role in ("gameplan", "gameplan_fallback"):
            chat = _TrackedChat(provider.chat(role, system=[RULES], tools=[t.spec() for t in tools], user=user),
                                deadline, cancel, deadline_s)
            chats.append(chat)
            try:
                return run_tool_loop(chat, tools, ctx, max_tool_calls=0, free=frozenset({"submit_texts"}),
                                     done=lambda: ctx.answer is not None or cancel.is_set(), max_turns=MAX_TURNS)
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
    a = ctx.answer if loop is not None else None
    if loop is not None and a is None:
        out.status = "no_submit"
        out.problems = [f"no submit_texts (loop ended: {loop.status})"]
    elif a is not None:
        out.plan, out.accepted, out.rejected = apply_rewrites(rules, a["items"], inputs)
        out.status = "ok" if out.accepted else "rejected"
        out.problems = [f"{r['id']}: {'; '.join(r['problems'])}" for r in out.rejected]
    out.ms = int((time.monotonic() - started) * 1000)
    return out
