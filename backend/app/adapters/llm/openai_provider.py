"""OpenAI and Azure OpenAI chat-completion providers.

Both services expose the same chat-completions contract, so one implementation
covers them and the subclass only supplies a differently-configured client. That
keeps the Azure path -- the one enterprises actually deploy -- on exactly the
same code path as the one used during development.
"""

from __future__ import annotations

import json
import time
from typing import Any

from app.adapters.llm.base import LLMMessage, LLMProvider, LLMResponse, ToolCall, ToolSpec
from app.core.config import settings
from app.core.exceptions import LLMError
from app.core.logging import get_logger

logger = get_logger(__name__)


def _to_openai_message(message: LLMMessage) -> dict[str, Any]:
    """Render one turn in OpenAI's wire shape.

    Assistant turns that requested tools must replay those requests verbatim,
    and each tool result must carry the id of the call it answers -- otherwise
    the API rejects the conversation as inconsistent.
    """
    if message.role == "tool":
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id or "",
            "content": message.content,
        }
    payload: dict[str, Any] = {"role": message.role, "content": message.content or None}
    if message.tool_calls:
        payload["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }
            for call in message.tool_calls
        ]
    return payload


def _from_openai_tool_calls(message: Any) -> list[ToolCall]:
    """Normalise the tool calls on a completion, tolerating malformed arguments.

    A model can emit arguments that are not valid JSON. Dropping the call would
    hide the request; passing empty arguments lets the tool layer report a
    specific error the model can correct on its next turn.
    """
    calls: list[ToolCall] = []
    for raw in getattr(message, "tool_calls", None) or []:
        function = getattr(raw, "function", None)
        if function is None:
            continue
        try:
            arguments = json.loads(getattr(function, "arguments", "") or "{}")
        except (TypeError, ValueError):
            logger.warning(
                "tool_call_arguments_unparseable",
                extra={"tool": getattr(function, "name", "?")},
            )
            arguments = {}
        calls.append(
            ToolCall(
                id=getattr(raw, "id", "") or "",
                name=getattr(function, "name", "") or "",
                arguments=arguments if isinstance(arguments, dict) else {},
            )
        )
    return calls


class OpenAIProvider(LLMProvider):
    """Chat completions against the OpenAI API."""

    name = "openai"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ) -> None:
        self._api_key = api_key or settings.openai_api_key
        self._model = model or settings.llm_model
        self._base_url = base_url or settings.openai_base_url
        self._client: Any = None

    # -- client ------------------------------------------------------------- #

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key:
            raise LLMError("No OpenAI API key configured. Set OPENAI_API_KEY.")
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise LLMError("The openai package is not installed.") from exc

        kwargs: dict[str, Any] = {
            "api_key": self._api_key,
            "timeout": settings.llm_timeout_seconds,
        }
        if self._base_url:
            kwargs["base_url"] = self._base_url
        self._client = OpenAI(**kwargs)
        return self._client

    # -- provider API -------------------------------------------------------- #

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

        request: dict[str, Any] = {
            "model": self._model,
            "messages": [_to_openai_message(m) for m in messages],
            "temperature": temperature if temperature is not None else settings.llm_temperature,
            "max_tokens": max_tokens or settings.llm_max_tokens,
        }
        if json_mode and self.supports_json_mode:
            request["response_format"] = {"type": "json_object"}
        if tools:
            request["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.json_schema(),
                    },
                }
                for spec in tools
            ]

        try:
            completion = client.chat.completions.create(**request)
        except Exception as exc:
            logger.error("llm_request_failed", extra={"provider": self.name, "error": str(exc)})
            raise LLMError(f"{self.name} request failed: {exc}") from exc

        choice = completion.choices[0]
        usage = getattr(completion, "usage", None)
        return LLMResponse(
            content=choice.message.content or "",
            tool_calls=_from_openai_tool_calls(choice.message),
            model=getattr(completion, "model", self._model),
            provider=self.name,
            tokens_used=getattr(usage, "total_tokens", 0) if usage else 0,
            latency_ms=int((time.perf_counter() - started) * 1000),
            finish_reason=getattr(choice, "finish_reason", "stop") or "stop",
        )

    def health(self) -> dict[str, object]:
        if not self._api_key:
            return {
                "provider": self.name,
                "model": self._model,
                "healthy": False,
                "detail": "No API key configured.",
            }
        try:
            self._get_client().models.list()
            return {
                "provider": self.name,
                "model": self._model,
                "healthy": True,
                "detail": "Reachable.",
            }
        except Exception as exc:
            return {
                "provider": self.name,
                "model": self._model,
                "healthy": False,
                "detail": str(exc),
            }

    @property
    def supports_tools(self) -> bool:
        return True

    @property
    def supports_json_mode(self) -> bool:
        return True


class AzureOpenAIProvider(OpenAIProvider):
    """Chat completions against an Azure OpenAI deployment.

    Azure addresses a *deployment name* rather than a model name, so `_model`
    carries the deployment throughout.
    """

    name = "azure_openai"

    def __init__(
        self,
        api_key: str | None = None,
        endpoint: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
    ) -> None:
        super().__init__(api_key=api_key or settings.azure_openai_api_key)
        self._endpoint = endpoint or settings.azure_openai_endpoint
        self._model = deployment or settings.azure_openai_deployment or settings.llm_model
        self._api_version = api_version or settings.azure_openai_api_version

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not (self._api_key and self._endpoint):
            raise LLMError(
                "Azure OpenAI requires AZURE_OPENAI_API_KEY and AZURE_OPENAI_ENDPOINT."
            )
        try:
            from openai import AzureOpenAI
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise LLMError("The openai package is not installed.") from exc

        self._client = AzureOpenAI(
            api_key=self._api_key,
            azure_endpoint=self._endpoint,
            api_version=self._api_version,
            timeout=settings.llm_timeout_seconds,
        )
        return self._client

    def health(self) -> dict[str, object]:
        healthy = bool(self._api_key and self._endpoint)
        return {
            "provider": self.name,
            "model": self._model,
            "healthy": healthy,
            "detail": self._endpoint or "No endpoint configured.",
        }
