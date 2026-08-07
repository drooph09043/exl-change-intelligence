# Pitch

## The problem

Every enterprise data estate is held together by dependencies nobody wrote
down. A column feeds a dashboard KPI. That KPI feeds an executive roll-up. The
same column is a feature in a production ML model, a field in a customer-facing
API response, and the subject of a formal data contract with a downstream
team. None of that is visible from the table's `CREATE TABLE` statement, and
none of it shows up in the pull request that changes it.

So schema changes ship the way they always have: a developer edits a table,
runs the tests they know about, and merges. The tests they don't know about —
the churn model that retrains weekly on a column that just disappeared, the
API contract with a partner that just broke, the dashboard an executive checks
every Monday that will silently show wrong numbers — fail in production,
noticed by someone other than the person who made the change, usually hours or
days later.

## The cost of the status quo, honestly stated

We are not going to cite a market-research number here, because we have not
measured one and a fabricated statistic would undermine everything else in
this document. What is true, and does not need a citation, is the *shape* of
the cost:

- **Detection is late and expensive.** A silently-wrong dashboard or a
  degraded model is discovered by a downstream consumer, not by the team that
  made the change — which means the time-to-detect is measured in the
  consumer's reporting cycle (a weekly business review, a monthly model
  retrain), not in CI.
- **Diagnosis is manual.** Once something is wrong, someone has to trace it
  back to the schema change by hand — reading pipeline SQL, dashboard
  formulas, and model feature lists, because no single system holds that
  dependency graph.
- **The blast radius is always a surprise.** Nobody scoped the change against
  "everyone who depends on this," because nobody could — the dependency graph
  exists only in the heads of the individual teams who built each downstream
  asset.
- **Governance is a bottleneck or an afterthought.** Either every change waits
  for a manual review that can't distinguish a risky rename from a safe one
  (bottleneck), or nothing is reviewed at all until it breaks (afterthought).

This platform targets the middle of that: making the dependency graph explicit
and the risk explainable, so the review that currently doesn't happen — or
happens too slowly to matter — happens automatically, in seconds, before
deployment.

## The solution

Given a proposed schema change, the platform:

1. **Diffs** the schema precisely — not just "column added/removed" but
   rename detection, type changes, nullability, key changes — each tagged
   breaking / potentially-breaking / non-breaking.
2. **Traverses the real dependency graph** (built from the metadata every team
   already maintains about their own dashboards, models, APIs, pipelines and
   contracts) to find every asset actually affected, with a concrete,
   asset-specific sentence explaining *how* it breaks — not a generic
   "may be impacted."
3. **Scores the risk** with six independently-explainable, configurably-weighted
   factors, so "why is this an 82?" always has an answer.
4. **Generates the safe migration path** — deterministic, valid SQL for an
   expand/backfill/dual-write/contract sequence, not a suggestion to "be
   careful."
5. **Gates the deployment** automatically — approve, approve with conditions,
   require named approvers, or reject — with the reasons and the approvers
   spelled out, drawn from real asset ownership metadata.
6. **Answers follow-up questions** ("what breaks if I remove X?") grounded in
   the same graph, with citations, on demand.

On the shipped demo dataset, the `customers.age` → `customers.birth_date`
rename — a change that reads as cosmetic — scores **94.7/100 (CRITICAL)**,
reaches **36 impacted assets** including a production ML model and a formal
data contract, and the gate **REJECTS** it with **15 named required
approvers**. That is not an illustrative number picked for a slide — it is the
literal, reproducible output of the deterministic engines in this repository,
verifiable from a Python REPL with zero infrastructure (`README.md`).

## Differentiation

- **Deterministic core, LLM as narrator, not oracle.** Every number that a
  deployment decision depends on — the risk score, the impacted-asset list,
  the migration SQL, the gate verdict — comes from rule-based engines, not a
  language model. The LLM's job is to write the explanation in plain English
  around numbers it did not produce and cannot alter. That means the platform
  is reproducible, auditable, and does not require a model API key to be
  useful — a genuinely different trust posture than "an AI agent scored your
  deployment."
- **Real lineage, not a schema linter.** Most schema-change tooling stops at
  "this column type changed." This platform's dependency graph spans tables,
  dashboards, KPIs, ML model features, API contracts and data contracts —
  the things a business actually notices when they break — because the
  metadata catalog is designed to hold all of it, not just table definitions.
- **A gate with teeth and names attached.** The output isn't a risk score for
  a human to interpret — it's a decision (approved / conditional / requires
  approval / rejected) plus the specific list of people whose sign-off is
  required, derived from real asset ownership.
- **Runs anywhere, including nowhere.** The same code path runs on a laptop
  with SQLite and an in-memory graph, or against Postgres and a Neo4j
  cluster in production, because the graph store and the LLM are both hidden
  behind ports (`docs/ARCHITECTURE.md` §2). Evaluation friction — "can I try
  this without provisioning infrastructure" — is close to zero.

## Business value for EXL

EXL's clients run data platforms where exactly this failure mode — a schema
change breaking a downstream model, dashboard or contract without warning —
is a recurring, expensive-to-diagnose incident category. A platform that turns
that failure mode into a pre-deployment gate is directly applicable to:

- **Reducing incident volume and mean-time-to-diagnose** for schema-change-induced
  breakage, by surfacing the blast radius before deployment instead of after
  an incident.
- **Making governance auditable and consistent** — every deployment decision
  carries a written rationale and a specific approver list, rather than
  depending on whichever reviewer happened to catch it.
- **A concrete, demoable artifact for client conversations** about data
  governance and MLOps maturity — the `customers.age` story is a five-minute
  demonstration of a problem every data platform team recognizes immediately.
- **A reusable pattern, not a one-off tool.** The ports-and-adapters design
  means the same architecture attaches to a client's actual Neo4j/Postgres
  estate and actual LLM vendor of choice without a rewrite.

We are deliberately not attaching a dollar figure or an adoption number to
this section: none has been measured, and this document's credibility depends
on not inventing one.

## Roadmap

See `docs/FUTURE_WORK.md` for the full, itemized list. In priority order, the
next investments are: finishing the HTTP/orchestration layer that exposes the
already-complete engines end-to-end; the chat agent and rollback generator;
persistence-backed auth, notifications and audit trails; and then
integration with real schema-change sources (actual CI/CD webhooks, real
warehouse metadata scanners) in place of the synthetic RetailX catalog used
for the demo.
