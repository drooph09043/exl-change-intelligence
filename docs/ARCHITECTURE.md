# Architecture

This document describes the design of the EXL Change Intelligence Platform:
the layering, the ports-and-adapters rationale, the agent pipeline, the
six-factor risk model, and how data flows from a schema change to a deployment
decision. Read alongside `docs/BUILD_SPEC.md` (module signatures) and
`docs/CONTRACTS.md` (data formats + REST contract). For what of this is
actually built today, see `docs/BUILD_STATUS.md` — this document describes the
target architecture; the codebase is being assembled toward it by several
parallel workstreams.

## 1. Container diagram

```mermaid
flowchart TB
    Browser(["Browser"])

    subgraph Frontend["Frontend container — Vite + React 18 + TypeScript"]
        SPA["SPA<br/>React Router pages, TanStack Query,<br/>React Flow lineage canvas"]
    end

    subgraph Backend["Backend container — FastAPI"]
        API["API layer<br/>routers + deps"]
        Agents["Agent layer<br/>7 LangGraph-node agents"]
        Engines["Engine layer<br/>diff / impact / risk / gate /<br/>migration / rollback (deterministic)"]
        Services["Service layer<br/>catalog loader, graph builder,<br/>lineage service, bootstrap"]
    end

    subgraph Data["Data containers — swappable via ports"]
        DB[("Relational store<br/>SQLite (default) or PostgreSQL 16<br/>users, reports, deployments, audit, chat")]
        Graph[("Lineage graph store<br/>in-memory (default) or Neo4j 5 + APOC<br/>236 nodes / 691 edges")]
    end

    subgraph External["External — optional"]
        LLM{{"LLM provider<br/>offline (default, no key) or<br/>OpenAI / Azure OpenAI / Anthropic"}}
    end

    Meta[("metadata/*.json<br/>schemas, dashboards, models,<br/>apis, pipelines, contracts")]

    Browser -- HTTPS --> SPA
    SPA -- "/api/* (JSON + JWT)" --> API
    API --> Agents
    API --> Services
    Agents --> Engines
    Agents -- "LLMProvider port" --> LLM
    Engines -- "GraphStore port" --> Graph
    Services -- "GraphStore port" --> Graph
    Services --> Meta
    API --> DB
```

Two edges in this diagram are ports, not hard dependencies: `Engines/Services
→ Graph` goes through `GraphStore` (in-memory or Neo4j, selected by
`GRAPH_BACKEND`), and `Agents → LLM` goes through `LLMProvider` (offline,
OpenAI, Azure OpenAI or Anthropic, selected by `LLM_PROVIDER`). Every other
edge is a same-process function call or a same-machine HTTP/JSON exchange.
Nothing about the SPA, the API layer, or the engines changes when either port
is reconfigured — see §3 below.

## 2. Layered / hexagonal design

The backend is organised so that business logic never imports an
infrastructure vendor directly. Each layer only knows about the layer(s)
beneath it, and the two things that most differ between "a laptop running the
demo" and "an enterprise production deployment" — the lineage graph store and
the LLM — are isolated behind ports.

```
backend/app/
  domain/       enums, Pydantic models, the Catalog aggregate       (no deps)
  core/         Settings, exceptions, logging                       (no deps)
  adapters/     GraphStore port + adapters, LLMProvider port + adapters
  engines/      diff, impact, risk, gate, migration/rollback         (deterministic,
                                                                       zero LLM calls)
  services/     catalog loader, graph builder, lineage service, bootstrap
  agents/       LangGraph nodes wrapping engines + LLM narrative enrichment
  api/          FastAPI routers, dependency injection
  db/           SQLAlchemy models, repositories, session
  schemas/      Pydantic request/response DTOs (wire shapes)
```

The dependency arrow only ever points inward: `api` depends on `agents` and
`services`, which depend on `engines` and `adapters`, which depend on `domain`
and `core`. Nothing in `domain` or `engines` imports `fastapi`, `neo4j`, or an
LLM SDK. This is what makes the "zero infrastructure" demo path possible at
all — the engines that produce the headline numbers (risk score, impacted
asset count, gate decision) run in a bare Python process with no server, no
database and no model, which is exactly the verification command in
`docs/BUILD_STATUS.md` and `README.md`.

## 3. Ports and adapters

Two seams are deliberately abstracted because they are the two dimensions an
enterprise buyer will ask to swap: where the graph lives, and which model
vendor answers questions.

### 3.1 `GraphStore` (`app/adapters/graph/base.py`)

```python
class GraphStore(ABC):
    def connect(self) -> None: ...
    def close(self) -> None: ...
    def health(self) -> dict[str, object]: ...
    def clear(self) -> None: ...
    def upsert_nodes(self, nodes: list[LineageNode]) -> int: ...
    def upsert_edges(self, edges: list[LineageEdge]) -> int: ...
    def get_node(self, node_id: str) -> LineageNode | None: ...
    def list_nodes(self, *, asset_types=None, domain=None,
                    criticality=None, owner=None, search=None) -> list[LineageNode]: ...
    def get_graph(self, *, asset_types=None, domain=None) -> LineageGraph: ...
    def downstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph: ...
    def upstream(self, node_id: str, *, max_depth: int = 10) -> LineageGraph: ...
    def neighbors(self, node_id: str) -> tuple[list[LineageNode], list[LineageNode]]: ...
    def shortest_path(self, source_id: str, target_id: str) -> list[str]: ...
    def impact_paths(self, node_ids: list[str], *, max_depth: int = 10
                      ) -> dict[str, tuple[int, list[str], list[str]]]: ...
```

Every traversal the platform performs — the lineage visualisation, the
"what's upstream/downstream of this node" panel, and critically the impact
engine's blast-radius analysis — is written once, against this interface.
`impact_paths` is the single call the impact engine relies on: a multi-source
downstream BFS/DFS returning, per reached node, its minimum depth, a shortest
path, and which seed(s) reached it. Backends are expected to implement this
efficiently rather than via repeated single-source traversal, because it runs
on every schema-change analysis.

Two adapters exist against this port:

- **In-memory (`memory_store.py`, `graph_backend=memory`)** — the zero-infra
  default. Rebuilt from `metadata/` at process start in well under a second
  for the shipped catalog (236 nodes / 691 edges). Nothing to install, nothing
  to persist between restarts because it's rebuilt every time anyway.
- **Neo4j (`graph_backend=neo4j`)** — the production shape, same interface. If
  Neo4j is configured but unreachable, the adapter factory (`factory.py`) logs
  the failure and falls back to the in-memory store rather than refusing to
  boot — a demo should never die because a database container is slow to come
  up.

**Why this seam matters**: swapping `GRAPH_BACKEND=memory` for
`GRAPH_BACKEND=neo4j` changes nothing above the adapter — the diff engine, the
impact engine, the risk engine, the API responses and the frontend are
unaffected. That is the whole point of hiding the graph behind a port: the
demo runs on a laptop with no dependencies, and the identical code path is the
enterprise deployment story.

### 3.2 `LLMProvider` (`app/adapters/llm/base.py`)

```python
@dataclass
class LLMMessage:
    role: str; content: str

@dataclass
class LLMResponse:
    content: str; model: str; provider: str
    tokens_used: int = 0; latency_ms: int = 0; finish_reason: str = "stop"
    raw: dict[str, Any] = field(default_factory=dict)
    is_offline: bool = False   # never pass model output off as something it isn't

class LLMProvider(ABC):
    name: str = "base"
    def complete(self, messages: list[LLMMessage], *, temperature=None,
                 max_tokens=None, json_mode: bool = False) -> LLMResponse: ...
    def health(self) -> dict[str, object]: ...
    @property
    def supports_json_mode(self) -> bool: return False
```

Agents are written against `LLMProvider`, never against a vendor SDK.
`llm_provider` in `Settings` selects `offline | openai | azure_openai |
anthropic`; `settings.llm_enabled` is `False` unless the matching API key (and,
for Azure, endpoint) is actually configured. The **offline provider is not a
stub that returns empty strings** — it is a rule-based narrative synthesiser
that reads the same structured context block (`build_context_block()` in
`app/agents/prompts/templates.py`) the hosted-model prompts receive and
composes readable prose from the facts the deterministic engines already
computed. Every `LLMResponse` it returns sets `is_offline=True` so the UI can
label it honestly rather than implying a model produced it.

**The critical invariant, stated once because it governs every agent**: the
LLM's role is enrichment of narrative fields only. Risk scores, impacted-asset
lists, migration SQL and gate decisions always come from the deterministic
engines in `app/engines/`, in both offline and hosted-model mode. This is what
makes the demo reproducible byte-for-byte without an API key, and what
prevents a hallucinated number from ever reaching a screen that a deployment
decision depends on.

## 4. Data flow: from a schema change to a decision

```mermaid
flowchart LR
    A["metadata/schemas/v1.json<br/>metadata/schemas/v2.json"] --> B["SchemaDiffEngine<br/>.diff(v1, v2)"]
    B --> C["SchemaDiff<br/>(list of SchemaChange)"]
    C --> D["ImpactEngine.analyse(diff)"]
    G["Catalog<br/>(dashboards, models, apis,<br/>pipelines, contracts)"] --> H["GraphBuilder.build()"]
    H --> I["GraphStore<br/>(236 nodes / 691 edges)"]
    I -- "impact_paths()" --> D
    D --> E["list[ImpactedAsset]<br/>(scored, sorted, with failure_mode)"]
    C --> F["RiskEngine.assess(diff, impacted, catalog)"]
    E --> F
    G --> F
    F --> J["RiskAssessment<br/>(score, level, 6 factors, rationale)"]
    J --> K["DeploymentGateEngine.evaluate(risk, diff, impacted)"]
    C --> K
    E --> K
    K --> L["DeploymentGate<br/>(decision, blocking_reasons,<br/>conditions, required_approvers)"]
    C --> M["MigrationGenerator.generate(diff, impacted, catalog)"]
    E --> M
    G --> M
    M --> N["MigrationPlan<br/>(expand / backfill / dual-write / contract SQL)"]
```

Every arrow in this diagram is a plain function call on a domain object — no
network hop, no queue. The FastAPI layer and the LangGraph orchestrator
(§5 below) exist to expose this pipeline over HTTP and to layer LLM-written
narrative on top of it; they do not change what gets computed.

## 5. The agent pipeline (LangGraph DAG)

Seven agents, each a thin wrapper around one or more of the deterministic
engines, run as nodes in a LangGraph `StateGraph` (falling back to sequential
Python execution if `langgraph` fails to import — both paths are specified to
produce an identical `ChangeReport`). Shared state (`PipelineState`) threads
through the whole run and accumulates an `AgentTraceEntry` per step, which is
what powers the "agent trace" shown in the change report UI.

```mermaid
flowchart TD
    Start(["POST /api/change-report/analyze<br/>{from_version, to_version}"]) --> Schema

    subgraph Pipeline["ChangeAnalysisPipeline (LangGraph StateGraph)"]
        Schema["SchemaAgent<br/>wraps SchemaDiffEngine<br/>sets state.diff"]
        Lineage["LineageAgent<br/>wraps LineageService + ImpactEngine<br/>sets state.impacted, state.lineage"]
        Impact["ImpactAgent<br/>wraps RiskEngine + DeploymentGateEngine<br/>sets state.risk, state.gate"]
        Migration["MigrationAgent<br/>wraps MigrationGenerator + LLM narrative<br/>sets state.migration"]
        Rollback["RollbackAgent<br/>wraps RollbackGenerator<br/>sets state.rollback"]
        Explanation["ExplanationAgent<br/>LLM narrative, deterministic fallback<br/>sets state.explanation"]

        Schema --> Lineage --> Impact
        Impact --> Migration
        Impact --> Rollback
        Migration --> Explanation
        Rollback --> Explanation
    end

    Explanation --> Report(["ChangeReport<br/>diff + impacted_assets + lineage + risk +<br/>migration_plan + rollback_plan + explanation +<br/>gate + agent_trace"])
```

`migration` and `rollback` run in parallel off the same `impact`/`risk`
output — the rollback plan is literally the migration's steps inverted and
reversed, so it only needs the migration plan, not a fresh analysis. The
`ChatAgent` is not part of this DAG; it is invoked directly by
`POST /api/chat` and answers ad-hoc questions ("what breaks if I remove
customer_id?") by resolving entity mentions to graph nodes and traversing
downstream at request time, grounded with citations even with no LLM key
configured.

Every agent degrades gracefully when `settings.llm_enabled` is `False`:
`BaseAgent._complete_json()` calls the configured provider, parses JSON from
the response, and returns a supplied `fallback` dict on any parse error or
offline response — so a missing API key changes prose quality, never whether
the pipeline completes or what its numbers are.

## 6. The six-factor risk model

`RiskEngine.assess()` (`app/engines/risk_engine.py`) produces a 0–100 score as
the sum of six factors, each independently reported with its raw measurement,
its 0–1 normalised value (saturating, not scaled to the observed maximum, so
scores are comparable across runs), its configured weight, and its
contribution (`normalized * weight * 100`). Weights live in `Settings`
(`app/core/config.py`), not hardcoded in the engine, so risk appetite is a
configuration decision:

| Factor | Weight (`Settings` field) | What it measures | Saturates at |
|---|---|---|---|
| `breaking_changes` | `risk_weight_breaking_changes` = **0.28** | Count of breaking + ½×potentially-breaking changes in the diff | 4 |
| `blast_radius` | `risk_weight_asset_blast_radius` = **0.20** | Count of non-column impacted assets | 25 |
| `criticality` | `risk_weight_criticality` = **0.22** | Count of impacted tier-1 assets | 6 |
| `ml_models` | `risk_weight_ml_models` = **0.12** | Impacted ML models (production weighs full, staging/retired half) | 2 |
| `data_contracts` | `risk_weight_data_contracts` = **0.10** | Impacted formal data contracts | 2 |
| `pii_exposure` | `risk_weight_pii` = **0.08** | Affected columns flagged `pii: true` in the schema | 3 |

Weights sum to 1.00 by convention (nothing enforces this — a different sum
rescales every score ever produced, which is exactly the kind of change that
should require a deliberate `.env` edit, not a code change).

The score feeds `RiskLevel.from_score()` (`app/domain/enums.py`):
`>= 80` critical, `>= 60` high, `>= 30` medium, else low. A `confidence` value
(0.5–1.0) is reported alongside the score, reduced when the catalog's metadata
coverage is thin — a low blast radius is weak evidence of safety if the
platform barely knows about any downstream consumers in the first place.

`DeploymentGateEngine.evaluate()` (`app/engines/gate.py`) then applies the
threshold policy from `Settings`:

```
score >= risk_reject_threshold (85.0)     -> REJECTED
score >= risk_approval_threshold (55.0)   -> REQUIRES_APPROVAL
breaking changes present, score below both -> APPROVED_WITH_CONDITIONS
otherwise                                  -> APPROVED
```

`required_approvers` is the distinct set of owners of impacted **tier-1**
assets among `{ml_model, data_contract, api, dashboard, pipeline}` — a real
list of names/emails pulled from the catalog, not a placeholder.

## 7. The impact engine's scoring model

`ImpactEngine._score()` (`app/engines/impact_engine.py`) scores each impacted
node 0–100 as:

```
score = 100 * criticality.weight * asset_type_multiplier * severity_factor * depth_decay
```

- **`criticality.weight`**: tier_1 = 1.0, tier_2 = 0.6, tier_3 = 0.3.
- **`asset_type_multiplier`**: ML models and data contracts score highest
  (1.00, 0.98) because their failures are silent and expensive to detect;
  columns score lowest (0.35) because they are plumbing, not something a team
  operates.
- **`severity_factor`**: 1.00 for a breaking change reaching the node, 0.60
  potentially-breaking, 0.22 non-breaking.
- **`depth_decay`**: `1 / (1 + 0.28 * (depth - 1))` — impact is real but
  diminishes with distance; a dashboard reading a dropped column fails
  outright, a roll-up two hops further usually degrades rather than dies.

A node reached by more than one independently-breaking change gets a bounded
compounding bonus (up to +25%). The result sorts the impacted-asset list by
descending score, and each entry carries a `failure_mode` string generated
per-asset-type — naming the real asset, the real column *as production knows
it today*, and a concrete consequence ("the next scheduled PowerBI refresh
will fail and the dashboard will serve stale data"), not a category label.

### The rename problem, solved

A rename is reported by the diff engine under its **new** name
(`customers.birth_date`), but every existing consumer in the graph is wired to
the **old** name (`customers.age`) — nothing downstream has been migrated yet.
Seeding the impact traversal from the new name would return almost no impact,
which is the wrong answer and the opposite of what this platform exists to
prevent. `ImpactEngine._resolve_seed_node()` builds a rename map from the diff
and resolves each seed to the **pre-change (production) identity** first,
falling back to the literal name for genuinely additive changes. Failure
messages then name the column a reader actually recognises. This was a real
bug caught during development, documented in `docs/BUILD_STATUS.md`.

## 8. Lineage graph: node/edge model

The catalog's dependencies are declared informally, as bare `table.column`
strings on each asset's `depends_on` list. `GraphBuilder`
(`app/services/graph_builder.py`) performs the one translation into a directed
graph, per the id convention in `docs/CONTRACTS.md` §1.7:

| Asset | Node id |
|---|---|
| table | `table:<name>` |
| column | `column:<table>.<col>` |
| dashboard / kpi / model / api / pipeline / contract | the catalog `id` field |

Edges always point **upstream → downstream** (source feeds target), so
following outgoing edges from a changed column answers "what breaks?" in one
traversal:

| Relationship | Meaning |
|---|---|
| `CONTAINS` | table → its columns |
| `FEEDS` | column/table → a consuming asset (pipeline, dashboard, model, api, kpi) |
| `PRODUCES` | pipeline → a table it writes |
| `SERVES` | kpi → the dashboard rendering it |
| `AGGREGATES` | dashboard → a roll-up dashboard |
| `GOVERNS` | column → the data contract covering it |

Example — the shipped `customers.age` → `customers.birth_date` change,
simplified to the direct neighbours that matter for the demo:

```mermaid
flowchart LR
    T["table:customers"] -- CONTAINS --> C["column:customers.age"]
    C -- FEEDS --> P["pipe_customer_360<br/>(Airflow, daily)"]
    C -- FEEDS --> K["kpi_customer_ltv"]
    K -- SERVES --> D["dash_customer_analytics<br/>(PowerBI, tier_1)"]
    C -- "FEEDS (feature 'customer_age')" --> M["model_customer_churn<br/>(XGBoost, production, tier_1)"]
    C -- FEEDS --> API["api_customer<br/>GET /v1/customers/{id}"]
    C -- GOVERNS --> CT["contract_customer_v1<br/>(tier_1)"]
    P -- PRODUCES --> CUS["table:customer_360"]
```

A typo in one metadata file's `depends_on` list does not take the graph down:
`GraphBuilder._link_dependency()` records an unresolved reference and skips
the edge, logging a warning. The shipped catalog resolves cleanly — **zero
unresolved references, zero orphan nodes** across 236 nodes / 691 edges — which
is itself verified by `scripts/setup.sh`'s install check and by
`backend/tests/test_catalog_and_graph.py`.

## 9. Persistence and the two runtime shapes

| Concern | Zero-infra (default) | Full-infra (`docker compose`) |
|---|---|---|
| Relational data (users, change reports, deployments, audit, chat) | SQLite file at `seed/exl_cip.db` | PostgreSQL 16 |
| Lineage graph | In-memory (`networkx`-backed), rebuilt from `metadata/` at startup | Neo4j 5 + APOC, same `GraphStore` port |
| LLM | Offline deterministic provider | Same code path, pointed at OpenAI / Azure OpenAI / Anthropic via `Settings` |
| Cache / background queue | None — not read anywhere in the code today | Redis 7 is provisioned in `docker-compose.yml` for this, but no code path uses it yet; see `docs/FUTURE_WORK.md` |

Both shapes run the identical application code; only environment variables
change (`DATABASE_URL`, `GRAPH_BACKEND`, `LLM_PROVIDER`, …), because every one
of them is a field of the single `Settings` class in
`backend/app/core/config.py` — nothing in the codebase reads `os.environ`
directly outside that file.

## 10. Frontend architecture

Vite + React 18 + TypeScript (strict) SPA. `src/lib/api.ts` is the single
client every component goes through (no bare `fetch` calls); it injects the
JWT and unwraps the platform's `{"error": {"code","message","detail"}}`
envelope into a typed `ApiError`. `src/types/api.ts` mirrors
`docs/CONTRACTS.md` §2 exactly and is the only place API response shapes are
declared. TanStack Query hooks in `src/hooks/queries.ts` wrap every endpoint;
components never construct requests by hand. Full module map:
`docs/FRONTEND_CONTRACT.md`.

## 11. Why this shape, specifically

- **Ports around the graph and the LLM, not around the database.** Those are
  the two dimensions that actually vary between a laptop demo and an
  enterprise deployment. The relational store varies too (SQLite → Postgres)
  but SQLAlchemy already abstracts that adequately; a bespoke port would be
  ceremony without payoff.
- **Engines never call an LLM.** A risk score, an impacted-asset list, and
  generated migration SQL are the artifacts a deployment gate depends on. If
  those numbers could vary run-to-run because a model sampled differently, the
  gate would not be trustworthy and the demo would not be reproducible. The
  LLM only narrates what the engines already decided.
- **LangGraph with a sequential fallback.** The DAG is genuinely a DAG (two
  branches run off the same impact/risk output), so LangGraph's `StateGraph`
  is a natural fit and gives real parallelism plus tracing for free — but the
  platform must not become undemoable because one dependency fails to import
  in an unusual environment, hence the fallback requirement in
  `docs/BUILD_SPEC.md` §4.
