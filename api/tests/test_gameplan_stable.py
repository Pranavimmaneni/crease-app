"""L's Lines for A item 4: the same plan request gives the same prompt bytes in every process, so a replay recording
(W-37 load test, W-39 demo plans) is always found. Two processes with other hash seeds build the team plan prompt and
the player plan payload; the SHA-256 of each must be equal. No model."""
import os
import subprocess
import sys
from pathlib import Path

from tests.warehouse_fixture import needs_warehouse

pytestmark = needs_warehouse

API = Path(__file__).resolve().parents[1]
SCRIPT = r"""
import hashlib, json
from app.gameplan import inputs as gi, player_plan as pp
from app.gameplan.agent import model_payload
from app.gameplan.player_writer import model_payload as player_payload

def sha(o):
    return hashlib.sha256(json.dumps(o, default=str, separators=(",", ":")).encode()).hexdigest()

x = gi.get_gameplan_inputs(22, 70, "2026-04-01")
team = sha(model_payload(x, {"opponent": "Chennai Super Kings", "venue": "Wankhede Stadium"}))
pack = pp.build_player_pack(1566, 168, 77, "2026-12-22", squad={"status": "missing", "rows": [], "note": "test"})
player = sha(player_payload(pack, [], "T20I"))
print(team, player)
"""


def _run(seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": seed}
    out = subprocess.run([sys.executable, "-c", SCRIPT], cwd=API, env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    return out.stdout.strip().splitlines()[-1]


def test_the_plan_prompts_are_the_same_in_every_process():
    a, b = _run("1"), _run("2")
    assert a == b
