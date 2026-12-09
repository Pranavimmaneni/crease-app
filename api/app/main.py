"""Crease API. Run: uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response

from app import limits
from app.origin import OriginGate, origin_only
from app.ask.runner import close_ask_pool
from app.data import warehouse
from app.db import close_pool, connection
from app.routers import admin, admin_ops, ask, auction, auth, fantasy, gameplan, info, pages
from app.viz.router import router as viz_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    close_pool()
    close_ask_pool()
    warehouse.close_all()


# Production (ORIGIN_ONLY=on): no /docs, /redoc or /openapi.json on the public Render host.
_docs = {} if not origin_only() else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="Crease API", lifespan=lifespan, **_docs)
app.add_middleware(limits.LimitsMiddleware)  # pure ASGI: 3 plans / 6 Ask at once, 30 POST a minute per user
app.add_middleware(OriginGate)  # added last = runs first: ORIGIN_ONLY=on needs the Vercel origin secret
app.include_router(pages.router)
app.include_router(ask.router)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(admin_ops.router)
app.include_router(gameplan.router)
app.include_router(auction.router)
app.include_router(auction.admin)
app.include_router(fantasy.router)
app.include_router(info.router)
app.include_router(viz_router)  # plan v4 P-1: GET /api/viz/samples (admin only)


@app.get("/api/health")
def health() -> dict:
    """Render restarts the API when this fails, so a database that sleeps does not fail it."""
    return {"status": "ok"}


@app.get("/api/ready")
def ready(response: Response) -> dict:
    """What works now: the app database and the warehouse. 503 when one is down. No secrets, no error text."""
    out = {"database": False, "warehouse": False}
    try:
        with connection(timeout=5) as conn:
            out["database"] = conn.execute("SELECT 1 AS ok").fetchone()["ok"] == 1
    except Exception:  # noqa: BLE001
        pass
    try:
        out["warehouse"] = bool(warehouse.page_warehouse().query("SELECT COUNT(*) FROM ref_fixtures").rows)
    except Exception:  # noqa: BLE001
        pass
    if not all(out.values()):
        response.status_code = 503
    return out
