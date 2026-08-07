# Build Status

Snapshot of what is implemented and verified, and what remains. Read together
with `docs/BUILD_SPEC.md`, which pins the signatures of everything below.

Last updated: 2026-08-06.

## Verified working

Run from `backend/` with no infrastructure and no API key:

```bash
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
```

Current output: `94.7 critical rejected 36`.

| Layer | Module | State |
|---|---|---|
| Domain | `app/domain/{enums,models,catalog}.py` | Complete |
| Core | `app/core/{config,exceptions,logging}.py` | Complete |
| Adapters | `app/adapters/graph/*`, `app/adapters/llm/*` | Complete |
| Engines | `app/engines/diff_engine.py` | Complete |
| Engines | `app/engines/impact_engine.py` | Complete |
| Engines | `app/engines/risk_engine.py` | Complete |
| Engines | `app/engines/gate.py` | Complete |
| Services | `app/services/catalog.py` | Complete |
| Services | `app/services/graph_builder.py` | Complete |
| Services | `app/services/lineage_service.py` | Complete |
| Metadata | `metadata/**` (schemas, dashboards, models, apis, pipelines, contracts) | Complete |
| Prompts | `app/agents/prompts/templates.py` | Complete |
| Frontend | `lib/`, `types/`, `hooks/`, `components/ui/*` (17), `components/{lineage,schema}/*`, `pages/LineagePage.tsx` | Complete |

Catalog loads 2 schema versions, 5 dashboards, 29 KPIs, 3 ML models, 4 APIs,
9 pipelines, 5 data contracts. Graph builds to **236 nodes / 691 edges with zero
unresolved references and zero orphan nodes**; all 12 tables are covered by at
least one pipeline.

## Not yet built

Ordered by dependency. Each item's target signature is already pinned in
`BUILD_SPEC.md` at the referenced section.

| # | Module | Spec |
|---|---|---|
| 1 | `app/engines/migration_generator.py` | §3 |
| 2 | `app/engines/rollback_generator.py` | §3 |
| 3 | `app/services/deployment_service.py` | §3 |
| 4 | `app/agents/*` + `orchestrator.py` (7 agents, LangGraph DAG) | §4 |
| 5 | `app/db/**`, `app/core/security.py`, audit/notification/dashboard services | §5 |
| 6 | `app/services/bootstrap.py` (integration glue) | §6 |
| 7 | `app/main.py`, `app/api/**`, `app/schemas/**` | §6 |
| 8 | `backend/scripts/generate_synthetic_data.py` + `seed/data/*.csv` | §7 |
| 9 | Frontend: `main.tsx`, `App.tsx`, layout/shared/charts, 8 pages | §8 |
| 10 | `docker/`, `docker-compose.yml`, `scripts/`, README + docs | §9 |

`app/schemas/{__init__,common}.py` exist as partial stubs from an interrupted
run; treat them as unverified and reconcile against §6 before use.

## Notes for whoever resumes

- **Rename seeding is subtle and already solved** in `impact_engine.py`. The
  diff reports a rename under its *new* name (`customers.birth_date`), but every
  downstream consumer is wired to the *old* one (`customers.age`). Impact
  traversal must seed from the pre-change identity or the blast radius comes back
  almost empty — this was a real bug, caught and fixed. `_SeededChange` carries
  both identities so reports name the column a reader recognises.
- The platform is designed to run with **zero infrastructure**: SQLite,
  in-memory graph, offline deterministic LLM. Keep that path working — it is
  what gets demoed. All numbers, SQL and asset lists must come from the
  deterministic engines, never from a model.
- Risk weights and gate thresholds live in `app/core/config.py`, not in the
  engines.
