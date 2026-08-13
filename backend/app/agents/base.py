"""Common foundation for every agent in the platform.

Three guarantees are implemented here once, so no individual agent has to get
them right:

1. **The language model is optional.** `_complete_json` returns its caller's
   deterministic `fallback` on *any* failure -- no key configured, network
   error, timeout, or malformed JSON. An agent's numbers, SQL and asset lists
   always come from the deterministic engines; the model only enriches prose.
2. **Every execution is traced.** `_step` times the work, records an
   `AgentTraceEntry` with a real `duration_ms`, and converts an unexpected
   exception into a failed trace entry plus a recorded error rather than an
   aborted request.
3. **Dependencies are injected.** Agents receive an `AgentContext` and never
   reach for a singleton, which is what makes them testable in isolation.
"""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Iterator

from app.adapters.cache.base import CacheStore
from app.adapters.cache.null_store import NullCacheStore
from app.adapters.graph.base import GraphStore
from app.adapters.llm.base import LLMMessage, LLMProvider, LLMResponse
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.enums import AgentName
from app.domain.models import AgentTraceEntry

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.agents.pipeline_state import PipelineState

logger = get_logger(__name__)

#: Markdown fences a hosted model may wrap JSON in despite being told not to.
_FENCE_PATTERN = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def parse_json_response(text: str) -> dict[str, Any]:
    """Parse a model response that is supposed to be a single JSON object.

    Hosted models routinely wrap JSON in code fences or prefix it with a
    sentence, so this scans for the outermost balanced object rather than
    trusting the whole string.

    Args:
        text: Raw completion content.

    Returns:
        The decoded object.

    Raises:
        ValueError: When no JSON object can be recovered.
    """
    if not text or not text.strip():
        raise ValueError("Empty completion content.")

    cleaned = _FENCE_PATTERN.sub("", text.strip())
    try:
        direct = json.loads(cleaned)
    except json.JSONDecodeError:
        direct = None
    if isinstance(direct, dict):
        return direct

    start = cleaned.find("{")
    if start == -1:
        raise ValueError("Completion contained no JSON object.")

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(cleaned)):
        char = cleaned[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                candidate = json.loads(cleaned[start : index + 1])
                if not isinstance(candidate, dict):
                    raise ValueError("Completion JSON was not an object.")
                return candidate
    raise ValueError("Completion JSON object was never closed.")


@dataclass(slots=True)
class AgentContext:
    """Everything an agent needs to do its job, injected at construction.

    Attributes:
        catalog: Loaded metadata catalog.
        store: Populated lineage graph store.
        llm: Language provider; may be the deterministic offline analyser.
        settings: Runtime configuration.
        cache: Read-through cache; a no-op store when Redis is unconfigured,
            so agents built without one behave exactly as before it existed.
    """

    catalog: Catalog
    store: GraphStore
    llm: LLMProvider
    settings: Settings
    cache: CacheStore = field(default_factory=NullCacheStore)


@dataclass(slots=True)
class StepRecorder:
    """Mutable handle used inside `BaseAgent._step` to describe the work done.

    Attributes:
        summary: One-line description written into the trace entry.
        tokens: Token count, when the work involved a hosted model.
    """

    summary: str = ""
    tokens: int | None = None


class BaseAgent(ABC):
    """Base class for every agent in the change-analysis graph."""

    #: Stable identifier, used in traces, prompts and logs.
    name: AgentName

    def __init__(self, ctx: AgentContext) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected catalog, graph store, language provider and settings.
        """
        self._ctx = ctx
        self._last_response: LLMResponse | None = None

    # -- injected collaborators ---------------------------------------------- #

    @property
    def ctx(self) -> AgentContext:
        """The injected agent context."""
        return self._ctx

    @property
    def catalog(self) -> Catalog:
        """The loaded metadata catalog."""
        return self._ctx.catalog

    @property
    def store(self) -> GraphStore:
        """The lineage graph store."""
        return self._ctx.store

    @property
    def llm(self) -> LLMProvider:
        """The configured language provider."""
        return self._ctx.llm

    @property
    def settings(self) -> Settings:
        """Runtime settings."""
        return self._ctx.settings

    @property
    def cache(self) -> CacheStore:
        """The read-through cache (a no-op store when Redis is unconfigured)."""
        return self._ctx.cache

    @property
    def last_response(self) -> LLMResponse | None:
        """The most recent completion, or `None` if the last call failed."""
        return self._last_response

    @property
    def used_hosted_model(self) -> bool:
        """True when the last completion genuinely came from a hosted model."""
        return self._last_response is not None and not self._last_response.is_offline

    # -- contract ------------------------------------------------------------- #

    @abstractmethod
    def run(self, state: "PipelineState") -> "PipelineState":
        """Execute this agent against the shared pipeline state.

        Implementations mutate and return the same `state` object so the
        sequential and LangGraph execution paths behave identically.
        """

    # -- language model ------------------------------------------------------- #

    def _complete_json(
        self, system: str, user: str, *, fallback: dict[str, Any]
    ) -> dict[str, Any]:
        """Run a JSON completion, degrading to `fallback` on any failure.

        This is the single point where language-model output enters the
        pipeline, and it never raises. Keys missing or empty in the model's
        response keep their deterministic `fallback` value, so a partially
        successful completion still yields a well-formed object.

        Args:
            system: System prompt, from `app.agents.prompts.templates`.
            user: User message, typically a `build_context_block` payload.
            fallback: Deterministic result used when the model cannot be used.

        Returns:
            The merged narrative mapping. Never `None`, never partial.
        """
        self._last_response = None
        try:
            response = self.llm.complete(
                [
                    LLMMessage(role="system", content=system),
                    LLMMessage(role="user", content=user),
                ],
                temperature=self.settings.llm_temperature,
                max_tokens=self.settings.llm_max_tokens,
                json_mode=True,
            )
            self._last_response = response
            parsed = parse_json_response(response.content)
        except Exception as exc:  # noqa: BLE001 - degradation is the point
            logger.warning(
                "agent_llm_unavailable_using_fallback",
                extra={"agent": str(self.name), "error": str(exc)},
            )
            self._last_response = None
            return dict(fallback)

        merged = dict(fallback)
        for key, value in parsed.items():
            if value in (None, "", [], {}):
                continue
            merged[key] = value
        return merged

    # -- tracing --------------------------------------------------------------- #

    def _trace(
        self,
        summary: str,
        *,
        started: float,
        tokens: int | None = None,
        status: str = "completed",
        error: str | None = None,
    ) -> AgentTraceEntry:
        """Build the observability record for one agent execution.

        Args:
            summary: What the agent concluded, in one line.
            started: `time.perf_counter()` value captured before the work.
            tokens: Tokens consumed, when a hosted model was used.
            status: `completed`, `failed` or `skipped`.
            error: Failure message when `status` is not `completed`.

        Returns:
            A populated `AgentTraceEntry` with a real duration.
        """
        duration_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
        return AgentTraceEntry(
            agent=str(self.name),
            status=status,
            started_at=datetime.now(timezone.utc) - timedelta(milliseconds=duration_ms),
            duration_ms=duration_ms,
            summary=summary,
            tokens_used=tokens,
            error=error,
        )

    @contextmanager
    def _step(self, state: "PipelineState") -> Iterator[StepRecorder]:
        """Time an agent's work and append its trace entry to `state`.

        An exception inside the block is recorded on the state and converted
        into a failed trace entry: one broken agent degrades its section of the
        report rather than failing the whole analysis.

        Args:
            state: The pipeline state to record the trace on.

        Yields:
            A `StepRecorder` whose `summary` and `tokens` the block should set.
        """
        started = time.perf_counter()
        recorder = StepRecorder()
        try:
            yield recorder
        except Exception as exc:  # noqa: BLE001 - agents must not abort a run
            logger.exception("agent_failed", extra={"agent": str(self.name)})
            message = f"{self.name}: {exc}"
            state.errors.append(message)
            state.trace.append(
                self._trace(
                    recorder.summary or f"{self.name} failed",
                    started=started,
                    status="failed",
                    error=str(exc),
                )
            )
        else:
            tokens = recorder.tokens
            if tokens is None and self._last_response is not None:
                tokens = self._last_response.tokens_used or None
            state.trace.append(
                self._trace(recorder.summary, started=started, tokens=tokens)
            )

    # -- narrative helpers ------------------------------------------------------ #

    def _record_narrative(
        self, state: "PipelineState", narrative: dict[str, Any]
    ) -> None:
        """Store this agent's narrative JSON on the state for later agents."""
        state.narratives[str(self.name)] = narrative

    @property
    def _model_label(self) -> str | None:
        """Model identifier behind the last completion, if there was one."""
        return self._last_response.model if self._last_response else None
