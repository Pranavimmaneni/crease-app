"""Accounts (F8): sign up, sign in, sign out, who am I, and my questions.

No email check or password reset in Phase 1. An admin resets a password with api/scripts/reset_password.py.
Sign-up always makes a 'user'. Admins come only from api/scripts/create_admin.py.
Sign-up needs an invite code (plan v3 W-24b, decision 14) unless INVITE_REQUIRED=off. With the setting on and no
invite_codes table, sign-up is closed (fail closed).
"""
import os

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg import Connection
from pydantic import BaseModel, Field

from app import accounts, emailcheck
from app.accounts import User, current_user, require_csrf_header, require_user
from app.ask import pipeline
from app.config import settings
from app.db import get_conn

router = APIRouter(prefix="/api/auth")


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=accounts.PASSWORD_MAX * 4)


class SignUp(Credentials):
    invite_code: str | None = Field(default=None, max_length=64)


def invite_required() -> bool:
    """Default on. The environment wins over .env, so a test can change it with monkeypatch."""
    value = os.environ.get("INVITE_REQUIRED", settings().get("INVITE_REQUIRED") or "on")
    return value.strip().lower() not in ("off", "0", "false", "no")


def _invite_table(conn: Connection) -> bool:
    return bool(conn.execute("SELECT to_regclass('invite_codes') IS NOT NULL AS ok").fetchone()["ok"])


def _quota(conn: Connection, user: User) -> dict:
    """{used, limit, left}; limit and left are None when the role has no quota (admins)."""
    return pipeline.quota(conn, user.user_id, user.role)


def _me(conn: Connection, user: User | None) -> dict:
    if user is None:
        return {"user": None, "quota": None, "game_plans": None, "auction_assistant": None}
    return {"user": {"email": user.email, "role": user.role}, "quota": _quota(conn, user),
            "game_plans": pipeline.quota(conn, user.user_id, user.role, kind="game_plan"),
            "auction_assistant": pipeline.quota(conn, user.user_id, user.role, kind="auction_assistant")}


@router.post("/signup", dependencies=[Depends(require_csrf_header)])
def sign_up(body: SignUp, request: Request, response: Response, conn: Connection = Depends(get_conn)) -> dict:
    accounts.check_limit(accounts.SIGN_UP_LIMIT, request)
    email = accounts.clean_email(body.email)
    if email is None:
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    # 10 Dec: a stricter form check, and the domain must be able to receive mail (app/emailcheck.py). No mail is sent.
    problem = emailcheck.email_problem(email) or accounts.password_problem(body.password, email)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    need_code = invite_required()
    if need_code and not _invite_table(conn):
        raise HTTPException(status_code=503, detail="Sign-up is closed for now. Please try again later.")
    try:
        if need_code:
            accounts.check_invite(conn, body.invite_code)  # cheap refusal before the password hash
        with conn.transaction():  # the new user and the used code: both or neither
            row = conn.execute(
                """
                INSERT INTO users (email, password_hash, role, last_login_at)
                VALUES (%(email)s, %(hash)s, 'user', now())
                ON CONFLICT (email) DO NOTHING RETURNING user_id, email, role
                """,
                {"email": email, "hash": accounts.hash_password(body.password)},
            ).fetchone()
            if row is not None and need_code:
                accounts.use_invite(conn, body.invite_code, row["user_id"])
    except accounts.InviteError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if row is None:
        raise HTTPException(status_code=409, detail="This email already has an account. Sign in instead.")
    accounts.start_session(conn, request, response, row["user_id"])
    return _me(conn, User(row["user_id"], row["email"], row["role"]))


@router.post("/signin", dependencies=[Depends(require_csrf_header)])
def sign_in(body: Credentials, request: Request, response: Response, conn: Connection = Depends(get_conn)) -> dict:
    accounts.check_limit(accounts.SIGN_IN_LIMIT, request)
    email = accounts.clean_email(body.email) or ""
    row = conn.execute("SELECT user_id, email, role, password_hash FROM users WHERE email = %(email)s",
                       {"email": email}).fetchone()
    if not accounts.verify_password(row["password_hash"] if row else None, body.password):
        raise HTTPException(status_code=401, detail="Wrong email or password.")
    with conn.transaction():
        conn.execute("UPDATE users SET last_login_at = now() WHERE user_id = %(id)s", {"id": row["user_id"]})
        if accounts.needs_rehash(row["password_hash"]):
            conn.execute("UPDATE users SET password_hash = %(hash)s WHERE user_id = %(id)s",
                         {"hash": accounts.hash_password(body.password), "id": row["user_id"]})
    accounts.start_session(conn, request, response, row["user_id"])
    return _me(conn, User(row["user_id"], row["email"], row["role"]))


@router.post("/signout", dependencies=[Depends(require_csrf_header)])
def sign_out(request: Request, response: Response, conn: Connection = Depends(get_conn)) -> dict:
    accounts.end_session(conn, request, response)
    return {"user": None, "quota": None, "game_plans": None, "auction_assistant": None}


@router.get("/me")
def me(user: User | None = Depends(current_user), conn: Connection = Depends(get_conn)) -> dict:
    return _me(conn, user)


@router.get("/history")
def history(user: User = Depends(require_user), conn: Connection = Depends(get_conn)) -> dict:
    """The user's own last 50 questions."""
    rows = conn.execute(
        """
        SELECT q.query_id, t.body AS question, q.route, q.status, q.created_at
        FROM query_log q JOIN question_texts t ON t.question_text_id = q.question_text_id
        WHERE q.user_id = %(user)s
        ORDER BY q.created_at DESC LIMIT 50
        """,
        {"user": user.user_id},
    ).fetchall()
    return {"questions": rows}
