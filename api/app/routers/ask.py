"""Ask endpoints (F7).

POST requests need the header X-Requested-With: crease (CSRF rule, docs/PRD.md "Non-functional").
A random visitor cookie identifies a browser; only its salted hash is stored (query_log.visitor_hash).
Guests get saved answers and templates only (30 asks a minute per IP). Signed-in users can also send
new questions to the model, 10 a day.
"""
import secrets
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from psycopg import Connection
from pydantic import BaseModel, Field

from app import accounts
from app.accounts import User, current_user, require_csrf_header
from app.ask import pipeline
from app.ask.model import Gemini, Model
from app.config import settings
from app.db import get_conn
from app.llm import LazyProvider

router = APIRouter(prefix="/api/ask")
VISITOR_COOKIE = "crease_visitor"


def visitor_id(request: Request, response: Response) -> str:
    current = request.cookies.get(VISITOR_COOKIE)
    if current and 20 <= len(current) <= 64:
        return current
    new = secrets.token_urlsafe(24)
    response.set_cookie(VISITOR_COOKIE, new, max_age=60 * 60 * 24 * 365, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
    return new


@lru_cache
def _gemini() -> Gemini:
    return Gemini()


def get_model() -> Model | LazyProvider:
    """ASK_ENGINE = agent (default: Ask v1 stats agent on MODEL_PROVIDER) or phase1 (Gemini text-to-SQL)."""
    if (settings().get("ASK_ENGINE") or "agent").strip().lower() == "phase1":
        return _gemini()
    return LazyProvider()


class AskBody(BaseModel):
    question: str = Field(min_length=3, max_length=300)


@router.post("", dependencies=[Depends(require_csrf_header)])
def ask(body: AskBody, request: Request, visitor: str = Depends(visitor_id),
        user: User | None = Depends(current_user), model: Model = Depends(get_model),
        conn: Connection = Depends(get_conn)) -> dict:
    if user is None:
        accounts.check_limit(accounts.GUEST_ASK_LIMIT, request)
    result = pipeline.ask(conn, body.question, user_id=user.user_id if user else None, visitor_id=visitor,
                          model=model if user else None)
    return jsonable_encoder(result.to_dict())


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
