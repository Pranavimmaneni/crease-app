"""Shared helpers for the scouts2 stages (phase2/out/scouts2/<folder>/).

Rules for every s2 stage:
- Read only files on disk. No network.
- Apply the folder's load_rules.csv at load (filters, maps, casts, flags). Record what was done in the stage
  description and in phase3/pipeline/s2/LOAD_RULES_APPLIED_<module>.md.
- No quoted or copied text in SQL: drop every quote column and every path to a private file (clean_public).
- Declare a foreign key only on a column that holds master ids only (FK tolerance is 0).
"""
from __future__ import annotations

import re

import pandas as pd

from .. import config as C
from ..util import read_csv, read_parquet  # noqa: F401  (re-exported for the s2 modules)

S2 = C.P2 / "scouts2"

# column names that hold copied text or private file paths; they never go to SQL
_DROP = re.compile(r"(quote|private_file|private_path|stored_private|source_span|span_text|raw_text|^text$|_text_raw)",
                   re.I)


def clean_public(df: pd.DataFrame, keep: tuple[str, ...] = ()) -> pd.DataFrame:
    """Drop quote / copied-text / private-path columns; convert object columns to pandas string."""
    df = df.copy()
    drop = [c for c in df.columns if _DROP.search(str(c)) and c not in keep]
    df = df.drop(columns=drop)
    for c in df.columns:
        if df[c].dtype == object:
            df[c] = df[c].astype("string")
    return df


def with_src(df: pd.DataFrame, source: str, licence: str) -> pd.DataFrame:
    df = df.copy()
    df["source"] = source
    df["licence"] = licence
    return df


def as_int(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce").astype("Int64")


def as_bool(s: pd.Series) -> pd.Series:
    m = {"true": True, "yes": True, "1": True, "y": True, "t": True,
         "false": False, "no": False, "0": False, "n": False, "f": False}
    return s.map(lambda v: m.get(str(v).strip().lower()) if pd.notna(v) else pd.NA).astype("boolean")


def as_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, errors="coerce", format="mixed").dt.strftime("%Y-%m-%d").astype("string")


def master_ids(name: str, col: str) -> set:
    return set(read_parquet(C.MASTER / f"{name}.parquet", columns=[col])[col].dropna().astype("int64"))


def only_master(s: pd.Series, ids: set) -> pd.Series:
    """Keep a master id only when it exists in master; else null (so the declared FK always resolves)."""
    v = as_int(s)
    return v.where(v.isin(ids)).astype("Int64")
