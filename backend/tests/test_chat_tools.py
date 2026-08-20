"""The conversational agent's tools and the loop that drives them.

The loop is what makes this component an agent rather than a workflow: the
model chooses which tools to run and when it has enough, and each result
changes what it does next. These tests pin that behaviour with a scripted
provider, plus the two safety properties the design rests on -- the model
cannot write, and it cannot invent a citation.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.adapters.graph.factory import get_graph_store
from app.adapters.llm.base import LLMMessage, LLMProvider, LLMResponse, ToolCall, ToolSpec
from app.agents.base import AgentContext
from app.agents.chat_agent import MAX_TOOL_ITERATIONS, ChatAgent
from app.agents.tools import TOOL_SPECS, ChatTools
from app.core.config import get_settings
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store


@pytest.fixture(scope="module")
def wired() -> tuple[Any, Any]:
    """A populated catalog and graph, shared across the module."""
    catalog = get_catalog()
    store = get_graph_store()
    populate_graph_store(store, catalog)
    return catalog, store


@pytest.fixture
def tools(wired: tuple[Any, Any]) -> ChatTools:
    return ChatTools(*wired)


class ScriptedProvider(LLMProvider):
    """A provider that replays a fixed sequence of responses.

    Standing in for a hosted model keeps these tests deterministic and free,
    while still exercising the real loop: real dispatch, real engines, real
    citation building.
    """

    name = "scripted"

    def __init__(self, script: list[LLMResponse]) -> None:
        self.script = script
        self.calls: list[list[LLMMessage]] = []

    @property
    def supports_tools(self) -> bool:
        return True

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
        tools: list[ToolSpec] | None = None,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        if not self.script:
            return LLMResponse(content="done", model="scripted", provider=self.name)
        return self.script.pop(0)

    def health(self) -> dict[str, object]:
        return {"provider": self.name, "model": "scripted", "healthy": True}


def _tool_response(name: str, arguments: dict[str, Any], call_id: str = "c1") -> LLMResponse:
    return LLMResponse(
        content="",
        model="scripted",
        provider="scripted",
        tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)],
    )


def _agent(wired: tuple[Any, Any], provider: LLMProvider) -> ChatAgent:
    catalog, store = wired
    return ChatAgent(
        AgentContext(catalog=catalog, store=store, llm=provider, settings=get_settings())
    )


class TestToolsReadRealData:
    def test_search_finds_a_known_table(self, tools: ChatTools) -> None:
        assert tools.search_assets("customers")["total"] > 0

    def test_change_report_matches_the_reference_numbers(self, tools: ChatTools) -> None:
        """The tool must return engine output verbatim, not an approximation."""
        result = tools.run_change_report("v1", "v2")
        assert result["risk_score"] == 94.7
        assert result["risk_level"] == "critical"
        assert result["gate_decision"] == "rejected"
        assert result["impacted_count"] == 36

    def test_unknown_version_is_reported_not_raised(self, tools: ChatTools) -> None:
        result = tools.run_change_report("v1", "nope")
        assert "error" in result and "available" in result

    def test_unknown_asset_is_reported_not_raised(self, tools: ChatTools) -> None:
        assert "error" in tools.analyse_node_impact("no_such_asset")

    def test_results_are_capped(self, tools: ChatTools) -> None:
        """A broad question must not paste the whole graph into the context."""
        from app.agents.tools import MAX_RESULTS

        assert len(tools.search_assets("a")["assets"]) <= MAX_RESULTS


class TestTheModelCannotWrite:
    """The safety property the whole design rests on."""

    def test_proposing_writes_nothing(self, tools: ChatTools) -> None:
        from app.services.catalog_writer import CatalogWriter

        writer = CatalogWriter()
        draft = writer.create_draft("v2", version="tooltest")
        try:
            path = writer.schema_dir / f"{draft.version}.json"
            before = path.read_bytes()

            result = tools.propose_column_change(
                draft.version, "customers", "email", "drop"
            )

            assert result["proposal"] is True
            assert result["written"] is False
            assert path.read_bytes() == before, "a proposal must never touch disk"
        finally:
            writer.discard(draft.version)

    def test_a_published_version_is_refused(self, tools: ChatTools) -> None:
        result = tools.propose_column_change("v2", "customers", "email", "drop")
        assert "error" in result and "published" in result["error"]

    def test_a_proposal_carries_the_real_blast_radius(self, tools: ChatTools) -> None:
        from app.services.catalog_writer import CatalogWriter

        writer = CatalogWriter()
        draft = writer.create_draft("v2", version="tooltest2")
        try:
            result = tools.propose_column_change(
                draft.version, "customers", "email", "drop"
            )
            assert result["compared_against"] == "v2"
            assert result["impacted_count"] > 0
            assert result["risk_score"] is not None
        finally:
            writer.discard(draft.version)


class TestDispatchIsDefensive:
    """A model can hallucinate a tool name or an argument."""

    def test_unknown_tool(self, tools: ChatTools) -> None:
        assert "error" in tools.dispatch("drop_database", {})

    def test_bad_arguments(self, tools: ChatTools) -> None:
        assert "error" in tools.dispatch("search_assets", {"nonsense": True})

    def test_every_declared_tool_is_dispatchable(self, tools: ChatTools) -> None:
        """A declared tool the dispatcher cannot route is dead on arrival."""
        for spec in TOOL_SPECS:
            assert "Unknown tool" not in str(tools.dispatch(spec.name, {}).get("error", ""))


class TestTheAgentLoop:
    def test_the_model_drives_multiple_tools(self, wired: tuple[Any, Any]) -> None:
        """Search, then use the id it returned -- the model chose both steps."""
        catalog, store = wired
        asset_id = store.list_nodes(search="customers")[0].id
        provider = ScriptedProvider(
            [
                _tool_response("search_assets", {"query": "customers"}, "a"),
                _tool_response("analyse_node_impact", {"asset_id": asset_id}, "b"),
                LLMResponse(content="Three dashboards break.", model="s", provider="scripted"),
            ]
        )

        answer = _agent(wired, provider).answer("what breaks if I drop customers?")

        assert answer.answer == "Three dashboards break."
        assert len(provider.calls) == 3, "the loop must continue after each tool result"

    def test_citations_come_from_tool_results_not_model_text(
        self, wired: tuple[Any, Any]
    ) -> None:
        """Grounding must survive handing control to the model."""
        provider = ScriptedProvider(
            [
                _tool_response("search_assets", {"query": "customers"}),
                LLMResponse(
                    content="I consulted the `totally_made_up_asset` table.",
                    model="s",
                    provider="scripted",
                ),
            ]
        )

        answer = _agent(wired, provider).answer("tell me about customers")

        assert answer.citations, "a tool ran, so there should be evidence"
        assert all(c["asset_id"] != "totally_made_up_asset" for c in answer.citations)
        for citation in answer.citations:
            assert wired[1].get_node(citation["asset_id"]) is not None

    def test_the_loop_is_bounded(self, wired: tuple[Any, Any]) -> None:
        """A model that never settles must not loop forever."""
        provider = ScriptedProvider(
            [_tool_response("search_assets", {"query": "x"}) for _ in range(MAX_TOOL_ITERATIONS + 5)]
        )

        _agent(wired, provider).answer("go round in circles")

        assert len(provider.calls) == MAX_TOOL_ITERATIONS

    def test_a_broken_model_falls_back_rather_than_failing(
        self, wired: tuple[Any, Any]
    ) -> None:
        """Chat must always answer, even with an unreachable model."""

        class Exploding(ScriptedProvider):
            def complete(self, *args: Any, **kwargs: Any) -> LLMResponse:
                raise RuntimeError("upstream is down")

        answer = _agent(wired, Exploding([])).answer("what breaks if I remove customers.age?")

        assert answer.answer, "the deterministic path should have answered"

    def test_an_empty_model_reply_falls_back(self, wired: tuple[Any, Any]) -> None:
        provider = ScriptedProvider([LLMResponse(content="   ", model="s", provider="scripted")])

        answer = _agent(wired, provider).answer("what breaks if I remove customers.age?")

        assert answer.answer.strip()


class TestTheProposalReachesTheClient:
    """The agent's proposal has to survive the trip to the browser intact.

    A proposal the UI cannot render is a proposal the user cannot approve, and
    the whole propose-then-apply gate depends on them seeing it.
    """

    def test_a_proposal_is_returned_on_the_answer(self, wired: tuple[Any, Any]) -> None:
        from app.services.catalog_writer import CatalogWriter

        writer = CatalogWriter()
        draft = writer.create_draft("v2", version="chatprop")
        try:
            provider = ScriptedProvider(
                [
                    _tool_response(
                        "propose_column_change",
                        {
                            "version": draft.version,
                            "table": "customers",
                            "column": "email",
                            "action": "drop",
                        },
                    ),
                    LLMResponse(
                        content="Dropping it would break three assets.",
                        model="s",
                        provider="scripted",
                    ),
                ]
            )

            answer = _agent(wired, provider).answer(f"drop email from {draft.version}")

            assert answer.proposal is not None
            assert answer.proposal["written"] is False
            assert answer.proposal["version"] == draft.version
            assert answer.proposal["action"] == "drop"
            assert answer.proposal["impacted_count"] > 0
        finally:
            writer.discard(draft.version)

    def test_an_ordinary_answer_carries_no_proposal(self, wired: tuple[Any, Any]) -> None:
        provider = ScriptedProvider(
            [
                _tool_response("search_assets", {"query": "customers"}),
                LLMResponse(content="Here is the table.", model="s", provider="scripted"),
            ]
        )

        assert _agent(wired, provider).answer("show me customers").proposal is None

    def test_the_follow_ups_offer_to_apply(self, wired: tuple[Any, Any]) -> None:
        """A pending proposal should steer the conversation toward deciding."""
        from app.services.catalog_writer import CatalogWriter

        writer = CatalogWriter()
        draft = writer.create_draft("v2", version="chatprop2")
        try:
            provider = ScriptedProvider(
                [
                    _tool_response(
                        "propose_column_change",
                        {
                            "version": draft.version,
                            "table": "customers",
                            "column": "email",
                            "action": "drop",
                        },
                    ),
                    LLMResponse(content="Ready when you are.", model="s", provider="scripted"),
                ]
            )
            answer = _agent(wired, provider).answer(f"drop email from {draft.version}")
            assert any("apply" in q.lower() for q in answer.suggested_questions)
        finally:
            writer.discard(draft.version)
