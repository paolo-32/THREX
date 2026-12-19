"""Assertions, status changes, supersession, claims and conflicts against a real database."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from sqlhelpers import new_company, new_port, new_source_and_run
from threx.core.errors import Conflict, Forbidden, InvalidInput, NotFound
from threx.evidence.assertions import (
    change_status,
    create_assertion,
    find_conflicts,
    replace_with_bounded_copy,
    supersede_assertion,
    upsert_claim,
)
from threx.evidence.claims import NewAssertion
from threx.evidence.evidence import record_evidence
from threx.evidence.links import link_evidence, unsubstantiated_assertions, withdraw_link
from threx.evidence.models import Assertion, AssertionEvent, AssertionEvidence
from threx.evidence.observations import record_observation
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.persistence.db import get_session_factory

pytestmark = pytest.mark.db


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        yield db_session


def _actor(session: Session, name: str) -> Actor:
    found = get_actor_by_name(session, name)
    assert found is not None
    return found


@pytest.fixture
def system(session: Session) -> Actor:
    return _actor(session, "system")


@pytest.fixture
def analyst(session: Session) -> Actor:
    return _actor(session, "local")


@pytest.fixture
def acme(session: Session) -> UUID:
    return new_company(session, "Acme")


@pytest.fixture
def beta(session: Session) -> UUID:
    return new_company(session, "Beta")


def _attr(subject: UUID, value: str = "Malta", predicate: str = "registered_in", **changes):
    fields = {
        "subject_entity_id": subject,
        "predicate": predicate,
        "status": "accepted",
        "confidence": 0.95,
        "origin_type": "import_rule",
        "method": "registry/rule@1",
        "object_value": value,
    }
    return NewAssertion(**{**fields, **changes})


def _owns(subject: UUID, owned: UUID, **changes):
    return _attr(subject, None, "owns", object_entity_id=owned, **changes)


def _events(session: Session, assertion_id: UUID) -> list[AssertionEvent]:
    query = (
        select(AssertionEvent)
        .where(AssertionEvent.assertion_id == assertion_id)
        .order_by(AssertionEvent.at, AssertionEvent.from_status.nulls_first())
    )
    return list(session.scalars(query))


def _count(session: Session, predicate: str | None = None) -> int:
    query = select(func.count()).select_from(Assertion)
    if predicate is not None:
        query = query.where(Assertion.predicate == predicate)
    return session.scalar(query)


@pytest.fixture
def evidence_ids(session: Session, system: Actor) -> list[UUID]:
    source_id, run_id = new_source_and_run(session, "registry")
    observation = record_observation(
        session,
        source_id=source_id,
        external_id="1",
        payload={"id": "1"},
        ingestion_run_id=run_id,
    ).observation
    ids = [
        record_evidence(
            session,
            observation_id=observation.id,
            locator={"type": "csv_row", "row": row},
            excerpt=f"cell {row}",
            actor=system,
        ).id
        for row in (1, 2, 3)
    ]
    session.commit()
    return ids


# --- create_assertion --------------------------------------------------------


def test_an_attribute_is_created_with_its_first_event(session: Session, system: Actor, acme):
    created = create_assertion(session, _attr(acme), system)
    session.commit()
    session.expire_all()

    stored = session.get(Assertion, created.id)
    assert (stored.object_value, stored.value_type) == ("Malta", "string")
    assert (stored.object_entity_id, stored.status) == (None, "accepted")
    assert stored.confidence == Decimal("0.950")
    assert (stored.created_by, stored.method) == (system.id, "registry/rule@1")
    assert stored.recorded_at is not None
    [event] = _events(session, stored.id)
    assert (event.from_status, event.to_status, event.actor_id) == (None, "accepted", system.id)


def test_a_relationship_points_at_an_entity(session: Session, system: Actor, acme, beta):
    created = create_assertion(session, _owns(acme, beta), system)
    session.commit()

    assert created.object_entity_id == beta
    assert created.object_value is None
    assert created.value_type is None


def test_validity_is_stored(session: Session, system: Actor, acme, beta):
    created = create_assertion(
        session,
        _owns(
            acme,
            beta,
            valid_from=date(2012, 9, 1),
            valid_to=date(2015, 7, 1),
            valid_precision="month",
        ),
        system,
    )
    session.commit()
    session.expire_all()

    stored = session.get(Assertion, created.id)
    assert (stored.valid_from, stored.valid_to) == (date(2012, 9, 1), date(2015, 7, 1))
    assert stored.valid_precision == "month"


def test_a_database_rule_violation_is_an_input_error_and_the_transaction_survives(
    session: Session, system: Actor, acme
):
    port = new_port(session, "Port Helix")

    # `owns` links companies; a port cannot be its subject.
    with pytest.raises(InvalidInput):
        create_assertion(session, _owns(port, acme), system)
    create_assertion(session, _attr(acme), system)
    session.commit()

    assert _count(session, "owns") == 0
    assert _count(session, "registered_in") == 1


def test_analyst_origin_needs_a_user_actor(session: Session, system: Actor, analyst: Actor, acme):
    with pytest.raises(InvalidInput):
        create_assertion(session, _attr(acme, origin_type="analyst"), system)

    create_assertion(session, _attr(acme, origin_type="analyst"), analyst)
    session.commit()


def test_a_retired_entity_cannot_be_a_subject(session: Session, system: Actor, acme):
    session.execute(text("UPDATE entity SET status = 'retired' WHERE id = :i"), {"i": acme})

    with pytest.raises(InvalidInput):
        create_assertion(session, _attr(acme), system)


def test_an_unknown_subject_is_not_found(session: Session, system: Actor):
    with pytest.raises(NotFound):
        create_assertion(session, _attr(uuid4()), system)


def test_a_bad_claim_writes_nothing(session: Session, system: Actor, acme):
    with pytest.raises(InvalidInput):
        create_assertion(session, _attr(acme, predicate="no_such_predicate"), system)
    assert _count(session, "no_such_predicate") == 0


def test_the_service_never_commits(session: Session, system: Actor, acme):
    create_assertion(session, _attr(acme), system)
    session.rollback()

    assert _count(session, "registered_in") == 0


# --- change_status -----------------------------------------------------------


def test_every_status_change_writes_an_event_with_actor_and_reason(
    session: Session, system: Actor, analyst: Actor, acme
):
    created = create_assertion(session, _attr(acme, status="proposed"), system)
    session.commit()
    path = [
        ("accepted", "reviewed"),
        ("disputed", "conflicting source"),
        ("rejected", "source was wrong"),
        ("proposed", "reopened"),
    ]
    for status, reason in path:
        change_status(session, created.id, status, analyst, reason)
        session.commit()

    events = _events(session, created.id)
    assert [(e.from_status, e.to_status) for e in events] == [
        (None, "proposed"),
        ("proposed", "accepted"),
        ("accepted", "disputed"),
        ("disputed", "rejected"),
        ("rejected", "proposed"),
    ]
    assert [e.reason for e in events[1:]] == [reason for _, reason in path]
    assert {e.actor_id for e in events[1:]} == {analyst.id}
    assert session.get(Assertion, created.id).status == "proposed"


def _assertion_in(session, system, analyst, subject, status: str) -> Assertion:
    created = create_assertion(
        session, _attr(subject, status="accepted" if status == "accepted" else "proposed"), system
    )
    if status == "rejected":
        change_status(session, created.id, "rejected", analyst, "wrong")
    session.commit()
    return created


@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("accepted", "proposed"),
        ("accepted", "rejected"),
        ("accepted", "accepted"),
        ("rejected", "accepted"),
        ("proposed", "disputed"),
    ],
)
def test_a_transition_outside_the_table_is_a_conflict(
    session: Session, system: Actor, analyst: Actor, acme, start: str, target: str
):
    created = _assertion_in(session, system, analyst, acme, start)

    with pytest.raises(Conflict):
        change_status(session, created.id, target, analyst, "no")
    assert session.get(Assertion, created.id).status == start


def test_superseded_is_reached_only_through_supersession(
    session: Session, system: Actor, analyst: Actor, acme
):
    created = create_assertion(session, _attr(acme), system)

    with pytest.raises(InvalidInput):
        change_status(session, created.id, "superseded", analyst, "just because")


def test_a_reason_is_required_and_the_assertion_must_exist(
    session: Session, system: Actor, analyst: Actor, acme
):
    created = create_assertion(session, _attr(acme), system)

    with pytest.raises(InvalidInput):
        change_status(session, created.id, "disputed", analyst, "  ")
    with pytest.raises(NotFound):
        change_status(session, uuid4(), "disputed", analyst, "reason")


def test_only_a_user_accepts_an_ai_assertion(session: Session, system: Actor, analyst: Actor, acme):
    created = create_assertion(
        session, _attr(acme, status="proposed", origin_type="ai_service"), system
    )
    session.commit()

    with pytest.raises(Forbidden):
        change_status(session, created.id, "accepted", system, "auto")
    change_status(session, created.id, "accepted", analyst, "checked")
    session.commit()

    assert created.status == "accepted"


# --- supersede_assertion -----------------------------------------------------


def test_supersession_replaces_and_marks_the_old_one(
    session: Session, system: Actor, analyst: Actor, acme
):
    old = create_assertion(session, _attr(acme, "Malta"), system)
    session.commit()

    correction = _attr(acme, "Cyprus", origin_type="analyst")
    new = supersede_assertion(session, old.id, correction, analyst, "typo in source")
    session.commit()
    session.expire_all()

    assert new.supersedes_id == old.id
    assert session.get(Assertion, old.id).status == "superseded"
    assert session.get(Assertion, new.id).status == "accepted"
    last = _events(session, old.id)[-1]
    assert (last.from_status, last.to_status, last.reason) == (
        "accepted",
        "superseded",
        "typo in source",
    )


def test_a_rejected_assertion_cannot_be_superseded_and_nothing_is_written(
    session: Session, system: Actor, analyst: Actor, acme
):
    old = create_assertion(session, _attr(acme, status="proposed"), system)
    change_status(session, old.id, "rejected", analyst, "wrong")
    session.commit()

    with pytest.raises(Conflict):
        supersede_assertion(session, old.id, _attr(acme, "Cyprus"), analyst, "fix")
    assert _count(session, "registered_in") == 1


def test_a_replacement_refused_by_the_database_leaves_the_old_assertion_untouched(
    session: Session, system: Actor, analyst: Actor, acme
):
    old = create_assertion(session, _attr(acme), system)
    session.commit()

    # An analyst cannot create an import_rule assertion, so the replacement is refused.
    with pytest.raises(InvalidInput):
        supersede_assertion(session, old.id, _attr(acme, "Cyprus"), analyst, "fix")

    assert session.get(Assertion, old.id).status == "accepted"
    assert _count(session, "registered_in") == 1


# --- upsert_claim ------------------------------------------------------------


def test_a_new_claim_is_created_with_supporting_evidence(
    session: Session, system: Actor, acme, evidence_ids
):
    result = upsert_claim(session, _attr(acme), evidence_ids[:2], system)
    session.commit()

    assert result.outcome == "created"
    links = session.scalars(select(AssertionEvidence)).all()
    assert {(link.evidence_id, link.stance) for link in links} == {
        (evidence_ids[0], "supports"),
        (evidence_ids[1], "supports"),
    }
    assert result.assertion.id not in unsubstantiated_assertions(session)


def test_the_same_claim_again_only_adds_evidence(
    session: Session, system: Actor, analyst: Actor, acme, evidence_ids
):
    first = upsert_claim(session, _attr(acme), evidence_ids[:1], system)
    session.commit()
    change_status(session, first.assertion.id, "disputed", analyst, "conflicting source")
    session.commit()

    again = upsert_claim(
        session, _attr(acme, confidence=0.3, status="proposed"), evidence_ids[1:], system
    )
    session.commit()

    assert again.outcome == "corroborated"
    assert again.assertion.id == first.assertion.id
    assert (again.assertion.status, again.assertion.confidence) == ("disputed", Decimal("0.950"))
    assert _count(session, "registered_in") == 1
    assert len(session.scalars(select(AssertionEvidence)).all()) == 3


def test_linking_the_same_evidence_twice_is_harmless(
    session: Session, system: Actor, acme, evidence_ids
):
    upsert_claim(session, _attr(acme), evidence_ids[:1], system)
    again = upsert_claim(session, _attr(acme), evidence_ids[:1] * 2, system)

    assert again.outcome == "corroborated"
    assert len(session.scalars(select(AssertionEvidence)).all()) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"object_value": "Panama"},
        {"valid_from": date(2015, 1, 1)},
        {"valid_to": date(2016, 1, 1)},
    ],
    ids=["other value", "other start", "other end"],
)
def test_a_different_identity_is_a_different_assertion(
    session: Session, system: Actor, acme, changes: dict
):
    upsert_claim(session, _attr(acme), [], system)

    result = upsert_claim(session, _attr(acme, **changes), [], system)

    assert result.outcome == "created"
    assert _count(session, "registered_in") == 2


def test_precision_is_not_part_of_the_identity(session: Session, system: Actor, acme):
    day = _attr(acme, valid_from=date(2015, 7, 1), valid_precision="day")
    month = _attr(acme, valid_from=date(2015, 7, 1), valid_precision="month")
    first = upsert_claim(session, day, [], system)

    again = upsert_claim(session, month, [], system)

    assert again.outcome == "corroborated"
    assert again.assertion.id == first.assertion.id


def test_a_relationship_is_identified_by_its_object(session: Session, system: Actor, acme, beta):
    gamma = new_company(session, "Gamma")
    upsert_claim(session, _owns(acme, beta), [], system)

    assert upsert_claim(session, _owns(acme, beta), [], system).outcome == "corroborated"
    assert upsert_claim(session, _owns(acme, gamma), [], system).outcome == "created"


def test_rejected_and_superseded_assertions_are_never_corroborated(
    session: Session, system: Actor, analyst: Actor, acme
):
    first = upsert_claim(session, _attr(acme, status="proposed"), [], system).assertion
    change_status(session, first.id, "rejected", analyst, "wrong")
    assert upsert_claim(session, _attr(acme), [], system).outcome == "created"

    live = upsert_claim(session, _attr(acme, "Cyprus"), [], system).assertion
    correction = _attr(acme, "Greece", origin_type="analyst")
    supersede_assertion(session, live.id, correction, analyst, "fix")
    assert upsert_claim(session, _attr(acme, "Cyprus"), [], system).outcome == "created"


def test_a_claim_without_evidence_is_unsubstantiated(session: Session, system: Actor, acme):
    result = upsert_claim(session, _attr(acme), [], system)

    assert result.assertion.id in unsubstantiated_assertions(session)


def test_an_unknown_evidence_id_leaves_no_assertion_behind(
    session: Session, system: Actor, acme, evidence_ids
):
    with pytest.raises(NotFound):
        upsert_claim(session, _attr(acme), [evidence_ids[0], uuid4()], system)

    assert _count(session, "registered_in") == 0
    assert len(session.scalars(select(AssertionEvidence)).all()) == 0


# --- replace_with_bounded_copy -----------------------------------------------


def _open_ownership(session, system, acme, beta, evidence_ids):
    return upsert_claim(
        session,
        _owns(acme, beta, valid_from=date(2012, 9, 1), valid_precision="month", confidence=0.9),
        evidence_ids[:2],
        system,
    ).assertion


def test_a_bounded_copy_supersedes_the_old_assertion(
    session: Session, system: Actor, acme, beta, evidence_ids
):
    old = _open_ownership(session, system, acme, beta, evidence_ids)
    session.commit()

    copy = replace_with_bounded_copy(
        session,
        old.id,
        valid_to=date(2015, 7, 1),
        evidence_ids=evidence_ids[2:],
        actor=system,
        reason="parent changed in registry v2",
    )
    session.commit()
    session.expire_all()

    old, copy = session.get(Assertion, old.id), session.get(Assertion, copy.id)
    assert old.status == "superseded"
    assert (old.valid_to, old.valid_from) == (None, date(2012, 9, 1))  # never edited
    assert copy.supersedes_id == old.id
    assert (copy.valid_from, copy.valid_to, copy.valid_precision) == (
        date(2012, 9, 1),
        date(2015, 7, 1),
        "month",
    )
    assert (copy.status, copy.confidence, copy.method, copy.origin_type) == (
        "accepted",
        Decimal("0.900"),
        old.method,
        "import_rule",
    )
    assert (copy.subject_entity_id, copy.object_entity_id) == (
        old.subject_entity_id,
        old.object_entity_id,
    )


def test_the_copy_carries_the_old_evidence_plus_the_new(
    session: Session, system: Actor, acme, beta, evidence_ids
):
    old = _open_ownership(session, system, acme, beta, evidence_ids)
    withdrawn = session.scalars(
        select(AssertionEvidence).where(AssertionEvidence.evidence_id == evidence_ids[1])
    ).one()
    withdraw_link(session, withdrawn.id, system, "wrong cell")
    link_evidence(
        session,
        assertion_id=old.id,
        evidence_id=evidence_ids[2],
        stance="contradicts",
        actor=system,
        note="a doubt",
    )
    session.commit()

    copy = replace_with_bounded_copy(
        session,
        old.id,
        valid_to=date(2015, 7, 1),
        evidence_ids=[evidence_ids[1]],
        actor=system,
        reason="parent changed",
    )
    session.commit()

    links = session.scalars(
        select(AssertionEvidence).where(AssertionEvidence.assertion_id == copy.id)
    ).all()
    assert {(link.evidence_id, link.stance, link.note) for link in links} == {
        (evidence_ids[0], "supports", None),  # carried over
        (evidence_ids[2], "contradicts", "a doubt"),  # carried over with stance and note
        (evidence_ids[1], "supports", None),  # the new evidence (the old link was withdrawn)
    }
    # The old assertion keeps all its links, withdrawn ones included.
    old_links = session.scalars(
        select(AssertionEvidence).where(AssertionEvidence.assertion_id == old.id)
    ).all()
    assert len(old_links) == 3


@pytest.mark.parametrize(
    ("valid_to", "expected"),
    [
        (date(2012, 9, 1), InvalidInput),  # not after the start
        (date(2015, 7, 15), InvalidInput),  # month precision needs the first day
    ],
)
def test_a_bad_end_date_is_rejected_and_nothing_changes(
    session: Session, system: Actor, acme, beta, evidence_ids, valid_to, expected
):
    old = _open_ownership(session, system, acme, beta, evidence_ids)
    session.commit()

    with pytest.raises(expected):
        replace_with_bounded_copy(
            session, old.id, valid_to=valid_to, evidence_ids=[], actor=system, reason="x"
        )
    assert session.get(Assertion, old.id).status == "accepted"
    assert _count(session, "owns") == 1


def test_a_superseded_rejected_or_already_bounded_assertion_cannot_be_bounded(
    session: Session, system: Actor, analyst: Actor, acme, beta, evidence_ids
):
    old = _open_ownership(session, system, acme, beta, evidence_ids)
    copy = replace_with_bounded_copy(
        session, old.id, valid_to=date(2015, 7, 1), evidence_ids=[], actor=system, reason="x"
    )
    with pytest.raises(Conflict):  # superseded
        replace_with_bounded_copy(
            session, old.id, valid_to=date(2014, 1, 1), evidence_ids=[], actor=system, reason="x"
        )
    with pytest.raises(Conflict):  # already has an end
        replace_with_bounded_copy(
            session, copy.id, valid_to=date(2014, 1, 1), evidence_ids=[], actor=system, reason="x"
        )

    other = upsert_claim(session, _owns(beta, acme, status="proposed"), [], system).assertion
    change_status(session, other.id, "rejected", analyst, "wrong")
    with pytest.raises(Conflict):  # rejected
        replace_with_bounded_copy(
            session, other.id, valid_to=date(2015, 7, 1), evidence_ids=[], actor=system, reason="x"
        )


def test_a_disputed_assertion_is_replaced_by_a_proposed_copy(
    session: Session, system: Actor, analyst: Actor, acme, beta, evidence_ids
):
    old = _open_ownership(session, system, acme, beta, evidence_ids)
    change_status(session, old.id, "disputed", analyst, "conflicting source")
    session.commit()

    copy = replace_with_bounded_copy(
        session,
        old.id,
        valid_to=date(2015, 7, 1),
        evidence_ids=[evidence_ids[2]],
        actor=system,
        reason="parent changed",
    )
    session.commit()
    session.expire_all()

    assert session.get(Assertion, old.id).status == "superseded"
    copy = session.get(Assertion, copy.id)
    assert (copy.status, copy.supersedes_id, copy.valid_to) == (
        "proposed",
        old.id,
        date(2015, 7, 1),
    )
    assert copy.confidence == Decimal("0.900")
    assert [(e.from_status, e.to_status) for e in _events(session, copy.id)] == [(None, "proposed")]
    links = session.scalars(
        select(AssertionEvidence).where(AssertionEvidence.assertion_id == copy.id)
    ).all()
    assert {link.evidence_id for link in links} == set(evidence_ids)


# --- find_conflicts ----------------------------------------------------------


def test_two_accepted_values_on_a_single_predicate_conflict(
    session: Session, system: Actor, analyst: Actor, acme, beta
):
    malta = create_assertion(session, _attr(acme, "Malta"), system)
    panama = create_assertion(session, _attr(acme, "Panama"), system)
    create_assertion(session, _attr(beta, "Malta"), system)  # another subject: no conflict
    session.commit()

    [found] = find_conflicts(session)
    assert {found.assertion_a, found.assertion_b} == {malta.id, panama.id}
    assert (found.subject_entity_id, found.predicate) == (acme, "registered_in")
    assert find_conflicts(session, acme) == [found]
    assert find_conflicts(session, beta) == []

    change_status(session, panama.id, "disputed", analyst, "doubtful source")
    session.commit()
    assert find_conflicts(session) == []


def test_non_overlapping_validity_is_not_a_conflict(session: Session, system: Actor, acme):
    create_assertion(session, _attr(acme, "Malta", valid_to=date(2015, 1, 1)), system)
    create_assertion(session, _attr(acme, "Panama", valid_from=date(2015, 1, 1)), system)
    session.commit()

    assert find_conflicts(session) == []
