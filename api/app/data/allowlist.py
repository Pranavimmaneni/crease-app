"""The Ask allow-list (DATA_STRUCTURE.md section 9).

Allowed: tables in `etl_table_catalog` with private = false and layer core, mart, ref or feat, plus
`commentary_public` (a Postgres view with no text). Never allowed, whatever the catalog says: staging
tables, private tables, the catalog itself, app tables, and `commentary` (text).
"""
from functools import lru_cache

from app.data.warehouse import Warehouse, page_warehouse

ALLOWED_LAYERS = ("core", "mart", "ref", "feat")
EXTRA_ALLOWED = frozenset({"commentary_public"})

# App tables (sql/schema.sql) and other names that agent SQL must never read.
NEVER = frozenset({
    "commentary", "etl_table_catalog", "users", "sessions", "question_texts", "query_log", "nl_sql_examples",
    "pipeline_runs", "app_agent_runs", "app_eval_results", "app_check_results", "ask_cache", "feat_tag_quality",
    "auth_sessions", "team_plans", "auction_runs", "spend_log",
})
NEVER_PREFIXES = ("stg_", "pg_", "sqlite_", "duckdb_", "information_schema", "app_")


def is_never(name: str) -> bool:
    name = name.lower()
    return name in NEVER or name.startswith(NEVER_PREFIXES)


def load(warehouse: Warehouse) -> frozenset[str]:
    rows = warehouse.query(
        "SELECT table_name FROM etl_table_catalog "
        "WHERE private = FALSE AND layer IN ('core', 'mart', 'ref', 'feat')"
    ).rows
    names = {r[0].lower() for r in rows} | EXTRA_ALLOWED
    return frozenset(n for n in names if not is_never(n))


@lru_cache
def ask_tables() -> frozenset[str]:
    return load(page_warehouse())
