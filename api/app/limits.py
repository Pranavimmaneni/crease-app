"""Request limits (plan v3 W-24). A pure ASGI middleware (not BaseHTTPMiddleware: that one buffers a stream and
runs the app in another task, so context and disconnects break).

1. Runs at once: at most MAX_AT_ONCE["plan"] = 3 plan runs (game plan, player plan, auction assistant) and
   MAX_AT_ONCE["ask"] = 6 Ask-size runs (Ask, and the one-question box on the auction plan,
   /api/auction/question, W-20). Above that: 429 at once, before the app runs.
   A request takes a ticket. When the route starts a model run (app/llm/spend.start_run), the run slot takes the
   ticket over and keeps it until the model thread ends (also after the response, at a deadline or a disconnect).
   Otherwise the ticket ends with the response. One uvicorn worker holds all tickets (one process).
2. Per user: at most USER_POSTS_PER_MINUTE POST requests a minute for each session cookie.
3. Per IP: only sign-up and guest Ask (app/accounts.py), with client_ip() below.

client_ip(): behind Vercel (rewrite /api/* to Render) the visitor's address is in the x-real-ip header. A client
can send that header too, so it is trusted only when the request also has the origin secret that Vercel adds
(ORIGIN_SECRET; the Vercel route sets x-origin-secret and replaces any value the client sent). Else the
address of the connection (request.client.host) is used.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import threading

from app import accounts
from app.accounts import SESSION_COOKIE, RateLimit

MAX_AT_ONCE = {"plan": 3, "ask": 6}
PLAN_PATHS = ("/api/gameplan", "/api/gameplan/player", "/api/auction/assistant")
ASK_PATHS = ("/api/ask", "/api/auction/question")
USER_POSTS_PER_MINUTE = 30
USER_POST_LIMIT = RateLimit(USER_POSTS_PER_MINUTE, 60)
BUSY_MESSAGE = {"plan": "Too many plans are running now. Please try again in a minute.",
                "ask": "Too many questions are running now. Please try again in a few seconds."}

_current_ticket: contextvars.ContextVar["Ticket | None"] = contextvars.ContextVar("crease_ticket", default=None)


# ---------------------------------------------------------------- tickets (runs at once)

class Ticket:
    def __init__(self, gate: "Gate", group: str):
        self.gate, self.group = gate, group
        self._lock = threading.Lock()
        self.owned = False  # a run slot holds it
        self.released = False

    def hand_to_run(self) -> None:
        """A model run takes the ticket; the run releases it when its model thread ends."""
        with self._lock:
            self.owned = True

    def request_done(self) -> None:
        with self._lock:
            owned = self.owned
        if not owned:
            self.release()

    def release(self) -> None:
        with self._lock:
            if self.released:
                return
            self.released = True
        self.gate._release(self.group)


class Gate:
    def __init__(self, limits: dict[str, int] | None = None):
        self.limits = dict(limits or MAX_AT_ONCE)
        self.active = {g: 0 for g in self.limits}
        self._lock = threading.Lock()

    def admit(self, group: str) -> Ticket | None:
        with self._lock:
            if self.active[group] >= self.limits[group]:
                return None
            self.active[group] += 1
        return Ticket(self, group)

    def _release(self, group: str) -> None:
        with self._lock:
            self.active[group] = max(0, self.active[group] - 1)


GATE = Gate()


def current_ticket() -> Ticket | None:
    """The ticket of the request this code runs for (None outside a limited request)."""
    return _current_ticket.get()


def group_for(method: str, path: str) -> str | None:
    if method != "POST":
        return None
    path = path.rstrip("/") or "/"
    if path in PLAN_PATHS:
        return "plan"
    if path in ASK_PATHS:
        return "ask"
    return None


# ---------------------------------------------------------------- client IP

client_ip = accounts.client_ip  # the rule is in app/accounts.py (ip_from)


# ---------------------------------------------------------------- the middleware

async def _reply(send, status: int, detail: str, retry_after: int) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                            (b"retry-after", str(retry_after).encode())]})
    await send({"type": "http.response.body", "body": body})


def _cookie(headers: dict[str, str], name: str) -> str | None:
    for part in headers.get("cookie", "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == name and v:
            return v
    return None


class LimitsMiddleware:
    def __init__(self, app, gate: Gate | None = None):
        self.app, self.gate = app, gate

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        token = _cookie(headers, SESSION_COOKIE)
        if token and not USER_POST_LIMIT.hit(hashlib.sha256(token.encode()).hexdigest()):
            await _reply(send, 429, "Too many requests. Please wait a minute.", 60)
            return
        group = group_for("POST", scope.get("path", ""))
        ticket = None
        if group is not None:
            ticket = (self.gate or GATE).admit(group)
            if ticket is None:
                await _reply(send, 429, BUSY_MESSAGE[group], 30 if group == "plan" else 5)
                return
        reset = _current_ticket.set(ticket)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_ticket.reset(reset)
            if ticket is not None:
                ticket.request_done()
