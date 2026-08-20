"""Deterministic, dependency-free language provider.

This provider is what lets the platform run -- and demo -- with no API key, no
network and no cost, while producing output that is genuinely useful rather than
placeholder text.

It is *not* a language model and does not pretend to be one. It is a rule-based
narrative synthesiser: it reads the same `CONTEXT_JSON` payload the hosted
prompts carry, routes on the `TASK:` header, and composes analysis from the
structured facts the deterministic engines already computed. Because every claim
is derived from those facts, its output is grounded by construction -- it cannot
hallucinate an asset that is not in the context.

Every response it returns is flagged `is_offline=True`, and the API surfaces that
flag so the UI can label the text honestly as rule-generated rather than
model-generated. Configure `LLM_PROVIDER=openai|azure_openai|anthropic` with the
matching credentials to route the identical prompts to a hosted model instead.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from app.adapters.llm.base import LLMMessage, LLMProvider, LLMResponse, ToolCall, ToolSpec
from app.core.logging import get_logger

logger = get_logger(__name__)

_TASK_PATTERN = re.compile(r"^TASK:\s*(\w+)", re.MULTILINE)
_CONTEXT_PATTERN = re.compile(r"CONTEXT_JSON:\s*(\{.*)", re.DOTALL)


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    """`3 dashboards` / `1 dashboard`, with the count included."""
    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count} {word}"


def _join(items: list[str], conjunction: str = "and", limit: int = 4) -> str:
    """Human-readable list: 'a, b and c', truncated with '+N more'."""
    items = [i for i in items if i]
    if not items:
        return ""
    shown, remainder = items[:limit], len(items) - limit
    if len(shown) == 1:
        head = shown[0]
    else:
        head = f"{', '.join(shown[:-1])} {conjunction} {shown[-1]}"
    return f"{head} (+{remainder} more)" if remainder > 0 else head


class OfflineLLMProvider(LLMProvider):
    """Rule-based provider producing grounded analysis without a hosted model."""

    name = "offline"

    def __init__(self, model_label: str = "exl-rule-engine-v1") -> None:
        self._model = model_label
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "schema_agent": self._schema,
            "lineage_agent": self._lineage,
            "impact_agent": self._impact,
            "migration_agent": self._migration,
            "rollback_agent": self._rollback,
            "explanation_agent": self._explanation,
            "chat_agent": self._chat,
        }

    # -- provider API -------------------------------------------------------- #

    #: Keyword -> tool, in priority order. Deliberately crude: this exists so
    #: the agent loop is exercisable with no API key, not to imitate a model's
    #: judgement. A hosted provider chooses tools far better than this ever
    #: will, which is exactly why offline output is marked `is_offline`.
    #: Only tools whose arguments can be derived from the question alone are
    #: listed. `analyse_node_impact` and `query_lineage` need an asset id that
    #: only a prior search can supply, and `propose_column_change` needs a
    #: draft, table and action -- guessing any of those produces a call that
    #: fails. Those questions route to search instead, which is a useful first
    #: step and an honest one.
    _TOOL_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
        (
            ("risky", "risk score", "safe to ship", "change report", "deploy", "v1", "v2"),
            "run_change_report",
        ),
    )

    def _select_tool(
        self, messages: list[LLMMessage], tools: list[ToolSpec]
    ) -> ToolCall | None:
        """Pick one tool by keyword, or none when the question needs no data.

        Returns `None` once a tool result is already in the conversation, so
        the loop terminates after a single round rather than calling forever.
        """
        if any(m.role == "tool" for m in messages):
            return None

        question = " ".join(m.content for m in messages if m.role == "user").lower()
        if not question.strip():
            return None

        available = {spec.name for spec in tools}
        chosen = next(
            (
                name
                for keywords, name in self._TOOL_HINTS
                if name in available and any(k in question for k in keywords)
            ),
            None,
        )
        if chosen is None:
            chosen = "search_assets" if "search_assets" in available else None
        if chosen is None:
            return None

        return ToolCall(
            id="offline-1", name=chosen, arguments=self._offline_arguments(chosen, question)
        )

    @staticmethod
    def _offline_arguments(tool: str, question: str) -> dict[str, Any]:
        """Arguments for the chosen tool, derived from the question text."""
        words = [w.strip(" ?.,'\"") for w in question.split()]
        candidate = next(
            (w for w in words if "." in w and len(w) > 3),
            next((w for w in words if len(w) > 4 and w.isalpha()), ""),
        )
        if tool == "run_change_report":
            return {"from_version": "v1", "to_version": "v2"}
        return {"query": candidate or "customers"}

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
        tools: list[ToolSpec] | None = None,
    ) -> LLMResponse:
        started = time.perf_counter()

        if tools:
            selected = self._select_tool(messages, tools)
            if selected is not None:
                return LLMResponse(
                    content="",
                    model="offline-analyser",
                    provider=self.name,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    finish_reason="tool_calls",
                    tool_calls=[selected],
                    is_offline=True,
                )
        joined = "\n".join(m.content for m in messages)

        task_match = _TASK_PATTERN.search(joined)
        task = task_match.group(1) if task_match else "unknown"
        context = self._extract_context(joined)

        handler = self._handlers.get(task)
        if handler is None:
            payload: dict[str, Any] = {
                "answer": (
                    "This deployment is running without a hosted language model, "
                    "so only the deterministic analysis engines are available for "
                    "this request."
                )
            }
        else:
            try:
                payload = handler(context)
            except Exception:  # pragma: no cover - defensive
                logger.exception("offline_handler_failed", extra={"task": task})
                payload = {"answer": "The offline analyser could not process this request."}

        content = json.dumps(payload, indent=2, default=str)
        return LLMResponse(
            content=content,
            model=self._model,
            provider=self.name,
            tokens_used=0,
            latency_ms=int((time.perf_counter() - started) * 1000),
            is_offline=True,
        )

    def health(self) -> dict[str, object]:
        return {
            "provider": self.name,
            "model": self._model,
            "healthy": True,
            "detail": (
                "Deterministic rule-based analyser. No API key required; output is "
                "derived from the lineage graph and diff engine, not generated by a model."
            ),
        }

    @property
    def supports_json_mode(self) -> bool:
        return True

    # -- context extraction --------------------------------------------------- #

    @staticmethod
    def _extract_context(text: str) -> dict[str, Any]:
        """Pull the CONTEXT_JSON block out of the prompt.

        The block is the last thing in the prompt, but a trailing instruction can
        follow it, so we scan for the outermost balanced object rather than
        assuming the remainder of the string is valid JSON.
        """
        match = _CONTEXT_PATTERN.search(text)
        if not match:
            return {}
        blob = match.group(1)
        depth = 0
        for index, char in enumerate(blob):
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(blob[: index + 1])
                    except json.JSONDecodeError:
                        return {}
        return {}

    # -- task handlers -------------------------------------------------------- #

    def _schema(self, ctx: dict[str, Any]) -> dict[str, Any]:
        changes: list[dict[str, Any]] = ctx.get("changes", [])
        breaking = [c for c in changes if c.get("severity") == "breaking"]
        potential = [c for c in changes if c.get("severity") == "potentially_breaking"]
        renames = [c for c in changes if "renamed" in str(c.get("change_type", ""))]
        drops = [c for c in changes if c.get("change_type") == "column_removed"]
        type_changes = [c for c in changes if c.get("change_type") == "type_changed"]

        tables = sorted({c.get("table", "") for c in changes if c.get("table")})

        summary = (
            f"Version {ctx.get('from_version', '?')} to {ctx.get('to_version', '?')} carries "
            f"{_plural(len(changes), 'schema change')} across {_plural(len(tables), 'table')}, "
            f"of which {len(breaking)} are outright breaking and {len(potential)} are "
            f"conditionally breaking. "
        )
        if renames:
            summary += (
                f"The structurally significant part is {_plural(len(renames), 'rename')} — the "
                f"data survives, so this can ship without downtime if consumers are cut over "
                f"before the old names are retired."
            )
        elif drops:
            summary += (
                f"{_plural(len(drops), 'column')} are dropped outright, which is "
                f"irreversible once applied and demands a verified backfill path first."
            )
        else:
            summary += "The change set is predominantly additive and low-friction."

        highlights: list[str] = []
        for change in (breaking + potential)[:5]:
            target = change.get("column") and f"{change.get('table')}.{change.get('column')}"
            highlights.append(
                f"{str(change.get('change_type', '')).replace('_', ' ')} on "
                f"{target or change.get('table')}"
                + (
                    f" ({change.get('old_value')} → {change.get('new_value')})"
                    if change.get("old_value") is not None
                    and change.get("new_value") is not None
                    else ""
                )
            )

        hidden: list[str] = []
        for change in type_changes:
            if change.get("severity") != "breaking":
                hidden.append(
                    f"The type change on {change.get('table')}.{change.get('column')} "
                    f"({change.get('old_value')} → {change.get('new_value')}) is compatible at "
                    f"the database level, but downstream warehouses and BI extracts that "
                    f"mirror the column type will need widening too, or loads will silently "
                    f"truncate."
                )
        for change in changes:
            if change.get("change_type") == "nullability_changed" and change.get(
                "new_value"
            ) == "NOT NULL":
                hidden.append(
                    f"Tightening {change.get('table')}.{change.get('column')} to NOT NULL looks "
                    f"like a data-quality improvement, but it fails at apply time if a single "
                    f"historical row holds NULL — validate before, not during, the deploy."
                )
            if change.get("change_type") == "column_added" and change.get(
                "severity"
            ) == "potentially_breaking":
                hidden.append(
                    f"{change.get('table')}.{change.get('column')} is added NOT NULL with no "
                    f"default, so every existing INSERT that omits it starts failing the "
                    f"moment the constraint lands."
                )
        for change in renames:
            hidden.append(
                f"The {change.get('table')}.{change.get('old_value')} → "
                f"{change.get('new_value')} rename was inferred, not declared. If it is "
                f"actually an unrelated drop-and-add, the migration would copy semantically "
                f"wrong data — confirm intent with the owning team before executing."
            )

        confidences = [
            c.get("rename_confidence") for c in changes if c.get("rename_confidence") is not None
        ]
        confidence = round(sum(confidences) / len(confidences), 2) if confidences else 0.95

        return {
            "summary": summary,
            "highlights": highlights or ["No breaking changes detected in this version bump."],
            "hidden_dangers": hidden[:5] or ["No non-obvious hazards identified."],
            "confidence": confidence,
        }

    def _lineage(self, ctx: dict[str, Any]) -> dict[str, Any]:
        assets: list[dict[str, Any]] = ctx.get("impacted_assets", [])
        by_type: dict[str, list[str]] = {}
        domains: set[str] = set()
        max_depth = 0
        for asset in assets:
            node = asset.get("node", {})
            by_type.setdefault(node.get("asset_type", "unknown"), []).append(
                node.get("name", node.get("id", "?"))
            )
            if node.get("domain"):
                domains.add(str(node["domain"]))
            max_depth = max(max_depth, int(asset.get("depth", 0)))

        composition = _join(
            [f"{_plural(len(names), kind.replace('_', ' '))}" for kind, names in sorted(by_type.items())]
        )
        summary = (
            f"The change propagates to {_plural(len(assets), 'downstream asset')} across "
            f"{_plural(max_depth, 'hop')} of lineage, comprising {composition or 'no consumers'}. "
            f"It crosses {_plural(len(domains), 'business domain')}"
            + (f" — {_join(sorted(domains))}." if domains else ".")
        )

        critical_paths: list[str] = []
        for asset in sorted(
            assets, key=lambda a: (-float(a.get("impact_score", 0)), a.get("depth", 0))
        )[:5]:
            path = asset.get("path", [])
            if len(path) > 1:
                readable = " → ".join(p.replace("column:", "").replace("table:", "") for p in path)
                critical_paths.append(readable)

        blind_spots: list[str] = []
        table_level = [
            a for a in assets if not a.get("node", {}).get("columns")
        ]
        if table_level:
            blind_spots.append(
                f"{_plural(len(table_level), 'asset')} are linked at table granularity only, so "
                f"column-level precision is unavailable — the true blast radius could be "
                f"narrower than reported for these."
            )
        if max_depth >= 3:
            blind_spots.append(
                f"Propagation reaches {max_depth} hops. Assets beyond hop 2 are frequently "
                f"owned by teams unaware they consume this data, so notification coverage is "
                f"the weak link rather than detection."
            )
        blind_spots.append(
            "Ad-hoc consumers — analyst notebooks, spreadsheet extracts and direct database "
            "reads — are not represented in the catalog and would not appear in this analysis."
        )

        return {
            "summary": summary,
            "critical_paths": critical_paths or ["No multi-hop propagation paths found."],
            "domains_affected": sorted(domains),
            "blind_spots": blind_spots,
        }

    def _impact(self, ctx: dict[str, Any]) -> dict[str, Any]:
        risk = ctx.get("risk", {})
        score = float(risk.get("score", 0))
        level = risk.get("level", "low")
        assets: list[dict[str, Any]] = ctx.get("impacted_assets", [])

        tier1 = [a for a in assets if a.get("node", {}).get("criticality") == "tier_1"]
        models = [a for a in assets if a.get("node", {}).get("asset_type") == "ml_model"]
        dashboards = [a for a in assets if a.get("node", {}).get("asset_type") == "dashboard"]
        apis = [a for a in assets if a.get("node", {}).get("asset_type") == "api"]
        pipelines = [a for a in assets if a.get("node", {}).get("asset_type") == "pipeline"]

        summary = (
            f"Scored {score:.0f}/100 ({str(level).upper()}), driven by "
            f"{_plural(len(tier1), 'tier-1 asset')} in the blast radius and "
            f"{_plural(int(ctx.get('breaking_change_count', 0)), 'breaking change')}. "
        )
        if models and apis:
            summary += (
                "The combination of production ML features and externally-consumed APIs is "
                "what pushes this above a routine schema edit — failures would surface to "
                "customers, not just internal dashboards."
            )
        elif models:
            summary += (
                "Production ML features are affected, so degradation would be silent: models "
                "keep scoring, just less accurately."
            )
        elif dashboards:
            summary += "Impact is concentrated in reporting, which fails loudly and recovers fast."
        else:
            summary += "Impact is contained within the data platform's own boundaries."

        failure_modes: list[dict[str, str]] = []
        for asset in sorted(
            assets, key=lambda a: -float(a.get("impact_score", 0))
        )[:8]:
            node = asset.get("node", {})
            asset_type = node.get("asset_type", "asset")
            name = node.get("name", node.get("id", "?"))
            triggers = _join(
                [t.replace("column:", "") for t in asset.get("triggering_changes", [])], limit=2
            )
            failure_modes.append(
                {
                    "asset": str(node.get("id", name)),
                    "failure": asset.get("failure_mode")
                    or f"{name} depends on {triggers} and would fail to resolve it.",
                    "detection": self._detection_for(str(asset_type)),
                }
            )

        revenue_assets = [
            a for a in assets
            if a.get("node", {}).get("domain") in {"sales", "finance", "revenue"}
        ]
        business_impact = (
            f"{_plural(len(tier1), 'tier-1 asset')} sit in the blast radius, including "
            f"{_join([a['node'].get('name', '') for a in tier1])}. "
            if tier1
            else "No tier-1 assets are directly affected. "
        )
        if revenue_assets:
            business_impact += (
                f"{_plural(len(revenue_assets), 'affected asset')} serve revenue and finance "
                f"reporting, so an undetected failure would surface as missing or wrong numbers "
                f"in commercial decision-making rather than as an obvious outage. "
            )
        if models:
            business_impact += (
                f"{_plural(len(models), 'production model')} lose a feature, which degrades "
                f"prediction quality silently — there is no error to alert on, only drift that "
                f"shows up weeks later in the business metric. "
            )
        if apis:
            business_impact += (
                f"{_plural(len(apis), 'API')} would return errors or null fields to their "
                f"consumers, making this externally visible."
            )

        return {
            "summary": summary,
            "agrees_with_score": True,
            "suggested_score": score,
            "failure_modes": failure_modes,
            "business_impact": business_impact.strip(),
        }

    @staticmethod
    def _detection_for(asset_type: str) -> str:
        return {
            "dashboard": "Visible on the next scheduled refresh as a broken tile or blank chart; "
            "typically reported by a business user rather than caught by monitoring.",
            "kpi": "The metric renders as null or zero; usually noticed only when someone "
            "questions the number.",
            "ml_model": "No error is raised. The feature becomes null or defaults, and quality "
            "degrades silently until model-performance monitoring flags drift.",
            "api": "Immediate 5xx responses or null fields in the payload; caught within minutes "
            "by API error-rate alerting.",
            "pipeline": "The next scheduled run fails at parse or execution time; caught by the "
            "orchestrator's task-failure alert.",
            "table": "Dependent queries fail with an unknown-column error at first execution.",
            "data_contract": "Contract validation fails at the next check, breaching the "
            "published SLA with consuming teams.",
            "report": "The report generates with missing sections or fails to build.",
        }.get(asset_type, "Detected when a dependent process next executes.")

    def _migration(self, ctx: dict[str, Any]) -> dict[str, Any]:
        plan = ctx.get("migration_plan", {})
        steps: list[dict[str, Any]] = plan.get("steps", [])
        owners: list[str] = ctx.get("affected_owners", [])
        window = plan.get("deprecation_window_days", 30)

        summary = (
            f"The plan uses the {plan.get('strategy', 'expand/contract')} pattern across "
            f"{_plural(len(steps), 'step')}, keeping old and new shapes live simultaneously so "
            f"that no consumer has to change at the same instant the database does. "
            f"Retirement of the old shape is deferred by {window} days, which converts a "
            f"coordinated big-bang cutover into independent per-team migrations."
        )

        sequencing_risks: list[str] = []
        contract_steps = [s for s in steps if s.get("phase") == "contract"]
        if contract_steps:
            sequencing_risks.append(
                f"The contract phase (step {contract_steps[0].get('order')}) is the irreversible "
                f"one. It must not execute until every consumer has been verified as migrated — "
                f"gate it on telemetry showing zero reads of the old column, not on a calendar date."
            )
        if any(s.get("phase") == "migrate" for s in steps):
            sequencing_risks.append(
                "The backfill must complete and be verified before any NOT NULL constraint is "
                "applied; applying the constraint against a partially backfilled table aborts "
                "the transaction and can hold locks on a hot table."
            )
        sequencing_risks.append(
            "Dual-write logic must ship to the application before the backfill starts, otherwise "
            "rows written during the backfill window land with the new column empty."
        )

        additional_steps: list[str] = [
            "Add a read-path metric on the deprecated column so the contract phase can be gated "
            "on observed traffic rather than assumption.",
            "Snapshot the affected tables immediately before the contract phase to guarantee a "
            "recovery point that does not depend on the rollback script.",
            "Run the migration against a production-sized clone first and record actual timings; "
            "the estimates in this plan are structural, not measured.",
        ]

        coordination = [
            f"{owner} — owns assets in the blast radius and must confirm cutover before the "
            f"contract phase." for owner in owners[:6]
        ] or ["No downstream owners identified in the catalog."]
        coordination.append(
            "Data governance must approve the change to any published data contract before the "
            "expand phase ships."
        )

        return {
            "summary": summary,
            "sequencing_risks": sequencing_risks,
            "additional_steps": additional_steps,
            "coordination": coordination,
            "confidence": 0.88,
        }

    def _rollback(self, ctx: dict[str, Any]) -> dict[str, Any]:
        plan = ctx.get("rollback_plan", {})
        has_drop = bool(ctx.get("has_destructive_changes"))

        summary = (
            "Every step before the contract phase is fully reversible because the original "
            "columns remain in place and populated; reversal is a matter of pointing consumers "
            "back at them. "
        )
        summary += (
            "Once the contract phase drops the old columns, rollback depends on backup "
            "restoration rather than schema manipulation, and becomes a recovery operation "
            "rather than a deployment operation."
            if has_drop
            else "No destructive operations are present, so the change is reversible throughout."
        )

        return {
            "summary": summary,
            "data_loss_risk": str(plan.get("data_loss_risk", "medium")),
            "point_of_no_return": plan.get("point_of_no_return")
            or "Execution of the contract phase, which drops the superseded columns.",
            "triggers": plan.get("triggers")
            or [
                "Error rate on any affected API exceeds 1% for 5 consecutive minutes.",
                "Any tier-1 pipeline fails two consecutive scheduled runs.",
                "A tier-1 dashboard reports null or zero for a previously populated KPI.",
                "Row counts in the backfilled column diverge from the source by more than 0.01%.",
            ],
            "gaps": [
                "Rows written by consumers during the incident window may exist only in the new "
                "column; rolling back the schema does not roll back that data.",
                "Downstream systems that already cached or exported the new shape (BI extracts, "
                "partner feeds) will not be reverted by this plan.",
                "ML models retrained on the new feature set would need explicit rollback to a "
                "prior model version — schema rollback alone does not restore prediction parity.",
            ],
        }

    def _explanation(self, ctx: dict[str, Any]) -> dict[str, Any]:
        risk = ctx.get("risk", {})
        score = float(risk.get("score", 0))
        level = str(risk.get("level", "low"))
        assets: list[dict[str, Any]] = ctx.get("impacted_assets", [])
        changes: list[dict[str, Any]] = ctx.get("changes", [])

        counts: dict[str, int] = {}
        for asset in assets:
            kind = asset.get("node", {}).get("asset_type", "asset")
            counts[kind] = counts.get(kind, 0) + 1

        hero = next(
            (c for c in changes if c.get("severity") == "breaking"),
            changes[0] if changes else {},
        )
        hero_target = (
            f"{hero.get('table')}.{hero.get('column')}" if hero.get("column") else hero.get("table")
        )
        breakdown = _join([f"{_plural(v, k.replace('_', ' '))}" for k, v in sorted(counts.items())])

        headline = (
            f"Changing {hero_target} would affect {_plural(len(assets), 'downstream system')} — "
            f"{level.upper()} risk ({score:.0f}/100)."
        )[:200]

        plain_english = (
            f"The team wants to change how customer data is stored — specifically "
            f"{str(hero.get('change_type', 'a change')).replace('_', ' ')} affecting "
            f"{hero_target}. That column is not used in only one place: "
            f"{_plural(len(assets), 'other system')} read it, either directly or through "
            f"something else that reads it. Those are {breakdown or 'not yet catalogued'}. "
            f"If the change ships as-is, each of those systems stops getting the data it "
            f"expects, and most of them will not announce that loudly — reports will show "
            f"blanks, and prediction models will quietly get worse rather than fail."
        )

        why_risky: list[str] = []
        for factor in sorted(
            risk.get("factors", []), key=lambda f: -float(f.get("contribution", 0))
        )[:5]:
            why_risky.append(f"{factor.get('name')}: {factor.get('description')}")
        if not why_risky:
            why_risky.append("No significant risk factors were triggered by this change.")

        recommended = [
            "Add the new column alongside the old one instead of replacing it, so nothing "
            "breaks on day one.",
            "Backfill the new column from existing data and verify the two agree before "
            "anything is switched over.",
            "Notify the owning teams of every affected system and give them a fixed window to "
            "migrate.",
            "Only remove the old column once monitoring confirms nothing is reading it any more.",
        ]
        if any(a.get("node", {}).get("asset_type") == "ml_model" for a in assets):
            recommended.insert(
                2,
                "Retrain and re-validate the affected prediction models against the new field "
                "before the old one disappears — their accuracy depends on it.",
            )

        tier1 = [a for a in assets if a.get("node", {}).get("criticality") == "tier_1"]
        business_impact = (
            f"{_plural(len(tier1), 'business-critical system')} would be affected"
            + (f", including {_join([a['node'].get('name', '') for a in tier1], limit=3)}. " if tier1 else ". ")
            + f"The commercial exposure is not the outage itself but the delay in noticing it: "
            f"reporting failures are typically found by the person reading the report, and model "
            f"degradation shows up in business metrics weeks later. Handled with the staged "
            f"migration described here, the same change carries near-zero customer impact and "
            f"costs a few days of coordination instead."
        )

        return {
            "headline": headline,
            "plain_english": plain_english,
            "why_risky": why_risky,
            "recommended_actions": recommended,
            "business_impact": business_impact,
        }

    def _chat(self, ctx: dict[str, Any]) -> dict[str, Any]:
        """Answer a catalog question from retrieved context.

        Intent is classified by keyword because the retrieval step has already
        done the hard work -- the context carries exactly the assets that matter,
        so the handler's job is to shape them into an answer.
        """
        question = str(ctx.get("question", "")).lower()
        assets: list[dict[str, Any]] = ctx.get("relevant_assets", [])
        impacted: list[dict[str, Any]] = ctx.get("impacted_assets", [])
        risk = ctx.get("risk") or {}
        focus = ctx.get("focus_asset")

        citations = [
            {
                "asset_id": a.get("id", ""),
                "reason": f"{a.get('asset_type', 'asset').replace('_', ' ').title()} "
                f"related to the question.",
            }
            for a in assets[:8]
        ]

        wants_breakage = any(
            k in question for k in ("break", "affect", "impact", "downstream", "depend", "remove", "delete", "drop", "rename")
        )
        wants_risk = any(k in question for k in ("risk", "risky", "danger", "safe", "score"))
        wants_migration = any(
            k in question for k in ("migrate", "migration", "how do i", "safely", "plan", "rollback")
        )

        if wants_breakage and impacted:
            grouped: dict[str, list[str]] = {}
            for asset in impacted:
                node = asset.get("node", {})
                grouped.setdefault(node.get("asset_type", "asset"), []).append(
                    f"**{node.get('name')}** ({node.get('criticality', 'tier_2').replace('_', ' ')}, "
                    f"hop {asset.get('depth')})"
                )
            lines = [
                f"**{_plural(len(impacted), 'asset')} would break"
                + (f" if `{focus}` changes." if focus else ".") + "**",
                "",
            ]
            for kind, names in sorted(grouped.items()):
                lines.append(f"- **{kind.replace('_', ' ').title()}** — {', '.join(names[:6])}")
            if risk:
                lines += [
                    "",
                    f"Overall risk is **{str(risk.get('level', '')).upper()}** "
                    f"({float(risk.get('score', 0)):.0f}/100), giving a deployment confidence of "
                    f"{float(risk.get('deployment_confidence', 0)):.0f}%.",
                ]
            answer = "\n".join(lines)
            suggested = [
                "How do I migrate this safely?",
                "Which teams do I need to notify?",
                "What does the rollback plan look like?",
            ]
        elif wants_risk and risk:
            factors = sorted(
                risk.get("factors", []), key=lambda f: -float(f.get("contribution", 0))
            )[:4]
            answer = "\n".join(
                [
                    f"This change scores **{float(risk.get('score', 0)):.0f}/100 "
                    f"({str(risk.get('level', '')).upper()})**. The score is driven by:",
                    "",
                    *[
                        f"- **{f.get('name')}** (+{float(f.get('contribution', 0)):.1f} points) — "
                        f"{f.get('description')}"
                        for f in factors
                    ],
                    "",
                    f"Deployment confidence is "
                    f"**{float(risk.get('deployment_confidence', 0)):.0f}%**.",
                ]
            )
            suggested = [
                "What breaks if I ship this anyway?",
                "How do I reduce the risk?",
                "Show me the migration plan.",
            ]
        elif wants_migration:
            answer = (
                "Use an **expand / migrate / contract** rollout so nothing has to change at the "
                "same moment the database does:\n\n"
                "1. **Expand** — add the new column alongside the old one. Both exist; nothing "
                "breaks.\n"
                "2. **Migrate** — backfill the new column from the old, dual-write both from the "
                "application, and reconcile the two until they agree.\n"
                "3. **Cut over** — move each downstream consumer to the new column on its own "
                "schedule, tracked per team.\n"
                "4. **Contract** — only after read telemetry shows zero traffic on the old "
                "column, drop it.\n\n"
                "The contract phase is the only irreversible step, which is why it is gated on "
                "observed traffic rather than a calendar date."
            )
            suggested = [
                "What is the rollback plan?",
                "How long should the deprecation window be?",
                "Which teams need to be notified?",
            ]
        elif assets:
            lines = [f"I found {_plural(len(assets), 'matching asset')} in the RetailX catalog:", ""]
            for asset in assets[:10]:
                lines.append(
                    f"- **{asset.get('name')}** — {asset.get('asset_type', '').replace('_', ' ')}"
                    + (f", owned by {asset.get('owner')}" if asset.get("owner") else "")
                    + (f". {asset.get('description')}" if asset.get("description") else "")
                )
            answer = "\n".join(lines)
            suggested = [
                "What breaks if I remove customers.age?",
                "Show me the lineage for this asset.",
                "Which dashboards depend on orders?",
            ]
        else:
            answer = (
                "I could not find anything in the RetailX catalog matching that question. Try "
                "naming a table, column, dashboard, API or model — for example "
                "*\"what breaks if I remove customers.age?\"*"
            )
            suggested = [
                "What breaks if I remove customers.age?",
                "Why is this deployment risky?",
                "How do I migrate safely?",
            ]

        return {"answer": answer, "citations": citations, "suggested_questions": suggested}
