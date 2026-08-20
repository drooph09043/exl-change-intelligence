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
class ToolParameter:
    """One argument a tool accepts."""

    name: str
    type: str  # string | integer | number | boolean
    description: str
    required: bool = True
    enum: list[str] | None = None


@dataclass(slots=True)
class ToolSpec:
    """A capability offered to the model.

    Providers describe tools in their own dialects -- OpenAI nests a JSON
    Schema under `function`, Anthropic puts it in `input_schema` -- so tools are
    declared once in this neutral shape and translated per adapter.
    """

    name: str
    description: str
    parameters: list[ToolParameter] = field(default_factory=list)

    def json_schema(self) -> dict[str, Any]:
        """Render the arguments as a JSON Schema object."""
        properties: dict[str, Any] = {}
        for parameter in self.parameters:
            schema: dict[str, Any] = {
                "type": parameter.type,
                "description": parameter.description,
            }
            if parameter.enum:
                schema["enum"] = parameter.enum
            properties[parameter.name] = schema
        return {
            "type": "object",
            "properties": properties,
            "required": [p.name for p in self.parameters if p.required],
        }


@dataclass(slots=True)
class ToolCall:
    """The model asking for a tool to be run."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LLMMessage:
    """One turn in a chat completion request.

    A turn carries either text or tool activity: an assistant turn requesting
    calls (`tool_calls`), or a tool turn returning one result (`tool_call_id`
    plus the result in `content`).
    """

    role: str  # system | user | assistant | tool
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


@dataclass(slots=True)
class LLMResponse:
    """Normalised completion result, independent of provider."""

    content: str
    model: str
    provider: str
    tokens_used: int = 0
    latency_ms: int = 0
    finish_reason: str = "stop"
    #: Tools the model wants run before it can answer. Non-empty means the
    #: caller must execute them and continue the conversation, not reply.
    tool_calls: list[ToolCall] = field(default_factory=list)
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
        tools: list[ToolSpec] | None = None,
    ) -> LLMResponse:
        """Run a chat completion and return the normalised response.

        Args:
            messages: Conversation so far, including any tool results.
            temperature: Sampling temperature; provider default when `None`.
            max_tokens: Output ceiling; provider default when `None`.
            json_mode: Ask for syntactically valid JSON, where supported.
            tools: Capabilities the model may call. When the response carries
                `tool_calls`, the caller runs them and calls again with the
                results appended.
        """

    @abstractmethod
    def health(self) -> dict[str, object]:
        """Return `{provider, model, healthy, detail}`."""

    @property
    def supports_json_mode(self) -> bool:
        """Whether the provider can guarantee syntactically valid JSON output."""
        return False

    @property
    def supports_tools(self) -> bool:
        """Whether the provider can select and call tools."""
        return False
