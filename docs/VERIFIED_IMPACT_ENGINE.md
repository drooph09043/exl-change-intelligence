# The Verified Impact Engine

## The gap this closes

Every impact-assessment feature this platform already had — and every
lineage tool in this space generally — ultimately trusts a hand-maintained
metadata graph. Here that's `depends_on` arrays in `metadata/**/*.json`,
which the platform's own docs admit are hand-authored JSON
(`docs/FUTURE_WORK.md`). That's a real trust gap: a change can look safe
purely because the graph doesn't know about a real consumer, or look unsafe
because the graph still lists a dependency that was refactored away months
ago. No amount of graph traversal fixes that — the graph itself might be
wrong.

The Verified Impact Engine closes that gap with two independent,
**deterministic, LLM-free** verification layers, run on every pipeline
analysis alongside the existing risk/impact/migration/rollback agents
(`app/agents/verification_agent.py`, the 4th node in the LangGraph pipeline,
between `impact` and `migration`). Consistent with the platform's existing
invariant that engines never call an LLM (`docs/ARCHITECTURE.md` §3.2), both
layers are pure computation over real artifacts already on disk.

## Layer 1 — Shadow Lineage Detection (static)

`ShadowLineageDetector` (`app/engines/verification_engine.py`) parses every
pipeline's real SQL and every dashboard KPI's real formula with `sqlglot`,
resolves table aliases from `FROM`/`JOIN` clauses, and extracts the actual
`table.column` references the SQL touches. It then diffs that against the
asset's declared `depends_on` list, producing three buckets per asset:

- **Confirmed** — declared and found in the SQL. The trustworthy case.
- **Undeclared ("shadow") dependencies** — found in the SQL but *not*
  declared. The dangerous unknown-unknown: a schema change looks safe because
  the graph simply doesn't know this consumer exists.
- **Stale declarations** — declared but *not* found in the current SQL.
  Metadata that's drifted from reality, in the opposite direction: false
  alarms today, and a sign the metadata isn't being kept current.

Each asset gets a **Lineage Trust Score** (0–100):
`100 * confirmed / (confirmed + undeclared + stale)`. An asset with no
SQL/formula on file (some catalog entries are metadata-only) is reported
honestly as `parsed=False` with a full-trust score and an explanatory note —
never faked as independently verified when it wasn't.

### A real finding, not a synthetic one

Running this detector against the whole shipped catalog surfaces a genuine
case of metadata drift the platform's own authors didn't catch: the KPI
**`kpi_gross_revenue`** ("Gross Revenue") declares

```json
"depends_on": ["orders.total_amount", "orders.order_status", "orders.order_date"]
```

but its actual formula —

```sql
SUM(CASE WHEN orders.order_status IN ('shipped','delivered') THEN orders.total_amount ELSE 0 END)
```

— never references `order_date` at all. That's a **stale dependency**: real
drift in already-shipped, hand-authored metadata, caught by parsing the
formula that actually runs rather than trusting the list next to it. It was
not injected to manufacture a demo finding — it's what running the detector
against the real catalog actually produces
(`backend/tests/test_verification_engine.py::test_verification_engine_composes_both_layers_into_one_report`
pins this exact finding as a regression check).

By contrast, running the same detector against all 9 shipped **pipelines**
(as opposed to KPIs) finds zero shadow or stale dependencies — the pipeline
SQL and their `depends_on` lists agree completely
(`test_shadow_lineage_detector_reports_full_trust_for_every_shipped_pipeline`).
That's also a real, defensible claim a static graph alone can't make: "691
declared edges, independently verified against real SQL where SQL exists" is
a materially stronger statement than "691 declared edges."

## Layer 2 — Executable Impact Proof (dynamic)

`ExecutableProofEngine` goes further than parsing: it actually **runs** each
impacted pipeline's real SQL and proves whether it breaks.

For every pipeline impacted by a proposed change:

1. Build one shared baseline sandbox and one shared post-change sandbox — a
   real, ephemeral SQLite database, built once from the 12 CSVs in
   `seed/data/*.csv` (`app/services/sandbox_db.py`), reused across every
   impacted pipeline rather than rebuilt per pipeline.
2. Apply the change's destructive DDL (`COLUMN_RENAMED`, `COLUMN_REMOVED`,
   `TABLE_RENAMED`, `TABLE_REMOVED` — the only change types that actually
   threaten existing consumer SQL; additive/type/nullability changes are
   skipped since SQLite doesn't enforce them and they don't break a running
   query) to the post-change sandbox only.
3. Transpile the pipeline's real Postgres SQL to SQLite with
   `sqlglot.transpile(sql, read="postgres", write="sqlite")` — this is what
   makes running real, unmodified production SQL (`::date` casts,
   `FILTER (WHERE ...)`, etc.) against SQLite actually work, instead of
   hand-rewriting dialect quirks for each pipeline.
4. Run the transpiled SQL against both sandboxes and record: did it succeed,
   how many rows, or the literal database error.

`breaks = (baseline_status == "success" and post_change_status == "error")`
— the pipeline ran fine before, and now genuinely doesn't. That's a concrete
artifact — "we ran it, and here is the exact error" — that no purely
declarative lineage tool produces, only pipelines get this treatment: they're
the only asset type with a full, runnable `SELECT` on file (dashboards have
bare KPI expressions, models have none).

### The flagship demo case

The platform's headline demo diff (`v1` → `v2`) renames both
`customers.age → customers.birth_date` and
`orders.total_amount → orders.order_total`. Running the proof engine against
every pipeline impacted by that diff:

| Pipeline | Breaks? | Real error |
|---|---|---|
| `pipe_customer_360` | Yes | `no such column: c.age` |
| `pipe_daily_sales_agg` | Yes | `no such column: o.total_amount` |
| `pipe_marketing_attribution` | Yes | `no such column: c.age` |
| `pipe_payment_reconciliation` | Yes | `no such column: o.total_amount` |
| `pipe_product_performance` | **No** | — reads only `products`/`suppliers`/`reviews` columns |
| `pipe_returns_analysis` | Yes | `no such column: o.total_amount` |
| `pipe_workforce_productivity` | Yes | `no such column: o.total_amount` |

`pipe_product_performance` genuinely doesn't touch either renamed column —
the engine correctly reports it as unaffected rather than flagging it out of
caution, which matters exactly as much as correctly flagging the ones that do
break: a tool that cries wolf on everything is as useless as one that misses
real breaks.

## Composition

`VerificationEngine.verify(diff, impacted)` runs both layers and returns one
`VerificationReport`:

- `lineage_verifications` — static, covers **every** pipeline and KPI in the
  whole catalog, independent of which specific change is being analyzed.
- `execution_proofs` — dynamic, scoped to **only** the pipelines the current
  diff actually impacts.
- `overall_trust_score`, `shadow_dependency_count`, `stale_dependency_count`,
  `confirmed_breakages` — headline numbers surfaced on the frontend's
  "Verified impact" tab (`components/report/VerificationPanel.tsx`) as a
  trust gauge, a per-asset drift list, and a per-pipeline before/after proof
  with the literal transpiled SQL and error.

The result is cached (keyed by `from_version,to_version`) via the platform's
Redis cache port when enabled — the sandbox rebuild is the one part of this
pipeline with real, if small, recomputation cost.
