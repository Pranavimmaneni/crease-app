"""Crease API. Run: uvicorn app.main:app --reload"""
from fastapi import FastAPI

app = FastAPI(title="Crease API")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}
