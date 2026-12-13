# THREX — Roadmap

Version 0.5 · 2026-12-13

Milestone 1 is the Glasshouse vertical slice: a complete, trustworthy path from raw input to an inspectable finding. It does not require AI, a sophisticated dashboard, or a dedicated graph database.

## Milestone 0 — Specifications (current)

| Deliverable | Status |
| --- | --- |
| `decisions.md` (ADR-001 to 017) | Drafted |
| `domain-model.md`, `glossary.md` | Drafted |
| `architecture.md` | Drafted |
| `open-questions.md` | Drafted |
| `database-schema.md`, `001_baseline.sql`, `001_baseline_tests.sql` | Drafted; verified on PostgreSQL 16 (170 checks) |
| `glasshouse-fixture.md`, `sample_data/glasshouse/`, `vocabulary.sql`, `validate_fixture.py` | Drafted; verified on PostgreSQL 16 (98 checks) |
| Ingestion contract (canonicalization, hashing, connector mapping, failure handling) | Drafted (v0.2); migration 002 implements section 12 |

Exit criteria: the deliverables above are accepted, and every blocking open question for the schema, fixture, and ingestion contract is resolved or has an accepted default recorded in an ADR.

## Milestone 1 — Glasshouse vertical slice

Work packages, in order. Each ends with passing tests.

1. **Backend skeleton.** Configuration, database connectivity, Alembic baseline, health check, test harness, the architecture (import-rule) test.
2. **Identity and persistence core.** `actor`, permission functions, seeded users, `current_actor` dependency, the first authorization tests.
3. **Evidence core.** Sources, artifacts, observations, evidence, predicates, assertions, assertion evidence, event logs, with invariant tests. Start from `001_baseline.sql`, loaded as the baseline Alembic migration; its violation tests run in CI next to the application tests.
4. **Ingestion.** CSV connector, canonicalization and hashing, idempotent re-import, ingestion runs.
5. **Entities and matching.** Entity creation, derived names, match proposals, review, merges and unmerges, merge resolution.
6. **Graph read model.** Bounded neighborhood traversal, status filtering, valid-time filtering.
7. **API.** First write `api-contract.md` (moved here from Milestone 0, once the evidence, ingestion and graph packages exist; it needs OQ-007, 008, 012 and 022 settled), then implement its endpoints with permission checks and enforced limits.
8. **Investigations.** Workspace, items, notes, findings with support rules.
9. **Frontend.** Entity search, graph explorer with distinct styling for proposed and disputed assertions, evidence panel, investigation workspace.
10. **Acceptance pass.** The full definition of done below, end to end.

### Definition of done

The demo passes when THREX can:

- [ ] Import two or more related CSV datasets containing overlapping entities.
- [ ] Preserve each imported record and its source provenance.
- [ ] Create canonical entities without silently collapsing ambiguous identities.
- [ ] Represent typed relationships between those entities.
- [ ] Display a bounded neighborhood around a selected entity.
- [ ] Open any displayed relationship and inspect its supporting records.
- [ ] Distinguish a confirmed relationship from a proposed or disputed one.
- [ ] Save an investigation containing selected entities, evidence, and analyst notes.
- [ ] Re-run an import without duplicating records.
- [ ] Run automated tests covering the critical data-integrity and authorization rules.

## Later milestones (unscheduled)

Order to be decided after Milestone 1 review.

- **M2 — Documents:** text extraction pipeline, passage evidence, re-extraction versions.
- **M3 — Review at scale:** conflict queue, re-review queue for changed sources, bulk review tools.
- **M4 — Temporal exploration:** valid-time slider in the explorer, knowledge-time queries.
- **M5 — Optional AI services:** extraction and natural-language query as replaceable services, output entering as `proposed` (ADR-006).
- **M6 — Scale and hardening:** traversal benchmarks, background jobs, evaluation of a dedicated graph store.

## Rules for scope

- Anything in the "explicitly deferred" list in `architecture.md` needs an ADR before it enters a milestone.
- A new work package enters Milestone 1 only if it is required by an unchecked box in the definition of done.