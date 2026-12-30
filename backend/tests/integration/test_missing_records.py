"""The missing-records report against a real database (ingestion-contract.md sections 12, 15)."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import func, select, table
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from threx.evidence.models import Observation
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.ingestion.importer import import_file
from threx.ingestion.missing import MissingRecord, missing_records
from threx.ingestion.models import IngestionRun, Sighting
from threx.persistence.db import get_session_factory
from threx.sources.models import Source
from threx.sources.service import register_source
from threx.sources.storage import LocalFileStorage

pytestmark = pytest.mark.db

HEADER = "reg_id,name\n"
ALL = HEADER + "AIG-1,Asterion\nNGA-2,Northgate\nSGA-3,Southgate\n"
WITHOUT_NGA = HEADER + "AIG-1,Asterion\nSGA-3,Southgate\n"
WITHOUT_AIG_AND_NGA = HEADER + "SGA-3,Southgate\n"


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
def storage(tmp_path: Path) -> LocalFileStorage:
    return LocalFileStorage(tmp_path)


def _source(session: Session, system: Actor, name="registry", snapshot="full") -> Source:
    mapping = {
        "version": 1,
        "format": "csv",
        "id_column": "reg_id",
        "event_time_column": None,
        "snapshot": snapshot,
    }
    source = register_source(session, name, "csv", system, {"mapping": mapping})
    session.commit()
    return source


@pytest.fixture
def source(session: Session, system: Actor) -> Source:
    return _source(session, system)


def _import(session, storage, source, system, content: str) -> IngestionRun:
    data = content.encode("utf-8")
    return import_file(session, storage, source, "registry.csv", "text/csv", data, system)


def _ids(session: Session, source: Source) -> list[str]:
    return [m.external_id for m in missing_records(session, source)]


def _counts(session: Session) -> tuple[int, ...]:
    tables = ("observation", "sighting", "ingestion_run", "assertion", "entity")
    return tuple(session.scalar(select(func.count()).select_from(table(t))) for t in tables)


def test_a_record_dropped_from_a_later_full_file_is_listed(
    session: Session, storage, source: Source, system: Actor
):
    first = _import(session, storage, source, system, ALL)
    assert missing_records(session, source) == []

    _import(session, storage, source, system, WITHOUT_NGA)

    missing = missing_records(session, source)
    assert [m.external_id for m in missing] == ["NGA-2"]
    assert isinstance(missing[0], MissingRecord)
    assert missing[0].last_seen_run_id == first.id
    sighting = session.scalars(
        select(Sighting).where(Sighting.observation_id == missing[0].latest_observation_id)
    ).one()
    assert (sighting.ingestion_run_id, sighting.seen_at) == (first.id, missing[0].last_seen_at)


def test_the_same_drop_in_a_delta_source_lists_nothing(session: Session, storage, system: Actor):
    delta = _source(session, system, "purchase-orders", snapshot="delta")
    _import(session, storage, delta, system, ALL)
    _import(session, storage, delta, system, WITHOUT_NGA)

    assert missing_records(session, delta) == []


def test_a_source_with_no_successful_run_has_no_report(
    session: Session, storage, source: Source, system: Actor
):
    assert missing_records(session, source) == []

    failed = _import(session, storage, source, system, "name\nAsterion\n")
    assert failed.status == "failed"
    assert missing_records(session, source) == []


def test_a_partial_run_is_never_the_reference(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, ALL)
    partial = _import(session, storage, source, system, HEADER + "SGA-3,Southgate\nNGA-2\n")
    assert partial.status == "partial"

    # AIG-1 is absent from the partial run, but the reference is still the first run.
    assert _ids(session, source) == []

    _import(session, storage, source, system, WITHOUT_NGA)
    assert _ids(session, source) == ["NGA-2"]


def test_a_failed_run_is_never_the_reference(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, ALL)
    failed = _import(session, storage, source, system, "name\nAsterion\n")
    assert failed.status == "failed"

    assert _ids(session, source) == []


def test_the_reference_is_the_latest_successful_run_not_the_latest_run(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, ALL)
    _import(session, storage, source, system, WITHOUT_NGA)
    _import(session, storage, source, system, HEADER + "AIG-1\n")  # partial: wrong cell count

    assert _ids(session, source) == ["NGA-2"]


def test_a_record_stays_listed_until_a_later_file_has_it_again(
    session: Session, storage, source: Source, system: Actor
):
    first = _import(session, storage, source, system, ALL)
    second = _import(session, storage, source, system, WITHOUT_NGA)
    _import(session, storage, source, system, WITHOUT_AIG_AND_NGA)

    missing = missing_records(session, source)
    assert [(m.external_id, m.last_seen_run_id) for m in missing] == [
        ("AIG-1", second.id),
        ("NGA-2", first.id),
    ]

    _import(session, storage, source, system, ALL)
    assert missing_records(session, source) == []


def test_a_changed_record_that_is_dropped_points_at_its_latest_version(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, ALL)
    _import(session, storage, source, system, ALL.replace("Northgate", "North Gate"))
    _import(session, storage, source, system, WITHOUT_NGA)

    [missing] = missing_records(session, source)
    assert missing.external_id == "NGA-2"
    latest = session.get(Observation, missing.latest_observation_id)
    assert (latest.version, latest.payload["name"]) == (2, "North Gate")


def test_each_source_is_reported_on_its_own(
    session: Session, storage, source: Source, system: Actor
):
    other = _source(session, system, "other")
    _import(session, storage, source, system, ALL)
    _import(session, storage, other, system, ALL)
    _import(session, storage, source, system, WITHOUT_NGA)
    _import(session, storage, other, system, ALL)

    assert _ids(session, source) == ["NGA-2"]
    assert _ids(session, other) == []


def test_the_report_changes_nothing(session: Session, storage, source: Source, system: Actor):
    _import(session, storage, source, system, ALL)
    _import(session, storage, source, system, WITHOUT_NGA)
    before = _counts(session)
    statuses = list(session.execute(select(table("assertion"))).all())

    assert _ids(session, source) == ["NGA-2"]
    assert _ids(session, source) == ["NGA-2"]
    session.commit()

    assert _counts(session) == before
    assert list(session.execute(select(table("assertion"))).all()) == statuses
