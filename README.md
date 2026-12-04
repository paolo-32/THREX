# THREX

Ingests disconnected datasets, builds an evidence-backed graph of entities and
relationships, and explains why every connection exists.

## Local setup

Requirements: [uv](https://docs.astral.sh/uv/), Docker, and `psql` on your PATH
(Linux and macOS; elsewhere the tests use the one in the compose container).

```sh
cp .env.example .env
docker compose up -d          # PostgreSQL 16 only
uv sync
uv run alembic upgrade head   # migrate the development database
uv run uvicorn threx.main:app --reload
```

Health check: `GET http://localhost:8000/api/v1/health`.

## Tests and linting

```sh
uv run pytest                     # database tests skip if PostgreSQL is down
THREX_REQUIRE_DB=1 uv run pytest  # ...or fail instead (CI)
uv run ruff check --fix && uv run ruff format
```

Each database test runs in its own scratch database (`threx_test_<random>`),
never in the development database.

## Layout

- `backend/alembic/sql/` — the authoritative DDL (`001_baseline.sql`, `002_sighting.sql`).
  Migrations run these files unchanged.
- `backend/src/threx/` — one package, one module per domain. Import rules are
  enforced by `backend/tests/unit/test_architecture.py`.
- `backend/tests/db/` — SQL violation tests for each database rule.
