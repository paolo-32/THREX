# THREX — Glossary

Version 0.4 · 2026-12-13

Use these terms exactly in docs, code, API names, and conversation. Avoid loose substitutes ("record", "node", "edge", "link", "fact") unless they appear in the table below as defined terms.

| Term | Definition |
| --- | --- |
| **Actor** | Any identity that performs an action: a user, the `system` actor used for imports, or a service. Every write has an actor. |
| **Artifact** | An original stored file (for example a PDF or CSV), identified by its SHA-256 and belonging to a source. |
| **Assertion** | A claim about the world, proposed by the system or an analyst: either a relationship between two entities or an attribute value of one entity. Immutable except for its status. |
| **Assertion status** | `proposed`, `accepted`, `disputed`, `rejected`, or `superseded`. |
| **Attribute** | An assertion whose object is a literal value (for example `registered_in = Panama`) rather than another entity. |
| **Canonical entity** | See *Entity*. |
| **Canonical name** | The derived display name of an entity: analyst override first, otherwise the best current `name` assertion. |
| **Conflict** | Two accepted assertions on a single-valued predicate that disagree over an overlapping validity period. |
| **Confidence** | A number from 0 to 1 attached to an assertion, expressing how strongly the origin believes it. Not a calibrated probability (see `open-questions.md`). |
| **Contradicts** | An evidence stance indicating the evidence argues against the assertion. |
| **Edge** | The display of an accepted relationship assertion in the graph explorer. The stored object is the assertion. |
| **Entity** | The canonical object THREX believes exists in the world (a company, port, person, event). It sits above the preserved observations that describe it. |
| **Entity match** | A scored candidate link between a mention in an observation and an entity, with a review status. |
| **Entity merge** | A reversible, analyst-approved judgment that two canonical entities are the same. |
| **Evidence** | A specific, located piece of source material (a row, field, or passage) that supports or contradicts an assertion. |
| **Finding** | An analyst's conclusion within an investigation. Confirmed only when it cites at least one assertion or evidence. |
| **Identifier** | An attribute predicate flagged `is_identifier`, such as a registration number, used by matching. |
| **Ingestion run** | One execution of an import for a source, with its outcome and statistics. |
| **Investigation** | A saved analytical workspace holding a question, pinned items, notes, findings, and view state. |
| **Knowledge time** | The time axis of what THREX knew, reconstructed from `recorded_at` and status event logs. |
| **Locator** | The typed JSON that identifies where in an observation a piece of evidence lies. |
| **Mention** | The part of an observation, identified by a locator, that names an entity. One observation can contain several mentions, and each is matched separately. |
| **Observation** | A particular record obtained from a source at a particular version. Immutable and retained independently of any entity. |
| **Origin** | How an assertion came to exist: `import_rule`, `analyst`, `automated_inference`, or `ai_service`. |
| **Predicate** | A registered claim type (for example `owns`, `supplies`, `registered_in`), with allowed types, cardinality, and kind. |
| **Provenance chain** | Source → (Artifact) → Observation → Evidence → Assertion. |
| **Recorded at** | When THREX recorded an assertion. Distinct from when it was true. |
| **Relationship** | An assertion whose object is another entity. |
| **Sighting** | A record that an ingestion run saw an observation. One per successfully read row of a run; append-only. The basis of the missing-records report. |
| **Source** | The configured origin of imported information (a CSV export, an API, a database). |
| **Source event time** | The time a source states for the event a record describes. Nullable. Distinct from ingestion time. |
| **Supersede** | To replace a record with a corrected one that points back to it. The old record is kept and marked `superseded`. |
| **Supports** | An evidence stance indicating the evidence argues for the assertion. |
| **Survivor** | The active entity that a merged entity resolves to by following its merge chain. Reads resolve to the survivor; writes target it. |
| **Unsubstantiated** | An assertion with no active supporting evidence. Always visibly marked; never hidden. |
| **Valid time** | The time axis of when a claim is true in the world, described by `valid_from` and `valid_to`. |
| **Version** | The sequence number of an observation for a given `(source, external_id)`. A changed source record creates the next version. |
| **Withdrawn link** | An evidence link that was retracted with an actor and a reason. It stays in the record but no longer counts as support or contradiction. |
