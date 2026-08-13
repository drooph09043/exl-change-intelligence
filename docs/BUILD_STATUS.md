# Build Status

Snapshot of what is implemented and verified, and what remains. Read together
with `docs/BUILD_SPEC.md` (original target signatures),
`docs/PRODUCTION_READINESS.md` (the current hardening inventory and roadmap)
and `docs/VERIFIED_IMPACT_ENGINE.md` (the novel verification capability).

Last updated: 2026-08-13.

## Verified working

The full 7-agent LangGraph pipeline (schema → lineage → impact →
**verification** → migration → rollback → explanation) runs end-to-end with
zero infrastructure and no API key:

```bash
cd backend && python -c "
from app.agents.orchestrator import build_pipeline
report = build_pipeline().run('v1', 'v2')
print(report.risk.score, report.risk.level.value, report.gate.decision.value, len(report.impacted_assets))
print(report.verification.overall_trust_score, report.verification.confirmed_breakages)
"
```

Current output: `94.7 critical rejected 36` for the risk/gate line (unchanged
by the verification agent — it only adds to the report), and a
`< 100.0 >= 1` verification line — the Verified Impact Engine independently
confirms at least one real, reproduced breakage and finds genuine metadata
drift (see `docs/VERIFIED_IMPACT_ENGINE.md`).

`cd backend && python -m pytest tests -q` → **84 passed**.
`cd backend && python -c "import app.main"` → boots cleanly (a benign,
pre-existing passlib/bcrypt version-probe warning is expected and non-fatal).
`cd frontend && npm run typecheck && npm run build` → both pass.
`docker compose config` → validates cleanly (Postgres, Neo4j, Redis, backend,
frontend).

| Layer | Module | State |
|---|---|---|
| Domain | `app/domain/{enums,models,catalog}.py` | Complete, incl. `ShadowDependency`/`LineageVerification`/`ExecutionProof`/`VerificationReport` |
| Core | `app/core/{config,exceptions,logging,security,metrics}.py` | Complete |
| Adapters | `app/adapters/graph/*`, `app/adapters/llm/*`, `app/adapters/cache/*` | Complete, all with graceful in-memory/offline/no-op fallback |
| Engines | `app/engines/{diff,impact,risk,gate,migration_generator,rollback_generator,verification_engine}.py` | Complete |
| Services | `app/services/{catalog,graph_builder,lineage_service,dashboard_service,audit_service,notification_service,deployment_service,bootstrap,sandbox_db}.py` | Complete |
| Agents | `app/agents/{schema,lineage,impact,verification,migration,rollback,explanation,chat}_agent.py`, `orchestrator.py` | Complete — LangGraph DAG + sequential fallback, verified to produce identical reports |
| DB | `app/db/**` (SQLAlchemy models, repositories, seed), `alembic.ini`, `migrations/` | Complete — SQLite auto-creates tables; Postgres deployments run `alembic upgrade head` |
| API | `app/main.py`, `app/api/**`, `app/schemas/**`, `/metrics` | Complete — 15 routers, security headers, login rate limiting, Prometheus metrics |
| Metadata | `metadata/**` (schemas, dashboards, models, apis, pipelines, contracts) | Complete |
| Frontend | All 9 pages incl. `VerificationPanel` on `ChangeReportDetailPage` | Complete |
| CI | `.github/workflows/ci.yml` | Complete — backend (ruff/mypy/pytest) + frontend (lint/typecheck/build) jobs on push/PR to `main` |

Catalog loads 2 schema versions, 5 dashboards, 29 KPIs, 3 ML models, 4 APIs,
9 pipelines, 5 data contracts. Graph builds to **236 nodes / 691 edges with zero
unresolved references and zero orphan nodes**; all 12 tables are covered by at
least one pipeline.

## Known, documented debt (not blocking, tracked in `docs/PRODUCTION_READINESS.md`)

- `mypy app` surfaces 21 pre-existing type errors (missing third-party stubs
  for `passlib`/`jose`/`anthropic`/`networkx`, plus a handful of genuine
  narrowing gaps) — CI runs it non-blocking (`continue-on-error`) rather than
  silently skipping it.
- `npm run lint` surfaces 11 pre-existing `react-refresh/only-export-components`
  warnings (files that pair a component with an exported constant) — CI runs
  it non-blocking for the same reason.
- Neither backlog was introduced by this round of work; both predate it and
  are listed here rather than fixed blind, since fixing them safely means
  installing type-stub packages and/or splitting existing component files —
  changes with their own review surface.

## Notes for whoever resumes

- **Rename seeding is subtle and already solved** in `impact_engine.py`. The
  diff reports a rename under its *new* name (`customers.birth_date`), but every
  downstream consumer is wired to the *old* one (`customers.age`). Impact
  traversal must seed from the pre-change identity or the blast radius comes back
  almost empty — this was a real bug, caught and fixed. `_SeededChange` carries
  both identities so reports name the column a reader recognises.
- The platform is designed to run with **zero infrastructure**: SQLite,
  in-memory graph, offline deterministic LLM, no-op cache. Keep that path
  working — it is what gets demoed. All numbers, SQL and asset lists must come
  from the deterministic engines, never from a model.
- Risk weights and gate thresholds live in `app/core/config.py`, not in the
  engines. The Verified Impact Engine's two layers (`ShadowLineageDetector`,
  `ExecutableProofEngine`) are likewise deterministic and never call an LLM —
  see `docs/VERIFIED_IMPACT_ENGINE.md`.
