# THREX — Domain model

Version 0.4 · 2026-12-13 · Implements ADR-003 to ADR-014 and ADR-016 (see `decisions.md`)

This document defines the conceptual model. `database-schema.md` and `001_baseline.sql` translate it into tables, keys, constraints, and indexes; the SQL is the authoritative DDL. Where this document and `decisions.md` disagree, `decisions.md` wins.

## 1. Governing rule

A **source record**, a **real-world entity**, and a **claim about that entity** are three different things. THREX keeps them separate so that it can explain conflicting data, undo bad matches, and reconstruct historical states.

| Thing | Object | Mutability |
| --- | --- | --- |
| What a source said | Observation (plus Artifact for files) | Immutable |
| What THREX believes exists | Entity | Identity stable; status and merges tracked |
| What THREX or an analyst claims is true | Assertion | Immutable except status |
| Why the claim is believed | Evidence, linked by stance | Immutable |

## 2. Provenance chain

```
Source ──► (Artifact) ──► Observation ──► Evidence ──► Assertion ──► Entity (graph edge or attribute)
                              │
                              └──► Entity match ──► Entity
```

An observation is linked to a canonical entity through an **entity match**. An assertion is linked to evidence through **assertion_evidence**. No link in the chain is implicit.

## 3. Object catalog (21 tables)

Common conventions: `id` is a UUID primary key; `created_by` / `reviewed_by` / `actor_id` reference `actor`; timestamps are UTC `timestamptz`. "Immutable" means no UPDATE of any column after insert, except where stated. Every table that records a write carries the actor who made it. Reference data managed by migrations (`predicate`, `entity_type`) is exempt, and an observation or a sighting is attributed through `ingestion_run.started_by`.

### 3.1 Identity

**actor** — who did something.

| Field | Notes |
| --- | --- |
| `id`, `name` | |
| `kind` | `user`, `system`, `service` |
| `role` | `viewer`, `analyst`, `admin` |
| `created_at` | |

### 3.2 Sources and ingestion

**source** — the configured origin of imported information (supplier registry CSV, procurement API, logistics database).

| Field | Notes |
| --- | --- |
| `id`, `name`, `source_type` | |
| `configuration` | JSONB |
| `created_at`, `created_by` | |

**artifact** — an original stored file. Unique on `(source_id, sha256)`.

| Field | Notes |
| --- | --- |
| `id`, `source_id` | |
| `filename`, `media_type`, `size_bytes` | |
| `sha256` | |
| `storage_uri` | behind the object-storage abstraction |
| `extraction_status` | `pending`, `done`, `failed`, `not_applicable` |
| `ingested_at` | |
| `created_by` | actor |

**ingestion_run** — one execution of an import.

| Field | Notes |
| --- | --- |
| `id`, `source_id` | |
| `started_at`, `finished_at` | |
| `status` | `running`, `succeeded`, `failed`, `partial` |
| `stats` | JSONB: counts of new, unchanged, changed, failed records |
| `started_by` | actor |

**observation** — a particular record obtained from a source, retained independently of any entity. Immutable.

| Field | Notes |
| --- | --- |
| `id`, `source_id`, `external_id` | |
| `version` | starts at 1 |
| `supersedes_observation_id` | nullable; the previous version |
| `artifact_id` | nullable; set for document-derived observations |
| `extractor` | nullable; extractor name and version for document-derived observations |
| `payload` | JSONB |
| `content_hash` | over the canonicalized payload |
| `source_event_time` | nullable; the time the source states for the event |
| `ingested_at` | required |
| `ingestion_run_id` | the run that first ingested it |

Unique: `(source_id, external_id, version)`. `content_hash` is indexed but not unique, because a record may return to earlier content (ADR-014). The version chain is the idempotency key: an incoming record is compared with the latest version only.

**sighting** — a record that an ingestion run saw an observation (ADR-016). Append-only.

| Field | Notes |
| --- | --- |
| `id` | |
| `ingestion_run_id`, `observation_id` | unique together; the run and the observation belong to the same source |
| `seen_at` | |

A run writes one sighting for every row it read successfully: of the new observation for a new or changed row, of the existing latest observation for an unchanged row. Failed rows get none. A sighting can only be added while the run is `running`, only for the latest version of a record, and once per record per run. Like an observation, a sighting is attributed through `ingestion_run.started_by`.

### 3.3 Evidence

**evidence** — a specific piece of source material supporting or contradicting a statement. Immutable.

| Field | Notes |
| --- | --- |
| `id`, `observation_id` | |
| `locator` | typed JSON (section 6) |
| `excerpt` | |
| `content_hash` | of the excerpt |
| `created_at`, `created_by` | |

### 3.4 Entities

**entity_type** — controlled vocabulary of entity types, managed by migrations: `name` (primary key, lowercase snake case) and `description`. `entity.entity_type` references it, and predicates name their allowed subject and object types from it.

**entity** — the canonical object THREX believes exists in the world (Asterion Industrial Group, Meridian Components, Port Helix). Events are typed entities with event-specific attributes (as assertions) until event-specific querying justifies a dedicated table.

| Field | Notes |
| --- | --- |
| `id`, `entity_type` | |
| `canonical_name` | derived display field (section 8) |
| `canonical_name_override` | nullable; set by an analyst |
| `status` | `active`, `merged`, `retired` |
| `merged_into_id` | nullable; set only while a merge is in force |
| `created_at`, `created_by`, `updated_at` | |

**entity_match** — a candidate link from an observation to an entity, with rationale and review status. Immutable except `status`, `reviewed_by`, `reviewed_at`.

| Field | Notes |
| --- | --- |
| `id`, `observation_id` | |
| `mention` | typed locator (section 6) naming the part of the observation that refers to the entity; default `{"type":"record"}` |
| `entity_id` | |
| `score` | |
| `method` | matcher name and version |
| `rationale` | JSONB: the features that drove the score |
| `status` | `proposed`, `accepted`, `rejected`, `superseded` |
| `supersedes_id` | nullable |
| `created_at`, `created_by`, `reviewed_by`, `reviewed_at` | |

One observation can name several entities (a shipment row has a supplier, a buyer, and a port), so a match refers to a **mention** within the observation. There is at most one accepted match per `(observation, mention)`, and no duplicate open candidate for the same `(observation, mention, entity)`.

**entity_match_event** — status history of a match: `id`, `entity_match_id`, `from_status`, `to_status`, `actor_id`, `reason`, `at`. Creation writes the first event, with `from_status` null.

**entity_merge** — a judgment that two canonical entities are the same.

| Field | Notes |
| --- | --- |
| `id` | |
| `source_entity_id`, `target_entity_id` | |
| `actor_id`, `reason`, `merged_at` | |
| `reversed_at`, `reversed_by` | null while in force |

### 3.5 Predicates and assertions

**predicate** — the registry of allowed claim types.

| Field | Notes |
| --- | --- |
| `name` | primary key, e.g. `owns`, `supplies`, `registered_in`, `name` |
| `kind` | `relationship`, `attribute` |
| `subject_types` | allowed entity types |
| `object_types` | for relationships: allowed entity types |
| `value_type` | for attributes: `string`, `date`, `number`, `boolean`, `json` |
| `cardinality` | `single`, `multi` |
| `is_identifier` | true for identifiers used in matching |
| `description` | |

**assertion** — a claim about the world. Immutable except `status`.

| Field | Notes |
| --- | --- |
| `id` | |
| `subject_entity_id` | |
| `predicate` | references `predicate.name` |
| `object_entity_id` | nullable |
| `object_value`, `value_type` | nullable; literal value for attribute predicates |
| `valid_from`, `valid_to` | nullable; world time, half-open |
| `valid_precision` | nullable; `day`, `month`, `year` |
| `recorded_at` | when THREX recorded it |
| `confidence` | 0 to 1 |
| `status` | `proposed`, `accepted`, `disputed`, `rejected`, `superseded` |
| `supersedes_id` | nullable |
| `origin_type` | `import_rule`, `analyst`, `automated_inference`, `ai_service` |
| `created_by` | actor |
| `method` | rule or service name and version |

**assertion_evidence** — many-to-many link between assertions and evidence. Insert-only apart from withdrawal; links are never deleted.

| Field | Notes |
| --- | --- |
| `id` | surrogate key |
| `assertion_id`, `evidence_id` | at most one active link per pair |
| `stance` | `supports`, `contradicts` |
| `note` | optional |
| `linked_at`, `linked_by` | |
| `withdrawn_at`, `withdrawn_by`, `withdrawn_reason` | null while the link is active; set together, once, and never changed afterwards |

A mislabelled stance or a mistaken link is corrected by withdrawing it and adding a new one.

**assertion_event** — status history: `id`, `assertion_id`, `from_status`, `to_status`, `actor_id`, `reason`, `at`. Creation writes the first event, with `from_status` null, so the initial status is part of the history. A transition event (non-null `from_status`) requires a reason.

### 3.6 Investigations

**investigation** — a saved analytical workspace.

| Field | Notes |
| --- | --- |
| `id`, `title`, `question` | |
| `created_by`, `created_at`, `updated_at` | |
| `state` | JSONB: view state only (layout, filters, expansion) |
| `status` | `open`, `archived` |

**investigation_item** — something pinned to an investigation.

| Field | Notes |
| --- | --- |
| `id`, `investigation_id` | |
| `entity_id`, `assertion_id`, `evidence_id`, `note_id` | nullable FKs |
| `query` | nullable JSONB: a validated query operation, never raw SQL |
| `position`, `added_by`, `added_at` | |

CHECK: exactly one of the five reference columns is non-null.

**investigation_note** — `id`, `investigation_id`, `body`, `created_by`, `created_at`, `updated_at`.

**finding** — an analyst's conclusion.

| Field | Notes |
| --- | --- |
| `id`, `investigation_id`, `statement` | |
| `status` | `draft`, `confirmed`, `withdrawn` |
| `created_by`, `created_at`, `updated_at` | |

A finding cannot move to `confirmed` unless it has at least one `finding_support` row.

**finding_support** — `id`, `finding_id`, `assertion_id` (nullable), `evidence_id` (nullable), `added_by`, `added_at`. CHECK: exactly one of the two references is non-null.

## 4. Relationships

```mermaid
erDiagram
    SOURCE ||--o{ ARTIFACT : stores
    SOURCE ||--o{ INGESTION_RUN : runs
    SOURCE ||--o{ OBSERVATION : provides
    ARTIFACT ||--o{ OBSERVATION : extracted_into
    INGESTION_RUN ||--o{ OBSERVATION : first_ingested
    INGESTION_RUN ||--o{ SIGHTING : saw
    OBSERVATION ||--o{ SIGHTING : seen_in
    OBSERVATION ||--o{ EVIDENCE : source_of
    OBSERVATION ||--o{ ENTITY_MATCH : proposes
    ENTITY ||--o{ ENTITY_MATCH : candidate
    ENTITY ||--o{ ENTITY_MERGE : merged_from
    ENTITY ||--o{ ASSERTION : subject
    ENTITY ||--o{ ASSERTION : object
    PREDICATE ||--o{ ASSERTION : types
    ASSERTION ||--o{ ASSERTION_EVIDENCE : cites
    EVIDENCE ||--o{ ASSERTION_EVIDENCE : cited_by
    ASSERTION ||--o{ ASSERTION_EVENT : history
    ENTITY_MATCH ||--o{ ENTITY_MATCH_EVENT : history
    INVESTIGATION ||--o{ INVESTIGATION_ITEM : contains
    INVESTIGATION ||--o{ INVESTIGATION_NOTE : has
    INVESTIGATION ||--o{ FINDING : concludes
    FINDING ||--o{ FINDING_SUPPORT : cites
    ACTOR ||--o{ ASSERTION : creates
    ENTITY_TYPE ||--o{ ENTITY : classifies
```

Every `created_by`, `reviewed_by`, `actor_id`, `linked_by`, `withdrawn_by`, `added_by`, `started_by`, and `reversed_by` column references `actor`; those edges are omitted from the diagram for readability.

## 5. Statuses and transitions

Every status change is performed by an actor with a reason and recorded in the relevant event log. Creation also writes an event, with `from_status` null.

**Assertion**

| From | To | Typical trigger |
| --- | --- | --- |
| `proposed` | `accepted`, `rejected`, `superseded` | analyst review; correction |
| `accepted` | `disputed`, `superseded` | contradicting evidence or conflict; correction |
| `disputed` | `accepted`, `rejected`, `superseded` | review outcome |
| `rejected` | `proposed` | analyst reopens |
| `superseded` | none (terminal) | |

**Entity match**

| From | To |
| --- | --- |
| `proposed` | `accepted`, `rejected`, `superseded` |
| `accepted`, `rejected` | `superseded` |

A match becomes `superseded` only by a new match record that points back to it with `supersedes_id` (same observation and mention). A `proposed` match is superseded when a re-run matcher replaces it.

**Entity:** `active` becomes `merged` when a merge takes effect and returns to `active` when the merge is reversed. `retired` is an analyst decision, and it is reversible by an admin.

**Actor-kind rules.** These are enforced in the database (ADR-013).
- A match is always created `proposed`. Only a `user` actor may accept a match.
- Only a `user` actor may merge entities or unmerge them.
- `ai_service` and `automated_inference` assertions are created `proposed`, and only a `user` actor may accept them. Import rules may create `accepted` assertions.
- An assertion with origin `analyst` is created by a `user` actor, and no other origin uses a `user` actor.
- New assertions and matches must target `active` entities. A merged or retired entity cannot be a subject, object, or match target, so code that writes resolves a merged id to its survivor first.

**Display rule.** The graph explorer shows `accepted` assertions as edges. `proposed` and `disputed` assertions are available for investigation and must be visually and semantically distinct. `rejected` and `superseded` are hidden by default but never deleted. An accepted assertion with no `supports` link is shown as unsubstantiated.

## 6. Evidence locator types

| `type` | Fields | Used for |
| --- | --- | --- |
| `record` | none | the whole observation |
| `csv_row` | `row`, optional `column` | tabular rows and cells |
| `json_path` | `path` | structured payloads |
| `text_span` | `page` (optional), `start`, `end` | passages in extracted document text |

`start` and `end` are character offsets into the observation's extracted text, which is why the extractor name and version are stored on the observation. New locator types are added here before use. The same locator format identifies a mention inside an observation (`entity_match.mention`).

## 7. Invariants

These are the data-integrity rules the automated tests must cover.

1. An assertion has exactly one of `object_entity_id` or `object_value`, consistent with its predicate's `kind`.
2. For an attribute predicate, `value_type` matches the predicate's `value_type`; for a relationship predicate, subject and object entity types are allowed by the registry.
3. `valid_from` is before `valid_to` when both are set.
4. Assertions, observations, evidence, and entity matches are never modified after insert, except the status fields named above.
5. Every status change has an event row with an actor.
6. A correction creates a new record that references the old one through `supersedes_id`; the old record becomes `superseded`.
7. A re-import of content identical to the latest version creates no new observation. Changed content creates exactly one new version, even when it returns to an earlier value (ADR-014).
8. A merge requires two active entities, so a cycle cannot arise, and resolution depth is capped.
9. Merging or unmerging never modifies any assertion or match.
10. A finding cannot be `confirmed` without a support link.
11. Evidence reads pass the permission function.
12. Every write has an actor, including imports (the `system` actor). Reference data managed by migrations is exempt.
13. Only a `user` actor accepts a match, merges, or unmerges. AI-origin assertions are accepted only by a `user` actor.
14. New assertions and matches target active entities only.
15. Every entity has an initial `name` assertion.

## 8. Derived values

**canonical_name.** In order: (1) `canonical_name_override`; (2) the accepted `name` assertion valid now with the highest confidence, ties broken by latest `recorded_at`; (3) the proposed `name` assertion with the highest confidence. Creating an entity always creates its initial `name` assertion, so a value always exists. The value is stored as a cache for search and recomputed whenever a `name` assertion changes status or an override is set (`database-schema.md` section 6.5); it is never a source of truth.

**Merge resolution.** To resolve entity `E`: while `E.merged_into_id` is set, follow it. The result is the surviving entity. Assertions and matches on merged entities appear under the survivor on every read path; resolution is implemented once, in the entities module. Reads resolve merges; writes target the survivor.

**Unsubstantiated.** An assertion with no active (non-withdrawn) `supports` row in `assertion_evidence`.

**Conflict.** Two accepted assertions on the same subject and a `single`-cardinality predicate with different values and overlapping validity.

**Missing record.** A record of a source configured with `snapshot: full` whose latest observation was sighted in an earlier run but not in the source's latest `succeeded` run (the `record_missing` view, ADR-016). Information only: it changes no status.

## 9. Temporal semantics

1. `valid_from` and `valid_to` describe when a claim is true in the world.
2. `recorded_at` is when THREX recorded the assertion.
3. `source_event_time` and `ingested_at` on an observation separate the time the source states from the time THREX ingested it.

Two supported questions:

- **Valid time:** what do we currently believe was true on a given date? Filter by validity interval and current status.
- **Knowledge time:** what did THREX know on a given date? Reconstruct from `recorded_at` and the status event logs.

The MVP interface exposes valid-time queries only. The schema supports both.

**Precision.** A bound with precision `month` or `year` is stored as the first day of the period and treated as the whole period when queried. For example, `valid_from = 2014-01-01` with precision `year` means "at some point in 2014".

## 10. Deliberately out of scope for the model

- Multi-tenancy and per-source access control (ADR-012 revisit condition).
- Dedicated event tables (events are typed entities for now).
- Per-bound validity precision.
- Representation of AI-model inference chains beyond `origin_type` and `method`.
