"""Crease API. Run: uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.ask.runner import close_ask_pool
from app.db import close_pool
from app.routers import ask, pages


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    close_pool()
    close_ask_pool()


app = FastAPI(title="Crease API", lifespan=lifespan)
app.include_router(pages.router)
app.include_router(ask.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}
