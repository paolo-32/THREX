# THREX — Glasshouse fixture specification

Version 0.2 · 2026-12-13 · Status: Accepted · Implements ADR-015; resolves OQ-006, OQ-010, OQ-015

Glasshouse is the small, deterministic, fictional supply-chain dataset that validates THREX end to end. It contains duplicate entities, conflicting records, shared suppliers, temporal change, an unsubstantiated tip and a record that changes and then reverts. Every number below was produced by the original `validate_fixture.py` (98 checks, all passing), which was lost (see the note below).

**Rebuilt 2026-12.** The CSVs, `ground_truth.csv`, `golden.json` and `validate_fixture.py` were lost. The CSVs, the mappings and `ground_truth.csv` are rebuilt data, written to fit the rules and numbers in this document. The vocabulary is now migration 0004. `validate_fixture.py` is not rebuilt: the checkpoints in section 6 are targets, checked by the tests of the work packages as they land (observation counts in ingestion, the rest in matching, evidence and the acceptance pass). A throwaway loader written for the rebuild reproduced every checkpoint in section 6 and the neighborhood in section 7, but it is not part of the repository. `ground_truth.csv` has 36 rows instead of the original 35; the reason could not be recovered.

## 1. Files

| File | Purpose |
| --- | --- |
| `registry_v1.csv`, `registry_v2.csv`, `registry_v3.csv` | Company registry exports (source `registry`, 9 rows each). v2 and v3 are later exports of the same records. |
| `procurement.csv` | Six purchase orders (source `procurement`). |
| `logistics.csv` | Two shipments (source `logistics`). |
| `incidents.csv` | Two incident notes (source `incidents`). Evidence for analysts; no structured mentions in the MVP. |
| `mappings/*.json` | One connector mapping per source (`ingestion-contract.md` section 6), meant for `source.configuration`. |
| `vocabulary.sql` | Replaced by migration `0004_glasshouse_vocabulary.py` (entity types and predicates). The actors are seeded by migration 0003. |
| `ground_truth.csv` | What each mention really refers to (36 rows; the `versions` column gives the version range of each row). The oracle for matching quality. |
| `golden.json` | Expected counts and expected query results at each checkpoint. |
| `validate_fixture.py` | Lost and not rebuilt (see the note above). |

There is no reference loader any more, so there is nothing to run here.

## 2. The world (ground truth)

Thirteen real-world things:

| Truth key | Type | Registry id | Notes |
| --- | --- | --- | --- |
| asterion | company | AIG-1001 | Holding company (Cyprus). Owns Northgate; owned Southgate until July 2015. |
| northgate | company | NGA-2001 | Assembler (UK), subsidiary of Asterion. |
| southgate | company | SGA-2002 | Assembler (Germany). Asterion from 2012-09 to 2015-07, then Orrin. |
| meridian | company | MER-3001 | Supplier of controllers (Malta). |
| orrin | company | ORR-4001 | Metals supplier. Registry says Panama; purchase orders say Malta. |
| kestrel | company | KES-5001 | Supplier shared by Northgate and Southgate. |
| bw_logistics | company | BWL-3301 | Carrier (Ireland). Trades as "Brightwater Intl Freight". |
| bw_shipping | company | BWS-7720 | A different carrier (Germany). Confusable with bw_logistics. |
| helix_marine | company | HMS-6001 | Port operator, home port Port Helix. |
| port_helix, port_amber | port | none | |
| shp_9001, shp_9002 | shipment | none | Events modelled as typed entities (OQ-010). |

## 3. Vocabulary (resolves OQ-006)

Entity types: `company`, `port`, `shipment`.

| Predicate | Kind | Subject → object / value | Cardinality | Identifier |
| --- | --- | --- | --- | --- |
| `name` | attribute | any → string (seeded by baseline) | multi | |
| `registration_number` | attribute | company → string | single | yes |
| `registered_in` | attribute | company → string | single | |
| `incorporated_on` | attribute | company → date | single | |
| `departed_on` | attribute | shipment → date | single | |
| `owns` | relationship | company → company | multi | |
| `supplies` | relationship | company → company | multi | |
| `located_in` | relationship | company → port | single | |
| `shipped_by`, `shipped_for` | relationship | shipment → company | single | |
| `departs_from`, `arrives_at` | relationship | shipment → port | single | |

`depends_on` from the earlier default is dropped: it would be an inferred relationship (`automated_inference`), and inference is deferred. No fixture row needs it.

## 4. Reference behaviour (what the modules must reproduce)

### 4.1 Ingestion
- Each CSV is stored as an artifact (unique per source and SHA-256). Each changed row becomes an observation with `artifact_id`, `extractor = csv_connector/1` and the next version; an unchanged row (same canonical hash as the latest version) is a no-op. `csv_row` locators refer to the data-row number in that observation's artifact.
- Hash: sorted keys, trimmed strings, empty string as null (OQ-002 default).
- `source_event_time` is the PO date, departure date or report date; null for registry exports.

### 4.2 Mentions
A mention is a cell that names an entity. Registry: the name cell (with `reg_id` as identifier), `parent_reg_id` (identifier only), `home_port`. Procurement: buyer and supplier. Logistics: shipment id (always a new entity, method `record_identity`), carrier, shipper, origin and destination port.

### 4.3 Matching (resolves OQ-015)
For each mention, in this order:
1. **Carry-forward.** A new version whose mention (name, identifier) is unchanged proposes a match to the survivor of the previous version's accepted entity (method `carry_forward`, score 1).
2. **Identifier equality.** An active entity with the same `registration_number` is the only candidate (score 1).
3. **Name.** Names are normalized (lowercase, punctuation removed, legal suffixes `ltd limited gmbh sa inc llc co plc ag` dropped). Equal after normalization scores 0.90 (`name_exact_normalized`); otherwise trigram similarity at or above **0.50** scores the similarity, capped at 0.89 (`name_trigram`). All qualifying candidates are proposed.
4. **Hard negative.** A candidate whose registration number differs from the mention's identifier is excluded, whatever its name similarity.
5. **No candidate.** The matcher creates a new entity (with its `name` and, when known, `registration_number` assertions, both `import_rule`, accepted, with evidence) and proposes a match to it (method `new_entity`).

Nothing is accepted automatically (ADR-004). Derivation of other assertions waits until the mention's match is accepted (OQ-020).

### 4.4 Review (scripted analyst `ana`)
Bulk-accept proposals whose method is deterministic (`new_entity`, `record_identity`, `identifier_equality`, `carry_forward`, `name_exact_normalized`) when the mention has a single candidate. For an ambiguous mention, accept the best and reject the rest with a reason. Matches never change an entity's merge state.

### 4.5 Derivation rules
| Source | Assertion | Status | Confidence |
| --- | --- | --- | --- |
| registry | `name`, `registration_number`, `registered_in`, `incorporated_on`, `located_in`, `owns` (valid from `parent_since`, month precision; evidence: parent cell and since cell) | accepted | 0.95 |
| procurement | `supplies` (supplier → buyer), `registered_in` from `supplier_country` | proposed | 0.70 / 0.60 |
| logistics | `name`, `departed_on`, `departs_from`, `arrives_at` | accepted | 0.80 |
| logistics | `shipped_by`, `shipped_for` | proposed | 0.70 |

A claim whose identity (subject, predicate, object, value, validity) matches a live assertion adds evidence to it instead of creating a new one; its confidence and status are unchanged (OQ-021). When a record changes version, derivation re-runs and re-supports every unchanged claim (OQ-019). When a registry record's parent changes, the old `owns` assertion is replaced by a copy bounded at the new `parent_since`, which supersedes it; the old one is marked `superseded`, never edited.

## 5. Traps and what each one tests

| Trap | Where | Expected outcome |
| --- | --- | --- |
| Similar names, different companies | Northgate vs Southgate (similarity 0.58) | Registry row for Southgate does not even propose Northgate (hard negative). PO-1003 buyer "Northgate Assembly" (no identifier) proposes both; analyst accepts Northgate and rejects Southgate. |
| Confusable but distinct | Brightwater Shipping vs Brightwater Logistics (0.39) | Never proposed as a match, never merged. SHP-9002's carrier resolves to Brightwater Shipping GmbH. |
| Genuine duplicate the matcher misses | "Brightwater Intl Freight" (0.36 and 0.38, below threshold) | Becomes its own entity (14 entities). Only INC-1 reveals it is Brightwater Logistics; the analyst merges (13 survivors). |
| Missing identifier | PO-1003 buyer, PO-1005 supplier "Orrin Metals", logistics names | Resolved by normalized name, reviewed by the analyst. |
| Shared supplier | Kestrel supplies Northgate (PO-1001, PO-1006) and Southgate (PO-1002) | One assertion per pair; PO-1001 and PO-1006 are two evidence rows on the same assertion. |
| Conflicting values | Orrin `registered_in`: Panama (registry) vs Malta (PO-1004, PO-1005) | After the analyst accepts Malta, `assertion_conflict` lists the pair. Resolved by disputing Malta. |
| Temporal change | Southgate sold to Orrin, registry v2 | Asterion → Southgate is bounded `[2012-09, 2015-07)`; Orrin → Southgate starts 2015-07; both month precision. Four evidence cells over two observation versions on the bounded assertion. |
| Cosmetic change | Meridian name, v2 | New version; the new name is a new assertion; the old name needs re-review; unchanged claims are re-supported. |
| A → B → A | Meridian name, v3 | A new version 3 (not a no-op) whose hash equals version 1. The "Limited" name now needs re-review instead. |
| Unsubstantiated tip | Analyst records Asterion owns Orrin (proposed, 0.30, no evidence) | Listed by `assertion_unsubstantiated`, the only entry. |
| Idempotent re-import | registry_v1 imported twice | Second run: 0 created, 0 versioned, 9 unchanged. |
| Reversible merge | Merge, unmerge, merge again | Assertions untouched by unmerge; survivors 13 → 14 → 13. |

## 6. Checkpoints (targets)

| Checkpoint | Observations | Entities (total / active / merged) | Matches | Assertions | Other |
| --- | --- | --- | --- | --- | --- |
| S1 registry v1 | 9 | 11 / 11 / 0 | 13 | 42 | evidence 42, links 44 |
| S1b re-import | 9 | 11 | 13 | 42 | |
| S2 procurement | 15 | 11 | 26 | 48 | 12 accepted + 1 rejected review |
| S3 logistics | 17 | 14 | 36 | 61 | 10 proposed |
| S4 incidents | 19 | 14 | 36 | 61 | |
| S5 analyst review | | | | 62 | accepted 59, proposed 3, conflicts 1, unsubstantiated 1 |
| S6 merge | | 14 / 13 / 1 | | | conflicts 1 |
| S7 registry v2 | 21 | | 39 | 65 | accepted 61, proposed 3, superseded 1; re-review queue 1 |
| S8 registry v3 | 22 | | 40 | 65 | re-review queue 1 (a different assertion) |
| S9 dispute | | | | 65 | accepted 60, disputed 1, proposed 3, superseded 1; conflicts 0 |
| S10a unmerged | | 14 / 14 / 0 | | 65 | |
| S10b re-merged | | 14 / 13 / 1 | | 65 | evidence 80, links 87 |

Matching quality against `ground_truth.csv`: 0 false merges at every checkpoint; 1 split entity (Brightwater Logistics) until the merge, 0 after. This is the baseline the matcher must not regress.

## 7. Investigation walkthrough

Question: "Who is connected to Orrin Metals SA, and how well is each connection supported?"

Expected bounded neighborhood (relationship assertions only; live statuses; merges resolved at read time; undirected traversal):

**Depth 1 (5 edges)**
- Asterion Industrial Group owns Orrin Metals SA (proposed; no evidence: the tip)
- Orrin Metals SA owns Southgate Assembly GmbH (accepted, from 2015-07)
- Orrin Metals SA supplies Northgate Assembly Ltd (proposed)
- Orrin Metals SA supplies Southgate Assembly GmbH (proposed)
- SHP-9001 shipped for Orrin Metals SA (accepted)

**Depth 2 adds 8 edges**: Asterion's ownership of Northgate and (until 2015-07) Southgate; Kestrel supplies Northgate and Southgate; Meridian supplies Northgate; SHP-9001 departs Port Helix, arrives Port Amber, and is shipped by Brightwater Logistics Ltd (through the merge).

Steps an analyst takes: open the neighborhood; open Orrin → Southgate and see two registry cells over one observation version; open the Asterion → Orrin edge and see it flagged unsubstantiated; open Orrin's `registered_in` and see the Panama vs Malta conflict with the disputed Malta assertion; follow SHP-9001 to its carrier and see the merge reason citing INC-1; save a finding.

## 8. Mapping to the definition of done

| Item | Covered by |
| --- | --- |
| Import two or more related CSV datasets | S1 to S4; Orrin appears in registry, procurement and logistics |
| Preserve each record and provenance | Observations (22 at the end), artifacts, and evidence on every assertion except the tip |
| Create entities without silently collapsing ambiguity | Traps 1 to 3; 0 false merges |
| Typed relationships | Section 3; `owns`, `supplies`, `shipped_by` and others |
| Bounded neighborhood | Section 7, depth 1 and 2 |
| Inspect supporting records | Trace checks: Kestrel supplies Northgate has PO-1001 and PO-1006; bounded ownership has four cells over two versions |
| Distinguish confirmed, proposed, disputed | S9 status counts |
| Save an investigation | Not seeded by the loader. The acceptance test creates the Section 7 investigation and a finding citing the Orrin → Southgate assertion. |
| Re-run an import without duplicates | S1b |
| Automated tests for integrity and authorization | `001_baseline_tests.sql`, this validator; authorization tests belong to the API work package |

## 9. Limits of the fixture

- The loader is naive and single-threaded. Concurrency, partial failure (OQ-014) and disappeared records (OQ-001) are not exercised.
- `entity.canonical_name` is not refreshed after the Meridian name change (OQ-017).
- Name variants from non-authoritative sources (for example "Meridian Components Limited" in a purchase order) are not recorded as aliases (OQ-023).
- Documents and text extraction (M2) are out of scope; INC-1's text is evidence only by a manual reference in the merge reason (OQ-022).
