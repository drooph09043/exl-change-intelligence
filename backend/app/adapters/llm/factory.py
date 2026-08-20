"""LLM provider selection with automatic degradation to the offline analyser.

Two safety properties matter here and both are handled in one place:

* **Startup** -- if a hosted provider is configured but unusable (missing key,
  bad endpoint), the platform logs the problem and runs on the offline analyser
  rather than failing to boot.
* **Runtime** -- `ResilientLLMProvider` wraps the hosted provider so a transient
  API failure mid-analysis degrades that one call instead of failing the whole
  change report. The response is still marked `is_offline=True`, so a degraded
  answer is never presented as model output.
"""

from __future__ import annotations

import threading

from app.adapters.llm.base import LLMMessage, LLMProvider, LLMResponse, ToolSpec
from app.adapters.llm.offline_provider import OfflineLLMProvider
from app.core.config import settings
from app.core.exceptions import LLMError
from app.core.logging import get_logger

logger = get_logger(__name__)

_provider: LLMProvider | None = None
_lock = threading.Lock()


class ResilientLLMProvider(LLMProvider):
    """Delegates to a hosted provider, falling back to the offline analyser."""

    def __init__(self, primary: LLMProvider, fallback: LLMProvider) -> None:
        self._primary = primary
        self._fallback = fallback
        self.name = primary.name

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
        tools: list[ToolSpec] | None = None,
    ) -> LLMResponse:
        try:
            return self._primary.complete(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
                tools=tools,
            )
        except LLMError as exc:
            logger.warning(
                "llm_fallback_to_offline",
                extra={"provider": self._primary.name, "error": str(exc)},
            )
            return self._fallback.complete(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
                tools=tools,
            )

    def health(self) -> dict[str, object]:
        health = dict(self._primary.health())
        health["fallback"] = "offline"
        return health

    @property
    def supports_json_mode(self) -> bool:
        return self._primary.supports_json_mode

    @property
    def supports_tools(self) -> bool:
        return self._primary.supports_tools


def create_llm_provider(provider_name: str | None = None) -> LLMProvider:
    """Instantiate a provider for the given name, without caching it."""
    selected = (provider_name or settings.llm_provider).lower()
    offline = OfflineLLMProvider()

    if selected == "offline":
        return offline

    try:
        if selected == "openai":
            from app.adapters.llm.openai_provider import OpenAIProvider

            primary: LLMProvider = OpenAIProvider()
        elif selected == "azure_openai":
            from app.adapters.llm.openai_provider import AzureOpenAIProvider

            primary = AzureOpenAIProvider()
        elif selected == "anthropic":
            from app.adapters.llm.anthropic_provider import AnthropicProvider

            primary = AnthropicProvider()
        else:
            logger.warning("unknown_llm_provider", extra={"provider": selected})
            return offline
    except Exception as exc:  # pragma: no cover - import/config guard
        logger.error("llm_provider_init_failed", extra={"provider": selected, "error": str(exc)})
        return offline

    if not primary.health().get("healthy"):
        logger.warning(
            "llm_provider_unhealthy_using_offline",
            extra={"provider": selected, "detail": primary.health().get("detail")},
        )
        return offline

    logger.info("llm_provider_ready", extra={"provider": selected, "model": settings.llm_model})
    return ResilientLLMProvider(primary, offline)


def get_llm_provider() -> LLMProvider:
    """Return the process-wide provider, creating it on first use."""
    global _provider
    if _provider is None:
        with _lock:
            if _provider is None:
                _provider = create_llm_provider()
    return _provider


def reset_llm_provider() -> None:
    """Forget the cached provider. Used by tests and settings changes."""
    global _provider
    with _lock:
        _provider = None
