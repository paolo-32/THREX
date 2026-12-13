# THREX — Database schema

Version 0.3 · 2026-12-13 · Implements `domain-model.md` v0.4 and ADR-003 to ADR-014 and ADR-016

**Status.** Accepted. Sections 1 to 8 describe the schema as built and tested. Section 9 records the changes to the earlier documents that building it required; they were approved on 2026-10-14 and are folded into `decisions.md` v0.3 (ADR-013, ADR-014), `domain-model.md` v0.3, `open-questions.md`, `glossary.md`, `roadmap.md` and `architecture.md`.

## 1. What exists

| File | Purpose |
| --- | --- |
| `001_baseline.sql` | The authoritative DDL: 20 tables, 5 views, 1 lookup function, 31 triggers, all constraints and indexes. |
| `001_baseline_tests.sql` | 170 checks that try to violate each integrity rule and also check the reason for the failure. |
| `002_sighting.sql` | Migration 002: the `sighting` table, its triggers and the `record_missing` view (ADR-016). |
| Alembic revisions `0001` to `0003` | `0001` runs the baseline, `0002` runs `002_sighting.sql`, `0003` seeds the actors `system`, `local` and `admin` (ADR-012, ADR-017). |
| `database-schema.md` | This document: design, rationale, trigger and index catalogue, and the record of changes it caused. |

Verified against PostgreSQL 16.15 on a fresh database. The tests were also mutation-checked: removing any one guard (twelve were tried, each a different kind) makes at least one test fail, so the tests are not passing vacuously.

To run them:

```
createdb threx_test
psql -v ON_ERROR_STOP=1 -1 -f 001_baseline.sql threx_test
psql -v ON_ERROR_STOP=1 -q  -f 001_baseline_tests.sql threx_test
```

The test script runs in one transaction and rolls back. Run it against a test database, not a database holding data you care about.

**Precedence.** `decisions.md` wins over `domain-model.md`, which wins over this document. The SQL file is the authoritative DDL; this document explains it.

## 2. Conventions

- **Types.** `uuid` primary keys (`gen_random_uuid()`), `timestamptz` for instants, `date` for validity bounds, `jsonb` for payloads, locators, configuration and view state, never for core relational structure.
- **Enumerations** are `text` plus a CHECK constraint, not native enums. Changing a CHECK in a migration is trivial; changing a native enum is not.
- **Naming.** Singular snake_case table names, `<thing>_id` for foreign keys, `<table>_<what>_idx` for indexes, `threx_*` for functions.
- **Foreign keys** use the default `NO ACTION`. Nothing cascades, because the evidence graph is never deleted.
- **Extensions.** `pg_trgm` only (fuzzy name search).
- **Reference data** (`predicate`, `entity_type`) is managed by migrations, not by runtime writes. This is the one deliberate exception to "every write has an actor".
- **Errors.** Every rule enforced by a trigger raises SQLSTATE `23000` (`integrity_constraint_violation`) with a message starting `THREX:`. CHECK, UNIQUE and FOREIGN KEY violations use the standard `23514`, `23505` and `23503`. The application should map the whole class `23` to a domain error (HTTP 409 or 422), never to a 500.

## 3. Table catalogue

Twenty-one tables (twenty from the baseline, plus `sighting` from migration 002), grouped by owning module (`architecture.md` section 4). "Mutable" lists the columns that may change after insert. For the evidence-graph tables everything else is protected by a trigger; reference-data and workspace tables (`actor`, `entity_type`, `source`, `predicate`, `ingestion_run`, `investigation*`, `finding`) are ordinary editable tables.

| Table | Module | Mutable columns | Notes |
| --- | --- | --- | --- |
| `actor` | identity | all (reference data) | `kind`: user, system, service. `role`: viewer, analyst, admin. |
| `entity_type` | entities | all (reference data) | Controlled vocabulary for `entity.entity_type`. |
| `source` | sources | all | `source_type` is free text validated by the connector registry. |
| `artifact` | sources | `extraction_status` | Unique on `(source_id, sha256)`. |
| `ingestion_run` | ingestion | `finished_at`, `status`, `stats` | A running run has no `finished_at`. |
| `observation` | evidence | none | Unique on `(source_id, external_id, version)` (ADR-014). |
| `sighting` | ingestion | none | Unique on `(ingestion_run_id, observation_id)`. Added by migration 002 (ADR-016). |
| `evidence` | evidence | none | Unique on `(observation_id, locator)`. Locator validated in the database. |
| `entity` | entities | `canonical_name`, `canonical_name_override`, `status`, `merged_into_id`, `updated_at` | `merged_into_id` and the merged state change only through `entity_merge`. |
| `entity_match` | entities | `status`, `reviewed_by`, `reviewed_at` | Has a `mention` locator (see 9.2). |
| `entity_match_event` | entities | none | Creation events have `from_status` NULL. |
| `entity_merge` | entities | `reversed_at`, `reversed_by` | The only writer of the merged state. |
| `predicate` | evidence | all (reference data) | `name` is seeded by the baseline; the rest by the fixture spec. |
| `assertion` | evidence | `status` (and the generated `valid_range`) | |
| `assertion_evidence` | evidence | `withdrawn_at`, `withdrawn_by`, `withdrawn_reason` | Surrogate key and withdrawal columns (see 9.2). |
| `assertion_event` | evidence | none | Creation events have `from_status` NULL. |
| `investigation` | investigations | `title`, `question`, `state`, `status`, `updated_at` | Workspace object, editable. |
| `investigation_note` | investigations | `body`, `updated_at` | Workspace object, editable. |
| `investigation_item` | investigations | `position` | Exactly one reference column set. A pinned note must belong to the same investigation (composite FK). |
| `finding` | investigations | `statement`, `status`, `updated_at` | `confirmed` needs at least one support link. |
| `finding_support` | investigations | none | Deletable only while the finding is not confirmed (or another support remains). |

### Views and functions

| Object | Purpose |
| --- | --- |
| `entity_survivor` | Survivor of every entity after following `merged_into_id` (depth at most 10). For bulk joins and ad-hoc queries. |
| `threx_survivor(uuid)` | Point lookup of one entity's survivor. **Use this, not the view, for single entities**: PostgreSQL cannot push a predicate into the view's recursive CTE. |
| `observation_latest` | Latest version of each `(source_id, external_id)`. |
| `assertion_unsubstantiated` | Assertions with no active `supports` link. |
| `assertion_conflict` | Pairs of accepted assertions on a single-valued predicate that disagree over overlapping validity, with subjects compared after merge resolution. |
| `assertion_needs_rereview` | **Provisional.** Live assertions whose supporting evidence sits on a superseded observation with no support on the latest version. Queue semantics are finalized in the ingestion contract. |
| `record_missing` | Records of a `snapshot: full` source seen in an earlier run but not in the source's latest `succeeded` run, with the last run and time they were seen. Information only. Added by migration 002 (ADR-016). |

The conflict view self-joins assertions and is fine for the Glasshouse fixture. At scale, filter it by entity or materialize it (see `open-questions.md`, OQ-013).

## 4. How each rule is enforced

The database is the last line of defence, not the only one. The application layer still validates early and returns friendly errors; the database guarantees that a bug, a script or a hand-written query cannot violate the model.

| Domain-model invariant | Enforced by | Test labels |
| --- | --- | --- |
| 1. Exactly one of `object_entity_id` / `object_value`, consistent with the predicate | CHECK constraints plus `assertion_guard` | `I1 …` |
| 2. Value type and entity types match the predicate registry | `assertion_guard` (reads `predicate` and `entity`) | `I2 …` |
| 3. `valid_from` before `valid_to`; precision aligned to period starts | CHECK constraints, and the generated `valid_range` column | `I3 …`, `ADR-005 …` |
| 4. Append-only | `*_append_only` triggers (allow-list of mutable columns), `*_no_delete` triggers, and privileges (section 7) | `I4 …` |
| 5. Every status change has an event row with an actor | Deferred constraint triggers `assertion_event_required` and `entity_match_event_required` | `I5 …` |
| 6. Corrections supersede; the old record becomes `superseded` | The same deferred triggers (both directions: a replacement needs a superseded original, a superseded record needs a replacement) | `I6 …` |
| 7. Re-import is a no-op; a change creates exactly one new version | Unique `(source_id, external_id, version)`, `observation_version_chain` trigger, and the ingestion algorithm in 6.3 | `I7 …` |
| 8. A merge never creates a cycle; depth is capped | `entity_merge_sync` (both ends must be `active`, depth check) and `entity_guard` | `I8 …`, `ADR-009 …` |
| 9. Merging never modifies assertions or matches | Structural: the sync trigger writes only `entity`. A test hashes both tables before and after | `I9 …` |
| 10. A finding is confirmed only with support | Deferred constraint triggers on `finding` and `finding_support` | `I10 …` |
| 11. Evidence reads pass the permission function | **Application layer only** (the database has no notion of the reader) | n/a |
| 12. Every write has an actor | NOT NULL `created_by` / `actor_id` columns, plus actor-kind rules below | `I12 …`, `ADR-012 …` |

Rules enforced in the database beyond the twelve invariants:

| Rule | ADR | Where |
| --- | --- | --- |
| A match is always created `proposed`; only a **user** actor may accept one | ADR-004 | `entity_match_guard` |
| Only a **user** actor may merge or unmerge | ADR-004, 009 | `entity_merge_sync` |
| `ai_service` and `automated_inference` assertions are created `proposed`; only a **user** actor may accept them | ADR-006 | `assertion_guard`, `assertion_event_required` |
| `analyst` origin and a user actor go together; no other origin may use a user actor | ADR-012 | `assertion_guard` |
| Writes must target `active` entities (a merged or retired entity cannot be the subject, object or match target) | ADR-009 | `assertion_guard`, `entity_match_guard` |
| Every entity has an initial `name` assertion by commit time | ADR-007 | `entity_has_name` |
| Status transitions follow the allowed table (section 5 of the domain model, plus the additions in 9.2) | ADR-008 | `assertion_guard`, `entity_match_guard`, `entity_guard` |

### Trigger catalogue

| Trigger | Table | Fires | Purpose |
| --- | --- | --- | --- |
| `*_append_only` (9 tables) | `artifact`, `observation`, `evidence`, `entity_match`, `entity_match_event`, `entity_merge`, `assertion`, `assertion_event`, `assertion_evidence` | BEFORE UPDATE | Reject a change to any column outside the allow-list. |
| `*_no_delete` (11 tables) | the nine above, plus `entity` and `ingestion_run` | BEFORE DELETE | Reject deletes. |
| `observation_version_chain` | `observation` | BEFORE INSERT | A superseding observation must be the next version of the same `(source_id, external_id)`. |
| `entity_guard` | `entity` | BEFORE UPDATE | Immutable identity columns; merge state only from inside `entity_merge_sync` (`pg_trigger_depth() >= 2`); only active ↔ retired changes otherwise. |
| `entity_match_guard` | `entity_match` | BEFORE INSERT/UPDATE | Created proposed, active target, same-mention supersession, transition table, user-only accept. |
| `entity_match_event_required` | `entity_match` | AFTER, deferred | Event row and supersession consistency at commit. |
| `entity_merge_sync` | `entity_merge` | AFTER INSERT/UPDATE | Validates the merge and updates `entity.status` / `merged_into_id`. The only writer of the merged state. |
| `assertion_guard` | `assertion` | BEFORE INSERT/UPDATE | Registry validation, origin rules, active entities, transition table. |
| `assertion_event_required` | `assertion` | AFTER, deferred | Event row, user-only accept for AI origins, supersession consistency at commit. |
| `entity_has_name` | `entity` | AFTER INSERT, deferred | Initial name assertion exists. |
| `assertion_evidence_guard` | `assertion_evidence` | BEFORE INSERT/UPDATE | Links are created active; a withdrawn link never changes. |
| `finding_needs_support`, `finding_support_keeps_support` | `finding`, `finding_support` | AFTER, deferred | A confirmed finding always has a support link at commit. |
| `sighting_append_only`, `sighting_no_delete` | `sighting` | BEFORE UPDATE, BEFORE DELETE | Reject every update and every delete (migration 002). |
| `sighting_guard` | `sighting` | BEFORE INSERT | The run and the observation share a source; the run is `running`; the observation is the latest version of its record; a run sights a record once (migration 002). |

"Deferred" means the check runs at commit (`DEFERRABLE INITIALLY DEFERRED`), so the application can write a record and its event in either order inside one transaction.

## 5. Indexes

| Index | Why |
| --- | --- |
| `observation (source_id, external_id, version)` unique | The idempotency key; also the concurrency guard (see 6.3). |
| `observation (source_id, external_id, content_hash)` | Audit and "has this content been seen" lookups. Deliberately **not** unique (see 9.1). |
| `observation (supersedes_observation_id)` unique, partial | One successor per version. |
| `observation (ingestion_run_id)`, `(artifact_id)` partial | Run reports; document lookups. |
| `evidence (observation_id, locator)` unique | One evidence row per location; assertions share it through `assertion_evidence`. |
| `entity (canonical_name)` trigram GIN | Fuzzy search by display name. |
| `entity (entity_type)`, `(merged_into_id)` partial | Filtering; walking merges downward. |
| `entity_match (observation_id, mention, entity_id)` unique, partial on proposed/accepted | No duplicate open candidate for the same mention. |
| `entity_match (observation_id, mention)` unique, partial on accepted | At most one accepted entity per mention. |
| `entity_match (entity_id)`, `(observation_id)` | Reverse lookups. |
| `entity_merge (source_entity_id)` unique, partial on in-force | One in-force merge per source. |
| `assertion (subject_entity_id, status)` | Outgoing edges and attributes of an entity. |
| `assertion (object_entity_id, status)` partial | Incoming edges (reverse traversal). |
| `assertion (predicate, status)` | Per-predicate scans, conflict detection. |
| `assertion (valid_range)` GiST | Valid-time overlap queries. |
| `assertion (predicate, md5(object_value::text))` partial | Exact attribute and identifier lookup for matching. Query with `md5(object_value::text) = md5($1::jsonb::text)`; indexing the hash avoids B-tree row-size limits on long values. |
| `assertion ((object_value #>> '{}'))` trigram GIN, where `predicate = 'name'` | Fuzzy search across all names and aliases. |
| `assertion (supersedes_id)` partial | Finding successors. |
| `assertion_evidence (assertion_id, evidence_id)` unique, partial on active | One active link per pair. |
| `assertion_evidence (evidence_id)` | "Which assertions cite this evidence". |
| `sighting (ingestion_run_id, observation_id)` unique | One sighting per run and observation. |
| `sighting (observation_id)` | Which runs saw an observation. |
| `*_event (parent_id, at)` | History reads. |
| `investigation (created_by, status)`; partial indexes on item references | "My investigations"; "where is this entity pinned". |

No traversal query is in the schema. The graph module owns recursive CTEs; `assertion (subject_entity_id, status)` and `(object_entity_id, status)` are the indexes it relies on.

## 6. Design notes

### 6.1 Merges

`entity_merge` is the only way to merge or unmerge. Inserting a row validates the merge and updates `entity.status` and `entity.merged_into_id` in the same statement; setting `reversed_at` restores the entity. The application never writes those two columns, and `entity_guard` rejects it if it tries.

- **Cycles are impossible by construction.** Both ends of a merge must be `active`. A merged entity can never be a target, and an active target has no parent, so no chain can loop. This replaced the cycle walk the domain model implied.
- **Depth is capped at 10**, checked by looking at the deepest chain below the source.
- **Reads resolve; writes target survivors.** Stored assertions and matches are never rewritten, and reads join through `threx_survivor`. New assertions and matches must target an `active` entity, so code that writes must resolve a merged id first. This rule is recorded in `domain-model.md` section 5 and ADR-013.

### 6.2 Writing a status change

A status change is two statements in one transaction: the UPDATE and the event row.

```sql
BEGIN;
UPDATE assertion SET status = 'disputed' WHERE id = :id;
INSERT INTO assertion_event (assertion_id, from_status, to_status, actor_id, reason)
VALUES (:id, 'accepted', 'disputed', :actor, 'Contradicted by registry extract of 2026-09-30');
COMMIT;   -- the deferred trigger verifies the pair here
```

The event's `at` defaults to the transaction timestamp, which is how the trigger matches it to the change. Do not set `at` explicitly. Creation writes an event too, with `from_status` NULL.

### 6.3 Idempotent ingestion

The idempotency key is the version chain, not the content hash (see 9.1):

1. Read the latest observation for `(source_id, external_id)` (`observation_latest`, or `ORDER BY version DESC LIMIT 1`).
2. None: insert version 1. Same `content_hash` as the latest: do nothing, count it as unchanged. Different: insert `version + 1` with `supersedes_observation_id` set to the latest.
3. If the insert fails with a unique violation on `(source_id, external_id, version)`, another run won the race: go back to step 1.

A record that reverts to earlier content (A, then B, then A) is a legitimate new version 3, which is why the hash is indexed but not unique.

### 6.4 Time and precision

`valid_from` and `valid_to` are dates; `valid_range` is the generated half-open `daterange` used for overlap queries and the GiST index. With precision `month` or `year` the CHECK constraint forces each bound to the first day of its period, so "2014" is stored as `2014-01-01` with precision `year`, never as a false exact date. One precision applies to both bounds (OQ-005, resolved).

How a date-filtered query should treat an imprecise bound is **not** decided by the schema. Stored bounds are exact; whether "valid until some point in 2016" matches a query for mid-2016 is a query-layer question (OQ-016).

### 6.5 Canonical name

`entity.canonical_name` is stored as a cache of the derivation rule in `domain-model.md` section 8, because search needs an indexed column. The entities module recomputes it when a `name` assertion changes status or an override is set; the `evidence` module cannot call `entities` (dependency rule), so it emits an in-process event inside the transaction and `entities` subscribes (OQ-017). A unit test compares the cache with a recomputation from assertions. The cache is never a source of truth, and a rebuild function must exist.

### 6.6 Application-side notes

- Triggers are invisible to SQLAlchemy. Treat `sqlalchemy.exc.IntegrityError` with a SQLSTATE in class `23` as a domain error.
- `valid_range` is a generated column: map it as `Computed` and never insert it.
- Every write path needs an actor. Imports use the seeded `system` actor; the review and merge paths must pass a `user` actor or the database rejects them.
- The database does not know about roles (`viewer`, `analyst`, `admin`) or about `can_read_evidence`. That boundary stays in the permission functions (ADR-012), with its own tests.
- Load `001_baseline.sql` through Alembic as a single baseline migration (`op.execute` of the file's text) so the file stays the single source for the DDL. Later migrations are ordinary Alembic revisions.

## 7. Privileges

The application connects as a role that cannot delete or truncate the append-only tables, in addition to the triggers (TRUNCATE does not fire row triggers):

```sql
REVOKE DELETE, TRUNCATE ON observation, evidence, artifact, entity, entity_match,
  entity_match_event, entity_merge, assertion, assertion_evidence, assertion_event
  FROM threx_app;
```

Migration 002 adds one more, applied outside the migration like the others: `REVOKE DELETE, TRUNCATE ON sighting FROM threx_app;`

Migrations run as a separate owner role. Creating these roles is outside the baseline file.

## 8. Open questions resolved or raised here

| ID | Status | Outcome |
| --- | --- | --- |
| OQ-003 | Resolved (ADR-013) | Triggers and privileges enforce immutability and cross-table invariants; the application validates early. |
| OQ-005 | Resolved | One precision for both bounds; alignment enforced by CHECK. |
| OQ-011 | Resolved | Investigation items and finding supports store the original ids and resolve through `threx_survivor` at display time. No schema change needed. |
| OQ-001 | Resolved (ADR-016) | Its default ("mark the observation as not seen in the latest run") cannot be a column on an immutable observation. It needs a per-run sighting record, to be added with the ingestion contract. The schema left room for it, and migration 002 adds it (ADR-016). |
| OQ-016 | Open | How do date-filtered queries treat imprecise validity bounds? Default: filter on stored bounds and flag results with precision other than `day` as approximate. Blocks the graph read model and API contract. |
| OQ-017 | Open | How is `canonical_name` kept fresh across the module boundary? Default: in-process event emitted by `evidence`, handled in `entities`, same transaction. Blocks the entities module design. |

## 9. Changes to the earlier documents (approved 2026-10-14)

Writing the schema in detail exposed these. All were approved and are now folded into the documents named in the status line. They are kept here as the record of why.

### 9.1 A defect in ADR-011 (fixed by ADR-014)

ADR-011 and `domain-model.md` section 3.2 make `(source_id, external_id, content_hash)` unique. That rejects a source record that returns to earlier content: version 1 has hash A, version 2 has hash B, and version 3 would again have hash A, which violates the key. Sources do revert (a corrected typo, a rolled-back registry change), so the first revert would fail an import. The schema instead makes `(source_id, external_id, version)` unique, compares the incoming hash with the latest version only, and keeps the hash indexed but not unique. This is also the correct concurrency guard (6.3). A test covers the A → B → A case and the concurrent-insert case.

**ADR-014 text (accepted; the authoritative copy is in `decisions.md`):**

> ## ADR-014 — Observation idempotency is relative to the latest version
>
> **Status:** Accepted · 2026-10-14 · Supersedes the unique-key clause of ADR-011
>
> **Context.** ADR-011 made `(source_id, external_id, content_hash)` unique. A record that returns to earlier content (A, B, A) would be rejected, although it is a legitimate new version.
>
> **Decision.** Observations are unique on `(source_id, external_id, version)`. An incoming record is compared with the **latest** version's `content_hash`: equal means no-op, different means a new version that supersedes the latest. `content_hash` is indexed but not unique. A concurrent duplicate insert of the same version fails on the unique key and is retried. Every other clause of ADR-011 stands.
>
> **Consequences.** Reverts are recorded as new versions. The same content can appear in several versions of one record. Duplicate detection across different `external_id` values is not a database concern.
>
> **Revisit if.** A source's record identity proves unstable enough that `external_id` cannot serve as the chain key.

ADR-011 is marked "Accepted; unique-key clause superseded by ADR-014", and `domain-model.md` invariant 7 now reads "content identical to the latest version creates no new observation".

### 9.2 Changes to the domain model

| # | Change | Why it is needed |
| --- | --- | --- |
| A | Add `created_by` (actor) to `artifact`, `evidence`, `entity`, `entity_match`, and `added_by` to `finding_support`. `observation` is attributed through `ingestion_run.started_by`. `predicate` and `entity_type` are reference data managed by migrations. | Invariant 12 ("every write has an actor") was not satisfiable for these tables as modelled. |
| B | Add `entity_match.mention` (typed locator, default `{"type":"record"}`). At most one accepted match per `(observation, mention)`; no duplicate open candidate per `(observation, mention, entity)`. | One observation often names several entities (a shipment row has a supplier, a buyer and a port). Without a mention, a match could not say which part of the record it refers to, and "one accepted entity per observation" would be wrong. |
| C | Add an `entity_type` table and a foreign key from `entity.entity_type`. | Predicates reference entity types by name; without a registry a typo in an entity type silently disables every predicate for it. |
| D | Creation writes an event: `from_status` is NULL on the first event of an assertion or match. | Knowledge-time reconstruction (ADR-005) needs the initial status, not just later changes. |
| E | `assertion_evidence` gets a surrogate `id` and `withdrawn_at`, `withdrawn_by`, `withdrawn_reason`. Uniqueness applies to active links only. "Unsubstantiated" ignores withdrawn links. | The model had no way to correct a mislabelled stance or a mistaken link without deleting, which ADR-008 forbids. This is the soft-withdrawal alternative. |
| F | Add `proposed → superseded` to the assertion and match transition tables. | Invariant 6 says a correction supersedes the old record, but a still-proposed assertion (or a proposal replaced by a re-run matcher) had no allowed path to `superseded`. |
| G | State the actor-kind rules: only a user may accept a match, merge or unmerge; `ai_service` and `automated_inference` assertions are created `proposed` and only a user may accept them; `analyst` origin and user actor go together; writes must target `active` entities. | ADR-004, 006 and 009 imply these, but they were not written down as rules, so they could not be tested. |
| H | Rewrite invariants 7 and 8 and add three: 13 (only users accept matches, merges and unmerges), 14 (writes target active entities), 15 (every entity has a name assertion). Invariant 8 becomes "a merge requires two active entities, so cycles cannot arise; depth is capped". | Matches what the database enforces and tests. |
| I | Glossary: add **Mention** and **Withdrawn link**. | New terms from B and E. |
| J | `architecture.md`: note that database-level checks read across module tables by design (ADR-013); list `backend/alembic/sql/001_baseline.sql` in the repo structure. `roadmap.md`: mark the schema drafted and verified. | Keeps the other documents consistent. |

### 9.3 ADR-013 (accepted; the authoritative copy is in `decisions.md`)

> ## ADR-013 — Integrity rules are enforced in the database
>
> **Status:** Accepted · 2026-10-14 · Resolves OQ-003
>
> **Context.** THREX's trust claims (append-only evidence, reversible merges, no auto-accepted identity) must hold even if a bug, a script or a hand-written query bypasses the application. The project is developed by one person, and part of the code is hand-written.
>
> **Decision.** The database enforces immutability, status transitions, event logging, supersession consistency, merge validity, and the actor-kind rules, using CHECK constraints, unique indexes, triggers and revoked privileges. The application validates early and maps SQLSTATE class 23 to domain errors, but is not the only guard. Cross-table checks inside triggers (for example reading `entity` from the `assertion` guard) are allowed by this ADR as an exception to the module-table rule in ADR-001, because they live in the schema, not in module code. Role permissions and evidence visibility stay in the application (ADR-012).
>
> **Consequences.**
> - A rule is checked once, at the lowest level, and every client inherits it.
> - Rules written in PL/pgSQL must be tested like code: each rule has a violation test (`001_baseline_tests.sql`).
> - Bulk loads pay a per-row trigger cost.
> - Schema changes touching triggers need care in migrations.
>
> **Revisit if.** Trigger overhead is measurable at realistic ingestion volume, in which case specific checks may move to the application, with the test kept.

### 9.4 Decisions taken

All of the above were approved on 2026-10-14: ADR-014, ADR-013, changes A to J, and the defaults for OQ-016 and OQ-017 (left open until the graph read model and the entities module are designed).

## 10. What is deliberately not here

- Roles, `can_read_evidence`, investigation privacy: application layer (ADR-012).
- Graph traversal queries and depth and result limits: graph module, with `api-contract.md`.
- The initial entity types and predicates beyond `name`: defined by the Glasshouse fixture (`vocabulary.sql`, ADR-015).
- Materialized conflict and re-review queues: after Milestone 1 measurements.
