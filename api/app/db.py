"""Database pool. The API connects as crease_api (DATABASE_URL_APP).

Every query uses bound parameters. SQL text in this app is constant: user input never goes into it.
"""
from collections.abc import Iterator
from contextlib import contextmanager

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

_pool: ConnectionPool | None = None


def open_pool() -> None:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings()["DATABASE_URL_APP"],
            min_size=1,
            max_size=15,  # a question holds one connection while the model answers
            kwargs={"row_factory": dict_row, "autocommit": True},
            check=ConnectionPool.check_connection,  # Neon closes idle connections after a sleep
            open=True,
        )


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connection(timeout: float | None = None) -> Iterator[Connection]:
    open_pool()
    with _pool.connection(timeout) as conn:
        yield conn


def get_conn() -> Iterator[Connection]:
    """FastAPI dependency: one pooled connection per request."""
    with connection() as conn:
        yield conn
