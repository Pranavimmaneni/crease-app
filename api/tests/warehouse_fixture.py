"""Shared test helpers for the DuckDB warehouse snapshot. Tests skip when no snapshot exists.

One process opens the DuckDB file once (DuckDB shares one instance per file, and its configuration is
locked after the first open), so tests use the app's own cached warehouse.
"""
import pytest

from app.data.warehouse import Warehouse, ask_warehouse, backend_name, duckdb_path


def has_warehouse() -> bool:
    return backend_name() == "duckdb" and duckdb_path().exists()


needs_warehouse = pytest.mark.skipif(not has_warehouse(),
                                     reason="no DuckDB snapshot (run api/scripts/snapshot_warehouse.py)")


def warehouse() -> Warehouse:
    return ask_warehouse()
