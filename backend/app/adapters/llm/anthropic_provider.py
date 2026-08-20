"""Anthropic Claude chat provider.

Kept behind the same `LLMProvider` port as the OpenAI adapters. The notable
protocol difference is that Anthropic takes the system prompt as a top-level
parameter rather than as a message with `role="system"`, so the message list is
split before dispatch.
"""

from __future__ import annotations

import time
from typing import Any

from app.adapters.llm.base import LLMMessage, LLMProvider, LLMResponse, ToolCall, ToolSpec
from app.core.config import settings
from app.core.exceptions import LLMError
from app.core.logging import get_logger

logger = get_logger(__name__)


def _to_anthropic_turn(message: LLMMessage) -> dict[str, Any]:
    """Render one turn in Anthropic's wire shape.

    Anthropic models tool activity as content blocks rather than dedicated
    message fields: a request is a `tool_use` block on an assistant turn, and a
    result is a `tool_result` block on a *user* turn. Getting that mapping wrong
    is the usual reason a ported tool loop silently stops calling tools.
    """
    if message.role == "tool":
        return {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id or "",
                    "content": message.content,
                }
            ],
        }
    if message.tool_calls:
        blocks: list[dict[str, Any]] = []
        if message.content:
            blocks.append({"type": "text", "text": message.content})
        blocks.extend(
            {
                "type": "tool_use",
                "id": call.id,
                "name": call.name,
                "input": call.arguments,
            }
            for call in message.tool_calls
        )
        return {"role": "assistant", "content": blocks}
    return {"role": message.role, "content": message.content}


def _from_anthropic_tool_calls(response: Any) -> list[ToolCall]:
    """Pull `tool_use` blocks out of a response."""
    calls: list[ToolCall] = []
    for block in getattr(response, "content", None) or []:
        if getattr(block, "type", "") != "tool_use":
            continue
        raw = getattr(block, "input", None)
        calls.append(
            ToolCall(
                id=getattr(block, "id", "") or "",
                name=getattr(block, "name", "") or "",
                arguments=raw if isinstance(raw, dict) else {},
            )
        )
    return calls


class AnthropicProvider(LLMProvider):
    """Chat completions against the Anthropic Messages API."""

    name = "anthropic"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._api_key = api_key or settings.anthropic_api_key
        self._model = model or settings.llm_model
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key:
            raise LLMError("No Anthropic API key configured. Set ANTHROPIC_API_KEY.")
        try:
            from anthropic import Anthropic
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise LLMError(
                "The anthropic package is not installed. Run `pip install anthropic`."
            ) from exc
        self._client = Anthropic(api_key=self._api_key, timeout=settings.llm_timeout_seconds)
        return self._client

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
        tools: list[ToolSpec] | None = None,
    ) -> LLMResponse:
        client = self._get_client()
        started = time.perf_counter()

        system_parts = [m.content for m in messages if m.role == "system"]
        turns = [_to_anthropic_turn(m) for m in messages if m.role != "system"]
        if not turns:  # the API requires at least one non-system turn
            turns = [{"role": "user", "content": "Proceed."}]

        try:
            response = client.messages.create(
                model=self._model,
                system="\n\n".join(system_parts) or None,
                messages=turns,
                temperature=temperature if temperature is not None else settings.llm_temperature,
                max_tokens=max_tokens or settings.llm_max_tokens,
            )
        except Exception as exc:
            logger.error("llm_request_failed", extra={"provider": self.name, "error": str(exc)})
            raise LLMError(f"{self.name} request failed: {exc}") from exc

        text = "".join(
            block.text for block in response.content if getattr(block, "type", "") == "text"
        )
        usage = getattr(response, "usage", None)
        tokens = (
            getattr(usage, "input_tokens", 0) + getattr(usage, "output_tokens", 0) if usage else 0
        )
        return LLMResponse(
            content=text,
            tool_calls=_from_anthropic_tool_calls(response),
            model=getattr(response, "model", self._model),
            provider=self.name,
            tokens_used=tokens,
            latency_ms=int((time.perf_counter() - started) * 1000),
            finish_reason=getattr(response, "stop_reason", "stop") or "stop",
        )

    @property
    def supports_tools(self) -> bool:
        return True

    def health(self) -> dict[str, object]:
        return {
            "provider": self.name,
            "model": self._model,
            "healthy": bool(self._api_key),
            "detail": "API key configured." if self._api_key else "No API key configured.",
        }

    @property
    def supports_json_mode(self) -> bool:
        # Enforced by prompt instruction rather than a response_format parameter.
        return False
