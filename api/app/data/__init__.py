"""Data access layer for the Phase 3 warehouse (PRD v2 section 5).

- `warehouse.py`: one interface, two back ends. DuckDB (dev and offline fallback) and Postgres (Neon).
- `sqlguard.py`: the SQL guard for model-written SQL (ARCHITECTURE.md 8.1).
- `allowlist.py`: the Ask allow-list, read from `etl_table_catalog` (private = false).

All SQL in this package is plain ANSI SQL that runs on both DuckDB and Postgres.
Parameters use the `:name` style. The back end translates them.
"""
