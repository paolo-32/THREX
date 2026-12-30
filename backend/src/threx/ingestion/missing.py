"""The missing-records report (ingestion-contract.md section 12, ADR-016).

The rule lives in the `record_missing` view of migration 002: for a source whose mapping says
`snapshot: full`, a record is missing when an earlier run sighted it and the source's latest
`succeeded` run did not. A `partial` or `failed` run is never the reference. This module only
reads the view. It writes nothing, and nothing changes because of the report (OQ-026).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from threx.sources.models import Source

_QUERY = text(
    """
    SELECT external_id, latest_observation_id, last_seen_run_id, last_seen_at
    FROM record_missing
    WHERE source_id = :source_id
    ORDER BY external_id
    """
)


@dataclass(frozen=True, slots=True)
class MissingRecord:
    """A record that an earlier run saw and the latest successful run did not."""

    external_id: str
    latest_observation_id: UUID
    last_seen_run_id: UUID
    last_seen_at: datetime


def missing_records(session: Session, source: Source) -> list[MissingRecord]:
    """The records of `source` missing from its latest successful run, by external id.

    The list is empty for a `delta` source, for a source with no `succeeded` run yet, and when
    nothing is missing. It is information only.
    """
    rows = session.execute(_QUERY, {"source_id": source.id})
    return [MissingRecord(*row) for row in rows]
