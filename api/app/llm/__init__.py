"""Model provider adapter. MODEL_PROVIDER = ANTHROPIC (default) or GEMINI. See base.py."""
from functools import lru_cache

from app.config import settings
from app.llm.base import ModelError, ModelReply, Provider, ToolCallRequest, ToolResult, Usage  # noqa: F401


def provider_name() -> str:
    return (settings().get("MODEL_PROVIDER") or "ANTHROPIC").strip().upper()


@lru_cache
def get_provider() -> Provider:
    name = provider_name()
    if name == "ANTHROPIC":
        from app.llm.anthropic_provider import AnthropicProvider

        return AnthropicProvider()
    if name == "GEMINI":
        from app.llm.gemini_provider import GeminiProvider

        return GeminiProvider()
    raise ModelError(f"MODEL_PROVIDER must be ANTHROPIC or GEMINI, not '{name}'", kind="config")
