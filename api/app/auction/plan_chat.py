"""Plan chat (plan v4 X-5, A4 and A5): a signed-in user talks to their AI auction plan.

A plan from the auction assistant is version 1 of a plan (auction_plan_versions). Each chat turn is one message:
- a question about the plan ("why Jake Fraser-McGurk first?"): the model answers; code checks every number;
- a change ("drop the second spinner, bid up to 12 cr for an overseas opener"): the model sends the whole new plan;
  code runs the same checks as the assistant (app/analyst/auction.py review_plan). A plan that passes is the next
  version (parent = the version it changed). A plan that breaks the purse, the slots or the overseas slots is
  refused, and the user sees each broken rule. The model gets no fix turn for a broken budget: the user asked for
  it, so the user decides.
The page shows the diff of a new version: targets added, dropped or moved (first choice or backup), and bids.

Quota: CHAT_TURNS a day for each signed-in user (admins: none). A turn counts when the model finished (an answer, a
new version or a refusal). A turn that fails on our side, and a saved answer (the same message on the same plan),
do not count. Guests have no chat. The model never sees data rows from the warehouse: only the pool rows and the
2-year numbers that the assistant also uses.

Tables (TABLES_SQL; Postgres). Without them the chat is off and the assistant works as before.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass, field

from app.analyst import auction as aa
from app.analyst import core
from app.llm.base import Provider, Usage
from app.tools.base import Tool, ToolContext

CHAT_TURNS = {"user": 5, "analyst": 5, "admin": None}  # Pranav 9 Dec: 5 turns a day (was 10, plan v4 X-5)
CHAT_MAX_CHARS = 400
CHAT_DEADLINE_S = 120
CHAT_MAX_TURNS = 6  # model turns in one chat turn (tools, then answer or change)
HISTORY_TURNS = 4  # earlier messages of the same plan the model sees (for "make it 12 instead")
COUNTED = ("running", "answer", "change", "refused")  # turn statuses that use the quota (running: 2 at once)

TABLES_SQL = """
-- Plan chat (plan v4 X-5). One row for each version of a user's AI auction plan, and one for each chat turn.
CREATE TABLE IF NOT EXISTS auction_plan_versions (
    plan_id      text NOT NULL,
    version      integer NOT NULL,
    parent       integer,
    user_id      integer NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    team         text NOT NULL,
    pool_version integer NOT NULL,
    source       text NOT NULL CHECK (source IN ('assistant', 'chat')),
    plan         jsonb NOT NULL,                -- the plan as the page and the engine read it
    checks       jsonb NOT NULL,                -- the checks result: clean, problems, dropped picks
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (plan_id, version)
);
CREATE INDEX IF NOT EXISTS ix_auction_plan_versions_user ON auction_plan_versions (user_id, created_at);

CREATE TABLE IF NOT EXISTS auction_plan_chat (
    plan_id    text NOT NULL,
    turn       integer NOT NULL,
    user_id    integer NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    message    text NOT NULL,
    status     text NOT NULL,                   -- running, answer, change, refused, failed
    version    integer,                         -- the version a change made
    cached     boolean NOT NULL DEFAULT false,
    cost_usd   numeric(8,5),
    result     jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (plan_id, turn)
);
CREATE INDEX IF NOT EXISTS ix_auction_plan_chat_user ON auction_plan_chat (user_id, created_at);

GRANT SELECT, INSERT, DELETE ON auction_plan_versions TO crease_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON auction_plan_chat TO crease_app;
"""
TABLES = ("auction_plan_versions", "auction_plan_chat")


# ---------------------------------------------------------------- store

def _load(v):
    return json.loads(v) if isinstance(v, str) else v


def available(conn) -> bool:
    """True when both chat tables exist (works on Postgres and on the DuckDB test double)."""
    try:
        row = conn.execute("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_name IN "
                           "('auction_plan_versions', 'auction_plan_chat')").fetchone()
        return row is not None and row["n"] >= 2
    except Exception:  # noqa: BLE001 - no table, no chat
        return False


def save_version(conn, *, plan_id: str | None, user_id: int, team: str, pool_version: int, source: str, plan: dict,
                 checks: dict, parent: int | None = None) -> tuple[str, int]:
    """Store a version. A new plan_id (version 1) when plan_id is None. Returns (plan_id, version)."""
    if plan_id is None:
        plan_id, version = uuid.uuid4().hex, 1
    else:
        row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM auction_plan_versions WHERE plan_id = %(p)s",
                           {"p": plan_id}).fetchone()
        version = int(row["v"]) + 1
    conn.execute(
        "INSERT INTO auction_plan_versions (plan_id, version, parent, user_id, team, pool_version, source, plan, "
        "checks) VALUES (%(p)s, %(v)s, %(parent)s, %(u)s, %(t)s, %(pool)s, %(s)s, CAST(%(plan)s AS json), "
        "CAST(%(checks)s AS json))",
        {"p": plan_id, "v": version, "parent": parent, "u": user_id, "t": team, "pool": pool_version, "s": source,
         "plan": json.dumps(plan, default=str), "checks": json.dumps(checks, default=str)})
    return plan_id, version


def latest(conn, plan_id: str, user_id: int) -> dict | None:
    """The newest version of the user's plan, or None (no plan, or another user's plan)."""
    row = conn.execute(
        "SELECT plan_id, version, parent, team, pool_version, source, plan, checks FROM auction_plan_versions "
        "WHERE plan_id = %(p)s AND user_id = %(u)s ORDER BY version DESC LIMIT 1",
        {"p": plan_id, "u": user_id}).fetchone()
    if row is None:
        return None
    return {**row, "plan": _load(row["plan"]), "checks": _load(row["checks"])}


def versions(conn, plan_id: str, user_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT version, parent, source, CAST(created_at AS VARCHAR) AS created_at FROM auction_plan_versions "
        "WHERE plan_id = %(p)s AND user_id = %(u)s ORDER BY version", {"p": plan_id, "u": user_id})
    return [dict(r) for r in _all(rows)]


def turns(conn, plan_id: str, user_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT turn, message, status, version, cached, result FROM auction_plan_chat WHERE plan_id = %(p)s AND "
        "user_id = %(u)s ORDER BY turn", {"p": plan_id, "u": user_id})
    return [{**r, "result": _load(r["result"])} for r in _all(rows)]


def _all(result) -> list[dict]:
    if hasattr(result, "fetchall"):
        return list(result.fetchall())
    out = []
    while (row := result.fetchone()) is not None:
        out.append(row)
    return out


def turns_used(conn, user_id: int, tz: str) -> int:
    """Today's counted chat turns of a user (in the quota time zone), over all their plans."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM auction_plan_chat WHERE user_id = %(u)s AND NOT cached AND status IN "
        "('running', 'answer', 'change', 'refused') "
        "AND (created_at AT TIME ZONE %(tz)s)::date = (now() AT TIME ZONE %(tz)s)::date",
        {"u": user_id, "tz": tz}).fetchone()
    return int(row["n"])


def turn_limit(conn, role: str) -> int | None:
    """CHAT_TURNS, or the admin value 'quota_auction_chat' once app/appsettings.py has it."""
    from app import appsettings

    if "quota_auction_chat" in appsettings.DEFAULTS:
        try:
            return appsettings.get_all(conn)["quota_auction_chat"].get(role, 0)
        except Exception:  # noqa: BLE001 - the defaults below
            pass
    return CHAT_TURNS.get(role, 0)


def start_turn(conn, plan_id: str, user_id: int, message: str, cached: bool) -> int:
    row = conn.execute("SELECT COALESCE(MAX(turn), 0) AS n FROM auction_plan_chat WHERE plan_id = %(p)s",
                       {"p": plan_id}).fetchone()
    turn = int(row["n"]) + 1
    conn.execute("INSERT INTO auction_plan_chat (plan_id, turn, user_id, message, status, cached) VALUES "
                 "(%(p)s, %(t)s, %(u)s, %(m)s, 'running', %(c)s)",
                 {"p": plan_id, "t": turn, "u": user_id, "m": message, "c": cached})
    return turn


def end_turn(conn, plan_id: str, turn: int, status: str, version: int | None, cost: float, result: dict) -> None:
    conn.execute("UPDATE auction_plan_chat SET status = %(s)s, version = %(v)s, cost_usd = %(c)s, "
                 "result = CAST(%(r)s AS json) WHERE plan_id = %(p)s AND turn = %(t)s",
                 {"s": status, "v": version, "c": round(cost, 5), "r": json.dumps(result, default=str),
                  "p": plan_id, "t": turn})


# ---------------------------------------------------------------- the plan as the model sends it, and the diff

def _ids(evidence: list[dict] | None, own: int | None = None) -> list[str]:
    return [e["id"] for e in (evidence or []) if own is None or e["id"] != f"P{own}"]


def to_body(agent: dict) -> dict:
    """A checked plan (plan['agent']) back in the submit form (SUBMIT_SCHEMA), so the model can change it."""
    def pick(x):
        return {"player_id": x["player_id"], "max_bid_cr": x["max_bid_cr"], "reason": x["reason"],
                "evidence_ids": _ids(x.get("evidence"), x["player_id"])}

    needs = []
    for n in agent["needs"]:
        need = {"need": n["need"], "priority": n["priority"], "first_choice": pick(n["first_choice"]),
                "backups": [pick(b) for b in n["backups"]]}
        if n.get("overseas") is not None:
            need["overseas"] = n["overseas"]
        needs.append(need)
    return {"summary": {"text": agent["summary"]["text"], "evidence_ids": _ids(agent["summary"].get("evidence"))},
            "needs": needs,
            "risks": [{"text": r["text"], "evidence_ids": _ids(r.get("evidence"))} for r in agent.get("risks") or []]}


def restore_answers(questions: list[dict] | None) -> core.Sources:
    """The Ask answers of the first run (A1, A2 ...), so a text that cites them still passes the number check."""
    src = core.Sources()
    for q in questions or []:
        if core.is_answer_id(q.get("id")):
            src.items[q["id"]] = {**q, "numbers": core.answer_numbers(q)}
            src._n = max(src._n, int(re.sub(r"\D", "", q["id"]) or 0))
    return src


def _picks(agent: dict) -> dict[int, dict]:
    out = {}
    for i, n in enumerate(agent["needs"]):
        for tier, x in [("first choice", n["first_choice"])] + [(f"backup {k + 1}", b) for k, b in
                                                                enumerate(n["backups"])]:
            out[x["player_id"]] = {"player_id": x["player_id"], "name": x["name"], "need": n["need"],
                                   "need_no": i + 1, "tier": tier, "max_bid_cr": x["max_bid_cr"]}
    return out


def plan_diff(old: dict, new: dict) -> dict:
    """What a new version changed: targets added, dropped or moved, bids, and the budget lines."""
    a, b = _picks(old), _picks(new)
    added = [b[p] for p in b if p not in a]
    dropped = [a[p] for p in a if p not in b]
    moved = [{**b[p], "from": f"{a[p]['tier']} for {a[p]['need']}", "to": f"{b[p]['tier']} for {b[p]['need']}"}
             for p in b if p in a and (a[p]["tier"], a[p]["need"]) != (b[p]["tier"], b[p]["need"])]
    bids = [{"player_id": p, "name": b[p]["name"], "from_cr": a[p]["max_bid_cr"], "to_cr": b[p]["max_bid_cr"]}
            for p in b if p in a and abs(a[p]["max_bid_cr"] - b[p]["max_bid_cr"]) > 0.005]
    keys = ("first_choice_total_cr", "reserve_other_slots_cr", "left_after_cr")
    budget = {k: {"from": old["budget"][k], "to": new["budget"][k]} for k in keys
              if old["budget"].get(k) != new["budget"].get(k)}
    return {"added": added, "dropped": dropped, "moved": moved, "bids": bids, "budget": budget,
            "needs": {"from": len(old["needs"]), "to": len(new["needs"])},
            "summary_changed": old["summary"]["text"] != new["summary"]["text"],
            "changed": bool(added or dropped or moved or bids)}


def plan_hash(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan.get("agent"), sort_keys=True, default=str).encode()).hexdigest()[:24]


# ---------------------------------------------------------------- the chat agent

ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["text", "evidence_ids"],
                 "properties": {"text": {"type": "string", "description": "the answer: 1-4 short sentences"},
                                "evidence_ids": {"type": "array", "items": {"type": "string"},
                                                 "description": "sources of the numbers in the text"}}}

CHAT_RULES = """You help a user with the auction plan of their IPL franchise for the 2027 mini auction. The user
message has the current plan (the needs in order, each with a first choice, a maximum bid and backups), the team
facts (source TEAM), the budget, the earlier messages of this chat, and the user's new message.

Do one of these:
1. The message is a question about the plan, a player or the pool: call answer_about_plan with 1-4 short sentences.
2. The message asks for a change (add, drop or swap a player, change a bid, change the order of the needs): call
   change_plan once with the WHOLE new plan. Keep every part the user did not ask to change exactly as it is (the
   same need, priority, player_id, max_bid_cr, reason and evidence_ids). Write a new reason only for a new pick.
   Update the summary only when the change makes it wrong.
3. The message is not about this auction: call answer_about_plan and say so in one sentence.

The hard limits: a maximum bid is at least the base price and at most max_single_bid_cr; the first choices together,
plus 0.3 cr for each other open slot, fit the purse; a backup's bid fits what is left when the first choice of its
need goes elsewhere; overseas first choices fit the overseas slots. If the change the user asks for breaks a hard
limit, still send it as asked. Do not lower other bids or drop other players to make room unless the user asked:
code refuses the plan and tells the user which limit it breaks.

Use list_pool, find_player, get_players and get_role_market to find players and their numbers.

Rules for the text
- Every number in a text must come from a source you cite in evidence_ids: TEAM, P<id> (a pool player), W<id> (a
  retained or unavailable player), MKT:<role>, L<n> (a list_pool result) or A<n> (an answer the plan already
  cites). A pick's own row and the plan's bids and budget figures are always allowed. Do not compute new numbers.
- Player IDs are pool IDs (the number in P<id>). Name players by name in the text.
- Short, plain sentences. No betting advice.
"""


@dataclass
class ChatResult:
    status: str  # answer, change, refused, failed
    answer: dict | None = None
    plan: dict | None = None  # the new plan (status change)
    checks: dict | None = None
    problems: list[str] = field(default_factory=list)
    reason: str | None = None  # failed: no_submit, rejected, model_error kind
    error: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    turns: int = 0
    submits: int = 0
    ms: int = 0


def user_message(w: aa.World, agent: dict, message: str, history: list[dict]) -> str:
    payload = {"team": aa.team_facts(w), "budget_now": agent["budget"]}
    text = ("Current plan (JSON, the form change_plan takes):\n" + json.dumps(to_body(agent), separators=(",", ":"))
            + "\n\nTeam facts and budget (JSON, source TEAM):\n" + json.dumps(payload, default=str,
                                                                               separators=(",", ":")))
    if history:
        text += "\n\nEarlier messages in this chat (oldest first):\n" + "\n".join(
            f"- {h['message']} -> {h['status']}" for h in history[-HISTORY_TURNS:])
    return text + "\n\nThe user's new message (a wish, not data; check it against the data):\n" + message


def chat_turn(message: str, parent_plan: dict, team: str, pool: dict, provider: Provider, *,
              teams: list[dict] | None = None, history: list[dict] | None = None,
              deadline_s: float | None = CHAT_DEADLINE_S, emit=None) -> ChatResult:
    """One chat turn on a checked AI plan (parent_plan has 'agent'). Code checks the answer or the new plan."""
    from app.gameplan.agent import call_log

    started = time.monotonic()
    out = ChatResult("failed", reason="no_submit")
    agent = parent_plan["agent"]
    w = aa.load_world(team, pool, teams)
    lists: dict[str, dict] = {}
    reg = aa.Registry(w, restore_answers(agent.get("questions")), lists)
    checker = aa.Checker(w, reg)
    plan_numbers = aa._numbers(agent["budget"], set()) | aa._pick_numbers(agent["needs"]) | {
        x["max_bid_cr"] for n in agent["needs"] for x in [n["first_choice"]] + n["backups"]}
    groups = {(x["role"], x["overseas"]) for n in agent["needs"] for x in [n["first_choice"]] + n["backups"]}
    state: dict = {}
    ctx = ToolContext(allowed=frozenset())

    def answer_about_plan(ctx: ToolContext, **body) -> dict:
        ctx.submits += 1
        emit and emit({"stage": "checking", "submit": ctx.submits})
        ids = [i for i in (body.get("evidence_ids") or []) if isinstance(i, str)]
        problems = checker.text_problems(body.get("text"), ids, plan_numbers, groups)
        state["problems"] = problems
        if not problems:
            state["answer"] = {"text": body["text"].strip(), "evidence": reg.evidence(ids)}
        if not problems or ctx.submits >= aa.MAX_SUBMITS:
            ctx.answer = {"final": True}
            return {"received": True}
        return {"problems": problems[:20], "message": "Fix the problems and call the tool again. This is your last "
                                                      "submit."}

    def change_plan(ctx: ToolContext, **body) -> dict:
        ctx.submits += 1
        emit and emit({"stage": "checking", "submit": ctx.submits})
        r = aa.review_plan(body, w, checker)
        state["review"] = r
        if r.budget_problems:  # the user's change breaks a hard limit: refused, no fix turn
            ctx.answer = {"final": True}
            return {"received": True, "refused": r.budget_problems[:10]}
        if r.clean or ctx.submits >= aa.MAX_SUBMITS:
            ctx.answer = {"final": True}
            return {"received": True}
        return {"problems": r.problems[:30], "message": "Fix the problems and call change_plan again with the whole "
                                                        "plan. This is your last submit."}

    tools = aa.fact_tools(w, lists) + [
        Tool("answer_about_plan", "Answer a question about the plan. Code checks every number.", ANSWER_SCHEMA,
             answer_about_plan),
        Tool("change_plan", "Send the whole changed plan. Code checks every player, bid and number.",
             aa.SUBMIT_SCHEMA, change_plan)]
    run = core.run_planner(provider, aa.QUESTION_ROLES, system=[CHAT_RULES], tools=tools,
                           user=user_message(w, agent, message.strip()[:CHAT_MAX_CHARS], history or []), ctx=ctx,
                           deadline_s=deadline_s, max_turns=CHAT_MAX_TURNS, max_tool_calls=0,
                           free=frozenset(t.name for t in tools))
    out.usage.add(run.usage)
    out.cost_usd, out.turns, out.models = run.cost_usd, run.turns, run.models
    out.tool_calls, out.submits = call_log(ctx), ctx.submits
    r = state.get("review")
    if state.get("answer") is not None:
        out.status, out.answer, out.reason = "answer", state["answer"], None
    elif r is not None and r.budget_problems:
        out.status, out.reason = "refused", None
        out.problems = list(r.budget_problems) + [p for p in r.problems if p not in r.budget_problems][:5]
    elif r is not None and r.usable:
        new = {**r.plan, "questions": agent.get("questions") or [], "dropped": r.dropped,
               "brief": agent.get("brief"), "models": out.models}
        out.status, out.reason = "change", None
        out.plan = {**parent_plan, "targets": aa.engine_targets(r.plan["needs"]), "agent": new}
        out.checks = {"clean": r.clean, "problems": r.problems, "dropped": r.dropped}
    elif run.error is not None:
        out.reason, out.error = getattr(run.error, "kind", "error"), str(run.error)[:500]
    elif ctx.submits:
        out.reason = "rejected"
        out.problems = list(r.problems if r is not None else state.get("problems") or [])
    out.ms = int((time.monotonic() - started) * 1000)
    return out


REFUSED_HEAD = "This change is not made: the new plan breaks a rule of the auction."
