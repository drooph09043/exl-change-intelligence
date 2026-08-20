"""Chat agent: grounded natural-language Q&A over the RetailX catalog.

Unlike the pipeline agents, `ChatAgent` is not a step in the change-analysis
DAG -- it answers ad-hoc questions ("what breaks if I remove `age`?", "which
dashboards depend on orders?") against the same deterministic engines the rest
of the platform relies on.

Grounding happens in two stages, both independent of any language model:

1. **Entity resolution** -- scan the question for mentions of real graph nodes
   (bare column names like ``age``, qualified ones like ``customers.age``,
   table names, and multi-word asset names like ``Sales Dashboard``) and
   resolve them to lineage node ids.
2. **Retrieval** -- for a resolved entity and a "what breaks" style question,
   run `ImpactEngine.analyse_node` to get the *real* downstream blast radius,
   the same traversal the change-report pipeline uses. For a question about an
   in-flight change report, reuse that report's already-computed impact.

The language model, when available, is only asked to phrase the answer; the
citations returned to the caller are always built from the resolved nodes and
computed impact, never from anything the model said, so grounding holds even
when no LLM key is configured (or the model hallucinates a citation).
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from pydantic import BaseModel, Field

from app.agents.base import AgentContext, BaseAgent
from app.agents.impact_agent import serialise_risk
from app.agents.lineage_agent import serialise_impacted, serialise_node
from app.agents.pipeline_state import PipelineState
from app.agents.prompts.templates import build_context_block, system_prompt_for
from app.core.logging import get_logger
from app.domain.enums import AgentName, AssetType
from app.domain.models import AgentTraceEntry, ChangeReport, ImpactedAsset, LineageNode
from app.adapters.llm.base import LLMMessage
from app.agents.tools import TOOL_SPECS, ChatTools
from app.engines.impact_engine import ImpactEngine

logger = get_logger(__name__)

#: Traversal ceiling for a chat-triggered impact lookup.
MAX_CHAT_IMPACT_DEPTH = 10

#: Hard stop on the agent loop. A model that keeps calling tools without
#: converging must terminate: this is the stopping condition that separates a
#: bounded agent from a runaway one.
MAX_TOOL_ITERATIONS = 8

#: Briefing for the tool-using agent. It states the two invariants the rest of
#: the platform depends on -- the model never computes a number, and it never
#: writes -- because a model that believes otherwise will claim to have done
#: things it cannot do.
TOOL_AGENT_SYSTEM = """You are the change-intelligence assistant for a data platform. You answer
questions about a catalog of tables, columns, dashboards, KPIs, ML models,
APIs, pipelines and data contracts, and about proposed schema changes.

How to work:
- Use the tools to get facts. Do not answer from memory or assumption; if you
  have not looked something up, look it up.
- Start with search_assets when the user names something, then use the id it
  returns with the other tools.
- Call as many tools as you need, then answer. Prefer two accurate tool calls
  over one guess.

Two rules you must not break:
- Every number -- risk scores, impacted counts, severities -- comes from the
  tools. Never estimate, adjust or recompute one. Quote what the tool returned.
- You cannot change anything. propose_column_change only calculates what a
  change would do; it writes nothing. Present a proposal as something for the
  user to approve, and never claim to have applied it.
- Only drafts can be edited. If the user names a published version, do not
  quietly substitute a similarly-named draft: say plainly that the version they
  named is published and immutable, name the draft you are proposing against
  instead, and let them redirect you if it is the wrong one.

Answer in short markdown. Lead with the direct answer, then the evidence.
"""

#: Keywords that signal a "what breaks / what depends on this" question.
_BREAKAGE_KEYWORDS = (
    "break",
    "affect",
    "impact",
    "downstream",
    "depend",
    "remove",
    "delete",
    "drop",
    "rename",
    "change",
)

#: Keywords that signal a question about the risk score itself. Deliberately
#: excludes "safe" -- "how do I do this safely" is a migration-procedure
#: question, not a risk-score question, and the two would otherwise collide.
_RISK_KEYWORDS = ("risk", "risky", "danger", "score")

#: Keywords that signal a question about how to execute the change.
_MIGRATION_KEYWORDS = ("migrate", "migration", "safely", "plan", "rollback", "revert")

#: Preference order when several resolved entities tie on mention length --
#: lower is preferred. Columns and tables are the most common "what breaks if
#: I remove X" subjects, so they win ties over the higher-level assets that
#: merely happen to share a word with the question.
_TYPE_TIEBREAK: dict[AssetType, int] = {
    AssetType.COLUMN: 0,
    AssetType.TABLE: 1,
    AssetType.KPI: 2,
    AssetType.DASHBOARD: 3,
    AssetType.ML_MODEL: 3,
    AssetType.API: 3,
    AssetType.PIPELINE: 3,
    AssetType.DATA_CONTRACT: 3,
    AssetType.REPORT: 3,
}

#: Generic follow-ups offered when nothing more specific applies.
_DEFAULT_SUGGESTIONS = [
    "What breaks if I remove customers.age?",
    "Why is this deployment risky?",
    "How do I migrate safely?",
]


class ChatAnswer(BaseModel):
    """Result of one `ChatAgent.answer` call.

    Attributes:
        answer: Markdown-formatted answer text.
        citations: Grounding evidence, each `{asset_id, name, asset_type,
            reason}` -- built from resolved graph nodes and computed impact,
            never from language-model output.
        suggested_questions: Two to three natural follow-up questions.
        trace: Execution trace for this single call.
    """

    answer: str
    citations: list[dict[str, str]] = Field(default_factory=list)
    suggested_questions: list[str] = Field(default_factory=list)
    trace: list[AgentTraceEntry] = Field(default_factory=list)
    #: A column change the agent worked out but did not make. Present only when
    #: the model called `propose_column_change`. The UI renders it as a
    #: confirmation card; applying it is a separate request the user makes.
    proposal: dict[str, Any] | None = None
    #: True when no hosted model produced this answer -- the deterministic
    #: analyser did. Surfaced so a degraded answer is never mistaken for model
    #: output, and so a dead API key is visible rather than silent.
    is_offline: bool = False


def _ids_in(result: dict[str, Any]) -> list[str]:
    """Collect every asset id a tool result mentions, at any nesting level."""
    ids: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            candidate = value.get("id")
            if isinstance(candidate, str):
                ids.append(candidate)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(result)
    return ids


def _mention_candidates(node: LineageNode) -> list[str]:
    """Return the strings that would identify `node` if typed in a question.

    Longest match wins in `_resolve_entities`, so both the fully-qualified
    name (`customers.age`) and, for columns, the bare name (`age`) are
    offered -- a reader rarely types the qualified form.
    """
    candidates = [node.name]
    if node.asset_type is AssetType.COLUMN:
        column = node.metadata.get("column")
        if column:
            candidates.append(str(column))
    candidates.append(node.id)
    # De-duplicate while preserving order (longest-first isn't required here;
    # `_resolve_entities` re-sorts by match length).
    seen: dict[str, None] = {}
    for candidate in candidates:
        if candidate:
            seen.setdefault(candidate, None)
    return list(seen)


def _mention_pattern(candidate: str) -> re.Pattern[str]:
    """Compile a whole-word, case-insensitive pattern for one candidate string."""
    return re.compile(r"\b" + re.escape(candidate) + r"\b", re.IGNORECASE)


class ChatAgent(BaseAgent):
    """Answers free-text questions about the catalog, grounded in the graph."""

    name = AgentName.CHAT

    def __init__(self, ctx: AgentContext, impact_engine: ImpactEngine | None = None) -> None:
        """Initialise the agent.

        Args:
            ctx: Injected agent context.
            impact_engine: Impact engine override, primarily for tests.
        """
        super().__init__(ctx)
        self._impact = impact_engine or ImpactEngine(ctx.store, ctx.catalog)

    # -- BaseAgent contract ------------------------------------------------- #

    def run(self, state: PipelineState) -> PipelineState:
        """No-op: `ChatAgent` is not a step in the change-analysis pipeline.

        It exists to satisfy `BaseAgent`'s abstract contract so it can share
        `_complete_json`, tracing and dependency injection with the other
        agents; real work happens in `answer`.
        """
        with self._step(state) as step:
            step.summary = "Chat agent does not participate in the analysis pipeline."
        return state

    # -- public API ----------------------------------------------------------- #

    def answer(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        report: ChangeReport | None = None,
    ) -> ChatAnswer:
        """Answer one question, grounded in the real lineage graph.

        Args:
            question: The user's question, free text.
            history: Prior turns as `[{"role": ..., "content": ...}]`, passed
                to the model for conversational context only.
            report: A change report currently in view, if any. Used to answer
                questions about a specific proposed change without having to
                re-resolve it from the question text.

        Returns:
            A fully-grounded `ChatAnswer`. Never raises: a failure inside the
            language model or the retrieval step degrades to a safe, on-topic
            answer with an empty citation list plus a failed trace entry.
        """
        started = time.perf_counter()
        offline = getattr(self._ctx.llm, "name", "") == "offline"
        question = (question or "").strip()
        if not question:
            return ChatAnswer(
                answer="Ask me something about the RetailX catalog -- a table, a "
                "column, a dashboard, an API, a model, or a proposed change.",
                citations=[],
                is_offline=offline,
                suggested_questions=list(_DEFAULT_SUGGESTIONS),
                trace=[
                    self._trace(
                        "Empty question received.", started=started, status="completed"
                    )
                ],
            )

        if self._ctx.llm.supports_tools:
            agentic = self._run_tool_loop(question, history=history, started=started)
            if agentic is not None:
                return agentic

        try:
            resolved = self._resolve_entities(question)
            focus = resolved[0] if resolved else None
            wants_breakage = self._matches(question, _BREAKAGE_KEYWORDS)
            wants_risk = self._matches(question, _RISK_KEYWORDS)
            wants_migration = self._matches(question, _MIGRATION_KEYWORDS)

            impacted: list[ImpactedAsset] = []
            if wants_breakage and focus is not None:
                impacted = self._impact.analyse_node(
                    focus.id, max_depth=MAX_CHAT_IMPACT_DEPTH
                )
            elif wants_breakage and report is not None:
                impacted = report.impacted_assets

            relevant = resolved or self._keyword_search(question)

            composed = self._compose_fallback(
                question=question,
                focus=focus,
                relevant=relevant,
                impacted=impacted,
                report=report,
                wants_breakage=wants_breakage,
                wants_risk=wants_risk,
                wants_migration=wants_migration,
            )

            # The composed answer above already classifies intent correctly
            # and names the resolved entity by its readable name; it is used
            # as-is unless a genuine hosted model is configured. The offline
            # analyser classifies intent with its own independent (and, for
            # phrases like "migrate ... safely", ambiguous) keyword rules, so
            # letting it always override would occasionally answer the wrong
            # question -- the same reasoning `ExplanationAgent` applies to its
            # narrative.
            narrative = composed
            if self.settings.llm_enabled:
                context = {
                    "question": question,
                    "history": history or [],
                    "focus_asset": focus.name if focus else None,
                    "relevant_assets": [serialise_node(n) for n in relevant],
                    "impacted_assets": [serialise_impacted(a) for a in impacted],
                    "risk": serialise_risk(report.risk) if report is not None else None,
                }
                enriched = self._complete_json(
                    system_prompt_for(str(self.name)),
                    build_context_block(context),
                    fallback=composed,
                )
                if self.used_hosted_model:
                    narrative = enriched

            answer_text = str(narrative.get("answer") or composed["answer"])
            suggested = [
                str(item)
                for item in (narrative.get("suggested_questions") or composed["suggested_questions"])
            ]
            citations = self._citations(relevant, impacted)

            tokens = self._last_response.tokens_used if self._last_response else None
            trace = [
                self._trace(
                    f"Answered '{question[:60]}' "
                    f"({len(citations)} citation(s), focus={focus.id if focus else 'none'}).",
                    started=started,
                    tokens=tokens,
                )
            ]
            return ChatAnswer(
                answer=answer_text,
                citations=citations,
                suggested_questions=suggested[:3],
                trace=trace,
                is_offline=offline,
            )
        except Exception as exc:  # noqa: BLE001 - a chat failure must not raise
            logger.exception("chat_agent_failed")
            trace = [
                self._trace(
                    "Chat agent failed.", started=started, status="failed", error=str(exc)
                )
            ]
            return ChatAnswer(
                answer=(
                    "Something went wrong answering that question. Try naming a "
                    "specific table, column, dashboard, API or model -- for example "
                    "*\"what breaks if I remove customers.age?\"*"
                ),
                is_offline=offline,
                citations=[],
                suggested_questions=list(_DEFAULT_SUGGESTIONS),
                trace=trace,
            )

    # -- entity resolution ------------------------------------------------------ #

    def _resolve_entities(self, question: str) -> list[LineageNode]:
        """Return graph nodes mentioned in `question`, most specific first."""
        scored: list[tuple[int, int, str, LineageNode]] = []
        for node in self.store.list_nodes():
            best = self._best_mention(node, question)
            if best is None:
                continue
            scored.append(
                (-len(best), _TYPE_TIEBREAK.get(node.asset_type, 5), node.id, node)
            )
        scored.sort(key=lambda item: item[:3])
        return [item[3] for item in scored]

    @staticmethod
    def _best_mention(node: LineageNode, question: str) -> str | None:
        """Return the longest candidate string of `node` found in `question`."""
        best: str | None = None
        for candidate in _mention_candidates(node):
            if _mention_pattern(candidate).search(question):
                if best is None or len(candidate) > len(best):
                    best = candidate
        return best

    def _keyword_search(self, question: str, *, limit: int = 8) -> list[LineageNode]:
        """Fall back to substring search when no exact mention resolved.

        Splits the question into content words and searches the catalog for
        each, so a question like "tell me about the churn model" still finds
        `model_customer_churn` even though its id and name were not typed
        verbatim.
        """
        stopwords = {
            "the", "a", "an", "is", "are", "what", "which", "who", "how",
            "does", "do", "if", "would", "will", "breaks", "break", "this",
            "that", "for", "about", "tell", "show", "me", "in", "of", "to",
            "and", "or", "on", "i", "remove", "delete", "change", "with",
        }
        words = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]+", question.lower())]
        found: dict[str, LineageNode] = {}
        for word in words:
            if word in stopwords or len(word) < 3:
                continue
            for node in self.store.list_nodes(search=word):
                found.setdefault(node.id, node)
            if len(found) >= limit:
                break
        return list(found.values())[:limit]

    @staticmethod
    def _matches(question: str, keywords: tuple[str, ...]) -> bool:
        """Case-insensitive substring keyword match."""
        lowered = question.lower()
        return any(keyword in lowered for keyword in keywords)

    # -- citations ---------------------------------------------------------------- #

    @staticmethod
    def _citations(
        relevant: list[LineageNode], impacted: list[ImpactedAsset]
    ) -> list[dict[str, str]]:
        """Build citations strictly from resolved nodes and computed impact."""
        seen: set[str] = set()
        citations: list[dict[str, str]] = []
        for node in relevant:
            if node.id in seen:
                continue
            seen.add(node.id)
            citations.append(
                {
                    "asset_id": node.id,
                    "name": node.name,
                    "asset_type": node.asset_type.value,
                    "reason": "Directly referenced in the question.",
                }
            )
        for asset in impacted:
            if asset.node.id in seen:
                continue
            seen.add(asset.node.id)
            citations.append(
                {
                    "asset_id": asset.node.id,
                    "name": asset.node.name,
                    "asset_type": asset.node.asset_type.value,
                    "reason": asset.failure_mode
                    or f"Depends on {', '.join(asset.triggering_changes) or 'the changed asset'}.",
                }
            )
        return citations[:12]

    # -- agent loop ------------------------------------------------------------ #

    def _run_tool_loop(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None,
        started: float,
    ) -> ChatAnswer | None:
        """Let the model drive: call tools, read results, decide when to stop.

        This is the agentic path. Unlike the pipeline agents -- which run in a
        fixed order and call engines directly -- the model chooses which tools
        to run and in what order, and each result changes what it does next.
        The loop is bounded by `MAX_TOOL_ITERATIONS`.

        Returns:
            A grounded answer, or `None` when the loop could not produce one,
            in which case the caller falls back to the deterministic path.
            Returning `None` rather than raising keeps the guarantee that chat
            always answers, even with a broken or unreachable model.
        """
        tools = ChatTools(self.catalog, self._ctx.store)
        messages: list[LLMMessage] = [LLMMessage(role="system", content=TOOL_AGENT_SYSTEM)]
        for turn in history or []:
            role = str(turn.get("role", "user"))
            if role in {"user", "assistant"}:
                messages.append(LLMMessage(role=role, content=str(turn.get("content", ""))))
        messages.append(LLMMessage(role="user", content=question))

        trace: list[AgentTraceEntry] = []
        used: list[str] = []
        cited_ids: list[str] = []
        proposal: dict[str, Any] | None = None

        for iteration in range(MAX_TOOL_ITERATIONS):
            try:
                response = self._ctx.llm.complete(messages, tools=TOOL_SPECS)
            except Exception as exc:  # noqa: BLE001 - degrade, never fail chat
                logger.warning("tool_loop_llm_failed", extra={"error": str(exc)})
                return None

            if not response.tool_calls:
                answer = (response.content or "").strip()
                if not answer:
                    return None
                trace.append(
                    self._trace(
                        f"Answered after {iteration} tool call(s): {', '.join(used) or 'none'}.",
                        started=started,
                        status="completed",
                    )
                )
                return ChatAnswer(
                    answer=answer,
                    citations=self._citations_for_ids(cited_ids),
                    suggested_questions=self._suggestions_for(proposal),
                    trace=trace,
                    proposal=proposal,
                    is_offline=False,
                )

            messages.append(
                LLMMessage(role="assistant", content=response.content or "", tool_calls=response.tool_calls)
            )
            for call in response.tool_calls:
                result = tools.dispatch(call.name, call.arguments)
                used.append(call.name)
                cited_ids.extend(_ids_in(result))
                if call.name == "propose_column_change" and result.get("proposal"):
                    proposal = result
                logger.info(
                    "chat_tool_called",
                    extra={"tool": call.name, "iteration": iteration, "ok": "error" not in result},
                )
                messages.append(
                    LLMMessage(
                        role="tool",
                        content=json.dumps(result, default=str)[:8000],
                        tool_call_id=call.id,
                        name=call.name,
                    )
                )

        # Ran out of iterations without the model settling on an answer.
        logger.warning("tool_loop_exhausted", extra={"tools_used": used})
        return None

    def _citations_for_ids(self, asset_ids: list[str]) -> list[dict[str, str]]:
        """Build citations from ids the tools returned, never from model text.

        This is what keeps grounding intact once a model is choosing what to
        look at: the answer is the model's, the evidence is the graph's.
        """
        seen: set[str] = set()
        citations: list[dict[str, str]] = []
        for asset_id in asset_ids:
            if asset_id in seen:
                continue
            node = self._ctx.store.get_node(asset_id)
            if node is None:
                continue
            seen.add(asset_id)
            citations.append(
                {
                    "asset_id": node.id,
                    "name": node.name,
                    "asset_type": node.asset_type.value,
                    "reason": "Returned by a lineage lookup for this question.",
                }
            )
        return citations[:12]

    @staticmethod
    def _suggestions_for(proposal: dict[str, Any] | None) -> list[str]:
        """Follow-ups, steered toward approving a pending proposal."""
        if proposal:
            return [
                "Apply this change",
                "What else would break?",
                "Show me a safer migration path",
            ]
        return list(_DEFAULT_SUGGESTIONS)

    # -- deterministic composition (used as fallback and as the base answer) ---- #

    def _compose_fallback(
        self,
        *,
        question: str,
        focus: LineageNode | None,
        relevant: list[LineageNode],
        impacted: list[ImpactedAsset],
        report: ChangeReport | None,
        wants_breakage: bool,
        wants_risk: bool,
        wants_migration: bool,
    ) -> dict[str, Any]:
        """Compose a grounded answer from the engines alone, no model involved."""
        if wants_breakage and impacted:
            return self._breakage_answer(focus, impacted, report)
        if wants_risk and report is not None:
            return self._risk_answer(report)
        if wants_migration:
            return self._migration_answer(report)
        if relevant:
            return self._catalog_answer(relevant)
        return {
            "answer": (
                "I could not find anything in the RetailX catalog matching that "
                "question. Try naming a table, column, dashboard, API or model -- "
                "for example *\"what breaks if I remove customers.age?\"*"
            ),
            "suggested_questions": list(_DEFAULT_SUGGESTIONS),
        }

    @staticmethod
    def _breakage_answer(
        focus: LineageNode | None,
        impacted: list[ImpactedAsset],
        report: ChangeReport | None,
    ) -> dict[str, Any]:
        grouped: dict[str, list[str]] = {}
        for asset in impacted:
            grouped.setdefault(asset.node.asset_type.value, []).append(
                f"**{asset.node.name}** ({asset.node.criticality.value.replace('_', ' ')}, "
                f"hop {asset.depth})"
            )

        subject = f"`{focus.name}`" if focus else "this change"
        lines = [f"**{len(impacted)} asset(s) would break if {subject} is removed.**", ""]
        for kind, names in sorted(grouped.items(), key=lambda kv: -len(kv[1])):
            lines.append(f"- **{kind.replace('_', ' ').title()}** -- {', '.join(names[:6])}")

        if report is not None and report.risk is not None:
            lines += [
                "",
                f"Overall risk for this change is **{report.risk.level.value.upper()}** "
                f"({report.risk.score:.0f}/100), giving a deployment confidence of "
                f"{report.risk.deployment_confidence:.0f}%.",
            ]

        return {
            "answer": "\n".join(lines),
            "suggested_questions": [
                "How do I migrate this safely?",
                "Which teams do I need to notify?",
                "What does the rollback plan look like?",
            ],
        }

    @staticmethod
    def _risk_answer(report: ChangeReport) -> dict[str, Any]:
        risk = report.risk
        factors = sorted(risk.factors, key=lambda f: -f.contribution)[:4]
        lines = [
            f"This change scores **{risk.score:.0f}/100 ({risk.level.value.upper()})**. "
            "The score is driven by:",
            "",
        ]
        lines += [
            f"- **{factor.name.replace('_', ' ')}** (+{factor.contribution:.1f} points) -- "
            f"{factor.description}"
            for factor in factors
        ]
        lines += [
            "",
            f"Deployment confidence is **{risk.deployment_confidence:.0f}%**.",
        ]
        return {
            "answer": "\n".join(lines),
            "suggested_questions": [
                "What breaks if I ship this anyway?",
                "How do I reduce the risk?",
                "Show me the migration plan.",
            ],
        }

    @staticmethod
    def _migration_answer(report: ChangeReport | None) -> dict[str, Any]:
        lines = [
            "Use an **expand / migrate / contract** rollout so nothing has to change "
            "at the same moment the database does:",
            "",
            "1. **Expand** -- add the new column alongside the old one. Both exist; "
            "nothing breaks.",
            "2. **Migrate** -- backfill the new column from the old, dual-write both "
            "from the application, and reconcile the two until they agree.",
            "3. **Cut over** -- move each downstream consumer to the new column on "
            "its own schedule, tracked per team.",
            "4. **Contract** -- only after read telemetry shows zero traffic on the "
            "old column, drop it.",
        ]
        if report is not None and report.migration_plan is not None:
            plan = report.migration_plan
            lines += [
                "",
                f"For this specific change, the generated plan uses the "
                f"**{plan.strategy}** pattern across {len(plan.steps)} step(s), with "
                f"a {plan.deprecation_window_days}-day deprecation window.",
            ]
        return {
            "answer": "\n".join(lines),
            "suggested_questions": [
                "What is the rollback plan?",
                "How long should the deprecation window be?",
                "Which teams need to be notified?",
            ],
        }

    @staticmethod
    def _catalog_answer(relevant: list[LineageNode]) -> dict[str, Any]:
        lines = [f"I found {len(relevant)} matching asset(s) in the RetailX catalog:", ""]
        for node in relevant[:10]:
            detail = f", owned by {node.owner}" if node.owner else ""
            description = f". {node.description}" if node.description else ""
            lines.append(
                f"- **{node.name}** -- {node.asset_type.value.replace('_', ' ')}{detail}"
                f"{description}"
            )
        return {
            "answer": "\n".join(lines),
            "suggested_questions": [
                "What breaks if I remove customers.age?",
                "Show me the lineage for this asset.",
                "Which dashboards depend on orders?",
            ],
        }
