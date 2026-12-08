"""Mock IPL 2027 auction (PRD v2 4.5). The bidding runs in the browser (web/src/auction/engine.ts) with no
model call. The API serves the state once: pool, price bands, team state, reviewed team plans and rules.

GET  /api/auction/state           anyone (guests too, with no salary fields; it works after the daily spend cap)
GET  /api/auction/runs            signed-in: my saved runs
POST /api/auction/runs            signed-in: save a finished run
POST /api/auction/assistant       signed-in, switch agent_auction_assistant: the AI plans one team's auction
                                  (app/analyst/auction.py; streams NDJSON; uses a daily game plan when it works)
POST /api/auction/question        signed-in: one question about the pool (W-20; one Ask question when it works)
GET  /api/auction/plan/{plan_id}  signed-in, owner: the newest version of an AI plan, its versions and chat turns
POST /api/auction/plan/{plan_id}/chat  signed-in, owner: one chat turn (a question or a change; plan v4 X-5)
Admin: pool versions, CSV upload, team plans (generate, review) under /api/admin/auction.
"""
from __future__ import annotations

import json
import logging
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app import appsettings, llm, runcache
from app.accounts import User, current_user, require_admin, require_csrf_header, require_user
from app.analyst import auction as auction_agent
from app.ask import pipeline
from app.ask.agent_step import log_agent_run, set_mode
from app.auction import plan_chat
from app.auction import plans as plans_mod
from app.auction import pool as pool_mod
from app.db import connection, get_conn
from app.llm import LazyProvider, spend
from app.routers import gameplan as gameplan_router
from app.routers.ask import visitor_id

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auction")
admin = APIRouter(prefix="/api/admin/auction", dependencies=[Depends(require_admin)])
_lock = threading.Lock()
_generated: dict[int, dict] = {}


def _plans_for(conn: Connection | None, pool: dict) -> dict[str, dict]:
    """Stored plans for this pool version, else plans made now by rules (not reviewed)."""
    stored = plans_mod.stored_plans(conn, pool["pool_version"]) if conn is not None else {}
    if stored:
        return stored
    with _lock:
        if pool["pool_version"] not in _generated:
            _generated[pool["pool_version"]] = plans_mod.make_all(pool)
        return _generated[pool["pool_version"]]


GUEST_HIDDEN = ("salary_cr", "last_price_cr")  # salaries are not sent to guests (W-10, Q8 of 3 Dec)


def _guest_view(players: list[dict], teams: list[dict]) -> tuple[list[dict], list[dict]]:
    """Copies with no salary fields. The engine does not read them; the price bar shows no last-price mark."""
    players = [{k: v for k, v in p.items() if k not in GUEST_HIDDEN} for p in players]
    teams = [{**t, "retained": [{k: v for k, v in r.items() if k not in GUEST_HIDDEN} for r in t["retained"]]}
             for t in teams]
    return players, teams


@router.get("/state")
def state(conn: Connection = Depends(get_conn), user: User | None = Depends(current_user)) -> dict:
    pool = pool_mod.active_pool(conn)
    plans = _plans_for(conn, pool)
    require_review = bool(appsettings.get(conn, "auction_require_review"))
    agents_on = bool(appsettings.get(conn, "agent_auction_teams")) if conn is not None else False
    teams = []
    for t in pool_mod.team_state():
        plan = plans.get(t["team"])
        plan = plans_mod.live_targets(plan, agents_on) if plan else plan
        reviewed = bool(plan and plan.get("reviewed_by"))
        live = plan if plan and (reviewed or not require_review) else None
        if live:  # this page is public: no admin email
            live = {k: v for k, v in live.items() if k not in ("reviewed_by", "reviewed_at")}
        teams.append({**t, "plan": live, "plan_status": "reviewed" if reviewed else "draft" if plan else "none"})
    players = pool["players"]
    if user is None:
        players, teams = _guest_view(players, teams)
    return {"pool": {"version": pool["pool_version"], "label": pool["label"], "source": pool["source"],
                     "derived": pool["source"] == "derived", "model_card": pool.get("model_card")},
            "players": players, "teams": teams, "rules": pool_mod.rules(),
            "plans_live": sum(1 for t in teams if t["plan"]), "require_review": require_review}


class RunBody(BaseModel):
    pool_version: int
    team: str = Field(min_length=2, max_length=5)
    seed: int = Field(ge=0, le=2**31)
    summary: dict


@router.post("/runs", dependencies=[Depends(require_csrf_header)])
def save_run(body: RunBody, user: User = Depends(require_user), conn: Connection = Depends(get_conn)) -> dict:
    if not appsettings.table_exists(conn, "auction_runs"):
        raise HTTPException(status_code=409, detail="Saved runs are not set up yet (the Phase 3 migration).")
    if body.team not in pool_mod.TEAM_IDS:
        raise HTTPException(status_code=422, detail="Unknown team.")
    teams = body.summary.get("teams")  # the saved-runs list reads summary.teams (engine.ts summary())
    if not isinstance(teams, list) or not all(isinstance(t, dict) for t in teams):
        raise HTTPException(status_code=422, detail="The run summary has no list of teams.")
    try:
        size = len(json.dumps(body.summary, allow_nan=False))
    except ValueError:
        raise HTTPException(status_code=422, detail="The run summary has a value that is not a number.") from None
    if size > 60_000:
        raise HTTPException(status_code=413, detail="The run summary is too large.")
    with conn.transaction():
        n = conn.execute("SELECT COUNT(*) AS n FROM auction_runs WHERE user_id = %(u)s",
                         {"u": user.user_id}).fetchone()["n"]
        if n >= 50:  # keep the 50 newest
            conn.execute("DELETE FROM auction_runs WHERE run_id IN (SELECT run_id FROM auction_runs WHERE user_id = "
                         "%(u)s ORDER BY created_at LIMIT %(k)s)", {"u": user.user_id, "k": n - 49})
        row = conn.execute(
            "INSERT INTO auction_runs (user_id, pool_version, team, seed, summary) VALUES (%(u)s, %(v)s, %(t)s, "
            "%(s)s, %(j)s) RETURNING run_id, created_at",
            {"u": user.user_id, "v": body.pool_version, "t": body.team, "s": body.seed, "j": Jsonb(body.summary)},
        ).fetchone()
    return row


@router.get("/runs")
def my_runs(user: User = Depends(require_user), conn: Connection = Depends(get_conn)) -> dict:
    if not appsettings.table_exists(conn, "auction_runs"):
        return {"runs": [], "enabled": False}
    rows = conn.execute("SELECT run_id, pool_version, team, seed, summary, created_at FROM auction_runs "
                        "WHERE user_id = %(u)s ORDER BY created_at DESC LIMIT 50", {"u": user.user_id}).fetchall()
    return {"runs": rows, "enabled": True}


@router.get("/me")
def me(user: User | None = Depends(current_user)) -> dict:
    return {"can_save": user is not None}


# ---------------------------------------------------------------- admin

@admin.get("")
def admin_view(conn: Connection = Depends(get_conn)) -> dict:
    pool = pool_mod.active_pool(conn)
    plans = _plans_for(conn, pool)
    return {"pools": pool_mod.pools(conn), "active": pool["pool_version"], "model_card": pool.get("model_card"),
            "stored": appsettings.table_exists(conn, "auction_team_plans") and
            bool(plans_mod.stored_plans(conn, pool["pool_version"])),
            "migrated": appsettings.migrated(conn),
            "require_review": bool(appsettings.get(conn, "auction_require_review")),
            "plans": [{"team": team, "source": p.get("source", "rules"), "reviewed_by": p.get("reviewed_by"),
                       "reviewed_at": p.get("reviewed_at"), "gaps": p["gaps"], "modifiers": p["modifiers"],
                       "overseas_policy": p["overseas_policy"], "targets": p["targets"][:8],
                       "history": p.get("history")} for team, p in sorted(plans.items())]}


def _need_tables(conn: Connection) -> None:
    if not appsettings.table_exists(conn, "auction_pools"):
        raise HTTPException(status_code=409, detail="Run the Phase 3 migration first (python db/migrate.py --execute).")


@admin.post("/plans/generate", dependencies=[Depends(require_csrf_header)])
def generate_plans(conn: Connection = Depends(get_conn)) -> dict:
    """Make the 10 plans by rules for the active pool and store them for review. Reviewed plans are kept."""
    _need_tables(conn)
    pool = pool_mod.active_pool(conn)
    plans = plans_mod.make_all(pool)
    n = plans_mod.save_plans(conn, pool, plans)
    with _lock:
        _generated.pop(pool["pool_version"], None)
    return {"pool_version": pool["pool_version"], "stored": n}


class ReviewBody(BaseModel):
    approve: bool = True


@admin.post("/plans/{team}/review", dependencies=[Depends(require_csrf_header)])
def review_plan(team: str, body: ReviewBody, user: User = Depends(require_admin),
                conn: Connection = Depends(get_conn)) -> dict:
    _need_tables(conn)
    pool = pool_mod.active_pool(conn)
    if not plans_mod.review(conn, pool["pool_version"], team, user.user_id, body.approve):
        raise HTTPException(status_code=404, detail="No stored plan for this team. Store the plans first.")
    return {"team": team, "reviewed": body.approve}


class PoolUpload(BaseModel):
    label: str = Field(min_length=3, max_length=120)
    csv: str = Field(min_length=10, max_length=500_000)


@admin.post("/pool", dependencies=[Depends(require_csrf_header)])
def upload_pool(body: PoolUpload, user: User = Depends(require_admin), conn: Connection = Depends(get_conn)) -> dict:
    """A new pool version from a CSV (the official register). It becomes active; plans must be stored and
    reviewed again for it."""
    _need_tables(conn)
    try:
        rows = pool_mod.parse_upload(body.csv)
    except pool_mod.PoolError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    unlinked = pool_mod.link_upload(rows)
    players = pool_mod.build_from_upload(rows)
    version = pool_mod.store_pool(conn, body.label, "upload", players, pool_mod.upload_card(players), user.user_id)
    return {"pool_version": version, "players": len(players), "unlinked": unlinked}


@admin.post("/pool/{version}/activate", dependencies=[Depends(require_csrf_header)])
def activate_pool(version: int, conn: Connection = Depends(get_conn)) -> dict:
    _need_tables(conn)
    with conn.transaction():
        row = conn.execute("SELECT source FROM auction_pools WHERE pool_version = %(v)s", {"v": version}).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="No such pool version.")
        if row["source"] == "derived" and pool_mod.official_exists(conn):
            raise HTTPException(status_code=409, detail="An official pool exists, so the derived pool cannot be "
                                                        "active again.")
        conn.execute("UPDATE auction_pools SET is_active = false WHERE is_active")
        conn.execute("UPDATE auction_pools SET is_active = true WHERE pool_version = %(v)s", {"v": version})
    return {"active": version}


# ---------------------------------------------------------------- auction assistant (Pranav, 5 Dec 2026)

class AssistantBody(BaseModel):
    team: str = Field(min_length=2, max_length=5)
    brief: str | None = Field(default=None, max_length=600)


ASSISTANT_OFF = {
    "no_model": "The AI is not on now, so this is the data-only plan: code made it from the price model and the "
                "squad gaps. It did not use your daily auction assistant run.",
    "spend_cap": "The AI has reached today's spend limit for the app, so this is the data-only plan: code made it "
                 "from the price model and the squad gaps. It did not use your daily auction assistant run.",
}
ASSISTANT_CACHED = ("This plan was made earlier for the same team, the same brief, the same pool and the same data. "
                    "It did not use your daily auction assistant run.")
ASSISTANT_FAIL = {
    "timeout": f"The AI did not finish within {auction_agent.DEADLINE_S} s, so the run was stopped.",
    "rejected": "The AI's plan did not pass the budget and number checks, so it is not used. It is saved for an "
                "admin.",
    "no_submit": "The AI stopped before it sent its plan. The run is saved for an admin.",
}
ASSISTANT_DATA_NOTE = (" Below is the data-only plan: code made it from the price model and the squad gaps. This run "
                       "was not counted against your daily auction assistant run.")


def _assistant_record(r: auction_agent.AuctionResult | None, brief: str | None, error: str | None = None) -> list:
    head = {"record": "auction_plan_run", "status": r.status if r else "error", "team": r.team if r else None,
            "brief": brief, "error": error or (r.error if r else None), "error_kind": r.error_kind if r else None,
            "problems": r.problems if r else [], "dropped": r.dropped if r else [],
            "agent": (r.plan or {}).get("agent") if r and r.status == "ok" else None,
            "questions": r.questions if r else [], "turns": r.turns if r else 0, "submits": r.submits if r else 0}
    calls = list(r.tool_calls) if r else []
    if len(json.dumps([head] + calls, default=str)) > gameplan_router.RUN_LOG_MAX_CHARS:
        head["agent"] = {"dropped": "too large for the run log"}
    while calls and len(json.dumps([head] + calls, default=str)) > gameplan_router.RUN_LOG_MAX_CHARS:
        calls.pop()
    return [head] + calls


def _assistant_finish(query_id: int | None, status: str, error: str | None, started: float,
                      r: auction_agent.AuctionResult | None, record: list, slot=None) -> None:
    if query_id is None:
        return
    ms = int((time.monotonic() - started) * 1000)
    with connection() as conn:
        pipeline._finish(conn, query_id, status, None, error, None, ms)
        stop = r.status if r else "error"
        if r and r.status == "model_error":
            stop = f"model_error:{r.error_kind}"
        log_agent_run(conn, query_id, "auction_plan", (", ".join(r.models) if r else "") or "none",
                      r.usage if r else None, r.cost_usd if r else 0.0, record, stop, ms)
    if slot is not None and r is not None:
        slot.logged(r.cost_usd)


@router.get("/assistant")
def assistant_info(conn: Connection = Depends(get_conn)) -> dict:
    """For the page: is the assistant on, and the 10 teams with purse and slots."""
    on = bool(appsettings.get(conn, "agent_auction_assistant"))
    teams = [{k: t[k] for k in ("team", "name", "purse_cr", "slots", "overseas_slots")}
             for t in pool_mod.team_state()] if on else []
    return {"on": on, "teams": teams, "deadline_s": auction_agent.DEADLINE_S}


@router.post("/assistant", dependencies=[Depends(require_csrf_header)])
def assistant(body: AssistantBody, visitor: str = Depends(visitor_id), user: User = Depends(require_user),
              conn: Connection = Depends(get_conn)):
    """The AI plans the user's team's auction (switch agent_auction_assistant). Streams NDJSON: inputs, then the
    agent's questions and answers, then {"stage": "plan"}. It uses the user's daily auction assistant run (its own
    quota, kind 'auction_assistant'), and only when the AI's plan passes the checks. A checked plan is saved
    (runcache); the same team, brief, pool and data then get the saved plan: $0, no quota, no spend slot."""
    if not appsettings.get(conn, "agent_auction_assistant"):
        raise HTTPException(status_code=404, detail="The auction assistant is not on.")
    pool = pool_mod.active_pool(conn)
    teams = pool_mod.team_state()
    team = body.team.upper()
    t = next((x for x in teams if x["team"] == team), None)
    if t is None:
        raise HTTPException(status_code=400, detail=f"Unknown team: {body.team}")
    brief = (body.brief or "").strip() or None
    slot = None  # the spend slot (app/llm/spend.py) holds money for this run until it ends
    cache_req = {"team": team, "brief": brief, "pool_version": pool["pool_version"]}
    cached = runcache.get("auction_assistant", cache_req) if llm.configured() else None
    if not llm.configured():
        model_ready, off_reason = False, "no_model"
    elif cached is not None:
        model_ready, off_reason = False, "cached"
    else:
        try:
            slot = spend.start_run(conn, "auction_assistant", pipeline.quota_timezone(), user_id=user.user_id)
            model_ready, off_reason = True, None
        except spend.CapRefused:
            model_ready, off_reason = False, "spend_cap"
    question = f"Auction plan for {team}" + (f": {brief}" if brief else "")
    query_id, left = None, None
    if model_ready:
        try:
            qt_id = pipeline._question_text_id(conn, question)
            query_id, left = pipeline.reserve(conn, user.user_id, qt_id, pipeline.visitor_hash(visitor),
                                              role=user.role, kind="auction_assistant")
        except BaseException:
            slot.release()
            raise
        if query_id is None:
            slot.release()
            raise HTTPException(status_code=429, detail="You have used today's auction assistant run.")
        set_mode(conn, query_id, "auction")  # reserve sets it too on the Phase 3 schema

    def stream():
        try:
            yield from _assistant_stream()
        finally:
            if slot is not None:
                slot.release()

    def _assistant_stream():
        started = time.monotonic()
        yield json.dumps({"stage": "inputs", "query_id": query_id, "quota_left": left, "team": team,
                          "name": t["name"], "purse_cr": t["purse_cr"], "slots": t["slots"],
                          "overseas_slots": t["overseas_slots"], "retained": [r["name"] for r in t["retained"]],
                          "pool_version": pool["pool_version"], "pool_label": pool["label"], "model": model_ready,
                          "brief": brief, "cached": off_reason == "cached"}) + "\n"
        if off_reason == "cached":
            ref = _first_version(user, team, pool, cached.get("plan"), {"cached": True})
            yield json.dumps({"stage": "plan", **cached, **ref, "model_used": True, "counted": False, "cached": True,
                              "reason": "cached", "message": ASSISTANT_CACHED,
                              "ms": int((time.monotonic() - started) * 1000)}, default=str) + "\n"
            return
        if not model_ready:
            r = auction_agent.make_auction_plan(team, pool, None, teams=teams)
            yield _assistant_event(r, started, off_reason, ASSISTANT_OFF[off_reason])
            return
        held: dict = {}
        try:
            yield from gameplan_router.stream_events(lambda emit: held.__setitem__("r", auction_agent.make_auction_plan(
                team, pool, slot.wrap(LazyProvider()), brief=brief, teams=teams, emit=emit)))
            r = held["r"]
        except Exception as error:  # noqa: BLE001 - a fault in our code: the rules plan, not counted
            r = auction_agent.AuctionResult("model_error", team, error_kind="error",
                                            error=f"{type(error).__name__}: {error}"[:500])
            try:
                r.plan = auction_agent.make_auction_plan(team, pool, None, teams=teams).plan
            except Exception:  # noqa: BLE001
                r.plan = None
        if r.status == "ok":
            _assistant_finish(query_id, "ok", None, started, r, _assistant_record(r, brief), slot=slot)
            runcache.put("auction_assistant", cache_req, {"plan": r.plan, "models": r.models,
                                                          "questions": r.questions, "dropped": len(r.dropped)})
            ref = _first_version(user, team, pool, r.plan, {"clean": not r.problems, "problems": r.problems,
                                                            "dropped": r.dropped})
            yield _assistant_event(r, started, extra=ref)
            return
        reason = r.error_kind if r.status == "model_error" else r.status
        detail = r.error if r.status == "model_error" else "; ".join(r.problems[:10])
        _assistant_finish(query_id, "time_limit" if reason == "timeout" else "failed",
                          f"{pipeline.NOT_COUNTED}{reason}: {detail}"[:500], started, r, _assistant_record(r, brief),
                          slot=slot)
        if r.plan is None:
            yield json.dumps({"stage": "error", "reason": reason, "counted": False,
                              "message": "Could not make the plan." + gameplan_router.NOT_COUNTED_NOTE}) + "\n"
            return
        msg = ASSISTANT_FAIL.get(reason) or gameplan_router.failure_message(reason)
        yield _assistant_event(r, started, reason, msg + ASSISTANT_DATA_NOTE)

    return StreamingResponse(stream(), media_type="application/x-ndjson")


QUESTION_FAIL = {
    "rejected": "The AI could not give an answer that passed the player and number checks.",
    "no_submit": "The AI stopped before it sent an answer.",
    "timeout": f"The AI did not finish within {auction_agent.QUESTION_DEADLINE_S} s.",
}


class QuestionBody(BaseModel):
    question: str = Field(min_length=3, max_length=auction_agent.QUESTION_MAX_CHARS)
    team: str | None = Field(default=None, min_length=2, max_length=5)


@router.post("/question", dependencies=[Depends(require_csrf_header)])
def question_box(body: QuestionBody, visitor: str = Depends(visitor_id), user: User = Depends(require_user),
                 conn: Connection = Depends(get_conn)):
    """The question box on /auction/plan (W-20): one question about the pool. Signed-in users, one Ask question
    from the daily quota, counted only when the checked answer is shown. Streams NDJSON: inputs, then the work,
    then {"stage": "answer"}. Every number is checked against a cited source; code adds the no-data lines."""
    team = body.team.upper() if body.team else None
    if team is not None and team not in pool_mod.TEAM_IDS:
        raise HTTPException(status_code=400, detail=f"Unknown team: {body.team}")
    if not llm.configured():
        raise HTTPException(status_code=503, detail="The question box needs the AI, and the AI is not on now.")
    try:  # the spend slot holds money for this question until it ends
        slot = spend.start_run(conn, "ask", pipeline.quota_timezone(), user_id=user.user_id)
    except spend.CapRefused:
        raise HTTPException(status_code=503, detail="The AI has reached today's spend limit for the app. Try again "
                                                    "tomorrow.") from None
    try:
        pool = pool_mod.active_pool(conn)
        text = body.question.strip()
        qt_id = pipeline._question_text_id(conn, f"Auction question: {text}")
        query_id, left = pipeline.reserve(conn, user.user_id, qt_id, pipeline.visitor_hash(visitor), role=user.role,
                                          kind="ask")
        if query_id is None:
            raise HTTPException(status_code=429, detail="You have used today's questions.")
        # The row keeps the Ask mode ('stats'), so it counts against the Ask quota. Mode 'auction' is the
        # auction-assistant quota. The run log (agent 'auction_question') marks it as a question-box row.
    except BaseException:
        slot.release()
        raise

    def stream():
        try:
            yield from _question_stream()
        finally:
            slot.release()

    def _question_stream():
        started = time.monotonic()
        yield json.dumps({"stage": "inputs", "query_id": query_id, "quota_left": left, "question": text,
                          "team": team, "pool_version": pool["pool_version"], "pool_label": pool["label"]}) + "\n"
        held: dict = {}
        try:
            yield from gameplan_router.stream_events(lambda emit: held.__setitem__("r", auction_agent.answer_question(
                text, pool, slot.wrap(LazyProvider()), team=team, emit=emit)))
            r = held["r"]
        except Exception as error:  # noqa: BLE001 - a fault in our code: not counted
            r = auction_agent.QuestionResult("model_error", text, error_kind="error",
                                             error=f"{type(error).__name__}: {error}"[:500])
        ok = r.status == "ok"
        reason = r.error_kind if r.status == "model_error" else r.status
        error = None if ok else f"{pipeline.NOT_COUNTED}{reason}: {r.error or '; '.join(r.problems[:10])}"[:500]
        ms = int((time.monotonic() - started) * 1000)
        record = [{"record": "auction_question", "status": r.status, "question": text, "team": team,
                   "problems": r.problems, "answer": r.answer, "turns": r.turns, "submits": r.submits}] + r.tool_calls
        while len(record) > 1 and len(json.dumps(record, default=str)) > gameplan_router.RUN_LOG_MAX_CHARS:
            record.pop()
        with connection() as c:
            pipeline._finish(c, query_id, "ok" if ok else "time_limit" if reason == "timeout" else "failed", None,
                             error, None, ms)
            log_agent_run(c, query_id, "auction_question", ", ".join(r.models) or "none", r.usage, r.cost_usd,
                          record, r.status if r.status != "model_error" else f"model_error:{r.error_kind}", ms)
        slot.logged(r.cost_usd)
        message = None if ok else QUESTION_FAIL.get(reason, f"The AI failed on our side ({reason}).") + \
            " This question was not counted against your daily questions."
        yield json.dumps({"stage": "answer", "answer": r.answer, "counted": ok, "reason": None if ok else reason,
                          "message": message, "models": r.models, "ms": ms}, default=str) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


def _assistant_event(r: auction_agent.AuctionResult, started: float, reason: str | None = None,
                     message: str | None = None, extra: dict | None = None) -> str:
    return json.dumps({"stage": "plan", "plan": r.plan, "model_used": r.status == "ok", "counted": r.status == "ok",
                       "reason": reason, "message": message, "questions": r.questions,
                       "dropped": len(r.dropped), "models": r.models, **(extra or {}),
                       "ms": int((time.monotonic() - started) * 1000)}, default=str) + "\n"


# ---------------------------------------------------------------- plan chat (plan v4 X-5)

def _first_version(user: User, team: str, pool: dict, plan: dict | None, checks: dict) -> dict:
    """Store an AI plan as version 1 of a new plan, so the user can chat with it. {} when there is no AI plan or no
    chat table (the assistant works as before)."""
    if not plan or not plan.get("agent"):
        return {}
    try:
        with connection() as c:
            if not plan_chat.available(c):
                return {}
            plan_id, version = plan_chat.save_version(c, plan_id=None, user_id=user.user_id, team=team,
                                                      pool_version=pool["pool_version"], source="assistant",
                                                      plan=plan, checks=checks)
            return {"plan_id": plan_id, "version": version, "chat": _chat_quota(c, user)}
    except Exception:  # noqa: BLE001 - the plan still shows; only the chat is missing
        log.exception("plan chat: could not store version 1")
        return {}


def _chat_quota(conn: Connection, user: User) -> dict:
    limit = plan_chat.turn_limit(conn, user.role)
    used = plan_chat.turns_used(conn, user.user_id, pipeline.quota_timezone())
    return {"used": used, "limit": limit, "left": None if limit is None else max(limit - used, 0)}


def _owned_plan(conn: Connection, plan_id: str, user: User) -> dict:
    if not plan_chat.available(conn):
        raise HTTPException(status_code=404, detail="The plan chat is not on yet.")
    row = plan_chat.latest(conn, plan_id, user.user_id)
    if row is None:  # another user's plan looks the same as no plan
        raise HTTPException(status_code=404, detail="No such plan.")
    return row


@router.get("/plan/{plan_id}")
def plan_view(plan_id: str, user: User = Depends(require_user), conn: Connection = Depends(get_conn)) -> dict:
    """The newest version of the user's AI plan, all its versions and the chat turns."""
    row = _owned_plan(conn, plan_id, user)
    return {"plan_id": plan_id, "team": row["team"], "version": row["version"], "plan": row["plan"],
            "versions": plan_chat.versions(conn, plan_id, user.user_id),
            "turns": plan_chat.turns(conn, plan_id, user.user_id), "chat": _chat_quota(conn, user)}


class ChatBody(BaseModel):
    message: str = Field(min_length=2, max_length=plan_chat.CHAT_MAX_CHARS)


CHAT_FAIL = {
    "rejected": "The AI's answer did not pass the player and number checks, so it is not shown.",
    "no_submit": "The AI stopped before it answered.",
    "timeout": f"The AI did not finish within {plan_chat.CHAT_DEADLINE_S} s.",
}
CHAT_NOT_COUNTED = " This turn was not counted."
CHAT_CACHED = "Saved answer: the same message on the same plan. It was not counted."


@router.post("/plan/{plan_id}/chat", dependencies=[Depends(require_csrf_header)])
def plan_chat_turn(plan_id: str, body: ChatBody, user: User = Depends(require_user),
                   conn: Connection = Depends(get_conn)):
    """One chat turn on the user's AI plan: a question (the answer, numbers checked) or a change (a new version when
    the new plan passes the checks; refused with the broken rules when it breaks the purse or the slots). Streams
    NDJSON: inputs, the work, then {"stage": "turn"}. CHAT_TURNS a day; a saved answer is free and needs no model."""
    row = _owned_plan(conn, plan_id, user)
    if not row["plan"].get("agent"):
        raise HTTPException(status_code=400, detail="The chat works on an AI plan only.")
    pool = pool_mod.active_pool(conn)
    if pool["pool_version"] != row["pool_version"]:
        raise HTTPException(status_code=409, detail="The auction pool changed after this plan was made. Make a new "
                                                    "plan.")
    text = body.message.strip()
    cache_req = {"chat": runcache.normalize_text(text), "plan": plan_chat.plan_hash(row["plan"]),
                 "pool_version": pool["pool_version"], "team": row["team"]}
    cached = runcache.get("auction_assistant", cache_req)
    slot = None
    tz = pipeline.quota_timezone()
    if cached is None:
        if not appsettings.get(conn, "agent_auction_assistant"):
            raise HTTPException(status_code=404, detail="The auction assistant is not on.")
        if not llm.configured():
            raise HTTPException(status_code=503, detail="The plan chat needs the AI, and the AI is not on now.")
        limit = plan_chat.turn_limit(conn, user.role)
        if limit is not None and plan_chat.turns_used(conn, user.user_id, tz) >= limit:
            raise HTTPException(status_code=429, detail=f"You have used today's {limit} plan chat turns.")
        try:
            slot = spend.start_run(conn, "auction_chat", tz, user_id=user.user_id)
        except spend.CapRefused:
            raise HTTPException(status_code=503, detail="The AI has reached today's spend limit for the app. Try "
                                                        "again tomorrow.") from None
    try:
        history = [t for t in plan_chat.turns(conn, plan_id, user.user_id) if t["status"] != "running"]
        turn = plan_chat.start_turn(conn, plan_id, user.user_id, text, cached is not None)
    except BaseException:
        if slot is not None:
            slot.release()
        raise
    teams = pool_mod.team_state()

    def stream():
        try:
            yield from _chat_stream()
        finally:
            if slot is not None:
                slot.release()

    def _finish(status: str, result: dict, version: int | None, cost: float) -> None:
        with connection() as c:
            plan_chat.end_turn(c, plan_id, turn, status, version, cost, result)

    def _new_version(plan: dict, checks: dict) -> tuple[int, dict]:
        with connection() as c:
            _, v = plan_chat.save_version(c, plan_id=plan_id, user_id=user.user_id, team=row["team"],
                                          pool_version=row["pool_version"], source="chat", plan=plan, checks=checks,
                                          parent=row["version"])
        return v, plan_chat.plan_diff(row["plan"]["agent"], plan["agent"])

    def _chat_stream():
        started = time.monotonic()
        yield json.dumps({"stage": "inputs", "plan_id": plan_id, "version": row["version"], "turn": turn,
                          "team": row["team"], "cached": cached is not None}) + "\n"
        if cached is not None:
            result = dict(cached)
            plan, checks = result.pop("plan", None), result.pop("checks", None)
            version = None
            if result["status"] == "change":
                version, result["diff"] = _new_version(plan, checks)
            _finish(result["status"], result, version, 0.0)
            with connection() as c:
                quota = _chat_quota(c, user)
            yield json.dumps({"stage": "turn", **result, "plan": plan, "version": version, "parent": row["version"],
                              "counted": False, "cached": True, "message": CHAT_CACHED, "chat": quota,
                              "ms": int((time.monotonic() - started) * 1000)}, default=str) + "\n"
            return
        held: dict = {}
        cancel = threading.Event()
        try:
            provider = gameplan_router.CancelProvider(slot.wrap(LazyProvider()), cancel)
            yield from gameplan_router.stream_events(lambda emit: held.__setitem__("r", plan_chat.chat_turn(
                text, row["plan"], row["team"], pool, provider, teams=teams, history=history, emit=emit)), cancel)
            r = held["r"]
        except Exception as error:  # noqa: BLE001 - a fault in our code: not counted
            r = plan_chat.ChatResult("failed", reason="error", error=f"{type(error).__name__}: {error}"[:500])
        ms = int((time.monotonic() - started) * 1000)
        record = [{"record": "auction_chat", "plan_id": plan_id, "turn": turn, "status": r.status,
                   "reason": r.reason, "problems": r.problems[:30], "turns": r.turns,
                   "submits": r.submits}] + r.tool_calls
        while len(record) > 1 and len(json.dumps(record, default=str)) > gameplan_router.RUN_LOG_MAX_CHARS:
            record.pop()
        with connection() as c:
            log_agent_run(c, None, "auction_chat", ", ".join(r.models) or "none", r.usage, r.cost_usd, record,
                          r.status if r.status != "failed" else f"failed:{r.reason}", ms)
        slot.logged(r.cost_usd)
        result: dict = {"status": r.status, "reason": r.reason, "answer": r.answer, "problems": r.problems,
                        "models": r.models}
        version, message = None, None
        if r.status == "change":
            version, result["diff"] = _new_version(r.plan, r.checks)
        elif r.status == "refused":
            message = plan_chat.REFUSED_HEAD
        elif r.status == "failed":
            message = (CHAT_FAIL.get(r.reason) or gameplan_router.failure_message(r.reason)) + CHAT_NOT_COUNTED
        _finish(r.status, result, version, r.cost_usd)
        if r.status in ("answer", "change", "refused"):
            runcache.put("auction_assistant", cache_req, {**result, "plan": r.plan, "checks": r.checks})
        with connection() as c:
            quota = _chat_quota(c, user)
        yield json.dumps({"stage": "turn", **result, "plan": r.plan, "version": version, "parent": row["version"],
                          "counted": r.status != "failed", "cached": False, "message": message, "chat": quota,
                          "ms": ms}, default=str) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")
