"""W-7: the daily cap fails closed, run reservations, late turns. No database, no model."""
import threading
import time
from types import SimpleNamespace as NS

import pytest

from app import appsettings
from app.llm import spend
from app.llm.base import ModelError, ModelReply, Usage


class FakeConn:
    """Answers the three cap queries: table check, settings, spend today."""

    def __init__(self, table=True, spent=0.0, delay=0.0):
        self.table, self.spent, self.delay = table, spent, delay

    def execute(self, sql, params=None):
        if "to_regclass" in sql:
            return NS(fetchone=lambda: {"ok": self.table}, fetchall=lambda: [])
        if "FROM app_settings" in sql:
            return NS(fetchall=lambda: [])
        if "FROM app_agent_runs" in sql:
            time.sleep(self.delay)  # makes a race likely if the lock were missing
            return NS(fetchone=lambda: {"usd": self.spent})
        raise AssertionError(sql)


@pytest.fixture
def cap(monkeypatch):
    """Daily cap for the test (the settings table is empty in FakeConn)."""
    def set_cap(usd):
        monkeypatch.setitem(appsettings.DEFAULTS, "daily_cap_usd", usd)
    return set_cap


def reply(cost, model="claude-sonnet-5-5"):
    return ModelReply("end", "ok", [], Usage(100, 10), model, None, None, cost)


class FakeChat:
    def __init__(self, costs, gate=None):
        self.costs, self.gate = list(costs), gate

    def step(self):
        if self.gate is not None:
            self.gate.wait(5)
        return reply(self.costs.pop(0))

    def add_tool_results(self, results):
        pass


class FakeProvider:
    name = "fake"

    def __init__(self, chats):
        self.chats = list(chats)

    def chat(self, role, **kw):
        return self.chats.pop(0)

    def structured(self, role, **kw):
        return {"intent": "stats"}, reply(0.001, "claude-haiku-4-5")


def test_defaults_cap_3_and_admin_max_20():
    assert appsettings.DEFAULTS["daily_cap_usd"] == 3.0
    assert appsettings.validate("daily_cap_usd", 20) == 20.0
    with pytest.raises(ValueError):
        appsettings.validate("daily_cap_usd", 20.01)
    assert spend.RESERVE_USD == {"ask": 0.03, "player_plan": 0.15, "game_plan": 0.40, "auction_assistant": 0.80,
                                 "auction_team": 0.40}


def test_no_table_means_refused():
    ledger = spend.Ledger()
    with pytest.raises(spend.CapRefused) as e:
        ledger.start(FakeConn(table=False), "ask", "America/New_York")
    assert e.value.reason == "no_table" and ledger.open_slots() == 0
    assert appsettings.cap_reached(FakeConn(table=False), "America/New_York") is True


def test_cap_counts_spend_today(cap):
    cap(3.0)
    ledger = spend.Ledger()
    with pytest.raises(spend.CapRefused) as e:
        ledger.start(FakeConn(spent=2.90), "game_plan", "America/New_York")  # 2.90 + 0.40 > 3
    assert e.value.reason == "cap"
    assert ledger.start(FakeConn(spent=2.90), "ask", "America/New_York").reserve_usd == 0.03  # 2.93 <= 3


def test_ten_parallel_starts_only_the_allowed_count_start(cap):
    cap(0.50)
    ledger = spend.Ledger()
    started, refused = [], []
    go = threading.Event()

    def start():
        go.wait(5)
        try:
            started.append(ledger.start(FakeConn(delay=0.01), "player_plan", "America/New_York"))
        except spend.CapRefused:
            refused.append(1)

    threads = [threading.Thread(target=start) for _ in range(10)]
    for t in threads:
        t.start()
    go.set()
    for t in threads:
        t.join(10)
    assert len(started) == 3 and len(refused) == 7  # 3 x 0.15 = 0.45 <= 0.50; a 4th would be 0.60
    for s in started:
        s.release()
    assert ledger.open_slots() == 0 and ledger.held() == 0
    assert ledger.start(FakeConn(), "player_plan", "America/New_York")  # money is free again


def test_spend_above_the_reservation_is_held(cap):
    cap(0.60)
    ledger = spend.Ledger()
    slot = ledger.start(FakeConn(), "ask", "America/New_York", writer=lambda *a: None)
    p = slot.wrap(FakeProvider([FakeChat([0.25, 0.25])]))
    chat = p.chat("stats", system=[], tools=[], user="q")
    chat.step()
    chat.step()
    assert slot.spent_usd == pytest.approx(0.50) and ledger.held() == pytest.approx(0.50)
    with pytest.raises(spend.CapRefused):
        ledger.start(FakeConn(), "player_plan", "America/New_York")  # 0.50 held + 0.15 > 0.60
    slot.logged(0.50)  # the caller wrote the cost; the database now has it
    assert ledger.held() == pytest.approx(0.0)
    slot.release()
    assert ledger.open_slots() == 0


def test_late_turn_cost_is_counted_and_written(cap):
    """The request ends at its deadline while the model thread is still in a turn. The slot holds its money
    until that turn ends, then writes the cost that the caller did not log."""
    cap(3.0)
    ledger = spend.Ledger()
    written = []
    slot = ledger.start(FakeConn(), "game_plan", "America/New_York", writer=lambda *a: written.append(a))
    gate = threading.Event()
    chat = slot.wrap(FakeProvider([FakeChat([0.10, 0.30], gate=gate)])).chat("gameplan", system=[], tools=[],
                                                                            user="q")
    gate.set()
    chat.step()  # turn 1: $0.10
    gate.clear()
    thread = threading.Thread(target=chat.step)  # turn 2 is slow
    thread.start()
    time.sleep(0.05)
    slot.logged(0.10)  # the caller logs what it saw at the deadline ...
    slot.release()  # ... and ends the request
    assert ledger.open_slots() == 1 and written == []  # turn 2 is still in flight: the slot stays open
    assert ledger.held() == pytest.approx(0.30)  # reservation 0.40 - logged 0.10
    gate.set()
    thread.join(5)
    assert ledger.open_slots() == 0
    assert len(written) == 1 and written[0][0] == "game_plan" and written[0][3] == pytest.approx(0.30)
    with pytest.raises(ModelError):  # no new turn after the run settled
        chat.step()


def test_crash_before_the_log_writes_the_cost(cap):
    cap(3.0)
    ledger = spend.Ledger()
    written = []
    slot = ledger.start(FakeConn(), "ask", "America/New_York", writer=lambda *a: written.append(a))
    p = slot.wrap(FakeProvider([]))
    p.structured("router", system=[], user="q", schema={})
    slot.release()  # no logged(): the caller failed before its log
    assert written and written[0][3] == pytest.approx(0.001) and written[0][1] == ["claude-haiku-4-5"]


def test_stale_slot_is_dropped(cap, monkeypatch):
    cap(0.50)
    ledger = spend.Ledger()
    ledger.start(FakeConn(), "game_plan", "America/New_York")  # never released (a bug)
    with pytest.raises(spend.CapRefused):
        ledger.start(FakeConn(), "game_plan", "America/New_York")
    monkeypatch.setattr(spend, "STALE_S", -1.0)
    assert ledger.start(FakeConn(), "game_plan", "America/New_York")


def test_wrapped_chat_passes_deadline_to_the_provider_chat(cap):
    cap(3.0)
    inner = FakeChat([0.01])
    chat = spend.Ledger().start(FakeConn(), "ask", "America/New_York").wrap(FakeProvider([inner])).chat("stats")
    chat.deadline = 123.0
    assert inner.deadline == 123.0 and chat.deadline == 123.0


# ---------------------------------------------------------------- W-39: replay mode costs $0, so no cap

@pytest.mark.parametrize("kind", ["ask", "player_plan", "game_plan", "auction_assistant", "auction_team"])
def test_replay_mode_starts_at_the_cap_and_holds_nothing(cap, monkeypatch, kind):
    from app.config import settings

    cap(3.0)
    monkeypatch.setitem(settings(), "LLM_REPLAY", "replay")
    ledger = spend.Ledger()
    slot = ledger.start(FakeConn(spent=3.0), kind, "America/New_York")  # spent = cap
    assert slot.reserve_usd == 0.0 and ledger.held() == 0.0
    slot2 = ledger.start(FakeConn(table=False), kind, "America/New_York")  # no table: still $0 to replay
    assert ledger.open_slots() == 2
    slot.release(), slot2.release()
    assert ledger.open_slots() == 0


@pytest.mark.parametrize("mode", ["off", "record", "bogus"])
def test_off_and_record_mode_at_the_cap_are_refused(cap, monkeypatch, mode):
    from app.config import settings

    cap(3.0)
    monkeypatch.setitem(settings(), "LLM_REPLAY", mode)  # a bad value is not replay: the cap applies
    ledger = spend.Ledger()
    with pytest.raises(spend.CapRefused) as e:
        ledger.start(FakeConn(spent=3.0), "ask", "America/New_York")
    assert e.value.reason == "cap"
    with pytest.raises(spend.CapRefused) as e:
        ledger.start(FakeConn(table=False), "ask", "America/New_York")
    assert e.value.reason == "no_table"
