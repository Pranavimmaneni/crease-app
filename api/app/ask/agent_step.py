"""Ask v1 model step (PRD v2 4.1): router -> stats agent -> answer check -> log.

Called by pipeline.ask after the saved-answer and template steps, for a signed-in user with quota left.
The query_log row is already reserved (route 'model'). This step fills it and writes app_agent_runs rows
when that table exists (sql/schema.sql Phase 3 additions).
Numbers are shown only when the answer check passed; otherwise the user gets a short failure message.
"""
from __future__ import annotations

import json

from psycopg import Connection

from app.agents import router as router_mod
from app.agents import stats_agent
from app.llm.base import ModelError, Usage

STATUS_FOR_LOG = {"answered": "ok", "no_rows": "no_rows", "refused": "refused", "clarify": "refused",
                  "unchecked": "failed", "failed": "failed"}
MODE_MESSAGES = {
    "text": "This looks like a question for text search (match stories, commentary and rules). "
            "Text search opens soon. Pick 'stats' to ask it as a numbers question.",
    "gameplan": "Use the Game plan page for a plan against an opponent.",
    "auction": "Use the Mock auction page for auction questions.",
    "none": "Ask answers men's T20 cricket stats questions.",
}


def _agent_runs_table(conn: Connection) -> bool:
    try:
        return conn.execute("SELECT to_regclass('app_agent_runs') IS NOT NULL AS ok").fetchone()["ok"]
    except Exception:
        return False


def log_agent_run(conn: Connection, query_id: int, agent: str, model: str | None, usage: Usage | None,
                  cost: float, tool_calls: list | None, stop: str, ms: int) -> None:
    if not model or not _agent_runs_table(conn):
        return
    u = usage or Usage()
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO app_agent_runs (query_id, agent, model, input_tokens, output_tokens, cache_read_tokens,
                                        cost_usd, tool_calls, stop_reason, latency_ms)
            VALUES (%(q)s, %(agent)s, %(model)s, %(inp)s, %(out)s, %(cache)s, %(cost)s, %(calls)s, %(stop)s, %(ms)s)
            """,
            {"q": query_id, "agent": agent, "model": model, "inp": u.input_tokens, "out": u.output_tokens,
             "cache": u.cache_read_tokens, "cost": round(cost, 5), "calls": json.dumps(tool_calls or [])[:100000],
             "stop": stop, "ms": ms},
        )


def run(conn: Connection, result, question: str, provider, query_id: int, elapsed, finish, *,
        route: router_mod.Route | None = None) -> None:
    """Fill `result` (pipeline.AskResult) in place and finish the query_log row with `finish`."""
    try:
        r = route or router_mod.route(question, provider)
    except ModelError:
        r = router_mod.Route("stats", 0.5, "fallback", chips=["stats", "text"])
    if r.source == "model":
        log_agent_run(conn, query_id, "router", r.model, r.usage, r.cost_usd, None, "end", elapsed())
    result.mode, result.chips = r.mode, r.chips
    if r.clarifying_question:
        result.status, result.message = "refused", r.clarifying_question
        finish(conn, query_id, "refused", None, "router: clarify", None, elapsed())
        return
    if r.mode != "stats":
        result.status, result.message = "refused", MODE_MESSAGES.get(r.mode, MODE_MESSAGES["none"])
        finish(conn, query_id, "refused", None, f"router: mode {r.mode}", None, elapsed())
        return

    try:
        a = stats_agent.answer(question, provider)
    except ModelError as error:
        result.status, result.message = "failed", "Ask could not reach the model. Please try again."
        finish(conn, query_id, "failed", None, f"model: {error.kind}", None, elapsed())
        return
    result.model = ", ".join(a.models) or None
    log_agent_run(conn, query_id, "stats", result.model, a.usage, a.cost_usd, a.tool_calls, a.loop_status, a.ms)

    result.status = {"answered": "ok", "no_rows": "no_rows"}.get(a.status, "refused" if a.status in
                                                                 ("refused", "clarify") else "failed")
    if a.status in ("answered", "no_rows"):
        result.sentence = a.text
        result.coverage_note = a.coverage_note
        result.sql, result.columns, result.rows, result.row_count = a.sql, a.columns, a.rows, len(a.rows)
        result.balls_sql, result.sample_balls, result.sample_matches = a.balls_sql, a.sample_balls, a.sample_matches
        result.balls = a.balls[:50]
        result.checked = True
    elif a.status in ("refused", "clarify"):
        result.message = (a.reason or a.text or "Ask cannot answer this from the data.")[:400]
        result.coverage_note = a.coverage_note
    else:
        result.message = "Ask could not check this answer, so it is not shown. An admin will look at it."
    error = None if a.status == "answered" else ("; ".join(a.problems) or a.reason or a.status)[:500]
    finish(conn, query_id, STATUS_FOR_LOG[a.status], a.sql, error, len(a.rows) if a.rows else None, elapsed())
