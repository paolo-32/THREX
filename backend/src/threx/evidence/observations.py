"""Recording observations (ingestion-contract.md section 5, ADR-014).

Nothing here commits: the caller owns the transaction (architecture.md section 6).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, InvalidInput
from threx.evidence.canonical import canonical_payload, canonical_string, content_hash
from threx.evidence.models import Observation

_UNIQUE_VIOLATION = "23505"
_MAX_ATTEMPTS = 5


@dataclass(frozen=True, slots=True)
class RecordedObservation:
    outcome: Literal["created", "versioned", "unchanged"]
    observation: Observation


def _latest(session: Session, source_id: UUID, external_id: str) -> Observation | None:
    query = (
        select(Observation)
        .where(Observation.source_id == source_id, Observation.external_id == external_id)
        .order_by(Observation.version.desc())
        .limit(1)
    )
    return session.scalars(query).one_or_none()


def record_observation(
    session: Session,
    *,
    source_id: UUID,
    external_id: str,
    payload: Mapping[str, object],
    ingestion_run_id: UUID,
    artifact_id: UUID | None = None,
    extractor: str | None = None,
    source_event_time: datetime | None = None,
) -> RecordedObservation:
    """Store a record unless it equals the latest version of the same record.

    Only the payload decides: a different artifact, run or event time alone
    does not create a version. The caller must pass an artifact and a run
    that belong to `source_id`.
    """
    external_id = canonical_string(external_id)
    if not external_id:
        raise InvalidInput("external id is empty")
    if (artifact_id is None) != (extractor is None):
        raise InvalidInput("artifact and extractor must be given together")
    if source_event_time is not None and source_event_time.utcoffset() is None:
        raise InvalidInput("source event time has no timezone")

    canonical = canonical_payload(payload)
    digest = content_hash(canonical)

    for _ in range(_MAX_ATTEMPTS):
        latest = _latest(session, source_id, external_id)
        if latest is not None and latest.content_hash == digest:
            return RecordedObservation("unchanged", latest)

        observation = Observation(
            source_id=source_id,
            external_id=external_id,
            version=1 if latest is None else latest.version + 1,
            supersedes_observation_id=None if latest is None else latest.id,
            artifact_id=artifact_id,
            extractor=extractor,
            payload=canonical,
            content_hash=digest,
            source_event_time=source_event_time,
            ingestion_run_id=ingestion_run_id,
        )
        try:
            # A savepoint keeps the caller's transaction usable if the insert fails.
            with session.begin_nested():
                session.add(observation)
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
                raise
            continue  # another transaction took this version: read the latest again
        return RecordedObservation("created" if latest is None else "versioned", observation)

    raise Conflict("the record kept changing while it was being stored")
