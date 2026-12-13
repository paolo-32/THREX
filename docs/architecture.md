# THREX — Architecture

Version 0.7 · 2026-11-27 · Implements ADR-001, 002, 006, 012, 013, 014, 015, 016, 017 (see `decisions.md`)

## 1. Purpose and scope

THREX ingests disconnected datasets and documents, reconstructs an evidence-backed graph of entities and relationships, lets an analyst investigate it, and explains exactly why any connection exists.

The first release must answer one question convincingly:

> Given several disconnected datasets, can THREX reconstruct an evidence-backed graph of entities and relationships, let an analyst investigate it, and explain exactly why a particular connection exists?

**In scope for the MVP:** CSV and structured-record import; documents stored as artifacts with text extraction as a defined pipeline stage; canonical entities with preserved observations; duplicate-match proposals and review; typed, time-aware assertions; entity search and graph navigation; tracing any relationship to its evidence; an investigation workspace.

**Explicitly deferred:** web crawling, autonomous investigations, predictive AI and causal inference, real-time streaming at scale, multi-tenant SaaS, complex graph algorithms, dedicated graph storage.

The core is general-purpose, but it is validated through one narrow workflow: the fictional supply-chain investigation in the Glasshouse fixture.

## 2. Principles

1. **Build a reliable intelligence data core first. Make it extensible second. Add AI where it provides measurable value.**
2. The graph is a domain model, not a database brand. Only the graph module knows how edges are stored.
3. Source record, entity, and claim are three different things (`domain-model.md`).
4. Nothing enters the graph without an origin, and nothing is trusted without evidence or a visible "unsubstantiated" mark.
5. Uncertainty is stored, not resolved silently.
6. Specification before implementation; tests for every data-integrity and authorization rule.

## 3. System overview

```
┌───────────────────────────────────────────────┐
│ Analyst interface (React + TypeScript + Vite) │
│ Graph explorer · Entity search · Investigation│
└───────────────────────┬───────────────────────┘
                        │ REST / JSON (OpenAPI)
┌───────────────────────▼───────────────────────┐
│ FastAPI application                           │
│ Routing · Validation · current_actor · AuthZ  │
│                                               │
│  identity   sources   ingestion   entities    │
│  evidence   graph     investigations          │
│                                               │
│  persistence (engine, sessions, migrations)   │
└──────────┬─────────────────────────┬──────────┘
           │                         │
   ┌───────▼────────┐        ┌───────▼────────┐
   │ PostgreSQL     │        │ File storage   │
   │ (source of     │        │ (local FS      │
   │  truth)        │        │  behind an     │
   └────────────────┘        │  abstraction)  │
                             └────────────────┘
```

Background jobs are deferred. Ingestion runs in-process and synchronously at first; the `ingestion_run` record keeps the interface compatible with a later job queue.

## 4. Modules

One Python package, `threx`, one module per domain. A module owns its tables and its business rules.

| Module | Owns | Responsibilities |
| --- | --- | --- |
| `identity` | `actor` | Roles, `current_actor`, permission functions (`can_read_evidence`, review rights). |
| `sources` | `source`, `artifact` | Source registration, artifact storage and hashing, storage abstraction. |
| `ingestion` | `ingestion_run`, `sighting` | Connectors, parsing, normalization, content hashing, idempotency, sightings, match proposal orchestration (rules in `ingestion-contract.md`). Writes only through other modules' services. |
| `entities` | `entity`, `entity_match`, `entity_match_event`, `entity_merge` | Entity lifecycle, matching, review, merge and unmerge, merge resolution, canonical-name derivation. |
| `evidence` | `observation`, `evidence`, `predicate`, `assertion`, `assertion_evidence`, `assertion_event` | Observations, evidence, assertions, status transitions, conflict detection, unsubstantiated detection. |
| `graph` | none (read model) | Bounded traversal, neighborhoods, temporal filtering, search. Reads accepted assertions through the evidence and entities services. |
| `investigations` | `investigation`, `investigation_item`, `investigation_note`, `finding`, `finding_support` | Workspace state, notes, findings, support rules. |
| `persistence` | none | Engine, session management, base classes, migration helpers. Contains no business logic. |

### Dependency rules

Allowed call direction (an arrow means "may import and call"):

```
api ─► every domain module
ingestion ─► sources, entities, evidence
entities ─► evidence
graph ─► entities, evidence
investigations ─► entities, evidence, graph
every module ─► identity, persistence
```

- `evidence` must not import `entities`. Assertions refer to entity ids as opaque values at the code level; the foreign key exists only in the database schema.
- `graph` must not know how CSV files are parsed. `ingestion` must not invent graph semantics.
- A module must not read or write another module's tables directly. Database-level checks (triggers and constraints) read across tables by design (ADR-013); the rule governs application code.
- The cached `entity.canonical_name` is refreshed through an in-process event emitted by `evidence` and handled in `entities` (OQ-017).
- A test inspects imports and fails on any violation (ADR-001).
- "Every module → identity, persistence" means every module except those two: `persistence` imports no domain module, and `identity` imports only `persistence`.
- `core` (settings, errors) is shared infrastructure: any unit may import it, and it imports no other THREX unit.
- `api` and `main.py` are the composition layer and may import every module. `api` does not import `main`, and no domain module imports `api` or `main`.
- Dynamic imports (`__import__`, `import_module`) are not used in `threx`, because they would bypass the import test. A new top-level unit must be added to the test's dependency table and to this section.

## 5. Data flow

1. **Register** a source.
2. **Ingest.** A connector reads records, canonicalizes each payload, computes `content_hash`, and creates an observation. Identical content is a no-op; changed content creates the next version and flags dependent assertions for re-review. Files become artifacts, and extraction creates observations.
3. **Propose matches.** The matcher scores each entity mention in a new observation (a record may name several) against existing entities, identifiers first. It produces `entity_match` rows with status `proposed`, one per candidate and mention. Observations with no plausible match get a new entity and its initial `name` assertion.
4. **Derive assertions.** Import rules turn observation fields into assertions with `origin_type = import_rule`, status `proposed` or `accepted` according to the rule, each linked to evidence.
5. **Review.** Analysts accept or reject matches and assertions, and approve merges. Every action is attributed and logged.
6. **Explore.** The graph module serves bounded neighborhoods of accepted assertions, with proposed and disputed ones distinguishable.
7. **Investigate.** Analysts pin entities, assertions, and evidence, take notes, and record findings that cite their support.

## 6. Persistence

PostgreSQL is the single source of truth. SQLAlchemy 2.x models, Alembic migrations, and Pydantic schemas at the API boundary.

- Constraints do the structural work: CHECKs for exactly-one-of columns, unique keys for idempotency, foreign keys everywhere the model has a reference.
- Immutability and history follow ADR-008 and are enforced in the database (ADR-013): triggers allow only the listed status columns to change, and the application role cannot delete or truncate the append-only tables. `001_baseline.sql` is the authoritative DDL; `database-schema.md` explains it.
- JSONB is used for payloads, locators, configuration, and view state, never for core relational structure.
- Graph traversal uses recursive CTEs inside the graph module, always with an explicit depth and a result limit.
- Transactions are committed explicitly by the application layer, never by the session dependency. Deferred constraint triggers (ADR-013) fire at commit, so a failing commit must surface inside the request and map to a domain error.
- Migrations are hand-written; there is no autogenerate. Migrations 0001 and 0002 execute `001_baseline.sql` and `002_sighting.sql` unchanged. The baseline is not reversible (recreate the database); later migrations ship a downgrade where practical, and each has a test that tries to violate its new rule. `alembic.ini` lives at the repo root.

## 7. API principles

REST with JSON, versioned under `/api/v1`, with an OpenAPI contract generated by FastAPI. Detailed paths and payloads belong in `api-contract.md`.

Rules:

- Clients may only ask for operations the domain permits. There is no generic query endpoint.
- Traversal and search require explicit `depth` and `limit` parameters with enforced server maximums.
- Every endpoint depends on `current_actor` and calls a permission function (ADR-012).
- Responses distinguish assertion status and unsubstantiated state explicitly, never leaving it to the client to infer.
- Natural-language investigation, when added, is a separate interface over validated query operations. It never bypasses authorization and never executes generated SQL (ADR-006).

Initial resource groups: sources and artifacts; ingestions; entities (search, detail, neighbors, name override, merge and unmerge); entity matches (list, review); assertions (detail, create by analyst, status transitions, evidence links); evidence (detail, permission-checked); investigations (create, retrieve, items, notes, findings).

## 8. Authorization boundary

- Roles: `viewer` (read), `analyst` (read, review, create assertions, investigations, retire entities), `admin` (everything, including reactivating retired entities and managing actors).
- The MVP seeds one local user and one `system` actor. `current_actor` resolves the actor named by `THREX_LOCAL_ACTOR`, with no header or parameter override (ADR-017); real authentication can replace it without schema changes.
- Every route except `GET /api/v1/health` must reach `current_actor`. A test (`routes_without_actor`) enforces this at any dependency depth; `require(check)` attaches a permission function and answers 403 with a generic body.
- `can_read_evidence(actor, evidence)` exists from day one and initially returns true, so per-source restrictions can be added later at one point.
- Investigations are private to their creator by default.
- The database also enforces actor-kind rules: only a `user` actor can accept a match, merge, or unmerge, and AI-origin assertions are accepted only by a `user` actor (ADR-013).
- Required tests: a `viewer` cannot review matches, change assertion status, create assertions, or write investigations; every write path records an actor.

## 9. Technology stack

| Component | Initial choice |
| --- | --- |
| Backend | Python 3.12+, FastAPI |
| Data validation | Pydantic |
| ORM and migrations | SQLAlchemy 2.x, Alembic |
| Database | PostgreSQL |
| Testing | pytest |
| API contract | OpenAPI generated by FastAPI |
| Frontend | React, TypeScript, Vite |
| Graph visualization | Cytoscape.js |
| Local environment | Docker Compose for PostgreSQL only; application processes run locally |
| File storage | Local filesystem behind an object-storage abstraction |

## 10. Local development

- `docker compose up` starts PostgreSQL; the backend and frontend run as local processes.
- Configuration through environment variables, with `.env.example` committed and `.env` ignored.
- A dedicated test database, created and migrated by the test fixtures, never the development database.
- The Glasshouse fixture loads deterministically with one command.

## 11. Repository structure

```
threx/
├── README.md
├── pyproject.toml
├── alembic.ini
├── .env.example
├── docker-compose.yml
├── docs/
│   ├── architecture.md
│   ├── decisions.md          # single log, ADR-001 onward
│   ├── domain-model.md
│   ├── glossary.md
│   ├── roadmap.md
│   ├── open-questions.md
│   ├── database-schema.md
│   ├── ingestion-contract.md
│   └── api-contract.md       # later
├── backend/
│   ├── alembic/
│   │   ├── env.py
│   │   ├── sql/001_baseline.sql, 002_sighting.sql
│   │   └── versions/
│   ├── tests/
│   │   ├── conftest.py, support.py
│   │   ├── db/               # runs 001_baseline_tests.sql and 002_sighting_tests.sql
│   │   ├── unit/
│   │   ├── integration/
│   │   └── acceptance/
│   └── src/threx/
│       ├── main.py
│       ├── api/v1/
│       ├── core/             # config, errors
│       ├── identity/
│       ├── sources/
│       ├── ingestion/
│       ├── entities/
│       ├── evidence/
│       ├── graph/
│       ├── investigations/
│       └── persistence/
├── frontend/
└── sample_data/
    └── glasshouse/
```

## 12. Testing strategy

- **Unit tests** for pure logic: canonicalization and hashing, name derivation, merge resolution, status transitions, locator validation.
- **Integration tests** against a real PostgreSQL: constraints, idempotent re-import, append-only behavior, recursive traversal limits.
- **Acceptance tests** driven by the Glasshouse fixture, one per item in the definition of done (`roadmap.md`).
- **Fixture validation** (`sample_data/glasshouse/validate_fixture.py`) loads the Glasshouse scenario through the real schema guards against a scratch database and checks the golden results; it runs in CI.
- **Database violation tests** (`001_baseline_tests.sql`) against a real PostgreSQL, each trying to break one database-enforced rule.
- **Architecture test** enforcing the module dependency rules in section 4.
- Every invariant in `domain-model.md` section 7 has at least one test that tries to violate it.
- Tests marked `db` need PostgreSQL. They skip with the reason when it is unreachable, and fail instead when `THREX_REQUIRE_DB=1` (CI sets it). Each test gets its own scratch database (`threx_test_<random>`), never the development database. The SQL violation files run through psql (the host's on Linux and macOS, the compose container's otherwise) against a database migrated to the revision each file targets, and must report zero failures and at least their known number of checks.

## 13. Evolution

The decisions most likely to be revisited, and what would trigger it, are in the "Revisit if" lines of `decisions.md`. Candidates: extracting a module into a service (ADR-001), a dedicated graph store (ADR-002), automatic acceptance for verified identifiers (ADR-004), per-source access control (ADR-012).