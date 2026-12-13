# THREX — Decision log

Version 0.6 · 2026-12-13 · Phase 0 (architecture and specification)

This is the single decision log for THREX. It supersedes the decision list in `CONCEPTUAL.md`.

## How to use this log

- Every significant architectural or domain decision gets an ADR here, numbered in order and never renumbered.
- An accepted ADR is **not edited** in its Decision section. To change a decision, add a new ADR that supersedes it, and mark the old one `Superseded by ADR-xxx`. Typo fixes and clarifications that do not change meaning are fine.
- Each ADR records the context, the decision, the consequences, and the evidence that would justify revisiting it. Defaults are defaults, not commitments to be defended.
- Code and other docs must not contradict an accepted ADR. If one seems wrong, raise it and write a superseding ADR first.

Statuses: `Proposed`, `Accepted`, `Superseded by ADR-xxx`.

## Index

| ADR | Title | Status |
| --- | --- | --- |
| 001 | Modular monolith | Accepted |
| 002 | PostgreSQL first | Accepted |
| 003 | Evidence is a first-class domain object | Accepted |
| 004 | Uncertain identity stays uncertain | Accepted |
| 005 | Temporal and provenance semantics are separate | Accepted |
| 006 | No mandatory LLM dependency in the core | Accepted |
| 007 | Attributes are assertions; predicate registry; derived canonical name | Accepted |
| 008 | Append-only assertions and event-logged status changes | Accepted |
| 009 | Reversible entity merges, resolved at read time | Accepted |
| 010 | One provenance chain, with artifacts and typed locators | Accepted |
| 011 | Observation versioning and idempotent ingestion | Accepted; unique-key clause superseded by ADR-014 |
| 012 | Actors and an enforced authorization boundary | Accepted |
| 013 | Integrity rules are enforced in the database | Accepted |
| 014 | Observation idempotency is relative to the latest version | Accepted |
| 015 | Glasshouse vocabulary and first matcher policy | Accepted |
| 016 | Sightings record what each run saw | Accepted (reconstructed) |
| 017 | MVP authentication: a configured local actor | Accepted |
| 018 | Canonical form and content hash | Accepted |
| 019 | Ingestion is transactional per record | Accepted |
| 020 | Deterministic proposals are accepted in bulk by a user | Accepted |

---

## ADR-001 — Modular monolith

**Status:** Accepted · 2026-10-13

**Context.** THREX is developed by one person, locally, and must be testable end to end. Domain boundaries matter more than deployment topology at this stage.

**Decision.** One deployable Python/FastAPI backend, organized into explicit domain modules (identity, sources, ingestion, entities, evidence, graph, investigations, persistence). Modules interact through each other's public service interfaces, not through each other's tables. No microservices.

**Consequences.**
- Local development, transactions across modules, and end-to-end tests stay simple.
- Boundary discipline is a convention that must be enforced (import-direction rules checked by a test; see `architecture.md`).
- Modules can be extracted into services later if a measured need appears.

**Revisit if.** A module needs independent scaling or release cadence, demonstrated by measurement rather than anticipation.

---

## ADR-002 — PostgreSQL first

**Status:** Accepted · 2026-10-13

**Context.** The early graph is typed entities and relationships with strong needs for transactions, provenance, and temporal facts. Relational storage handles these well, and recursive SQL covers the initial traversal needs.

**Decision.** PostgreSQL stores canonical entities, assertions, observations, evidence, and investigation state. Graph traversal uses recursive CTEs behind an interface owned by the graph module. No other module may depend on how edges are stored. The graph is a domain model, not a database brand.

**Consequences.**
- One datastore to run, back up, and test.
- Traversal limits (depth, result count) are mandatory because recursive queries can explode.
- A dedicated graph database remains possible later without changing the domain model.

**Revisit if.** Benchmarks on realistic data show traversal missing the latency targets at the required depth and limits, or graph algorithms (path finding, centrality, community detection) become core features.

---

## ADR-003 — Evidence is a first-class domain object

**Status:** Accepted · 2026-10-13

**Context.** The product promise is that every connection can be explained. That requires provenance to be structural, not optional metadata.

**Decision.**
- Every imported record is preserved as an observation with provenance.
- Every assertion is traceable to evidence through `assertion_evidence`, or is visibly **unsubstantiated**. "Unsubstantiated" is derived (an assertion with no `supports` link), not stored.
- Evidence links carry a **stance**: `supports` or `contradicts`.
- The same rule applies to analyst conclusions: a finding cannot be `confirmed` without at least one support link to an assertion or evidence.

**Consequences.**
- "Disputed" has something concrete to rest on.
- Analyst-authored assertions with no source are allowed but always visibly unsubstantiated.
- Evidence excerpts carry content hashes so tampering is detectable.

**Revisit if.** Provenance overhead proves unworkable for a high-volume source class, in which case a coarser evidence granularity for that class may justify a new ADR.

---

## ADR-004 — Uncertain identity stays uncertain

**Status:** Accepted · 2026-10-13

**Context.** Entity resolution is probabilistic, and wrong merges are costly and hard to undo. The foundational choice was whether two observations judged to describe the same thing are permanently merged, or kept as independent records behind a canonical entity that can be corrected later.

**Decision.** Observations are never destructively merged. They are linked to canonical entities through `entity_match` records with a score, method, and review status (`proposed`, `accepted`, `rejected`, `superseded`). Ambiguous matches are never accepted automatically. Combining two canonical entities follows ADR-009 and requires analyst approval by default. Any future automatic-accept threshold requires its own ADR.

**Consequences.**
- Conflicting source data, bad matches, and later corrections can all be handled without losing information.
- Analysts carry a review workload; the UI must make the review queue efficient.

**Revisit if.** Review volume becomes the dominant cost and a high-precision automatic rule (for example, exact match on a verified identifier) can be validated against reviewed history.

---

## ADR-005 — Temporal and provenance semantics are separate

**Status:** Accepted · 2026-10-13

**Context.** "When something was true", "when THREX learned it", and "when the source said it" are three different times. Collapsing them makes historical questions unanswerable.

**Decision.**
- **Observation:** `source_event_time` (nullable; the time the source states for the event) and `ingested_at` (required). There is no generic `observed_at`.
- **Assertion:** `valid_from` and `valid_to` describe when the claim is true in the world, as a half-open interval `[valid_from, valid_to)`; null means unbounded. `recorded_at` is when THREX recorded the assertion.
- **Precision:** an optional `valid_precision` (`day`, `month`, `year`) states how precisely the validity bounds are known. A bound is stored as the first day of its period, and queries treat it as the whole period. A source saying only "2014" is stored with precision `year`, not as a falsely exact date.
- **Status history** is kept in event logs (ADR-008), so the system can answer both questions: what we currently believe was true on a date (valid time), and what THREX knew on a date (knowledge time).

**Consequences.**
- The schema supports both temporal questions from the start. The MVP exposes valid-time queries only.
- Queries must handle precision explicitly.

**Revisit if.** Per-bound precision turns out to be needed (tracked in `open-questions.md`).

---

## ADR-006 — No mandatory LLM dependency in the core

**Status:** Accepted · 2026-10-13

**Context.** The platform must be trustworthy and useful for structured data without a language model, and LLM output cannot be accepted as fact.

**Decision.** The core runs without any LLM. AI-assisted extraction or natural-language querying are optional, replaceable services. Their output enters the system as assertions with `origin_type = ai_service`, status `proposed`, and evidence links, like any other proposal. A natural-language interface operates only over validated query operations, passes through the same authorization as any client, and never executes generated SQL.

**Consequences.**
- No relationship exists in the graph that cannot be traced to evidence or to a named actor.
- AI features can be added, swapped, or removed without schema changes.

**Revisit if.** A specific AI capability shows measurable value that the proposal-and-review path cannot accommodate.

---

## ADR-007 — Attributes are assertions; predicate registry; derived canonical name

**Status:** Accepted · 2026-10-13

**Context.** The original model could express only entity-to-entity relationships. Facts such as "registered in Panama" or "incorporated 2014" had no home, and conflicting sources had no consistent way to disagree.

**Decision.**
- An assertion has **either** `object_entity_id` **or** a literal `object_value` (JSONB) with a `value_type`. A CHECK constraint enforces exactly one.
- A **predicate registry** defines every predicate: relationship or attribute; allowed subject and object entity types (or value type); cardinality (`single` or `multi`); and an `is_identifier` flag for identifiers such as registration numbers, which the matching stage relies on.
- Conflicts on `single` predicates (two accepted values with overlapping validity) are detected mechanically and surfaced for review.
- Aliases are `name` assertions. `canonical_name` is a **derived display field**: an analyst override wins; otherwise the highest-confidence accepted `name` assertion valid now, ties broken by latest `recorded_at`; otherwise the highest-confidence proposed `name` assertion. Creating an entity always creates its initial `name` assertion.

**Consequences.**
- Attributes and relationships share the same provenance, conflict, and correction machinery.
- Graph code must treat entity-to-entity and entity-to-value assertions differently (only the former are edges).
- The initial predicate vocabulary must be defined in the Glasshouse fixture spec.

**Revisit if.** Attribute volume or query patterns make an assertion-per-attribute representation too slow, in which case a materialized attribute view (not a model change) comes first.

---

## ADR-008 — Append-only assertions and event-logged status changes

**Status:** Accepted · 2026-10-13

**Context.** Editing claims in place destroys history and makes knowledge-time questions unanswerable. Section 8 of the brainstorm left corrections undecided.

**Decision.**
- Assertions and entity matches are immutable except for `status`.
- A correction creates a new record with `supersedes_id`; the old record moves to `superseded`.
- Every status change writes an event row (`from_status`, `to_status`, `actor_id`, `reason`, `at`) in `assertion_event` or `entity_match_event`.
- Every assertion records its origin: `origin_type` (`import_rule`, `analyst`, `automated_inference`, `ai_service`), `created_by` (an actor), and `method` (the rule or service name and version).
- Findings are analyst workspace objects, not part of the evidence graph; they carry a status and timestamps but no event log.

**Consequences.**
- Full history and knowledge-time reconstruction come for free.
- Storage grows; reads must filter to current records.
- How immutability is enforced (database trigger versus application layer) is an open question for the schema spec.

**Revisit if.** Write volume makes the event logs a measurable burden, in which case partitioning or archiving is considered before any move to mutability.

---

## ADR-009 — Reversible entity merges, resolved at read time

**Status:** Accepted · 2026-10-13

**Context.** Entity matching links observations to canonical entities, but nothing covered discovering that two canonical entities are the same one.

**Decision.**
- Entities have `status` (`active`, `merged`, `retired`) and `merged_into_id`, recorded through an `entity_merge` row (source, target, actor, reason, `merged_at`, `reversed_at`, `reversed_by`).
- Assertions and matches are **never rewritten** on merge. Reads resolve through the merge chain to the surviving entity.
- Unmerging marks the merge reversed, and reads change accordingly.
- Merges require **analyst approval by default**. The schema must prevent cycles, and resolution depth is capped.

**Consequences.**
- Merges are safe, auditable, and reversible.
- Every read path must resolve merges, so this logic lives in one place (the entities module) and is tested heavily.
- References held by investigations are resolved at display time (see `open-questions.md`).

**Revisit if.** Read-time resolution proves too costly, in which case a maintained resolution table is introduced without changing the stored facts.

---

## ADR-010 — One provenance chain, with artifacts and typed locators

**Status:** Accepted · 2026-10-13

**Context.** Documents are in scope as source artifacts, but the original model had no object for the stored file, and `Evidence.locator` had no defined format.

**Decision.**
- The provenance chain is uniform: **Source → (Artifact) → Observation → Evidence**.
- An `artifact` is a stored original file (`source_id`, filename, media type, size, `sha256`, storage URI, extraction status), unique per `(source_id, sha256)`.
- Text extraction produces an observation (`observation.artifact_id`, nullable), recording the extractor name and version because passage offsets depend on them.
- `Evidence.locator` is typed JSON, for example `{"type":"csv_row","row":12,"column":"owner"}`, `{"type":"json_path","path":"$.owner.name"}`, or `{"type":"text_span","page":3,"start":120,"end":340}`. New locator types require updating `domain-model.md`.
- Evidence stores an excerpt and its content hash.

**Consequences.**
- Structured and document sources share one evidence path.
- Re-extraction with a new extractor version creates new observations rather than invalidating old evidence.

**Revisit if.** A source type appears whose evidence cannot be expressed as a locator into an observation.

---

## ADR-011 — Observation versioning and idempotent ingestion

**Status:** Accepted · 2026-10-13 · The unique-key clause (first bullet of the Decision) is superseded by ADR-014; every other clause stands.

**Context.** Re-running an import must not duplicate records, and a source record that changes must not silently overwrite what THREX previously knew.

**Decision.**
- Observations are immutable, with a unique key on `(source_id, external_id, content_hash)`. The hash is computed over a canonicalized payload; the canonicalization rules belong to the ingestion contract.
- Re-importing identical content is a no-op.
- Changed content creates a new observation with an incremented `version` and `supersedes_observation_id`.
- An `ingestion_run` records each run (source, timing, status, statistics), and each observation records the run that first ingested it.
- Assertions derived from a superseded observation are flagged for re-review, never silently altered.
- Records that disappear from a source are never deleted; how they are marked is an open question.

**Consequences.**
- Safe re-runs and a full history of how each source record changed.
- A re-review queue must exist for changed sources.

**Revisit if.** Source churn is high enough that re-review volume becomes unmanageable, which would prompt rule-based re-confirmation of unchanged derived assertions.

---

## ADR-012 — Actors and an enforced authorization boundary

**Status:** Accepted · 2026-10-13

**Context.** Authorization is part of the first milestone's definition of done, yet the original model had no identity concept. Retrofitting an authorization boundary is expensive.

**Decision.**
- An `actor` table (`kind`: `user`, `system`, `service`) backs every `created_by` and `reviewed_by` column.
- MVP roles are `viewer`, `analyst`, and `admin`. The MVP ships one seeded local user and one `system` actor for imports.
- The boundary is real from day one: every endpoint depends on `current_actor` and calls a permission function, including `can_read_evidence(actor, evidence)`, which initially returns true.
- Investigations are private to their creator by default.
- Tests must show, at minimum, that a `viewer` cannot review matches, change assertion status, or write.

**Consequences.**
- Adding real authentication or multi-user access later changes configuration and the permission functions, not the schema or endpoint signatures.
- Every write path needs an actor, including background and import code (the `system` actor).

**Revisit if.** Multi-tenancy or per-source access control moves into scope, which would require a new ADR on data partitioning.

---

## ADR-013 — Integrity rules are enforced in the database

**Status:** Accepted · 2026-10-14 · Resolves OQ-003

**Context.** THREX's trust claims (append-only evidence, reversible merges, no auto-accepted identity) must hold even if a bug, a script, or a hand-written query bypasses the application. The project is developed by one person, and part of the code is hand-written.

**Decision.**
- The database enforces immutability (an allow-list of mutable columns per table, and no deletes), status transitions, event logging, supersession consistency, merge validity, evidence-link withdrawal rules, and the support requirement on confirmed findings. It uses CHECK constraints, unique indexes, triggers, and revoked privileges.
- Actor-kind rules are enforced there too: only a `user` actor may accept a match, merge entities, or unmerge them; `ai_service` and `automated_inference` assertions are created `proposed` and only a `user` actor may accept them; `analyst` origin and a `user` actor go together; new assertions and matches must target `active` entities.
- Cross-table checks inside triggers (for example reading `entity` from the `assertion` guard) are allowed as an exception to the module-table rule in ADR-001, because they live in the schema, not in module code.
- The application validates early and maps SQLSTATE class 23 to domain errors, but is not the only guard.
- Role permissions and evidence visibility stay in the application (ADR-012).
- `001_baseline.sql` is the authoritative DDL, and `001_baseline_tests.sql` holds a violation test for each rule.

**Consequences.**
- A rule is checked once, at the lowest level, and every client inherits it.
- Rules written in PL/pgSQL are tested like code: each rule has a test that tries to violate it.
- Bulk loads pay a per-row trigger cost.
- Schema changes that touch triggers need care in migrations.

**Revisit if.** Trigger overhead is measurable at realistic ingestion volume, in which case specific checks may move to the application, with the test kept.

---

## ADR-014 — Observation idempotency is relative to the latest version

**Status:** Accepted · 2026-10-14 · Supersedes the unique-key clause of ADR-011

**Context.** ADR-011 made `(source_id, external_id, content_hash)` unique. A source record that returns to earlier content (hash A, then B, then A again) would be rejected, although it is a legitimate new version. Sources do revert, for example after a corrected typo or a rolled-back registry change.

**Decision.** Observations are unique on `(source_id, external_id, version)`. An incoming record is compared with the **latest** version's `content_hash`: equal means no-op, different means a new version that supersedes the latest. `content_hash` is indexed but not unique. A concurrent duplicate insert of the same version fails on the unique key and is retried against the new latest version. Every other clause of ADR-011 stands.

**Consequences.**
- Reverts are recorded as new versions, and the same content can appear in several versions of one record.
- Duplicate detection across different `external_id` values is not a database concern.

**Revisit if.** A source's record identity proves unstable enough that `external_id` cannot serve as the chain key.

---

## ADR-015 — Glasshouse vocabulary and first matcher policy

**Status:** Accepted · 2026-10-15

**Context.** The Glasshouse fixture needs a concrete vocabulary and matcher behaviour; OQ-006, OQ-010 and OQ-015 depended on it. The reference behaviour is specified in `glasshouse-fixture.md` and verified by `validate_fixture.py`.

**Decision.**
1. Entity types are `company`, `port` and `shipment`; predicates are those in `glasshouse-fixture.md` section 3. Events are typed entities (shipments) with attribute assertions. Both registries change only by migration.
2. The first matcher uses, in order: carry-forward for unchanged mentions, identifier equality, normalized-name equality (score 0.90), and trigram similarity at or above 0.50 (score capped at 0.89). A candidate whose registration number differs from the mention's identifier is excluded (hard negative).
3. Nothing is accepted automatically (ADR-004). Analysts review in bulk for deterministic methods and individually for ambiguous mentions.
4. A mention with no candidate creates a new entity with its `name` and identifier assertions, and a proposed match to it.

**Consequences.**
- Genuine duplicates below the threshold are caught by analysts and merged, reversibly.
- Thresholds are policy data, tuned against `ground_truth.csv` without regressing false merges (currently 0).

**Revisit if.** A realistic dataset shows more than a few percent of exact-identifier matches needing individual review; then consider automatic acceptance for verified identifiers (a superseding ADR for ADR-004).

---

## ADR-016 — Sightings record what each run saw

**Status:** Accepted · 2026-10-17 · Resolves OQ-001 · Reconstructed 2026-12-13: the original text was lost, so this entry is rebuilt from `ingestion-contract.md` section 12 and `002_sighting.sql`. The date is the contract's date, and the "Revisit if" line is new. Please review it.

**Context.** Observations are immutable (ADR-008, ADR-011), so "this record was not in the latest import" cannot be a column on an observation, and records that disappear from a source are never deleted (ADR-011). Something per run has to say which observations that run saw.

**Decision.**
- A `sighting` records that an ingestion run saw an observation: the new observation for a new or changed row, the existing latest observation for an unchanged row. A failed row gets none.
- Sightings are append-only and unique per `(run, observation)`. The database also requires that the run and the observation belong to the same source, that the run is still `running`, that the observation is the latest version of its record, and that a run sights each record once.
- The view `record_missing` lists the records of a source configured with `snapshot: full` whose latest observation was sighted in an earlier run but not in the source's latest `succeeded` run. A `partial` or `failed` run is never the reference. A `delta` source gets no report.
- The report is information only. Nothing is deleted, no assertion changes status, and nothing enters a review queue by itself. An analyst decides what a missing record means (OQ-026).

**Consequences.**
- Re-importing an unchanged file writes sightings but no observations.
- Every successfully read row writes one sighting per run, so the table grows with every import.

**Revisit if.** Sighting volume becomes a measurable cost at realistic ingestion scale, or a `delta` source needs a missing-records report.

---

## ADR-017 — MVP authentication: a configured local actor

**Status:** Accepted · 2026-11-27 · Resolves OQ-007

**Context.** ADR-012 requires every endpoint to depend on `current_actor`, but the MVP has no login. The boundary must be real (every request resolves to a stored actor with a role) without building authentication that the first milestone does not need.

**Decision.**
1. `current_actor` resolves the actor whose `name` equals the `local_actor` setting (environment variable `THREX_LOCAL_ACTOR`, default `local`) by looking it up in the `actor` table on every request.
2. No header, cookie, query parameter or request body can select or override the actor.
3. If no actor has that name, the request fails with 401 `unauthenticated` and a generic body that does not echo the configured name.
4. `GET /api/v1/health` is the only endpoint that does not depend on `current_actor`. A test (`routes_without_actor`) fails when any other route does not reach `current_actor`, at any dependency depth.
5. `require(check)` is the single way to attach a permission function to an endpoint. A refusal is 403 `forbidden` with a generic body; which check failed is logged on the server, not returned.

**Consequences.**
- Anyone who can reach the local port acts as the configured actor. This is acceptable for a single-user, local-only MVP and must not be exposed on a network.
- Real authentication replaces `authenticate_local` and the setting, without schema or endpoint-signature changes (ADR-012).
- Tests can select any actor by overriding `current_actor` or by setting `THREX_LOCAL_ACTOR`.

**Revisit if.** The application is reachable by more than one person or from a network, which requires a new ADR on authentication.

---

## ADR-018 — Canonical form and content hash

**Status:** Accepted · 2026-12-13 · Resolves OQ-002 · Recorded from `ingestion-contract.md` section 4. The "Revisit if" line is new.

**Context.** ADR-011 and ADR-014 decide whether a record changed by comparing the hash of its payload with the latest version's. The hash must ignore differences that carry no meaning and react to every difference that does.

**Decision.**
- Keys are NFC-normalized and trimmed. String values are NFC-normalized and trimmed of leading and trailing whitespace, and an empty result becomes `null`. There is no case folding and no other rewriting.
- Numbers and booleans from JSON sources are kept as parsed (`1` and `1.0` differ; a mapping may convert them). A CSV cell is always a string.
- `content_hash` is the lowercase hex SHA-256 of the UTF-8 bytes of the canonical payload, serialized as compact JSON (separators `,` and `:`), keys sorted, non-ASCII characters not escaped.
- The observation stores the canonical payload, so its hash can always be recomputed from the row itself.

**Consequences.**
- Key order, surrounding whitespace, and an empty cell versus a null never create a new version.
- A column added to or removed from a source record is a change and creates a new version.
- A change of case creates a new version, because nothing is case-folded.

**Revisit if.** A source produces new versions from differences that carry no meaning (for example number formatting) that a connector mapping cannot absorb.

---

## ADR-019 — Ingestion is transactional per record

**Status:** Accepted · 2026-12-13 · Resolves OQ-014 · Recorded from `ingestion-contract.md` sections 10 and 11. The "Revisit if" line is new.

**Context.** One bad row must not block the import of the others, and a crash must leave something that can be repeated safely.

**Decision.**
- One ingestion run per imported file. The run ends `succeeded` (no row failed), `partial` (some rows failed, some succeeded or were unchanged) or `failed` (a file-level failure, or every row failed).
- The unit of work is one record: its observation, sighting, match proposals and any entity created for it commit together under a savepoint. A failing record rolls back to its savepoint, is listed in the run's `stats.failures`, and the run continues.
- Derivation is a separate step per observation, also under a savepoint.
- A database guard that rejects a write is reported as an `integrity` failure. It signals a defect in the connector or mapping, and is never worked around or fixed by weakening the guard.
- Re-importing is the retry: unchanged rows are no-ops. A crash leaves the run `running` with its committed records in place; an explicit admin operation, `close_stale_runs`, marks old ones `failed`. Nothing does this in the background (OQ-025).

**Consequences.**
- A run can finish `partial`, and the report says which rows failed and why.
- A partial run is never the reference for the missing-records report (ADR-016).

**Revisit if.** A source needs all-or-nothing imports, or savepoint overhead is measurable at realistic file sizes.

---

## ADR-020 — Deterministic proposals are accepted in bulk by a user

**Status:** Accepted · 2026-12-13 · Resolves OQ-018 · Recorded from `ingestion-contract.md` section 13. The "Revisit if" line is new.

**Context.** ADR-004 says nothing is accepted automatically. Deterministic proposals (`new_entity`, `record_identity`, `identifier_equality`, `carry_forward`, `name_exact_normalized`) would still be a chore to accept one by one on every import.

**Decision.**
- `bulk_accept_matches(run, methods, reason)` accepts the proposed matches created by the run whose method is in `methods` and which are the only proposal for their mention. The reason is mandatory. It needs a `user` actor, runs in one transaction, writes one event per match, and returns the counts and the mentions left for individual review.
- Ambiguous mentions are reviewed individually: `review_match` for a single decision, and `resolve_mention` to accept one choice (an entity, or a new entity) and reject the other proposals for that mention in one transaction.
- `derive` creates assertions only for observations whose mentions are all accepted, idempotently, and reports the observations still waiting.

**Consequences.**
- ADR-004 stands: a person still accepts every match. The cost is one action per run for the deterministic methods.
- A `system` actor cannot call the bulk operation.

**Revisit if.** Individual review stays the dominant cost (see ADR-015), which would call for a superseding ADR for ADR-004.