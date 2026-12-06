"""Gemini provider (fallback; PRD v2: "If no Anthropic key exists by 27 Nov, Ask runs on Gemini with the
same tools"). Uses google-genai with automatic function calling OFF, so every tool call passes our guards.

Model per role: GEMINI_MODEL_<ROLE>, else ROLE_MODELS[role], else GEMINI_MODEL, else gemini-3.5-flash-lite.
The agents that write SQL or plans use a Pro model (Flash-Lite answered Phase 1 questions badly); the router
stays on the cheap model. Thinking level per role: GEMINI_THINKING_<ROLE>, else ROLE_THINKING[role].
The model's content goes back unchanged (it carries thought signatures).
503 (busy): wait 2, 5, 10 and 30 s, then move the chat to a fallback model (GEMINI_FALLBACK_MODEL, else
FALLBACK_MODELS; "none" turns it off). Thought signatures belong to one model, so a chat that moves starts
again from the question on the fallback model. ModelReply.model says which model served each turn.
Slow call: a request with no deadline gets an HTTP timeout of CALL_TIMEOUT_S (on 29 Nov one question took 22 min).
A timeout is not tried again on the same model; it moves to the fallback model like a 503.
Game plan (fix plan of 1 Dec): a chat can carry `deadline` (time.monotonic() value) and `allow_restart = False`.
With a deadline, a retry wait that would end past it is not done (the error goes up at once), and each request
gets an HTTP timeout of the time left. With allow_restart False, the chat moves to the fallback model only
before its first turn, so it never starts again from the question.
The key comes from GEMINI_API_KEY. It is never logged.
"""
from __future__ import annotations

import json
import time
import uuid

from app.config import settings
from app.llm.base import ModelError, ModelReply, RoleConfig, ToolCallRequest, ToolResult, Usage

DEFAULT_MODEL = "gemini-3.5-flash-lite"
# The project key is on the free tier: Pro models have no free quota (429), so the default strong model is
# Flash. With billing on, set GEMINI_MODEL_STATS (and _RAG, _GAMEPLAN) = gemini-3.1-pro-preview.
STRONG_MODEL = "gemini-3.5-flash"
PRO_MODEL = "gemini-3.1-pro-preview"
ROLE_MODELS = {"stats": STRONG_MODEL, "rag": STRONG_MODEL, "gameplan": STRONG_MODEL, "gameplan_fallback": STRONG_MODEL,
               "player_plan": STRONG_MODEL, "auction_plan": STRONG_MODEL, "auction_plan_fallback": STRONG_MODEL, "auction_team": STRONG_MODEL}
RETRY_5XX = (2, 5, 10, 30)  # seconds; "high demand" 503s are often short
FALLBACK_MODELS = {STRONG_MODEL: DEFAULT_MODEL, DEFAULT_MODEL: "gemini-3.1-flash-lite"}  # own free quota each
RETRY_429 = (15,)  # per-minute limit; a daily quota still fails after this
ROLE_THINKING = {"router": "low", "stats": "high", "rag": "low", "gameplan": "high", "gameplan_fallback": "high",
                 "player_plan": "medium", "auction_plan": "high", "auction_plan_fallback": "high", "auction_team": "high"}
MAX_TOKENS = {"router": 1024, "stats": 8192, "rag": 8192, "gameplan": 16000, "gameplan_fallback": 16000,
              "player_plan": 8000, "auction_plan": 16000, "auction_plan_fallback": 16000, "auction_team": 16000}
# Gemini function declarations take a JSON Schema; drop keys it may reject.
_DROP = ("additionalProperties", "strict")


def gemini_schema(schema):
    if isinstance(schema, dict):
        return {k: gemini_schema(v) for k, v in schema.items() if k not in _DROP}
    if isinstance(schema, list):
        return [gemini_schema(x) for x in schema]
    return schema


def _thinking(types, model: str, level: str | None = "low"):
    if model.startswith("gemini-2.5"):
        return types.ThinkingConfig(thinking_budget=0)
    return types.ThinkingConfig(thinking_level=level or "low")


def build_config(types, cfg: RoleConfig, *, system: list[str], tools: list[dict], output_schema: dict | None = None):
    kwargs = dict(
        system_instruction="\n\n".join(s for s in system if s) or None,
        max_output_tokens=cfg.max_tokens,
        thinking_config=_thinking(types, cfg.model, cfg.effort),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    if tools:
        kwargs["tools"] = [types.Tool(function_declarations=[
            types.FunctionDeclaration(name=t["name"], description=t["description"],
                                      parameters_json_schema=gemini_schema(t["input_schema"])) for t in tools])]
    if output_schema is not None:
        kwargs["response_mime_type"] = "application/json"
        kwargs["response_json_schema"] = output_schema
    return types.GenerateContentConfig(**kwargs)


def _usage(meta) -> Usage:
    if meta is None:
        return Usage()
    return Usage(getattr(meta, "prompt_token_count", 0) or 0,
                 (getattr(meta, "candidates_token_count", 0) or 0) + (getattr(meta, "thoughts_token_count", 0) or 0),
                 getattr(meta, "cached_content_token_count", 0) or 0, 0)


def parse_reply(response, model: str) -> tuple[ModelReply, object]:
    cand = (response.candidates or [None])[0]
    content = getattr(cand, "content", None)
    finish = str(getattr(getattr(cand, "finish_reason", None), "name", getattr(cand, "finish_reason", "")) or "")
    calls = []
    text_parts = []
    for part in (getattr(content, "parts", None) or []):
        fc = getattr(part, "function_call", None)
        if fc is not None:
            calls.append(ToolCallRequest(fc.id or f"call_{uuid.uuid4().hex[:12]}", fc.name, dict(fc.args or {})))
        elif getattr(part, "text", None) and not getattr(part, "thought", False):
            text_parts.append(part.text)
    if calls:
        stop = "tool_use"
    elif finish in ("STOP", ""):
        stop = "end"
    elif finish == "MAX_TOKENS":
        stop = "max_tokens"
    elif finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
        stop = "refusal"
    else:
        stop = "other"
    reply = ModelReply(stop, "".join(text_parts), calls, _usage(getattr(response, "usage_metadata", None)), model,
                       finish.lower() if stop == "refusal" else None)
    return reply, content


def fallback_model(model: str) -> str | None:
    """The model to move to when `model` stays busy (503), or None."""
    alt = (settings().get("GEMINI_FALLBACK_MODEL") or "").strip() or FALLBACK_MODELS.get(model)
    return None if not alt or alt.lower() == "none" or alt == model else alt


CALL_TIMEOUT_S = 90.0  # one request, when the chat has no deadline
MIN_CALL_S = 3.0  # with a deadline, a retry needs at least this much time left after its wait


def _with_timeout(config, seconds: float):
    """A copy of the request config with an HTTP timeout (google-genai takes milliseconds)."""
    if config is None or not hasattr(config, "model_copy"):
        return config
    from google.genai import types

    return config.model_copy(update={"http_options": types.HttpOptions(timeout=max(1000, int(seconds * 1000)))})


def _call(client, model: str, contents, config, *, sleep=time.sleep, deadline: float | None = None,
          clock=time.monotonic):
    tries_5xx, tries_429 = list(RETRY_5XX), list(RETRY_429)
    while True:
        if deadline is not None and clock() >= deadline:
            raise ModelError("Gemini call stopped: the deadline passed", kind="timeout")
        try:
            cfg = _with_timeout(config, CALL_TIMEOUT_S if deadline is None else deadline - clock())
            return client.models.generate_content(model=model, contents=contents, config=cfg)
        except Exception as e:  # google-genai raises its own errors.APIError family; map by status code
            code = getattr(e, "code", None)
            kind = ("rate_limit" if code == 429 else "auth" if code in (401, 403)
                    else "server" if (code or 0) >= 500 else "error")
            text = str(e).lower()
            daily = code == 429 and ("per day" in text or "perday" in text or "per_day" in text)
            if deadline is not None and code is None and clock() >= deadline - 0.5:
                raise ModelError("Gemini call stopped at the deadline (HTTP timeout)", kind="timeout") from e
            if deadline is None and (code == 504 or (code is None and "Timeout" in type(e).__name__)):
                raise ModelError(f"Gemini call timed out (limit {CALL_TIMEOUT_S:g} s)", retryable=True,
                                 kind="server") from e
            wait = (tries_5xx[0] if kind == "server" and tries_5xx else
                    tries_429[0] if kind == "rate_limit" and tries_429 and not daily else None)
            if wait is not None and (deadline is None or clock() + wait + MIN_CALL_S <= deadline):
                (tries_5xx if kind == "server" else tries_429).pop(0)
                sleep(wait)
                continue
            late = wait is not None  # a retry was due but would not fit before the deadline
            raise ModelError(f"Gemini call failed: {type(e).__name__} {code or ''}{' (daily quota)' if daily else ''}"
                             f"{' (no time left to retry before the deadline)' if late else ''}"
                             .strip(), retryable=kind in ("rate_limit", "server") and not daily,
                             kind="daily_quota" if daily else kind) from e


class GeminiChat:
    def __init__(self, client, cfg: RoleConfig, system: list[str], tools: list[dict], user: str):
        from google.genai import types

        self._types, self._client, self.cfg = types, client, cfg
        self._system, self._tools = system, tools
        self._config = build_config(types, cfg, system=system, tools=tools)
        self.contents: list = [types.Content(role="user", parts=[types.Part(text=user)])]
        self._names: dict[str, str] = {}
        self.deadline: float | None = None  # time.monotonic() value; the game plan sets it
        self.allow_restart = True  # False: move to the fallback model only before the first turn

    def step(self) -> ModelReply:
        try:
            response = _call(self._client, self.cfg.model, self.contents, self._config, deadline=self.deadline)
        except ModelError as e:
            alt = fallback_model(self.cfg.model)
            if e.kind != "server" or alt is None:
                raise
            if not self.allow_restart and len(self.contents) > 1:
                raise ModelError(f"{e} (no fallback: the chat already has turns, and it may not start again)",
                                 retryable=False, kind=e.kind) from e
            self.cfg = RoleConfig(alt, self.cfg.effort, self.cfg.max_tokens)
            self._config = build_config(self._types, self.cfg, system=self._system, tools=self._tools)
            self.contents = self.contents[:1]  # signatures are per model: start again from the question
            self._names.clear()
            response = _call(self._client, alt, self.contents, self._config, deadline=self.deadline)
        reply, content = parse_reply(response, self.cfg.model)
        if content is not None:
            self.contents.append(content)  # unchanged: keeps thought signatures
        return reply

    def add_tool_results(self, results: list[ToolResult]) -> None:
        t = self._types
        parts = []
        for r in results:
            payload = {"error": r.output.get("error")} if r.is_error else {"result": json.loads(r.text())}
            part = t.Part.from_function_response(name=r.name, response=payload)
            if part.function_response is not None and r.call_id and not r.call_id.startswith("call_"):
                part.function_response.id = r.call_id
            parts.append(part)
        self.contents.append(t.Content(role="user", parts=parts))


class GeminiProvider:
    name = "GEMINI"

    def __init__(self, client=None):
        if client is None:
            from google import genai

            key = settings().get("GEMINI_API_KEY")
            if not key:
                raise ModelError("GEMINI_API_KEY is not set", kind="config")
            client = genai.Client(api_key=key)
        self._client = client

    def role(self, role: str) -> RoleConfig:
        s = settings()
        key = role.upper()
        model = s.get(f"GEMINI_MODEL_{key}") or ROLE_MODELS.get(role) or s.get("GEMINI_MODEL") or DEFAULT_MODEL
        thinking = s.get(f"GEMINI_THINKING_{key}") or ROLE_THINKING.get(role, "low")
        return RoleConfig(model, thinking, MAX_TOKENS[role])

    def chat(self, role: str, *, system: list[str], tools: list[dict], user: str) -> GeminiChat:
        return GeminiChat(self._client, self.role(role), system, tools, user)

    def structured(self, role: str, *, system: list[str], user: str, schema: dict) -> tuple[dict, ModelReply]:
        from google.genai import types

        cfg = self.role(role)
        config = build_config(types, cfg, system=system, tools=[], output_schema=schema)
        try:
            response = _call(self._client, cfg.model, user, config)
        except ModelError as e:
            alt = fallback_model(cfg.model)
            if e.kind != "server" or alt is None:
                raise
            cfg = RoleConfig(alt, cfg.effort, cfg.max_tokens)
            config = build_config(types, cfg, system=system, tools=[], output_schema=schema)
            response = _call(self._client, alt, user, config)
        reply, _ = parse_reply(response, cfg.model)
        if reply.stop != "end":
            raise ModelError(f"structured output stopped with '{reply.stop}'")
        try:
            return json.loads(reply.text), reply
        except json.JSONDecodeError as e:
            raise ModelError("structured output was not valid JSON") from e
