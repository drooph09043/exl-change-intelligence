# Integration Contracts

Single source of truth for the interfaces between independently-built modules.
**Any change to this file must be agreed by all owners.**

Ownership map:

| Area | Path | Owner |
|---|---|---|
| Backend application | `backend/app/**` | Core |
| Metadata catalog + synthetic data | `metadata/**`, `seed/**`, `backend/scripts/generate_synthetic_data.py` | Data |
| Frontend | `frontend/**` | UI |
| Documentation | `docs/**` (except this file) | Docs |

---

## 1. Metadata catalog file formats

All files live under `metadata/` and are **JSON**, UTF-8, 2-space indented, with
stable `id` fields in `snake_case`. The backend loads them at startup via
`app.services.catalog.CatalogLoader`; the shapes below are strict.

### 1.1 `metadata/schemas/<version>.json` — schema versions

```jsonc
{
  "version": "v1",
  "description": "RetailX production schema, baseline",
  "tables": [
    {
      "name": "customers",
      "description": "Master customer record",
      "owner": "data-platform@retailx.com",
      "domain": "customer",
      "criticality": "tier_1",            // tier_1 | tier_2 | tier_3
      "columns": [
        {
          "name": "customer_id",
          "data_type": "INTEGER",
          "nullable": false,
          "primary_key": true,
          "unique": true,
          "default": null,
          "foreign_key": null,             // or "orders.order_id"
          "description": "Surrogate key",
          "pii": false,
          "tags": ["key"]
        }
      ]
    }
  ]
}
```

Required versions: `v1.json`, `v2.json`. `v2` **must** differ from `v1` by at
least: `customers.age` removed, `customers.birth_date` added, plus a handful of
other realistic changes (type change, nullability change, added column,
added table) so the diff engine has range to show.

### 1.2 `metadata/dashboards/dashboards.json`

```jsonc
{
  "dashboards": [
    {
      "id": "dash_sales",
      "name": "Sales Dashboard",
      "description": "...",
      "owner": "analytics@retailx.com",
      "domain": "sales",
      "criticality": "tier_1",
      "tool": "PowerBI",                  // PowerBI | Tableau | Looker
      "refresh_schedule": "hourly",
      "monthly_views": 14320,
      "kpis": [
        {
          "id": "kpi_revenue",
          "name": "Revenue",
          "description": "...",
          "formula": "SUM(orders.total_amount)",
          "depends_on": ["orders.total_amount", "orders.order_status"]
        }
      ],
      "depends_on": ["orders.total_amount", "customers.customer_id"]  // table.column refs
    }
  ]
}
```

Five dashboards required, with ids:
`dash_sales`, `dash_customer_analytics`, `dash_inventory`, `dash_finance`,
`dash_executive`. `dash_executive` must depend on KPIs from the other four
(model it by also listing the other dashboards' ids in `upstream_dashboards`).

### 1.3 `metadata/models/ml_models.json`

```jsonc
{
  "models": [
    {
      "id": "model_customer_churn",
      "name": "Customer Churn Prediction",
      "description": "...",
      "owner": "ml-platform@retailx.com",
      "framework": "XGBoost",
      "version": "3.2.1",
      "criticality": "tier_1",
      "status": "production",             // production | staging | retired
      "training_frequency": "weekly",
      "business_metric": "Retention uplift, $2.4M annualised",
      "features": [
        { "name": "customer_age", "source": "customers.age", "importance": 0.21 }
      ],
      "depends_on": ["customers.age", "orders.order_id"]
    }
  ]
}
```

Three models required: `model_customer_churn`, `model_demand_forecast`,
`model_fraud_detection`.

### 1.4 `metadata/apis/apis.json`

```jsonc
{
  "apis": [
    {
      "id": "api_customer",
      "name": "Customer API",
      "description": "...",
      "owner": "api-platform@retailx.com",
      "base_path": "/v1/customers",
      "criticality": "tier_1",
      "consumers": ["Mobile App", "Partner Portal"],
      "monthly_calls": 48000000,
      "endpoints": [
        {
          "method": "GET",
          "path": "/v1/customers/{customer_id}",
          "description": "...",
          "request_schema": { "customer_id": "integer" },
          "response_schema": {
            "customer_id": "integer",
            "name": "string",
            "age": "integer"
          },
          "depends_on": ["customers.customer_id", "customers.name", "customers.age"]
        }
      ],
      "depends_on": ["customers.customer_id", "customers.name", "customers.age"]
    }
  ]
}
```

Four APIs required: `api_customer`, `api_orders`, `api_inventory`, `api_payment`.

### 1.5 `metadata/pipelines/pipelines.json`

```jsonc
{
  "pipelines": [
    {
      "id": "pipe_customer_360",
      "name": "Customer 360 ETL",
      "description": "...",
      "owner": "data-eng@retailx.com",
      "orchestrator": "Airflow",
      "schedule": "0 2 * * *",
      "criticality": "tier_1",
      "sla_minutes": 90,
      "sql": "SELECT customer_id, name, age FROM customers ...",
      "depends_on": ["customers.customer_id", "customers.age"],
      "produces": ["customer_360"]        // table names this pipeline writes
    }
  ]
}
```

At least 6 pipelines, covering every source table.

### 1.6 `metadata/lineage/contracts.json` — data contracts

```jsonc
{
  "contracts": [
    {
      "id": "contract_customer_v1",
      "name": "Customer Data Contract v1",
      "owner": "data-governance@retailx.com",
      "criticality": "tier_1",
      "consumers": ["api_customer", "model_customer_churn"],
      "guarantees": ["customers.customer_id is stable", "customers.age is non-null"],
      "depends_on": ["customers.customer_id", "customers.age"],
      "sla": "99.9% freshness within 1h"
    }
  ]
}
```

### 1.7 Node id convention (critical for lineage)

| Asset | id format | Example |
|---|---|---|
| table | `table:<name>` | `table:customers` |
| column | `column:<table>.<col>` | `column:customers.age` |
| dashboard | the `id` field | `dash_sales` |
| kpi | the `id` field | `kpi_revenue` |
| ml model | the `id` field | `model_customer_churn` |
| api | the `id` field | `api_customer` |
| pipeline | the `id` field | `pipe_customer_360` |
| contract | the `id` field | `contract_customer_v1` |

`depends_on` entries are **always** written as bare `table.column` or `table`
strings; the graph builder converts them to the `column:`/`table:` id form.

### 1.8 Synthetic data

`seed/data/*.csv`, one file per table in schema `v1`, headers exactly matching
the `v1` column names. Row counts: customers 1000, orders 10000, products 500,
payments 5000, inventory 2000, stores 50, employees 300, suppliers 120,
shipments 6000, reviews 4000, marketing 200, returns 800. Generated by
`backend/scripts/generate_synthetic_data.py` (Faker, `--seed` for determinism).

---

## 2. REST API contract

Base URL `http://localhost:8000`, all routes prefixed `/api`. All responses are
JSON. Errors use:

```json
{ "error": { "code": "not_found", "message": "…", "detail": null } }
```

Auth: `Authorization: Bearer <jwt>` on everything except `/api/auth/login`,
`/health`, `/api/docs`.

### 2.1 Auth

| Method | Path | Body | Response |
|---|---|---|---|
| POST | `/api/auth/login` | `{username, password}` | `{access_token, token_type, expires_in, user}` |
| GET | `/api/auth/me` | — | `User` |

`User`: `{id, username, email, full_name, role, avatar_color}`
Demo credentials: `admin/admin123`, `engineer/engineer123`, `analyst/analyst123`.

### 2.2 Dashboard

`GET /api/dashboard/summary` →

```jsonc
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
  "recent_changes": [ ChangeSummary ],
  "trends": {
    "trust_score": [ { "date": "2026-07-01", "value": 82.1 } ],
    "risk": [ { "date": "2026-07-01", "value": 41.2 } ],
    "deployments": [ { "date": "2026-07-01", "success": 3, "failed": 1 } ],
    "revenue": [ { "date": "2026-07-01", "value": 184320.55 } ],
    "orders": [ { "date": "2026-07-01", "value": 412 } ]
  }
}
```

`ChangeSummary`: `{report_id, title, from_version, to_version, risk_score,
risk_level, breaking_changes, impacted_assets, status, created_at, author}`

### 2.3 Schema

| Method | Path | Notes |
|---|---|---|
| GET | `/api/schema/versions` | `[{version, description, table_count, column_count, created_at}]` |
| GET | `/api/schema/versions/{version}` | full `SchemaVersion` |
| POST | `/api/schema/analyze` | body `{from_version, to_version}` **or** `{from_schema, to_schema}` inline → `SchemaDiff` |
| GET | `/api/schema/diff?from=v1&to=v2` | `SchemaDiff` |

`SchemaDiff`: `{from_version, to_version, generated_at, changes: [SchemaChange], summary_counts}`
`SchemaChange`: `{change_type, severity, table, column, old_value, new_value, detail, rename_confidence}`

### 2.4 Lineage

| Method | Path | Notes |
|---|---|---|
| GET | `/api/lineage/graph` | whole graph; `?asset_types=table,dashboard&domain=sales&depth=` filters |
| GET | `/api/lineage/node/{node_id}` | `{node, upstream: [...], downstream: [...]}` |
| GET | `/api/lineage/downstream/{node_id}?depth=5` | `LineageGraph` |
| GET | `/api/lineage/upstream/{node_id}?depth=5` | `LineageGraph` |
| GET | `/api/lineage/impact/{node_id}` | `[ImpactedAsset]` |

`LineageGraph`: `{nodes: [LineageNode], edges: [LineageEdge], root_ids: []}`
`LineageNode`: `{id, name, asset_type, criticality, owner, domain, description, columns, metadata}`
`LineageEdge`: `{source, target, relationship, columns, transformation}`

### 2.5 Change report (the headline flow)

| Method | Path | Notes |
|---|---|---|
| POST | `/api/change-report/analyze` | body `{from_version, to_version, title?, author?}` → full `ChangeReport`. Runs the whole LangGraph pipeline. |
| GET | `/api/change-report` | list of `ChangeSummary` |
| GET | `/api/change-report/{report_id}` | full `ChangeReport` |

`ChangeReport`: `{report_id, title, from_version, to_version, diff, impacted_assets,
lineage, risk, migration_plan, rollback_plan, explanation, gate, agent_trace, generated_at}`

`RiskAssessment`: `{score, level, factors:[{name, description, raw_value, normalized, weight, contribution}], confidence, rationale, deployment_confidence}`
`ImpactedAsset`: `{node, depth, path, triggering_changes, impact_score, risk_level, failure_mode}`
`AIExplanation`: `{headline, plain_english, why_risky, recommended_actions, business_impact, generated_by, model}`
`DeploymentGate`: `{decision, confidence, blocking_reasons, conditions, required_approvers}`
`AgentTraceEntry`: `{agent, status, started_at, duration_ms, summary, tokens_used, error}`

### 2.6 Migration / rollback

| Method | Path | Notes |
|---|---|---|
| POST | `/api/migration/generate` | `{from_version, to_version}` → `MigrationPlan` |
| GET | `/api/migration/{report_id}` | `MigrationPlan` |
| POST | `/api/rollback/generate` | `{from_version, to_version}` → `RollbackPlan` |
| GET | `/api/rollback/{report_id}` | `RollbackPlan` |

`MigrationPlan`: `{strategy, summary, steps:[{order, title, description, sql, phase, estimated_duration_minutes, reversible, validation}], notifications, validation_checklist, estimated_duration_minutes, deprecation_window_days, requires_downtime}`
`RollbackPlan`: `{strategy, summary, steps:[{order, title, description, sql, verification}], triggers, data_loss_risk, estimated_duration_minutes, point_of_no_return}`

### 2.7 Assets

| Method | Path | Notes |
|---|---|---|
| GET | `/api/assets` | `?type=&criticality=&domain=&q=&page=&page_size=` → `{items, total, page, page_size}` |
| GET | `/api/assets/{asset_id}` | node + upstream/downstream counts + related report ids |
| GET | `/api/assets/facets` | `{types:[{value,count}], domains:[...], criticalities:[...], owners:[...]}` |

### 2.8 Deployment

| Method | Path | Notes |
|---|---|---|
| POST | `/api/deployment/simulate` | `{report_id}` → `{decision, confidence, blocking_reasons, conditions, required_approvers, simulation_log:[{step,status,message,timestamp}]}` |
| POST | `/api/deployment/{deployment_id}/approve` | `{comment?}` |
| POST | `/api/deployment/{deployment_id}/reject` | `{reason}` |
| GET | `/api/deployment` | deployment history |

### 2.9 Chat

`POST /api/chat` body `{message, session_id?, report_id?}` →
`{session_id, message_id, answer, citations:[{asset_id, name, asset_type, reason}], suggested_questions:[], agent_trace:[AgentTraceEntry], created_at}`

`GET /api/chat/sessions/{session_id}` → `{session_id, messages:[{role, content, created_at}]}`

### 2.10 Notifications & audit

| Method | Path | Notes |
|---|---|---|
| GET | `/api/notifications` | `[{id, channel, recipient, subject, body, status, sent_at, report_id}]` |
| POST | `/api/notifications/send` | `{channel, recipient, subject, body, report_id?}` |
| GET | `/api/audit` | `?actor=&action=&page=` → paginated `[{id, actor, action, resource_type, resource_id, detail, ip_address, created_at}]` |

### 2.11 Webhook simulator

`POST /api/webhooks/github` — GitHub push payload (subset):
`{repository:{full_name}, pusher:{name}, head_commit:{id,message}, schema_change:{from_version,to_version}}`
→ triggers a full analysis and returns `{report_id, status, risk_level}`.

---

## 3. Frontend conventions

- Vite + React 18 + TypeScript (strict) + Tailwind CSS + TanStack Query v5 +
  React Router v6 + React Flow v11 + Recharts + lucide-react.
- shadcn-style primitives hand-rolled under `src/components/ui/` (no CLI needed):
  `button, card, badge, input, label, table, tabs, dialog, select, skeleton,
  separator, avatar, tooltip, progress, alert, scroll-area, sheet, textarea, toast`.
- Brand palette (EXL): primary `#0B3D91` … accent `#00A3E0`; risk colours
  low `#10B981`, medium `#F59E0B`, high `#F97316`, critical `#EF4444`.
- All API access goes through `src/lib/api.ts` (single axios/fetch client that
  injects the JWT and unwraps the error envelope). No `fetch` calls in components.
- Types mirroring section 2 live in `src/types/api.ts` and are the only place
  API shapes are declared.
- Dev server proxies `/api` → `http://localhost:8000` (configured in `vite.config.ts`),
  so the frontend never hardcodes a backend host.
- Pages: `/login`, `/` (Dashboard), `/lineage`, `/schema-diff`, `/change-report`,
  `/change-report/:id`, `/assets`, `/chat`, `/settings`.
