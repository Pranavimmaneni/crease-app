"""Check SQL written by the model before it runs (docs/PRD.md, Ask step 5).

Rules: one SELECT (WITH and UNION allowed); tables only from the cricket list and mv_* views;
no schema prefixes, so no pg_catalog or information_schema; functions only from an allowlist;
no SELECT INTO, no FOR UPDATE or other locks; a LIMIT of at most 200 rows.
Anything the parser cannot read is refused.
"""
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.data.sqlguard import reads_cte

MAX_ROWS = 200

CRICKET_TABLES = {
    "competitions", "teams", "venues", "venue_aliases", "bowling_styles", "players", "matches",
    "match_players", "innings", "deliveries", "wickets", "ball_locations", "bowling_groups",
}
VIEWS = {"mv_batter_phase", "mv_bowler_phase", "mv_pitch_map", "mv_batter_venue", "mv_venue_season",
         "mv_innings_totals"}

# Function names as sqlglot reports them (Postgres spellings in brackets).
ALLOWED_FUNCTIONS = {
    # aggregates
    "COUNT", "SUM", "AVG", "MIN", "MAX", "STDDEV", "LOGICAL_OR", "LOGICAL_AND", "PERCENTILE_CONT",
    "GROUP_CONCAT",  # (string_agg)
    # numbers
    "ROUND", "ABS", "FLOOR", "CEIL", "GREATEST", "LEAST",
    # null and type handling
    "COALESCE", "NULLIF", "CAST", "CASE", "IF",
    # date parts
    "EXTRACT", "TIMESTAMP_TRUNC", "DATE_TRUNC",  # (extract, date_part, date_trunc)
    # string basics
    "LOWER", "UPPER", "LENGTH", "CONCAT", "SUBSTRING", "TRIM",
    # ranking in a window
    "ROW_NUMBER", "RANK", "DENSE_RANK",
}

# Statement types that may never appear anywhere in the tree.
FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
    exp.Copy, exp.Set, exp.Transaction, exp.Commit, exp.Rollback, exp.Into, exp.Lock, exp.Grant,
)


@dataclass(frozen=True)
class Checked:
    ok: bool
    sql: str | None = None
    reason: str = ""


def _function_name(node: exp.Func) -> str:
    return node.name.upper() if isinstance(node, exp.Anonymous) else node.sql_name()


def check(sql: str) -> Checked:
    if not sql or not sql.strip():
        return Checked(False, reason="empty SQL")
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except ParseError as error:
        return Checked(False, reason=f"could not parse: {str(error).splitlines()[0]}")
    if len(statements) != 1:
        return Checked(False, reason="only one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union)):
        return Checked(False, reason="only SELECT is allowed")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return Checked(False, reason=f"{type(node).__name__.upper()} is not allowed")

    if any(w.args.get("recursive") for w in tree.find_all(exp.With)):
        return Checked(False, reason="recursive CTEs are not allowed")
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            return Checked(False, reason="table functions are not allowed")
        if table.db or table.catalog:
            return Checked(False, reason="schema prefixes are not allowed")
        name = table.name.lower()
        if not reads_cte(table) and name not in CRICKET_TABLES | VIEWS:
            return Checked(False, reason=f"table '{name}' is not allowed")

    for func in tree.find_all(exp.Func):
        if isinstance(func, (exp.Connector, exp.Exists)):  # AND, OR and EXISTS are operators, not functions
            continue
        name = _function_name(func)
        if name not in ALLOWED_FUNCTIONS:
            return Checked(False, reason=f"function '{name.lower()}' is not allowed")

    limit = tree.args.get("limit")
    current = None
    if limit is not None and isinstance(limit.expression, exp.Literal) and limit.expression.is_int:
        current = int(limit.expression.this)
    if current is None or current > MAX_ROWS:
        tree = tree.limit(MAX_ROWS)
    return Checked(True, sql=tree.sql(dialect="postgres"))
