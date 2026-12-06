"""The data version that caches are keyed on (plan v3 W-23, W-50).

1. DATA_VERSION in the settings (L sets it at a merge or deploy, for example "v3"), else
2. DuckDB: "vN" when the file is named crease_vN.duckdb, else a fingerprint of the file (name, size, change time),
   so a new snapshot gives a new version, else
3. Postgres with no DATA_VERSION: "pg".
The value is read once per process: a new data version needs an API restart (plan v3 section 7, daily job).
"""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache

from app.config import settings


@lru_cache
def data_version() -> str:
    explicit = (settings().get("DATA_VERSION") or "").strip()
    if explicit:
        return explicit
    from app.data.warehouse import backend_name, duckdb_path

    if backend_name() == "postgres":
        return "pg"
    path = duckdb_path()
    m = re.fullmatch(r"crease_v(\d+)\.duckdb", path.name)
    if m:
        return f"v{m.group(1)}"
    try:
        st = path.stat()
    except OSError:
        return "unknown"
    return "f-" + hashlib.sha256(f"{path.name}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:12]
