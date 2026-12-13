"""SQL helpers for tests that need rows owned by other work packages.

`evidence` owns neither sources, runs, entities nor assertions' creation logic yet,
so tests build them with plain SQL. The vocabulary below is test data only: the
real one comes with the Glasshouse migration (ADR-015).
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


def _system_actor(session: Session) -> UUID:
    return session.execute(text("SELECT id FROM actor WHERE name = 'system'")).scalar_one()


def seed_vocabulary(session: Session) -> None:
    """Two entity types and four predicates, named as in glasshouse-fixture.md."""
    session.execute(
        text(
            "INSERT INTO entity_type (name, description)"
            " VALUES ('company', 'test'), ('port', 'test')"
        )
    )
    session.execute(
        text(
            "INSERT INTO predicate (name, kind, subject_types, object_types, value_type,"
            "                       cardinality, is_identifier, description) VALUES"
            " ('owns', 'relationship', '{company}', '{company}', NULL, 'multi', false, 't'),"
            " ('located_in', 'relationship', '{company}', '{port}', NULL, 'single', false, 't'),"
            " ('registered_in', 'attribute', '{company}', NULL, 'string', 'single', false, 't'),"
            " ('registration_number', 'attribute', '{company}', NULL, 'string', 'single',"
            "  true, 't')"
        )
    )


def new_source_and_run(session: Session, source_name: str) -> tuple[UUID, UUID]:
    actor = _system_actor(session)
    source_id = session.execute(
        text(
            "INSERT INTO source (name, source_type, created_by) VALUES (:n, 'csv', :a) RETURNING id"
        ),
        {"n": source_name, "a": actor},
    ).scalar_one()
    run_id = session.execute(
        text("INSERT INTO ingestion_run (source_id, started_by) VALUES (:s, :a) RETURNING id"),
        {"s": source_id, "a": actor},
    ).scalar_one()
    return source_id, run_id


def _assertion_with_event(session: Session, subject: UUID, predicate: str, value: str) -> UUID:
    actor = _system_actor(session)
    assertion_id = session.execute(
        text(
            "INSERT INTO assertion (subject_entity_id, predicate, object_value, value_type,"
            "                       confidence, status, origin_type, created_by, method)"
            " VALUES (:s, :p, to_jsonb(CAST(:v AS text)), 'string', 0.95, 'accepted',"
            "         'import_rule', :a, 'test@1') RETURNING id"
        ),
        {"s": subject, "p": predicate, "v": value, "a": actor},
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO assertion_event (assertion_id, from_status, to_status, actor_id)"
            " VALUES (:i, NULL, 'accepted', :a)"
        ),
        {"i": assertion_id, "a": actor},
    )
    return assertion_id


def new_entity(session: Session, name: str, entity_type: str = "company") -> UUID:
    """An entity with its required initial `name` assertion."""
    entity_id = session.execute(
        text(
            "INSERT INTO entity (entity_type, canonical_name, created_by)"
            " VALUES (:t, :n, :a) RETURNING id"
        ),
        {"t": entity_type, "n": name, "a": _system_actor(session)},
    ).scalar_one()
    _assertion_with_event(session, entity_id, "name", name)
    return entity_id


def new_company(session: Session, name: str) -> UUID:
    return new_entity(session, name, "company")


def new_port(session: Session, name: str) -> UUID:
    return new_entity(session, name, "port")


def new_attribute_assertion(session: Session, entity_id: UUID, predicate: str, value: str) -> UUID:
    return _assertion_with_event(session, entity_id, predicate, value)
