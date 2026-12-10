"""Stat pages on the DuckDB warehouse (10 Dec 2026).

The page SQL in app/stats was written for Postgres (psycopg parameters, 6 materialized views, bowling_groups).
DuckPages runs the same SQL text on the read-only DuckDB warehouse, so the pages show the same data as Ask,
the plans and fantasy. It changes only the form of the SQL, never a number:
  * `%(name)s` becomes `$name`, and `%%` becomes `%`. Values stay bound parameters.
  * The 6 materialized views of db/views.sql and the bowling_groups table do not exist in the warehouse file.
    DuckPages builds them once for each API process as TEMPORARY tables, from the same SELECT text (about 2 s,
    about 35 MB of memory). Temporary tables live in memory on one connection: the warehouse file stays read only.
All page queries run on that one connection, one at a time (each takes milliseconds).
"""
import os
import re
import threading
import time
from collections.abc import Iterator

from app.stats.views_duck import VIEWS_SQL

BOWLING_GROUPS = """bowling_groups(style_id, bowling_group) AS (VALUES
    (1, 'Left-arm pace'), (2, 'Left-arm pace'), (3, 'Left-arm pace'), (4, 'Left-arm pace'), (5, 'Left-arm pace'),
    (6, 'Left-arm pace'), (7, 'Left-arm pace'), (8, 'Left-arm wrist-spin'), (9, 'Leg-spin'), (10, 'Leg-spin'),
    (11, 'Right-arm pace'), (12, 'Right-arm pace'), (13, 'Right-arm pace'), (14, 'Right-arm pace'),
    (15, 'Right-arm pace'), (16, 'Right-arm pace'), (17, 'Right-arm pace'), (18, 'Right-arm pace'),
    (19, 'Right-arm pace'), (20, 'Right-arm pace'), (21, 'Right-arm pace'), (22, 'Right-arm pace'),
    (23, 'Off-spin'), (24, 'Off-spin'), (25, 'Off-spin'), (26, 'Off-spin'),
    (27, 'Left-arm orthodox'), (28, 'Left-arm orthodox'))"""

VIEW_NAMES = ("mv_batter_phase", "mv_bowler_phase", "mv_pitch_map", "mv_batter_venue", "mv_venue_season",
              "mv_innings_totals")
_PARAM = re.compile(r"%\((\w+)\)s")


def _load_views() -> dict[str, str]:
    """name -> SELECT text, from the copy of the view definitions in views_duck.py."""
    text = re.sub(r"--[^\n]*", "", VIEWS_SQL)
    found = {}
    for stmt in text.split(";"):
        m = re.match(r"\s*CREATE MATERIALIZED VIEW (\w+) AS\s+(.*)", stmt, re.DOTALL)
        if m:
            found[m.group(1)] = m.group(2).strip()
    missing = set(VIEW_NAMES) - set(found)
    if missing:
        raise RuntimeError(f"views_duck.py has no definition for: {sorted(missing)}")
    return found


_views: dict[str, str] | None = None


def views() -> dict[str, str]:
    global _views
    if _views is None:
        _views = _load_views()
    return _views


def pages_backend() -> str:
    """'duckdb' (default: the stat pages read the warehouse) or 'postgres' (the midterm copy on Neon).
    The environment wins over .env, so a test can change it."""
    from app.config import settings

    value = os.environ.get("PAGES_BACKEND", settings().get("PAGES_BACKEND") or "duckdb").strip().lower()
    return "postgres" if value == "postgres" else "duckdb"


def translate(sql: str) -> str:
    """psycopg parameter marks -> DuckDB parameter marks. Nothing else changes."""
    return _PARAM.sub(lambda m: f"${m.group(1)}", sql).replace("%%", "%")


class _Result:
    def __init__(self, rows: list[dict]):
        self._rows = rows

    def fetchall(self) -> list[dict]:
        return self._rows

    def fetchone(self) -> dict | None:
        return self._rows[0] if self._rows else None


class DuckPages:
    """The small part of a psycopg connection that app/stats uses: execute(sql, params) -> rows as dicts.

    con: a DuckDB connection used only by this object (a cursor of the warehouse connection)."""

    def __init__(self, con, timeout_s: float = 20.0):
        self._con = con
        self._timeout_s = timeout_s
        self._lock = threading.Lock()
        self.build_ms = self._build()

    def _build(self) -> int:
        started = time.monotonic()
        self._con.execute(f"CREATE TEMP TABLE bowling_groups AS WITH {BOWLING_GROUPS} SELECT * FROM bowling_groups")
        for name in VIEW_NAMES:
            self._con.execute(f"CREATE TEMP TABLE {name} AS {views()[name]}")
        return int((time.monotonic() - started) * 1000)

    def execute(self, sql: str, params: dict | None = None) -> _Result:
        text = translate(sql)
        wanted = set(re.findall(r"\$(\w+)", text))
        bound = {k: v for k, v in (params or {}).items() if k in wanted}  # DuckDB refuses a parameter the SQL lacks
        with self._lock:
            timer = threading.Timer(self._timeout_s, self._con.interrupt)
            try:
                timer.start()
                self._con.execute(text, bound)
                columns = [d[0] for d in self._con.description or []]
                return _Result([dict(zip(columns, row)) for row in self._con.fetchall()])
            finally:
                timer.cancel()


_pages: tuple[object, DuckPages] | None = None  # (the warehouse it was built on, the pages connection)
_pages_lock = threading.Lock()


def pages() -> DuckPages:
    """One DuckPages for each open warehouse, built on the first page request (about 2 s). When the warehouse
    was closed and opened again (tests do this), a new one is built."""
    global _pages
    from app.data.warehouse import page_warehouse

    warehouse = page_warehouse()
    found = _pages
    if found is not None and found[0] is warehouse:
        return found[1]
    with _pages_lock:
        if _pages is None or _pages[0] is not warehouse:
            if warehouse.backend != "duckdb":
                raise RuntimeError("PAGES_BACKEND=duckdb needs WAREHOUSE_BACKEND=duckdb")
            with warehouse._lock:
                con = warehouse._con.cursor()  # a cursor is a separate connection to the same database
            _pages = (warehouse, DuckPages(con))
        return _pages[1]


def get_pages_conn() -> Iterator:
    """FastAPI dependency for the stat pages (and for code that maps IDs to the stat pages).
    duckdb: the warehouse that Ask and the plans read. postgres: one pooled connection to the midterm copy."""
    if pages_backend() == "postgres":
        from app.db import connection

        with connection() as conn:
            yield conn
    else:
        yield pages()
