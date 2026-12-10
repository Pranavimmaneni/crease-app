"""POST /api/gameplan (PRD v2 4.4; fix plan of 1 Dec, Day 2). Signed-in users.

Streams newline-delimited JSON:
1. {"stage": "inputs", ...}: the data the plan is built on (likely XI in batting order, each batter's cells
   below expected, the bowlers by phase, the venue record and its window), in about 1 s.
2. {"stage": "plan", "plan", "model_used", "counted", "reason", "message"}: always a complete plan. The model
   writes the whole plan from the inputs (agent.py, since 5 Dec 2026); code checks every item and drops one that
   fails the number check. When the model is off (no key, or the daily spend cap), fails, times out, or too few of
   its items pass, the plan is the rules plan (rules_plan.py) and the message says it is the data-only version.
   {"stage": "error", ...} only when the data cannot be read.
The inputs event also says whether the model will run ("model"), so the page can show the right wait steps.
data_only=true in the body skips the model (reason 'data_only'): the user gets the rules plan, never counted. The
page offers it when the user has no game plans left.
Quota: only a plan with model text uses one of the user's game plans. A plan that fails on our side gets the
pipeline.NOT_COUNTED mark; a plan with the model off is logged as route 'template' (never counted).
Every run is saved in app_agent_runs (log_agent_run): the plan, accepted and rejected rewrites, the error, the
inputs digest and the tool calls. The stream uses its own pooled connection for the final log row, because the
request's connection closes when the response starts.

Read-only helpers for the page (Day 3): GET /api/gameplan/options (IPL teams, IPL grounds and squad seasons from the
warehouse, for the pickers) and GET /api/gameplan/page-ids (warehouse player IDs -> the player IDs of the stat
pages, matched on cricsheet_key; the midterm copy on Neon numbers players differently. With PAGES_BACKEND=duckdb
the stat pages read the warehouse, and each ID maps to itself).
"""
from __future__ import annotations

import datetime
import json
import logging
import queue
import re
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from psycopg import Connection
from pydantic import BaseModel, Field

from app import appsettings, llm, runcache
from app.accounts import User, require_csrf_header, require_user
from app.ask import pipeline
from app.ask.agent_step import log_agent_run, set_mode
from app.db import connection, get_conn
from app.stats.duck import get_pages_conn
from app.data.warehouse import ask_warehouse
from app.gameplan import context, plan_charts
from app.gameplan.agent import ANALYST_DEADLINE_S, MODEL_DEADLINE_S, PlanResult, make_plan
T20I_COMPETITION_ID = 1  # competitions.short_name = 'T20I'
from app.gameplan.inputs import IPL_COMPETITION_ID, evidence_ids, get_gameplan_inputs, inputs_digest
from app.gameplan.player_plan import build_player_pack
from app.gameplan.player_writer import DEADLINE_S as PLAYER_DEADLINE_S
from app.gameplan.player_writer import WriteResult, write_section6
from app.gameplan.rules_plan import build_rules_plan
from app.llm import LazyProvider
from app.llm import spend
from app.llm.base import ModelError
from app.routers.ask import visitor_id
from app.tools.base import ToolContext
from app.tools.stats_tools import resolve_entities

router = APIRouter(prefix="/api/gameplan")
log = logging.getLogger(__name__)


class PlanBody(BaseModel):
    opponent: str = Field(min_length=2, max_length=80)
    venue: str = Field(min_length=2, max_length=120)
    date: datetime.date
    own_team: str | None = Field(default=None, max_length=80)
    data_only: bool = False  # skip the model: the rules plan, never counted


_NAME_SQL = {"team": "SELECT name FROM teams WHERE team_id = :id",
             "venue": "SELECT name FROM core_venue WHERE venue_id = :id"}


def _resolve(name: str, kind: str) -> tuple[int, str]:
    """A team or venue from the pickers (an ID) or from free text (a name). An ID gets its name from the warehouse."""
    if re.fullmatch(r"[0-9]{1,9}", name):
        rows = ask_warehouse().query(_NAME_SQL[kind], {"id": int(name)}).rows
        if not rows:
            raise HTTPException(status_code=400, detail=f"Unknown {kind}: {name}")
        return int(name), str(rows[0][0])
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
                                               "outs", "sr", "evidence_id", "cells_below_expected", "form")}
                       | {"weakest": cells})
    bowlers = [{k: w.get(k) for k in ("player_id", "name", "bowl_kind", "balls", "wickets", "economy", "by_phase",
                                      "vs_hand")} for w in inputs["bowlers"]]
    xi = inputs["likely_xi"]
    return {"batters": batters, "bowlers": bowlers, "venue": inputs["venue"],
            "bench": [p["name"] for p in xi.get("bench", [])],
            "xi_label": xi.get("label"), "squad_source": xi.get("squad_source"),
            "own_bowlers": [{k: w.get(k) for k in ("player_id", "name", "bowl_kind", "balls", "economy", "by_phase")}
                            for w in (inputs.get("own") or {}).get("bowlers", [])]}


def _open_rules_row(conn: Connection, user: User, visitor: str, question: str) -> int | None:
    """A query_log row for a plan with the model off: route 'template', so it never uses the quota."""
    try:
        qt_id = pipeline._question_text_id(conn, question)
        query_id = pipeline._log(conn, qt_id, pipeline.visitor_hash(visitor), user.user_id, "template", "failed",
                                 error="in progress")
        set_mode(conn, query_id, "game_plan")
        return query_id
    except Exception:  # noqa: BLE001 - the plan still streams; only the log row is missing
        return None


@router.post("", dependencies=[Depends(require_csrf_header)])
def gameplan(body: PlanBody, request: Request, response: Response, visitor: str = Depends(visitor_id),
             user: User = Depends(require_user), conn: Connection = Depends(get_conn)):
    opp_id, opp_name = _resolve(body.opponent, "team")
    venue_id, venue_name = _resolve(body.venue, "venue")
    own_id, own_name = _resolve(body.own_team, "team") if body.own_team else (None, None)
    question = f"Game plan v {opp_name} at {venue_name} on {body.date.isoformat()}"
    # W-16: a national-team opponent = a T20 International (no IPL frame); its likely XI comes from the announced squad
    frame = context.frame(ask_warehouse(), opp_id, own_id)
    announced = context.squad_ids(opp_name) if frame["opponent_international"] else None
    date = body.date.isoformat()
    slot = None  # the spend slot of the model run (W-7b): it holds money from the daily cap until the run ends
    if body.data_only:
        model_ready, off_reason = False, "data_only"
    elif not llm.configured():
        model_ready, off_reason = False, "no_model"
    else:
        model_ready, off_reason = True, None
    # analyst mode (switch agent_gameplan_analyst): the model asks its own questions first (Pranav, 5 Dec 2026)
    analyst_on = model_ready and bool(appsettings.get(conn, "agent_gameplan_analyst"))
    # W-23: the same plan on the same data is served from the run cache ($0, no quota, no slot)
    cache_req = {"opponent": opp_id, "venue": venue_id, "date": date, "own_team": own_id, "analyst": analyst_on}
    cached = runcache.get("game_plan", cache_req) if model_ready else None
    if cached is not None:
        model_ready, off_reason, analyst_on = False, "cached", False
    if model_ready:
        try:
            slot = spend.start_run(conn, "game_plan", pipeline.quota_timezone(), user_id=user.user_id)
        except spend.CapRefused:
            model_ready, off_reason, analyst_on = False, "spend_cap", False
    query_id, left = None, None
    if model_ready:
        try:
            qt_id = pipeline._question_text_id(conn, question)
            query_id, left = pipeline.reserve(conn, user.user_id, qt_id, pipeline.visitor_hash(visitor),
                                              role=user.role, kind="game_plan")
            if query_id is None:
                raise HTTPException(status_code=429, detail="You have used today's game plans.")
            set_mode(conn, query_id, "game_plan")
        except BaseException:
            slot.release()  # no stream will run: free the money now
            raise
    else:
        query_id = _open_rules_row(conn, user, visitor, question)

    def stream():
        try:
            yield from _stream()
        finally:
            if slot is not None:
                slot.release()

    def _stream():
        started = time.monotonic()
        try:
            inputs = get_gameplan_inputs(opp_id, venue_id, date, own_team_id=own_id, announced=announced)
        except Exception as error:  # noqa: BLE001 - the user gets a short message; the log keeps the type
            yield json.dumps({"stage": "error", "reason": "data", "counted": False,
                              "message": "Could not read the data for this plan." + (NOT_COUNTED_NOTE if model_ready
                                                                                     else "")}) + "\n"
            if query_id:
                _finish(query_id, "failed", f"{pipeline.NOT_COUNTED}data: {type(error).__name__}", started, None,
                        record=run_record(None, None, "data", type(error).__name__))
            return
        yield json.dumps({"stage": "inputs", "query_id": query_id, "quota_left": left, "opponent": opp_name,
                          "venue": venue_name, "date": date, "own_team": own_name, "model": model_ready,
                          "analyst": analyst_on, "competition": frame["competition"],
                          "likely_xi": [p["name"] for p in inputs["likely_xi"]["players"]],
                          "window": inputs["window"], "ms": inputs["ms"], "data": data_view(inputs)},
                         default=str) + "\n"
        if off_reason == "cached":
            yield json.dumps({"stage": "plan", **cached, "model_used": True, "counted": False, "cached": True,
                              "reason": "cached", "message": OFF_MESSAGES["cached"],
                              "ms": int((time.monotonic() - started) * 1000)}, default=str) + "\n"
            if query_id:
                _finish(query_id, "ok", None, started, None, record=[{
                    "record": "game_plan_run", "status": "cached", "counted": False, "model_used": False,
                    "reason": "cached", "inputs_digest": inputs_digest(inputs), "evidence_ids": len(evidence_ids(inputs)),
                    "accepted": cached.get("accepted"), "rejected": cached.get("rejected")}])
            return
        if not model_ready:
            r = make_plan(opp_id, venue_id, date, None, own_team_id=own_id, inputs=inputs)
            yield plan_event(r, started, off_reason, OFF_MESSAGES[off_reason])
            if query_id:
                _finish(query_id, "ok", None, started, r, record=run_record(inputs, r, off_reason))
            return
        labels = {"opponent": opp_name, "venue": venue_name, "own_team": own_name,
                  "competition": frame["competition"]}
        cancel = threading.Event()
        provider = CancelProvider(slot.wrap(LazyProvider()), cancel)  # W-44a: no new turn after the client left
        try:
            if analyst_on:
                held: dict = {}
                yield from stream_events(lambda emit: held.__setitem__("r", make_plan(
                    opp_id, venue_id, date, provider, own_team_id=own_id, inputs=inputs,
                    deadline_s=ANALYST_DEADLINE_S, labels=labels, analyst_mode=True, emit=emit, slot=slot)),
                    cancel)
                r = held["r"]
            else:  # also in a thread, so the stream sends a heartbeat line while the model writes (AE-Q2)
                held = {}
                yield from stream_events(lambda emit: held.__setitem__("r", make_plan(
                    opp_id, venue_id, date, provider, own_team_id=own_id, inputs=inputs,
                    deadline_s=MODEL_DEADLINE_S, labels=labels, slot=slot)), cancel)
                r = held["r"]
        except GeneratorExit:
            _client_left(query_id, started, "game_plan_run", "game_plan")
            raise
        except Exception as error:  # noqa: BLE001 - a fault in our code: show the rules plan, do not count it
            reason = error.kind if isinstance(error, ModelError) else "error"
            r = PlanResult("model_error", error_kind=reason, error=f"{type(error).__name__}: {error}"[:500])
            try:
                r.plan = r.rules_plan = build_rules_plan(inputs)
            except Exception:  # noqa: BLE001
                r.plan = None
        if r.plan is None:
            _finish(query_id, "failed", f"{pipeline.NOT_COUNTED}{r.error_kind}: {r.error}"[:500], started, r,
                    record=run_record(inputs, r), slot=slot)
            yield json.dumps({"stage": "error", "reason": r.error_kind or "error", "counted": False,
                              "message": failure_message(r.error_kind) + NOT_COUNTED_NOTE}) + "\n"
            return
        if r.status == "ok":
            # saved before the plan is sent: a closed tab must not hide the cost
            _finish(query_id, "ok", None, started, r, record=run_record(inputs, r), slot=slot)
            runcache.put("game_plan", cache_req, {"plan": r.plan, "models": r.models, "questions": r.questions,
                                                  "accepted": len(r.accepted), "rejected": len(r.rejected)})
            yield plan_event(r, started)
            return
        reason = fail_reason(r)
        detail = r.error if r.status == "model_error" else "; ".join(r.problems)
        _finish(query_id, "time_limit" if reason == "timeout" else "failed",
                f"{pipeline.NOT_COUNTED}{reason}: {detail}"[:500], started, r, record=run_record(inputs, r), slot=slot)
        yield plan_event(r, started, reason, failure_message(reason) + DATA_ONLY_NOTE + NOT_COUNTED_NOTE)

    return StreamingResponse(stream(), media_type="application/x-ndjson")


# ---------------------------------------------------------------- player plan (plan v3 W-9, W-17)

class PlayerPlanBody(BaseModel):
    player: str = Field(min_length=1, max_length=80)  # warehouse player_id or a name
    opponent: str = Field(min_length=2, max_length=80)  # the bowling side
    venue: str = Field(min_length=2, max_length=120)
    date: datetime.date  # the match date: every pack row is before it
    data_only: bool = False  # the pack only, no model


PLAYER_MESSAGES = {
    "no_model": "The plan model is not on now. The data pack below is complete; section 6 (the written plan) is "
                "not there. Your game plans for today were not used.",
    "spend_cap": "The plan model has reached today's spend limit for the app. The data pack below is complete; "
                 "section 6 is not there. Your game plans for today were not used.",
    "data_only": "You asked for the data pack only. It does not use your game plans for today.",
    "cached": "This plan was made earlier for the same match and the same data. It did not use your game plans.",
}


def _player(name: str) -> tuple[int, str]:
    if re.fullmatch(r"[0-9]{1,9}", name):
        rows = ask_warehouse().query("SELECT COALESCE(full_name, scorecard_name) FROM core_player WHERE player_id = :id",
                                     {"id": int(name)}).rows
        if not rows:
            raise HTTPException(status_code=400, detail=f"Unknown player: {name}")
        return int(name), str(rows[0][0])
    out = resolve_entities(ToolContext(allowed=frozenset()), [name], ["player"])
    matches = [m for m in out["results"][0]["matches"] if m["entity_type"] == "player"]
    if not matches:
        raise HTTPException(status_code=400, detail=f"Unknown player: {name}")
    if len(matches) > 1 and matches[0]["score"] == matches[1]["score"]:
        raise HTTPException(status_code=400, detail=f"More than one player matches '{name}': " +
                                                    ", ".join(m["name"] for m in matches[:4]))
    return int(matches[0]["entity_id"]), matches[0]["name"]


def _pack_charts(pack: dict) -> dict:
    """A-2 (plan v4): chart specs from the pack (code-made; every number is a pack cell). A chart error never stops
    the plan: the page then shows the pack tables."""
    try:
        return plan_charts.specs(pack)
    except Exception:  # noqa: BLE001
        log.exception("player plan charts failed")
        return {"charts": [], "more": []}


@router.post("/player", dependencies=[Depends(require_csrf_header)])
def player_plan(body: PlayerPlanBody, request: Request, response: Response, visitor: str = Depends(visitor_id),
                user: User = Depends(require_user), conn: Connection = Depends(get_conn)):
    """Streams NDJSON: {"stage": "pack", ...} (sections 1-5, 7, 8 from SQL and section 9 match reports from the text
    index, about 1 s), then {"stage": "plan", "section6", ...}: section 6 from one model call, checked by code; None when the model is off or fails (the pack
    is the fallback). Quota: only a section 6 with model text uses one of the user's game plans."""
    pid, player_name = _player(body.player)
    opp_id, opp_name = _resolve(body.opponent, "team")
    venue_id, venue_name = _resolve(body.venue, "venue")
    date = body.date.isoformat()
    question = f"Player plan v {player_name} for {opp_name} at {venue_name} on {date}"
    frame = context.frame(ask_warehouse(), opp_id)
    slot = None
    if body.data_only:
        model_ready, off_reason = False, "data_only"
    elif not llm.configured():
        model_ready, off_reason = False, "no_model"
    else:
        model_ready, off_reason = True, None
    cache_req = {"player": pid, "opponent": opp_id, "venue": venue_id, "as_of": date}
    cached = runcache.get("player_plan", cache_req) if model_ready else None
    if cached is not None:
        model_ready, off_reason = False, "cached"
    if model_ready:
        try:
            slot = spend.start_run(conn, "player_plan", pipeline.quota_timezone(), user_id=user.user_id)
        except spend.CapRefused:
            model_ready, off_reason = False, "spend_cap"
    query_id, left = None, None
    if model_ready:
        try:
            qt_id = pipeline._question_text_id(conn, question)
            query_id, left = pipeline.reserve(conn, user.user_id, qt_id, pipeline.visitor_hash(visitor),
                                              role=user.role, kind="game_plan")
            if query_id is None:
                raise HTTPException(status_code=429, detail="You have used today's game plans.")
            set_mode(conn, query_id, "game_plan")
        except BaseException:
            slot.release()
            raise
    else:
        query_id = _open_rules_row(conn, user, visitor, question)

    def stream():
        try:
            yield from _stream()
        finally:
            if slot is not None:
                slot.release()

    def _stream():
        started = time.monotonic()
        try:
            pack = build_player_pack(pid, opp_id, venue_id, date)
            hand = pack["sections"]["1_snapshot"].get("batting_hand")
            templates = context.field_templates(ask_warehouse(), {hand} if hand else None)
        except Exception as error:  # noqa: BLE001 - the user gets a short message; the log keeps the type
            yield json.dumps({"stage": "error", "reason": "data", "counted": False,
                              "message": "Could not read the data for this plan."
                                         + (NOT_COUNTED_NOTE if model_ready else "")}) + "\n"
            if query_id:
                _finish(query_id, "failed", f"{pipeline.NOT_COUNTED}data: {type(error).__name__}", started, None,
                        record=[{"record": "player_plan_run", "status": "error", "reason": "data",
                                 "error": type(error).__name__}], agent="player_plan")
            return
        yield json.dumps({"stage": "pack", "query_id": query_id, "quota_left": left, "player": player_name,
                          "opponent": opp_name, "venue": venue_name, "date": date, "model": model_ready,
                          "competition": frame["competition"], "pack": pack, "field_templates": templates,
                          "charts": _pack_charts(pack)},
                         default=str) + "\n"
        head = {"record": "player_plan_run", "inputs_digest": inputs_digest(pack),
                "evidence_ids": len(evidence_ids(pack))}
        if not model_ready:
            event = {"stage": "plan", "section6": None, "model_used": False, "counted": False,
                     "reason": off_reason, "message": PLAYER_MESSAGES[off_reason]}
            if off_reason == "cached":
                event.update({**cached, "model_used": True, "cached": True})
            event["ms"] = int((time.monotonic() - started) * 1000)
            yield json.dumps(event, default=str) + "\n"
            if query_id:
                _finish(query_id, "ok", None, started, None, agent="player_plan",
                        record=[{**head, "status": off_reason, "counted": False, "reason": off_reason}])
            return
        held: dict = {}
        cancel = threading.Event()

        def work(emit):
            emit({"stage": "writing"})
            held["w"] = write_section6(pack, CancelProvider(slot.wrap(LazyProvider()), cancel),
                                       field_templates=templates, competition=frame["competition"])
        try:
            yield from stream_events(work, cancel)  # heartbeat lines while the model writes
            w = held["w"]
        except GeneratorExit:
            _client_left(query_id, started, "player_plan_run", "player_plan")
            raise
        except Exception as error:  # noqa: BLE001 - a fault in our code: the pack stands, not counted
            w = WriteResult("model_error", error_kind=error.kind if isinstance(error, ModelError) else "error",
                            error=f"{type(error).__name__}: {error}"[:500])
        record = [{**head, "status": w.status, "counted": w.status == "ok", "reason": None if w.status == "ok"
                   else (w.error_kind or w.status), "error": w.error, "submitted": w.submitted,
                   "accepted": w.accepted, "rejected": w.rejected, "turns": w.turns, "deadline_s": PLAYER_DEADLINE_S}]
        if w.status == "ok":
            _finish(query_id, "ok", None, started, w, record=record, slot=slot, agent="player_plan")
            runcache.put("player_plan", cache_req, {"section6": w.section, "models": w.models,
                                                    "accepted": w.accepted, "rejected": w.rejected})
            yield json.dumps({"stage": "plan", "section6": w.section, "model_used": True, "counted": True,
                              "reason": None, "message": None, "accepted": w.accepted, "rejected": w.rejected,
                              "models": w.models, "ms": int((time.monotonic() - started) * 1000)},
                             default=str) + "\n"
            return
        reason = w.error_kind or w.status
        _finish(query_id, "time_limit" if reason == "timeout" else "failed",
                f"{pipeline.NOT_COUNTED}{reason}: {w.error or '; '.join(str(r) for r in w.rejected)}"[:500], started,
                w, record=record, slot=slot, agent="player_plan")
        yield json.dumps({"stage": "plan", "section6": None, "model_used": False, "counted": False, "reason": reason,
                          "message": _player_failure(reason) + " The data pack above is complete." + NOT_COUNTED_NOTE,
                          "rejected": w.rejected, "ms": int((time.monotonic() - started) * 1000)},
                         default=str) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


HEARTBEAT_S = 15.0  # a line at least this often, so no proxy closes a quiet stream


def stream_events(work, cancel: threading.Event | None = None):
    """Run work(emit) in a thread and yield each event it emits as an NDJSON line, with a heartbeat line at least
    every HEARTBEAT_S while it is quiet. Re-raises an error from work.
    W-44a: when the client leaves (the server closes this generator before work ends), `cancel` is set. Give the
    work a CancelProvider(provider, cancel): it then starts no new model turn, so the spend stops."""
    events: queue.Queue = queue.Queue()
    failed: list[BaseException] = []
    ended = False

    def run():
        try:
            work(events.put)
        except BaseException as error:  # noqa: BLE001 - raised again in the stream
            failed.append(error)
        finally:
            events.put(None)

    threading.Thread(target=run, name="gameplan-analyst", daemon=True).start()
    try:
        while True:
            try:
                ev = events.get(timeout=HEARTBEAT_S)
            except queue.Empty:
                yield json.dumps({"stage": "wait"}) + "\n"
                continue
            if ev is None:
                break
            yield json.dumps(ev, default=str) + "\n"
        ended = True
    finally:
        if not ended and cancel is not None:
            cancel.set()  # the client left: no new model turn
    if failed:
        raise failed[0]


CLIENT_LEFT = "client_left"


class CancelProvider:
    """W-44a: a provider that starts no new model turn (chat step or structured call) after `cancel` is set.
    A turn that is already running ends normally; the spend slot counts it."""

    def __init__(self, inner, cancel: threading.Event):
        self._inner, self._cancel = inner, cancel

    def __getattr__(self, attr):
        return getattr(self._inner, attr)

    def check(self) -> None:
        if self._cancel.is_set():
            raise ModelError("the client closed the stream: no new model turn", kind="cancelled")

    def chat(self, role: str, **kw):
        return _CancelChat(self._inner.chat(role, **kw), self)

    def structured(self, role: str, **kw):
        self.check()
        return self._inner.structured(role, **kw)


class _CancelChat:
    def __init__(self, inner, owner: CancelProvider):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_owner", owner)

    def __getattr__(self, attr):
        return getattr(self._inner, attr)

    def __setattr__(self, name, value):  # the plan agent sets deadline and allow_restart on the chat
        setattr(self._inner, name, value)

    def step(self):
        self._owner.check()
        return self._inner.step()


def _client_left(query_id: int | None, started: float, record: str, agent: str) -> None:
    """The client closed the stream before the plan came: the run is not counted. The spend slot writes the cost
    of any turn that was still running when it settles (stop_reason 'late_turns')."""
    if not query_id:
        return
    try:
        _finish(query_id, "failed", f"{pipeline.NOT_COUNTED}{CLIENT_LEFT}: the page was closed", started, None,
                record=[{"record": record, "status": CLIENT_LEFT, "counted": False, "reason": CLIENT_LEFT}],
                agent=agent)
    except Exception:  # noqa: BLE001 - the stream is gone; the log must not raise here
        pass


def fail_reason(r: PlanResult) -> str | None:
    if r.status == "model_error":
        return r.error_kind
    return {"rejected": "rejected", "no_submit": "no_submit", "rules": "no_model"}.get(r.status)


def plan_event(r: PlanResult, started: float, reason: str | None = None, message: str | None = None) -> str:
    return json.dumps({"stage": "plan", "plan": r.plan, "model_used": r.status == "ok", "questions": r.questions,
                       "counted": r.status == "ok", "reason": reason, "message": message,
                       "accepted": len(r.accepted), "rejected": len(r.rejected), "models": r.models,
                       "ms": int((time.monotonic() - started) * 1000)}, default=str) + "\n"


NOT_COUNTED_NOTE = " This plan was not counted against your daily game plans."
DATA_ONLY_NOTE = " The text below is the data-only version: code wrote it from the numbers, with no model."
NO_MODEL_MESSAGE = ("The plan model is not on now, so the text below is the data-only version: code wrote it from "
                    "the numbers. Your game plans for today were not used.")
OFF_MESSAGES = {
    "no_model": NO_MODEL_MESSAGE,
    "spend_cap": ("The plan model has reached today's spend limit for the app, so the text below is the data-only "
                  "version: code wrote it from the numbers. Your game plans for today were not used."),
    "cached": "This plan was made earlier for the same match and the same data. It did not use your game plans.",
    "data_only": ("You asked for the data-only version: code wrote the text below from the numbers, with no model. "
                  "It does not use your game plans for today."),
}
FAILURES = {
    "daily_quota": "The plan model has reached its daily limit, so it did not write the plan.",
    "rate_limit": "The plan model is busy (too many requests this minute), so it did not write the plan.",
    "server": "The plan model had a server error (it is busy), so it did not write the plan.",
    "network": "Could not reach the plan model (network error), so it did not write the plan.",
    "timeout": f"The plan model did not finish within {MODEL_DEADLINE_S:g} s, so the run was stopped.",
    "auth": "The plan model refused our key. An admin must fix the set-up.",
    "config": "The plan model is not set up. An admin must fix it.",
    "bad_request": "The plan model refused the request. An admin will look at it.",
    "rejected": "Too few parts of the model's plan passed the number checks, so it is not used. It is saved for an "
                "admin.",
    "no_submit": "The plan model stopped before it sent its plan. The run is saved for an admin.",
}


def failure_message(reason: str | None) -> str:
    return FAILURES.get(reason or "", f"The plan model failed on our side ({reason or 'unknown error'}).")


def _player_failure(reason: str | None) -> str:
    if reason == "timeout":
        return f"The plan model did not finish within {PLAYER_DEADLINE_S:g} s, so the run was stopped."
    return failure_message(reason).replace("did not write the plan", "did not write section 6")


RUN_LOG_MAX_CHARS = 90000  # log_agent_run keeps 100000 characters of JSON; stay under it so the JSON stays whole


def run_record(inputs: dict | None, r: PlanResult | None = None, reason: str | None = None,
               error: str | None = None) -> list[dict]:
    """What app_agent_runs.tool_calls keeps for one game plan run: a summary first, then the tool calls."""
    if r is not None and r.status != "ok":
        reason = reason or fail_reason(r)
        error = error or r.error
    head = {"record": "game_plan_run", "status": r.status if r is not None else "error",
            "counted": r is not None and r.status == "ok", "model_used": r is not None and r.status == "ok",
            "reason": reason, "error": error,
            "problems": list(r.problems) if r is not None else [],
            "plan": r.plan if r is not None else None,
            "accepted": list(r.accepted) if r is not None else [],
            "rejected": list(r.rejected) if r is not None else [],
            "counts": (r.plan or {}).get("counts") if r is not None else None,
            "inputs_digest": inputs_digest(inputs) if inputs else None,
            "inputs_ms": inputs.get("ms") if inputs else None,
            "evidence_ids": len(evidence_ids(inputs)) if inputs else 0,
            "turns": r.turns if r is not None else 0, "submits": r.submits if r is not None else 0,
            "questions": list(r.questions) if r is not None else [],
            "deadline_s": MODEL_DEADLINE_S}
    calls = list(r.tool_calls) if r is not None else []
    if len(json.dumps([head] + calls, default=str)) > RUN_LOG_MAX_CHARS:
        head["plan"] = {"dropped": "too large for the run log", "counts": head["counts"]}
    while calls and len(json.dumps([head] + calls, default=str)) > RUN_LOG_MAX_CHARS:
        calls.pop()
    return [head] + calls


def _finish(query_id: int, status: str, error: str | None, started: float, r: PlanResult | None = None, *,
            record: list[dict] | None = None, slot=None, agent: str = "game_plan") -> None:
    """Close the query_log row and save the run (every run, also a failed one; model 'none' when no model
    turn came back)."""
    ms = int((time.monotonic() - started) * 1000)
    with connection() as conn:
        pipeline._finish(conn, query_id, status, None, error, None, ms)
        if r is not None or record is not None:
            stop = r.status if r is not None else (record[0].get("status") if record else None) or "error"
            if r is not None and r.status == "model_error":
                stop = f"model_error:{r.error_kind}"
            log_agent_run(conn, query_id, agent, (", ".join(r.models) if r is not None else "") or "none",
                          r.usage if r is not None else None, r.cost_usd if r is not None else 0.0, record, stop, ms)
            if slot is not None and r is not None:
                slot.logged(r.cost_usd)


# ---------------------------------------------------------------- read-only helpers for the page (Day 3)

TEAM_SEASONS = 3  # a team is in the picker when it played an IPL match in the last 3 years of IPL data
VENUE_SEASONS = 5  # a ground is in the picker when it held an IPL match in the last 5 years of IPL data
OPTIONS_TTL_S = 3600
_options_cache: dict = {}
_options_lock = threading.Lock()


def _years_before(d, years: int) -> str:
    d = datetime.date.fromisoformat(str(d)[:10])
    return d.replace(year=d.year - years, day=min(d.day, 28)).isoformat()


def picker_options(wh=None) -> dict:
    """IPL teams (one row per franchise, its latest name and team_id), IPL grounds and the squad seasons in the
    warehouse. Read-only; no user text reaches the SQL."""
    wh = wh or ask_warehouse()
    last = wh.query("SELECT MAX(match_date) FROM matches WHERE competition_id = :ipl",
                    {"ipl": IPL_COMPETITION_ID}).scalar()
    if last is None:
        return {"teams": [], "venues": [], "squads": [], "last_ipl_date": None}
    rows = wh.query("""
SELECT t.canonical_team_id AS franchise, t.team_id, t.name, MAX(m.match_date) AS last_date
FROM matches m JOIN teams t ON t.team_id = m.team1_id OR t.team_id = m.team2_id
WHERE m.competition_id = :ipl AND m.match_date >= :since
GROUP BY t.canonical_team_id, t.team_id, t.name""",
                    {"ipl": IPL_COMPETITION_ID, "since": _years_before(last, TEAM_SEASONS)}).dicts()
    latest: dict = {}
    for r in rows:
        key = r["franchise"] if r["franchise"] is not None else r["team_id"]
        if key not in latest or str(r["last_date"]) > str(latest[key]["last_date"]):
            latest[key] = r
    teams = sorted(({"team_id": r["team_id"], "name": r["name"]} for r in latest.values()), key=lambda t: t["name"])
    venues = wh.query("""
SELECT v.venue_id, v.name, v.city, COUNT(*) AS matches, MAX(m.match_date) AS last_date
FROM matches m JOIN core_venue v ON v.venue_id = m.venue_id
WHERE m.competition_id = :ipl AND m.match_date >= :since
GROUP BY v.venue_id, v.name, v.city ORDER BY v.name""",
                      {"ipl": IPL_COMPETITION_ID, "since": _years_before(last, VENUE_SEASONS)}).dicts()
    try:
        squad_rows = wh.query("SELECT season, joined_how FROM stg_ipl_squads GROUP BY season, joined_how").dicts()
    except Exception:  # noqa: BLE001 - the Postgres warehouse has no stg_ipl_squads table
        squad_rows = []
    hows: dict[int, set] = {}
    for r in squad_rows:
        hows.setdefault(int(r["season"]), set()).update(str(r["joined_how"] or "").split(";"))
    squads = [{"season": s, "retained_only": "auction" not in h and "replacement" not in h}
              for s, h in sorted(hows.items())]
    teams = [{**t, "group": "IPL"} for t in teams]
    venue_rows = [{"venue_id": v["venue_id"], "name": v["name"], "city": v["city"],
                   "ipl_matches": v["matches"], "last_ipl_date": str(v["last_date"])[:10]} for v in venues]
    fixtures = _t20i_options(wh, teams, venue_rows)
    return {"teams": teams, "venues": venue_rows, "fixtures": fixtures,
            "squads": squads, "last_ipl_date": str(last)[:10],
            "note": f"IPL teams with a match in the last {TEAM_SEASONS} years, Full-member national teams with a T20I "
                    f"in the last {TEAM_SEASONS} years, IPL grounds with a match in the last {VENUE_SEASONS} years, "
                    "and the teams and grounds of upcoming fixtures."}


FIXTURE_LEAGUES = ("T20I", "IPL")
MAX_FIXTURES = 30


def _t20i_options(wh, teams: list[dict], venues: list[dict]) -> list[dict]:
    """W-16: add Full-member national teams (group 'T20I') and the grounds of upcoming fixtures to the pickers (in
    place), and return the upcoming T20I and IPL fixtures with all IDs known, after the last match in the data and from today."""
    last = wh.query("SELECT MAX(match_date) FROM matches").scalar()
    since = _years_before(last, TEAM_SEASONS)
    nat = wh.query("""
SELECT DISTINCT t.team_id, t.name FROM matches m JOIN teams t ON t.team_id = m.team1_id OR t.team_id = m.team2_id
WHERE m.competition_id = :t20i AND m.match_date >= :since AND t.is_international AND t.member_status = 'Full'""",
                   {"t20i": T20I_COMPETITION_ID, "since": since}).dicts()
    try:
        fx = wh.query("""
SELECT f.fixture_id, f.league, f.match_date, f.local_start_time, f.team1_id, f.team2_id, f.team1_name, f.team2_name,
       f.venue_id, v.name AS venue_name, v.city
FROM ref_fixtures f JOIN core_venue v ON v.venue_id = f.venue_id
WHERE f.league IN ('T20I', 'IPL') AND NOT f.is_placeholder AND f.team1_id IS NOT NULL AND f.team2_id IS NOT NULL
  AND f.match_date > :last AND f.match_date >= :today ORDER BY f.match_date, f.fixture_id""",
                      {"last": str(last)[:10], "today": datetime.date.today().isoformat()}).dicts()[:MAX_FIXTURES]
    except Exception:  # noqa: BLE001 - the Postgres warehouse has no ref_fixtures table
        fx = []
    have = {t["team_id"] for t in teams}
    names = {r["team_id"]: r["name"] for r in nat}
    for f in fx:
        if f["league"] == "T20I":
            names.setdefault(f["team1_id"], f["team1_name"])
            names.setdefault(f["team2_id"], f["team2_name"])
    teams += sorted(({"team_id": t, "name": n, "group": "T20I"} for t, n in names.items() if t not in have),
                    key=lambda t: t["name"])
    have_v = {v["venue_id"] for v in venues}
    for f in fx:
        if f["venue_id"] not in have_v:
            venues.append({"venue_id": f["venue_id"], "name": f["venue_name"], "city": f["city"], "ipl_matches": None,
                           "last_ipl_date": None})
            have_v.add(f["venue_id"])
    venues.sort(key=lambda v: v["name"] or "")
    return [{"fixture_id": f["fixture_id"], "league": f["league"], "date": str(f["match_date"])[:10],
             "start": f["local_start_time"], "team1_id": f["team1_id"], "team2_id": f["team2_id"],
             "team1": f["team1_name"], "team2": f["team2_name"], "venue_id": f["venue_id"],
             "venue": f["venue_name"], "city": f["city"]} for f in fx]


@router.get("/options")
def options() -> dict:
    """The pickers' lists (cached for an hour; the warehouse changes only when the data is reloaded)."""
    with _options_lock:
        hit = _options_cache.get("v")
        if hit and time.monotonic() - hit[0] < OPTIONS_TTL_S:
            return hit[1]
    out = picker_options()
    with _options_lock:
        _options_cache["v"] = (time.monotonic(), out)
    return out


_IDS = re.compile(r"^\d{1,7}(,\d{1,7}){0,39}$")


@router.get("/page-ids")
def page_ids(ids: str = Query(..., max_length=400), conn: Connection = Depends(get_pages_conn)) -> dict:
    """Warehouse player IDs -> stat-page player IDs, matched on cricsheet_key (at most 40 IDs). A player who is not
    on the stat pages is left out, and the page shows no link for him."""
    if not _IDS.match(ids):
        raise HTTPException(status_code=400, detail="ids must be up to 40 numbers, comma-separated")
    wanted = sorted({int(i) for i in ids.split(",")})
    marks = ", ".join(f":p{i}" for i in range(len(wanted)))
    keys = {r[1]: int(r[0]) for r in ask_warehouse().query(
        f"SELECT player_id, cricsheet_key FROM core_player WHERE player_id IN ({marks})",
        {f"p{i}": v for i, v in enumerate(wanted)}).rows if r[1]}
    if not keys:
        return {"ids": {}}
    names = list(keys)
    marks = ", ".join(f"%(k{i})s" for i in range(len(names)))
    rows = conn.execute(f"SELECT player_id, cricsheet_key FROM players WHERE cricsheet_key IN ({marks})",
                        {f"k{i}": k for i, k in enumerate(names)}).fetchall()
    return {"ids": {str(keys[r["cricsheet_key"]]): int(r["player_id"]) for r in rows if r["cricsheet_key"] in keys}}
