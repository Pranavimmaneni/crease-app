"""Admin pages added in Phase 3 (PRD v2 section 4.7): users and roles, quota and cap settings, spend,
data coverage, eval results and invite codes (plan v3 W-24b). Every route needs an admin session. Auction admin is in routers/auction.py.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection
from pydantic import BaseModel, Field

from app import accounts, appsettings
from app.accounts import User, require_admin, require_csrf_header
from app.ask import pipeline
from app.db import get_conn
from app.llm import spend as llm_spend

router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])
EVAL_DIR = Path(__file__).resolve().parents[3] / "eval" / "results"


def _need_migration(conn: Connection) -> None:
    if not appsettings.migrated(conn):
        raise HTTPException(status_code=409, detail="Run the Phase 3 migration first (python db/migrate.py "
                                                    "--execute).")


# ---------------------------------------------------------------- users and roles

@router.get("/users")
def users(q: str = "", conn: Connection = Depends(get_conn)) -> dict:
    rows = conn.execute(
        """
        SELECT u.user_id, u.email, u.role, u.created_at, u.last_login_at,
               (SELECT COUNT(*) FROM query_log l WHERE l.user_id = u.user_id AND l.route = 'model'
                  AND l.created_at > now() - interval '30 days') AS model_questions_30d
        FROM users u
        WHERE %(q)s = '' OR u.email ILIKE '%%' || %(q)s || '%%'
        ORDER BY u.created_at DESC LIMIT 200
        """,
        {"q": q.strip()[:100]},
    ).fetchall()
    return {"users": rows, "analyst_role": appsettings.migrated(conn)}


class RoleBody(BaseModel):
    role: Literal["user", "analyst"]


@router.post("/users/{user_id}/role", dependencies=[Depends(require_csrf_header)])
def set_role(user_id: int, body: RoleBody, admin: User = Depends(require_admin),
             conn: Connection = Depends(get_conn)) -> dict:
    """Upgrade a User to Analyst, or back. Admins are made only by api/scripts/create_admin.py."""
    _need_migration(conn)
    if user_id == admin.user_id:
        raise HTTPException(status_code=400, detail="You cannot change your own role.")
    with conn.transaction():
        row = conn.execute(
            "UPDATE users SET role = %(r)s WHERE user_id = %(u)s AND role <> 'admin' RETURNING user_id, email, role",
            {"r": body.role, "u": user_id},
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="No user (or the user is an admin).")
    return row


# ---------------------------------------------------------------- invite codes (plan v3 W-24b)

def _need_invites(conn: Connection) -> None:
    if not conn.execute("SELECT to_regclass('invite_codes') IS NOT NULL AS ok").fetchone()["ok"]:
        raise HTTPException(status_code=409, detail="Run the invite migration first (python db/migrate.py "
                                                    "--execute).")


@router.get("/invites")
def invites(conn: Connection = Depends(get_conn)) -> dict:
    """Names and states only. A code is never shown again after it is made."""
    _need_invites(conn)
    return {"invites": accounts.list_invites(conn)}


class InviteBody(BaseModel):
    name: str = Field(max_length=200)


@router.post("/invites", dependencies=[Depends(require_csrf_header)])
def make_invite(body: InviteBody, admin: User = Depends(require_admin), conn: Connection = Depends(get_conn)) -> dict:
    """A new single-use code for one person. The answer has the code: the only time it is shown."""
    _need_invites(conn)
    try:
        invite_id, code = accounts.make_invite(conn, body.name, admin.user_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return {"invite_id": invite_id, "code": code}


@router.post("/invites/{invite_id}/revoke", dependencies=[Depends(require_csrf_header)])
def revoke_invite(invite_id: int, admin: User = Depends(require_admin), conn: Connection = Depends(get_conn)) -> dict:
    """Withdraw a code. A used code stays used: its user keeps the account."""
    _need_invites(conn)
    if not accounts.revoke_invite(conn, invite_id, admin.user_id):
        raise HTTPException(status_code=404, detail="No open code with this number (already withdrawn?).")
    return {"invite_id": invite_id, "revoked": True}


# ---------------------------------------------------------------- settings and spend

@router.get("/settings")
def get_settings(conn: Connection = Depends(get_conn)) -> dict:
    tz = pipeline.quota_timezone()
    return {"values": appsettings.get_all(conn), "defaults": appsettings.DEFAULTS,
            "editable": appsettings.migrated(conn), "spend_today_usd": round(appsettings.spend_today(conn, tz), 4),
            "timezone": tz, "spend": llm_spend.spend_status(conn, tz)}


class SettingBody(BaseModel):
    key: str = Field(max_length=40)
    value: Any


@router.post("/settings", dependencies=[Depends(require_csrf_header)])
def put_setting(body: SettingBody, admin: User = Depends(require_admin), conn: Connection = Depends(get_conn)):
    _need_migration(conn)
    try:
        appsettings.put(conn, body.key, body.value, admin.user_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return get_settings(conn)


@router.get("/spend")
def spend(days: int = 14, conn: Connection = Depends(get_conn)) -> dict:
    """Model spend by day and agent (app_agent_runs). Empty before the migration."""
    if not appsettings.table_exists(conn, "app_agent_runs"):
        return {"days": [], "by_agent": []}
    tz = pipeline.quota_timezone()
    days = max(1, min(days, 90))
    by_day = conn.execute(
        """
        SELECT (created_at AT TIME ZONE %(tz)s)::date AS day, COUNT(*) AS calls, COALESCE(SUM(cost_usd), 0) AS usd,
               COALESCE(SUM(input_tokens), 0) AS input_tokens, COALESCE(SUM(output_tokens), 0) AS output_tokens
        FROM app_agent_runs WHERE created_at > now() - make_interval(days => %(d)s)
        GROUP BY 1 ORDER BY 1 DESC
        """, {"tz": tz, "d": days}).fetchall()
    by_agent = conn.execute(
        """
        SELECT agent, model, COUNT(*) AS calls, COALESCE(SUM(cost_usd), 0) AS usd,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY latency_ms) AS p90_ms
        FROM app_agent_runs WHERE created_at > now() - make_interval(days => %(d)s)
        GROUP BY agent, model ORDER BY usd DESC
        """, {"d": days}).fetchall()
    return {"days": by_day, "by_agent": by_agent}


# ---------------------------------------------------------------- coverage (warehouse)

@router.get("/coverage")
def coverage() -> dict:
    """mart_coverage summed over seasons for each competition and layer, plus warehouse freshness."""
    from app.data.warehouse import page_warehouse

    wh = page_warehouse()
    layers = wh.query(
        """
        SELECT c.short_name AS comp, m.layer, m.layer_group, m.unit, SUM(m.numerator) AS numerator,
               SUM(m.denominator) AS denominator,
               ROUND(100.0 * SUM(m.numerator) / NULLIF(SUM(m.denominator), 0), 1) AS pct
        FROM mart_coverage m JOIN competitions c ON c.competition_id = m.competition_id
        GROUP BY c.short_name, m.layer, m.layer_group, m.unit
        ORDER BY m.layer_group, m.layer, c.short_name
        """).dicts()
    tables = wh.query(
        """
        SELECT layer, COUNT(*) AS tables, SUM(row_count) AS rows, SUM(CASE WHEN private THEN 1 ELSE 0 END) AS private,
               MAX(built_at_utc) AS built_at_utc
        FROM etl_table_catalog GROUP BY layer ORDER BY layer
        """).dicts()
    style_gap = wh.query("SELECT COUNT(*) FROM ref_style_gap_players").scalar()
    return {"layers": layers, "tables": tables, "style_gap_players": style_gap, "backend": wh.backend}


# ---------------------------------------------------------------- evals

def _md_headline(path: Path) -> list[str]:
    return [line[2:].strip() for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("- ")][:8]


@router.get("/evals")
def evals(conn: Connection = Depends(get_conn)) -> dict:
    """Eval suites: rows in app_eval_results (when the table exists) and the run summaries in eval/results/."""
    suites = []
    if appsettings.table_exists(conn, "app_eval_results"):
        suites = conn.execute(
            """
            SELECT suite, model, COUNT(*) AS cases, COUNT(*) FILTER (WHERE passed) AS passed, MAX(run_at) AS last_run
            FROM app_eval_results GROUP BY suite, model ORDER BY last_run DESC
            """).fetchall()
    runs = []
    if EVAL_DIR.exists():
        for md in sorted(EVAL_DIR.glob("*.md"), reverse=True)[:30]:
            title = md.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()
            runs.append({"file": md.name, "title": title, "lines": _md_headline(md)})
        for js in sorted(EVAL_DIR.glob("*.json"), reverse=True)[:30]:
            try:
                data = json.loads(js.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(data, dict) and "title" in data:
                runs.append({"file": js.name, "title": data["title"], "lines": data.get("lines", [])})
    return {"suites": suites, "runs": runs}
