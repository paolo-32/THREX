"""The Glasshouse vocabulary seeded by migration 0004 (glasshouse-fixture.md section 3)."""

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from support import alembic_config

# name -> (kind, subject types, object types, value type, cardinality, is identifier)
EXPECTED = {
    "name": ("attribute", ["*"], None, "string", "multi", False),
    "registration_number": ("attribute", ["company"], None, "string", "single", True),
    "registered_in": ("attribute", ["company"], None, "string", "single", False),
    "incorporated_on": ("attribute", ["company"], None, "date", "single", False),
    "departed_on": ("attribute", ["shipment"], None, "date", "single", False),
    "owns": ("relationship", ["company"], ["company"], None, "multi", False),
    "supplies": ("relationship", ["company"], ["company"], None, "multi", False),
    "located_in": ("relationship", ["company"], ["port"], None, "single", False),
    "shipped_by": ("relationship", ["shipment"], ["company"], None, "single", False),
    "shipped_for": ("relationship", ["shipment"], ["company"], None, "single", False),
    "departs_from": ("relationship", ["shipment"], ["port"], None, "single", False),
    "arrives_at": ("relationship", ["shipment"], ["port"], None, "single", False),
}


def _rows(url: URL, query: str) -> list[tuple]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text(query))]
    finally:
        engine.dispose()


@pytest.mark.db
def test_entity_types_are_company_port_and_shipment(migrated_db: URL):
    rows = _rows(migrated_db, "SELECT name FROM entity_type ORDER BY name")

    assert [name for (name,) in rows] == ["company", "port", "shipment"]


@pytest.mark.db
def test_predicates_match_the_fixture_vocabulary(migrated_db: URL):
    rows = _rows(
        migrated_db,
        "SELECT name, kind, subject_types, object_types, value_type, cardinality, is_identifier"
        " FROM predicate",
    )

    assert {name: tuple(rest) for name, *rest in rows} == EXPECTED


@pytest.mark.db
def test_downgrade_removes_the_vocabulary_and_keeps_the_baseline_name(migrated_db: URL):
    command.downgrade(alembic_config(migrated_db), "0003")

    assert _rows(migrated_db, "SELECT name FROM entity_type") == []
    assert _rows(migrated_db, "SELECT name FROM predicate") == [("name",)]
