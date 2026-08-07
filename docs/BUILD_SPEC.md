# Build Spec — module signatures for parallel construction

Companion to `docs/CONTRACTS.md` (data formats + REST contract). This file pins
the **exact Python/TS module paths and signatures** of the not-yet-built modules
so independent workstreams integrate without drift.

**Rule: if you need a symbol owned by another stream, import it at the path
below and trust the signature. Do not create your own copy, and do not edit
files you do not own.**

Already built and frozen (import, never modify):

| Module | Key symbols |
|---|---|
| `app.core.config` | `settings`, `get_settings()`, `Settings` |
| `app.core.exceptions` | `AppError`, `NotFoundError`, `ValidationError`, `ConflictError`, `AuthenticationError`, `AuthorizationError`, `GraphStoreError`, `LLMError` |
| `app.core.logging` | `configure_logging()`, `get_logger(name)` |
| `app.domain.enums` | `AssetType`, `Criticality`, `RiskLevel`, `ChangeType`, `BreakingSeverity`, `DeploymentDecision`, `DeploymentStatus`, `NotificationChannel`, `UserRole`, `AgentName` |
| `app.domain.models` | `ColumnDefinition`, `TableSchema`, `SchemaVersion`, `SchemaChange`, `SchemaDiff`, `LineageNode`, `LineageEdge`, `LineageGraph`, `ImpactedAsset`, `RiskFactor`, `RiskAssessment`, `MigrationStep`, `OwnerNotification`, `MigrationPlan`, `RollbackStep`, `RollbackPlan`, `AIExplanation`, `DeploymentGate`, `ChangeReport`, `AgentTraceEntry` |
| `app.engines.diff_engine` | `SchemaDiffEngine().diff(old: SchemaVersion, new: SchemaVersion) -> SchemaDiff` |
| `app.adapters.graph.factory` | `get_graph_store() -> GraphStore`, `create_graph_store(backend)`, `reset_graph_store()` |
| `app.adapters.graph.base` | `GraphStore` port (see file for all methods incl. `impact_paths`) |
| `app.adapters.llm.factory` | `get_llm_provider() -> LLMProvider` |
| `app.adapters.llm.base` | `LLMProvider`, `LLMMessage(role, content)`, `LLMResponse(content, model, provider, tokens_used, latency_ms, finish_reason, raw, is_offline)` |
| `app.agents.prompts.templates` | `system_prompt_for(agent: str) -> str`, `build_context_block(ctx: dict) -> str`, `AGENT_SYSTEM_PROMPTS` |

Python: 3.11+, `from __future__ import annotations`, full type hints, Pydantic v2,
Google-style docstrings on public symbols. No `os.environ` reads outside config.

---

## 1. Catalog domain + loader — stream **CATALOG**

### `app/domain/catalog.py`

Pydantic models for the non-schema metadata. All inherit `DomainModel` from
`app.domain.models`.

```python
class KPIDefinition(DomainModel):
    id: str; name: str; description: str | None = None
    formula: str | None = None; depends_on: list[str] = []

class Dashboard(DomainModel):
    id: str; name: str; description: str | None = None
    owner: str | None = None; domain: str | None = None
    criticality: Criticality = Criticality.TIER_2
    tool: str = "PowerBI"; refresh_schedule: str | None = None
    monthly_views: int = 0
    kpis: list[KPIDefinition] = []
    depends_on: list[str] = []
    upstream_dashboards: list[str] = []

class ModelFeature(DomainModel):
    name: str; source: str; importance: float = 0.0

class MLModel(DomainModel):
    id: str; name: str; description: str | None = None
    owner: str | None = None; framework: str = "XGBoost"; version: str = "1.0.0"
    criticality: Criticality = Criticality.TIER_2
    status: str = "production"; training_frequency: str | None = None
    business_metric: str | None = None
    features: list[ModelFeature] = []
    depends_on: list[str] = []

class APIEndpoint(DomainModel):
    method: str; path: str; description: str | None = None
    request_schema: dict[str, Any] = {}
    response_schema: dict[str, Any] = {}
    depends_on: list[str] = []

class APIAsset(DomainModel):
    id: str; name: str; description: str | None = None
    owner: str | None = None; base_path: str = "/"
    criticality: Criticality = Criticality.TIER_2
    consumers: list[str] = []; monthly_calls: int = 0
    endpoints: list[APIEndpoint] = []
    depends_on: list[str] = []

class Pipeline(DomainModel):
    id: str; name: str; description: str | None = None
    owner: str | None = None; orchestrator: str = "Airflow"
    schedule: str | None = None
    criticality: Criticality = Criticality.TIER_2
    sla_minutes: int = 60; sql: str | None = None
    depends_on: list[str] = []; produces: list[str] = []

class DataContract(DomainModel):
    id: str; name: str; owner: str | None = None
    criticality: Criticality = Criticality.TIER_1
    consumers: list[str] = []; guarantees: list[str] = []
    depends_on: list[str] = []; sla: str | None = None

class Catalog(DomainModel):
    schema_versions: dict[str, SchemaVersion] = {}
    dashboards: list[Dashboard] = []
    ml_models: list[MLModel] = []
    apis: list[APIAsset] = []
    pipelines: list[Pipeline] = []
    contracts: list[DataContract] = []

    def version(self, name: str) -> SchemaVersion       # raises NotFoundError
    def latest_version(self) -> SchemaVersion
    def version_names(self) -> list[str]                # sorted: v1, v2, ...
    def owners(self) -> list[str]                       # every distinct owner
    def consumers_of(self, target: str) -> list[str]
        # target is "table.column" or "table"; returns asset ids that declare it
        # in depends_on (matching a bare table also matches its columns).
```

### `app/services/catalog.py`

```python
class CatalogLoader:
    def __init__(self, metadata_dir: Path | None = None) -> None   # default settings.metadata_dir
    def load(self) -> Catalog        # raises ValidationError with the offending file on bad JSON

def get_catalog(*, refresh: bool = False) -> Catalog   # process-wide cached singleton
def reset_catalog() -> None
```

Loader must tolerate a **missing** optional file (apis/pipelines/contracts) by
logging a warning and returning an empty list — never crash the app.

### `app/services/graph_builder.py`

Turns a `Catalog` into lineage nodes/edges using the id convention in
CONTRACTS.md §1.7. Edges point **from upstream to downstream** (`source` feeds
`target`), relationship values: `CONTAINS` (table→column), `FEEDS`
(column/table→consumer), `PRODUCES` (pipeline→table), `AGGREGATES`
(dashboard→dashboard), `SERVES` (kpi→dashboard), `GOVERNS` (column→contract).

```python
class GraphBuilder:
    def __init__(self, catalog: Catalog, *, schema_version: str | None = None) -> None
    def build(self) -> LineageGraph      # nodes + edges, root_ids = table nodes

def populate_graph_store(store: GraphStore, catalog: Catalog,
                         *, schema_version: str | None = None) -> dict[str, int]
    # clears the store, writes the built graph, returns {"nodes": n, "edges": m}
```

Every table AND every column in the active schema version becomes a node. A
dashboard/model/api/pipeline/contract listing `customers.age` in `depends_on`
gets an edge from `column:customers.age`. KPIs are nodes linked
`column → kpi → dashboard`. **No orphan nodes**: every non-table node must have
at least one upstream edge.

### `app/services/lineage_service.py`

```python
class LineageService:
    def __init__(self, store: GraphStore) -> None
    def graph(self, *, asset_types: list[str] | None = None,
              domain: str | None = None) -> LineageGraph
    def node_detail(self, node_id: str) -> dict[str, Any]
        # {"node": LineageNode, "upstream": [LineageNode], "downstream": [LineageNode]}
        # raises NotFoundError
    def downstream(self, node_id: str, *, depth: int = 5) -> LineageGraph
    def upstream(self, node_id: str, *, depth: int = 5) -> LineageGraph
    def search(self, query: str, *, limit: int = 20) -> list[LineageNode]
```

---

## 2. Risk, impact, gate — stream **RISK**

### `app/engines/impact_engine.py`

```python
class ImpactEngine:
    def __init__(self, store: GraphStore, catalog: Catalog) -> None
    def analyse(self, diff: SchemaDiff, *, max_depth: int = 10) -> list[ImpactedAsset]
        # Seeds = node ids for every change target (column:t.c / table:t).
        # Uses store.impact_paths() once. Scores each reached asset 0-100 from
        # criticality weight, depth decay, severity of the triggering changes,
        # and asset-type multiplier. Sets failure_mode to a concrete sentence,
        # e.g. "Query references dropped column customers.age; refresh will fail."
        # Sorted by impact_score desc.
    def analyse_node(self, node_id: str, *, max_depth: int = 10) -> list[ImpactedAsset]
        # for GET /api/lineage/impact/{node_id}
```

### `app/engines/risk_engine.py`

Weights come from `settings.risk_weight_*` (already defined). Six factors,
named exactly: `breaking_changes`, `blast_radius`, `criticality`, `ml_models`,
`data_contracts`, `pii_exposure`.

```python
class RiskEngine:
    def __init__(self, settings: Settings | None = None) -> None
    def assess(self, diff: SchemaDiff, impacted: list[ImpactedAsset],
               catalog: Catalog) -> RiskAssessment
        # score = sum(factor.contribution), clamped 0-100; level via
        # RiskLevel.from_score. rationale = 3-6 human sentences explaining the
        # dominant factors. confidence reflects metadata coverage.
```

### `app/engines/gate.py`

```python
class DeploymentGateEngine:
    def __init__(self, settings: Settings | None = None) -> None
    def evaluate(self, risk: RiskAssessment, diff: SchemaDiff,
                 impacted: list[ImpactedAsset]) -> DeploymentGate
        # score >= settings.risk_reject_threshold          -> REJECTED
        # score >= settings.risk_approval_threshold        -> REQUIRES_APPROVAL
        # breaking changes present but score below         -> APPROVED_WITH_CONDITIONS
        # otherwise                                        -> APPROVED
        # required_approvers = distinct owners of tier_1 impacted assets.
```

---

## 3. Migration, rollback, deployment — stream **MIGRATION**

### `app/engines/migration_generator.py`

Deterministic expand/migrate/contract SQL generation (no LLM).

```python
class MigrationGenerator:
    def __init__(self, settings: Settings | None = None) -> None
    def generate(self, diff: SchemaDiff, impacted: list[ImpactedAsset],
                 catalog: Catalog) -> MigrationPlan
```

A renamed column (e.g. `age` → `birth_date`) must produce the full safe pattern:
add new column → backfill in batches of `settings.default_backfill_batch_size`
→ dual-write/compat view → notify each owning team → verify → drop old column
after `settings.default_deprecation_window_days`. SQL must be valid PostgreSQL
and reference real table/column names from the diff.

### `app/engines/rollback_generator.py`

```python
class RollbackGenerator:
    def __init__(self, settings: Settings | None = None) -> None
    def generate(self, diff: SchemaDiff, migration: MigrationPlan) -> RollbackPlan
        # Steps are the inverse of the migration in reverse order.
        # point_of_no_return names the first irreversible step (usually the drop).
```

### `app/services/deployment_service.py`

```python
class DeploymentService:
    def __init__(self, session_factory=None) -> None
    def simulate(self, report: ChangeReport) -> dict[str, Any]
        # {"deployment_id", "decision", "confidence", "blocking_reasons",
        #  "conditions", "required_approvers", "simulation_log": [
        #     {"step","status","message","timestamp"}]}
        # 6-8 realistic steps: preflight, schema validation, lineage check,
        # contract check, dependency smoke test, gate decision.
    def approve(self, deployment_id: str, *, actor: str, comment: str | None = None) -> dict
    def reject(self, deployment_id: str, *, actor: str, reason: str) -> dict
    def history(self) -> list[dict[str, Any]]
```

Persistence goes through the DB stream's `DeploymentRepository` (§5).

---

## 4. AI agents + orchestration — stream **AGENTS**

Every agent subclasses a common base, emits an `AgentTraceEntry`, and **must
degrade gracefully when no LLM key is configured** (`settings.llm_enabled is
False` → the offline provider already returns deterministic text; agents must
still return well-formed objects built from the deterministic engines).

### `app/agents/base.py`

```python
@dataclass
class AgentContext:
    catalog: Catalog
    store: GraphStore
    llm: LLMProvider
    settings: Settings

class BaseAgent(ABC):
    name: AgentName
    def __init__(self, ctx: AgentContext) -> None
    @abstractmethod
    def run(self, state: "PipelineState") -> "PipelineState"
    def _complete_json(self, system: str, user: str, *, fallback: dict) -> dict
        # calls the LLM, parses JSON, returns `fallback` on any error/offline
    def _trace(self, summary: str, *, started: float, tokens: int | None = None,
               status: str = "completed", error: str | None = None) -> AgentTraceEntry
```

### `app/agents/pipeline_state.py`

```python
class PipelineState(BaseModel):
    from_version: str; to_version: str
    title: str | None = None; author: str | None = None
    diff: SchemaDiff | None = None
    impacted: list[ImpactedAsset] = []
    lineage: LineageGraph | None = None
    risk: RiskAssessment | None = None
    migration: MigrationPlan | None = None
    rollback: RollbackPlan | None = None
    explanation: AIExplanation | None = None
    gate: DeploymentGate | None = None
    trace: list[AgentTraceEntry] = []
    errors: list[str] = []
```

### Agents (one file each, all in `app/agents/`)

| File | Class | Wraps |
|---|---|---|
| `schema_agent.py` | `SchemaAgent` | `SchemaDiffEngine` — sets `state.diff` |
| `lineage_agent.py` | `LineageAgent` | `LineageService` + `ImpactEngine` — sets `state.impacted`, `state.lineage` |
| `impact_agent.py` | `ImpactAgent` | `RiskEngine` + `DeploymentGateEngine` — sets `state.risk`, `state.gate` |
| `migration_agent.py` | `MigrationAgent` | `MigrationGenerator` (+ LLM narrative) — sets `state.migration` |
| `rollback_agent.py` | `RollbackAgent` | `RollbackGenerator` — sets `state.rollback` |
| `explanation_agent.py` | `ExplanationAgent` | LLM only, with deterministic fallback — sets `state.explanation` |
| `chat_agent.py` | `ChatAgent` | retrieval over catalog+graph, see below |

The LLM's role in schema/lineage/impact/migration agents is **enrichment of
narrative fields only**. Numbers, SQL and asset lists always come from the
deterministic engines so the demo is reproducible without an API key.

`ChatAgent` has a different shape:

```python
class ChatAnswer(BaseModel):
    answer: str
    citations: list[dict[str, str]]        # {asset_id, name, asset_type, reason}
    suggested_questions: list[str]
    trace: list[AgentTraceEntry]

class ChatAgent(BaseAgent):
    def answer(self, question: str, *,
               history: list[dict[str, str]] | None = None,
               report: ChangeReport | None = None) -> ChatAnswer
```

It must resolve entity mentions (`customer_id`, `age`, `Sales Dashboard`) to
graph nodes, traverse downstream, and answer "what breaks if I remove X" from
real lineage — grounded, with citations, even in offline mode.

### `app/agents/orchestrator.py`

```python
class ChangeAnalysisPipeline:
    def __init__(self, ctx: AgentContext) -> None
    def run(self, from_version: str, to_version: str, *,
            title: str | None = None, author: str | None = None) -> ChangeReport

def build_pipeline() -> ChangeAnalysisPipeline    # wires catalog/store/llm singletons
```

Use **LangGraph** (`StateGraph`) for the agent DAG when `langgraph` imports
successfully; fall back to sequential execution otherwise. Both paths must
produce an identical `ChangeReport`. Order: schema → lineage → impact →
(migration ∥ rollback) → explanation. `report_id` format: `chg_<8 hex chars>`.

---

## 5. Persistence, auth, dashboard aggregation — stream **DB**

### `app/db/session.py`

```python
engine, SessionLocal, Base
def get_session() -> Iterator[Session]      # FastAPI dependency, closes on exit
def session_scope() -> ContextManager[Session]
def init_db() -> None                       # create_all
```

SQLite needs `connect_args={"check_same_thread": False}`.

### `app/db/models/` — SQLAlchemy 2.0 declarative (`Mapped` / `mapped_column`)

`user.py` → `User(id, username, email, full_name, hashed_password, role,
avatar_color, is_active, created_at)`
`change_report.py` → `ChangeReportRecord(id, title, from_version, to_version,
risk_score, risk_level, breaking_changes, impacted_assets, status, author,
payload JSON, created_at)` — `payload` stores the full serialised `ChangeReport`.
`deployment.py` → `DeploymentRecord(id, report_id, decision, status, confidence,
actor, comment, simulation_log JSON, created_at, decided_at)`
`notification.py` → `NotificationRecord(id, channel, recipient, subject, body,
status, report_id, sent_at)`
`audit.py` → `AuditLogRecord(id, actor, action, resource_type, resource_id,
detail, ip_address, created_at)`
`chat.py` → `ChatSessionRecord(id, user_id, title, created_at)`,
`ChatMessageRecord(id, session_id, role, content, citations JSON, created_at)`

### `app/db/repositories.py`

```python
class ChangeReportRepository:
    def __init__(self, session: Session)
    def save(self, report: ChangeReport, *, author: str, status: str = "analyzed") -> None
    def get(self, report_id: str) -> ChangeReport | None
    def list_summaries(self, *, limit: int = 50) -> list[dict[str, Any]]   # ChangeSummary shape
    def count_since(self, days: int) -> int

class DeploymentRepository / NotificationRepository / AuditRepository / ChatRepository
    # mirror the endpoints in CONTRACTS.md §2.8/§2.10/§2.9
```

### `app/core/security.py`

```python
def hash_password(raw: str) -> str
def verify_password(raw: str, hashed: str) -> bool
def create_access_token(subject: str, *, role: str,
                        expires_minutes: int | None = None) -> tuple[str, int]  # (token, expires_in_s)
def decode_access_token(token: str) -> dict[str, Any]   # raises AuthenticationError
```

Use `passlib[bcrypt]` if importable, else a stdlib PBKDF2-SHA256 fallback so the
app never hard-fails on a missing wheel.

### `app/services/audit_service.py`, `app/services/notification_service.py`

```python
class AuditService:
    def record(self, *, actor: str, action: str, resource_type: str,
               resource_id: str | None = None, detail: str | None = None,
               ip_address: str | None = None) -> None
    def list(self, *, actor: str | None = None, action: str | None = None,
             page: int = 1, page_size: int = 50) -> dict[str, Any]

class NotificationService:
    def send(self, *, channel: NotificationChannel | str, recipient: str,
             subject: str, body: str, report_id: str | None = None) -> dict[str, Any]
        # Slack/Teams simulator: renders a realistic payload, marks it "sent", persists.
    def notify_owners(self, report: ChangeReport) -> list[dict[str, Any]]
    def list(self, *, limit: int = 100) -> list[dict[str, Any]]
```

### `app/services/dashboard_service.py`

```python
class DashboardService:
    def __init__(self, session: Session, catalog: Catalog, store: GraphStore) -> None
    def summary(self) -> dict[str, Any]     # exactly CONTRACTS.md §2.2
```

Trends are 30 daily points ending today, deterministically generated from a
fixed seed so charts look real and stable across restarts.

### `app/db/seed/demo_seed.py`

```python
def seed_demo_data(*, force: bool = False) -> dict[str, int]
```

Creates the three demo users (`admin/admin123`, `engineer/engineer123`,
`analyst/analyst123` — roles admin / data_engineer / analyst), ~30 days of
historical deployments (mix of success/failure), matching audit entries and
notifications. Idempotent: a second call without `force` is a no-op.

---

## 6. HTTP layer — stream **API**

**The response shapes are already declared in `frontend/src/types/api.ts` —
read that file and match it exactly.** `docs/CONTRACTS.md` §2 is the route list.

### `app/schemas/` — Pydantic request/response DTOs

`auth.py`, `schema.py`, `lineage.py`, `report.py`, `assets.py`, `deployment.py`,
`chat.py`, `common.py` (`ErrorEnvelope`, `Page[T]`). Response models reuse
domain models where they already match; DTOs exist only where the wire shape
differs (e.g. `SchemaDiffResponse` adds `summary_counts`, computed from the
`SchemaDiff.summary_counts()` method).

### `app/api/deps.py`

```python
def get_db() -> Iterator[Session]
def get_catalog_dep() -> Catalog
def get_graph_store_dep() -> GraphStore
def get_pipeline_dep() -> ChangeAnalysisPipeline
def get_current_user(...) -> User                 # HTTPBearer; raises 401
def require_role(*roles: UserRole) -> Callable    # dependency factory
def get_request_actor(...) -> str
```

### `app/api/v1/routers/` — one module per resource

`auth.py`, `dashboard.py`, `schema.py`, `lineage.py`, `change_report.py`,
`migration.py`, `rollback.py`, `assets.py`, `deployment.py`, `chat.py`,
`notifications.py`, `audit.py`, `webhooks.py`.
Each exposes `router = APIRouter(prefix=..., tags=[...])`.
`app/api/v1/__init__.py` exposes `api_router` combining all of them.

### `app/main.py`

```python
def create_app() -> FastAPI
app = create_app()
```

Responsibilities: `configure_logging()`, CORS from `settings.cors_origins`,
mount `api_router` at `settings.api_v1_prefix`, `GET /health` (unauthenticated,
returns app/db/graph/llm health), OpenAPI at `/api/docs`, a global `AppError`
handler rendering `{"error": {"code","message","detail"}}` with the right status,
a catch-all 500 handler, a request-id + timing middleware, and a **lifespan that
calls `app.services.bootstrap.bootstrap_platform()`** (signature below — this
module is written by the integrator, treat it as existing):

```python
# app/services/bootstrap.py  — OWNED BY THE INTEGRATOR, do not create
def bootstrap_platform(*, force: bool = False) -> dict[str, Any]
```

Bootstrap failures must be logged and **must not** prevent the app from starting.

---

## 7. Synthetic data + remaining metadata — stream **DATA**

Owns `metadata/apis/apis.json`, `metadata/pipelines/pipelines.json`,
`metadata/lineage/contracts.json`, `backend/scripts/generate_synthetic_data.py`,
`seed/data/*.csv`. **Do not modify `metadata/schemas/v1.json` or `v2.json`** —
they are frozen; read them and conform.

Formats are in CONTRACTS.md §1.4–§1.6. Critical requirements:

- Every `depends_on` entry must reference a **real** `table.column` present in
  `metadata/schemas/v1.json`. A typo here silently breaks the lineage graph, so
  validate before finishing.
- Coverage: every one of the 12 tables must appear in at least one pipeline, and
  the `customers.age` column must be depended on by at least one dashboard KPI,
  one ML model, one API endpoint and one data contract — that is what makes the
  headline v1→v2 demo land.
- `generate_synthetic_data.py`: argparse (`--seed`, `--output-dir`, `--rows`),
  Faker, deterministic under a fixed seed, referentially consistent (order
  `customer_id`s must exist in customers, etc.), headers exactly matching the
  v1 column names and types. Row counts per CONTRACTS.md §1.8.
- Write a `seed/data/README.md` documenting regeneration.

---

## 8. Frontend — streams **FE-CORE** and **FE-PAGES**

Module paths and exports are already pinned in `docs/FRONTEND_CONTRACT.md`;
`@/lib/api.ts`, `@/lib/utils.ts`, `@/lib/constants.ts`, `@/types/api.ts`,
`@/hooks/queries.ts`, `@/hooks/useAuth.tsx`, all `@/components/ui/*` except
`dialog/sheet/toast`, and `@/components/lineage/*` + `@/components/schema/*`
**already exist — read them and use them, do not rewrite them.**

**FE-CORE owns:** `src/main.tsx`, `src/App.tsx`, `components/ui/{dialog,sheet,toast}.tsx`,
`components/layout/*`, `components/shared/*`, `components/charts/*`,
`pages/LoginPage.tsx`, `pages/DashboardPage.tsx`.

**FE-PAGES owns:** `pages/SchemaDiffPage.tsx`, `pages/ChangeReportListPage.tsx`,
`pages/ChangeReportDetailPage.tsx`, `pages/AssetsPage.tsx`, `pages/ChatPage.tsx`,
`pages/SettingsPage.tsx`, plus `components/report/*`, `components/assets/*`,
`components/chat/*`. It imports shared components from the FE-CORE paths listed
in FRONTEND_CONTRACT.md and trusts those signatures.

Both: TypeScript strict, no `any`, no `fetch` in components (use `@/lib/api`),
every list/detail view handles loading (`LoadingState`/`Skeleton`), error
(`ErrorState`) and empty (`EmptyState`) states. Must pass `npm run typecheck`.

---

## 9. Delivery — stream **DEVOPS-DOCS**

Owns `docker/`, `docker-compose.yml`, `Makefile`, `.env.example`, `.gitignore`,
`scripts/`, `README.md`, `docs/ARCHITECTURE.md`, `docs/API.md`, `docs/SETUP.md`,
`docs/DEMO_SCRIPT.md`, `docs/PITCH.md`, `docs/FUTURE_WORK.md`.
Does **not** touch application source.

`docker compose up` must bring up postgres, neo4j, redis, backend, frontend with
healthchecks and correct `depends_on` ordering. Also provide the zero-infra path
(SQLite + in-memory graph + offline LLM), which is the default and must be
documented first because it is what gets demoed.
