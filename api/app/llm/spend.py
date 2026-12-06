"""Daily spend cap with run reservations (plan v3, W-7).

Before a model run starts, the run takes a slot. The slot reserves money (RESERVE_USD, from measured costs).
A run starts only if

    spend today (app_agent_runs) + money held by open slots + this reservation <= daily cap.

The check is under one lock, so parallel starts cannot pass the cap together (1 uvicorn worker, so one
process holds all slots). The cap fails closed: with no app_agent_runs table, no run starts.

How to use it (the caller owns the slot):

    slot = spend.start_run(conn, "game_plan", tz)      # raises CapRefused
    provider = slot.wrap(LazyProvider())              # every model turn of the run is counted
    try:
        ... run the model, write its cost to app_agent_runs ...
        slot.logged(cost_written)                      # after the row is committed
    finally:
        slot.release()

The slot holds its money until the request is done (release) AND no model turn is in flight. A model thread
can be cut at a deadline while its last turn still runs: that "late" turn is counted when it ends. When the slot
settles, a cost that the caller did not log (late turns, or a crash before the log) is written to
app_agent_runs as one row with stop_reason 'late_turns'. After the slot settles, a new turn is refused.
The slot also takes the request's "runs at once" ticket (app/limits.py) and frees it when it settles.

Replay mode (LLM_REPLAY=replay, W-39): every model turn comes from a recording and costs $0, and get_provider()
gives only the replay provider (no real model). So start() gives a slot with reserve 0 and checks neither the cap
nor the table: the $0 demo fallback works also when the live spend is near the cap. Record and off modes are
unchanged.

Spend alert (plan v3 W-60): when spend today + held money reaches ALERT_SHARE (50%) of the cap, the app writes one
WARNING log line a day, and spend_status() gives the admin page its banner flag.
"""
from __future__ import annotations

import logging
import threading
import time

from app.llm.base import ModelError, Usage

log = logging.getLogger("crease.llm.spend")

# Money held while a run is open, in USD (plan v3 W-7). Unknown kinds hold the largest amount.
RESERVE_USD = {
    "ask": 0.03,
    "player_plan": 0.15,
    "game_plan": 0.40,  # team game plan
    "auction_assistant": 0.80,
    "auction_team": 0.40,  # one AI franchise plan (admin)
}
DEFAULT_RESERVE_USD = max(RESERVE_USD.values())
STALE_S = 900.0  # a slot that is open for longer is dropped (with a warning), so a lost release cannot block all runs
ALERT_SHARE = 0.5  # plan v3 W-60


class CapRefused(Exception):
    """No run may start. reason: 'no_table' (cap fails closed) or 'cap' (the money is used or held)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def write_late_row(kind: str, models: list[str], usage: Usage, usd: float) -> None:
    """Default writer for unlogged cost: one app_agent_runs row on its own pooled connection."""
    from app.db import connection

    with connection(timeout=10) as conn:
        conn.execute(
            """
            INSERT INTO app_agent_runs (agent, model, input_tokens, output_tokens, cache_read_tokens, cost_usd,
                                        stop_reason)
            VALUES (%(agent)s, %(model)s, %(inp)s, %(out)s, %(cache)s, %(cost)s, 'late_turns')
            """,
            {"agent": f"{kind}:late", "model": ", ".join(models) or "unknown", "inp": usage.input_tokens,
             "out": usage.output_tokens, "cache": usage.cache_read_tokens, "cost": round(usd, 5)},
        )


class RunSlot:
    def __init__(self, ledger: "Ledger", kind: str, reserve_usd: float, writer, user_id: int | None = None):
        self.ledger, self.kind, self.reserve_usd, self.user_id = ledger, kind, reserve_usd, user_id
        self._writer = writer
        self._lock = threading.Lock()
        self.started = time.monotonic()
        self.spent_usd = 0.0  # every counted model turn of this run
        self.logged_usd = 0.0  # the part the caller wrote to app_agent_runs
        self.usage = Usage()
        self.models: list[str] = []
        self.active = 0  # model turns in flight
        self.turns = 0
        self.released = False
        self.settled = False
        self.ticket = None  # app/limits.Ticket of the request that started the run

    # ---- money
    def held(self) -> float:
        """Money this open slot keeps from the cap: the larger of the reservation and the spend, minus what the
        cap already sees in app_agent_runs."""
        with self._lock:
            return max(0.0, max(self.reserve_usd, self.spent_usd) - self.logged_usd)

    def logged(self, usd: float) -> None:
        """The caller committed this much of the run's cost to app_agent_runs (call it after the commit)."""
        with self._lock:
            self.logged_usd += max(0.0, float(usd or 0.0))

    # ---- model turns
    def wrap(self, provider) -> "SlotProvider":
        return SlotProvider(self, provider)

    def _begin(self) -> None:
        with self._lock:
            if self.settled:
                raise ModelError("the run has ended: no new model turn", kind="timeout")
            self.active += 1

    def _end(self, reply) -> None:
        with self._lock:
            self.active -= 1
            if reply is not None:
                self.turns += 1
                self.spent_usd += reply.cost_usd
                self.usage.add(reply.usage)
                if reply.model and reply.model not in self.models:
                    self.models.append(reply.model)
            ready = self.released and self.active == 0 and not self.settled
            if ready:
                self.settled = True
        if ready:
            self._settle()

    # ---- end of the run
    def release(self) -> None:
        """The request is done. The slot settles now, or when its last model turn ends."""
        with self._lock:
            if self.released:
                return
            self.released = True
            ready = self.active == 0 and not self.settled
            if ready:
                self.settled = True
        if ready:
            self._settle()

    def _settle(self) -> None:
        late = self.spent_usd - self.logged_usd
        try:
            if late > 1e-6:
                log.warning("run %s: %.5f USD not logged by the caller (late turns): written now", self.kind, late)
                self._writer(self.kind, list(self.models), self.usage, late)
                with self._lock:
                    self.logged_usd += late
        except Exception:  # noqa: BLE001 - never break the request; the log has the reason
            log.exception("run %s: could not write the late cost %.5f USD", self.kind, late)
        finally:
            self.ledger._remove(self)
            if self.ticket is not None:
                self.ticket.release()


class SlotProvider:
    """A provider whose every turn is counted in the slot."""

    def __init__(self, slot: RunSlot, inner):
        self.slot, self._inner = slot, inner

    def __getattr__(self, attr):
        return getattr(self._inner, attr)

    def chat(self, role: str, **kw):
        return SlotChat(self.slot, self._inner.chat(role, **kw))

    def structured(self, role: str, **kw):
        self.slot._begin()
        reply = None
        try:
            data, reply = self._inner.structured(role, **kw)
            return data, reply
        finally:
            self.slot._end(reply)


class SlotChat:
    def __init__(self, slot: RunSlot, inner):
        self.slot, self._inner = slot, inner

    def __getattr__(self, attr):
        return getattr(self._inner, attr)

    def __setattr__(self, name, value):
        if name in ("slot", "_inner"):
            object.__setattr__(self, name, value)
        else:  # deadline, allow_restart ... go to the provider chat
            setattr(self._inner, name, value)

    def step(self):
        self.slot._begin()
        reply = None
        try:
            reply = self._inner.step()
            return reply
        finally:
            self.slot._end(reply)

    def add_tool_results(self, results) -> None:
        self._inner.add_tool_results(results)


class Ledger:
    def __init__(self):
        self._lock = threading.Lock()
        self._slots: set[RunSlot] = set()

    def held(self) -> float:
        with self._lock:
            slots = list(self._slots)
        return sum(s.held() for s in slots)

    def open_slots(self, kind: str | None = None) -> int:
        with self._lock:
            return sum(1 for s in self._slots if kind is None or s.kind == kind)

    def _remove(self, slot: RunSlot) -> None:
        with self._lock:
            self._slots.discard(slot)

    def _drop_stale(self) -> None:
        now = time.monotonic()
        for s in [s for s in self._slots if now - s.started > STALE_S]:
            log.warning("run %s: slot open for %.0f s; dropped", s.kind, now - s.started)
            self._slots.discard(s)
            if s.ticket is not None:
                s.ticket.release()

    def start(self, conn, kind: str, tz: str, *, user_id: int | None = None, writer=None) -> RunSlot:
        """Take a slot for one model run, or raise CapRefused. Replay mode: reserve 0, no cap check."""
        from app import appsettings

        replaying = _replaying()
        reserve = 0.0 if replaying else RESERVE_USD.get(kind, DEFAULT_RESERVE_USD)
        with self._lock:
            self._drop_stale()
            if not replaying:
                if not appsettings.table_exists(conn, "app_agent_runs"):
                    raise CapRefused("no_table")
                cap = float(appsettings.get(conn, "daily_cap_usd"))
                spent = appsettings.spend_today(conn, tz)
                held = sum(s.held() for s in self._slots)
                check_alert(spent + held, cap, tz)
                if spent + held + reserve > cap + 1e-9:
                    raise CapRefused("cap")
            slot = RunSlot(self, kind, reserve, writer or write_late_row, user_id)
            from app.limits import current_ticket

            ticket = current_ticket()
            if ticket is not None:  # the run keeps the request's "at once" ticket until its model thread ends
                ticket.hand_to_run()
                slot.ticket = ticket
            self._slots.add(slot)
            return slot


def _replaying() -> bool:
    """LLM_REPLAY=replay. A bad value is not replay (the cap then applies: fail closed)."""
    from app.llm.replay import replay_mode

    try:
        return replay_mode() == "replay"
    except ModelError:
        return False


LEDGER = Ledger()
_alerted: set[str] = set()  # days (in the quota time zone) with an alert already logged
_alert_lock = threading.Lock()


def _today(tz: str) -> str:
    import datetime
    from zoneinfo import ZoneInfo

    try:
        return datetime.datetime.now(ZoneInfo(tz)).date().isoformat()
    except Exception:  # noqa: BLE001 - an unknown time zone name
        return datetime.date.today().isoformat()


def check_alert(used_usd: float, cap_usd: float, tz: str) -> bool:
    """True at or above ALERT_SHARE of the cap. Logs one WARNING line a day."""
    alert = cap_usd <= 0 or used_usd >= ALERT_SHARE * cap_usd
    if alert:
        day = _today(tz)
        with _alert_lock:
            first = day not in _alerted
            _alerted.add(day)
        if first:
            log.warning("SPEND ALERT: %.2f USD of the %.2f USD daily cap is spent or held (%.0f%%)", used_usd,
                        cap_usd, 100 * used_usd / cap_usd if cap_usd else 100)
    return alert


def spend_status(conn, tz: str) -> dict:
    """For the admin page (banner) and the health view. No table: the cap fails closed, so the banner shows."""
    from app import appsettings

    cap = float(appsettings.get(conn, "daily_cap_usd"))
    if not appsettings.table_exists(conn, "app_agent_runs"):
        return {"spent_usd": 0.0, "held_usd": held_usd(), "cap_usd": cap, "share": 1.0, "alert": True,
                "reason": "no_table"}
    spent, held = appsettings.spend_today(conn, tz), held_usd()
    used = spent + held
    return {"spent_usd": round(spent, 4), "held_usd": round(held, 4), "cap_usd": cap,
            "share": round(used / cap, 4) if cap else 1.0, "alert": check_alert(used, cap, tz), "reason": None}


def start_run(conn, kind: str, tz: str, *, user_id: int | None = None, writer=None) -> RunSlot:
    return LEDGER.start(conn, kind, tz, user_id=user_id, writer=writer)


def held_usd() -> float:
    return LEDGER.held()
