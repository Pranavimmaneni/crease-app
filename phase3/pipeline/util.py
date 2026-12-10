"""Shared helpers: table registry, run context, readers, name matching."""
from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C


# --------------------------------------------------------------------------------------
# Table registry: one entry per output table (drives writers, DDL, catalog and README).
# --------------------------------------------------------------------------------------
@dataclass
class TableSpec:
    name: str
    layer: str                 # staging | core | mart | meta
    grain: str
    key: list[str] | None
    sources: str
    description: str
    fks: dict[str, str] = field(default_factory=dict)   # column -> "table(column)"
    private: bool = False      # licensed / terms-restricted content (still numbers only)


REGISTRY: dict[str, TableSpec] = {}


def spec(name, layer, grain, key, sources, description, fks=None, private=False):
    REGISTRY[name] = TableSpec(name, layer, grain, key, sources, description, fks or {}, private)


# --------------------------------------------------------------------------------------
# Run context
# --------------------------------------------------------------------------------------
@dataclass
class Context:
    mode: str                          # sample | full
    out_dir: Path
    force: bool = False
    t: dict[str, pd.DataFrame] = field(default_factory=dict)
    match_ids: set | None = None       # None = all matches
    timings: dict[str, float] = field(default_factory=dict)
    input_files: dict[str, list[str]] = field(default_factory=dict)

    def put(self, name: str, df: pd.DataFrame):
        if name not in REGISTRY:
            raise KeyError(f"table {name} is not registered")
        self.t[name] = df.reset_index(drop=True)

    def get(self, name: str) -> pd.DataFrame:
        return self.t[name]


def log(msg: str):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------------------
# Readers
# --------------------------------------------------------------------------------------
def rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(C.ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def read_parquet(path: Path, columns=None, retries: int = 4) -> pd.DataFrame:
    """Read a parquet file; retry briefly because the ESPN scraper may be rewriting its files."""
    last = None
    for i in range(retries):
        try:
            return pd.read_parquet(path, columns=columns)
        except Exception as exc:  # noqa: BLE001 - partial writes raise various arrow errors
            last = exc
            time.sleep(2 + 3 * i)
    raise last


def read_csv(path: Path, **kw) -> pd.DataFrame:
    kw.setdefault("low_memory", False)
    return pd.read_csv(path, **kw)


def fingerprint(paths) -> dict:
    out = {}
    for p in paths:
        p = Path(p)
        if p.exists():
            st = p.stat()
            out[rel(p)] = [st.st_size, int(st.st_mtime)]
        else:
            out[rel(p)] = None
    return out


def file_freshness(paths) -> str:
    """Latest modification date (UTC, YYYY-MM-DD HH:MM) of the input files."""
    ts = [Path(p).stat().st_mtime for p in paths if Path(p).exists()]
    if not ts:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(max(ts)))


# --------------------------------------------------------------------------------------
# Name normalisation and matching (offline only)
# --------------------------------------------------------------------------------------
def norm(s) -> str:
    if s is None or (isinstance(s, float) and np.isnan(s)) or s is pd.NA:
        return ""
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


NATION_FIX = {
    "united states": "United States of America",
    "usa": "United States of America",
    "u s a": "United States of America",
    "united states of america": "United States of America",
    "uae": "United Arab Emirates",
    "u a e": "United Arab Emirates",
    "west indies": "West Indies",
    "eswatini": "Eswatini",
    "swaziland": "Eswatini",
    "wales": "England",
    # Caribbean nations play for West Indies in T20Is
    "jamaica": "West Indies", "trinidad and tobago": "West Indies", "barbados": "West Indies",
    "guyana": "West Indies", "antigua and barbuda": "West Indies", "st kitts and nevis": "West Indies",
    "saint kitts and nevis": "West Indies", "st lucia": "West Indies", "saint lucia": "West Indies",
    "grenada": "West Indies", "dominica": "West Indies", "st vincent and the grenadines": "West Indies",
    "saint vincent and the grenadines": "West Indies",
}


def norm_nation(s):
    n = norm(s)
    if not n:
        return None
    if n in NATION_FIX:
        return NATION_FIX[n]
    return str(s).strip()


def to_date_str(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, errors="coerce").dt.strftime("%Y-%m-%d")


def safe_div(a, b, scale=1.0):
    a = np.asarray(a, dtype="float64")
    b = np.asarray(b, dtype="float64")
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(b > 0, a / b * scale, np.nan)
    return r


def save_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default
