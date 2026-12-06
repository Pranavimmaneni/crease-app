"""Provider-neutral model interface (PRD v2 section 5: "Provider adapter").

MODEL_PROVIDER = ANTHROPIC (default) or GEMINI. The agents never import a provider SDK. They use:

    provider = get_provider()
    chat = provider.chat("stats", system=[stable_prefix, ...], tools=[tool.spec() ...], user="question")
    reply = chat.step()                    # one model turn
    chat.add_tool_results([ToolResult(call.id, call.name, result, is_error)])
    data = provider.structured("router", system=..., user=..., schema={...})

Each chat keeps the provider's own message history, so thinking blocks and Gemini thought
signatures go back to the model unchanged.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Protocol

ROLES = ("router", "stats", "stats_haiku", "rag", "gameplan", "gameplan_fallback", "player_plan", "auction_plan",
         "auction_plan_fallback", "auction_team")


class ModelError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, kind: str = "error"):
        super().__init__(message)
        self.retryable = retryable
        self.spent = None  # LoopResult of the turns before the error (app/llm/loop.py)
        self.kind = kind  # 'auth', 'rate_limit', 'bad_request', 'server', 'network', 'config', 'error'


@dataclass
class ToolCallRequest:
    id: str
    name: str
    input: dict


@dataclass
class ToolResult:
    call_id: str
    name: str
    output: dict
    is_error: bool = False

    def text(self) -> str:
        return json.dumps(self.output, default=str, separators=(",", ":"))


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens


@dataclass
class ModelReply:
    # 'end' (done), 'tool_use', 'max_tokens', 'refusal', 'pause' (send again to continue), 'other'
    stop: str
    text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""  # the model that served the turn (can differ after a server-side fallback)
    refusal_category: str | None = None
    request_id: str | None = None
    cost_usd: float = 0.0


@dataclass(frozen=True)
class RoleConfig:
    model: str
    effort: str | None = None  # None: do not send effort (models without the parameter)
    max_tokens: int = 16000


class Chat(Protocol):
    def step(self) -> ModelReply: ...

    def add_tool_results(self, results: list[ToolResult]) -> None: ...


class Provider(Protocol):
    name: str

    def role(self, role: str) -> RoleConfig: ...

    def chat(self, role: str, *, system: list[str], tools: list[dict], user: str) -> Chat: ...

    def structured(self, role: str, *, system: list[str], user: str, schema: dict) -> tuple[dict, ModelReply]: ...


# Prices in USD per million tokens: (input, output, cache read). Cache write = 1.25 x input.
PRICES = {
    "claude-haiku-4-5": (1.00, 5.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
}


# Long prompts: above this many prompt tokens (input + cache read + cache write) the whole request uses the second
# price card. Claude Haiku 5.5: $0.50 / $2.50 above 100K (cache read 0.1x input, write 1.25x).
LONG_PROMPT_PRICES = {
    "claude-haiku-5-5": (100_000, (0.50, 2.50, 0.05)),
}


def _prefix_match(table: dict, model: str):
    return next((v for k, v in sorted(table.items(), key=lambda kv: -len(kv[0])) if model.startswith(k)), None)


def cost_usd(model: str, usage: Usage) -> float:
    """Estimated cost for the daily spend cap. Unknown models count at the Opus 5.5 price (safe side)."""
    inp, out, cache_read = _prefix_match(PRICES, model) or PRICES["claude-opus-5-5"]
    long = _prefix_match(LONG_PROMPT_PRICES, model)
    if long is not None:
        prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
        if prompt > long[0]:
            inp, out, cache_read = long[1]
    return (usage.input_tokens * inp + usage.output_tokens * out + usage.cache_read_tokens * cache_read
            + usage.cache_write_tokens * inp * 1.25) / 1_000_000
