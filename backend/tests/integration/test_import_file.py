"""Importing a CSV file against a real database (ingestion-contract.md sections 8 and 15)."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, InvalidInput
from threx.evidence.models import Observation
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.ingestion import importer
from threx.ingestion.importer import import_file
from threx.ingestion.models import IngestionRun, Sighting
from threx.ingestion.runs import close_stale_runs
from threx.persistence.db import get_session_factory
from threx.sources.models import Artifact, Source
from threx.sources.service import register_source
from threx.sources.storage import LocalFileStorage

pytestmark = pytest.mark.db

MAPPING = {
    "version": 1,
    "format": "csv",
    "id_column": "reg_id",
    "event_time_column": None,
    "snapshot": "full",
}
V1 = (
    "reg_id,name,home_port\n"
    "AIG-1,Asterion,\n"
    "NGA-2,Northgate,Port Helix\n"
    "SGA-3,Southgate,Port Amber\n"
)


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


def _source(
    session: Session, system: Actor, name="registry", mapping=MAPPING, source_type="csv"
) -> Source:
    configuration = {} if mapping is None else {"mapping": mapping}
    source = register_source(session, name, source_type, system, configuration)
    session.commit()
    return source


@pytest.fixture
def source(session: Session, system: Actor) -> Source:
    return _source(session, system)


def _import(session, storage, source, system, content: str | bytes, filename="registry.csv"):
    data = content.encode("utf-8") if isinstance(content, str) else content
    return import_file(session, storage, source, filename, "text/csv", data, system)


def _observations(session: Session, source: Source) -> list[Observation]:
    query = (
        select(Observation)
        .where(Observation.source_id == source.id)
        .order_by(Observation.external_id, Observation.version)
    )
    return list(session.scalars(query))


def _sighted(session: Session, run: IngestionRun) -> list[UUID]:
    query = select(Sighting.observation_id).where(Sighting.ingestion_run_id == run.id)
    return list(session.scalars(query))


def _count(session: Session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def _failures(run: IngestionRun) -> list[tuple]:
    return [(f["row"], f["external_id"], f["code"]) for f in run.stats["failures"]]


def _state(session: Session, source: Source) -> set[tuple]:
    return {(o.external_id, o.version, o.content_hash) for o in _observations(session, source)}


# --- a clean import ------------------------------------------------------------


def test_a_first_import_creates_observations_and_sightings(
    session: Session, storage, source: Source, system: Actor
):
    run = _import(session, storage, source, system, V1)

    assert run.status == "succeeded" and run.finished_at is not None
    assert (run.stats["rows"], run.stats["created"], run.stats["failed"]) == (3, 3, 0)
    artifact = session.scalars(select(Artifact)).one()
    assert artifact.extraction_status == "done"
    observations = _observations(session, source)
    assert [(o.external_id, o.version) for o in observations] == [
        ("AIG-1", 1),
        ("NGA-2", 1),
        ("SGA-3", 1),
    ]
    first = observations[0]
    assert first.payload == {"reg_id": "AIG-1", "name": "Asterion", "home_port": None}
    assert (first.artifact_id, first.extractor) == (artifact.id, "csv_connector/1")
    assert first.ingestion_run_id == run.id
    assert sorted(_sighted(session, run)) == sorted(o.id for o in observations)


def test_the_event_time_and_the_mapping_version_are_stored(
    session: Session, storage, system: Actor
):
    mapping = {
        **MAPPING,
        "version": 2,
        "id_column": "po_id",
        "event_time_column": "po_date",
    }
    source = _source(session, system, "procurement", mapping)

    _import(session, storage, source, system, "po_id,po_date\nPO-1,2026-01-05\nPO-2,\n")

    first, second = _observations(session, source)
    assert first.source_event_time == datetime(2026, 1, 5, tzinfo=UTC)
    assert second.source_event_time is None
    assert first.extractor == "csv_connector/2"


def test_a_header_only_file_succeeds_with_no_rows(
    session: Session, storage, source: Source, system: Actor
):
    run = _import(session, storage, source, system, "reg_id,name\n")
    assert (run.status, run.stats["rows"], run.stats["failed"]) == ("succeeded", 0, 0)
    assert _count(session, Observation) == 0


# --- re-importing and versions -------------------------------------------------


def test_importing_the_same_file_again_writes_sightings_and_no_observations(
    session: Session, storage, source: Source, system: Actor
):
    first = _import(session, storage, source, system, V1)
    observations = {o.id for o in _observations(session, source)}

    second = _import(session, storage, source, system, V1, filename="again.csv")

    assert second.id != first.id and second.status == "succeeded"
    stats = second.stats
    assert (stats["created"], stats["versioned"], stats["unchanged"]) == (0, 0, 3)
    assert _count(session, Artifact) == 1  # the same bytes reuse the artifact
    assert {o.id for o in _observations(session, source)} == observations
    assert sorted(_sighted(session, second)) == sorted(observations)
    assert _count(session, Sighting) == 6


def test_a_changed_cell_makes_a_new_version_of_that_row_only(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, V1)

    run = _import(session, storage, source, system, V1.replace("Northgate", "Northgate Ltd"))

    stats = run.stats
    assert (stats["versioned"], stats["unchanged"], stats["created"]) == (1, 2, 0)
    versions = [o for o in _observations(session, source) if o.external_id == "NGA-2"]
    assert [o.version for o in versions] == [1, 2]
    assert versions[1].supersedes_observation_id == versions[0].id
    sighted = _sighted(session, run)
    assert versions[1].id in sighted and versions[0].id not in sighted


def test_a_record_that_returns_to_earlier_content_is_a_new_version(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, V1)
    _import(session, storage, source, system, V1.replace("Asterion", "Asterion Group"))
    run = _import(session, storage, source, system, V1)

    assert run.stats["versioned"] == 1
    versions = [o for o in _observations(session, source) if o.external_id == "AIG-1"]
    assert [o.version for o in versions] == [1, 2, 3]
    assert versions[0].content_hash == versions[2].content_hash != versions[1].content_hash


def test_column_order_whitespace_and_empty_cells_do_not_make_versions(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, V1)
    reshuffled = (
        "home_port,reg_id,name\n"
        ",AIG-1, Asterion \n"
        "Port Helix,NGA-2,Northgate\n"
        " Port Amber ,SGA-3,Southgate\n"
    )

    run = _import(session, storage, source, system, reshuffled, filename="other.csv")

    assert (run.stats["unchanged"], run.stats["versioned"]) == (3, 0)
    assert _count(session, Artifact) == 2  # different bytes, so another artifact
    assert _count(session, Observation) == 3


def test_an_added_column_makes_new_versions(
    session: Session, storage, source: Source, system: Actor
):
    _import(session, storage, source, system, V1)
    wider = "reg_id,name,home_port,country\nAIG-1,Asterion,,\nNGA-2,Northgate,Port Helix,\n"

    run = _import(session, storage, source, system, wider, filename="wider.csv")

    assert (run.stats["versioned"], run.stats["unchanged"]) == (2, 0)


# --- rows that fail ------------------------------------------------------------


def test_a_bad_row_makes_a_partial_run_and_the_other_rows_are_imported(
    session: Session, storage, source: Source, system: Actor
):
    data = "reg_id,name,home_port\nAIG-1,Asterion,\nNGA-2\nSGA-3,Southgate,Port Amber\n,Nobody,\n"

    run = _import(session, storage, source, system, data)

    assert run.status == "partial"
    assert _failures(run) == [
        (2, None, "wrong_cell_count"),
        (4, None, "empty_external_id"),
    ]
    assert (run.stats["rows"], run.stats["created"], run.stats["failed"]) == (4, 2, 2)
    assert [o.external_id for o in _observations(session, source)] == ["AIG-1", "SGA-3"]
    assert len(_sighted(session, run)) == 2  # a failed row gets no sighting


def test_a_file_where_every_row_fails_is_a_failed_run(
    session: Session, storage, source: Source, system: Actor
):
    run = _import(session, storage, source, system, "reg_id,name\nA1\nB2\n")

    assert (run.status, run.stats["failed"], run.stats["created"]) == ("failed", 2, 0)
    assert session.scalars(select(Artifact)).one().extraction_status == "done"


@pytest.mark.parametrize(
    "data",
    [
        b"reg_id,reg_id\nA,A\n",
        b"code,name\nA,B\n",
        b"reg_id,name\nA1,Caf\xe9\n",
        b'reg_id,name\nA1,"Acme\n',
        b"",
    ],
)
def test_a_file_that_cannot_be_read_fails_the_run_and_writes_no_observation(
    session: Session, storage, source: Source, system: Actor, data: bytes
):
    run = _import(session, storage, source, system, data)

    assert run.status == "failed" and run.finished_at is not None
    assert run.stats["note"] and run.stats["rows"] == 0
    artifact = session.scalars(select(Artifact)).one()  # the file is kept
    assert artifact.extraction_status == "failed"
    assert (_count(session, Observation), _count(session, Sighting)) == (0, 0)


def test_a_file_that_failed_can_be_imported_again_once_it_is_fixed(
    session: Session, storage, system: Actor
):
    source = _source(session, system, "registry", {**MAPPING, "id_column": "code"})
    _import(session, storage, source, system, V1)
    artifact = session.scalars(select(Artifact)).one()
    assert artifact.extraction_status == "failed"

    source.configuration = {"mapping": MAPPING}
    session.commit()
    run = _import(session, storage, source, system, V1)

    assert run.status == "succeeded"
    session.refresh(artifact)
    assert artifact.extraction_status == "done"


@pytest.mark.parametrize(
    ("mapping", "source_type"),
    [
        (MAPPING, "api"),
        (None, "csv"),
        ({**MAPPING, "format": "json"}, "csv"),
        ({**MAPPING, "version": 0}, "csv"),
        ({**MAPPING, "version": "1"}, "csv"),
        ({**MAPPING, "version": True}, "csv"),
        ({k: v for k, v in MAPPING.items() if k != "id_column"}, "csv"),
        ({**MAPPING, "id_column": " "}, "csv"),
        ({**MAPPING, "event_time_column": 5}, "csv"),
    ],
)
def test_a_source_without_a_usable_csv_mapping_is_refused_and_nothing_is_written(
    session: Session, storage, system: Actor, mapping, source_type
):
    source = _source(session, system, "odd", mapping, source_type)

    with pytest.raises(InvalidInput):
        _import(session, storage, source, system, V1)

    assert (_count(session, Artifact), _count(session, IngestionRun)) == (0, 0)


# --- a unit of work is one record ----------------------------------------------


def test_a_guard_failure_rolls_back_that_record_and_is_reported_as_integrity(
    session: Session, storage, source: Source, system: Actor, monkeypatch
):
    real, calls = importer.record_sighting, []

    def sights_twice(session, run_id, observation_id):
        calls.append(observation_id)
        real(session, run_id, observation_id)
        if len(calls) == 2:
            real(session, run_id, observation_id)  # the database refuses the second one

    monkeypatch.setattr(importer, "record_sighting", sights_twice)

    run = _import(session, storage, source, system, V1)

    assert run.status == "partial"
    assert _failures(run) == [(2, "NGA-2", "integrity")]
    assert run.stats["failures"][0]["message"] == "THREX: a run sights each record once"
    # Nothing of the failed record is left: no observation, no sighting.
    assert [o.external_id for o in _observations(session, source)] == ["AIG-1", "SGA-3"]
    assert len(_sighted(session, run)) == 2


@pytest.mark.parametrize(
    "error",
    [
        Conflict("the record kept changing while it was being stored"),
        InvalidInput("bad value"),
    ],
)
def test_an_error_outside_the_database_is_reported_as_write_failed(
    session: Session, storage, source: Source, system: Actor, monkeypatch, error
):
    real = importer.record_observation

    def refuses_one(session, **kwargs):
        if kwargs["external_id"] == "NGA-2":
            raise error
        return real(session, **kwargs)

    monkeypatch.setattr(importer, "record_observation", refuses_one)

    run = _import(session, storage, source, system, V1)

    assert run.status == "partial"
    assert _failures(run) == [(2, "NGA-2", "write_failed")]
    assert run.stats["failures"][0]["message"] == str(error)
    assert [o.external_id for o in _observations(session, source)] == ["AIG-1", "SGA-3"]


def test_a_write_error_after_the_observation_is_stored_leaves_nothing_of_that_record(
    session: Session, storage, source: Source, system: Actor, monkeypatch
):
    real = importer.record_sighting

    def refuses_one(session, run_id, observation_id):
        obs = session.get(Observation, observation_id)
        if obs.external_id == "NGA-2":
            raise Conflict("the record kept changing while it was being stored")
        real(session, run_id, observation_id)

    monkeypatch.setattr(importer, "record_sighting", refuses_one)

    run = _import(session, storage, source, system, V1)

    assert run.status == "partial"
    assert _failures(run) == [(2, "NGA-2", "write_failed")]
    assert [o.external_id for o in _observations(session, source)] == ["AIG-1", "SGA-3"]
    assert _count(session, Sighting) == 2


# --- crash and retry -----------------------------------------------------------


def test_after_a_crash_importing_again_reaches_the_state_of_one_clean_import(
    session: Session, storage, source: Source, system: Actor, monkeypatch
):
    real, calls = importer.record_sighting, []

    def crashes_on_the_third(session, run_id, observation_id):
        calls.append(observation_id)
        if len(calls) == 3:
            raise RuntimeError("simulated crash")
        real(session, run_id, observation_id)

    monkeypatch.setattr(importer, "record_sighting", crashes_on_the_third)
    with pytest.raises(RuntimeError):
        _import(session, storage, source, system, V1)
    session.rollback()
    monkeypatch.undo()

    # The run is left running, with the two records already committed.
    with get_session_factory()() as other:
        crashed = other.scalars(select(IngestionRun)).one()
        assert (crashed.status, crashed.finished_at) == ("running", None)
        assert _count(other, Observation) == 2

    retry = _import(session, storage, source, system, V1)
    assert retry.status == "succeeded"
    assert (retry.stats["created"], retry.stats["unchanged"]) == (1, 2)

    clean = _source(session, system, "clean")
    _import(session, storage, clean, system, V1)
    assert _state(session, source) == _state(session, clean)

    # The crashed run is closed by the explicit operation, and only that one.
    session.execute(
        text("UPDATE ingestion_run SET started_at = now() - interval '2 hours' WHERE id = :i"),
        {"i": crashed.id},
    )
    assert close_stale_runs(session) == [crashed.id]
    session.commit()
    session.expire_all()
    assert session.get(IngestionRun, crashed.id).status == "failed"
    assert session.get(IngestionRun, retry.id).status == "succeeded"
