"""POST /api/gameplan (PRD v2 4.4). Signed-in users; one plan uses one of the day's model questions.

Streams newline-delimited JSON: first {"stage": "inputs", ...} (likely XI, venue, in about 1 s), then
{"stage": "plan", ...} with the checked plan, or {"stage": "error", ...}. A plan that fails the code check
is not shown. The stream uses its own pooled connection for the final log row, because the request's
connection closes when the response starts.
"""
from __future__ import annotations

import datetime
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from psycopg import Connection
from pydantic import BaseModel, Field

from app.accounts import User, require_csrf_header, require_user
from app.ask import pipeline
from app.ask.agent_step import log_agent_run, set_mode
from app.db import connection, get_conn
from app.gameplan.agent import make_plan
from app.gameplan.inputs import get_gameplan_inputs
from app.llm import LazyProvider
from app.llm.base import ModelError
from app.routers.ask import visitor_id
from app.tools.base import ToolContext
from app.tools.stats_tools import resolve_entities

router = APIRouter(prefix="/api/gameplan")


class PlanBody(BaseModel):
    opponent: str = Field(min_length=2, max_length=80)
    venue: str = Field(min_length=2, max_length=120)
    date: datetime.date
    own_team: str | None = Field(default=None, max_length=80)


def _resolve(name: str, kind: str) -> tuple[int, str]:
    if name.isdigit():
        return int(name), name
    out = resolve_entities(ToolContext(allowed=frozenset()), [name], [kind])
    matches = [m for m in out["results"][0]["matches"] if m["entity_type"] == kind]
    if not matches:
        raise HTTPException(status_code=400, detail=f"Unknown {kind}: {name}")
    if len(matches) > 1 and matches[0]["score"] == matches[1]["score"] and matches[0].get("canonical_team_id") != \
            matches[1].get("canonical_team_id"):
        raise HTTPException(status_code=400, detail=f"More than one {kind} matches '{name}': " +
                                                    ", ".join(m["name"] for m in matches[:4]))
    return int(matches[0]["entity_id"]), matches[0]["name"]


@router.post("", dependencies=[Depends(require_csrf_header)])
def gameplan(body: PlanBody, request: Request, response: Response, visitor: str = Depends(visitor_id),
             user: User = Depends(require_user), conn: Connection = Depends(get_conn)):
    opp_id, opp_name = _resolve(body.opponent, "team")
    venue_id, venue_name = _resolve(body.venue, "venue")
    own_id = _resolve(body.own_team, "team")[0] if body.own_team else None
    question = f"Game plan v {opp_name} at {venue_name} on {body.date.isoformat()}"
    qt_id = pipeline._question_text_id(conn, question)
    query_id, left = pipeline.reserve(conn, user.user_id, qt_id, pipeline.visitor_hash(visitor))
    if query_id is None:
        raise HTTPException(status_code=429, detail=f"You have used today's {pipeline.daily_limit()} questions.")
    set_mode(conn, query_id, "game_plan")
    date = body.date.isoformat()

    def stream():
        started = time.monotonic()
        try:
            inputs = get_gameplan_inputs(opp_id, venue_id, date, own_team_id=own_id)
        except Exception as error:  # noqa: BLE001 - the user gets a short message; the log keeps the type
            yield json.dumps({"stage": "error", "message": "Could not read the data for this plan."}) + "\n"
            _finish(query_id, "failed", f"inputs: {type(error).__name__}", started)
            return
        yield json.dumps({"stage": "inputs", "query_id": query_id, "quota_left": left, "opponent": opp_name,
                          "venue": venue_name, "date": date,
                          "likely_xi": [p["name"] for p in inputs["likely_xi"]["players"]],
                          "window": inputs["window"], "ms": inputs["ms"]}, default=str) + "\n"
        try:
            r = make_plan(opp_id, venue_id, date, LazyProvider(), own_team_id=own_id, inputs=inputs)
        except ModelError as error:
            yield json.dumps({"stage": "error", "message": "The plan model could not be reached. Try again."}) + "\n"
            _finish(query_id, "failed", f"model: {error.kind}", started)
            return
        if r.status == "ok":
            yield json.dumps({"stage": "plan", "plan": r.plan, "citations": r.citations, "models": r.models,
                              "ms": int((time.monotonic() - started) * 1000)}, default=str) + "\n"
        else:
            yield json.dumps({"stage": "error", "message": "The plan did not pass the checks, so it is not shown. "
                                                           "An admin will look at it."}) + "\n"
        _finish(query_id, "ok" if r.status == "ok" else "failed",
                None if r.status == "ok" else "; ".join(r.problems)[:500], started, r)

    return StreamingResponse(stream(), media_type="application/x-ndjson")


def _finish(query_id: int, status: str, error: str | None, started: float, r=None) -> None:
    ms = int((time.monotonic() - started) * 1000)
    with connection() as conn:
        pipeline._finish(conn, query_id, status, None, error, None, ms)
        if r is not None:
            log_agent_run(conn, query_id, "game_plan", ", ".join(r.models) or None, r.usage, r.cost_usd, None,
                          r.status, ms)
