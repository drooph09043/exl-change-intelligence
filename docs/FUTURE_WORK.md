# Future Work

Honest, concrete list. Split into "finishing the pinned spec" (work already
scoped in `docs/BUILD_SPEC.md`, being built by parallel streams as this is
written — check `docs/BUILD_STATUS.md` for current state) and "beyond the
spec" (genuinely new work, not yet designed in detail).

## Finishing the pinned spec

Ordered by dependency, mirroring `docs/BUILD_STATUS.md`'s "not yet built"
table at the time this document was written:

1. **`app/engines/rollback_generator.py`** — deterministic inverse of the
   migration plan, in reverse order, naming the first irreversible step
   (`point_of_no_return`). `MigrationGenerator` is complete; this is a
   comparatively contained follow-on.
2. **`app/services/deployment_service.py`** — the simulate/approve/reject/history
   surface backing `POST /api/deployment/simulate` and friends. Needs the DB
   repositories, which exist (`app/db/repositories.py`).
3. **`app/agents/orchestrator.py`** and **`app/agents/chat_agent.py`** — the
   LangGraph `StateGraph` wiring the six pipeline agents (schema, lineage,
   impact, migration, rollback, explanation — five of which already exist as
   standalone agent classes) into one `ChangeAnalysisPipeline.run()`, plus the
   retrieval-grounded chat agent, which is a different shape (no pipeline
   state, direct entity resolution against the graph).
4. **`app/main.py` + the remaining routers** — `app/api/v1/routers/{auth,
   dashboard,lineage,schema}.py` exist and match `docs/CONTRACTS.md`;
   `change_report.py`, `migration.py`, `rollback.py`, `assets.py`,
   `deployment.py`, `chat.py`, `notifications.py`, `audit.py`, `webhooks.py`
   plus the `api_router` combiner and the FastAPI `create_app()` lifespan do
   not exist yet. This is the single highest-leverage remaining piece: most of
   the engine and service layer beneath it is already done and tested.
5. **`app/services/{audit_service,notification_service,dashboard_service}.py`** —
   `AuditService`/`NotificationService` are referenced defensively by
   `auth.py` (best-effort, catches `ImportError`) but not yet implemented;
   `DashboardService` backs `GET /api/dashboard/summary`'s live aggregation
   (the router exists, but its illustrative response in `docs/API.md` §2
   needs this service to become real).
6. **Frontend pages beyond lineage** — `SchemaDiffPage`, `ChangeReportListPage`,
   `ChangeReportDetailPage`, `AssetsPage`, `ChatPage`, `SettingsPage`, plus
   `components/report/*`, `components/assets/*`, `components/chat/*`. The
   foundation (`lib/api.ts`, `types/api.ts`, `hooks/queries.ts`, `useAuth`,
   all UI primitives, `App.tsx`/`main.tsx`) is built; these are the remaining
   page-level assemblies.
7. **`app/db/seed/demo_seed.py`** — creates the three demo users and ~30 days
   of synthetic deployment/audit history. `scripts/seed.sh`/`.ps1` already
   call it defensively and explain what's missing if it isn't there yet.

## Beyond the spec

Concrete, not yet designed in detail:

- **Redis is provisioned, not used.** `docker-compose.yml` stands up a Redis
  container specifically so the deployment topology is honest about where
  this belongs, but no code path reads it today (`docs/ARCHITECTURE.md` §8).
  The two obvious uses: (a) caching `ChangeReport` and lineage-graph query
  results so repeated dashboard/report loads don't re-run the full traversal,
  and (b) a background job queue so `POST /api/change-report/analyze` can
  return immediately with a `PENDING` status and let the frontend poll or
  subscribe, instead of blocking on the full agent pipeline synchronously.
- **Real schema-change sources.** The webhook simulator
  (`POST /api/webhooks/github`) takes a hand-built payload naming two
  already-loaded schema versions. A real integration would connect to an
  actual CI/CD pipeline or migration tool (Alembic, Liquibase, dbt) and diff
  against the live warehouse schema, not two static JSON files.
- **Real metadata ingestion.** The catalog is hand-authored JSON under
  `metadata/`. A production deployment needs connectors that pull this from
  where it actually lives: a BI tool's API for dashboards, an MLflow/SageMaker
  registry for models, an API gateway's OpenAPI specs, an orchestrator's DAG
  definitions for pipelines — reconciled into the same `Catalog` shape so
  none of the downstream engines need to change.
- **Multi-schema / multi-database support.** The diff and impact engines
  operate on one `SchemaVersion` pair at a time, scoped to a single logical
  database. Real estates span multiple databases and multiple schema
  evolution timelines; extending the model to a graph of schemas rather than
  a single versioned one is a real design problem, not a small patch.
- **Confidence-aware rename detection at scale.** `rename_confidence` exists
  in the `SchemaChange` shape today for the single-rename demo case. A
  catalog with hundreds of tables changing simultaneously needs the diff
  engine's rename heuristic validated against many more shapes of change
  (multi-column renames, table splits/merges) before it can be trusted at
  that scale.
- **Real notification delivery.** `NotificationService` is specified as a
  Slack/Teams *simulator* — it renders a realistic payload and marks it sent,
  but never calls a real webhook. Wiring actual Slack/Teams/email delivery is
  a deliberately separate, later step so the demo never depends on external
  credentials.
- **RBAC beyond role labels.** `UserRole` (admin / data_engineer / analyst /
  viewer) exists, but fine-grained authorization (who can approve which
  tier's deployments, who can see which domain's assets) is not yet designed.
- **Historical trend accuracy.** `DashboardService.summary().trends` is
  specified to generate 30 days of deterministic synthetic points
  (`docs/BUILD_SPEC.md` §5) so the dashboard looks populated from a fresh
  seed. Real trend data — actual risk scores and deployment outcomes over
  time — only starts accumulating once the platform is used continuously;
  the synthetic trend generator should be retired once real history exists.
- **Load and scale testing of the graph traversal.** `impact_paths()` is
  proven correct and fast on a 236-node/691-edge demo graph. Enterprise
  estates can have orders of magnitude more assets; the in-memory adapter's
  traversal algorithm and the Neo4j adapter's Cypher have not been profiled
  at that scale.
