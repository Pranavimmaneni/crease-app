"""Crease API. Run: uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.ask.runner import close_ask_pool
from app.db import close_pool
from app.routers import admin, admin_ops, ask, auction, auth, gameplan, info, pages


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    close_pool()
    close_ask_pool()


app = FastAPI(title="Crease API", lifespan=lifespan)
app.include_router(pages.router)
app.include_router(ask.router)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(admin_ops.router)
app.include_router(gameplan.router)
app.include_router(auction.router)
app.include_router(auction.admin)
app.include_router(info.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}
