"""Ask v1 model step (PRD v2 4.1): router -> stats agent -> answer check -> log.

Called by pipeline.ask after the saved-answer and template steps, for a signed-in user with quota left.
The query_log row is already reserved (route 'model'). This step fills it and writes app_agent_runs rows
when that table exists (sql/schema.sql Phase 3 additions).
Numbers are shown only when the answer check passed; otherwise the user gets a short failure message.
"""
from __future__ import annotations

import hashlib
import json

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.agents import router as router_mod
from app.agents import stats_agent
from app.ask import guard
from app.llm.base import ModelError, Usage

STATUS_FOR_LOG = {"answered": "ok", "no_rows": "no_rows", "refused": "refused", "clarify": "refused",
                  "unchecked": "failed", "failed": "failed"}
MODE_MESSAGES = {
    "gameplan": "Use the Game plan page for a plan against an opponent.",
    "auction": "Use the Mock auction page for auction questions.",
    "none": "Ask answers men's T20 cricket stats questions.",
    # W-45 guard stops (app/ask/guard.py)
    "betting": guard.BETTING_MESSAGE,
    "out_of_data": guard.OUT_OF_DATA_MESSAGE,
    "off_topic": guard.OFF_TOPIC_MESSAGE,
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


def log_failed_run(conn: Connection, query_id: int, agent: str, error: ModelError, ms: int) -> None:
    """The cost of the turns before a model error, so that the daily spend cap sees it."""
    spent = error.spent
    if spent is not None and spent.models:
        log_agent_run(conn, query_id, agent, ", ".join(spent.models), spent.usage, spent.cost_usd, None,
                      f"model_error:{error.kind}", ms)


def rows_hash(columns: list, rows: list) -> str:
    return hashlib.sha256(json.dumps([columns, rows], default=str, separators=(",", ":")).encode()).hexdigest()


def save_answer(conn: Connection, body_hash: str, a: stats_agent.AgentAnswer) -> None:
    """Keep a checked agent answer. It is served again only while its SQL returns the same rows."""
    if a.status != "answered" or not a.sql:
        return
    shape = {"kind": "agent", "rows_hash": rows_hash(a.columns, a.rows), "columns": a.columns,
             "coverage_note": a.coverage_note, "balls_sql": a.balls_sql, "sample_balls": a.sample_balls,
             "sample_matches": a.sample_matches}
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO ask_cache (body_hash, sql_text, answer_template, result_shape, source)
            VALUES (%(h)s, %(sql)s, %(text)s, %(shape)s, 'model')
            ON CONFLICT (body_hash) DO UPDATE  -- replaces a model answer, never an admin's
               SET sql_text = EXCLUDED.sql_text, answer_template = EXCLUDED.answer_template,
                   result_shape = EXCLUDED.result_shape, created_at = now()
               WHERE ask_cache.source = 'model'
            """,
            {"h": body_hash, "sql": a.sql, "text": a.text, "shape": Jsonb(shape)},
        )


def serve_saved(cached: dict) -> dict | None:
    """Re-run a saved agent answer's SQL. Returns the answer when the rows are unchanged, else None."""
    from app.data import sqlguard
    from app.data.allowlist import ask_tables
    from app.data.warehouse import QueryError, QueryTimeout, ask_warehouse

    shape = cached.get("result_shape") or {}
    wh = ask_warehouse()
    verdict = sqlguard.check(cached["sql_text"], allowed=ask_tables(), dialect=wh.backend)
    if not verdict.ok:
        return None
    try:
        res = wh.query(verdict.sql, max_rows=sqlguard.MODEL_ROWS)
    except (QueryError, QueryTimeout):
        return None
    if rows_hash(res.columns, res.rows) != shape.get("rows_hash"):
        return None  # the data changed: ask the agent again
    return {"sentence": cached.get("answer_template") or "", "sql": verdict.sql, "columns": res.columns,
            "rows": res.rows, "coverage_note": shape.get("coverage_note"), "balls_sql": shape.get("balls_sql"),
            "sample_balls": shape.get("sample_balls"), "sample_matches": shape.get("sample_matches")}


def set_mode(conn: Connection, query_id: int, mode: str) -> None:
    """query_log.mode allows 'text' only in the Phase 3 schema; on the Phase 1 table the row keeps 'stats'."""
    try:
        with conn.transaction():
            conn.execute("UPDATE query_log SET mode = %(m)s WHERE query_id = %(q)s", {"m": mode, "q": query_id})
    except Exception:
        pass


def run_text(conn: Connection, result, question: str, provider, query_id: int, elapsed, finish) -> None:
    from app.agents import text_agent

    set_mode(conn, query_id, "text")
    try:
        a = text_agent.answer(question, provider)
    except ModelError as error:
        log_failed_run(conn, query_id, "rag", error, elapsed())
        from app.ask.pipeline import NOT_COUNTED

        result.status, result.message = "failed", "Ask could not reach the model. Please try again."
        finish(conn, query_id, "failed", None, f"{NOT_COUNTED}model: {error.kind}", None, elapsed())
        return
    result.model = ", ".join(a.models) or None
    log_agent_run(conn, query_id, "rag", result.model, a.usage, a.cost_usd, a.tool_calls, a.loop_status, a.ms)
    if a.status == "answered":
        result.status, result.sentence, result.citations, result.checked = "ok", a.text, a.citations, True
    elif a.status in ("not_found", "refused"):
        result.status = "no_rows" if a.status == "not_found" else "refused"
        result.message = (a.reason or "No source in Crease covers this.")[:400]
    else:
        result.status = "failed"
        result.message = "Ask could not check this answer, so it is not shown. An admin will look at it."
    status = {"answered": "ok", "not_found": "no_rows", "refused": "refused"}.get(a.status, "failed")
    # error_text keeps chunk ids and problems only, never retrieved text
    note = None if a.status == "answered" else ("; ".join(a.problems) or a.reason or a.status)[:500]
    finish(conn, query_id, status, None, note, None, elapsed())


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
    if r.mode == "text":
        run_text(conn, result, question, provider, query_id, elapsed, finish)
        return
    if r.mode != "stats":
        result.status, result.message = "refused", MODE_MESSAGES.get(r.mode, MODE_MESSAGES["none"])
        finish(conn, query_id, "refused", None, f"router: mode {r.mode}", None, elapsed())
        return

    try:
        a = stats_agent.answer(question, provider)
    except ModelError as error:
        log_failed_run(conn, query_id, "stats", error, elapsed())
        from app.ask.pipeline import NOT_COUNTED

        result.status, result.message = "failed", "Ask could not reach the model. Please try again."
        finish(conn, query_id, "failed", None, f"{NOT_COUNTED}model: {error.kind}", None, elapsed())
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
        if a.status == "answered":
            from app.ask.pipeline import body_hash

            save_answer(conn, body_hash(question), a)
    elif a.status in ("refused", "clarify"):
        result.message = (a.reason or a.text or "Ask cannot answer this from the data.")[:400]
        result.coverage_note = a.coverage_note
    else:
        result.message = "Ask could not check this answer, so it is not shown. An admin will look at it."
    error = None if a.status == "answered" else ("; ".join(a.problems) or a.reason or a.status)[:500]
    finish(conn, query_id, STATUS_FOR_LOG[a.status], a.sql, error, len(a.rows) if a.rows else None, elapsed())
