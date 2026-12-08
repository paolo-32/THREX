"""record_observation against a real database (ADR-014)."""

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, InvalidInput
from threx.evidence import observations
from threx.evidence.canonical import content_hash
from threx.evidence.models import Observation
from threx.evidence.observations import RecordedObservation, record_observation
from threx.persistence.db import get_session_factory

pytestmark = pytest.mark.db

A = {"id": "1", "name": "Acme"}
B = {"id": "1", "name": "Acme Ltd"}


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        yield db_session


def _new_run(session: Session, source_name: str) -> tuple[UUID, UUID]:
    """A source and a run, in SQL: `evidence` owns neither table."""
    source_id = session.execute(
        text(
            "INSERT INTO source (name, source_type, created_by)"
            " SELECT :name, 'csv', id FROM actor WHERE name = 'system' RETURNING id"
        ),
        {"name": source_name},
    ).scalar_one()
    run_id = session.execute(
        text(
            "INSERT INTO ingestion_run (source_id, started_by)"
            " SELECT :source, id FROM actor WHERE name = 'system' RETURNING id"
        ),
        {"source": source_id},
    ).scalar_one()
    session.commit()
    return source_id, run_id


@pytest.fixture
def run(session: Session) -> tuple[UUID, UUID]:
    return _new_run(session, "registry")


def _record(
    session: Session, run: tuple[UUID, UUID], payload: dict, external_id: str = "1", **extra
) -> RecordedObservation:
    source_id, run_id = run
    return record_observation(
        session,
        source_id=source_id,
        external_id=external_id,
        payload=payload,
        ingestion_run_id=run_id,
        **extra,
    )


def _count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Observation))


def test_a_new_record_is_version_1(session: Session, run):
    result = _record(session, run, A)
    session.commit()

    assert result.outcome == "created"
    assert result.observation.version == 1
    assert result.observation.supersedes_observation_id is None
    assert result.observation.ingested_at is not None


def test_identical_content_writes_nothing(session: Session, run):
    first = _record(session, run, A)
    again = _record(session, run, {"name": " Acme ", "id": "1"})

    assert again.outcome == "unchanged"
    assert again.observation.id == first.observation.id
    assert _count(session) == 1


def test_changed_content_supersedes_the_latest_version(session: Session, run):
    first = _record(session, run, A)
    second = _record(session, run, B)

    assert second.outcome == "versioned"
    assert second.observation.version == 2
    assert second.observation.supersedes_observation_id == first.observation.id


def test_returning_to_earlier_content_is_a_new_version(session: Session, run):
    results = [_record(session, run, payload) for payload in (A, B, A)]
    session.commit()

    assert [r.observation.version for r in results] == [1, 2, 3]
    assert results[2].outcome == "versioned"
    assert results[0].observation.content_hash == results[2].observation.content_hash


def test_records_are_separate_per_external_id_and_source(session: Session, run):
    other_source = _new_run(session, "orders")

    assert _record(session, run, A).outcome == "created"
    assert _record(session, run, A, external_id="2").outcome == "created"
    assert _record(session, other_source, A).outcome == "created"


def test_the_external_id_is_canonicalized(session: Session, run):
    _record(session, run, A)

    assert _record(session, run, A, external_id=" 1 ").outcome == "unchanged"


def test_the_hash_is_reproducible_from_the_stored_row(session: Session, run):
    payload = {
        "text": ' Café "x" \\ \n y ',
        "empty": "",
        "int": 10**20,
        "float": 1.0,
        "small": 1e-7,
        "large": 123456789.125,
        "flag": False,
    }
    _record(session, run, payload)
    session.commit()
    session.expire_all()

    stored = session.scalars(select(Observation)).one()
    assert stored.payload["empty"] is None
    assert content_hash(stored.payload) == stored.content_hash


@pytest.mark.parametrize("earlier", [[], [A]], ids=["version 1", "version 2"])
def test_losing_a_concurrent_insert_is_retried(
    session: Session, run, monkeypatch: pytest.MonkeyPatch, earlier: list
):
    for payload in earlier:
        _record(session, run, payload)
    session.commit()
    stale = observations._latest(session, run[0], "1")
    session.commit()

    # Another transaction stores B after we have read the latest version.
    with get_session_factory()() as other:
        _record(other, run, B)
        other.commit()
    real_latest = observations._latest
    reads = iter([lambda *_: stale])
    monkeypatch.setattr(observations, "_latest", lambda *a: next(reads, real_latest)(*a))

    result = _record(session, run, {"id": "1", "name": "Third"})
    session.commit()

    assert result.outcome == "versioned"
    assert result.observation.version == len(earlier) + 2


def test_retries_give_up(session: Session, run, monkeypatch: pytest.MonkeyPatch):
    _record(session, run, A)
    monkeypatch.setattr(observations, "_latest", lambda *_: None)

    with pytest.raises(Conflict):
        _record(session, run, B)
    assert _count(session) == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"external_id": "  "},
        {"extractor": "csv_connector/1"},
        {"source_event_time": datetime(2026, 1, 1)},
    ],
    ids=["empty id", "extractor without artifact", "naive time"],
)
def test_invalid_input_writes_nothing(session: Session, run, extra: dict):
    with pytest.raises(InvalidInput):
        _record(session, run, A, **extra)
    assert _count(session) == 0


def test_event_time_is_stored(session: Session, run):
    when = datetime(2026, 3, 1, tzinfo=UTC)

    assert _record(session, run, A, source_event_time=when).observation.source_event_time == when


def test_the_service_never_commits(session: Session, run):
    _record(session, run, A)
    session.rollback()

    assert _count(session) == 0
