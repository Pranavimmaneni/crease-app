"""Quotas, the daily spend cap and other admin settings (PRD v2 section 3).

The launch defaults are below. An admin changes them on the Admin page; the values are kept in app_settings
(db/phase3_app.sql). Before that migration runs, the defaults apply and the settings page is read-only.
The API enforces every quota, never the UI.
Guests never use the model (decision 26 Nov 2026): they get saved answers, templates, pages and the auction.
"""
from __future__ import annotations

from psycopg import Connection
from psycopg.types.json import Jsonb

ROLES = ("user", "analyst", "admin")  # roles with a model quota; guests have none
DEFAULTS: dict = {
    # model questions a day; None = no quota (admins still count toward the cap)
    "quota_ask": {"user": 10, "analyst": 50, "admin": None},
    "quota_game_plan": {"user": 2, "analyst": 10, "admin": None},
    "quota_auction_assistant": {"user": 1, "analyst": 1, "admin": None},  # plan v3 W-23: 1 assistant run a day
    "daily_cap_usd": 3.0,  # plan v3 D6: $3 a day ($5 on 9, 16, 17 Dec, set by an admin); maximum CAP_MAX_USD
    "auction_require_review": True,  # an unreviewed AI team plan cannot go live
    # Analyst agents (collab/SPEC_agentic_analyst.md, 5 Dec 2026). Off until their paid test passes.
    "agent_gameplan_analyst": False,  # the game plan model asks its own questions through Ask
    "agent_auction_assistant": False,  # signed-in users can ask the AI to plan their team's auction
    "agent_auction_teams": False,  # the AI franchises bid from AI-written plans (made once per pool version)
}
CAP_MAX_USD = 20.0  # plan v3 D6: an admin cannot set a higher daily cap
AGENT_SWITCHES = ("agent_gameplan_analyst", "agent_auction_assistant", "agent_auction_teams")
CAP_MESSAGE = "Today's model budget is used up. Try a suggested question: saved answers, templates, pages and " \
              "the auction still work."


def migrated(conn: Connection) -> bool:
    """True once db/phase3_app.sql has run (app_settings exists)."""
    try:
        return bool(conn.execute("SELECT to_regclass('app_settings') IS NOT NULL AS ok").fetchone()["ok"])
    except Exception:  # noqa: BLE001 - a test double or a closed connection: act as not migrated
        return False


def table_exists(conn: Connection, table: str) -> bool:
    try:
        return bool(conn.execute("SELECT to_regclass(%(t)s) IS NOT NULL AS ok", {"t": table}).fetchone()["ok"])
    except Exception:  # noqa: BLE001
        return False


def get_all(conn: Connection) -> dict:
    values = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    if not migrated(conn):
        return values
    for row in conn.execute("SELECT key, value FROM app_settings").fetchall():
        if row["key"] in values:
            if isinstance(values[row["key"]], dict) and isinstance(row["value"], dict):
                values[row["key"]].update({k: v for k, v in row["value"].items() if k in values[row["key"]]})
            else:
                values[row["key"]] = row["value"]
    return values


def get(conn: Connection, key: str):
    return get_all(conn)[key]


def validate(key: str, value):
    """Returns the clean value, or raises ValueError with a short reason."""
    if key not in DEFAULTS:
        raise ValueError(f"Unknown setting: {key}")
    if key in ("quota_ask", "quota_game_plan", "quota_auction_assistant"):
        if isinstance(value, dict) and value.get("guest"):
            raise ValueError("Guests cannot use the model.")
        value = {k: v for k, v in value.items() if k != "guest"} if isinstance(value, dict) else value
        if not isinstance(value, dict) or set(value) - set(ROLES):
            raise ValueError("Give a number (or null for no quota) for each of user, analyst, admin.")
        clean = {}
        for role, n in value.items():
            if n is not None and (not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 1000):
                raise ValueError(f"{role}: use a whole number from 0 to 1000, or null.")
            clean[role] = n
        return clean
    if key == "daily_cap_usd":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= CAP_MAX_USD:
            raise ValueError(f"The daily cap must be a number of dollars from 0 to {CAP_MAX_USD:g}.")
        return float(value)
    if key == "auction_require_review" or key in AGENT_SWITCHES:
        if not isinstance(value, bool):
            raise ValueError("Use true or false.")
        return value
    return value


def put(conn: Connection, key: str, value, user_id: int) -> None:
    value = validate(key, value)
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_by, updated_at) VALUES (%(k)s, %(v)s, %(u)s, now())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by,
                                            updated_at = now()
            """,
            {"k": key, "v": Jsonb(value), "u": user_id},
        )


def spend_today(conn: Connection, tz: str) -> float:
    if not table_exists(conn, "app_agent_runs"):
        return 0.0
    return float(conn.execute(
        """
        SELECT COALESCE(SUM(cost_usd), 0) AS usd FROM app_agent_runs
        WHERE (created_at AT TIME ZONE %(tz)s)::date = (now() AT TIME ZONE %(tz)s)::date
        """,
        {"tz": tz},
    ).fetchone()["usd"])


def cap_reached(conn: Connection, tz: str) -> bool:
    """True when no model run may start. Fails closed: with no app_agent_runs table the cap counts as reached.
    Money held by open runs (app/llm/spend.py) counts as spent. A run itself starts with spend.start_run."""
    if not table_exists(conn, "app_agent_runs"):
        return True
    from app.llm.spend import held_usd

    return spend_today(conn, tz) + held_usd() >= float(get(conn, "daily_cap_usd"))
