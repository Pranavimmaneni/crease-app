"""The frozen forecast of the IPL 2027 auction (W-52; session L freezes and publishes it at W-55).

What is frozen, for each player of the active (official) pool:
- the engine forecast: 200 AI-only runs of web/src/auction/freeze.ts (the mock auction engine, no model call) with
  the teams as the live page has them: chance sold, sale price P10/P50/P90 when sold, chance of each buyer;
- baseline B0: the price model's own P10/P50/P90 and p_sell, with no engine;
- the facts the accuracy report needs: list_sr_no, role, overseas, capped, base price, last IPL price.
The file also holds what W-55 hashes: the pool, the official list and the link file (SHA-256), the data version,
the engine commit and the engine file's SHA-256, the model card, the seeds and the metric list.

    python -m app.auction.freeze [--runs 200] [--first-seed 1] [--out-dir DIR]     (from api/)

The file goes to <data>/phase3/auction_freeze/ (outside git) and is made read-only. It is never overwritten.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path

from app.auction import accuracy
from app.auction import official
from app.auction import plans as plans_mod
from app.auction import pool as pool_mod

REPO = Path(__file__).resolve().parents[3]
ENGINE_TS = REPO / "web" / "src" / "auction" / "engine.ts"
FREEZE_TS = REPO / "web" / "src" / "auction" / "freeze.ts"
OUT_DIR = official.DATA_DIR / "phase3" / "auction_freeze"
RUNS, FIRST_SEED = 200, 1


def sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def sha256_json(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def engine_commit() -> str | None:
    try:
        return subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def live_state(conn) -> dict:
    """Pool, teams and rules as the public /api/auction/state gives them to the browser (a team plan only when it
    is live: reviewed, or review not required)."""
    from app import appsettings
    from app.routers.auction import _plans_for

    pool = pool_mod.active_pool(conn)
    plans = _plans_for(conn, pool)
    require_review = bool(appsettings.get(conn, "auction_require_review"))
    agents_on = bool(appsettings.get(conn, "agent_auction_teams"))
    teams = []
    for t in pool_mod.team_state():
        plan = plans.get(t["team"])
        plan = plans_mod.live_targets(plan, agents_on) if plan else plan
        live = plan if plan and (plan.get("reviewed_by") or not require_review) else None
        teams.append({**t, "plan": live})
    return {"pool": pool, "players": pool["players"], "teams": teams, "rules": pool_mod.rules()}


def run_engine(state: dict, runs: int = RUNS, first_seed: int = FIRST_SEED) -> dict:
    """The engine forecast: node runs web/src/auction/freeze.ts on a temporary state file."""
    body = {"players": state["players"], "teams": state["teams"], "rules": state["rules"]}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "state.json"
        path.write_text(json.dumps(body, default=str), encoding="utf-8")
        out = subprocess.run(["node", str(FREEZE_TS), str(path), str(runs), str(first_seed)], capture_output=True,
                             text=True, encoding="utf-8", cwd=str(REPO / "web"), check=False)
    if out.returncode != 0:
        raise RuntimeError(f"the engine run failed: {out.stderr.strip()[:500]}")
    return json.loads(out.stdout)


def build(state: dict, runs: int = RUNS, first_seed: int = FIRST_SEED) -> dict:
    pool = state["pool"]
    if pool.get("source") == "derived":
        raise ValueError("The active pool is the derived pool: the freeze is for the official list only.")
    fc = run_engine(state, runs, first_seed)
    by_id = {f["id"]: f for f in fc["players"]}
    players = []
    for p in state["players"]:
        f = by_id[p["id"]]
        players.append({
            "id": p["id"], "player_id": p.get("player_id"), "name": p["name"], "list_sr_no": p.get("list_sr_no"),
            "set_code": p.get("set_code"), "role": p["role"], "overseas": p["overseas"], "capped": p.get("capped"),
            "base_cr": p["base_cr"], "last_price_cr": p.get("last_price_cr"),
            "engine": {k: f[k] for k in ("p_sold", "price_p10", "price_p50", "price_p90", "buyers")},
            "b0": {"p_sell": p.get("p_sell"), "p10": p["p10"], "p50": p["p50"], "p90": p["p90"]}})
    slots = sum(t["slots"] for t in state["teams"])
    return {
        "kind": "crease_auction_forecast_2027", "made_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "pool": {"version": pool["pool_version"], "label": pool["label"], "source": pool.get("source"),
                 "players": len(players), "sha256": sha256_json(pool["players"])},
        "inputs": {"official_list_sha256": sha256(official.OFFICIAL_CSV), "link_file_sha256": sha256(official.LINKED_CSV),
                   "data_version": _data_version(), "engine_commit": engine_commit(),
                   "engine_sha256": sha256(ENGINE_TS), "forecast_code_sha256": sha256(FREEZE_TS),
                   "model_card_sha256": sha256_json(pool.get("model_card")),
                   "plans_sha256": sha256_json({t["team"]: t["plan"] for t in state["teams"]}),
                   "rules": state["rules"]},
        "seeds": {"runs": fc["runs"], "first_seed": fc["first_seed"]},
        "slots": slots, "violations": fc["violations"],
        "metrics": accuracy.METRICS, "baselines": accuracy.BASELINES,
        "teams": [{**t, "slots": next(x["slots"] for x in state["teams"] if x["team"] == t["team"]),
                   "purse_cr": next(x["purse_cr"] for x in state["teams"] if x["team"] == t["team"])}
                  for t in fc["teams"]],
        "players": players,
    }


def _data_version() -> str | None:
    try:
        from app.data.version import data_version

        return data_version()
    except Exception:  # noqa: BLE001 - the version is a label in the file, not a reason to stop
        return None


def write(forecast: dict, out_dir: Path = OUT_DIR) -> Path:
    """Write the file read-only. A file with the same name is never overwritten."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = forecast["made_at"].replace(":", "").replace("-", "").replace("+0000", "Z")
    path = out_dir / f"forecast_2027_{stamp}.json"
    if path.exists():
        raise FileExistsError(f"{path} exists: a frozen file is never overwritten")
    path.write_text(json.dumps(forecast, indent=1, default=str), encoding="utf-8")
    os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=RUNS)
    ap.add_argument("--first-seed", type=int, default=FIRST_SEED)
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    a = ap.parse_args()
    from app.db import connection

    with connection() as conn:
        state = live_state(conn)
    fc = build(state, a.runs, a.first_seed)
    path = write(fc, a.out_dir)
    sold = sum(p["engine"]["p_sold"] for p in fc["players"])
    print(f"Pool v{fc['pool']['version']} ({fc['pool']['players']} players), {fc['seeds']['runs']} runs, "
          f"{fc['violations']} rule breaks, {sold:.1f} sold a run for {fc['slots']} slots")
    print(f"Frozen (read-only): {path}  SHA-256 {sha256(path)}")


if __name__ == "__main__":
    main()
