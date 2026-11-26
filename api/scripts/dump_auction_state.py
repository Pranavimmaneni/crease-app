"""Write the auction state, with all 10 team plans (reviewed or not), for the engine tests.

    python scripts/dump_auction_state.py   (from api/)

The file goes next to the warehouse snapshot (%LOCALAPPDATA%/crease/auction/state.json), never into git:
the pool comes from private tables. web/tests/engine.test.ts reads it when it exists.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auction import plans as plans_mod  # noqa: E402
from app.auction import pool as pool_mod  # noqa: E402


def main() -> None:
    pool = pool_mod.derived_pool()
    plans = plans_mod.make_all(pool)
    teams = [{**t, "plan": plans[t["team"]]} for t in pool_mod.team_state()]
    out = pool_mod.cache_dir() / "state.json"
    out.write_text(json.dumps({"players": pool["players"], "teams": teams, "rules": pool_mod.rules()}),
                   encoding="utf-8")
    print(f"Wrote {len(pool['players'])} players and {len(teams)} teams to {out}")


if __name__ == "__main__":
    main()
