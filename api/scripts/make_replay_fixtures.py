"""Load-test recordings for the game plan (plan v3 W-37). $0: a FAKE model writes them, no real model is called.

    api/.venv/Scripts/python.exe api/scripts/make_replay_fixtures.py [--n 15]

It builds the game plan inputs exactly as POST /api/gameplan does (local database URLs, the warehouse snapshot), and
records the plan turn of a fake model (a plan made from the rules plan, so every item passes the check) into
%LOCALAPPDATA%\\crease\\replay_load. Only `local_env.py serve --replay --load` reads that folder, never the demo
recordings in %LOCALAPPDATA%\\crease\\replay. The requests are in LOAD_REQUESTS below; load_test.py sends the same ones.
"""
import argparse
import datetime
import os
import sys
from pathlib import Path

API = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API))
sys.path.insert(0, str(API / "scripts"))
os.chdir(API)

import local_env  # noqa: E402

os.environ.update(local_env.LOCAL)  # local database, no model, no key
LOAD_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "crease" / "replay_load"
os.environ["LLM_REPLAY_DIR"] = str(LOAD_DIR)

OPPONENT, VENUE = "Chennai Super Kings", "Wankhede Stadium"


def load_requests(n: int) -> list[dict]:
    """n different plans (one date each): different inputs, so no run-cache hit and no shared recording."""
    first = datetime.date(2026, 4, 1)
    return [{"opponent": OPPONENT, "venue": VENUE, "date": (first + datetime.timedelta(days=i)).isoformat()}
            for i in range(n)]


def plan_from_rules(inputs: dict) -> dict:
    """A plan submission made from the rules plan: every item cites its own rules cells, so the check accepts it."""
    from app.gameplan import rules_plan as rp

    items = []
    for it in rp.build_rules_plan(inputs)["items"]:
        d = {"type": it["type"], "text": it["text"], "evidence_ids": [e["cell_id"] for e in it["evidence"]]}
        d.update({k: it[k] for k in ("player_id", "phase", "call") if it.get(k) is not None})
        if it.get("kinds"):
            d["kinds"] = it["kinds"]
        items.append(d)
    return {"summary": {"text": "Load-test plan made from the rules plan.", "evidence_ids": ["venue:toss"]},
            "items": items}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=15)
    n = ap.parse_args().n

    import psycopg

    from app import appsettings
    from app.data.warehouse import ask_warehouse
    from app.gameplan import context
    from app.gameplan.agent import make_plan
    from app.gameplan.inputs import get_gameplan_inputs
    from app.llm.replay import ReplayProvider
    from app.routers.gameplan import MODEL_DEADLINE_S, _resolve
    from tests.test_stats_agent import FakeProvider

    with psycopg.connect(os.environ["DATABASE_URL_APP"]) as conn:
        if appsettings.get(conn, "agent_gameplan_analyst"):
            sys.exit("agent_gameplan_analyst is on in the local database: the route would use analyst prompts. "
                     "Turn it off for the load test. Nothing written.")
    LOAD_DIR.mkdir(parents=True, exist_ok=True)
    opp_id, opp_name = _resolve(OPPONENT, "team")
    venue_id, venue_name = _resolve(VENUE, "venue")
    frame = context.frame(ask_warehouse(), opp_id, None)
    announced = context.squad_ids(opp_name) if frame["opponent_international"] else None
    labels = {"opponent": opp_name, "venue": venue_name, "own_team": None, "competition": frame["competition"]}
    ok = 0
    for req in load_requests(n):
        inputs = get_gameplan_inputs(opp_id, venue_id, req["date"], own_team_id=None, announced=announced)
        fake = FakeProvider([[("submit_plan", plan_from_rules(inputs))]])
        r = make_plan(opp_id, venue_id, req["date"], ReplayProvider("record", inner=fake), own_team_id=None,
                      inputs=inputs, deadline_s=MODEL_DEADLINE_S, labels=labels)
        ok += r.status == "ok"
        print(f"{req['date']}: {r.status}")
    print(f"{ok} of {n} recordings with a checked plan in {LOAD_DIR}")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
