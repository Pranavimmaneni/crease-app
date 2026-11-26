"""Admin (F9): data health and the Ask review queue. Every route needs an admin session.

Review: an admin writes the correct SQL for a question, tests it, and approves it. Approval
1. adds the question and SQL to nl_sql_examples, so the model sees it for similar questions;
2. saves it in ask_cache (source 'admin'), so the same question gets the fixed answer for free;
3. marks every open log row for that question as fixed.
Admin SQL passes the same check and runs the same way as model SQL. With Ask v1 (ASK_ENGINE=agent, the
default) that is the SQL guard on the warehouse (allow-list, read-only, row cap); with ASK_ENGINE=phase1 it is
the October sqlcheck on the Phase 1 tables (crease_ask, read-only, 5 s).
"""
import re
import threading
import time
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.accounts import User, require_admin, require_csrf_header
from app.ask import answer, pipeline, runner, sqlcheck
from app.db import get_conn

router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])

# ---------------------------------------------------------------- data health

_health_lock = threading.Lock()
_health_cache: dict = {}  # the data only changes with a load, so counts are kept per pipeline run
CHECK_LINE = re.compile(r"^(\d+)\. (.*): (PASS|FAIL)(?: \((.*)\))?$")


def _checks(log_text: str | None) -> list[dict]:
    checks = []
    for line in (log_text or "").splitlines():
        m = CHECK_LINE.match(line.strip())
        if m:
            checks.append({"check_no": int(m[1]), "name": m[2], "result": m[3], "detail": m[4]})
    return checks


def _data_counts(conn: Connection) -> dict:
    by_comp = conn.execute(
        """
        WITH balls AS (SELECT competition_id, COUNT(*) AS balls FROM deliveries GROUP BY competition_id),
             located AS (SELECT d.competition_id, COUNT(*) AS n FROM ball_locations l
                         JOIN deliveries d ON d.delivery_id = l.delivery_id GROUP BY d.competition_id),
             described AS (SELECT d.competition_id, COUNT(*) AS n FROM commentary c
                           JOIN deliveries d ON d.delivery_id = c.delivery_id GROUP BY d.competition_id),
             games AS (SELECT competition_id, COUNT(*) AS matches FROM matches GROUP BY competition_id)
        SELECT c.short_name AS comp, c.name, COALESCE(g.matches, 0) AS matches, COALESCE(b.balls, 0) AS balls,
               COALESCE(l.n, 0) AS with_location, COALESCE(x.n, 0) AS with_commentary
        FROM competitions c
        LEFT JOIN games g ON g.competition_id = c.competition_id
        LEFT JOIN balls b ON b.competition_id = c.competition_id
        LEFT JOIN located l ON l.competition_id = c.competition_id
        LEFT JOIN described x ON x.competition_id = c.competition_id
        ORDER BY c.competition_id
        """
    ).fetchall()
    total = {key: sum(r[key] for r in by_comp) for key in ("matches", "balls", "with_location", "with_commentary")}
    return {"by_competition": by_comp, "total": total, "competitions": len(by_comp)}


@router.get("/health")
def health(conn: Connection = Depends(get_conn)) -> dict:
    runs = conn.execute(
        """
        SELECT run_id, source, started_at, finished_at, matches_added, deliveries_added, checks_passed,
               checks_total, status, log_text
        FROM pipeline_runs ORDER BY started_at DESC, run_id DESC LIMIT 10
        """
    ).fetchall()
    last_run = runs[0]["run_id"] if runs else None
    with _health_lock:
        counts = _health_cache.get(last_run)
    if counts is None:
        counts = _data_counts(conn)
        with _health_lock:
            _health_cache.clear()
            _health_cache[last_run] = counts
    today = conn.execute(
        """
        SELECT COUNT(*) AS asked,
               COUNT(*) FILTER (WHERE route = 'model') AS new_questions,
               COUNT(*) FILTER (WHERE route = 'saved') AS saved,
               COUNT(*) FILTER (WHERE route = 'template' AND status <> 'refused') AS template,
               COUNT(*) FILTER (WHERE status IN ('failed', 'time_limit')) AS failed,
               COUNT(*) FILTER (WHERE flagged_wrong) AS flagged
        FROM query_log
        WHERE (created_at AT TIME ZONE %(tz)s)::date = (now() AT TIME ZONE %(tz)s)::date
        """,
        {"tz": pipeline.quota_timezone()},
    ).fetchone()
    return {
        **counts,
        "checks": _checks(runs[0]["log_text"]) if runs else [],
        "last_run": {k: v for k, v in runs[0].items() if k != "log_text"} if runs else None,
        "runs": [{k: v for k, v in r.items() if k != "log_text"} for r in runs],
        "ask_today": today,
    }


# ---------------------------------------------------------------- review queue

Kind = Literal["all", "failed", "no_rows", "time_limit", "flagged", "refused"]

# Open rows that need a person: failed, empty, too slow, flagged by a user, or refused by the model.
# A model row says 'failed' / 'in progress' while it runs, so rows younger than a minute wait.
REVIEW_WHERE = """
    q.review_status = 'open'
    AND (q.flagged_wrong OR q.status IN ('failed', 'no_rows', 'time_limit')
         OR (q.status = 'refused' AND q.route = 'model'))
    AND NOT (q.error_text = 'in progress' AND q.created_at > now() - interval '1 minute')
"""
KIND_WHERE = {
    "all": "true",
    "failed": "q.status = 'failed' AND NOT q.flagged_wrong",
    "no_rows": "q.status = 'no_rows' AND NOT q.flagged_wrong",
    "time_limit": "q.status = 'time_limit' AND NOT q.flagged_wrong",
    "flagged": "q.flagged_wrong",
    "refused": "q.status = 'refused' AND NOT q.flagged_wrong",
}


@router.get("/review")
def review(kind: Kind = "all", conn: Connection = Depends(get_conn)) -> dict:
    counts = conn.execute(
        f"""
        SELECT COUNT(*) AS all_open,
               {", ".join(f"COUNT(*) FILTER (WHERE {where}) AS {name}" for name, where in KIND_WHERE.items()
                          if name != "all")}
        FROM query_log q WHERE {REVIEW_WHERE}
        """
    ).fetchone()
    counts = {"all": counts.pop("all_open"), **counts}
    items = conn.execute(
        f"""
        SELECT q.query_id, q.created_at, q.route, q.status, q.flagged_wrong, q.sql_text, q.error_text,
               q.rows_returned, q.latency_ms, q.user_id IS NOT NULL AS signed_in, t.body AS question,
               c.answer_template AS saved_template, c.result_shape AS saved_shape, c.source AS saved_source
        FROM query_log q
        JOIN question_texts t ON t.question_text_id = q.question_text_id
        LEFT JOIN ask_cache c ON c.body_hash = t.body_hash
        WHERE {REVIEW_WHERE} AND {KIND_WHERE[kind]}
        ORDER BY q.created_at DESC LIMIT 50
        """
    ).fetchall()
    return {"kind": kind, "counts": counts, "items": items}


class SqlBody(BaseModel):
    sql: str = Field(min_length=10, max_length=8000)


class ApproveBody(SqlBody):
    answer_template: str = Field(default="", max_length=500)
    big_number: str = Field(default="", max_length=64)
    unit: str = Field(default="", max_length=64)


def _open_item(conn: Connection, query_id: int) -> dict:
    row = conn.execute(
        """
        SELECT q.query_id, q.question_text_id, t.body AS question, t.body_hash
        FROM query_log q JOIN question_texts t ON t.question_text_id = q.question_text_id
        WHERE q.query_id = %(id)s
        """,
        {"id": query_id},
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Question not found")
    return row


@dataclass
class Checked:
    sql: str


@dataclass
class Run:
    status: str
    columns: list
    rows: list
    ms: int


def check_and_run_warehouse(sql: str) -> tuple[Checked, Run] | str:
    """Ask v1: the same SQL guard and warehouse as the stats agent (allow-list, read-only, row cap).
    Returns (checked, run), or the reason the SQL was refused or did not run."""
    from app.data import sqlguard
    from app.data.allowlist import ask_tables
    from app.data.warehouse import QueryError, QueryTimeout, ask_warehouse

    wh = ask_warehouse()
    verdict = sqlguard.check(sql, allowed=ask_tables(), dialect=wh.backend)
    if not verdict.ok:
        return f"The SQL was refused: {verdict.reason}"
    started = time.monotonic()
    try:
        res = wh.query(verdict.sql, max_rows=sqlguard.MODEL_ROWS)
    except (QueryError, QueryTimeout) as error:
        return f"The SQL did not run: {str(error)[:300]}"
    run = Run("ok" if res.rows else "no_rows", res.columns, res.rows, int((time.monotonic() - started) * 1000))
    return Checked(verdict.sql), run


def _check_and_run(sql: str) -> tuple[Checked | sqlcheck.Checked, Run | runner.RunResult]:
    if pipeline.engine() != "phase1":  # Ask v1 answers come from the warehouse tables
        out = check_and_run_warehouse(sql)
        if isinstance(out, str):
            raise HTTPException(status_code=422, detail=out)
        return out
    checked = sqlcheck.check(sql)
    if not checked.ok:
        raise HTTPException(status_code=422, detail=f"The SQL was refused: {checked.reason}")
    run = runner.run(checked.sql)
    if run.status not in ("ok", "no_rows"):
        raise HTTPException(status_code=422, detail=f"The SQL did not run: {run.error}")
    return checked, run


@router.post("/review/{query_id}/test", dependencies=[Depends(require_csrf_header)])
def test_sql(query_id: int, body: SqlBody, conn: Connection = Depends(get_conn)) -> dict:
    """Check and run an admin's SQL without saving anything."""
    _open_item(conn, query_id)
    checked, run = _check_and_run(body.sql)
    return {"sql": checked.sql, "status": run.status, "columns": run.columns, "rows": run.rows[:answer.TABLE_ROWS],
            "row_count": len(run.rows), "ms": run.ms}


@router.post("/review/{query_id}/approve", dependencies=[Depends(require_csrf_header)])
def approve(query_id: int, body: ApproveBody, admin: User = Depends(require_admin),
            conn: Connection = Depends(get_conn)) -> dict:
    item = _open_item(conn, query_id)
    checked, run = _check_and_run(body.sql)
    big = body.big_number.strip() or None
    try:
        built = answer.build(body.answer_template.strip(), big, body.unit.strip(), run.columns, run.rows)
    except answer.AnswerError as failure:
        raise HTTPException(status_code=422, detail=f"The answer sentence was refused: {failure}") from None
    with conn.transaction():
        example_id = conn.execute(
            """
            INSERT INTO nl_sql_examples (question, sql_text, source_query_id, approved_by)
            VALUES (%(question)s, %(sql)s, %(query)s, %(admin)s) RETURNING example_id
            """,
            {"question": item["question"], "sql": checked.sql, "query": query_id, "admin": admin.user_id},
        ).fetchone()["example_id"]
        conn.execute(
            """
            INSERT INTO ask_cache (body_hash, sql_text, answer_template, result_shape, source)
            VALUES (%(hash)s, %(sql)s, %(tpl)s, %(shape)s, 'admin')
            ON CONFLICT (body_hash) DO UPDATE
               SET sql_text = EXCLUDED.sql_text, answer_template = EXCLUDED.answer_template,
                   result_shape = EXCLUDED.result_shape, source = 'admin', created_at = now()
            """,
            {"hash": item["body_hash"], "sql": checked.sql, "tpl": body.answer_template.strip(),
             "shape": Jsonb({"big_number": big, "unit": body.unit.strip(), "columns": run.columns,
                             # 'admin_v1': runs on the warehouse with the SQL guard (pipeline step 1a)
                             **({"kind": "admin_v1"} if pipeline.engine() != "phase1" else {})})},
        )
        fixed = conn.execute(
            """
            UPDATE query_log SET review_status = 'fixed', reviewed_by = %(admin)s
            WHERE question_text_id = %(qt)s AND review_status = 'open'
            RETURNING query_id
            """,
            {"admin": admin.user_id, "qt": item["question_text_id"]},
        ).fetchall()
    return {"example_id": example_id, "fixed": [r["query_id"] for r in fixed], "sentence": built.sentence,
            "big_value": built.big_value}


@router.post("/review/{query_id}/dismiss", dependencies=[Depends(require_csrf_header)])
def dismiss(query_id: int, admin: User = Depends(require_admin), conn: Connection = Depends(get_conn)) -> dict:
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE query_log SET review_status = 'dismissed', reviewed_by = %(admin)s
            WHERE query_id = %(id)s AND review_status = 'open' RETURNING query_id
            """,
            {"admin": admin.user_id, "id": query_id},
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="No open question with this id")
    return {"dismissed": query_id}
