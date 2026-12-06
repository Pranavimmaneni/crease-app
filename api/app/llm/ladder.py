"""Haiku-first ladder for Ask (plan v3 D7, W-31). Flag ASK_LADDER, default off.

The stats agent first runs on a cheap model (role "stats_haiku" = Claude Haiku 5.5). The answer is accepted only
when the code checks passed (status "answered" or "no_rows"). Otherwise (refused, clarify, failed, unchecked, or a
model error) the same question runs again on the normal "stats" role (Sonnet 5.5). The last rung is always taken.
D7: the flag goes on after 9 Dec only if the ladder's 20-dev gate score equals Sonnet's.

How to use it (A applies this in app/ask/agent_step.py):

    if ladder.enabled(provider):
        lr = ladder.run(lambda p: stats_agent.answer(question, p), provider, accept=ladder.stats_accept)
        a = lr.result                     # the AgentAnswer of the last attempt
        for t in lr.attempts: ...         # one app_agent_runs row per attempt (each attempt cost money)
    else:
        a = stats_agent.answer(question, provider)

Every attempt gets a fresh call of `fn`, so a new ToolContext. The wrapped provider only changes the role name,
so spend slots (spend.SlotProvider) and record/replay (replay.ReplayProvider) still see every turn.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from app.config import settings
from app.llm.base import ModelError, Usage

RUNGS = ("stats_haiku", "stats")
ACCEPT_STATUSES = ("answered", "no_rows")


def enabled(provider=None) -> bool:
    """ASK_LADDER=on, and the provider knows every rung (Gemini does not have stats_haiku)."""
    if (settings().get("ASK_LADDER") or "off").strip().lower() not in ("on", "1", "true", "yes"):
        return False
    return provider is None or all(supports(provider, r) for r in RUNGS)


def supports(provider, role: str) -> bool:
    try:
        provider.role(role)
        return True
    except (KeyError, AttributeError):
        return False


class RoleSwap:
    """A provider that sends the role `frm` to the role `to`. All else goes to the inner provider unchanged."""

    def __init__(self, inner, frm: str, to: str):
        self._inner, self._frm, self._to = inner, frm, to

    def __getattr__(self, attr):
        return getattr(self._inner, attr)

    def _map(self, role: str) -> str:
        return self._to if role == self._frm else role

    def role(self, role: str):
        return self._inner.role(self._map(role))

    def chat(self, role: str, **kw):
        return self._inner.chat(self._map(role), **kw)

    def structured(self, role: str, **kw):
        return self._inner.structured(self._map(role), **kw)


@dataclass
class Attempt:
    role: str  # the rung: 'stats_haiku' or 'stats'
    status: str  # the answer status, or 'error <kind>'
    cost_usd: float = 0.0
    usage: Usage = field(default_factory=Usage)
    models: list[str] = field(default_factory=list)
    result: object = None  # the AgentAnswer (None after a model error)
    error: ModelError | None = None


@dataclass
class LadderResult:
    result: object  # the AgentAnswer of the accepted (or last) attempt
    role: str  # the rung that gave it
    attempts: list[Attempt]

    @property
    def escalated(self) -> bool:
        return len(self.attempts) > 1

    @property
    def cost_usd(self) -> float:
        return sum(a.cost_usd for a in self.attempts)


def stats_accept(answer) -> bool:
    return getattr(answer, "status", None) in ACCEPT_STATUSES


def _spent(error: ModelError) -> tuple[float, Usage, list[str]]:
    s = getattr(error, "spent", None)  # LoopResult of the turns before the error (app/llm/loop.py)
    if s is None:
        return 0.0, Usage(), []
    return s.cost_usd, s.usage, list(s.models)


def run(fn: Callable, provider, *, accept: Callable = stats_accept, rungs: tuple[str, ...] = RUNGS,
        base_role: str = "stats") -> LadderResult:
    """Run `fn(provider)` on each rung until `accept(result)` is True. The last rung's result is always taken.
    A model error on the last rung is raised (with .ladder = the attempts before it)."""
    attempts: list[Attempt] = []
    for i, role in enumerate(rungs):
        last = i == len(rungs) - 1
        p = provider if role == base_role else RoleSwap(provider, base_role, role)
        try:
            r = fn(p)
        except ModelError as error:
            cost, usage, models = _spent(error)
            attempts.append(Attempt(role, f"error {error.kind}", cost, usage, models, None, error))
            if last:
                error.ladder = attempts
                raise
            continue
        attempts.append(Attempt(role, str(getattr(r, "status", "")), float(getattr(r, "cost_usd", 0.0) or 0.0),
                                getattr(r, "usage", None) or Usage(), list(getattr(r, "models", []) or []), r))
        if last or accept(r):
            return LadderResult(r, role, attempts)
    raise RuntimeError("the ladder has no rungs")  # pragma: no cover
