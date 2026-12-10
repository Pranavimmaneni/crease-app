"""Shared fixtures for the warehouse tests (stdlib unittest; pytest also runs them).

Which warehouse is tested:
    CREASE_WAREHOUSE=phase3/warehouse/sample  python -m unittest discover -s phase3/pipeline/tests -t .
Default: phase3/warehouse if a full build exists there, else phase3/warehouse/sample.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
MASTER = Path(os.environ["CREASE_MASTER"]) if os.environ.get("CREASE_MASTER") else ROOT / "master" / "parquet"
SCOUTS = ROOT / "phase2" / "out" / "scouts"


def warehouse() -> Path:
    env = os.environ.get("CREASE_WAREHOUSE")
    if env:
        p = Path(env)
        return p if p.is_absolute() else ROOT / p
    full = ROOT / "phase3" / "warehouse"
    if (full / "run_manifest.json").exists():
        return full
    return full / "sample"


@lru_cache(maxsize=None)
def manifest() -> dict:
    return json.loads((warehouse() / "run_manifest.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def T(name: str) -> pd.DataFrame:
    return pd.read_parquet(warehouse() / "parquet" / f"{name}.parquet")


@lru_cache(maxsize=None)
def master(name: str, columns: tuple | None = None) -> pd.DataFrame:
    return pd.read_parquet(MASTER / f"{name}.parquet", columns=list(columns) if columns else None)


@lru_cache(maxsize=None)
def master_matches_in_scope() -> pd.DataFrame:
    """Master matches filtered the same way as the run (computed independently of the pipeline)."""
    m = master("matches")
    sf = manifest().get("sample_filter")
    if not sf:
        return m
    c = master("competitions")
    sid = dict(zip(c.short_name, c.competition_id))
    keep = pd.Series(False, index=m.index)
    for short, seasons in sf.items():
        keep |= (m.competition_id == sid[short]) & m.season_key.isin(seasons)
    return m[keep]


def no_super(b: pd.DataFrame) -> pd.DataFrame:
    return b[~b.is_super_over.astype(bool)]
