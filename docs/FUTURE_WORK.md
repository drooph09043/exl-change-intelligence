# Future Work

Honest, concrete list of what is intentionally not built, and why. Everything
in the original `docs/BUILD_SPEC.md` build-out is now complete and verified
(`docs/BUILD_STATUS.md`); this document covers what's genuinely beyond that
spec. See `docs/PRODUCTION_READINESS.md` for the fuller inventory of what
*was* added for production-readiness in the most recent round of work, and
what from that list was deliberately deferred.

## Roadmap — not attempted, and why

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
  none of the downstream engines need to change. Not attempted: needs real
  credentials against real external systems, which this sandbox doesn't have.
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
  Documented in `docs/PRODUCTION_READINESS.md` alongside refresh-token
  rotation, which has the same "no real IdP to integrate with here" blocker.
- **Historical trend accuracy.** `DashboardService.summary().trends` generates
  30 days of deterministic synthetic points so the dashboard looks populated
  from a fresh seed. Real trend data — actual risk scores and deployment
  outcomes over time — only starts accumulating once the platform is used
  continuously; the synthetic trend generator should be retired once real
  history exists.
- **Load and scale testing.** `impact_paths()` is proven correct and fast on
  a 236-node/691-edge demo graph, and the Verified Impact Engine's sandbox
  rebuild is proven cheap at the demo's 12-table scale. Enterprise estates can
  be orders of magnitude larger; neither the in-memory adapter's traversal,
  the Neo4j adapter's Cypher, nor the sandbox DB approach have been profiled
  at that scale. Not attempted: needs real production-scale infrastructure to
  measure against, not a bigger synthetic fixture.
- **Deployment target (k8s manifests, real TLS termination, autoscaling).**
  `docker-compose.yml` is the only deployment artifact. There is no target
  cluster in this environment to design against, so container orchestration
  manifests would be speculative rather than tested.
- **Pre-existing lint/type debt.** 21 `mypy` errors and 11 `eslint` warnings
  predate this round of work (see `docs/PRODUCTION_READINESS.md` for the
  breakdown) and are non-blocking in CI rather than silently ignored. Clearing
  them is mechanical but touches many files outside this round's scope.

## Verified Impact Engine — natural extensions

The engine added in this round (`docs/VERIFIED_IMPACT_ENGINE.md`) has two
concrete next steps, deliberately out of scope for the first version:

- **Executable proof for dashboards and ML models.** Only pipelines get the
  dynamic (`ExecutableProofEngine`) treatment today, because they're the only
  asset type with a full, runnable `SELECT` on file — dashboards have bare KPI
  formulas and models have no SQL at all. Proving a dashboard's KPI or a
  model's feature query would need a synthetic "wrap it in a runnable query"
  step, not just a transpile.
- **Confidence-weighted shadow lineage.** The static detector currently treats
  every undeclared/stale finding equally. Weighting by how central the
  column is (e.g. read by 5 pipelines vs. 1) would let a future risk score
  incorporate lineage trust directly, not just report it alongside the risk
  score.
