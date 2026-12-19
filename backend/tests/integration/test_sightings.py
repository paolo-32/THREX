"""Sightings against a real database (ingestion-contract.md section 12, ADR-016)."""

from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sqlhelpers import new_source
from threx.evidence.observations import record_observation
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.ingestion.models import Sighting
from threx.ingestion.runs import RunStats, finish_run, start_run
from threx.ingestion.sightings import record_sighting
from threx.persistence.db import get_session_factory

pytestmark = pytest.mark.db


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        yield db_session


@pytest.fixture
def system(session: Session) -> Actor:
    found = get_actor_by_name(session, "system")
    assert found is not None
    return found


@pytest.fixture
def source_id(session: Session) -> UUID:
    return new_source(session, "registry")


def _observe(session: Session, source_id: UUID, run_id: UUID, payload: dict, external_id="AIG-1"):
    return record_observation(
        session,
        source_id=source_id,
        external_id=external_id,
        payload=payload,
        ingestion_run_id=run_id,
    ).observation


def _count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Sighting))


def _refused(session: Session, run_id: UUID, observation_id: UUID, message: str) -> None:
    """The database refuses the sighting; the caller's savepoint keeps the session usable."""
    with pytest.raises(IntegrityError, match=message), session.begin_nested():
        record_sighting(session, run_id, observation_id)


def test_a_run_sights_the_observation_it_created(session: Session, system: Actor, source_id: UUID):
    run = start_run(session, source_id, system)
    observation = _observe(session, source_id, run.id, {"name": "Asterion"})

    sighting = record_sighting(session, run.id, observation.id)
    session.commit()
    session.expire_all()

    sighting = session.get(Sighting, sighting.id)
    assert (sighting.ingestion_run_id, sighting.observation_id) == (run.id, observation.id)
    assert sighting.seen_at is not None


def test_the_next_run_sights_an_unchanged_row_again(
    session: Session, system: Actor, source_id: UUID
):
    first = start_run(session, source_id, system)
    observation = _observe(session, source_id, first.id, {"name": "Asterion"})
    record_sighting(session, first.id, observation.id)
    finish_run(session, first.id, RunStats(rows=1, created=1))

    second = start_run(session, source_id, system)
    again = _observe(session, source_id, second.id, {"name": "Asterion"})  # unchanged
    record_sighting(session, second.id, again.id)

    assert again.id == observation.id
    runs = session.scalars(
        select(Sighting.ingestion_run_id).where(Sighting.observation_id == observation.id)
    ).all()
    assert sorted(runs) == sorted([first.id, second.id])


def test_a_run_sights_each_record_once(session: Session, system: Actor, source_id: UUID):
    run = start_run(session, source_id, system)
    observation = _observe(session, source_id, run.id, {"name": "Asterion"})
    record_sighting(session, run.id, observation.id)

    _refused(session, run.id, observation.id, "sights each record once")

    assert _count(session) == 1


def test_a_closed_run_cannot_add_sightings(session: Session, system: Actor, source_id: UUID):
    run = start_run(session, source_id, system)
    observation = _observe(session, source_id, run.id, {"name": "Asterion"})
    finish_run(session, run.id, RunStats(rows=1, created=1))

    _refused(session, run.id, observation.id, "while the run is running")

    assert _count(session) == 0


def test_only_the_latest_version_of_a_record_can_be_sighted(
    session: Session, system: Actor, source_id: UUID
):
    run = start_run(session, source_id, system)
    first = _observe(session, source_id, run.id, {"name": "Asterion"})
    second = _observe(session, source_id, run.id, {"name": "Asterion Group"})
    assert second.id != first.id

    _refused(session, run.id, first.id, "latest version")

    record_sighting(session, run.id, second.id)
    assert _count(session) == 1


def test_a_run_cannot_sight_another_sources_observation(
    session: Session, system: Actor, source_id: UUID
):
    other_source = new_source(session, "procurement")
    run = start_run(session, source_id, system)
    other_run = start_run(session, other_source, system)
    foreign = _observe(session, other_source, other_run.id, {"name": "PO-1"}, external_id="PO-1")

    _refused(session, run.id, foreign.id, "its own source")

    assert _count(session) == 0


def test_the_service_never_commits(session: Session, system: Actor, source_id: UUID):
    run = start_run(session, source_id, system)
    observation = _observe(session, source_id, run.id, {"name": "Asterion"})
    session.commit()

    record_sighting(session, run.id, observation.id)
    session.rollback()

    assert _count(session) == 0
