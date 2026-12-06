"""W-31: Haiku-first ladder helper. Fake providers (no key, no network)."""
from dataclasses import dataclass, field
from types import SimpleNamespace as NS

import pytest

from app.config import settings
from app.llm import anthropic_provider as ap
from app.llm import ladder
from app.llm.base import ModelError, ModelReply, Usage
from app.llm.loop import LoopResult


@dataclass
class Answer:  # the fields of stats_agent.AgentAnswer that the ladder reads
    status: str
    cost_usd: float = 0.0
    usage: Usage = field(default_factory=Usage)
    models: list = field(default_factory=list)


class Provider:
    name = "ANTHROPIC"

    def __init__(self):
        self.roles = []

    def role(self, role):
        return ap.AnthropicProvider(client=object()).role(role)

    def chat(self, role, **kw):
        self.roles.append(role)
        return NS(role=role)

    def structured(self, role, **kw):
        self.roles.append(role)
        return {}, ModelReply("end")


def agent(statuses):
    """A fake stats agent: it asks the provider for the 'stats' chat, like stats_agent.answer does."""
    def fn(p):
        role = p.chat("stats", system=[], tools=[], user="q").role
        s = statuses[role]
        if isinstance(s, Exception):
            raise s
        model = "claude-haiku-5-5" if role == "stats_haiku" else "claude-sonnet-5-5"
        return Answer(s, 0.002 if role == "stats_haiku" else 0.015, Usage(100, 10), [model])
    return fn


def test_flag_is_off_by_default(monkeypatch):
    monkeypatch.delitem(settings(), "ASK_LADDER", raising=False)
    assert not ladder.enabled(Provider())
    monkeypatch.setitem(settings(), "ASK_LADDER", "on")
    assert ladder.enabled(Provider())


def test_gemini_has_no_ladder(monkeypatch):
    from app.llm.gemini_provider import GeminiProvider

    monkeypatch.setitem(settings(), "ASK_LADDER", "on")
    assert not ladder.enabled(GeminiProvider(client=object()))


def test_stats_haiku_role_is_haiku_55():
    cfg = ap.AnthropicProvider(client=object()).role("stats_haiku")
    assert (cfg.model, cfg.effort) == ("claude-haiku-5-5", "medium")


def test_checked_haiku_answer_is_kept():
    p = Provider()
    lr = ladder.run(agent({"stats_haiku": "answered", "stats": "answered"}), p)
    assert lr.role == "stats_haiku" and not lr.escalated and p.roles == ["stats_haiku"]
    assert lr.result.status == "answered" and lr.cost_usd == pytest.approx(0.002)
    lr = ladder.run(agent({"stats_haiku": "no_rows", "stats": "answered"}), Provider())
    assert lr.role == "stats_haiku"  # a checked "no rows" answer is also kept


@pytest.mark.parametrize("status", ["failed", "unchecked", "refused", "clarify"])
def test_unchecked_or_refused_haiku_answer_goes_to_sonnet(status):
    p = Provider()
    lr = ladder.run(agent({"stats_haiku": status, "stats": "answered"}), p)
    assert lr.role == "stats" and lr.escalated and p.roles == ["stats_haiku", "stats"]
    assert [a.role for a in lr.attempts] == ["stats_haiku", "stats"]
    assert lr.cost_usd == pytest.approx(0.017)  # both attempts are counted


def test_last_rung_is_taken_even_if_not_accepted():
    lr = ladder.run(agent({"stats_haiku": "refused", "stats": "refused"}), Provider())
    assert lr.role == "stats" and lr.result.status == "refused"


def test_haiku_model_error_goes_to_sonnet_and_keeps_its_cost():
    error = ModelError("server", kind="server")
    error.spent = LoopResult("other", "", turns=1, usage=Usage(500, 20), cost_usd=0.0006, models=["claude-haiku-5-5"])
    lr = ladder.run(agent({"stats_haiku": error, "stats": "answered"}), Provider())
    assert lr.role == "stats" and lr.attempts[0].status == "error server"
    assert lr.attempts[0].cost_usd == pytest.approx(0.0006) and lr.cost_usd == pytest.approx(0.0156)


def test_error_on_the_last_rung_is_raised_with_the_attempts():
    with pytest.raises(ModelError) as e:
        ladder.run(agent({"stats_haiku": "failed", "stats": ModelError("busy", kind="rate_limit")}), Provider())
    assert [a.role for a in e.value.ladder] == ["stats_haiku", "stats"]


def test_role_swap_passes_other_roles_and_works_with_slots_and_replay(monkeypatch, tmp_path):
    from app.llm import replay, spend

    p = Provider()
    swapped = ladder.RoleSwap(p, "stats", "stats_haiku")
    swapped.structured("router", system=[], user="q", schema={})
    swapped.chat("stats", system=[], tools=[], user="q")
    assert p.roles == ["router", "stats_haiku"] and swapped.role("stats").model == "claude-haiku-5-5"
    # the replay key uses the swapped role, so a Haiku recording never answers a Sonnet run
    assert replay.chat_key("stats_haiku", [], [], "q") != replay.chat_key("stats", [], [], "q")
    # a spend slot under the swap still counts the turn
    slot = spend.RunSlot(spend.Ledger(), "ask", 0.03, writer=lambda *a: None)

    class OneTurn:
        def chat(self, role, **kw):
            return NS(step=lambda: ModelReply("end", "", [], Usage(10, 1), "claude-haiku-5-5", cost_usd=0.001),
                      add_tool_results=lambda r: None)

    ladder.RoleSwap(slot.wrap(OneTurn()), "stats", "stats_haiku").chat("stats", system=[], tools=[],
                                                                      user="q").step()
    assert slot.spent_usd == pytest.approx(0.001) and slot.turns == 1
