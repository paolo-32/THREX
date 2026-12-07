import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from support import alembic_config, migrate


def _scalar(url: URL, query: str) -> object:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return conn.execute(text(query)).scalar()
    finally:
        engine.dispose()


@pytest.mark.db
def test_upgrade_to_head(migrated_db: URL):
    assert _scalar(migrated_db, "SELECT version_num FROM alembic_version") == "0003"
    assert _scalar(migrated_db, "SELECT to_regclass('sighting')::text") == "sighting"


@pytest.mark.db
def test_sighting_downgrade_removes_its_objects(migrated_db: URL):
    command.downgrade(alembic_config(migrated_db), "0001")

    assert _scalar(migrated_db, "SELECT version_num FROM alembic_version") == "0001"
    assert _scalar(migrated_db, "SELECT to_regclass('sighting')") is None
    assert _scalar(migrated_db, "SELECT to_regclass('record_missing')") is None
    assert _scalar(migrated_db, "SELECT to_regprocedure('threx_sighting_guard()')") is None
    # The baseline is untouched.
    assert _scalar(migrated_db, "SELECT to_regclass('observation')::text") == "observation"


@pytest.mark.db
def test_seeded_actors(migrated_db: URL):
    engine = create_engine(migrated_db)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT name, kind, role FROM actor ORDER BY name")).all()
    finally:
        engine.dispose()

    assert [tuple(r) for r in rows] == [
        ("admin", "user", "admin"),
        ("local", "user", "analyst"),
        ("system", "system", "analyst"),
    ]


@pytest.mark.db
def test_seed_downgrade_removes_the_actors(migrated_db: URL):
    command.downgrade(alembic_config(migrated_db), "0002")

    assert _scalar(migrated_db, "SELECT count(*) FROM actor") == 0


@pytest.mark.db
def test_baseline_is_not_reversible(scratch_db: URL):
    migrate(scratch_db, "0001")
    with pytest.raises(RuntimeError, match="not reversible"):
        command.downgrade(alembic_config(scratch_db), "base")
