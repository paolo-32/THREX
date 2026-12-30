"""Importing one CSV file: artifact, run, records and sightings.

Implements ingestion-contract.md sections 2, 3, 5 and 10 to 12 (ADR-016, ADR-019).

Unlike the other services, this one commits, because a run is made of many units of work
(section 11). It commits when the artifact and the run exist, once the file has been parsed,
after every record, and when the run is closed. So a crash leaves the run `running` with the
records written so far in place, and importing the same file again is the retry. An
exception that is not a database or domain error is a crash: it is not caught, and the
caller rolls the session back.
"""

from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from threx.core.errors import DomainError, InvalidInput
from threx.evidence.observations import record_observation
from threx.identity.models import Actor
from threx.ingestion.csv_reader import CsvFileError, CsvRecord, RowFailure, parse_csv
from threx.ingestion.models import IngestionRun
from threx.ingestion.runs import RunStats, finish_run, start_run
from threx.ingestion.sightings import record_sighting
from threx.sources.models import Source
from threx.sources.service import set_extraction_status, store_artifact
from threx.sources.storage import ArtifactStorage

CONNECTOR: Final = "csv_connector"
_MESSAGE_LIMIT: Final = 300


@dataclass(frozen=True, slots=True)
class CsvMapping:
    """The part of the source's mapping that reading a CSV file needs (section 6)."""

    version: int
    id_column: str
    event_time_column: str | None


@dataclass(frozen=True, slots=True)
class _Target:
    """Where the records of this file go."""

    source_id: UUID
    run_id: UUID
    artifact_id: UUID
    extractor: str


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _csv_mapping(source: Source) -> CsvMapping:
    """The mapping of a CSV source. Anything else is a configuration error: nothing is written."""
    if source.source_type != "csv":
        raise InvalidInput(f"unsupported source type: {source.source_type!r}")
    mapping = source.configuration.get("mapping")
    if not isinstance(mapping, dict):
        raise InvalidInput("the source has no mapping")
    if mapping.get("format") != "csv":
        raise InvalidInput("the mapping format is not csv")
    version = mapping.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise InvalidInput("the mapping needs an integer version of 1 or more")
    if not _text(mapping.get("id_column")):
        raise InvalidInput("the mapping needs an id_column")
    event_time_column = mapping.get("event_time_column")
    if event_time_column is not None and not _text(event_time_column):
        raise InvalidInput("event_time_column must be a column name or null")
    return CsvMapping(version, mapping["id_column"], event_time_column)


def _guard_message(exc: IntegrityError) -> str:
    """The database's own message (`THREX: ...`) without the PL/pgSQL context lines."""
    diagnostic = getattr(exc.orig, "diag", None)
    message = getattr(diagnostic, "message_primary", None) or str(exc.orig)
    return message[:_MESSAGE_LIMIT]


def _import_record(session: Session, stats: RunStats, record: CsvRecord, target: _Target) -> None:
    """One unit of work: the observation and its sighting, committed together (section 11)."""
    try:
        with session.begin_nested():
            recorded = record_observation(
                session,
                source_id=target.source_id,
                external_id=record.external_id,
                payload=record.payload,
                ingestion_run_id=target.run_id,
                artifact_id=target.artifact_id,
                extractor=target.extractor,
                source_event_time=record.source_event_time,
            )
            record_sighting(session, target.run_id, recorded.observation.id)
        session.commit()
    except IntegrityError as exc:
        # A database guard refused the write: a defect in the connector or mapping.
        # It is reported as it is, never worked around.
        session.rollback()
        stats.add_failure(record.row, record.external_id, "integrity", _guard_message(exc))
    except DomainError as exc:
        session.rollback()
        message = str(exc)[:_MESSAGE_LIMIT]
        stats.add_failure(record.row, record.external_id, "write_failed", message)
    else:
        match recorded.outcome:
            case "created":
                stats.created += 1
            case "versioned":
                stats.versioned += 1
            case "unchanged":
                stats.unchanged += 1


def _close(
    session: Session, run_id: UUID, stats: RunStats, *, file_failed: bool = False
) -> IngestionRun:
    run = finish_run(session, run_id, stats, file_failed=file_failed)
    session.commit()
    return run


def import_file(
    session: Session,
    storage: ArtifactStorage,
    source: Source,
    filename: str,
    media_type: str,
    content: bytes,
    actor: Actor,
) -> IngestionRun:
    """Import one CSV file for a source and return its closed run.

    A source that is not a CSV source with a usable mapping raises `InvalidInput` before
    anything is written. Everything else is reported in the run: a file that cannot be read
    closes it `failed` (with the reason in `stats.note` and the artifact kept, marked
    `failed`), and a row that cannot be written is listed in `stats.failures` while the
    other rows are imported.
    """
    mapping = _csv_mapping(source)
    source_id = source.id

    artifact = store_artifact(session, storage, source, filename, media_type, content, actor)
    artifact_id = artifact.id
    run_id = start_run(session, source_id, actor).id
    session.commit()  # the run is now visible, so a crash leaves it `running`

    stats = RunStats()
    try:
        parsed = parse_csv(
            content,
            id_column=mapping.id_column,
            event_time_column=mapping.event_time_column,
        )
    except CsvFileError as exc:
        stats.note = str(exc)
        set_extraction_status(session, artifact, "failed")
        return _close(session, run_id, stats, file_failed=True)

    set_extraction_status(session, artifact, "done")
    session.commit()

    stats.rows = parsed.rows
    target = _Target(source_id, run_id, artifact_id, f"{CONNECTOR}/{mapping.version}")
    for item in sorted([*parsed.records, *parsed.failures], key=lambda item: item.row):
        if isinstance(item, RowFailure):
            stats.add_failure(item.row, item.external_id, item.code, item.message)
        else:
            _import_record(session, stats, item, target)
    return _close(session, run_id, stats)
