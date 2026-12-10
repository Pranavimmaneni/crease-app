"""Run the Crease phase-3 pipeline.

    python -m phase3.pipeline.run --mode sample     # IPL 2024-2026 + T20I 2025-2026 -> phase3/warehouse/sample/
    python -m phase3.pipeline.run --mode full       # all 8,740 matches            -> phase3/warehouse/

Options: --force (ignore the staging cache), --no-sqlite, --no-duckdb, --out DIR.
Idempotent: every run rebuilds core and marts from the inputs and replaces the outputs atomically.
No network access. Inputs are read-only.
"""
from __future__ import annotations

import argparse
import ctypes
import sys
import time
from pathlib import Path

from . import config as C
from . import core, export, marts, reference, staging
from . import s2  # noqa: F401  (registers the scouts2 stages before staging.run)
from .util import Context, log, save_json


def _lower_priority():
    """Run below normal priority on Windows so the ESPN scraper keeps its CPU share."""
    try:
        if sys.platform == "win32":
            h = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetPriorityClass(h, 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
    except Exception:  # noqa: BLE001
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["sample", "full"], default="sample")
    ap.add_argument("--out", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-sqlite", action="store_true")
    ap.add_argument("--no-duckdb", action="store_true")
    a = ap.parse_args(argv)
    _lower_priority()
    out = Path(a.out) if a.out else (C.WAREHOUSE if a.mode == "full" else C.WAREHOUSE / "sample")
    out.mkdir(parents=True, exist_ok=True)
    gi = out / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n", encoding="utf-8")
    ctx = Context(mode=a.mode, out_dir=out, force=a.force)
    t0 = time.time()
    built_at = time.strftime("%Y-%m-%d %H:%M", time.gmtime())
    log(f"Crease pipeline: mode={a.mode} out={out}")
    staging.run(ctx)
    t1 = time.time()
    core.run(ctx)
    reference.run(ctx)
    t2 = time.time()
    marts.run(ctx)
    t3 = time.time()
    export.build_catalog(ctx, built_at)
    export.write_parquet(ctx)
    if not a.no_sqlite:
        export.write_sqlite(ctx)
    if not a.no_duckdb:
        export.write_duckdb(ctx)
    export.write_pg_ddl(ctx)
    t4 = time.time()
    run = {"mode": a.mode, "built_at_utc": built_at, "seconds": {"staging": round(t1 - t0, 1), "core": round(t2 - t1, 1),
           "marts": round(t3 - t2, 1), "export": round(t4 - t3, 1), "total": round(t4 - t0, 1)},
           "tables": {n: len(df) for n, df in ctx.t.items()},
           "sample_filter": C.SAMPLE_FILTER if a.mode == "sample" else None}
    save_json(out / "run_manifest.json", run)
    log(f"done in {t4 - t0:.0f}s (staging {t1 - t0:.0f}s, core {t2 - t1:.0f}s, marts {t3 - t2:.0f}s, "
        f"export {t4 - t3:.0f}s)")


if __name__ == "__main__":
    main()
