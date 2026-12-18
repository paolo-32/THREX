"""Glasshouse vocabulary: entity types and predicates (ADR-015).

Both registries change only by migration. `name` is seeded by the baseline. The
vocabulary is the one in `docs/glasshouse-fixture.md` section 3.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

ENTITY_TYPES = ("company", "port", "shipment")

# name, kind, subject types, object types, value type, cardinality, identifier, description
PREDICATES = (
    (
        "registration_number",
        "attribute",
        "company",
        None,
        "string",
        "single",
        True,
        "Registration number of a company in its registry",
    ),
    (
        "registered_in",
        "attribute",
        "company",
        None,
        "string",
        "single",
        False,
        "Country where a company is registered",
    ),
    (
        "incorporated_on",
        "attribute",
        "company",
        None,
        "date",
        "single",
        False,
        "Date a company was incorporated",
    ),
    (
        "departed_on",
        "attribute",
        "shipment",
        None,
        "date",
        "single",
        False,
        "Date a shipment departed",
    ),
    (
        "owns",
        "relationship",
        "company",
        "company",
        None,
        "multi",
        False,
        "A company owns another company",
    ),
    (
        "supplies",
        "relationship",
        "company",
        "company",
        None,
        "multi",
        False,
        "A company supplies another company",
    ),
    (
        "located_in",
        "relationship",
        "company",
        "port",
        None,
        "single",
        False,
        "A company is based in a port",
    ),
    (
        "shipped_by",
        "relationship",
        "shipment",
        "company",
        None,
        "single",
        False,
        "The carrier of a shipment",
    ),
    (
        "shipped_for",
        "relationship",
        "shipment",
        "company",
        None,
        "single",
        False,
        "The company a shipment was made for",
    ),
    (
        "departs_from",
        "relationship",
        "shipment",
        "port",
        None,
        "single",
        False,
        "The port a shipment leaves from",
    ),
    (
        "arrives_at",
        "relationship",
        "shipment",
        "port",
        None,
        "single",
        False,
        "The port a shipment arrives at",
    ),
)


def _types(value: str | None) -> str:
    return "NULL" if value is None else f"'{{{value}}}'"


def _text(value: str | None) -> str:
    return "NULL" if value is None else f"'{value}'"


def upgrade() -> None:
    types = ", ".join(f"('{name}', 'Glasshouse entity type')" for name in ENTITY_TYPES)
    op.execute(f"INSERT INTO entity_type (name, description) VALUES {types}")
    rows = ", ".join(
        f"('{name}', '{kind}', {_types(subject)}, {_types(obj)}, {_text(value_type)}, "
        f"'{cardinality}', {str(identifier).lower()}, '{description}')"
        for name, kind, subject, obj, value_type, cardinality, identifier, description in PREDICATES
    )
    op.execute(
        "INSERT INTO predicate (name, kind, subject_types, object_types, value_type,"
        " cardinality, is_identifier, description) VALUES " + rows
    )


def downgrade() -> None:
    # Fails on the foreign keys once an assertion or an entity uses the vocabulary:
    # a vocabulary that is in use cannot be removed.
    names = ", ".join(f"'{name}'" for name, *_ in PREDICATES)
    op.execute(f"DELETE FROM predicate WHERE name IN ({names})")
    types = ", ".join(f"'{name}'" for name in ENTITY_TYPES)
    op.execute(f"DELETE FROM entity_type WHERE name IN ({types})")
