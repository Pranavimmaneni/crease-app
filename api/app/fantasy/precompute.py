"""Nightly precompute for fantasy (W-35). No model. Run by hand or by a nightly job:

    api/.venv/Scripts/python.exe -m app.fantasy.precompute [--fixtures 3]

(from the `api` folder). It writes JSON files outside git, in FANTASY_CACHE_DIR (default
%LOCALAPPDATA%/crease/fantasy):
1. the backtest (backtest_<data version>_<rules version>.json);
2. the pool of the next BBL fixtures that have both squads (pool_<fixture>_<data version>_<squad file key>.json).
The API reads a file only when its key matches the data version, the rules version and the squad file, so an old
file is never used. Without a file, the API makes the same numbers itself (slower on the first call).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from app.data.version import data_version


def cache_dir() -> Path:
    explicit = os.environ.get("FANTASY_CACHE_DIR", "").strip()
    if explicit:
        return Path(explicit)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "crease" / "fantasy"


def _key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def backtest_path(version: str, rules_version: str) -> Path:
    return cache_dir() / f"backtest_{_key(version)}_{_key(rules_version)}.json"


def pool_path(fixture_id: int, version: str, squad_stamp: str) -> Path:
    return cache_dir() / f"pool_{int(fixture_id)}_{_key(version)}_{_key(squad_stamp)}.json"


def write_json(path: Path, data: dict) -> None:
    """Write to a temp file, then rename: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, default=str)
    os.replace(tmp, path)


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pool_from_file(data: dict) -> dict:
    """JSON keys are text: the history dict is keyed by player_id (a whole number)."""
    data["history"] = {int(k): v for k, v in (data.get("history") or {}).items()}
    return data


def upcoming_fixture_ids(limit: int, today: str | None = None) -> list[int]:
    """The next BBL fixtures on or after today with both squads in the squad file."""
    import datetime as dt

    from app.data.warehouse import page_warehouse
    from app.fantasy.squads import load_squads
    today = today or dt.date.today().isoformat()
    squads = load_squads("BBL")
    rows = page_warehouse().query("""
SELECT fixture_id, team1_name, team2_name FROM ref_fixtures
WHERE competition_id = 4 AND row_type = 'match' AND NOT is_placeholder AND match_date >= :today
ORDER BY match_date, fixture_id""", {"today": today}).dicts()
    return [r["fixture_id"] for r in rows if r["team1_name"] in squads and r["team2_name"] in squads][:limit]


def main(argv: list[str] | None = None) -> int:
    from app.fantasy import pool as fp
    from app.fantasy.backtest import run_backtest
    from app.fantasy.rules import load_rules
    from app.fantasy.squads import file_stamp

    ap = argparse.ArgumentParser(description="Precompute fantasy pools and the backtest (no model).")
    ap.add_argument("--fixtures", type=int, default=3, help="how many coming BBL fixtures (default 3)")
    ap.add_argument("--skip-backtest", action="store_true")
    args = ap.parse_args(argv)
    version, rules = data_version(), load_rules()
    print(f"Data version {version}. Rules {rules['version']}. Folder {cache_dir()}")
    if not args.skip_backtest:
        t = time.perf_counter()
        bt = run_backtest()
        bt.update({"data_version": version, "made_at": time.strftime("%Y-%m-%d %H:%M:%S")})
        write_json(backtest_path(version, rules["version"]), bt)
        print(f"Backtest: {bt['n_used']} matches, status {bt['status']}, {time.perf_counter() - t:.1f} s")
    stamp = file_stamp()
    for fid in upcoming_fixture_ids(args.fixtures):
        t = time.perf_counter()
        fp._pool_cached.cache_clear()
        data = fp.compute_pool(fid, version)
        write_json(pool_path(fid, version, stamp), data)
        print(f"Pool for fixture {fid}: {len(data['players'])} players, {time.perf_counter() - t:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
