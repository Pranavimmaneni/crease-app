"""Read-only access to the cricket warehouse. One interface, two back ends.

WAREHOUSE_BACKEND = duckdb (default) or postgres.

DuckDB (dev and the offline fallback)
- WAREHOUSE_DUCKDB: path to a .duckdb file. Default: a snapshot copy in %LOCALAPPDATA%/crease/warehouse/.
  Make it with `python api/scripts/snapshot_warehouse.py`. The API never opens the data side's own file,
  so it never blocks a pipeline run.
- Opened read_only, external access off (no file or network reads from SQL), integer division on
  (so 7 / 2 = 3, the same as Postgres), configuration locked after that.
- Time limit: a timer interrupts the query.

Postgres (Neon)
- ASK_DATABASE_URL (login role crease_ask -> ask_reader) for agent SQL.
- WAREHOUSE_URL (login role crease_api -> crease_app) for pages.
- Each query runs in a READ ONLY transaction with SET LOCAL statement_timeout, then rolls back.

All callers write `:name` parameters. Values never go into SQL text.
"""
from __future__ import annotations

import datetime
import decimal
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from typing import NamedTuple, Protocol

from app.config import settings
from app.data.sqltext import to_backend_params

DEFAULT_TIMEOUT_S = 5.0


class QueryTimeout(RuntimeError):
    pass


class QueryError(RuntimeError):
    pass


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list]
    truncated: bool = False
    elapsed_ms: int = 0
    backend: str = ""

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def dicts(self) -> list[dict]:
        return [dict(zip(self.columns, r)) for r in self.rows]

    def scalar(self):
        return self.rows[0][0] if self.rows and self.rows[0] else None


def plain(value):
    """JSON-friendly values. Whole decimals become int, others float. Dates become ISO text."""
    if isinstance(value, decimal.Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return value.isoformat()
    if isinstance(value, float) and value != value:  # NaN
        return None
    return value


class Warehouse(Protocol):
    backend: str  # 'duckdb' or 'postgres'

    def query(self, sql: str, params: dict | None = None, *, max_rows: int | None = None,
              timeout_s: float = DEFAULT_TIMEOUT_S) -> QueryResult: ...

    def close(self) -> None: ...


# ---------------------------------------------------------------- DuckDB

def default_snapshot_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "crease" / "warehouse" / "crease.duckdb"


class DuckDBWarehouse:
    backend = "duckdb"

    def __init__(self, path: str | Path):
        import duckdb

        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(
                f"DuckDB file not found: {self.path}. Run api/scripts/snapshot_warehouse.py or set WAREHOUSE_DUCKDB.")
        s = settings()
        self._con = duckdb.connect(str(self.path), read_only=True, config={
            "enable_external_access": False,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            # DuckDB's default is 80% of the host RAM; the API host has 512 MB in total.
            "memory_limit": s.get("WAREHOUSE_DUCKDB_MEMORY") or "160MB",
            "threads": int(s.get("WAREHOUSE_DUCKDB_THREADS") or 2),
        })
        # DuckDB gives a second connect to the same file in this process the SAME database instance. When that
        # instance is locked already, a SET raises; it has the settings from the first connect, so skip them.
        locked = self._con.execute("SELECT current_setting('lock_configuration')").fetchone()[0]
        if not locked:
            self._con.execute("SET GLOBAL integer_division = true")  # GLOBAL: cursors get it too
            self._con.execute("SET lock_configuration = true")  # no SET from here on, also not from model SQL
        self._lock = threading.Lock()

    def query(self, sql: str, params: dict | None = None, *, max_rows: int | None = None,
              timeout_s: float = DEFAULT_TIMEOUT_S) -> QueryResult:
        import duckdb

        text = to_backend_params(sql, "duckdb")
        with self._lock:
            cur = self._con.cursor()  # a cursor is a separate connection to the same database
        timer = threading.Timer(timeout_s, cur.interrupt) if timeout_s else None
        started = time.monotonic()
        try:
            if timer:
                timer.start()
            cur.execute(text, params or {})
            columns = [d[0] for d in cur.description or []]
            raw = cur.fetchmany(max_rows + 1) if max_rows is not None else cur.fetchall()
        except duckdb.InterruptException as error:
            raise QueryTimeout(f"The query took longer than {timeout_s:g} seconds.") from error
        except duckdb.Error as error:
            raise QueryError(str(error).splitlines()[0][:500]) from error
        finally:
            if timer:
                timer.cancel()
            cur.close()
        truncated = max_rows is not None and len(raw) > max_rows
        rows = [[plain(v) for v in r] for r in (raw[:max_rows] if truncated else raw)]
        return QueryResult(columns, rows, truncated, int((time.monotonic() - started) * 1000), self.backend)

    def close(self) -> None:
        self._con.close()


# ---------------------------------------------------------------- Postgres

class PostgresWarehouse:
    backend = "postgres"

    def __init__(self, url: str, *, max_size: int = 3):
        from psycopg_pool import ConnectionPool

        if "-pooler" in url:
            raise RuntimeError("The warehouse URL must use the direct Neon host, not -pooler")
        self._pool = ConnectionPool(url, min_size=0, max_size=max_size, check=ConnectionPool.check_connection,
                                    open=True)

    def query(self, sql: str, params: dict | None = None, *, max_rows: int | None = None,
              timeout_s: float = DEFAULT_TIMEOUT_S) -> QueryResult:
        import psycopg

        text = to_backend_params(sql, "psycopg")
        started = time.monotonic()
        try:
            with self._pool.connection() as conn:
                conn.read_only = True
                try:
                    with conn.cursor() as cur:
                        cur.execute(f"SET LOCAL statement_timeout = '{int(timeout_s * 1000)}ms'")
                        cur.execute(text, params or {})  # a dict, also when empty: %% must become %
                        columns = [d.name for d in cur.description or []]
                        raw = cur.fetchmany(max_rows + 1) if max_rows is not None else cur.fetchall()
                finally:
                    conn.rollback()
        except psycopg.errors.QueryCanceled as error:
            raise QueryTimeout(f"The query took longer than {timeout_s:g} seconds.") from error
        except psycopg.Error as error:
            raise QueryError((str(error).splitlines() or [type(error).__name__])[0][:500]) from error
        truncated = max_rows is not None and len(raw) > max_rows
        rows = [[plain(v) for v in r] for r in (raw[:max_rows] if truncated else raw)]
        return QueryResult(columns, rows, truncated, int((time.monotonic() - started) * 1000), self.backend)

    def explain_cost(self, sql: str, params: dict | None = None) -> float:
        """Planner total cost (Postgres only). The guard refuses SQL above a threshold."""
        result = self.query("EXPLAIN (FORMAT JSON) " + sql, params, timeout_s=DEFAULT_TIMEOUT_S)
        plan = result.rows[0][0]
        if isinstance(plan, str):
            import json
            plan = json.loads(plan)
        return float(plan[0]["Plan"]["Total Cost"])

    def close(self) -> None:
        self._pool.close()


# ---------------------------------------------------------------- choose

def backend_name() -> str:
    return (settings().get("WAREHOUSE_BACKEND") or "duckdb").strip().lower()


def duckdb_path() -> Path:
    return Path(settings().get("WAREHOUSE_DUCKDB") or default_snapshot_path())


class _Info(NamedTuple):
    currsize: int


# One lock for both builders. It is re-entrant because page_warehouse() calls ask_warehouse() on DuckDB.
_BUILD_LOCK = threading.RLock()


def _once(build: Callable[[], Warehouse]) -> Callable[[], Warehouse]:
    """Build the warehouse once per process, also when many requests come at the same time on a cold API.
    (functools.lru_cache does not lock: 2 threads could both build, and the second DuckDB connect then failed
    on `SET lock_configuration`.) Keeps lru_cache's cache_clear() and cache_info().currsize."""
    box: dict[str, Warehouse] = {}

    @wraps(build)
    def get() -> Warehouse:
        found = box.get("w")
        if found is not None:
            return found
        with _BUILD_LOCK:
            if "w" not in box:  # checked again: another thread may have built it while this one waited
                box["w"] = build()
            return box["w"]

    def cache_clear() -> None:
        with _BUILD_LOCK:
            box.clear()

    get.cache_clear = cache_clear  # type: ignore[attr-defined]
    get.cache_info = lambda: _Info(len(box))  # type: ignore[attr-defined]
    return get


@_once
def ask_warehouse() -> Warehouse:
    """The warehouse for agent SQL (ask_reader on Postgres)."""
    if backend_name() == "postgres":
        return PostgresWarehouse(settings()["ASK_DATABASE_URL"])
    return DuckDBWarehouse(duckdb_path())


@_once
def page_warehouse() -> Warehouse:
    """The warehouse for pages and tools that run fixed SQL (crease_app on Postgres)."""
    if backend_name() == "postgres":
        return PostgresWarehouse(settings()["WAREHOUSE_URL"])
    return ask_warehouse()  # DuckDB: one read-only file serves both


def close_all() -> None:
    for fn in (page_warehouse, ask_warehouse):
        if fn.cache_info().currsize:
            try:
                fn().close()
            except Exception:
                pass
            fn.cache_clear()
