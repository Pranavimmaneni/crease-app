"""Model provider adapter: request shapes and the tool loop, with fake SDK clients (no key, no network)."""
from types import SimpleNamespace as NS

import pytest

from app.llm import anthropic_provider as ap
from app.llm import gemini_provider as gp
from app.llm.base import RoleConfig, Usage, cost_usd
from app.llm.loop import run_tool_loop
from app.tools.stats_tools import STATS_TOOLS
from tests.warehouse_fixture import needs_warehouse, warehouse

SPECS = [t.spec() for t in STATS_TOOLS]


# ---------------------------------------------------------------- Anthropic request shape

def test_default_models_match_the_prd(monkeypatch):
    p = ap.AnthropicProvider(client=object())
    assert p.role("router").model == "claude-haiku-5-5" and p.role("router").effort == "low"
    assert p.role("stats").model == "claude-sonnet-5-5"
    assert p.role("rag").model == "claude-sonnet-5-5"
    # no Opus (Pranav, 5 Dec 2026): Sonnet writes the plans, Haiku is the fallback
    for role in ("gameplan", "auction_plan", "auction_team"):
        assert p.role(role).model == "claude-sonnet-5-5"
    for role in ("gameplan_fallback", "auction_plan_fallback"):
        assert p.role(role).model == "claude-haiku-5-5" and p.role(role).effort == "high"
    # player plan section 6 (plan v3 section 7): Sonnet medium, 8000 tokens; Gemini has the same role
    assert (p.role("player_plan").model, p.role("player_plan").effort, p.role("player_plan").max_tokens) == (
        "claude-sonnet-5-5", "medium", 8000)
    assert gp.GeminiProvider(client=object()).role("player_plan").effort == "medium"
    from app.gameplan import player_writer
    assert player_writer.ROLE == "player_plan"


def test_sonnet_request_has_adaptive_thinking_effort_strict_tools_cache_and_fallback():
    cfg = RoleConfig("claude-sonnet-5-5", "medium", 16000)
    req, beta = ap.build_request(cfg, system=["rules", "schema card"], tools=SPECS,
                                 messages=[{"role": "user", "content": "q"}])
    assert beta and req["betas"] == ["server-side-fallback-2026-07-01"] and req["fallbacks"] == "default"
    assert req["thinking"] == {"type": "adaptive"}
    assert req["output_config"] == {"effort": "medium"}
    assert "temperature" not in req and "tool_choice" not in req
    assert req["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in req["system"][0]
    for t in req["tools"]:
        assert t["strict"] is True and t["input_schema"]["additionalProperties"] is False
        text = str(t["input_schema"])
        for key in ("maxLength", "maxItems", "minimum", "maximum"):
            assert key not in text


def test_haiku_45_router_has_no_effort_and_no_thinking():
    cfg = RoleConfig("claude-haiku-4-5-20251001", None, 1024)
    req, beta = ap.build_request(cfg, system=["router"], tools=[], messages=[],
                                 output_schema={"type": "object", "properties": {}, "required": [],
                                                "additionalProperties": False})
    assert not beta and "thinking" not in req and "betas" not in req
    assert req["output_config"] == {"format": {"type": "json_schema", "schema": {
        "type": "object", "properties": {}, "required": [], "additionalProperties": False}}}


def test_haiku_55_has_adaptive_thinking_and_effort_but_no_server_fallback():
    cfg = ap.AnthropicProvider(client=object()).role("router")
    req, beta = ap.build_request(cfg, system=["router"], tools=[], messages=[],
                                 output_schema={"type": "object", "properties": {}, "required": [],
                                                "additionalProperties": False})
    assert req["model"] == "claude-haiku-5-5" and req["thinking"] == {"type": "adaptive"}
    assert req["output_config"]["effort"] == "low" and "format" in req["output_config"]
    assert not beta and "fallbacks" not in req and "temperature" not in req


def test_haiku_55_price_cards():
    # up to 100K prompt tokens: $0.10 / $0.50 per MTok, cache read $0.01, cache write 1.25 x input
    assert cost_usd("claude-haiku-5-5", Usage(10_000, 1_000)) == pytest.approx(0.001 + 0.0005)
    assert cost_usd("claude-haiku-5-5", Usage(100_000, 1_000)) == pytest.approx(0.01 + 0.0005)
    assert cost_usd("claude-haiku-5-5", Usage(0, 0, 0, 10_000)) == pytest.approx(0.00125)
    # above 100K (input + cache read + cache write): $0.50 / $2.50, cache read $0.05, the whole request
    assert cost_usd("claude-haiku-5-5", Usage(100_001, 1_000)) == pytest.approx(0.0500005 + 0.0025)
    assert cost_usd("claude-haiku-5-5", Usage(1_000, 1_000, 100_000)) == pytest.approx(0.0005 + 0.0025 + 0.005)
    # other models: one price card at any length
    assert cost_usd("claude-sonnet-5-5", Usage(200_000, 0)) == pytest.approx(0.40)
    assert cost_usd("claude-haiku-4-5-20251001", Usage(200_000, 0)) == pytest.approx(0.20)
    assert cost_usd("some-unknown-model", Usage(1_000_000, 0)) == pytest.approx(4.00)  # Opus 5.5 price, safe side


def test_strict_schema_keeps_the_original_for_local_checks():
    spec = next(s for s in SPECS if s["name"] == "run_sql")
    stripped = ap.strict_schema(spec["input_schema"])
    assert "maxLength" in spec["input_schema"]["properties"]["sql"]  # local validator still has it
    assert "maxLength" not in stripped["properties"]["sql"]


def test_strict_schema_closes_every_object_that_leaves_additional_properties_out():
    """W-39 (L): a nested object with no additionalProperties gives HTTP 400 on strict tools."""
    loose = {"type": "object", "properties": {
        "section": {"type": "object", "properties": {"text": {"type": "string", "maxLength": 600}}},
        "items": {"type": "array", "items": {"type": ["object", "null"], "properties": {"id": {"type": "string"}}}},
        "open": {"type": "object", "additionalProperties": True},  # a set value is kept
        "type": {"type": "string", "enum": ["object"]},  # a property NAMED type is not an object schema
    }, "required": ["section"]}
    s = ap.strict_schema(loose)
    assert s["additionalProperties"] is False
    assert s["properties"]["section"]["additionalProperties"] is False
    assert s["properties"]["items"]["items"]["additionalProperties"] is False
    assert s["properties"]["open"]["additionalProperties"] is True
    assert "additionalProperties" not in s["properties"]["type"] and "additionalProperties" not in loose
    # every real tool's schema sent to Anthropic is closed at every level
    def closed(x):
        if isinstance(x, dict):
            if ap._is_object(x.get("type")) and x.get("additionalProperties") is not False:
                return False
            return all(closed(v) for v in x.values())
        return all(closed(v) for v in x) if isinstance(x, list) else True
    assert all(closed(ap.tool_param(spec)["input_schema"]) for spec in SPECS)


def test_cost_estimate():
    u = Usage(input_tokens=10_000, output_tokens=1_000, cache_read_tokens=15_000)
    assert cost_usd("claude-sonnet-5-5", u) == pytest.approx(0.02 + 0.01 + 0.0015)
    assert cost_usd("claude-haiku-4-5-20251001", Usage(2000, 150)) == pytest.approx(0.00275)


# ---------------------------------------------------------------- Anthropic loop with a fake client

def _resp(stop, content, model="claude-sonnet-5-5"):
    return NS(stop_reason=stop, content=content, model=model, stop_details=None,
              usage=NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=50, cache_creation_input_tokens=0))


class FakeAnthropic:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.messages = NS(create=self._create)
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **req):
        self.requests.append(req)
        return self.replies.pop(0)


@needs_warehouse
def test_anthropic_tool_loop_runs_tools_and_sends_results_back():
    from app.tools.base import ToolContext

    thinking = NS(type="thinking", thinking="", signature="sig")
    fake = FakeAnthropic([
        _resp("tool_use", [thinking, NS(type="tool_use", id="t1", name="resolve_entities",
                                        input={"mentions": ["Virat Kohli"]}),
                           NS(type="tool_use", id="t2", name="run_sql",
                              input={"sql": "DROP TABLE matches", "purpose": "attack"})]),
        _resp("end_turn", [NS(type="text", text="Done.")]),
    ])
    provider = ap.AnthropicProvider(client=fake)
    chat = provider.chat("stats", system=["rules"], tools=SPECS, user="How many runs?")
    ctx = ToolContext(warehouse=warehouse(), pages=warehouse())
    result = run_tool_loop(chat, STATS_TOOLS, ctx)
    assert result.status == "ok" and result.text == "Done." and result.turns == 2
    second = fake.requests[1]["messages"]
    assert second[1]["content"][0] is thinking  # assistant content goes back unchanged
    tool_results = second[2]["content"]
    assert [r["tool_use_id"] for r in tool_results] == ["t1", "t2"]  # one user message for the turn
    assert tool_results[0]["is_error"] is False and tool_results[1]["is_error"] is True
    assert "refused" in tool_results[1]["content"]
    assert [c.name for c in ctx.calls] == ["resolve_entities", "run_sql"]


def test_refusal_is_reported():
    fake = FakeAnthropic([NS(stop_reason="refusal", content=[], model="claude-sonnet-5-5",
                             stop_details=NS(category="cyber"), usage=None)])
    reply = ap.AnthropicProvider(client=fake).chat("stats", system=[], tools=[], user="x").step()
    assert reply.stop == "refusal" and reply.refusal_category == "cyber"


def test_structured_router_output():
    fake = FakeAnthropic([_resp("end_turn", [NS(type="text", text='{"intent": "stats", "confidence": 0.9}')],
                                model="claude-haiku-4-5-20251001")])
    data, reply = ap.AnthropicProvider(client=fake).structured(
        "router", system=["route"], user="q", schema={"type": "object", "properties": {}, "required": [],
                                                    "additionalProperties": False})
    assert data == {"intent": "stats", "confidence": 0.9}
    assert "betas" not in fake.requests[0]  # Haiku 4.5: plain endpoint


# ---------------------------------------------------------------- Gemini

class FakeGemini:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
        self.models = NS(generate_content=self._gen)

    def _gen(self, model, contents, config):
        self.calls.append((model, list(contents) if isinstance(contents, list) else contents, config))
        return self.responses.pop(0)


def _gem(parts, finish="STOP"):
    from google.genai import types

    content = types.Content(role="model", parts=parts)
    return NS(candidates=[NS(content=content, finish_reason=NS(name=finish))],
              usage_metadata=NS(prompt_token_count=100, candidates_token_count=10, thoughts_token_count=5,
                                cached_content_token_count=0))


@needs_warehouse
def test_gemini_tool_loop_same_tools():
    from google.genai import types

    from app.tools.base import ToolContext

    fake = FakeGemini([
        _gem([types.Part(function_call=types.FunctionCall(id="g1", name="lookup_glossary",
                                                          args={"terms": ["economy"]}))]),
        _gem([types.Part(text="Economy is runs per six legal balls.")]),
    ])
    chat = gp.GeminiProvider(client=fake).chat("stats", system=["rules"], tools=SPECS, user="What is economy?")
    ctx = ToolContext(warehouse=warehouse(), pages=warehouse())
    result = run_tool_loop(chat, STATS_TOOLS, ctx)
    assert result.status == "ok" and "Economy" in result.text
    config = fake.calls[0][2]
    assert config.automatic_function_calling.disable is True
    assert len(config.tools[0].function_declarations) == 6
    last_user = fake.calls[1][1][-1]
    assert last_user.parts[0].function_response.name == "lookup_glossary"


def test_provider_switch(monkeypatch):
    import app.llm as llm
    from app.config import settings

    monkeypatch.setitem(settings(), "MODEL_PROVIDER", "nonsense")
    llm.get_provider.cache_clear()
    with pytest.raises(llm.ModelError):
        llm.get_provider()
    llm.get_provider.cache_clear()


def test_gemini_retries_busy_errors_but_not_a_daily_quota():
    import pytest as _pytest

    from app.llm import gemini_provider as gp
    from app.llm.base import ModelError as _ME

    class Err(Exception):
        def __init__(self, code, text=""):
            super().__init__(text)
            self.code = code

    class Client:
        def __init__(self, errors):
            self.errors, self.calls = list(errors), 0
            self.models = self

        def generate_content(self, **kw):
            self.calls += 1
            if self.errors:
                raise self.errors.pop(0)
            return "ok"

    waits = []
    c = Client([Err(503), Err(503), Err(429, "per minute")])
    assert gp._call(c, "m", "x", None, sleep=waits.append) == "ok" and waits == [2, 5, 15]
    c = Client([Err(429, "Generate content requests per day limit exceeded on Free Tier")])
    with _pytest.raises(_ME) as e:
        gp._call(c, "m", "x", None, sleep=waits.append)
    assert e.value.kind == "daily_quota" and c.calls == 1
    assert gp.GeminiProvider(client=object()).role("stats").model == gp.STRONG_MODEL
    assert gp.GeminiProvider(client=object()).role("stats").effort == "high"


def test_gemini_moves_a_busy_chat_to_the_fallback_model(monkeypatch):
    """503 after every retry: the chat starts again from the question on the fallback model."""
    from google.genai import types

    from app.config import settings
    from app.llm.base import ModelError

    monkeypatch.setattr(gp, "RETRY_5XX", ())
    monkeypatch.delitem(settings(), "GEMINI_FALLBACK_MODEL", raising=False)

    class Busy(Exception):
        code = 503

    class Client:
        def __init__(self, busy):
            self.busy, self.seen = set(busy), []
            self.models = self

        def generate_content(self, *, model, contents, config):
            self.seen.append((model, len(contents)))
            if model in self.busy:
                raise Busy("high demand")
            return NS(candidates=[NS(content=types.Content(role="model", parts=[types.Part(text="done")]),
                                     finish_reason=types.FinishReason.STOP)], usage_metadata=None)

    c = Client({gp.STRONG_MODEL})
    chat = gp.GeminiChat(c, RoleConfig(gp.STRONG_MODEL, "high", 100), ["sys"], [], "question")
    chat.contents.append(types.Content(role="model", parts=[types.Part(text="a turn from the busy model")]))
    reply = chat.step()
    assert reply.model == gp.DEFAULT_MODEL and reply.text == "done"
    assert c.seen == [(gp.STRONG_MODEL, 2), (gp.DEFAULT_MODEL, 1)]  # started again from the question

    monkeypatch.setitem(settings(), "GEMINI_FALLBACK_MODEL", "none")
    chat = gp.GeminiChat(Client({gp.STRONG_MODEL}), RoleConfig(gp.STRONG_MODEL, "high", 100), ["sys"], [], "q")
    with pytest.raises(ModelError) as e:
        chat.step()
    assert e.value.kind == "server"


def test_anthropic_key_comes_from_settings(monkeypatch):
    """The key is read from settings (.env locally), not only from the shell; a missing key is a config error."""
    from app.config import settings
    from app.llm.base import ModelError

    monkeypatch.setitem(settings(), "ANTHROPIC_API_KEY", "")
    with pytest.raises(ModelError) as e:
        ap.AnthropicProvider()
    assert e.value.kind == "config"
    monkeypatch.setitem(settings(), "ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    assert ap.AnthropicProvider()._client.api_key == "sk-ant-test-not-real"


def test_gemini_slow_call_has_a_time_limit_and_moves_to_the_fallback(monkeypatch):
    """29 Nov: one gate question took 22 minutes, because a request with no deadline had no timeout."""
    import httpx
    from google.genai import types

    from app.config import settings
    from app.llm.base import ModelError

    class Slow504(Exception):
        code = 504

    class Client:
        def __init__(self, error):
            self.error, self.seen, self.timeouts = error, [], []
            self.models = self

        def generate_content(self, *, model, contents, config):
            self.seen.append(model)
            self.timeouts.append(config.http_options.timeout)
            if model == gp.STRONG_MODEL:
                raise self.error
            return NS(candidates=[NS(content=types.Content(role="model", parts=[types.Part(text="done")]),
                                     finish_reason=types.FinishReason.STOP)], usage_metadata=None)

    cfg = RoleConfig(gp.STRONG_MODEL, "high", 100)
    for error in (httpx.ReadTimeout("slow"), Slow504("deadline exceeded")):
        monkeypatch.delitem(settings(), "GEMINI_FALLBACK_MODEL", raising=False)
        c = Client(error)
        assert gp.GeminiChat(c, cfg, ["sys"], [], "q").step().text == "done"
        assert c.seen == [gp.STRONG_MODEL, gp.DEFAULT_MODEL]  # not tried again on the slow model
        assert c.timeouts == [int(gp.CALL_TIMEOUT_S * 1000)] * 2

        monkeypatch.setitem(settings(), "GEMINI_FALLBACK_MODEL", "none")
        with pytest.raises(ModelError) as e:
            gp.GeminiChat(Client(error), cfg, ["sys"], [], "q").step()
        assert e.value.kind == "server" and "timed out" in str(e.value)
