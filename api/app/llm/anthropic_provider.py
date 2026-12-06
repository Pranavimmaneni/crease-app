"""Anthropic provider (Messages API, manual tool loop; ARCHITECTURE.md 6.1).

Rules that matter for these models:
- Sonnet 5.5 / Opus 5.5: adaptive thinking, `output_config.effort` set explicitly, `strict: true` tools,
  `tool_choice` auto only (forced tool use is a 400), no temperature, and the server-side fallback beta
  (`fallbacks: "default"`) so a refusal is retried on another model inside the same call.
- Haiku 5.5 (router, plan fallbacks since 5 Dec 2026, plan v3 D7): adaptive thinking and effort (default medium),
  no server-side fallback (refusals are not retried on another model). A prompt over 100K tokens costs 5x (base.py).
- Haiku 4.5 (older router): no effort parameter and no adaptive thinking.
- Strict tool schemas do not accept min/max/length/item-count limits. They are removed from the schema
  sent to the API; app/tools/base.validate() still checks them before a tool runs.
- Prompt caching (plan v3 W-30): tools, then the system blocks; the last system block carries an explicit
  cache_control, so the shared prefix always has a read point. A chat (tool loop) also sends the top-level
  automatic cache_control: the API puts a breakpoint on the last block and moves it as the chat grows, so turn 2
  and later read the earlier turns from the cache. A structured call (one turn) does not send it: its tail is the
  one-off question, which is never read again. ANTHROPIC_AUTO_CACHE=off turns the automatic part off.
  The question goes in the first user message, after the cached prefix. Nothing volatile in the prefix.
- The assistant content goes back unchanged (thinking blocks, fallback blocks).
The API key comes from ANTHROPIC_API_KEY in the environment (the SDK reads it). It is never logged.
"""
from __future__ import annotations

import json

from app.config import settings
from app.llm.base import (ModelError, ModelReply, RoleConfig, ToolCallRequest, ToolResult, Usage,
                          cost_usd)

DEFAULT_MODELS = {
    # Haiku 5.5 for the router and the plan fallbacks (plan v3 D7, W-8). max_tokens includes the thinking tokens.
    "router": ("claude-haiku-5-5", "low", 4096),
    "stats": ("claude-sonnet-5-5", "medium", 16000),
    # Ask ladder rung 1 (plan v3 D7, W-31; flag ASK_LADDER, default off): Haiku first, Sonnet if the checks fail
    "stats_haiku": ("claude-haiku-5-5", "medium", 16000),
    "rag": ("claude-sonnet-5-5", "low", 16000),
    # Plans: Sonnet writes, Haiku is the fallback; no Opus (Pranav, 5 Dec 2026)
    "gameplan": ("claude-sonnet-5-5", "high", 16000),
    "gameplan_fallback": ("claude-haiku-5-5", "high", 16000),
    # player plan section 6 (plan v3 section 7; app/gameplan/player_writer.py): one call, Sonnet medium
    "player_plan": ("claude-sonnet-5-5", "medium", 8000),
    # analyst agents (collab/SPEC_agentic_analyst.md): the user's auction plan, and the AI franchises' plans
    "auction_plan": ("claude-sonnet-5-5", "high", 16000),
    "auction_plan_fallback": ("claude-haiku-5-5", "high", 16000),
    "auction_team": ("claude-sonnet-5-5", "medium", 16000),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
UNSUPPORTED_STRICT_KEYS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                           "minLength", "maxLength", "maxItems", "minItems")


def supports_effort(model: str) -> bool:
    return not model.startswith(("claude-haiku-4-5", "claude-sonnet-4-5", "claude-3"))


def supports_adaptive(model: str) -> bool:
    return supports_effort(model)


def supports_server_fallback(model: str) -> bool:
    return model.startswith(("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5"))


def _is_object(t) -> bool:
    return t == "object" or (isinstance(t, list) and "object" in t)


def strict_schema(schema):
    """A copy of a JSON Schema for strict tool use: without the keywords that it rejects, and with
    `additionalProperties: false` on every object that does not set it (strict use gives HTTP 400 without it,
    so a tool of any session that leaves it out cannot break a live call). An object that sets it keeps its value."""
    if isinstance(schema, dict):
        out = {k: strict_schema(v) for k, v in schema.items() if k not in UNSUPPORTED_STRICT_KEYS}
        if _is_object(schema.get("type")) and "additionalProperties" not in out:
            out["additionalProperties"] = False
        return out
    if isinstance(schema, list):
        return [strict_schema(x) for x in schema]
    return schema


def tool_param(spec: dict) -> dict:
    return {"name": spec["name"], "description": spec["description"],
            "input_schema": strict_schema(spec["input_schema"]), "strict": True}


def system_blocks(system: list[str]) -> list[dict]:
    blocks = [{"type": "text", "text": s} for s in system if s]
    if blocks:
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return blocks


def auto_cache_on() -> bool:
    return (settings().get("ANTHROPIC_AUTO_CACHE") or "on").strip().lower() not in ("off", "0", "false", "no")


def build_request(cfg: RoleConfig, *, system: list[str], tools: list[dict], messages: list,
                  output_schema: dict | None = None, auto_cache: bool = False) -> tuple[dict, bool]:
    """The keyword arguments for messages.create, and whether to use the beta endpoint (fallbacks).
    auto_cache: send the top-level automatic cache_control (multi-turn chats only)."""
    req: dict = {"model": cfg.model, "max_tokens": cfg.max_tokens, "messages": messages}
    if auto_cache:
        req["cache_control"] = {"type": "ephemeral"}
    if system:
        req["system"] = system_blocks(system)
    if tools:
        req["tools"] = [tool_param(t) for t in tools]
    output_config: dict = {}
    if cfg.effort and supports_effort(cfg.model):
        output_config["effort"] = cfg.effort
    if output_schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": strict_schema(output_schema)}
    if output_config:
        req["output_config"] = output_config
    if supports_adaptive(cfg.model):
        req["thinking"] = {"type": "adaptive"}
    beta = supports_server_fallback(cfg.model)
    if beta:
        req["betas"] = [FALLBACK_BETA]
        req["fallbacks"] = "default"
    return req, beta


def _usage(u) -> Usage:
    if u is None:
        return Usage()
    return Usage(getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0,
                 getattr(u, "cache_read_input_tokens", 0) or 0, getattr(u, "cache_creation_input_tokens", 0) or 0)


_STOPS = {"end_turn": "end", "stop_sequence": "end", "tool_use": "tool_use", "max_tokens": "max_tokens",
          "refusal": "refusal", "pause_turn": "pause"}


def parse_reply(response) -> ModelReply:
    stop = _STOPS.get(response.stop_reason or "", "other")
    text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
    calls = []
    if stop == "tool_use":
        for b in response.content:
            if getattr(b, "type", None) == "tool_use":
                data = b.input if isinstance(b.input, dict) else json.loads(b.input)
                calls.append(ToolCallRequest(b.id, b.name, data))
    category = None
    if stop == "refusal" and getattr(response, "stop_details", None) is not None:
        category = getattr(response.stop_details, "category", None)
    usage = _usage(response.usage)
    model = getattr(response, "model", "") or ""
    return ModelReply(stop, text, calls, usage, model, category, getattr(response, "_request_id", None),
                      cost_usd(model, usage))


class AnthropicChat:
    def __init__(self, client, cfg: RoleConfig, system: list[str], tools: list[dict], user: str):
        self._client, self.cfg, self._system, self._tools = client, cfg, system, tools
        self.messages: list = [{"role": "user", "content": user}]
        self.auto_cache = auto_cache_on()

    def step(self) -> ModelReply:
        req, beta = build_request(self.cfg, system=self._system, tools=self._tools, messages=self.messages,
                                  auto_cache=self.auto_cache)
        response = _call(self._client, req, beta)
        self.messages.append({"role": "assistant", "content": response.content})  # unchanged, thinking included
        return parse_reply(response)

    def add_tool_results(self, results: list[ToolResult]) -> None:
        # All results of one turn in one user message.
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.call_id, "content": r.text(), "is_error": r.is_error}
            for r in results]})


def _call(client, req: dict, beta: bool):
    import anthropic

    try:
        if beta:
            return client.beta.messages.create(**req)
        return client.messages.create(**req)
    except anthropic.AuthenticationError as e:
        raise ModelError("Anthropic authentication failed (check ANTHROPIC_API_KEY)", kind="auth") from e
    except anthropic.PermissionDeniedError as e:
        raise ModelError("Anthropic permission denied", kind="auth") from e
    except anthropic.NotFoundError as e:
        raise ModelError(f"model or endpoint not found: {req.get('model')}", kind="bad_request") from e
    except anthropic.RateLimitError as e:
        raise ModelError("Anthropic rate limit", retryable=True, kind="rate_limit") from e
    except anthropic.BadRequestError as e:
        raise ModelError(f"bad request: {str(e.message)[:300]}", kind="bad_request") from e
    except anthropic.APIStatusError as e:
        raise ModelError(f"Anthropic API error {e.status_code}", retryable=e.status_code >= 500,
                         kind="server" if e.status_code >= 500 else "error") from e
    except anthropic.APIConnectionError as e:
        raise ModelError("network error calling Anthropic", retryable=True, kind="network") from e


class AnthropicProvider:
    name = "ANTHROPIC"

    def __init__(self, client=None):
        if client is None:
            import anthropic

            key = (settings().get("ANTHROPIC_API_KEY") or "").strip()  # .env locally, environment on Render
            if not key:
                raise ModelError("ANTHROPIC_API_KEY is not set", kind="config")
            client = anthropic.Anthropic(api_key=key, max_retries=2, timeout=120.0)
        self._client = client

    def role(self, role: str) -> RoleConfig:
        model, effort, max_tokens = DEFAULT_MODELS[role]
        s = settings()
        key = role.upper()
        return RoleConfig(s.get(f"ANTHROPIC_MODEL_{key}") or model, s.get(f"ANTHROPIC_EFFORT_{key}") or effort,
                          int(s.get(f"ANTHROPIC_MAX_TOKENS_{key}") or max_tokens))

    def chat(self, role: str, *, system: list[str], tools: list[dict], user: str) -> AnthropicChat:
        return AnthropicChat(self._client, self.role(role), system, tools, user)

    def structured(self, role: str, *, system: list[str], user: str, schema: dict) -> tuple[dict, ModelReply]:
        cfg = self.role(role)
        req, beta = build_request(cfg, system=system, tools=[], messages=[{"role": "user", "content": user}],
                                  output_schema=schema)
        reply = parse_reply(_call(self._client, req, beta))
        if reply.stop != "end":
            raise ModelError(f"structured output stopped with '{reply.stop}'", kind="error")
        try:
            return json.loads(reply.text), reply
        except json.JSONDecodeError as e:
            raise ModelError("structured output was not valid JSON") from e
