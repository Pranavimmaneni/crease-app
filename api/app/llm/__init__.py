"""Model provider adapter. MODEL_PROVIDER = ANTHROPIC (default) or GEMINI. See base.py.
LLM_REPLAY = off | record | replay wraps the provider (replay.py). In replay mode no key is needed."""
from functools import lru_cache

from app.config import settings
from app.llm.base import ModelError, ModelReply, Provider, ToolCallRequest, ToolResult, Usage  # noqa: F401


def provider_name() -> str:
    return (settings().get("MODEL_PROVIDER") or "ANTHROPIC").strip().upper()


KEY_VARS = {"ANTHROPIC": "ANTHROPIC_API_KEY", "GEMINI": "GEMINI_API_KEY"}


def configured() -> bool:
    """True when the chosen provider has a key in the environment (the value is never read out).
    Replay mode needs no key."""
    from app.llm.replay import replay_mode

    if replay_mode() == "replay":
        return True
    var = KEY_VARS.get(provider_name())
    return bool(var and (settings().get(var) or "").strip())


@lru_cache
def get_provider() -> Provider:
    from app.llm.replay import ReplayProvider, replay_mode

    mode = replay_mode()
    if mode == "replay":
        return ReplayProvider("replay", roles=_roles_only(provider_name()))
    real = _real_provider()
    return ReplayProvider("record", real) if mode == "record" else real


def _roles_only(name: str):
    """A provider object with no client: it only answers role() (model names for logs). It never calls a model."""
    if name == "GEMINI":
        from app.llm.gemini_provider import GeminiProvider

        return GeminiProvider(client=object())
    from app.llm.anthropic_provider import AnthropicProvider

    return AnthropicProvider(client=object())


def _real_provider() -> Provider:
    name = provider_name()
    if name in KEY_VARS and not configured():  # fail clearly now, not with an SDK error at the first call
        raise ModelError(f"{name} provider is not configured (no {KEY_VARS[name]})", kind="config")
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
        # 'generate' is the Phase 1 model method: a provider never has it. Answer without building the provider,
        # so hasattr(model, "generate") works with no key.
        if attr == "generate" or attr.startswith("__"):
            raise AttributeError(attr)
        return getattr(get_provider(), attr)

    def chat(self, role, **kw):
        return get_provider().chat(role, **kw)

    def structured(self, role, **kw):
        return get_provider().structured(role, **kw)
