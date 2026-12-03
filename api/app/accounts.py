"""Accounts: passwords, server-side sessions, rate limits and the signed-in user (PRD F8, "Non-functional").

- Passwords are hashed with Argon2id. The password itself is never stored or logged.
- A session is a random token in an HttpOnly cookie. The database keeps only its sha256 (sessions.token_hash).
  Sessions last 30 days and are deleted on sign-out.
- Rate limits are per IP and kept in memory: one API process is enough for Phase 1.
"""
import hashlib
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Header, HTTPException, Request, Response
from psycopg import Connection

from app.db import get_conn

SESSION_COOKIE = "crease_session"
SESSION_DAYS = 30
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PASSWORD_MIN, PASSWORD_MAX = 8, 128

# One hash takes 64 MiB, so at most 2 run at the same time (the server has little memory).
_hash_slots = threading.BoundedSemaphore(2)
_hasher = PasswordHasher()  # Argon2id with the library's current safe defaults
_DUMMY_HASH = _hasher.hash("not a real password")  # keeps a wrong email as slow as a wrong password


def require_csrf_header(x_requested_with: str | None = Header(None)) -> None:
    """Every POST needs X-Requested-With: crease (CSRF rule). A plain cross-site form cannot set it."""
    if x_requested_with != "crease":
        raise HTTPException(status_code=403, detail="Missing X-Requested-With header")


# ---------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    with _hash_slots:
        return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    try:
        with _hash_slots:
            return _hasher.verify(stored_hash or _DUMMY_HASH, password) and stored_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return False


def clean_email(email: str) -> str | None:
    email = email.strip().lower()
    return email if len(email) <= 254 and EMAIL.match(email) else None


def password_problem(password: str) -> str | None:
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters."
    if len(password) > PASSWORD_MAX:
        return f"Use at most {PASSWORD_MAX} characters."
    return None


# ---------------------------------------------------------------- sessions

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def start_session(conn: Connection, request: Request, response: Response, user_id: int) -> None:
    token = secrets.token_urlsafe(32)
    with conn.transaction():
        conn.execute("DELETE FROM sessions WHERE user_id = %(user)s AND expires_at <= now()", {"user": user_id})
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) "
            "VALUES (%(hash)s, %(user)s, now() + make_interval(days => %(days)s))",
            {"hash": _token_hash(token), "user": user_id, "days": SESSION_DAYS},
        )
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_DAYS * 24 * 60 * 60, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https", path="/")


def end_session(conn: Connection, request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with conn.transaction():
            conn.execute("DELETE FROM sessions WHERE token_hash = %(hash)s", {"hash": _token_hash(token)})
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax",
                           secure=request.url.scheme == "https")


@dataclass
class User:
    user_id: int
    email: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def current_user(request: Request, conn: Connection = Depends(get_conn)) -> User | None:
    """FastAPI dependency: the signed-in user, or None for a guest."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) > 100:
        return None
    row = conn.execute(
        """
        SELECT u.user_id, u.email, u.role FROM sessions s JOIN users u ON u.user_id = s.user_id
        WHERE s.token_hash = %(hash)s AND s.expires_at > now()
        """,
        {"hash": _token_hash(token)},
    ).fetchone()
    return User(row["user_id"], row["email"], row["role"]) if row else None


def require_user(user: User | None = Depends(current_user)) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    return user


def require_admin(user: User | None = Depends(current_user)) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admins only.")
    return user


# ---------------------------------------------------------------- rate limits

class RateLimit:
    """At most `limit` hits per `seconds` for each key (an IP address)."""

    def __init__(self, limit: int, seconds: int):
        self.limit, self.seconds = limit, seconds
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """Count one hit. False when the key is over its limit."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - self.seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


SIGN_UP_LIMIT = RateLimit(5, 60 * 60)      # 5 per hour per IP
SIGN_IN_LIMIT = RateLimit(10, 15 * 60)     # 10 per 15 minutes per IP
GUEST_ASK_LIMIT = RateLimit(30, 60)        # 30 per minute per IP


def client_ip(request: Request) -> str:
    """The caller's IP. Behind Render, uvicorn's --proxy-headers puts the real address here (M6)."""
    return request.client.host if request.client else "unknown"


def check_limit(limit: RateLimit, request: Request) -> None:
    if not limit.hit(client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many tries. Please wait a few minutes.")
