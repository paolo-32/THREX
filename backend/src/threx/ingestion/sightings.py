"""Sightings: which observation a run saw (ingestion-contract.md section 12, ADR-016).

`ingestion` writes them. It owns the table (architecture.md section 4) and gets the
observation to point at from `evidence.record_observation`, which returns one whether the
row was new, changed or unchanged.

The database refuses a sighting for another source's observation, for a closed run, for an
older version of a record, or for a record the run already sighted. Its error is not
translated: the importer reports it as an `integrity` failure with the `THREX:` text
(section 10), and owns the per-record savepoint. Nothing here commits.
"""

from uuid import UUID

from sqlalchemy.orm import Session

from threx.ingestion.models import Sighting


def record_sighting(session: Session, run_id: UUID, observation_id: UUID) -> Sighting:
    """Record that a run saw an observation."""
    sighting = Sighting(ingestion_run_id=run_id, observation_id=observation_id)
    session.add(sighting)
    session.flush()
    return sighting
