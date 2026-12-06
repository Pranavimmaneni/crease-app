"""W-39 replay drift (X found it, L checked it): the tool results of an agent run must be the same bytes on every run,
so a recording replays. (1) query ids count per ToolContext, so 2 agents in parallel threads both get 1, 2, 3 and the
order of the threads does not matter. (2) run_sql gives the model no time (elapsed_ms is only in ctx.queries).
The same 2-agent request runs 2 times in this process and once in a new process (other hash seed): the SHA-256 of the
tool results (with the query ids) is equal. Scripted fake model: no model call."""
import hashlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from app.tools.base import ToolContext
from tests.warehouse_fixture import needs_warehouse

pytestmark = needs_warehouse
API = Path(__file__).resolve().parents[1]

RUN = r"""
import hashlib, json, threading
from app.agents import stats_agent
from app.tools.base import ToolContext
from tests.test_stats_agent import Q_KOHLI, FakeProvider, kohli_script
from tests.warehouse_fixture import warehouse

def two_agents():
    wh = warehouse()
    ctxs = [ToolContext(warehouse=wh, pages=wh) for _ in range(2)]
    texts = ["Virat Kohli scored 973 runs off 640 balls in IPL 2016.", "Kohli made 973 runs in IPL 2016 off 640 balls."]
    threads = [threading.Thread(target=stats_agent.answer, args=(Q_KOHLI, FakeProvider(kohli_script(t))),
                                kwargs={"ctx": c}) for t, c in zip(texts, ctxs)]
    for t in threads: t.start()
    for t in threads: t.join()
    return [[(c.name, c.output) for c in ctx.calls] for ctx in ctxs]

def sha(x):
    return hashlib.sha256(json.dumps(x, default=str, sort_keys=True).encode()).hexdigest()
"""


def _namespace() -> dict:
    ns: dict = {}
    exec(RUN, ns)  # noqa: S102 - our own test code
    return ns


def test_query_ids_count_per_context_in_parallel_threads():
    got: dict[int, list[int]] = {}

    def take(i):
        ctx = ToolContext.__new__(ToolContext)
        ToolContext.__init__(ctx, warehouse=None, pages=None, allowed=frozenset())
        got[i] = [ctx.new_query_id() for _ in range(3)]
    threads = [threading.Thread(target=take, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == {0: [1, 2, 3], 1: [1, 2, 3]}


def test_the_same_two_agent_request_gives_the_same_tool_results():
    ns = _namespace()
    first, second = ns["two_agents"](), ns["two_agents"]()
    for calls in first:
        run_sql = [out for name, out in calls if name == "run_sql"]
        assert run_sql and all("elapsed_ms" not in out for out in run_sql)
        assert [out["query_id"] for name, out in calls if "query_id" in out] == [1, 2]  # run_sql, then get_balls
    assert ns["sha"](first) == ns["sha"](second)

    script = RUN + "\nprint(sha(two_agents()))\n"
    env = {**os.environ, "PYTHONHASHSEED": "7"}
    out = subprocess.run([sys.executable, "-c", script], cwd=API, env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == hashlib.sha256(
        json.dumps(first, default=str, sort_keys=True).encode()).hexdigest()
