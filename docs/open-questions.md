# THREX — Open questions

Version 0.7 · 2026-12-13

Each question has a default assumption, so work can proceed. A default becomes a decision when it is recorded in `decisions.md`. "Blocks" names the deliverable that needs an answer first.

## Open

| ID | Question | Default assumption | Blocks |
| --- | --- | --- | --- |
| OQ-002 | What are the exact canonicalization rules for `content_hash` (key order, whitespace, null versus empty, number formatting)? | Canonical JSON: sorted keys, trimmed strings, empty string treated as null for CSV, numbers as given. | Ingestion contract |
| OQ-004 | What does `confidence` mean? | An ordinal strength of belief by the origin, not a calibrated probability, displayed in bands. Stored as `numeric(4,3)` between 0 and 1. | UI |
| OQ-008 | Does evidence visibility vary by source? | No. `can_read_evidence` returns true; the hook exists. | API contract |
| OQ-009 | Which document formats and what extraction tooling for M2? | Text-based PDF and plain text only; no OCR. | Milestone 2 |
| OQ-012 | What are the default and maximum traversal depth and result limits, and the latency target? | Default depth 2, maximum 3; default 100 nodes, maximum 500; target under one second on the fixture. | API contract |
| OQ-013 | How are conflicts between accepted single-valued assertions surfaced? | Detected mechanically (the `assertion_conflict` view) and listed in a review queue; no automatic status change. Filter by entity or materialize at scale. | Evidence module design |
| OQ-014 | Is an ingestion run transactional per run or per record? | Per record, with a run-level report of failures; a failed record never blocks the run. | Ingestion contract |
| OQ-016 | How do date-filtered queries treat imprecise validity bounds (for example "valid until some point in 2016")? | Filter on the stored bounds, and flag results whose `valid_precision` is `month` or `year` as approximate. | Graph read model, API contract |
| OQ-017 | How is the cached `entity.canonical_name` kept fresh across the module boundary (`evidence` cannot call `entities`)? | An in-process event emitted by `evidence` inside the transaction and handled in `entities`; a rebuild function recomputes from assertions. | Entities module design |
| OQ-018 | Deterministic proposals (`new_entity`, `record_identity`, `identifier_equality`, `carry_forward`, `name_exact_normalized`) must still be accepted by a user (ADR-004). How is that not a chore on every re-import? | One analyst bulk action per ingestion run, scoped by method, with a reason; individual review only for ambiguous mentions. | Ingestion contract, API contract |
| OQ-019 | When a record gets a new version, do unchanged derived assertions get evidence from the new version? | Yes: derivation re-runs and links new evidence, so only assertions the new version no longer supports stay in the re-review queue. | Ingestion contract |
| OQ-020 | When does derivation run relative to match acceptance? | Derivation of a record's assertions waits until its mentions' matches are accepted. Creating a new entity writes its `name` and identifier assertions immediately (accepted, `import_rule`), so identifier lookups work within one import. | Ingestion contract |
| OQ-021 | What is an assertion's identity, and what happens to confidence on corroboration? | Identity is subject, predicate, object or value, and validity bounds. A corroborating observation adds evidence only; confidence and status do not change. | Evidence module design |
| OQ-022 | Should a merge cite evidence? `entity_merge` has only a free-text reason. | Reason text cites the observation (for example INC-1). Revisit before the API contract; a `merge_evidence` link table is the likely fix. | API contract |
| OQ-023 | Are name variants from non-authoritative sources recorded as aliases? | No in the MVP; only the authoritative source (registry) and entity creation write `name` assertions. | Entities module design |
| OQ-024 | CSV edge cases: second occurrence of an external id in a file, unparseable event time, other encodings. | Fail the row (first occurrence wins) or fail the file for encoding; never guess or coerce. | Ingestion work package |
| OQ-025 | How are runs left `running` by a crash closed? | An explicit admin operation after a threshold (default one hour). No background process in the MVP. | Ingestion work package |
| OQ-026 | Should a missing record trigger any automatic action? | No. The report is information only; analysts decide. | Ingestion work package |

## Resolved

| ID | Question | Resolution | Recorded in |
| --- | --- | --- | --- |
| OQ-003 | Is immutability enforced by database triggers, the application layer, or both? | Both. The database enforces it with triggers and revoked privileges; the application validates early. | ADR-013 |
| OQ-005 | Does `valid_precision` need to differ per bound? | No. One precision applies to both bounds, and a CHECK forces each bound to the first day of its period. | ADR-005, `database-schema.md` section 6.4 |
| OQ-011 | What happens to investigation items and findings when an entity is merged or unmerged? | They keep the original ids and are resolved to the survivor at display time. No schema change is needed. | `database-schema.md` section 8 |
| OQ-006 | What are the initial entity types and predicates? | Company, port and shipment; predicates in `glasshouse-fixture.md` section 3. | ADR-015 |
| OQ-010 | Are events typed entities or their own table? | Typed entities with attribute assertions (shipments). | ADR-015 |
| OQ-015 | What exact signals does the first matcher use and how are thresholds set? | Identifier equality, normalized-name equality, trigram at or above 0.50, hard negative on differing identifiers; no automatic acceptance. | ADR-015 |
| OQ-007 | How does the MVP authenticate? | The actor named by `THREX_LOCAL_ACTOR` (default `local`), looked up on every request; no header or parameter can select it; unknown name gives 401. | ADR-017 |
| OQ-001 | What happens to a source record that disappears from a later import? | Never deleted. A sighting records which observations each run saw, and a report lists the records of a full-snapshot source not seen in its latest succeeded run. Information only. | ADR-016, `ingestion-contract.md` section 12 |