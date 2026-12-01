"""POST /api/gameplan (PRD v2 4.4). Signed-in users; one plan uses one of the day's game plans.

Streams newline-delimited JSON: first {"stage": "inputs", ...} with the data the plan is built on (likely XI,
each batter's weakest cells against bowler kind and phase, the bowlers by phase, the venue record), in about
1 s. Then {"stage": "plan", ...} with the checked plan, or {"stage": "error", "reason", "counted", "message"}.
A plan that fails the code check is not shown. With no model key, the stream stops after the inputs with
{"stage": "no_model"} and the user's quota is not used: the data view still works.
A plan that fails on our side (model error, model quota, the 45 s deadline, failed check, data error) does not use
the user's quota: its query_log row gets the pipeline.NOT_COUNTED mark. The message gives the real reason.
Every run is saved in app_agent_runs (log_agent_run): plan or draft, check problems, error, inputs digest, tool calls.
The stream uses its own pooled connection for the final log row, because the request's connection closes when
the response starts.
"""
from __future__ import annotations

import datetime
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from psycopg import Connection
from pydantic import BaseModel, Field

from app import appsettings, llm
from app.accounts import User, require_csrf_header, require_user
from app.ask import pipeline
from app.ask.agent_step import log_agent_run, set_mode
from app.db import connection, get_conn
from app.gameplan.agent import MODEL_DEADLINE_S, make_plan
from app.gameplan.inputs import evidence_ids, get_gameplan_inputs, inputs_digest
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


def data_view(inputs: dict) -> dict:
    """The computed inputs in a compact form for the page (numbers only; no text). "weakest" holds only cells
    below expected (all competitions and IPL-only), most below first, at most 3."""
    batters = []
    for b in inputs["batters"]:
        below = [c for c in (b.get("weakest_vs_kind_phase") or []) + (b.get("ipl_vs_kind_phase") or [])
                 if c.get("below_expected")]
        cells = sorted(below, key=lambda c: (c["delta"], -c["balls"]))[:3]
        batters.append({k: b.get(k) for k in ("player_id", "name", "usual_position", "batting_hand", "balls", "runs",
                                               "outs", "sr", "evidence_id", "cells_below_expected")}
                       | {"weakest": cells})
    bowlers = [{k: w.get(k) for k in ("player_id", "name", "bowl_kind", "balls", "wickets", "economy", "by_phase",
                                      "vs_hand")} for w in inputs["bowlers"]]
    return {"batters": batters, "bowlers": bowlers, "venue": inputs["venue"],
            "bench": [p["name"] for p in inputs["likely_xi"].get("bench", [])]}


@router.post("", dependencies=[Depends(require_csrf_header)])
def gameplan(body: PlanBody, request: Request, response: Response, visitor: str = Depends(visitor_id),
             user: User = Depends(require_user), conn: Connection = Depends(get_conn)):
    opp_id, opp_name = _resolve(body.opponent, "team")
    venue_id, venue_name = _resolve(body.venue, "venue")
    own_id = _resolve(body.own_team, "team")[0] if body.own_team else None
    question = f"Game plan v {opp_name} at {venue_name} on {body.date.isoformat()}"
    date = body.date.isoformat()
    model_ready = llm.configured() and not appsettings.cap_reached(conn, pipeline.quota_timezone())
    query_id, left = None, None
    if model_ready:
        qt_id = pipeline._question_text_id(conn, question)
        query_id, left = pipeline.reserve(conn, user.user_id, qt_id, pipeline.visitor_hash(visitor), role=user.role,
                                          kind="game_plan")
        if query_id is None:
            raise HTTPException(status_code=429, detail="You have used today's game plans.")
        set_mode(conn, query_id, "game_plan")

    def stream():
        started = time.monotonic()
        try:
            inputs = get_gameplan_inputs(opp_id, venue_id, date, own_team_id=own_id)
        except Exception as error:  # noqa: BLE001 - the user gets a short message; the log keeps the type
            yield json.dumps({"stage": "error", "reason": "data", "counted": False,
                              "message": "Could not read the data for this plan." + (NOT_COUNTED_NOTE if query_id
                                                                                     else "")}) + "\n"
            if query_id:
                _finish(query_id, "failed", f"{pipeline.NOT_COUNTED}data: {type(error).__name__}", started, None,
                        record=run_record(None, None, "data", type(error).__name__))
            return
        yield json.dumps({"stage": "inputs", "query_id": query_id, "quota_left": left, "opponent": opp_name,
                          "venue": venue_name, "date": date,
                          "likely_xi": [p["name"] for p in inputs["likely_xi"]["players"]],
                          "window": inputs["window"], "ms": inputs["ms"], "data": data_view(inputs)},
                         default=str) + "\n"
        if not model_ready:
            yield json.dumps({"stage": "no_model", "message": "The written plan needs the plan model, which is not "
                              "on now. The data above is the input the plan would use. Your game plans for "
                              "today were not used."}) + "\n"
            return
        try:
            r = make_plan(opp_id, venue_id, date, LazyProvider(), own_team_id=own_id, inputs=inputs,
                          deadline_s=MODEL_DEADLINE_S)
        except Exception as error:  # noqa: BLE001 - a fault in our code: tell the user, do not count it
            reason = error.kind if isinstance(error, ModelError) else "error"
            yield json.dumps({"stage": "error", "reason": reason, "counted": False,
                              "message": failure_message(reason) + NOT_COUNTED_NOTE}) + "\n"
            _finish(query_id, "failed", f"{pipeline.NOT_COUNTED}{reason}: {type(error).__name__}"[:500], started,
                    None, record=run_record(inputs, None, reason, f"{type(error).__name__}: {error}"[:500]))
            return
        record = run_record(inputs, r)
        if r.status == "ok":
            yield json.dumps({"stage": "plan", "plan": r.plan, "citations": r.citations, "models": r.models,
                              "ms": int((time.monotonic() - started) * 1000)}, default=str) + "\n"
            _finish(query_id, "ok", None, started, r, record=record)
            return
        reason = r.error_kind if r.status == "model_error" else "check" if r.status == "unchecked" else "no_plan"
        yield json.dumps({"stage": "error", "reason": reason, "counted": False,
                          "message": failure_message(reason) + NOT_COUNTED_NOTE}) + "\n"
        detail = r.error if r.status == "model_error" else "; ".join(r.problems)
        _finish(query_id, "time_limit" if reason == "timeout" else "failed",
                f"{pipeline.NOT_COUNTED}{reason}: {detail}"[:500], started, r, record=record)

    return StreamingResponse(stream(), media_type="application/x-ndjson")


NOT_COUNTED_NOTE = " This plan was not counted against your daily game plans."
FAILURES = {
    "daily_quota": "The plan model has reached its daily limit, so no plan was written.",
    "rate_limit": "The plan model is busy (too many requests this minute), so no plan was written.",
    "server": "The plan model had a server error (it is busy), so no plan was written.",
    "network": "Could not reach the plan model (network error), so no plan was written.",
    "timeout": f"The plan model did not finish within {MODEL_DEADLINE_S:g} s, so the run was stopped.",
    "auth": "The plan model refused our key. An admin must fix the set-up.",
    "config": "The plan model is not set up. An admin must fix it.",
    "bad_request": "The plan model refused the request. An admin will look at it.",
    "check": "The plan did not pass the number checks, so it is not shown. It is saved for an admin.",
    "no_plan": "The plan model stopped before it sent a plan. The run is saved for an admin.",
}


def failure_message(reason: str | None) -> str:
    return FAILURES.get(reason or "", f"The plan failed on our side ({reason or 'unknown error'}).")


RUN_LOG_MAX_CHARS = 90000  # log_agent_run keeps 100000 characters of JSON; stay under it so the JSON stays whole


def run_record(inputs: dict | None, r=None, reason: str | None = None, error: str | None = None) -> list[dict]:
    """What app_agent_runs.tool_calls keeps for one game plan run: a summary first, then the tool calls."""
    if r is not None and r.status != "ok":
        reason = reason or (r.error_kind if r.status == "model_error" else
                            "check" if r.status == "unchecked" else "no_plan")
        error = error or r.error
    head = {"record": "game_plan_run", "status": r.status if r is not None else "error",
            "counted": r is not None and r.status == "ok", "reason": reason, "error": error,
            "problems": list(r.problems) if r is not None else [],
            "plan": (r.plan or r.draft) if r is not None else None, "plan_checked": r is not None and r.status == "ok",
            "inputs_digest": inputs_digest(inputs) if inputs else None,
            "inputs_ms": inputs.get("ms") if inputs else None,
            "evidence_ids": len(evidence_ids(inputs)) if inputs else 0,
            "turns": r.turns if r is not None else 0, "deadline_s": MODEL_DEADLINE_S}
    calls = list(r.tool_calls) if r is not None else []
    if len(json.dumps([head] + calls, default=str)) > RUN_LOG_MAX_CHARS:
        head["plan"] = {"dropped": "too large for the run log"}
    while calls and len(json.dumps([head] + calls, default=str)) > RUN_LOG_MAX_CHARS:
        calls.pop()
    return [head] + calls


def _finish(query_id: int, status: str, error: str | None, started: float, r=None, *,
            record: list[dict] | None = None) -> None:
    """Close the query_log row and save the run (every run, also a failed one; model 'none' when no model
    turn came back)."""
    ms = int((time.monotonic() - started) * 1000)
    with connection() as conn:
        pipeline._finish(conn, query_id, status, None, error, None, ms)
        if r is not None or record is not None:
            stop = r.status if r is not None else "error"
            if r is not None and r.status == "model_error":
                stop = f"model_error:{r.error_kind}"
            log_agent_run(conn, query_id, "game_plan", (", ".join(r.models) if r is not None else "") or "none",
                          r.usage if r is not None else None, r.cost_usd if r is not None else 0.0, record, stop, ms)
