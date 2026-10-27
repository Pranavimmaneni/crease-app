"""Run Ask SQL as the login role crease_ask (DATABASE_URL_ASK, direct Neon host).

Every query runs inside BEGIN READ ONLY with SET LOCAL statement_timeout = '5s', and is then rolled back.
crease_ask can only read the cricket tables and the mv_* views (db/roles.sql).
"""
import datetime
import decimal
import re
import time
from dataclasses import dataclass, field

import psycopg
from psycopg_pool import ConnectionPool

from app.ask.sqlcheck import MAX_ROWS
from app.config import settings

_pool: ConnectionPool | None = None


def _ask_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        url = settings()["DATABASE_URL_ASK"]
        if "-pooler" in url:
            raise RuntimeError("DATABASE_URL_ASK must use the direct Neon host, not -pooler")
        _pool = ConnectionPool(url, min_size=0, max_size=3, check=ConnectionPool.check_connection, open=True)
    return _pool


def close_ask_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@dataclass
class RunResult:
    status: str  # 'ok', 'no_rows', 'failed' or 'time_limit'
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    error: str | None = None
    ms: int = 0


def _plain(value):
    """JSON-friendly values. Decimals keep their text form, so ROUND(x, 1) stays '162.0'."""
    if isinstance(value, decimal.Decimal):
        return int(value) if value.as_tuple().exponent >= 0 else value
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return value


def run(sql: str, params: dict | None = None) -> RunResult:
    started = time.monotonic()
    try:
        with _ask_pool().connection() as conn:
            conn.read_only = True
            try:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL statement_timeout = '5s'")
                    cur.execute(sql, params)
                    columns = [d.name for d in cur.description or []]
                    rows = [[_plain(v) for v in row] for row in cur.fetchmany(MAX_ROWS)]
            finally:
                conn.rollback()
    except psycopg.errors.QueryCanceled:
        return RunResult("time_limit", error="The query took longer than 5 seconds.",
                         ms=int((time.monotonic() - started) * 1000))
    except psycopg.Error as error:
        message = str(error).splitlines()[0] if str(error) else type(error).__name__
        return RunResult("failed", error=message, ms=int((time.monotonic() - started) * 1000))
    ms = int((time.monotonic() - started) * 1000)
    return RunResult("ok" if rows else "no_rows", columns, rows, ms=ms)


_OPTIONAL = r"\((?:NULL|'[^']*'|\d+)::\w+(?:\[\])? IS NULL OR ((?:[^()]|\([^()]*\))*)\)"


def tidy(sql: str) -> str:
    """Drop the filters a question did not use, so the shown SQL reads like hand-written SQL."""
    unused = _OPTIONAL.replace(r"(?:NULL|'[^']*'|\d+)", "NULL")
    sql = re.sub(r"\s*FILTER \(WHERE " + unused + r"\)", "", sql)
    sql = re.sub(unused + r"\s+AND\s+", "", sql)
    sql = re.sub(r"\s+AND\s+" + unused, "", sql)
    sql = re.sub(_OPTIONAL, r"(\1)", sql)
    sql = re.sub(r"\s+AND\s+(\w+\.)?season BETWEEN 2000 AND 2100", "", sql)
    sql = re.sub(r"(\w+\.)?season BETWEEN 2000 AND 2100\s+AND\s+", "", sql)
    sql = re.sub(r"\s+WHERE\s+(\w+\.)?season BETWEEN 2000 AND 2100(?=\s*(\)|$|GROUP|ORDER))", "", sql)
    return sql


def show_sql(sql: str, params: dict | None) -> str:
    """The SQL with its values written in, for the "How we got this" box. Display only; never executed."""
    if not params:
        return sql.strip()
    with _ask_pool().connection() as conn:
        try:
            return tidy(psycopg.ClientCursor(conn).mogrify(sql, params).strip())
        finally:
            conn.rollback()
