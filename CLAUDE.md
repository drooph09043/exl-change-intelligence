# EXL Change Intelligence Platform — Codebase Overview

## Project Purpose

**Answer "what breaks if I change this?" before you ship the schema change, not after the on-call page.**

A deterministic schema change impact analysis platform that:
1. Identifies **what actually breaks** — a ranked list of impacted assets with concrete failure sentences
2. Assigns **how risky is this** — a 0–100 score built from six independently-explainable factors
3. Gates deployment automatically — approve / approve-with-conditions / requires-approval / reject

The platform takes a proposed schema change, builds the real dependency graph across tables, dashboards, ML models, APIs, pipelines and data contracts, and answers all three questions **deterministically** (numbers never come from an LLM — narrative enrichment only).

## Architecture Overview

### Hexagonal / Ports-and-Adapters Design

```
Domain (enums, Pydantic models) — no dependencies
    ↓
Core (settings, exceptions, logging) — no dependencies  
    ↓
Adapters (GraphStore port + in-memory/Neo4j, LLMProvider port + offline/OpenAI/Azure/Anthropic)
    ↓
Engines (diff, impact, risk, gate, migration/rollback generators) — deterministic, zero LLM calls
    ↓
Services (catalog loader, graph builder, lineage service, bootstrap)
    ↓
Agents (7 LangGraph nodes wrapping engines + LLM narrative enrichment)
    ↓
API (FastAPI routers)
```

**Critical invariant**: The LLM is enrichment of narrative fields only. Risk scores, impacted-asset lists, migration SQL and gate decisions always come from the deterministic engines in both offline and hosted-model mode. This makes the demo reproducible byte-for-byte without an API key.

### Key Layers

#### Domain Models (`backend/app/domain/`)
- Enums: RiskLevel, Severity, Criticality, AssetType, ChangeType
- Pydantic v2 models: SchemaChange, SchemaVersion, SchemaDiff, ImpactedAsset, RiskAssessment, DeploymentGate, MigrationPlan
- Catalog aggregate: all metadata (tables, columns, dashboards, models, APIs, pipelines, contracts)

#### Adapters (`backend/app/adapters/`)
- **GraphStore port** (`base.py`): Abstract interface for lineage graph storage
  - In-memory adapter: Zero-infra default, rebuilt at startup from `metadata/`
  - Neo4j adapter: Production shape, same interface
  - Key methods: `upsert_nodes`, `upsert_edges`, `downstream`, `upstream`, `impact_paths` (multi-source BFS/DFS)
- **LLMProvider port** (`base.py`): Abstract interface for LLM calls
  - Offline provider: Rule-based narrative synthesis, sets `is_offline=True`
  - OpenAI, Azure OpenAI, Anthropic adapters
  - All agents check `settings.llm_enabled` and degrade gracefully without a key

#### Engines (`backend/app/engines/`)
These are pure domain logic, no I/O, no LLM calls:
- **SchemaDiffEngine** (`diff_engine.py`): Compares two schema versions, detects renames, returns SchemaChange list
- **ImpactEngine** (`impact_engine.py`): Multi-source downstream traversal from changed assets, scores 0–100 per impacted node, generates failure_mode strings
- **RiskEngine** (`risk_engine.py`): Six-factor weighted risk scoring (breaking changes, blast radius, criticality, ML models, data contracts, PII exposure)
- **DeploymentGateEngine** (`gate.py`): Threshold policy turning risk score into deployment decision + required_approvers
- **MigrationGenerator** (`migration_generator.py`): Deterministic PostgreSQL expand/backfill/dual-write/contract SQL for every ChangeType
- **RollbackGenerator** (`rollback_generator.py`): Inverts migration plan step-by-step

#### Services (`backend/app/services/`)
- **Catalog** (`get_catalog()`): Loads metadata from JSON files, validates references
- **GraphBuilder** (`populate_graph_store()`): Builds 236-node lineage graph from catalog, handles unresolved references gracefully
- **LineageService**: Graph traversal helpers
- **Bootstrap** (`bootstrap_platform()`): Initializes catalog, graph store, database, runs at startup

#### Agents (`backend/app/agents/`)
Seven LangGraph nodes (or sequential fallback if LangGraph unavailable):
1. **SchemaAgent**: Wraps SchemaDiffEngine
2. **LineageAgent**: Wraps GraphBuilder + ImpactEngine, resolves entity mentions
3. **ImpactAgent**: Wraps RiskEngine + DeploymentGateEngine
4. **MigrationAgent**: Wraps MigrationGenerator + LLM narrative
5. **RollbackAgent**: Wraps RollbackGenerator (parallel to Migration)
6. **ExplanationAgent**: LLM narrative over the full analysis
7. **ChatAgent**: Ad-hoc question answering, grounded with lineage traversal

Shared state: `PipelineState` accumulates `AgentTraceEntry` per step (visible in UI).

#### API (`backend/app/api/`)
FastAPI routers mounted from `main.py`:
- **auth**: Login, token validation
- **dashboard**: Summary, trends
- **schema**: Version listing, diffing
- **lineage**: Graph traversal, node details, impact analysis
- **change-report**: Main analysis pipeline (POST /analyze → ChangeReport)
- **migration / rollback**: Plan generation
- **assets**: Filtered listing with search
- **deployment**: Simulation and approval workflow
- **chat**: Ad-hoc questions
- **notifications / audit**: Slack/Teams simulator, audit log
- **webhooks**: GitHub push trigger

#### Database (`backend/app/db/`)
- SQLAlchemy models: User, ChangeReport, Deployment, AuditLog, Notification, ChatSession
- Repositories: Standard CRUD + queries
- Demo seeding: `demo_seed.py` auto-runs on bootstrap, creates admin/engineer/analyst users

### Data Flow: Schema Change → Decision

```
metadata/schemas/v1.json + v2.json
    ↓ SchemaDiffEngine.diff()
SchemaChange[] (add/remove/rename/type/nullability/fk changes)
    ├→ ImpactEngine.analyse() + GraphStore.impact_paths()
    │   ↓
    │   ImpactedAsset[] (scored 0–100, with failure_mode strings)
    │
    ├→ RiskEngine.assess()
    │   ↓
    │   RiskAssessment (0–100 score, 6 factors, rationale, confidence)
    │
    └→ DeploymentGateEngine.evaluate()
        ↓
        DeploymentGate (decision, blocking_reasons, conditions, required_approvers)
        
MigrationGenerator.generate() + RollbackGenerator.generate()
    ↓
MigrationPlan + RollbackPlan (expand/contract SQL, validation steps)

ChatAgent resolves entity mentions + traverses lineage
    ↓
Chat answer with citations, grounded even without LLM
```

### Risk Scoring Model

Six weighted factors → 0–100 score:

| Factor | Weight | Saturation |
|--------|--------|-----------|
| breaking_changes | 0.28 | 4 changes |
| blast_radius | 0.20 | 25 non-column impacted assets |
| criticality | 0.22 | 6 tier-1 assets |
| ml_models | 0.12 | 2 models |
| data_contracts | 0.10 | 2 contracts |
| pii_exposure | 0.08 | 3 PII columns |

Each factor is **independently reported** with raw value, normalized (0–1), weight, and contribution. Weights live in `Settings` (tunable via `.env`).

**RiskLevel thresholds**: `>= 80` critical, `>= 60` high, `>= 30` medium, else low.

**DeploymentGate thresholds**:
- `>= 85` → REJECTED
- `>= 55` → REQUIRES_APPROVAL
- breaking changes + below both → APPROVED_WITH_CONDITIONS
- else → APPROVED

### Lineage Graph

**Catalog ID convention** (`docs/CONTRACTS.md` §1.7):
- Table: `table:<name>`
- Column: `column:<table>.<col>`
- Others (dashboard, KPI, model, API, pipeline, contract): catalog `id` field

**Edge types** (always upstream → downstream):
- `CONTAINS`: table → columns
- `FEEDS`: column/table → consuming asset
- `PRODUCES`: pipeline → output table
- `SERVES`: KPI → rendering dashboard
- `AGGREGATES`: dashboard → roll-up dashboard
- `GOVERNS`: column → data contract

**236 nodes / 691 edges** in shipped catalog; zero unresolved references verified at startup.

### Two Runtime Shapes

| Concern | Zero-infra (default) | Full-infra (docker compose) |
|---------|---------------------|---------------------------|
| Relational data | SQLite file | PostgreSQL 16 |
| Lineage graph | In-memory (NetworkX) | Neo4j 5 + APOC |
| LLM | Offline deterministic | OpenAI / Azure / Anthropic |
| Cache / queue | None | Redis 7 (provisioned, unused) |

Both run identical code; only environment variables change (`DATABASE_URL`, `GRAPH_BACKEND`, `LLM_PROVIDER`).

## Frontend Architecture

**Stack**: Vite, React 18, TypeScript (strict), Tailwind CSS, TanStack Query v5, React Router v6, React Flow v11, Recharts

**Key patterns**:
- `src/lib/api.ts`: Single client for all HTTP, injects JWT, unwraps error envelope
- `src/types/api.ts`: Mirrors REST contract from `docs/CONTRACTS.md`
- `src/hooks/queries.ts`: TanStack Query hooks for every endpoint
- `src/hooks/useAuth.tsx`: Auth context with token management
- Components never construct requests by hand

**Routes**:
- `/login` — LoginPage
- `/` → DashboardPage
- `/lineage` → LineagePage (React Flow canvas)
- `/schema/diff` → SchemaDiffPage
- `/changes` → ChangeReportListPage
- `/changes/:id` → ChangeReportDetailPage
- `/assets` → AssetsPage (faceted search)
- `/chat` → ChatPage
- `/settings` → SettingsPage

## Metadata Structure

**`metadata/` directory**:
- `schemas/`: v1.json, v2.json (SchemaVersion definitions)
- `dashboards/`: PowerBI / Tableau definitions with tier and owner
- `models/`: XGBoost / sklearn / production/staging/retired with feature list
- `apis/`: REST endpoints with response schemas
- `pipelines/`: Airflow DAGs with schedule and owner
- `lineage/contracts.json`: Data contract definitions with tier
- Each asset has `id`, `owner`, `criticality`, `domain`, `depends_on` list

All loaded by `Catalog.from_path()`, validated for required fields, unresolved refs logged.

## Key Files & Directories

```
backend/
  app/
    core/config.py              Settings (tunable per env var)
    domain/                     Enums, Pydantic models, no deps
    adapters/graph/             GraphStore port + in-memory/Neo4j
    adapters/llm/               LLMProvider port + 4 adapters
    engines/                    Pure domain logic (diff/impact/risk/gate/migration/rollback)
    services/                   Catalog, GraphBuilder, Bootstrap
    agents/                     7 LangGraph nodes + orchestrator
    api/v1/routers/             FastAPI routers (auth/dashboard/schema/lineage/etc)
    db/                         SQLAlchemy models, repositories, demo seed
    schemas/                    Pydantic request/response DTOs
    main.py                     ASGI entry point, health probe, error handling
  tests/                        pytest suite (63 passing)
  scripts/
    setup.sh/ps1                Backend venv + frontend node_modules
    seed.sh/ps1                 Generate synthetic 12-table dataset
    dev.sh/ps1                  Start backend:8000 + frontend:5173
  requirements.txt              Pinned Python dependencies
metadata/                       Enterprise catalog (JSON)
docker/                         Dockerfile + nginx + compose config
frontend/
  src/
    main.tsx                    Vite entry
    App.tsx                     Router + ProtectedRoute gate
    lib/api.ts                  Single HTTP client
    lib/constants.ts            API URLs, timeouts
    types/api.ts                TypeScript mirror of REST contract
    hooks/queries.ts            TanStack Query hooks
    hooks/useAuth.tsx           Auth context
    pages/                      One file per route
    components/
      ui/                       21 primitives (button, dialog, table, etc)
      layout/AppShell.tsx       Navigation, sidebar
      shared/                   Charts, lineage visualizer, schema diff
  package.json                  Dependencies
  vite.config.ts                Dev server :5173
  tailwind.config.js            Design tokens
docs/
  ARCHITECTURE.md               Ports-and-adapters, agent DAG, risk model, data flow
  API.md                        Full REST contract (12 sections)
  BUILD_STATUS.md               What's built vs pending
  BUILD_SPEC.md                 Module signatures
  CONTRACTS.md                  REST contract, data formats, id convention
  SETUP.md                      Prerequisites, install paths
  DEMO_SCRIPT.md                5-minute walkthrough
  PITCH.md                      Problem, differentiation, business value
  FUTURE_WORK.md                Known pending work
  FRONTEND_CONTRACT.md          Frontend routes + page contracts
```

## Critical Design Decisions

1. **Ports around graph + LLM, not around DB**: Those are the two dimensions that vary. SQLAlchemy already abstracts the relational store adequately.

2. **Engines never call an LLM**: The demo must be byte-for-byte reproducible without an API key. Only agents call the LLM for narrative enrichment.

3. **LangGraph with sequential fallback**: Genuine parallelism (migration + rollback run concurrently) plus tracing for free, but the app must not crash if one dependency fails to import.

4. **Rename resolution in ImpactEngine**: A rename is reported under its **new** name, but consumers are wired to the **old** name. The engine resolves to pre-change identity first so failure messages name columns readers recognize.

5. **Entity resolution in ChatAgent**: Chat answers ad-hoc questions by resolving mentions (`customer_id`, `age`, `Sales Dashboard`) to graph nodes, then traversing downstream — grounded even without an LLM key.

## Development Setup

```bash
# Zero-infra path (no Docker, no Postgres, no Neo4j)
./scripts/setup.sh          # backend venv + frontend node_modules
./scripts/seed.sh           # generates synthetic 12-table dataset
./scripts/dev.sh            # starts backend:8000 + frontend:5173

# Or full-infra path
docker compose up --build
# Services: frontend:5173, backend:8000, neo4j:7474, postgres:5432

# Verify engines standalone (no server)
cd backend
python -c "
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store
from app.adapters.graph.factory import get_graph_store
from app.engines.diff_engine import SchemaDiffEngine
from app.engines.impact_engine import ImpactEngine
from app.engines.risk_engine import RiskEngine
from app.engines.gate import DeploymentGateEngine

cat = get_catalog(); store = get_graph_store(); populate_graph_store(store, cat)
diff = SchemaDiffEngine().diff(cat.version('v1'), cat.version('v2'))
imp  = ImpactEngine(store, cat).analyse(diff)
risk = RiskEngine().assess(diff, imp, cat)
gate = DeploymentGateEngine().evaluate(risk, diff, imp)
print(risk.score, risk.level.value, gate.decision.value, len(imp))
"
# -> 94.7 critical rejected 36
```

## Demo Story

**Headline change**: Rename `customers.age` to `customers.birth_date` (schema v1 → v2).

**Impact**: 36 assets break, including production churn model (top feature), customer API response field, formal data contract. Risk scores **94.7/100 (CRITICAL)**, gate **REJECTS** pending 15 named approvers.

See `docs/DEMO_SCRIPT.md` for the full 5-minute walkthrough with click paths.

## Common Tasks

### Add a new endpoint
1. Define request/response shape in `backend/app/schemas/<feature>.py`
2. Add route to `backend/app/api/v1/routers/<feature>.py`
3. Update `docs/CONTRACTS.md` §2
4. Add TypeScript mirror in `frontend/src/types/api.ts`
5. Add hook in `frontend/src/hooks/queries.ts`

### Modify risk scoring
Edit `backend/app/core/config.py` (`risk_weight_*` fields) or `.env`. Weights live in Settings, not hardcoded.

### Swap graph backend
Change `GRAPH_BACKEND=memory|neo4j` in `.env`. Identical code path; only environment changes.

### Swap LLM provider
Change `LLM_PROVIDER=offline|openai|azure_openai|anthropic` in `.env`. Set `OPENAI_API_KEY` / `AZURE_OPENAI_*` / `ANTHROPIC_API_KEY` as needed. Offline mode runs without a key.

### Run tests
```bash
cd backend && pytest -q        # 63 passing
cd frontend && npm run typecheck  # strict mode
```

## Known Limitations / Future Work

See `docs/FUTURE_WORK.md`:
- RollbackGenerator not yet implemented (rollback plan always inverted migration)
- Chat agent entity resolution incomplete
- Notification service simulates Slack/Teams, doesn't send real messages
- Deployment approval workflow UI not wired
- Redis provisioned but unused (for caching / background queue)
- Frontend not click-tested end-to-end in a browser
- Neo4j graph adapter and full docker-compose stack verified at build time but not live-demoed

## Testing Notes

- **Backend**: `pytest` suite covers engines, catalog, graph builder, diff logic. Synthetic data (`12 tables, ~30k rows, deterministic under --seed`) ensures reproducibility.
- **Frontend**: TypeScript strict mode, no component-level tests, but the SPA typechecks clean with zero errors.
- **Install check**: `scripts/setup.sh` runs a Python REPL verification that engines produce the expected demo numbers (94.7 / critical / rejected / 36).

## Debugging Notes

- **GraphStore fallback**: If Neo4j is configured but unreachable, the factory logs the failure and falls back to in-memory rather than refusing to boot — useful for a demo that shouldn't die waiting for a slow database container.
- **Bootstrap non-fatal**: If catalog load fails (e.g., missing metadata file), bootstrap logs but never crashes the app — the platform degrades rather than failing to start.
- **Offline mode transparency**: Every LLMResponse sets `is_offline=True` when using the rule-based provider, so the UI labels it honestly rather than implying a model produced it.
