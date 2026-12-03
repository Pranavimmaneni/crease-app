"""Mock IPL 2027 auction (PRD v2 4.5). The bidding runs in the browser (web/src/auction/engine.ts) with no
model call. The API serves the state once: pool, price bands, team state, reviewed team plans and rules.

GET  /api/auction/state           anyone (guests too; it works after the daily spend cap)
GET  /api/auction/runs            signed-in: my saved runs
POST /api/auction/runs            signed-in: save a finished run
Admin: pool versions, CSV upload, team plans (generate, review) under /api/admin/auction.
"""
from __future__ import annotations

import json
import threading

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app import appsettings
from app.accounts import User, current_user, require_admin, require_csrf_header, require_user
from app.auction import plans as plans_mod
from app.auction import pool as pool_mod
from app.db import get_conn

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


@router.get("/state")
def state(conn: Connection = Depends(get_conn)) -> dict:
    pool = pool_mod.active_pool(conn)
    plans = _plans_for(conn, pool)
    require_review = bool(appsettings.get(conn, "auction_require_review"))
    teams = []
    for t in pool_mod.team_state():
        plan = plans.get(t["team"])
        reviewed = bool(plan and plan.get("reviewed_by"))
        live = plan if plan and (reviewed or not require_review) else None
        if live:  # this page is public: no admin email
            live = {k: v for k, v in live.items() if k not in ("reviewed_by", "reviewed_at")}
        teams.append({**t, "plan": live, "plan_status": "reviewed" if reviewed else "draft" if plan else "none"})
    return {"pool": {"version": pool["pool_version"], "label": pool["label"], "source": pool["source"],
                     "derived": pool["source"] == "derived", "model_card": pool.get("model_card")},
            "players": pool["players"], "teams": teams, "rules": pool_mod.rules(),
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
        if not conn.execute("SELECT 1 FROM auction_pools WHERE pool_version = %(v)s", {"v": version}).fetchone():
            raise HTTPException(status_code=404, detail="No such pool version.")
        conn.execute("UPDATE auction_pools SET is_active = false WHERE is_active")
        conn.execute("UPDATE auction_pools SET is_active = true WHERE pool_version = %(v)s", {"v": version})
    return {"active": version}
