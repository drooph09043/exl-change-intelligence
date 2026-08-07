# EXL Change Intelligence Platform

**Answer "what breaks if I change this?" before you ship the schema change, not after the on-call page.**

Enterprise data estates are wired together by thousands of undocumented
dependencies: a dashboard KPI reading a column, a churn model trained on it, an
API contract that promises it will always be there. Schema changes ship
against a single downstream test suite, if that. The rest of the blast radius
is discovered in production.

The EXL Change Intelligence Platform takes a proposed schema change, builds the
real dependency graph across tables, dashboards, ML models, APIs, pipelines and
data contracts, and answers three questions deterministically before a human
has to guess:

1. **What actually breaks?** — a ranked list of impacted assets with a
   concrete failure sentence for each, not a vague "may be affected."
2. **How risky is this, and why?** — a 0–100 score built from six
   independently-explainable factors, not a black box.
3. **Should this deploy?** — an automated gate (approve / approve with
   conditions / require approval / reject) with named approvers and a
   generated expand/contract migration plan, so "safe" has a procedure attached.

## The story this platform is built to tell

RetailX's `customers` table renames `age` to `birth_date` (schema `v1` → `v2`).
Nobody flags it as risky — it's a rename, not a drop. But `customers.age` is
depended on by a dashboard KPI, a production churn model's top feature, a
customer API response field, and a formal data contract. Traversing the
lineage graph from that one column reaches dashboards, pipelines, APIs, models
and contracts that all silently break the next time they run. On the shipped
catalog this one change scores **94.7/100 (CRITICAL)**, reaches **36 impacted
assets**, and the deployment gate **REJECTS** it pending **15 named
approvers** — numbers computed by the deterministic engines, reproducible on
every run, not asserted by a language model. See `docs/DEMO_SCRIPT.md` for the
full walkthrough.

## Quickstart

### Path 1 — zero infrastructure (this is what gets demoed)

No database, no Neo4j, no API key. SQLite for persistence (created on first
run), an in-memory lineage graph, and an offline deterministic "LLM" that
composes narrative text from the same facts the engines computed — every
number, every SQL statement and every asset name always comes from the
deterministic engines, in both offline and hosted-model mode.

**Windows (PowerShell):**

```powershell
.\scripts\setup.ps1      # backend venv + frontend node_modules, copies .env
.\scripts\seed.ps1       # generates the synthetic dataset, sanity-checks the graph
.\scripts\dev.ps1        # backend :8000, frontend :5173
```

**macOS / Linux / Git Bash:**

```bash
./scripts/setup.sh
./scripts/seed.sh
./scripts/dev.sh
# or: make setup && make seed && make dev
```

What you can verify **today**, with no server at all — the engines run
standalone from a Python REPL and this is the command `scripts/setup.sh`
itself runs as its install check:

```bash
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

`uvicorn app.main:app` is real and verified: it boots, loads the catalog and
lineage graph, mounts every router, and the full HTTP round trip below
reproduces the console numbers above:

```bash
cd backend
python -c "
from fastapi.testclient import TestClient
from app.main import app
c = TestClient(app)
token = c.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']
h = {'Authorization': f'Bearer {token}'}
r = c.post('/api/change-report/analyze', headers=h, json={'from_version': 'v1', 'to_version': 'v2'})
body = r.json()
print(r.status_code, body['risk']['score'], body['risk']['level'], body['gate']['decision'], len(body['impacted_assets']))
"
# -> 201 94.7 critical rejected 36
```

63 backend tests pass (`cd backend && pytest -q`); the frontend typechecks
clean (`cd frontend && npm run typecheck`). `scripts/dev.ps1` / `scripts/dev.sh`
still check for `app/main.py` before starting the server and explain plainly
if a checkout is missing it, but in a normal clone of this repository it is
present and working.

### Path 2 — full infrastructure (Postgres + Neo4j + Redis, via Docker)

Use this to show the production deployment shape, or to exercise the Neo4j
`GraphStore` adapter behind the same port the in-memory adapter implements.

```bash
cp .env.example .env      # optional — every value has a working default
docker compose up --build
```

| Service | URL |
|---|---|
| Frontend | http://localhost:5173 |
| Backend | http://localhost:8000 |
| Health | http://localhost:8000/health |
| Neo4j Browser | http://localhost:7474 (`neo4j` / `exl_password`) |
| Postgres | `localhost:5432` (`exl` / `exl_password`, db `exl_cip`) |

See `docker/README.md` for the container topology and design decisions.

### Demo credentials

`admin/admin123` · `engineer/engineer123` · `analyst/analyst123`

Provisioned by `app/db/seed/demo_seed.py`, which runs automatically on
bootstrap (`app/services/bootstrap.py`, invoked from `app/main.py`'s lifespan)
— verified: `POST /api/auth/login` with `admin/admin123` returns a working
JWT against a freshly created SQLite database.

## Architecture, in one paragraph

Hexagonal / ports-and-adapters. Domain models and deterministic engines
(`diff_engine`, `impact_engine`, `risk_engine`, `gate`) know nothing about
Neo4j, Postgres or any LLM vendor — they depend only on the `GraphStore` and
`LLMProvider` ports. Seven AI agents (schema, lineage, impact, migration,
rollback, explanation, chat) wrap those engines in a LangGraph DAG and use the
LLM strictly for narrative enrichment; numbers, SQL and asset lists always come
from the engines so the platform is reproducible without a model in the loop.
Full detail, weights and diagrams: `docs/ARCHITECTURE.md`.

## Feature list

Built and verified — `docs/BUILD_STATUS.md` is the authoritative,
continuously-updated snapshot, but as of this writing the full stack below
boots, and `cd backend && pytest -q` passes 63/63 with the frontend
typechecking clean:

- Metadata catalog loader — 2 schema versions, 5 dashboards, 29 KPIs, 3 ML
  models, 4 APIs, 9 pipelines, 5 data contracts, tolerant of missing optional
  files.
- Lineage graph builder — 236 nodes / 691 edges from the catalog, zero
  unresolved references, zero orphan nodes, behind a swappable `GraphStore`
  port (in-memory today, Neo4j adapter included).
- Schema diff engine — table/column add/remove/rename, type, nullability,
  primary/foreign key and default changes, with rename detection.
- Impact engine — multi-source downstream traversal seeded from every changed
  asset, scored 0–100 per impacted node with a concrete, asset-type-specific
  failure sentence.
- Risk engine — six weighted, independently-explainable factors (breaking
  changes, blast radius, criticality, ML model exposure, data contract
  violations, PII exposure) summing to a 0–100 score with a written rationale.
- Deployment gate — threshold policy turning a risk score into
  approved / approved-with-conditions / requires-approval / rejected, with
  named required approvers drawn from tier-1 asset owners.
- Migration generator — deterministic PostgreSQL expand/backfill/dual-write/
  contract SQL for every diff change type, not just renames — plus a rollback
  generator that inverts the plan.
- The full LangGraph agent pipeline (schema → lineage → impact →
  migration ∥ rollback → explanation) plus a retrieval-grounded chat agent,
  behind `POST /api/change-report/analyze` and `POST /api/chat`.
- The FastAPI application (`app/main.py`) wiring every router — auth,
  dashboard, schema, lineage, change report, migration, rollback, assets,
  deployment, chat, notifications, audit, webhook simulator — onto the
  engines above, with JWT auth, a global error envelope, and a `/health`
  probe reporting app/db/graph/llm status.
- Persistence — SQLite/Postgres via SQLAlchemy, demo user + deployment
  history seeding (`app/db/seed/demo_seed.py`), audit log and notification
  (Slack/Teams simulator) services.
- Synthetic dataset generator — 12 tables, ~30k rows, referentially
  consistent, deterministic under `--seed`.
- Frontend — every route in `docs/FRONTEND_CONTRACT.md` has a page
  (login, dashboard, lineage, schema diff, change report list/detail, assets,
  chat, settings), the API client, typed models, auth hook, query hooks and
  21 UI primitives.

Not independently verified in this documentation pass — reasonable to expect
working given the above, but not click-tested end-to-end in a browser or
exercised against the Neo4j/Postgres compose stack:

- Full interactive frontend behaviour (the SPA typechecks clean and lints
  with 0 errors / 11 cosmetic `react-refresh` warnings, but was not visually
  driven in a browser as part of writing these docs).
- The Neo4j graph adapter and the full `docker compose up` stack, end-to-end.
- `RollbackGenerator` and the chat agent's answer quality beyond the shapes
  their tests assert.

Check `docs/BUILD_STATUS.md` for the current, authoritative state before a
live demo.

## Project layout

```
backend/
  app/
    core/        settings, exceptions, logging (app.core.config.Settings — every
                 tunable in the platform, see docs/ARCHITECTURE.md)
    domain/      enums, Pydantic models, the Catalog aggregate
    adapters/
      graph/     GraphStore port + in-memory and Neo4j adapters
      llm/       LLMProvider port + offline/OpenAI/Azure/Anthropic adapters
    engines/     diff, impact, risk, gate, migration/rollback generators —
                 deterministic, no LLM calls
    services/    catalog loader, graph builder, lineage service, bootstrap
    agents/      seven LangGraph-node agents wrapping the engines
    api/         FastAPI routers and dependencies
    db/          SQLAlchemy models, repositories, session, demo seeding
    schemas/     Pydantic request/response DTOs
  scripts/       generate_synthetic_data.py
  tests/         pytest suite
metadata/        the enterprise catalog as JSON: schemas, dashboards, models,
                 apis, pipelines, data contracts
seed/data/       generated synthetic CSVs (12 tables)
frontend/
  src/
    lib/         API client, formatting utilities, design tokens
    types/       TypeScript mirror of the REST contract
    hooks/       TanStack Query hooks, auth context
    components/  shared UI primitives, layout, charts, lineage, schema, report
    pages/       one file per route
docs/            architecture, API reference, setup, demo script, pitch,
                 future work — plus the binding contracts (CONTRACTS.md,
                 BUILD_SPEC.md, BUILD_STATUS.md, FRONTEND_CONTRACT.md)
docker/          Dockerfiles + nginx config for the full-infra path
scripts/         setup/seed/dev/test/demo-reset, .sh and .ps1
```

## Tech stack

**Backend:** Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2.0, LangGraph +
LangChain-core, Neo4j driver + NetworkX (in-memory graph fallback), python-jose
+ passlib for auth, Faker for synthetic data. Pinned versions in
`backend/requirements.txt`.

**Frontend:** Vite, React 18, TypeScript (strict), Tailwind CSS, TanStack Query
v5, React Router v6, React Flow v11, Recharts, lucide-react. Pinned versions in
`frontend/package.json`.

**Infrastructure (optional):** PostgreSQL 16, Neo4j 5 (APOC), Redis 7, nginx —
see `docker-compose.yml`. None of this is required for the zero-infra path.

## Documentation

| Doc | Contents |
|---|---|
| `docs/ARCHITECTURE.md` | Ports-and-adapters design, agent DAG, six-factor risk model, data flow, diagrams |
| `docs/API.md` | Every REST endpoint: method, path, auth, request/response shape |
| `docs/SETUP.md` | Prerequisites, both install paths, troubleshooting |
| `docs/DEMO_SCRIPT.md` | Timed 5-minute walkthrough with click paths and talking points |
| `docs/PITCH.md` | Problem, cost of the status quo, differentiation, business value, roadmap |
| `docs/FUTURE_WORK.md` | Honest list of what is next |
| `docs/BUILD_STATUS.md` | **Authoritative, current** snapshot of what is built vs. pending |
| `docs/CONTRACTS.md`, `docs/BUILD_SPEC.md`, `docs/FRONTEND_CONTRACT.md` | Interface contracts between the parallel workstreams |
