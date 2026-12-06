"""W-30: automatic prompt caching in the Anthropic adapter. Fake SDK client (no key, no network)."""
import copy
import json
from types import SimpleNamespace as NS

import pytest

from app.config import settings
from app.llm import anthropic_provider as ap
from app.llm.base import Usage, cost_usd


def _resp(stop, content, usage):
    return NS(stop_reason=stop, content=content, model="claude-sonnet-5-5", stop_details=None, usage=usage)


class FakeAnthropic:
    """Keeps a deep copy of each request, because the chat appends to the same messages list."""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.messages = NS(create=self._create)
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **req):
        self.requests.append(copy.deepcopy(req))
        return self.replies.pop(0)


def _u(inp, out, read, write):
    return NS(input_tokens=inp, output_tokens=out, cache_read_input_tokens=read, cache_creation_input_tokens=write)


def _two_turns():
    return FakeAnthropic([
        _resp("tool_use", [NS(type="tool_use", id="t1", name="run_sql", input={"sql": "SELECT 1"})],
              _u(40, 30, 0, 3000)),
        _resp("end_turn", [NS(type="text", text="Done.")], _u(5, 20, 3060, 50)),
    ])


def _markers(obj) -> int:
    """cache_control markers inside content blocks (system, tools, messages)."""
    if isinstance(obj, dict):
        return ("cache_control" in obj) + sum(_markers(v) for k, v in obj.items() if k != "cache_control")
    if isinstance(obj, list):
        return sum(_markers(x) for x in obj)
    return 0


def _chat_two_turns(fake):
    from app.llm.base import ToolResult

    chat = ap.AnthropicProvider(client=fake).chat("stats", system=["rules", "schema card"], tools=[], user="q")
    first = chat.step()
    chat.add_tool_results([ToolResult("t1", "run_sql", {"rows": [[1]]})])
    second = chat.step()
    return first, second


def test_chat_turns_send_automatic_cache_and_keep_the_system_marker(monkeypatch):
    monkeypatch.delitem(settings(), "ANTHROPIC_AUTO_CACHE", raising=False)
    fake = _two_turns()
    _chat_two_turns(fake)
    for req in fake.requests:
        assert req["cache_control"] == {"type": "ephemeral"}  # automatic: the API moves it to the last block
        assert req["system"][-1]["cache_control"] == {"type": "ephemeral"}  # explicit read point for the prefix
        assert "cache_control" not in req["system"][0]
        # 1 explicit marker + 1 automatic = 2 of the 4 breakpoint slots
        assert _markers(req["system"]) + _markers(req["messages"]) == 1


def test_turn_two_starts_with_turn_one_unchanged():
    """A prefix match: the earlier request must be an exact prefix of the next one (no rewrite of history)."""
    fake = _two_turns()
    _chat_two_turns(fake)
    a, b = fake.requests
    for key in ("model", "system", "tools", "thinking", "output_config", "cache_control"):
        assert json.dumps(a.get(key), default=str) == json.dumps(b.get(key), default=str)
    assert len(b["messages"]) == len(a["messages"]) + 2
    assert json.dumps(b["messages"][:len(a["messages"])], default=str) == json.dumps(a["messages"], default=str)


def test_turn_two_cost_uses_the_cache_read_price():
    first, second = _chat_two_turns(_two_turns())
    assert second.usage.cache_read_tokens == 3060 and first.usage.cache_write_tokens == 3000
    # Sonnet 5.5: input $2, output $10, cache read $0.10, cache write 1.25 x input (per MTok)
    assert second.cost_usd == pytest.approx((5 * 2 + 20 * 10 + 3060 * 0.10 + 50 * 2.5) / 1e6)
    uncached = cost_usd("claude-sonnet-5-5", Usage(5 + 3060 + 50, 20))
    assert second.cost_usd < 0.2 * uncached


def test_structured_call_has_no_automatic_cache():
    fake = FakeAnthropic([_resp("end_turn", [NS(type="text", text='{"mode": "stats"}')], _u(10, 5, 0, 0))])
    ap.AnthropicProvider(client=fake).structured("router", system=["route"], user="q",
                                                 schema={"type": "object", "properties": {}, "required": [],
                                                         "additionalProperties": False})
    req = fake.requests[0]
    assert "cache_control" not in req  # one turn: the one-off question is never read again
    assert req["system"][-1]["cache_control"] == {"type": "ephemeral"}


def test_setting_turns_automatic_cache_off(monkeypatch):
    monkeypatch.setitem(settings(), "ANTHROPIC_AUTO_CACHE", "off")
    fake = _two_turns()
    _chat_two_turns(fake)
    assert all("cache_control" not in r for r in fake.requests)
    assert all(r["system"][-1]["cache_control"] == {"type": "ephemeral"} for r in fake.requests)


def test_replay_keys_do_not_change_with_caching(monkeypatch):
    """Recorded model files (W-6) are keyed on role, system, tools and user only: caching changes no key."""
    from app.llm import replay

    k1 = replay.chat_key("stats", ["rules"], [], "q")
    monkeypatch.setitem(settings(), "ANTHROPIC_AUTO_CACHE", "off")
    assert replay.chat_key("stats", ["rules"], [], "q") == k1
