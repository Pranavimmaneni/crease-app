"""SQL guard for model-written SQL (ARCHITECTURE.md 8.1). `run_sql` and `get_balls` call it before any query.

A query passes only if every rule holds. Anything the guard cannot read is refused.
1. One statement. It starts with SELECT or WITH. At most one `;`, at the very end.
   No comments, no dollar quotes, no unclosed strings.
2. Deny list (whole words, any case, outside strings): DDL, DML, session and system commands,
   sleep, file and network functions, DuckDB commands.
3. The parse tree is a SELECT or a set operation (UNION, EXCEPT, INTERSECT), with no write, lock,
   SELECT INTO, or recursive CTE anywhere in it.
4. Tables: only names on the allow-list (or CTEs defined in the query). No schema prefix, no table
   functions, no file paths. Every join has ON or USING (no cross joins or comma joins).
5. Functions: only names on a small allow-list.
6. A row cap: the outer LIMIT is at most ROW_CAP (1001). The caller sends at most 200 rows to the model.
The caller then runs the SQL read-only with a 5 s limit (warehouse.py). On Postgres it also checks the
EXPLAIN cost first (explain_cost); DuckDB has no planner cost, so there the time limit is the stop.
"""
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, SqlglotError

from app.data import allowlist
from app.data.sqltext import scan

ROW_CAP = 1001
MODEL_ROWS = 200
MAX_SQL_CHARS = 6000

DENY_WORDS = (
    # ARCHITECTURE.md 8.1 rule 2
    "insert update delete merge drop alter create grant revoke truncate copy call do vacuum analyze lock set "
    "reset listen notify pg_sleep pg_read_file dblink lo_import "
    # more Postgres
    "lo_export pg_read_binary_file pg_ls_dir pg_stat_file pg_terminate_backend pg_cancel_backend set_config "
    "current_setting pg_sleep_for pg_sleep_until execute prepare deallocate discard checkpoint cluster reindex "
    "comment security owner returning into "
    # DuckDB
    "attach detach install load pragma export import read_csv read_csv_auto read_parquet read_json "
    "read_json_auto read_text read_blob glob query_table sniff_csv getenv parquet_scan parquet_metadata "
    "duckdb_settings duckdb_tables duckdb_columns duckdb_functions httpfs summarize use"
).split()
_DENY = re.compile(r"\b(" + "|".join(map(re.escape, DENY_WORDS)) + r")\b", re.IGNORECASE)

# Function names as sqlglot reports them (sql_name), or the plain name for functions it does not model.
ALLOWED_FUNCTIONS = frozenset({
    "COUNT", "SUM", "AVG", "MIN", "MAX", "STDDEV", "STDDEV_SAMP", "STDDEV_POP", "VARIANCE",
    "PERCENTILE_CONT", "PERCENTILE_DISC", "GROUP_CONCAT", "STRING_AGG", "BOOL_OR", "BOOL_AND",
    "LOGICAL_OR", "LOGICAL_AND",
    "ROUND", "ABS", "FLOOR", "CEIL", "GREATEST", "LEAST", "SQRT", "POWER", "POW", "LN", "EXP", "SIGN", "MOD",
    "COALESCE", "NULLIF", "CAST", "IF", "CASE",
    "EXTRACT", "DATE_TRUNC", "TIMESTAMP_TRUNC",
    "LOWER", "UPPER", "LENGTH", "CONCAT", "SUBSTRING", "TRIM", "REPLACE", "LEFT", "RIGHT",
    "ROW_NUMBER", "RANK", "DENSE_RANK", "NTILE", "LAG", "LEAD", "FIRST_VALUE", "LAST_VALUE", "CUME_DIST",
    "PERCENT_RANK",
})

# Node types that may never appear anywhere in the tree. getattr: not every sqlglot version has every class.
_FORBIDDEN_NAMES = ("Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Command", "Copy", "Set",
                    "Transaction", "Commit", "Rollback", "Into", "Lock", "Grant", "Revoke", "Pragma", "Use",
                    "Describe", "Analyze", "Returning", "Lateral", "TableSample", "LoadData", "Kill",
                    "Attach", "Detach", "Install", "Export", "Summarize")
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN_NAMES if hasattr(exp, n))
_SET_OPS = tuple(getattr(exp, n) for n in ("SetOperation", "Union", "Except", "Intersect") if hasattr(exp, n))


@dataclass(frozen=True)
class Verdict:
    ok: bool
    sql: str | None = None  # the checked SQL, in the target dialect, with the row cap
    reason: str = ""
    tables: tuple[str, ...] = field(default_factory=tuple)


def refuse(reason: str) -> Verdict:
    return Verdict(False, None, f"refused: {reason}")


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).upper()
    return node.sql_name().upper()


def reads_cte(table: exp.Table) -> bool:
    """True when this name is a CTE that the query can see here. A CTE with the same name in another part of the
    query does not count: there the name means the real table."""
    def key(ident) -> str:  # quoted names keep their case in Postgres
        return ident.name if ident.args.get("quoted") else ident.name.lower()

    node, inside = table.parent, {id(table)}
    while node is not None:
        inside.add(id(node))
        with_ = node.args.get("with_") or node.args.get("with")
        if isinstance(with_, exp.With):
            for cte in with_.expressions:
                if id(cte) in inside:
                    break  # a CTE sees only the CTEs before it
                alias = cte.args.get("alias")
                if alias is not None and isinstance(alias.this, exp.Identifier) and key(alias.this) == key(table.this):
                    return True
        node = node.parent
    return False


def check(sql: str, *, allowed: frozenset[str] | None = None, dialect: str = "duckdb",
          row_cap: int = ROW_CAP) -> Verdict:
    """Check model SQL. `allowed` defaults to the live allow-list. `dialect`: 'duckdb' or 'postgres'."""
    if not isinstance(sql, str) or not sql.strip():
        return refuse("empty SQL")
    if len(sql) > MAX_SQL_CHARS:
        return refuse(f"SQL longer than {MAX_SQL_CHARS} characters")
    if "\x00" in sql:
        return refuse("NUL character")

    text = sql.strip()
    s = scan(text)
    if s.unterminated:
        return refuse("a string or quoted name does not close")
    if s.has_comment:
        return refuse("comments are not allowed")
    if s.has_dollar_quote:
        return refuse("dollar quotes are not allowed")
    code = s.code.rstrip()
    if code.endswith(";"):
        text = text.rstrip()[:-1].rstrip()
        code = code[:-1].rstrip()
    if ";" in code:
        return refuse("only one statement is allowed")
    first = code.lstrip("( \t\r\n").split(None, 1)[0].upper() if code.strip("( \t\r\n") else ""
    if first not in ("SELECT", "WITH"):
        return refuse("the query must start with SELECT or WITH")
    m = _DENY.search(code)
    if m:
        return refuse(f"'{m.group(1).lower()}' is not allowed")

    try:
        statements = [t for t in sqlglot.parse(text, read="postgres") if t is not None]
    except (ParseError, SqlglotError) as error:
        return refuse(f"could not parse ({str(error).splitlines()[0][:120]})")
    if len(statements) != 1:
        return refuse("only one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, *_SET_OPS)):
        return refuse("only SELECT is allowed")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return refuse(f"{type(node).__name__.upper()} is not allowed")
        if isinstance(node, exp.Select) and node.args.get("locks"):
            return refuse("FOR UPDATE / FOR SHARE is not allowed")
        if isinstance(node, exp.With) and node.args.get("recursive"):
            return refuse("recursive CTEs are not allowed")
        if isinstance(node, exp.Join):
            kind = (node.args.get("kind") or "").upper()
            if kind == "CROSS" or not (node.args.get("on") or node.args.get("using")):
                return refuse("every join needs ON or USING (no cross joins or comma joins)")
        if isinstance(node, exp.Placeholder) or isinstance(node, exp.Parameter):
            return refuse("parameters are not allowed in model SQL")

    allowed = allowlist.ask_tables() if allowed is None else allowed
    used: list[str] = []
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            return refuse("table functions are not allowed")
        if table.args.get("db") or table.args.get("catalog"):
            return refuse("schema prefixes are not allowed")
        name = table.name.lower()
        if reads_cte(table):
            continue
        if allowlist.is_never(name) or name not in allowed:
            return refuse(f"table '{name}' is not allowed")
        used.append(name)

    for func in tree.find_all(exp.Func):
        if isinstance(func, (exp.Connector, exp.Exists, exp.Binary, exp.Unary)):  # AND, OR, EXISTS, + - are operators
            continue
        if isinstance(func, (exp.Case, exp.Cast, exp.Extract)):
            continue
        name = _function_name(func)
        if name not in ALLOWED_FUNCTIONS:
            return refuse(f"function '{name.lower()}' is not allowed")

    limit = tree.args.get("limit")
    current = None
    if limit is not None:
        value = limit.args.get("expression") or limit.this
        if isinstance(value, exp.Literal) and value.is_int:
            current = int(value.this)
        else:
            return refuse("LIMIT must be a whole number")
    if tree.args.get("offset") is not None:
        off = tree.args["offset"].args.get("expression") or tree.args["offset"].this
        if not (isinstance(off, exp.Literal) and off.is_int):
            return refuse("OFFSET must be a whole number")
    if current is None or current > row_cap:
        tree = tree.limit(row_cap)
    try:
        out = tree.sql(dialect=dialect)
    except SqlglotError as error:
        return refuse(f"could not render ({str(error)[:120]})")
    return Verdict(True, out, "ok", tuple(dict.fromkeys(used)))
