"""Model provider adapter. MODEL_PROVIDER = ANTHROPIC (default) or GEMINI. See base.py."""
from functools import lru_cache

from app.config import settings
from app.llm.base import ModelError, ModelReply, Provider, ToolCallRequest, ToolResult, Usage  # noqa: F401


def provider_name() -> str:
    return (settings().get("MODEL_PROVIDER") or "ANTHROPIC").strip().upper()


@lru_cache
def get_provider() -> Provider:
    name = provider_name()
    try:
        if name == "ANTHROPIC":
            from app.llm.anthropic_provider import AnthropicProvider

            return AnthropicProvider()
        if name == "GEMINI":
            from app.llm.gemini_provider import GeminiProvider

            return GeminiProvider()
    except ModelError:
        raise
    except Exception as error:  # for example no API key in the environment; the message has no key value
        raise ModelError(f"{name} provider is not configured ({type(error).__name__})", kind="config") from error
    raise ModelError(f"MODEL_PROVIDER must be ANTHROPIC or GEMINI, not '{name}'", kind="config")


class LazyProvider:
    """Builds the provider on first use, so a missing key fails only the request that needs a model."""
    name = "lazy"

    def __getattr__(self, attr):
        return getattr(get_provider(), attr)

    def chat(self, role, **kw):
        return get_provider().chat(role, **kw)

    def structured(self, role, **kw):
        return get_provider().structured(role, **kw)
