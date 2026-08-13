# Production Readiness — Strategy and Inventory

This is the complete strategy for taking EXL Change Intelligence from "works
end-to-end in a demo" to "production ready," and an honest account of what was
actually built in this round versus what's deliberately deferred. The
governing principle throughout: **build the highest-leverage items now, and
document the rest with a real reason** rather than attempting a shallow pass
over everything.

Read alongside `docs/BUILD_STATUS.md` (current verified state),
`docs/FUTURE_WORK.md` (the deferred roadmap in full), and
`docs/VERIFIED_IMPACT_ENGINE.md` (the novel capability added alongside this
hardening work).

## What "production ready" meant coming in

The platform already ran the full 7-agent pipeline end-to-end with real
metadata, real numbers and a working frontend — verified directly
(`docs/BUILD_STATUS.md`). What it lacked was everything *around* that correct
core: a way to evolve the database schema safely, a cache for the one genuinely
expensive computation, a CI gate, basic hardening against the obvious
first-week attacks, and visibility into what the running service is doing.
None of that is glamorous; all of it is what "production" actually means.

## What was built this round

### 1. Database migrations (Alembic)

`backend/alembic.ini` + `backend/migrations/env.py`, wired to
`app.db.session.Base.metadata` and `get_settings().database_url`, with one
initial autogenerate revision matching the shipped SQLAlchemy models exactly
(user, audit, change_report, chat, deployment, notification). SQLite installs
keep auto-creating tables on boot (unchanged, zero-friction demo path);
Postgres deployments run `alembic upgrade head`.

### 2. Redis actually wired

`app/adapters/cache/` — a `CacheStore` port (`base.py`) with a `redis_store.py`
adapter and a `null_store.py` no-op fallback, following the same
graceful-degradation pattern as the graph and LLM adapters: if
`cache_enabled` is false or Redis is unreachable, the platform falls back to
the no-op store and keeps serving — it never fails startup over a cache. New
`Settings` fields: `cache_enabled`, `redis_url`, `cache_ttl_seconds`. Wired
into `dashboard_service.py`'s summary aggregation, `lineage_service.py`'s
graph queries, and the Verified Impact Engine's report (keyed by
`from_version,to_version`) — the one part of the pipeline with real, if
small, recomputation cost (rebuilding the sandbox database).

### 3. CI/CD

`.github/workflows/ci.yml`: a `backend` job (`ruff check`, `mypy app`,
`pytest tests`, installing `requirements-dev.txt`) and a `frontend` job
(`npm ci`, `npm run lint`, `npm run typecheck`, `npm run build`), both on
push/PR to `main`. No deploy step — there's no target infrastructure in this
environment to deploy to (see `docs/FUTURE_WORK.md`).

Two pre-existing debt items were found while wiring this up and are run
**non-blocking** (`continue-on-error: true`) rather than either silently
skipped or fixed blind under CI-authoring pressure:

- `mypy app` — 21 pre-existing errors: missing third-party type stubs
  (`passlib`, `jose`, `anthropic`, `networkx`), plus a handful of genuine
  narrowing gaps (e.g. `Optional[str]` reaching a callsite that assumes
  `str`). None were introduced by this round — one narrowing gap *was*
  introduced by the new `verification_engine.py` and was fixed directly
  (an `assert` documenting the caller's already-enforced invariant) rather
  than added to the backlog.
- `npm run lint` — 11 pre-existing `react-refresh/only-export-components`
  warnings (`--max-warnings 0`, so these currently fail the step outright).
  All are files that pair a component with an exported constant/hook; fixing
  them means splitting existing files, which is more than a "wire up CI"
  change should carry.

Both are called out in `docs/BUILD_STATUS.md`'s "known, documented debt"
section so they don't quietly rot as invisible red X's nobody looks at.

Separately: **41 mechanical ruff violations** (33 f-string-missing-
placeholders, 7 unused-import, 1 unused-variable) were found pre-existing
across the codebase and *were* cleaned up before CI landed — these were
zero-risk, auto-fixable, non-semantic changes (`ruff check --fix`), unlike the
mypy/eslint debt above which requires real design decisions (stub packages,
file splits) to resolve properly. Also added: `__init__.py` to six packages
(`app`, `app/adapters`, `app/adapters/graph`, `app/adapters/llm`,
`app/agents/prompts`, `app/core`, `app/domain`) that were implicit namespace
packages — harmless at runtime, but it caused a real `mypy` failure
(`Duplicate module named "base"`, since `adapters/graph/base.py` and
`adapters/llm/base.py` collided with no package boundary between them).

### 4. Security hardening (scoped)

- **Startup guard**: `Settings.check_production_safety()` refuses to boot when
  `environment == "production"` and `jwt_secret_key` is still the shipped
  default — the one check in the platform designed to crash the process
  rather than degrade, because booting production with a known secret is
  worse than not booting.
- **Security headers**: `SecurityHeadersMiddleware` in `app/main.py` attaches
  `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` and
  `Strict-Transport-Security` to every response.
- **Login rate limiting**: a sliding-window counter on
  `POST /api/auth/login`, keyed by client IP via the cache store
  (`login_rate_limit_max_attempts` / `_window_seconds` in `Settings`). No-ops
  to "unlimited" when caching is disabled — consistent with the rest of the
  platform's degrade-don't-die posture — but the counting/threshold logic
  itself is proven under test with a real (fake, in-test) stateful cache.
- **Deferred, documented, not implemented**: refresh-token rotation and
  fine-grained RBAC beyond role labels — both need a real identity provider
  or a much more detailed authorization model to design against, neither of
  which exists in this environment. See `docs/FUTURE_WORK.md`.

### 5. Observability

`prometheus-client` + `app/core/metrics.py` (`http_requests_total` counter,
`http_request_duration_seconds` histogram, both labeled by method, matched
route template — not raw URL, to bound cardinality — and status code) and a
new unauthenticated `GET /metrics` route, alongside the existing `GET /health`
liveness/readiness probe (unchanged).

### 6. The Verified Impact Engine

The genuinely novel capability requested alongside this hardening work — see
`docs/VERIFIED_IMPACT_ENGINE.md` for the full design. In short: two
independent, deterministic, LLM-free verification layers (static shadow-
lineage detection against real SQL/formulas, dynamic executable proof against
a sandbox database) that close the platform's own admitted weak point — a
hand-maintained metadata graph nobody had independently checked against
reality until now.

## Known environment limitation (flagged, not worked around)

A side request in this session — `npx skills@latest add mattpocock/skills` —
is blocked in this environment: the installed CLI requires Node ≥22.20.0, and
the system has v18.19.1 with no `nvm` installed to manage multiple versions.
Upgrading Node system-wide is a machine-level change outside this repository's
scope, so it was not attempted silently. This is unrelated to the platform's
own production readiness — it's a tooling gap in the sandbox this session ran
in, recorded here for visibility rather than fixed with a workaround.

## Verification performed

- `pytest tests -q` → 84 passed.
- `python -c "import app.main"` → boots cleanly.
- `ruff check .` → clean (post-fix).
- `mypy app` → 21 pre-existing errors, none introduced by this round; CI runs
  it non-blocking.
- `npm run typecheck && npm run build` → both pass.
- `npm run lint` → 11 pre-existing warnings, none introduced by this round;
  CI runs it non-blocking.
- `docker compose config` → validates cleanly (Postgres, Neo4j, Redis,
  backend, frontend services, all networks/volumes resolve).
