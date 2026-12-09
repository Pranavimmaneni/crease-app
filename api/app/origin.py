"""Origin gate (deploy 9 Dec 2026). On Render, ORIGIN_ONLY=on: an /api request must carry the origin secret that the
Vercel function adds (web/api/origin-proxy.js), else 403. So nobody can call the Render host directly and send a
forged X-Forwarded-For past the rate limits, and the API docs are not served. /api/health and /api/ready stay open
(Render's health check, monitoring). Off by default: the PC, the tests and CI are not changed.
"""
from __future__ import annotations

import hmac
import json

from app.config import settings

OPEN_PATHS = ("/api/health", "/api/ready")


def origin_only() -> bool:
    return (settings().get("ORIGIN_ONLY") or "off").strip().lower() in ("on", "1", "true", "yes")


class OriginGate:
    """Pure ASGI (streams pass through unchanged)."""

    def __init__(self, app):
        self.app = app
        self.on = origin_only()
        self.secret = (settings().get("ORIGIN_SECRET") or "").strip().encode()

    async def __call__(self, scope, receive, send):
        if not self.on or scope["type"] != "http" or scope["path"] in OPEN_PATHS:
            return await self.app(scope, receive, send)
        sent = next((v for k, v in scope.get("headers") or [] if k == b"x-origin-secret"), b"")
        if self.secret and hmac.compare_digest(sent, self.secret):
            return await self.app(scope, receive, send)
        body = json.dumps({"detail": "Use the Crease site."}).encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
