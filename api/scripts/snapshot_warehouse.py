"""Copy the data side's crease.duckdb to a private snapshot that the API reads.

Why: DuckDB locks a file that a process has open. If the API opened the data side's own file, a
pipeline run could fail to write it. The API reads this copy instead.

Usage (repo root):
    api/.venv/Scripts/python.exe api/scripts/snapshot_warehouse.py [--src PATH] [--dst PATH]

Defaults: src = CREASE_DATA_DIR/phase3/warehouse/crease.duckdb (CREASE_DATA_DIR defaults to ~/Downloads/crease-data);
dst = WAREHOUSE_DUCKDB, or %LOCALAPPDATA%/crease/warehouse/crease.duckdb. The copy is outside the repo.
The script refuses a copy if the source file changed during the copy (a pipeline run was writing it).
"""
import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.data.warehouse import duckdb_path  # noqa: E402


def data_dir() -> Path:
    return Path(settings().get("CREASE_DATA_DIR") or Path.home() / "Downloads" / "crease-data")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=data_dir() / "phase3" / "warehouse" / "crease.duckdb")
    ap.add_argument("--dst", type=Path, default=duckdb_path())
    a = ap.parse_args()
    repo = Path(__file__).resolve().parents[2]
    if repo in a.dst.resolve().parents:
        print("Refused: the snapshot must be outside the repo.")
        return 2
    before = a.src.stat()
    a.dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.dst.with_suffix(".tmp")
    shutil.copy2(a.src, tmp)
    after = a.src.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        tmp.unlink()
        print("Refused: the source changed during the copy. Try again after the pipeline run ends.")
        return 1
    tmp.replace(a.dst)
    print(f"Snapshot: {a.dst} ({after.st_size / 1e6:.0f} MB, source modified {after.st_mtime_ns // 10**9})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
