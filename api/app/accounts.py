"""Accounts: passwords, server-side sessions, rate limits and the signed-in user (PRD F8, "Non-functional").

- Passwords are hashed with Argon2id. The password itself is never stored or logged.
- A session is a random token in an HttpOnly cookie. The database keeps only its sha256 (sessions.token_hash).
  Sessions last 30 days and are deleted on sign-out.
- Rate limits are per IP and kept in memory: one API process is enough for Phase 1.
- Client IP (plan v3 W-24): x-real-ip from Vercel only with the origin secret, else the connection (ip_from).
- Invite codes (plan v3 W-24): one per person, single use, named, revocable. Only the sha256 is stored.
"""
import hashlib
import hmac
import ipaddress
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

from app.config import settings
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


def password_problem(password: str, email: str | None = None) -> str | None:
    """None when the password is accepted. Rules (app/emailcheck.py): 8 to 128 characters, at least 1 letter and
    1 number, not the email name, not a very common password."""
    from app import emailcheck

    return emailcheck.password_problem(password, email)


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


SIGN_UP_LIMIT = RateLimit(60, 60 * 60)     # 60 per hour per IP (a class on one campus IP; was 5)
SIGN_IN_LIMIT = RateLimit(60, 15 * 60)     # 60 per 15 minutes per IP (was 10)
GUEST_ASK_LIMIT = RateLimit(120, 60)       # 120 per minute per IP (was 30)


def _valid_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.split(",")[0].strip()))
    except ValueError:
        return None


def ip_from(headers: dict[str, str], peer: str | None) -> str:
    """The visitor's IP. headers: lower-case names; peer: the connection's address.
    Behind Vercel (rewrite /api/* to Render) the visitor's address is in x-real-ip (CLIENT_IP_HEADER). A client can
    send that header too, so it is used only when the request has the origin secret that the Vercel route sets
    (x-origin-secret = ORIGIN_SECRET; the route replaces any value the client sent). Else: the connection."""
    secret = (settings().get("ORIGIN_SECRET") or "").strip()
    if secret and hmac.compare_digest(headers.get("x-origin-secret", "").encode(), secret.encode()):
        header = (settings().get("CLIENT_IP_HEADER") or "x-real-ip").strip().lower()
        ip = _valid_ip(headers.get(header))
        if ip:
            return ip
    return peer or "unknown"


def client_ip(request: Request) -> str:
    """The caller's IP for rate limits (sign-up, sign-in, guest Ask). See ip_from."""
    return ip_from({k.lower(): v for k, v in request.headers.items()},
                   request.client.host if request.client else None)


def check_limit(limit: RateLimit, request: Request) -> None:
    if not limit.hit(client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many tries. Please wait a few minutes.")


# ---------------------------------------------------------------- invite codes (plan v3 W-24, table invite_codes)

INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


class InviteError(ValueError):
    """reason: 'missing', 'unknown', 'used', 'revoked'."""

    MESSAGES = {"missing": "An invite code is needed to sign up.",
                "unknown": "This invite code is not valid.",
                "used": "This invite code was already used.",
                "revoked": "This invite code was withdrawn."}

    def __init__(self, reason: str):
        super().__init__(self.MESSAGES[reason])
        self.reason = reason


def normalize_code(code: str | None) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def _code_hash(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode("utf-8")).hexdigest()


def make_invite(conn: Connection, name: str, created_by: int | None) -> tuple[int, str]:
    """A new code for one person (name). Returns (invite_id, code). The code is shown once; only its hash is kept.
    A second open code for the same name is refused (ValueError)."""
    name = " ".join((name or "").split())
    if not 1 <= len(name) <= 100:
        raise ValueError("Give the person's name (1 to 100 characters).")
    raw = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(12))
    code = f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"
    with conn.transaction():
        if conn.execute("SELECT 1 FROM invite_codes WHERE lower(name) = lower(%(n)s) AND revoked_at IS NULL",
                        {"n": name}).fetchone():
            raise ValueError(f"{name} already has an invite code. Withdraw it first.")
        invite_id = conn.execute(
            "INSERT INTO invite_codes (code_hash, name, created_by) VALUES (%(h)s, %(n)s, %(by)s) RETURNING invite_id",
            {"h": _code_hash(code), "n": name, "by": created_by},
        ).fetchone()["invite_id"]
    return invite_id, code


def check_invite(conn: Connection, code: str | None) -> int:
    """The invite_id of a code that can still be used, or InviteError (no change to the table)."""
    if not normalize_code(code):
        raise InviteError("missing")
    row = conn.execute("SELECT invite_id, used_at, revoked_at FROM invite_codes WHERE code_hash = %(h)s",
                       {"h": _code_hash(code)}).fetchone()
    if row is None:
        raise InviteError("unknown")
    if row["revoked_at"] is not None:
        raise InviteError("revoked")
    if row["used_at"] is not None:
        raise InviteError("used")
    return row["invite_id"]


def use_invite(conn: Connection, code: str | None, user_id: int) -> int:
    """Mark the code used by user_id (single use). Call it in the same transaction as the new user's INSERT, so a
    refused code also undoes the sign-up. Two sign-ups with one code: only one UPDATE matches."""
    invite_id = check_invite(conn, code)
    row = conn.execute(
        """
        UPDATE invite_codes SET used_by = %(u)s, used_at = now()
        WHERE invite_id = %(i)s AND used_at IS NULL AND revoked_at IS NULL
        RETURNING invite_id
        """,
        {"u": user_id, "i": invite_id},
    ).fetchone()
    if row is None:  # another sign-up used it, or an admin withdrew it, a moment ago
        check_invite(conn, code)
        raise InviteError("used")
    return invite_id


def revoke_invite(conn: Connection, invite_id: int, by: int | None) -> bool:
    """Withdraw a code. True when it was open (an already used code stays used; its user keeps the account)."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE invite_codes SET revoked_at = now(), revoked_by = %(by)s "
            "WHERE invite_id = %(i)s AND revoked_at IS NULL RETURNING used_at",
            {"i": invite_id, "by": by},
        ).fetchone()
    return row is not None


def list_invites(conn: Connection) -> list[dict]:
    """For the admin page: names and states, never a code or a hash."""
    return [dict(r) for r in conn.execute(
        """
        SELECT i.invite_id, i.name, i.created_at, i.used_at, u.email AS used_by_email, i.revoked_at,
               CASE WHEN i.revoked_at IS NOT NULL THEN 'revoked' WHEN i.used_at IS NOT NULL THEN 'used'
                    ELSE 'open' END AS state
        FROM invite_codes i LEFT JOIN users u ON u.user_id = i.used_by
        ORDER BY i.created_at DESC
        """
    ).fetchall()]
