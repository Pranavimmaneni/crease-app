"""Ask endpoints (F7).

POST requests need the header X-Requested-With: crease (CSRF rule, docs/PRD.md "Non-functional").
A random visitor cookie identifies a browser; only its salted hash is stored (query_log.visitor_hash).
Saved answers and templates are free for everyone (guests: 30 asks a minute per IP). New questions go to the
model only for signed-in users, within a daily quota per user type (app/appsettings.py) and the daily spend cap.
Guests never use the model. Analysts and admins
also get the SQL behind the sample and a CSV of the computed result.
"""
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from psycopg import Connection
from pydantic import BaseModel, Field

from app import accounts
from app.accounts import User, current_user, require_csrf_header
import logging

from app.ask import chart_data, pipeline
from app.ask.model import Model
from app.db import get_conn
from app.llm import LazyProvider

router = APIRouter(prefix="/api/ask")
log = logging.getLogger(__name__)
VISITOR_COOKIE = "crease_visitor"


def visitor_id(request: Request, response: Response) -> str:
    current = request.cookies.get(VISITOR_COOKIE)
    if current and 20 <= len(current) <= 64:
        return current
    new = secrets.token_urlsafe(24)
    response.set_cookie(VISITOR_COOKIE, new, max_age=60 * 60 * 24 * 365, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
    return new


def get_model() -> LazyProvider:
    """The Ask v1 provider (stats agent on MODEL_PROVIDER). W-18 (6 Dec 2026): the Phase 1 October text-to-SQL path
    (ASK_ENGINE=phase1) is removed; the setting has no effect. Tests put a fake model here."""
    return LazyProvider()


class AskBody(BaseModel):
    question: str = Field(min_length=3, max_length=300)
    mode: Literal["stats", "text"] | None = None  # the user's own choice from the mode chips


ANALYST_ROLES = ("analyst", "admin")


def answer_chart(result) -> dict | None:
    """A-1 (plan v4): a chart above the table when the answer has 2 or more rows and a chart rule fits.
    Code makes it from the SQL rows; the model never gives a chart value. A chart error never stops the answer."""
    if result.status != "ok" or len(result.rows) < 2:
        return None
    try:
        return chart_data.spec_for(result.columns, result.rows, sql=result.sql,
                                   value_name=getattr(result, "big_label", None) or None)
    except Exception:  # noqa: BLE001 - the table is still there
        log.exception("Ask chart failed")
        return None


@router.post("", dependencies=[Depends(require_csrf_header)])
def ask(body: AskBody, request: Request, visitor: str = Depends(visitor_id),
        user: User | None = Depends(current_user), model: Model = Depends(get_model),
        conn: Connection = Depends(get_conn)) -> dict:
    if user is None:
        accounts.check_limit(accounts.GUEST_ASK_LIMIT, request)
    result = pipeline.ask(conn, body.question, user_id=user.user_id if user else None, visitor_id=visitor,
                          model=model if user else None, role=user.role if user else "guest",
                          mode=body.mode)
    out = result.to_dict()
    out["chart"] = answer_chart(result)
    out["can_export"] = bool(user and user.role in ANALYST_ROLES and result.sql and result.status == "ok")
    if not (user and user.role in ANALYST_ROLES):
        out["balls_sql"] = None  # the SQL behind the sample is an Analyst feature (PRD v2 section 3)
    return jsonable_encoder(out)


@router.get("/{query_id}/export.csv")
def export_csv(query_id: int, user: User = Depends(accounts.require_user), conn: Connection = Depends(get_conn)):
    """CSV of the computed result of one of your answers (Analyst and Admin only). The logged SQL runs again
    through the SQL guard on the Ask warehouse. Computed numbers only, never text."""
    import csv
    import io

    from app.data import sqlguard
    from app.data.allowlist import ask_tables
    from app.data.warehouse import QueryError, QueryTimeout, ask_warehouse

    if user.role not in ANALYST_ROLES:
        raise HTTPException(status_code=403, detail="CSV export is for Analysts. Ask an admin to upgrade you.")
    row = conn.execute(
        """SELECT q.sql_text, q.user_id, q.route, t.body AS question FROM query_log q
           JOIN question_texts t ON t.question_text_id = q.question_text_id WHERE q.query_id = %(q)s""",
        {"q": query_id}).fetchone()
    if row is None or not row["sql_text"] or (row["user_id"] != user.user_id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Answer not found")
    if row["route"] == "template":  # template SQL has bound parameters: run the template again
        from app.ask import templates_v2

        t = templates_v2.answer(row["question"])
        if t is None:
            raise HTTPException(status_code=400, detail="This answer could not run now.")
        columns, rows = t.columns, t.rows
    else:
        wh = ask_warehouse()
        verdict = sqlguard.check(row["sql_text"], allowed=ask_tables(), dialect=wh.backend)
        if not verdict.ok:
            raise HTTPException(status_code=400, detail="This answer's SQL does not pass the SQL guard now.")
        try:
            res = wh.query(verdict.sql, max_rows=sqlguard.MODEL_ROWS)
        except (QueryError, QueryTimeout):
            raise HTTPException(status_code=400, detail="This answer's SQL could not run now.") from None
        columns, rows = res.columns, res.rows
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    writer.writerows(rows)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="crease-answer-{query_id}.csv"'})


@router.post("/{query_id}/flag", dependencies=[Depends(require_csrf_header)])
def flag_wrong(query_id: int, visitor: str = Depends(visitor_id), conn: Connection = Depends(get_conn)) -> dict:
    """ "Wrong answer? Tell us". Only the browser that asked can flag its own answer. """
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE query_log SET flagged_wrong = true, review_status = 'open'
            WHERE query_id = %(id)s AND visitor_hash = %(visitor)s
            RETURNING query_id
            """,
            {"id": query_id, "visitor": pipeline.visitor_hash(visitor)},
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Answer not found")
    return {"flagged": True}
