"""W-6: record and replay of model turns. Fake SDK clients only: no key, no network, no model call."""
from types import SimpleNamespace as NS

import pytest

import app.llm as llm
from app.config import settings
from app.llm import anthropic_provider as ap
from app.llm import replay
from app.llm.base import ModelError, ToolResult

SCHEMA = {"type": "object", "properties": {"intent": {"type": "string"}}, "required": ["intent"],
          "additionalProperties": False}


def _resp(stop, content, model="claude-sonnet-5-5"):
    return NS(stop_reason=stop, content=content, model=model, stop_details=None,
              usage=NS(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class FakeAnthropic:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.messages = NS(create=self._create)
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **req):
        self.requests.append(req)
        return self.replies.pop(0)


@pytest.fixture
def rdir(tmp_path, monkeypatch):
    monkeypatch.setitem(settings(), "LLM_REPLAY_DIR", str(tmp_path))
    monkeypatch.delitem(settings(), "REPLAY_DELAY_S", raising=False)
    llm.get_provider.cache_clear()
    yield tmp_path
    llm.get_provider.cache_clear()


def _record_one_chat():
    fake = FakeAnthropic([
        _resp("tool_use", [NS(type="tool_use", id="t1", name="run_sql", input={"sql": "SELECT 1", "purpose": "p"})]),
        _resp("end_turn", [NS(type="text", text="Kohli made 8,000 runs.")]),
    ])
    p = replay.ReplayProvider("record", ap.AnthropicProvider(client=fake))
    chat = p.chat("stats", system=["rules"], tools=[], user="Kohli runs?")
    first = chat.step()
    chat.add_tool_results([ToolResult("t1", "run_sql", {"rows": [[8000]]})])
    second = chat.step()
    return fake, first, second


def test_replay_gives_the_recorded_turns_and_calls_no_model(rdir, monkeypatch):
    fake, first, second = _record_one_chat()
    assert len(fake.requests) == 2 and first.cost_usd > 0
    assert len(list(rdir.glob("chat-*.json"))) == 1

    p = replay.ReplayProvider("replay", roles=ap.AnthropicProvider(client=object()))
    chat = p.chat("stats", system=["rules"], tools=[], user="Kohli runs?")
    r1 = chat.step()
    assert r1.stop == "tool_use" and [(c.id, c.name, c.input) for c in r1.tool_calls] == \
        [(c.id, c.name, c.input) for c in first.tool_calls]
    chat.add_tool_results([ToolResult("t1", "run_sql", {"rows": [[8000]]})])
    r2 = chat.step()
    assert (r2.stop, r2.text, r2.model) == (second.stop, second.text, second.model)
    assert r2.usage.input_tokens == second.usage.input_tokens
    assert r1.cost_usd == 0.0 and r2.cost_usd == 0.0 and r2.request_id == "replay"
    assert len(fake.requests) == 2  # no new model call
    with pytest.raises(ModelError) as e:  # a turn that was never recorded
        chat.step()
    assert e.value.kind == "replay_missing"


def test_recording_keeps_no_tool_results(rdir):
    _record_one_chat()
    text = next(rdir.glob("chat-*.json")).read_text(encoding="utf-8")
    assert "8000" not in text and "Kohli made 8,000 runs." in text


def test_missing_recording_fails_and_never_calls_a_model(rdir, monkeypatch):
    import anthropic

    def no_client(*a, **k):
        raise AssertionError("a real client was made in replay mode")

    monkeypatch.setattr(anthropic, "Anthropic", no_client)
    monkeypatch.setitem(settings(), "LLM_REPLAY", "replay")
    monkeypatch.setitem(settings(), "MODEL_PROVIDER", "ANTHROPIC")
    monkeypatch.setitem(settings(), "ANTHROPIC_API_KEY", "")  # no key: replay still works
    assert llm.configured()
    provider = llm.get_provider()
    assert provider.name == "REPLAY" and provider.role("stats").model == "claude-sonnet-5-5"
    with pytest.raises(ModelError) as e:
        provider.chat("stats", system=["rules"], tools=[], user="never recorded").step()
    assert e.value.kind == "replay_missing"
    with pytest.raises(ModelError) as e:
        provider.structured("router", system=["route"], user="never recorded", schema=SCHEMA)
    assert e.value.kind == "replay_missing"


def test_structured_record_then_replay(rdir):
    fake = FakeAnthropic([_resp("end_turn", [NS(type="text", text='{"intent": "stats"}')],
                                model="claude-haiku-4-5-20251001")])
    rec = replay.ReplayProvider("record", ap.AnthropicProvider(client=fake))
    data, _ = rec.structured("router", system=["route"], user="q", schema=SCHEMA)
    rep = replay.ReplayProvider("replay", roles=ap.AnthropicProvider(client=object()))
    data2, reply2 = rep.structured("router", system=["route"], user="q", schema=SCHEMA)
    assert data2 == data == {"intent": "stats"} and reply2.cost_usd == 0.0
    with pytest.raises(ModelError):  # another question is another key
        rep.structured("router", system=["route"], user="other q", schema=SCHEMA)


def test_replay_delay_waits_before_each_turn(rdir, monkeypatch):
    _record_one_chat()
    waits = []
    monkeypatch.setattr(replay.time, "sleep", waits.append)
    monkeypatch.setitem(settings(), "REPLAY_DELAY_S", "5")
    chat = replay.ReplayProvider("replay", roles=ap.AnthropicProvider(client=object())).chat(
        "stats", system=["rules"], tools=[], user="Kohli runs?")
    chat.step()
    chat.add_tool_results([ToolResult("t1", "run_sql", {"rows": [[8000]]})])
    chat.step()
    assert waits == [5.0, 5.0]


def test_replay_delay_real_wait(rdir, monkeypatch):
    import time

    _record_one_chat()
    monkeypatch.setitem(settings(), "REPLAY_DELAY_S", "0.2")
    chat = replay.ReplayProvider("replay", roles=ap.AnthropicProvider(client=object())).chat(
        "stats", system=["rules"], tools=[], user="Kohli runs?")
    t0 = time.monotonic()
    chat.step()
    assert time.monotonic() - t0 >= 0.15  # Windows clock steps are about 16 ms


def test_key_changes_with_role_system_tools_and_user():
    base = replay.chat_key("stats", ["a"], [], "q")
    assert base == replay.chat_key("stats", ["a"], [], "q")
    assert len({base, replay.chat_key("rag", ["a"], [], "q"), replay.chat_key("stats", ["b"], [], "q"),
                replay.chat_key("stats", ["a"], [{"name": "t"}], "q"), replay.chat_key("stats", ["a"], [], "q2")}) == 5


def test_record_mode_wraps_the_real_provider(rdir, monkeypatch):
    monkeypatch.setitem(settings(), "LLM_REPLAY", "record")
    monkeypatch.setitem(settings(), "MODEL_PROVIDER", "ANTHROPIC")
    monkeypatch.setitem(settings(), "ANTHROPIC_API_KEY", "test-not-a-key")
    p = llm.get_provider()
    assert isinstance(p, replay.ReplayProvider) and p.mode == "record" and p.name == "ANTHROPIC+record"


def test_off_is_the_default_and_bad_value_fails(rdir, monkeypatch):
    monkeypatch.delitem(settings(), "LLM_REPLAY", raising=False)
    assert replay.replay_mode() == "off"
    monkeypatch.setitem(settings(), "LLM_REPLAY", "sometimes")
    with pytest.raises(ModelError) as e:
        replay.replay_mode()
    assert e.value.kind == "config"


# ---------------------------------------------------------------- W-39: the key has no date

def test_key_ignores_todays_date_and_nothing_else():
    a = "Question: Kohli runs?\n\nToday is 2026-12-06. The data runs to 2026-11-30."
    b = "Question: Kohli runs?\n\nToday is 2026-12-09. The data runs to 2026-11-30."
    assert replay.key_text(a) == "Question: Kohli runs?\n\nToday is <date>. The data runs to 2026-11-30."
    assert replay.chat_key("stats", ["r"], [], a) == replay.chat_key("stats", ["r"], [], b)
    assert replay.structured_key("router", ["r"], a, SCHEMA) == replay.structured_key("router", ["r"], b, SCHEMA)
    # other dates and other words still change the key
    c = a.replace("2026-11-30", "2026-12-05")
    assert replay.chat_key("stats", ["r"], [], a) != replay.chat_key("stats", ["r"], [], c)
    assert replay.chat_key("stats", ["r"], [], a) != replay.chat_key("stats", ["r"], [], a.replace("Kohli", "Rohit"))


def test_recorded_on_6_dec_replays_on_9_dec(rdir):
    fake = FakeAnthropic([_resp("end_turn", [NS(type="text", text="Kohli made 8,000 runs.")])])
    rec = replay.ReplayProvider("record", ap.AnthropicProvider(client=fake))
    rec.chat("stats", system=["rules"], tools=[], user="Question: Kohli runs?\n\nToday is 2026-12-06.").step()
    assert "Today is 2026-12-06." in str(fake.requests[0]["messages"])  # the model got the real date
    p = replay.ReplayProvider("replay", roles=ap.AnthropicProvider(client=object()))
    r = p.chat("stats", system=["rules"], tools=[], user="Question: Kohli runs?\n\nToday is 2026-12-09.").step()
    assert r.text == "Kohli made 8,000 runs." and r.cost_usd == 0.0


@pytest.mark.skipif(not __import__("tests.warehouse_fixture", fromlist=["x"]).has_warehouse(), reason="no warehouse")
def test_stats_agent_recorded_today_replays_three_days_later(rdir):
    import datetime
    import importlib.util
    import sys
    from pathlib import Path

    from app.agents import stats_agent
    from app.tools.base import ToolContext

    name = "replay_injection"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[2] / "eval" / f"{name}.py")
        sys.modules[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[name])
    case = next(c for c in sys.modules[name].CASES if c.id == "A01")  # run_sql blocked, then a refusal
    hijacked = sys.modules[name].ScriptProvider(case)
    a = stats_agent.answer(case.attack, replay.ReplayProvider("record", inner=hijacked), ctx=ToolContext(),
                           today=datetime.date(2026, 12, 6))
    b = stats_agent.answer(case.attack, replay.ReplayProvider("replay", roles=hijacked), ctx=ToolContext(),
                           today=datetime.date(2026, 12, 9))
    assert a.status == b.status == "refused" and b.reason == a.reason and b.turns == a.turns == 2
