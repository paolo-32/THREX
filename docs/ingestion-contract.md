# THREX — Ingestion contract

Version 0.2 (complete draft) · 2026-10-17 · Status: Draft · Implements ADR-010, 011, 014, 015, 016, 018, 019, 020
Sections 1 to 9 cover files, parsing, canonical form and hashing, observations, and connector mapping. Sections 10 to 15 cover runs, failure handling, sightings, review operations, module interfaces and conformance tests.

The reference behaviour is `sample_data/glasshouse/validate_fixture.py`. Where this document and the validator disagree, this document wins and the validator is fixed.

## 1. Pipeline

`register source → store artifact → parse → canonicalize → hash → observation → mentions → match proposals → review → derive assertions` (`architecture.md` section 5). This part specifies everything up to and including the connector mapping that drives mentions and derivation.

Principles:
- Ingestion never edits anything. It only appends observations, evidence, matches and assertions, and it always writes as an actor (the seeded `system` actor for imports).
- A connector is a declarative mapping plus a parser. It never invents graph semantics: it names which cells mention entities and which claims a record supports. The rules are data, not code.

## 2. Files and artifacts

- Every imported file is stored once as an artifact: `sha256` of the raw bytes, unique per source. Importing identical bytes again reuses the artifact.
- `extraction_status` is `done` once the file has been parsed successfully, and `failed` if it could not be parsed.
- Observations from the file carry `artifact_id` and `extractor = <connector>/<mapping version>` (for example `csv_connector/1`). Both are set, or neither (a database CHECK).

## 3. CSV parsing (the MVP connector)

| Rule | Behaviour |
| --- | --- |
| Encoding | UTF-8; a leading BOM is stripped. Any other encoding fails the file. |
| Format | Comma-delimited, RFC 4180 quoting, first line is the header. |
| Header | Names are trimmed and NFC-normalized. A duplicate or empty name fails the file. The mapping's id column must exist, or the file fails. |
| Row number | The 1-based ordinal of the data row in the file, header excluded. Completely empty lines are skipped and not counted. Locators (`csv_row.row`) use this number and refer to the observation's own artifact. |
| Row shape | A row with more or fewer cells than the header fails that row, not the file. |
| External id | The id column's canonical value. Empty fails the row. A second row with the same external id in one file fails that row (the first wins). |
| Event time | If the mapping names an event-time column, its ISO-8601 date becomes `source_event_time` (midnight UTC). An unparseable value fails the row. No column, or an empty cell, leaves it null. |

Row failures are reported per run (part 2); they never block other rows.

## 4. Canonical form and hash (resolves OQ-002)

The canonical payload of a record is:
1. Keys: NFC-normalized and trimmed.
2. String values: NFC-normalized and trimmed of leading and trailing whitespace; an empty result becomes `null`. No case folding, no other rewriting.
3. Numbers and booleans (from JSON sources): kept as parsed. `1` and `1.0` differ; a mapping may convert them. A CSV cell is always a string.

`content_hash` is the lowercase hex SHA-256 of the UTF-8 bytes of the canonical payload serialized as compact JSON (separators `,` and `:`), keys sorted, non-ASCII characters not escaped.

Consequences, each tested (section 8):
- The observation stores the **canonical payload**, so `content_hash` is always reproducible from the row itself.
- Key order, surrounding whitespace, and the difference between an empty cell and a missing value never create a new version.
- A column added to or removed from a source record is a change and creates a new version.
- Evidence `content_hash` is the SHA-256 of the evidence excerpt, and its excerpt is the cell's canonical value, or for a whole-record locator the non-null `key=value` pairs in key order joined by `, `.

## 5. Observations and versions (ADR-011, ADR-014)

For each record: compare the canonical hash with the **latest** version of `(source, external_id)`.
- No earlier version: insert version 1.
- Equal hash: no-op. Nothing is written.
- Different hash: insert version n+1 superseding the latest. This includes a return to earlier content (A, B, A creates three versions).

A concurrent duplicate insert loses on the unique key and is retried against the new latest version.

## 6. Connector mapping

A mapping is a JSON document stored in `source.configuration` under `mapping`, with an integer `version`. Changing a mapping increments the version. Assertions record the rule and version in `method` as `<source>/<rule>@<version>`, so old assertions keep the version that produced them.

```json
{
  "version": 1,
  "format": "csv",
  "id_column": "reg_id",
  "event_time_column": null,
  "snapshot": "full",
  "mentions": [
    {"column": "name", "entity_type": "company", "name_column": "name", "identifier_column": "reg_id"},
    {"column": "parent_reg_id", "entity_type": "company", "identifier_column": "parent_reg_id"},
    {"column": "home_port", "entity_type": "port", "name_column": "home_port"}
  ],
  "rules": [
    {"rule": "name", "subject": "name", "predicate": "name", "value_column": "name",
     "status": "accepted", "confidence": 0.95},
    {"rule": "owns", "subject": "parent_reg_id", "predicate": "owns", "object": "name",
     "valid_from_column": "parent_since", "valid_precision": "month",
     "evidence_columns": ["parent_reg_id", "parent_since"], "status": "accepted", "confidence": 0.95,
     "when_changed": "replace_with_bounded_copy"}
  ]
}
```

Meaning of the fields:
- **`snapshot`**: `full` if every file from this source lists all current records (a registry export), `delta` if a file may list only some (purchase orders). It only controls the missing-records report (section 12).
- **Mention** (`column`): the cell that names an entity; its locator is `csv_row` with that column, and it is the key of the match. `name_column` and `identifier_column` say where the matcher reads the name and the identifier. `always_new: true` marks a record that is its own entity (a shipment id); the match method is `record_identity`.
- **Rule**: one claim per record. `subject` and `object` name mentions; `value_column` gives an attribute value with its type taken from the predicate; `valid_from_column` and `valid_to_column` give validity, with the stated `valid_precision` and day-one bounds (database CHECK). `status` is `accepted` or `proposed` and is the rule's own policy; `confidence` is fixed per rule (OQ-004). `evidence_columns` default to the rule's value column, or the whole record if there is none.
- **Skipped rules**: a rule emits nothing when a mention it needs is empty, and waits when a needed mention has no accepted match (OQ-020).
- **`when_changed: replace_with_bounded_copy`** is the only non-declarative behaviour. When the new version of a record names a different value in the rule's subject mention than the previous version did, the previous assertion is replaced by a copy bounded at the new `valid_from`, which supersedes it (the old one is marked `superseded`, never edited), and the copy carries the old evidence plus the new version's. The new claim is then derived normally.

Defaults in force (unchanged from the fixture): corroboration adds evidence to an existing live assertion with the same identity (OQ-021); a new version re-supports every claim it still supports (OQ-019); only a user can accept matches (ADR-004) and the bulk action is one user operation per run (OQ-018).

## 7. Source event time and recorded time

`source_event_time` states when the source says the described event happened (PO date, departure date). It is not `recorded_at` and not valid time. Rules may copy it into validity only through an explicit `valid_from_column`. Nothing infers validity from it.

## 8. Conformance tests (each tries to break a rule)

| Rule | Test |
| --- | --- |
| Hash is reproducible | For every observation, hashing its stored payload equals `content_hash` (in the validator). |
| Key order does not matter | The same record with reordered keys is a no-op. |
| Whitespace and empty are normalized | `" Acme "` equals `"Acme"`; `""` equals null; neither creates a version. |
| NFC | A precomposed and a decomposed é produce the same hash. |
| A real change versions | A changed cell, or an added column, creates version n+1 superseding n. |
| Reverts version | A, B, A creates versions 1, 2, 3, with equal hashes for 1 and 3 (fixture S8). |
| Artifact reuse | The same bytes imported twice create one artifact. |
| Idempotent re-import | A second import of an unchanged file writes no observation (fixture S1b). |
| File rejection | A duplicate header, a missing id column, or non-UTF-8 bytes fails the file and writes no observation. |
| Row rejection | Wrong cell count, empty id, duplicate id in the file, and an unparseable event time each fail only their row. |
| Row numbers | Skipped empty lines do not shift locator row numbers. |
| Extractor pairing | An observation with an artifact but no extractor is rejected by the database (baseline test). |

Covered today by the validator: hash reproducibility, reverts, idempotent re-import. The rest become pytest cases in work package 4.

## 9. Defaults taken in this part

| ID | Question | Default | Blocks |
| --- | --- | --- | --- |
| OQ-024 | CSV edge cases: second occurrence of an external id in a file, unparseable event time, other encodings. | Fail the row (first occurrence wins) or fail the file for encoding; never guess or coerce. | Ingestion work package |

---

## 10. Runs

One ingestion run per imported file. `ingestion_run` is created `running` with the importing actor, and closed with a status and `stats`.

| Status | Condition |
| --- | --- |
| `succeeded` | The file parsed and no row failed (a header-only file counts: zero rows, no failures). |
| `partial` | At least one row failed and at least one row succeeded or was unchanged. |
| `failed` | A file-level failure (section 3), or every row failed. The artifact is kept with `extraction_status = failed`. |

`stats` shape: `rows`, `created`, `versioned`, `unchanged`, `failed`, `matches_proposed`, `entities_created`, and `failures`: a list of `{row, external_id, code, message}`, capped at 100 entries with `failures_truncated: true` when more occurred.

Failure codes: `wrong_cell_count`, `empty_external_id`, `duplicate_external_id`, `bad_event_time`, `mapping_error`, `integrity` (a database guard rejected the write; the message carries the `THREX:` text). An `integrity` failure signals a defect in the connector or mapping. It is reported, never worked around, and never fixed by weakening a guard.

## 11. Transactions and recovery (resolves OQ-014)

- The unit of work is one record: its observation, sighting, match proposals and any entity created for it commit together, under a savepoint. A failing record rolls back to its savepoint, is recorded in `failures`, and the run continues.
- Derivation is a separate step per observation (it waits for review, OQ-020), also under a savepoint.
- Re-importing is the retry: unchanged rows are no-ops, so repeating a file after a crash or a fix writes only what is missing.
- A crash leaves the run `running` and its committed records in place. An explicit admin operation, `close_stale_runs(older_than)`, marks such runs `failed` with a note; nothing does it in the background (OQ-025).

## 12. Sightings and missing records (resolves OQ-001)

A **sighting** records that a run saw a given observation. For every successfully read row, the run writes one sighting: of the new observation if the row is new or changed, or of the existing latest observation if it is unchanged. Failed rows get none. Sightings are append-only and unique per `(run, observation)` (migration 002, with its violation tests).

**Missing-records report** for a source with `snapshot: full`: the records whose latest observation was sighted in an earlier run but not in the source's latest `succeeded` run. A `partial` or `failed` run never serves as the reference, because its gaps may be failures, not removals. For `snapshot: delta` sources no report is produced.

The report is information only. Nothing is deleted, no assertion changes status, and nothing enters a review queue automatically. An analyst decides what a missing record means (for example, by retiring an entity or superseding an assertion with an end date).

## 13. Review operations (resolves OQ-018)

Each is a service operation that needs a `user` actor (the database already enforces this for accepting matches), and each writes the same event rows a single review would.

| Operation | Behaviour |
| --- | --- |
| `bulk_accept_matches(run, methods, reason)` | Accepts the proposed matches created by the run whose method is in `methods` and which are the **only** proposal for their mention. Reason is mandatory. Returns the counts and the mentions left for individual review. One transaction, one event per match. |
| `review_match(match, accept or reject, reason)` | A single decision. |
| `resolve_mention(observation, mention, choice, reason)` | `choice` is an entity id or `new_entity`. Accepts that choice and rejects the other proposals for the mention in one transaction. `new_entity` creates an entity (with its `name` and identifier assertions) when no candidate is right; this is also how an analyst recovers after rejecting the only candidate. |
| `derive(run or observation)` | Creates assertions for every observation whose mentions are all accepted, idempotently (a second call writes nothing). Returns the observations still waiting, by mention. |

An entity created by a `new_entity` proposal that the analyst later rejects stays in the database. The analyst can retire it; nothing removes it (OQ-020).

## 14. Module interfaces

Dependency directions follow `architecture.md` section 4 (ingestion may call sources, entities and evidence; entities may call evidence; evidence calls neither).

| Owner | Operation | Used for |
| --- | --- | --- |
| `sources` | `store_artifact(source, filename, media_type, bytes, actor)` | Section 2; returns the artifact, reusing identical bytes. |
| `evidence` | `record_observation(source, external_id, payload, artifact, extractor, event_time, run)` | Section 5; returns `created`, `versioned` or `unchanged` with the observation. |
| `evidence` | `upsert_claim(subject, predicate, object or value, validity, status, confidence, method, evidence_refs, actor)` | Get-or-create by assertion identity, then link evidence (OQ-021). |
| `evidence` | `replace_with_bounded_copy(assertion, valid_to, evidence_refs, actor)` | The `when_changed` behaviour; supersedes, never edits. |
| `entities` | `propose_matches(observation, mention)` | The matcher (ADR-015); creates entities and proposals. |
| `entities` | `create_entity(type, name, identifier, evidence_ref, actor)` | Calls `evidence.upsert_claim` for `name` and the identifier. |
| `ingestion` | `import_file`, `derive`, `bulk_accept_matches`, `resolve_mention`, `close_stale_runs`, `missing_records` | Orchestration. Reads the mapping, writes nothing directly. |

## 15. Conformance tests, part 2 (each tries to break a rule)

| Rule | Test |
| --- | --- |
| Run status | One bad row makes a `partial` run; a bad header makes a `failed` run; a clean file makes a `succeeded` run. |
| A failure never blocks | A file with a bad row in the middle still imports every other row. |
| Savepoint isolation | A row whose entity creation fails leaves no observation, match or sighting behind. |
| Integrity failures surface | A row that violates a guard is reported with code `integrity`, and the guard is not relaxed. |
| Retry is safe | After a simulated crash mid-file, re-importing the same file produces the same final state as one clean import. |
| Stale runs | `close_stale_runs` closes only `running` runs older than the threshold. |
| Sightings unique and append-only | A second sighting for the same `(run, observation)`, an update, and a delete are each rejected (migration 002 tests). |
| Sightings on unchanged rows | Re-importing an unchanged file writes sightings and no observations (fixture S1b, extended). |
| Missing records, full snapshot | Dropping a row from a later full-snapshot file lists it; the same drop in a `delta` source does not. |
| Partial run is not a reference | A partial run never produces a missing-records report. |
| Missing records change nothing | After the report, no assertion status or entity changed. |
| Bulk accept scope | `bulk_accept_matches` leaves ambiguous mentions untouched and accepts nothing outside the run or the listed methods. |
| Bulk accept needs a user | A `system` actor calling it is rejected. |
| Bulk accept needs a reason | An empty reason is rejected. |
| Resolve is atomic | If rejecting an alternative fails, the chosen match is not accepted either. |
| Derive is idempotent | Calling `derive` twice creates no further assertions, evidence links or events. |
| Derive waits | An observation with an unreviewed mention produces no assertions and is listed as waiting. |

## 16. Defaults taken in part 2

| ID | Question | Default | Blocks |
| --- | --- | --- | --- |
| OQ-025 | How are runs left `running` by a crash closed? | An explicit admin operation after a threshold (default one hour). No background process in the MVP. | Ingestion work package |
| OQ-026 | Should a missing record trigger any automatic action? | No. The report is information only; analysts decide. | Ingestion work package |