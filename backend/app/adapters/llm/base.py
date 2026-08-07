"""Port definition for language-model providers.

Agents are written against `LLMProvider`, never against a vendor SDK, so the
model can be swapped (OpenAI -> Azure OpenAI -> Anthropic -> a local model) by
changing configuration alone. Prompts live in `app/agents/prompts`, keeping the
wire protocol and the prompt engineering independently reviewable.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class LLMMessage:
    """One turn in a chat completion request."""

    role: str  # system | user | assistant
    content: str


@dataclass(slots=True)
class LLMResponse:
    """Normalised completion result, independent of provider."""

    content: str
    model: str
    provider: str
    tokens_used: int = 0
    latency_ms: int = 0
    finish_reason: str = "stop"
    raw: dict[str, Any] = field(default_factory=dict)
    #: True when the text was produced by the deterministic offline provider
    #: rather than a hosted model. Surfaced in the UI so nothing is passed off
    #: as model output when it is not.
    is_offline: bool = False


class LLMProvider(ABC):
    """Chat-completion interface implemented by every model backend."""

    #: Stable identifier used in logs, traces and API responses.
    name: str = "base"

    @abstractmethod
    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        """Run a chat completion and return the normalised response."""

    @abstractmethod
    def health(self) -> dict[str, object]:
        """Return `{provider, model, healthy, detail}`."""

    @property
    def supports_json_mode(self) -> bool:
        """Whether the provider can guarantee syntactically valid JSON output."""
        return False
