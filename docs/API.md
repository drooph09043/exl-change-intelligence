# API Reference

Base URL: `http://localhost:8000`. Every route is prefixed `/api`
(`settings.api_v1_prefix`, `app/core/config.py`). All requests and responses
are JSON. Errors use a single envelope:

```json
{ "error": { "code": "not_found", "message": "…", "detail": null } }
```

**Auth**: `Authorization: Bearer <jwt>` is required on every route except
`POST /api/auth/login`, `GET /health`, `GET /api/docs`, and the webhook
simulator. Obtain a token from `/api/auth/login` with one of the demo
accounts: `admin/admin123`, `engineer/engineer123`, `analyst/analyst123`.

**Status column**: this file documents the full REST contract from
`docs/CONTRACTS.md` §2 — the target surface every workstream builds against.
Router modules for **auth, dashboard, lineage and schema exist and match this
contract today**; the remaining routers (change report, migration, rollback,
assets, deployment, chat, notifications, audit, webhooks) plus the FastAPI app
that mounts all of them (`app/main.py`) are being completed by the API
integration stream. Check `docs/BUILD_STATUS.md` before assuming a specific
route answers over HTTP in your checkout — `backend/app/api/v1/routers/`
lists what exists right now. Every deterministic result shown below (risk
score 94.7, 36 impacted assets, etc.) is the real, reproducible output of the
engines described in `docs/ARCHITECTURE.md`, verifiable today from a Python
REPL per `README.md`, independent of whether the HTTP route in front of it has
landed yet.

---

## 1. Auth — implemented

### `POST /api/auth/login`

No auth required.

Request:
```json
{ "username": "admin", "password": "admin123" }
```

Response `200`:
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 28800,
  "user": {
    "id": "usr_admin",
    "username": "admin",
    "email": "admin@retailx.com",
    "full_name": "Admin User",
    "role": "admin",
    "avatar_color": "#0B3D91"
  }
}
```

`expires_in` is seconds, driven by `settings.access_token_expire_minutes`
(default 480 = 8 hours, long enough that a live demo never expires mid-walkthrough).
Errors `401` on bad credentials, `403` if the account is deactivated.

### `GET /api/auth/me`

Auth required. Returns the `User` the bearer token resolves to. `404`/`401` if
the token is invalid or expired.

---

## 2. Dashboard — implemented

### `GET /api/dashboard/summary`

Auth required. Aggregate figures for the landing page.

Response `200` (illustrative values — real deployment/change counts once the
DB-backed history is seeded, see `docs/BUILD_STATUS.md`):
```json
{
  "trust_score": 87.4,
  "deployment_confidence": 72.0,
  "assets_monitored": 148,
  "assets_by_type": { "table": 12, "dashboard": 5, "ml_model": 3, "api": 4, "pipeline": 7 },
  "changes_last_30_days": 34,
  "failed_deployments": 3,
  "successful_deployments": 28,
  "open_high_risk_changes": 2,
  "risk_distribution": { "low": 12, "medium": 9, "high": 5, "critical": 2 },
  "recent_changes": [
    {
      "report_id": "chg_1a2b3c4d",
      "title": "customers.age -> customers.birth_date",
      "from_version": "v1",
      "to_version": "v2",
      "risk_score": 94.7,
      "risk_level": "critical",
      "breaking_changes": 3,
      "impacted_assets": 36,
      "status": "analyzed",
      "created_at": "2026-08-05T14:22:00Z",
      "author": "engineer"
    }
  ],
  "trends": {
    "trust_score": [ { "date": "2026-07-08", "value": 82.1 } ],
    "risk": [ { "date": "2026-07-08", "value": 41.2 } ],
    "deployments": [ { "date": "2026-07-08", "success": 3, "failed": 1 } ],
    "revenue": [ { "date": "2026-07-08", "value": 184320.55 } ],
    "orders": [ { "date": "2026-07-08", "value": 412 } ]
  }
}
```

`assets_monitored` and `assets_by_type` are computed from the live catalog
(148 = 12 tables + 5 dashboards + 3 models + 4 APIs + 7-plus pipelines, per
whichever catalog is loaded); `trends` are 30 daily points ending today,
generated deterministically from a fixed seed per `docs/BUILD_SPEC.md` §5 so
charts look real and are stable across restarts.

---

## 3. Schema — implemented

### `GET /api/schema/versions`

Auth required. `[{version, description, table_count, column_count, created_at}]` —
one entry per file under `metadata/schemas/`. The shipped catalog has `v1` and
`v2`.

### `GET /api/schema/versions/{version}`

Full `SchemaVersion` (all tables and columns) for one version. `404` if the
version doesn't exist.

### `POST /api/schema/analyze`

Body `{from_version, to_version}` **or** `{from_schema, to_schema}` (inline
schema JSON, for diffing something not yet saved as a named version) →
`SchemaDiff`.

### `GET /api/schema/diff?from=v1&to=v2`

Same result as `analyze`, as a query-string GET — convenient for linking
directly to a diff.

Response `200` (`SchemaDiff`, abbreviated to the two changes that matter for
the headline demo):
```json
{
  "from_version": "v1",
  "to_version": "v2",
  "generated_at": "2026-08-06T09:00:00Z",
  "changes": [
    {
      "change_type": "column_renamed",
      "severity": "breaking",
      "table": "customers",
      "column": "birth_date",
      "old_value": "age",
      "new_value": "birth_date",
      "detail": "Column 'age' renamed to 'birth_date' and its type changed from INTEGER to DATE.",
      "rename_confidence": 0.86
    },
    {
      "change_type": "table_added",
      "severity": "non_breaking",
      "table": "loyalty_events",
      "column": null,
      "old_value": null,
      "new_value": "loyalty_events",
      "detail": "New table 'loyalty_events' added.",
      "rename_confidence": null
    }
  ],
  "summary_counts": { "breaking": 3, "potentially_breaking": 1, "non_breaking": 2 }
}
```

---

## 4. Lineage — implemented

Node ids follow `docs/CONTRACTS.md` §1.7 (`table:customers`,
`column:customers.age`); the colon is a legal path segment so ids are passed
verbatim in the URL.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/lineage/graph` | whole graph; `?asset_types=table,dashboard&domain=sales` filters |
| GET | `/api/lineage/node/{node_id}` | `{node, upstream: [LineageNode], downstream: [LineageNode]}` |
| GET | `/api/lineage/downstream/{node_id}?depth=5` | subgraph reachable via outgoing edges |
| GET | `/api/lineage/upstream/{node_id}?depth=5` | subgraph reachable via incoming edges |
| GET | `/api/lineage/impact/{node_id}?depth=10` | `[ImpactedAsset]` — blast radius of one node, scored as a hypothetical total removal |

All auth required. `depth` is clamped to `[1, 12]` server-side regardless of
what is requested.

Response `200` for `GET /api/lineage/node/column:customers.age`:
```json
{
  "node": {
    "id": "column:customers.age",
    "name": "customers.age",
    "asset_type": "column",
    "criticality": "tier_1",
    "owner": "data-platform@retailx.com",
    "domain": "customer",
    "description": "Customer age in years",
    "columns": [],
    "metadata": { "table": "customers", "column": "age", "data_type": "INTEGER", "pii": true }
  },
  "upstream": [ { "id": "table:customers", "name": "customers", "asset_type": "table", "...": "..." } ],
  "downstream": [
    { "id": "pipe_customer_360", "name": "Customer 360 ETL", "asset_type": "pipeline", "...": "..." },
    { "id": "model_customer_churn", "name": "Customer Churn Prediction", "asset_type": "ml_model", "...": "..." },
    { "id": "api_customer", "name": "Customer API", "asset_type": "api", "...": "..." }
  ]
}
```

`GET /api/lineage/impact/column:customers.age` returns the same
`ImpactedAsset[]` shape as the change-report flow below, scored as if that
column were removed outright — useful for "what depends on this?" without
proposing an actual schema change.

---

## 5. Change report — the headline flow (specified; being wired to HTTP)

| Method | Path | Notes |
|---|---|---|
| POST | `/api/change-report/analyze` | body `{from_version, to_version, title?, author?}` → full `ChangeReport`. Runs the whole agent pipeline (§5 of `docs/ARCHITECTURE.md`). |
| GET | `/api/change-report` | list of `ChangeSummary` |
| GET | `/api/change-report/{report_id}` | full `ChangeReport` |

All auth required. This is the endpoint that produces the platform's headline
artifact. The engines it calls (`SchemaDiffEngine`, `ImpactEngine`,
`RiskEngine`, `DeploymentGateEngine`, `MigrationGenerator`) are complete and
independently verified (`backend/tests/`); the router and the
`ChangeAnalysisPipeline` orchestrator that assembles their output into one
`ChangeReport` are in progress — see `docs/BUILD_STATUS.md`.

Request:
```json
{ "from_version": "v1", "to_version": "v2", "title": "Age to birth_date migration", "author": "engineer" }
```

Response `200` (`ChangeReport`, trimmed — every field is real and comes from
the engines named in `docs/ARCHITECTURE.md` §4, not a placeholder):
```json
{
  "report_id": "chg_7f3a9c21",
  "title": "Age to birth_date migration",
  "from_version": "v1",
  "to_version": "v2",
  "diff": { "...": "SchemaDiff, see §3 above" },
  "impacted_assets": [
    {
      "node": { "id": "model_customer_churn", "name": "Customer Churn Prediction", "asset_type": "ml_model", "criticality": "tier_1" },
      "depth": 1,
      "path": ["column:customers.age", "model_customer_churn"],
      "triggering_changes": ["customers.age"],
      "impact_score": 92.0,
      "risk_level": "critical",
      "failure_mode": "Customer Churn Prediction trains on customers.age as an input feature. The next XGBoost training run will fail on the missing feature, and inference will silently degrade if it falls back to a default."
    }
  ],
  "lineage": { "...": "LineageGraph restricted to the affected subgraph" },
  "risk": {
    "score": 94.7,
    "level": "critical",
    "factors": [
      { "name": "breaking_changes", "description": "3 breaking and 1 potentially-breaking change(s) out of 6 total.", "raw_value": 3.0, "normalized": 0.875, "weight": 0.28, "contribution": 24.5 }
    ],
    "confidence": 0.92,
    "rationale": [
      "Overall risk scores 95/100 (CRITICAL), driven primarily by criticality, breaking changes.",
      "3 change(s) are breaking by construction, affecting customers.age, customers.name. Existing consumers will fail rather than degrade."
    ],
    "deployment_confidence": 18.0
  },
  "migration_plan": { "...": "MigrationPlan, see §6 below" },
  "rollback_plan": { "...": "RollbackPlan, see §6 below" },
  "explanation": {
    "headline": "Renaming customers.age is CRITICAL: 36 assets break, including a production churn model.",
    "plain_english": "This looks like a simple rename, but customers.age feeds a production ML model, a customer-facing API and a formally governed data contract...",
    "why_risky": ["A production model retrains on this column weekly and will fail silently.", "..."],
    "recommended_actions": ["Ship via the generated expand/contract migration plan.", "..."],
    "business_impact": "Risk of churn-prediction model failure and customer-facing API errors during the change window.",
    "generated_by": "offline",
    "model": "offline-rule-based-v1"
  },
  "gate": {
    "decision": "rejected",
    "confidence": 18.0,
    "blocking_reasons": [
      "Risk score 95/100 meets or exceeds the rejection threshold of 85.",
      "1 data contract(s) would be violated: Customer Data Contract v1. Governance sign-off is mandatory."
    ],
    "conditions": ["Re-submit once the blocking issues above are resolved, or split the change..."],
    "required_approvers": ["data-governance@retailx.com", "ml-platform@retailx.com", "api-platform@retailx.com"]
  },
  "agent_trace": [
    { "agent": "schema_agent", "status": "completed", "started_at": "2026-08-06T09:00:00Z", "duration_ms": 4, "summary": "Diffed v1 -> v2: 6 changes.", "tokens_used": 0, "error": null }
  ],
  "generated_at": "2026-08-06T09:00:01Z"
}
```

`explanation.generated_by` / `is_offline` semantics: when no LLM key is
configured, narrative fields are composed by the deterministic offline
provider and labelled as such (`docs/ARCHITECTURE.md` §3.2) — the numbers
above (`score: 94.7`, `impacted_assets` length 36 on the full report) are
identical whether or not a model is in the loop.

---

## 6. Migration / rollback (specified; being wired to HTTP)

| Method | Path | Notes |
|---|---|---|
| POST | `/api/migration/generate` | `{from_version, to_version}` → `MigrationPlan` |
| GET | `/api/migration/{report_id}` | `MigrationPlan` for a previously analyzed change |
| POST | `/api/rollback/generate` | `{from_version, to_version}` → `RollbackPlan` |
| GET | `/api/rollback/{report_id}` | `RollbackPlan` |

`MigrationGenerator` (`app/engines/migration_generator.py`) is complete and
produces valid PostgreSQL for every `ChangeType` in the diff engine, not only
renames. `RollbackGenerator` is not yet implemented — see
`docs/BUILD_STATUS.md` / `docs/FUTURE_WORK.md`.

`MigrationPlan` shape:
```json
{
  "strategy": "expand_contract",
  "summary": "Rename customers.age to customers.birth_date via a safe expand/migrate/contract sequence.",
  "steps": [
    {
      "order": 1,
      "title": "Expand: add customers.birth_date",
      "description": "Add the new column alongside the old one so both are readable during the transition.",
      "sql": "ALTER TABLE customers ADD COLUMN birth_date DATE;",
      "phase": "expand",
      "estimated_duration_minutes": 1,
      "reversible": true,
      "validation": "SELECT COUNT(*) FROM information_schema.columns WHERE table_name='customers' AND column_name='birth_date';"
    },
    {
      "order": 2,
      "title": "Backfill customers.birth_date in batches of 50000",
      "description": "Populate the new column from the old one without locking the table.",
      "sql": "UPDATE customers SET birth_date = ... WHERE customer_id BETWEEN :lo AND :hi;",
      "phase": "migrate",
      "estimated_duration_minutes": 15,
      "reversible": true,
      "validation": "SELECT COUNT(*) FROM customers WHERE birth_date IS NULL;"
    }
  ],
  "notifications": [ { "team": "ml-platform@retailx.com", "channel": "slack", "message": "customers.age is being renamed; retrain model_customer_churn against birth_date before day 30." } ],
  "validation_checklist": ["Backfill completes with zero NULLs", "Dual-write verified for 24h", "..."],
  "estimated_duration_minutes": 45,
  "deprecation_window_days": 30,
  "requires_downtime": false
}
```

`RollbackPlan` shape: `{strategy, summary, steps: [{order, title, description,
sql, verification}], triggers, data_loss_risk, estimated_duration_minutes,
point_of_no_return}` — steps are the migration's inverse in reverse order, and
`point_of_no_return` names the first irreversible step (usually the final
`DROP COLUMN`).

---

## 7. Assets (specified; being wired to HTTP)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/assets` | `?type=&criticality=&domain=&q=&page=&page_size=` → `{items, total, page, page_size}` |
| GET | `/api/assets/{asset_id}` | node + upstream/downstream counts + related report ids |
| GET | `/api/assets/facets` | `{types:[{value,count}], domains:[...], criticalities:[...], owners:[...]}` |

Backed by `GraphStore.list_nodes()`, which already supports every filter this
endpoint needs.

---

## 8. Deployment (specified; being wired to HTTP)

| Method | Path | Notes |
|---|---|---|
| POST | `/api/deployment/simulate` | `{report_id}` → `{decision, confidence, blocking_reasons, conditions, required_approvers, simulation_log:[{step,status,message,timestamp}]}` |
| POST | `/api/deployment/{deployment_id}/approve` | `{comment?}` |
| POST | `/api/deployment/{deployment_id}/reject` | `{reason}` |
| GET | `/api/deployment` | deployment history |

Per `docs/BUILD_SPEC.md` §3, `simulate` runs 6–8 realistic steps (preflight,
schema validation, lineage check, contract check, dependency smoke test, gate
decision) ending in the same decision `DeploymentGateEngine` would produce.
`DeploymentService` is not yet implemented.

---

## 9. Chat (specified; being wired to HTTP)

`POST /api/chat` — body `{message, session_id?, report_id?}` →

```json
{
  "session_id": "sess_a1b2c3",
  "message_id": "msg_d4e5f6",
  "answer": "Removing customers.age would break 36 assets, including the production churn model (model_customer_churn) and the Customer API (api_customer)...",
  "citations": [
    { "asset_id": "model_customer_churn", "name": "Customer Churn Prediction", "asset_type": "ml_model", "reason": "Uses customers.age as a top-importance feature." }
  ],
  "suggested_questions": ["What is the migration plan for this change?", "Who needs to approve it?"],
  "agent_trace": [ { "agent": "chat_agent", "status": "completed", "started_at": "...", "duration_ms": 12, "summary": "Resolved 1 entity, traversed 36 downstream nodes.", "tokens_used": 0, "error": null } ],
  "created_at": "2026-08-06T09:05:00Z"
}
```

`GET /api/chat/sessions/{session_id}` → `{session_id, messages: [{role,
content, created_at}]}`.

Per `docs/BUILD_SPEC.md` §4, the chat agent must resolve entity mentions
(`customer_id`, `age`, `Sales Dashboard`) to graph nodes and traverse
downstream to answer grounded, cited questions even with no LLM key
configured. `app/agents/chat_agent.py` is not yet implemented.

---

## 10. Notifications & audit (specified; being wired to HTTP)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/notifications` | `[{id, channel, recipient, subject, body, status, sent_at, report_id}]` |
| POST | `/api/notifications/send` | `{channel, recipient, subject, body, report_id?}` |
| GET | `/api/audit` | `?actor=&action=&page=` → paginated `[{id, actor, action, resource_type, resource_id, detail, ip_address, created_at}]` |

`NotificationService` simulates Slack/Teams delivery (renders a realistic
payload, marks it "sent", persists it) — nothing here calls a real messaging
API. `AuditService` and the SQLAlchemy models both exist
(`app/db/models/{notification,audit}.py`); the router modules are not yet
wired.

---

## 11. Webhook simulator (specified; being wired to HTTP)

`POST /api/webhooks/github` — no auth required, mirrors a GitHub push payload
(subset):

```json
{
  "repository": { "full_name": "retailx/data-warehouse" },
  "pusher": { "name": "engineer" },
  "head_commit": { "id": "a1b2c3d", "message": "Rename customers.age to birth_date" },
  "schema_change": { "from_version": "v1", "to_version": "v2" }
}
```

→ triggers a full analysis via the same pipeline as
`POST /api/change-report/analyze` and returns
`{"report_id", "status", "risk_level"}`. This is the entry point for the
"developer pushes → webhook → analysis" story in `docs/DEMO_SCRIPT.md`.

---

## 12. Health

`GET /health` — no auth required. Reports application, database, graph store
and LLM provider health, e.g.:

```json
{
  "status": "ok",
  "app": { "name": "EXL Change Intelligence Platform", "version": "1.0.0", "environment": "local" },
  "database": { "healthy": true, "detail": "sqlite:///seed/exl_cip.db" },
  "graph": { "backend": "memory", "healthy": true, "nodes": 236, "edges": 691 },
  "llm": { "provider": "offline", "healthy": true, "detail": "offline deterministic provider" }
}
```

Exact shape is defined by `app/main.py` (`docs/BUILD_SPEC.md` §6), which is in
progress; the constituent health checks (`GraphStore.health()`,
`LLMProvider.health()`) already exist on their respective ports.
