"""W-44a: stream_events sends a heartbeat line while the work is quiet (no gap longer than HEARTBEAT_S), and when the
client leaves it sets `cancel`, so a CancelProvider starts no new model turn and the spend stops. No model, no
warehouse."""
import threading
import time

import pytest

from app.llm import spend
from app.llm.base import ModelError, ModelReply
from app.routers import gameplan as route

TURN_S, TURN_USD = 0.05, 0.10


class SlowProvider:
    """Every chat step takes TURN_S and costs TURN_USD."""
    name = "SLOW"

    def __init__(self):
        self.steps = 0

    def chat(self, role, **kw):
        owner = self

        class Chat:
            deadline = None

            def step(self):
                time.sleep(TURN_S)
                owner.steps += 1
                return ModelReply("tool_use", "", model="slow", cost_usd=TURN_USD)

            def add_tool_results(self, results):
                pass
        return Chat()

    def structured(self, role, **kw):
        return {}, ModelReply("end", "", model="slow", cost_usd=TURN_USD)


def _slot():
    late = []
    ledger = spend.Ledger()
    slot = spend.RunSlot(ledger, "game_plan", spend.RESERVE_USD["game_plan"], lambda *a: late.append(a), 7)
    ledger._slots.add(slot)
    return slot, ledger, late


def test_a_heartbeat_line_comes_while_the_work_is_quiet(monkeypatch):
    monkeypatch.setattr(route, "HEARTBEAT_S", 0.05)

    def work(emit):
        emit({"stage": "writing"})
        time.sleep(0.4)  # the model "thinks"
        emit({"stage": "done"})

    times, lines = [time.monotonic()], []
    for line in route.stream_events(work):
        times.append(time.monotonic())
        lines.append(line)
    assert '"stage": "wait"' in "".join(lines) and lines[-1].startswith('{"stage": "done"')
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert max(gaps) < 0.05 + 0.1  # never longer than the heartbeat (plus scheduling slack)


def test_the_stream_ends_normally_without_a_cancel():
    cancel = threading.Event()
    assert len(list(route.stream_events(lambda emit: emit({"stage": "x"}), cancel))) == 1
    assert not cancel.is_set()


def test_a_closed_stream_cancels_and_the_spend_stops():
    slot, ledger, late = _slot()
    cancel = threading.Event()
    inner = SlowProvider()
    provider = route.CancelProvider(slot.wrap(inner), cancel)
    seen: dict = {}

    def work(emit):
        chat = provider.chat("gameplan", system=[], tools=[], user="u")
        chat.deadline = 99  # the plan agent sets this on the chat: it must reach the inner chat
        emit({"stage": "writing"})
        try:
            while True:
                chat.step()
        except ModelError as error:
            seen["kind"] = error.kind
        try:
            provider.structured("router", system=[], user="u", schema={})
        except ModelError as error:
            seen["structured"] = error.kind

    g = route.stream_events(work, cancel)
    assert next(g).startswith('{"stage": "writing"')
    time.sleep(3 * TURN_S)
    g.close()  # the client left
    assert cancel.is_set()
    steps_at_cancel = inner.steps
    deadline = time.monotonic() + 2
    while "structured" not in seen and time.monotonic() < deadline:
        time.sleep(0.01)
    assert seen == {"kind": "cancelled", "structured": "cancelled"}
    assert inner.steps <= steps_at_cancel + 1  # at most the turn that was already running
    slot.release()
    assert slot.settled and ledger.open_slots() == 0
    assert slot.spent_usd == pytest.approx(inner.steps * TURN_USD)
    assert late and late[0][-1] == pytest.approx(slot.spent_usd)  # the cost is written although no plan came


def test_client_left_closes_the_log_row_not_counted(monkeypatch):
    calls = []
    monkeypatch.setattr(route, "_finish", lambda *a, **k: calls.append((a, k)))
    route._client_left(41, time.monotonic(), "player_plan_run", "player_plan")
    (args, kw), = calls
    assert args[0] == 41 and args[1] == "failed" and args[2].startswith(route.pipeline.NOT_COUNTED)
    assert kw["record"][0]["status"] == "client_left" and kw["record"][0]["counted"] is False
    assert kw["agent"] == "player_plan"
    route._client_left(None, time.monotonic(), "game_plan_run", "game_plan")  # no row: nothing to close
    assert len(calls) == 1
