"""Evidence, the predicate registry, assertion links and unsubstantiated detection."""

import hashlib
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from sqlhelpers import new_attribute_assertion, new_company, new_source_and_run, seed_vocabulary
from threx.core.errors import Conflict, Forbidden, InvalidInput, NotFound
from threx.evidence import evidence as evidence_module
from threx.evidence import links as links_module
from threx.evidence.evidence import read_evidence, record_evidence
from threx.evidence.links import link_evidence, unsubstantiated_assertions, withdraw_link
from threx.evidence.models import AssertionEvidence, Evidence
from threx.evidence.observations import record_observation
from threx.evidence.predicates import get_predicate, list_predicates
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.persistence.db import get_session_factory

pytestmark = pytest.mark.db

EXCERPT = "id=1, name=Acme"
RECORD = {"type": "record"}


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        seed_vocabulary(db_session)
        db_session.commit()
        yield db_session


@pytest.fixture
def actor(session: Session) -> Actor:
    found = get_actor_by_name(session, "system")
    assert found is not None
    return found


@pytest.fixture
def observation_id(session: Session) -> UUID:
    source_id, run_id = new_source_and_run(session, "registry")
    result = record_observation(
        session,
        source_id=source_id,
        external_id="1",
        payload={"id": "1", "name": "Acme"},
        ingestion_run_id=run_id,
    )
    session.commit()
    return result.observation.id


@pytest.fixture
def assertion_id(session: Session) -> UUID:
    company = new_company(session, "Acme")
    created = new_attribute_assertion(session, company, "registered_in", "Malta")
    session.commit()
    return created


@pytest.fixture
def evidence(session: Session, actor: Actor, observation_id: UUID) -> Evidence:
    created = record_evidence(
        session, observation_id=observation_id, locator=RECORD, excerpt=EXCERPT, actor=actor
    )
    session.commit()
    return created


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


# --- record_evidence ---------------------------------------------------------


def test_record_evidence_stores_the_excerpt_hash_and_actor(
    session: Session, actor: Actor, observation_id: UUID
):
    locator = {"type": "csv_row", "row": 3, "column": "name"}
    created = record_evidence(
        session, observation_id=observation_id, locator=locator, excerpt=EXCERPT, actor=actor
    )
    session.commit()
    session.expire_all()

    stored = session.get(Evidence, created.id)
    assert stored.locator == locator
    assert stored.excerpt == EXCERPT
    assert stored.content_hash == hashlib.sha256(EXCERPT.encode()).hexdigest()
    assert stored.created_by == actor.id
    assert stored.created_at is not None


def test_the_same_location_returns_the_same_row(
    session: Session, actor: Actor, observation_id: UUID
):
    first = record_evidence(
        session,
        observation_id=observation_id,
        locator={"type": "csv_row", "row": 3, "column": "name"},
        excerpt=EXCERPT,
        actor=actor,
    )
    again = record_evidence(
        session,
        observation_id=observation_id,
        locator={"column": "name", "row": 3, "type": "csv_row"},  # other key order
        excerpt=EXCERPT,
        actor=actor,
    )

    assert again.id == first.id
    assert _count(session, Evidence) == 1


def test_the_same_location_with_another_excerpt_is_a_conflict(
    session: Session, actor: Actor, evidence: Evidence
):
    with pytest.raises(Conflict):
        record_evidence(
            session,
            observation_id=evidence.observation_id,
            locator=RECORD,
            excerpt="something else",
            actor=actor,
        )


def test_other_locations_and_other_observations_get_their_own_rows(
    session: Session, actor: Actor, evidence: Evidence
):
    source_id, run_id = new_source_and_run(session, "orders")
    other = record_observation(
        session,
        source_id=source_id,
        external_id="1",
        payload={"id": "1"},
        ingestion_run_id=run_id,
    ).observation.id
    cell = {"type": "csv_row", "row": 1}

    rows = {
        evidence.id,
        record_evidence(
            session, observation_id=evidence.observation_id, locator=cell, excerpt="x", actor=actor
        ).id,
        record_evidence(
            session, observation_id=other, locator=RECORD, excerpt=EXCERPT, actor=actor
        ).id,
    }

    assert len(rows) == 3


@pytest.mark.parametrize(
    ("locator", "excerpt"),
    [
        ({"type": "csv_row", "row": 0}, EXCERPT),
        ({"type": "nope"}, EXCERPT),
        (RECORD, ""),
        (RECORD, "   "),
        (RECORD, "bad\x00text"),
    ],
    ids=["bad row", "bad type", "empty excerpt", "blank excerpt", "NUL"],
)
def test_invalid_input_writes_nothing(
    session: Session, actor: Actor, observation_id: UUID, locator: dict, excerpt: str
):
    with pytest.raises(InvalidInput):
        record_evidence(
            session, observation_id=observation_id, locator=locator, excerpt=excerpt, actor=actor
        )
    assert _count(session, Evidence) == 0


def test_an_unknown_observation_is_not_found_and_the_transaction_survives(
    session: Session, actor: Actor, observation_id: UUID
):
    with pytest.raises(NotFound):
        record_evidence(
            session, observation_id=uuid4(), locator=RECORD, excerpt=EXCERPT, actor=actor
        )

    record_evidence(
        session, observation_id=observation_id, locator=RECORD, excerpt=EXCERPT, actor=actor
    )
    session.commit()
    assert _count(session, Evidence) == 1


def test_losing_a_concurrent_insert_returns_the_winner(
    session: Session, actor: Actor, evidence: Evidence, monkeypatch: pytest.MonkeyPatch
):
    real_find = evidence_module._find
    first_lookup_misses = iter([lambda *_: None])
    monkeypatch.setattr(
        evidence_module, "_find", lambda *a: next(first_lookup_misses, real_find)(*a)
    )

    with get_session_factory()() as other:
        again = record_evidence(
            other,
            observation_id=evidence.observation_id,
            locator=RECORD,
            excerpt=EXCERPT,
            actor=actor,
        )
        other.commit()

    assert again.id == evidence.id
    assert _count(session, Evidence) == 1


def test_evidence_is_not_committed_by_the_service(
    session: Session, actor: Actor, observation_id: UUID
):
    record_evidence(
        session, observation_id=observation_id, locator=RECORD, excerpt=EXCERPT, actor=actor
    )
    session.rollback()

    assert _count(session, Evidence) == 0


# --- read_evidence -----------------------------------------------------------


def test_read_evidence_returns_the_row_for_a_viewer(session: Session, evidence: Evidence):
    viewer = Actor(id=uuid4(), name="vic", kind="user", role="viewer")

    assert read_evidence(session, evidence.id, viewer).id == evidence.id


def test_read_evidence_goes_through_the_permission_function(
    session: Session, evidence: Evidence, actor: Actor, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(evidence_module, "can_read_evidence", lambda *_: False)

    with pytest.raises(Forbidden):
        read_evidence(session, evidence.id, actor)


def test_read_evidence_of_an_unknown_id_is_not_found(session: Session, actor: Actor):
    with pytest.raises(NotFound):
        read_evidence(session, uuid4(), actor)


# --- predicates --------------------------------------------------------------


def test_get_predicate_reads_attributes_and_relationships(session: Session):
    name = get_predicate(session, "name")
    owns = get_predicate(session, "owns")
    number = get_predicate(session, "registration_number")

    assert (name.kind, name.subject_types, name.value_type) == ("attribute", ["*"], "string")
    assert name.object_types is None
    assert (owns.kind, owns.object_types, owns.value_type) == ("relationship", ["company"], None)
    assert owns.cardinality == "multi"
    assert number.is_identifier is True


def test_get_predicate_of_an_unknown_name_is_none(session: Session):
    assert get_predicate(session, "no_such_predicate") is None


def test_list_predicates_is_sorted_by_name(session: Session):
    names = [p.name for p in list_predicates(session)]

    assert names == sorted(names)
    assert {"name", "owns", "located_in", "registered_in", "registration_number"} <= set(names)


# --- link_evidence -----------------------------------------------------------


def test_link_evidence_records_stance_note_and_actor(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    link = link_evidence(
        session,
        assertion_id=assertion_id,
        evidence_id=evidence.id,
        stance="supports",
        actor=actor,
        note="registry cell",
    )
    session.commit()

    assert (link.stance, link.note, link.linked_by) == ("supports", "registry cell", actor.id)
    assert link.linked_at is not None
    assert link.withdrawn_at is None


def test_linking_the_same_pair_and_stance_again_returns_the_active_link(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    args = {"assertion_id": assertion_id, "evidence_id": evidence.id, "actor": actor}
    first = link_evidence(session, stance="supports", **args)
    again = link_evidence(session, stance="supports", **args)

    assert again.id == first.id
    assert _count(session, AssertionEvidence) == 1


def test_the_other_stance_is_a_conflict_until_the_link_is_withdrawn(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    args = {"assertion_id": assertion_id, "evidence_id": evidence.id, "actor": actor}
    first = link_evidence(session, stance="supports", **args)

    with pytest.raises(Conflict):
        link_evidence(session, stance="contradicts", **args)

    withdraw_link(session, first.id, actor, "mislabelled")
    corrected = link_evidence(session, stance="contradicts", **args)
    session.commit()

    assert corrected.id != first.id
    assert corrected.stance == "contradicts"
    assert _count(session, AssertionEvidence) == 2  # the old link is kept


def test_an_invalid_stance_is_rejected(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    with pytest.raises(InvalidInput):
        link_evidence(
            session, assertion_id=assertion_id, evidence_id=evidence.id, stance="maybe", actor=actor
        )


@pytest.mark.parametrize("missing", ["assertion", "evidence"])
def test_an_unknown_assertion_or_evidence_is_not_found(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID, missing: str
):
    ids = {
        "assertion_id": uuid4() if missing == "assertion" else assertion_id,
        "evidence_id": uuid4() if missing == "evidence" else evidence.id,
    }
    with pytest.raises(NotFound):
        link_evidence(session, stance="supports", actor=actor, **ids)

    link_evidence(
        session, assertion_id=assertion_id, evidence_id=evidence.id, stance="supports", actor=actor
    )
    session.commit()  # the transaction is still usable
    assert _count(session, AssertionEvidence) == 1


def test_losing_a_concurrent_link_insert_returns_the_winner(
    session: Session,
    actor: Actor,
    evidence: Evidence,
    assertion_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
):
    args = {"assertion_id": assertion_id, "evidence_id": evidence.id, "actor": actor}
    first = link_evidence(session, stance="supports", **args)
    session.commit()

    real_find = links_module._find_active
    first_lookup_misses = iter([lambda *_: None])
    monkeypatch.setattr(
        links_module, "_find_active", lambda *a: next(first_lookup_misses, real_find)(*a)
    )

    with get_session_factory()() as other:
        again = link_evidence(other, stance="supports", **args)
        other.commit()

    assert again.id == first.id


# --- withdraw_link -----------------------------------------------------------


def test_withdraw_link_records_who_when_and_why(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    link = link_evidence(
        session, assertion_id=assertion_id, evidence_id=evidence.id, stance="supports", actor=actor
    )
    withdrawn = withdraw_link(session, link.id, actor, "wrong cell")
    session.commit()
    session.expire_all()

    stored = session.get(AssertionEvidence, link.id)
    assert withdrawn.id == link.id
    assert stored.withdrawn_at is not None
    assert (stored.withdrawn_by, stored.withdrawn_reason) == (actor.id, "wrong cell")


def test_a_link_can_be_withdrawn_only_once(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    link = link_evidence(
        session, assertion_id=assertion_id, evidence_id=evidence.id, stance="supports", actor=actor
    )
    withdraw_link(session, link.id, actor, "first")

    with pytest.raises(Conflict):
        withdraw_link(session, link.id, actor, "second")


def test_withdrawal_needs_a_reason_and_a_known_link(session: Session, actor: Actor):
    with pytest.raises(InvalidInput):
        withdraw_link(session, uuid4(), actor, "  ")
    with pytest.raises(NotFound):
        withdraw_link(session, uuid4(), actor, "reason")


def test_links_are_not_committed_by_the_service(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    link_evidence(
        session, assertion_id=assertion_id, evidence_id=evidence.id, stance="supports", actor=actor
    )
    session.rollback()

    assert _count(session, AssertionEvidence) == 0


# --- unsubstantiated ---------------------------------------------------------


def test_an_assertion_without_links_is_unsubstantiated(session: Session, assertion_id: UUID):
    assert assertion_id in unsubstantiated_assertions(session)
    assert unsubstantiated_assertions(session, [assertion_id]) == {assertion_id}


def test_an_active_supports_link_substantiates_an_assertion(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    link_evidence(
        session, assertion_id=assertion_id, evidence_id=evidence.id, stance="supports", actor=actor
    )

    assert assertion_id not in unsubstantiated_assertions(session)


def test_contradicting_evidence_does_not_substantiate(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    link_evidence(
        session,
        assertion_id=assertion_id,
        evidence_id=evidence.id,
        stance="contradicts",
        actor=actor,
    )

    assert assertion_id in unsubstantiated_assertions(session)


def test_withdrawing_the_only_supporting_link_makes_it_unsubstantiated_again(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    link = link_evidence(
        session, assertion_id=assertion_id, evidence_id=evidence.id, stance="supports", actor=actor
    )
    withdraw_link(session, link.id, actor, "mistake")

    assert assertion_id in unsubstantiated_assertions(session)


def test_one_remaining_supporting_link_is_enough(
    session: Session, actor: Actor, evidence: Evidence, assertion_id: UUID
):
    second = record_evidence(
        session,
        observation_id=evidence.observation_id,
        locator={"type": "csv_row", "row": 1},
        excerpt="x",
        actor=actor,
    )
    first_link = link_evidence(
        session, assertion_id=assertion_id, evidence_id=evidence.id, stance="supports", actor=actor
    )
    link_evidence(
        session, assertion_id=assertion_id, evidence_id=second.id, stance="supports", actor=actor
    )
    withdraw_link(session, first_link.id, actor, "mistake")

    assert assertion_id not in unsubstantiated_assertions(session)


def test_the_filter_limits_the_check_to_the_given_assertions(session: Session, assertion_id: UUID):
    other = new_attribute_assertion(
        session, new_company(session, "Beta"), "registered_in", "Panama"
    )

    assert unsubstantiated_assertions(session, [other]) == {other}
    assert unsubstantiated_assertions(session, []) == set()
    assert {assertion_id, other} <= unsubstantiated_assertions(session)
